# -*- coding: utf-8 -*-
"""批次執行：地端與雲端各一條工作佇列（地端模型序列化；雲端可並行）。
   每筆流程：解碼 → 對位（對不上即拒收，不存檔）→ 遮蔽身分證字號 → 存遮蔽版 → 刪原檔 →
             依引擎辨識 → 共用規則後處理 → 存 result.json。"""
import os, sys, time, threading, queue, traceback
from concurrent.futures import ThreadPoolExecutor
import cv2
from .config import SRC
from . import imaging, formtpl
from .store import now_iso

if str(SRC) not in sys.path: sys.path.insert(0, str(SRC))
import rules as R                        # noqa: E402
from align import AlignError, align_auto # noqa: E402

ENGINE_INFO = {
    'local':  dict(name='地端 OvisOCR2', short='地端', desc='資料不離開這台電腦；每張約 25 秒；不需網路、不需 API 費用。'),
    'cloud':  dict(name='雲端 Gemini', short='雲端', desc='遮蔽身分證字號後外送 OpenRouter（ZDR 路由）；每張約 5–15 秒；按張計費。'),
    'hybrid': dict(name='混合（雲端＋地端姓名）', short='混合', desc='姓名欄在地端遮蔽後才外送，雲端只讀勾選、金額、日期、編號；姓名由地端模型辨識。'),
    'docai':  dict(name='Google Document AI', short='DocAI', desc='遮蔽身分證字號後以同步呼叫外送 Google（不落地）；勾選以墨跡密度判定；每讀 US$0.0015。'),
}
CLOUD_LANE = ('cloud', 'docai')          # 走網路、可並行的引擎


class Runner:
    def __init__(self, store, settings, templates, local_engine, cloud_engine, docai_engine=None):
        self.store, self.s, self.templates = store, settings, templates
        self.local, self.cloud, self.docai = local_engine, cloud_engine, docai_engine
        self.q = {'local': queue.Queue(), 'cloud': queue.Queue()}
        self.current = {'local': None, 'cloud': None}
        self.cancel = set()
        self._count_lock = threading.Lock()
        for lane in self.q:
            threading.Thread(target=self._worker, args=(lane,), daemon=True, name=f'runner-{lane}').start()

    def lane_for(self, engine):
        return 'cloud' if engine in CLOUD_LANE else 'local'

    def submit(self, job):
        self.q[self.lane_for(job['engine'])].put(job['id'])

    def queue_position(self, jid):
        for lane, q in self.q.items():
            items = list(q.queue)
            if jid in items: return items.index(jid) + 1
        return 0

    def _worker(self, lane):
        while True:
            jid = self.q[lane].get()
            job = self.store.get_job(jid)
            if not job: continue
            self.current[lane] = jid
            try: self._run_job(job)
            except Exception:
                job['status'] = 'error'; job['error'] = traceback.format_exc()[-800:]; self.store.save_job(job)
            finally:
                self.current[lane] = None

    # ── 一個批次 ────────────────────────────────────────────
    def _run_job(self, job):
        job['status'] = 'running'; job['started_at'] = now_iso(); self.store.save_job(job)
        if job['engine'] in ('local', 'hybrid'):
            job['stage'] = '載入地端模型…'; self.store.save_job(job)
            try: self.local.load()
            except Exception as e:
                job['status'] = 'error'; job['error'] = f'地端模型載入失敗：{e}'; self.store.save_job(job); return
        job['stage'] = '辨識中'; self.store.save_job(job)
        pending = [rid for rid in job['records'] if (self.store.get_rec(job['id'], rid) or {}).get('status') == 'queued']
        conc = int(self.s.get('cloud_concurrency')) if job['engine'] in CLOUD_LANE else 1
        if conc > 1 and len(pending) > 1:
            with ThreadPoolExecutor(max_workers=conc) as ex:
                list(ex.map(lambda rid: self._run_record_safe(job, rid), pending))
        else:
            for rid in pending:
                if job['id'] in self.cancel: break
                self._run_record_safe(job, rid)
        job['status'] = 'cancelled' if job['id'] in self.cancel else 'done'
        self.cancel.discard(job['id'])
        job['finished_at'] = now_iso(); job.pop('stage', None)
        self.store.recount(job)
        imaging_dir = self.store.job_dir(job['id']) / 'staged'
        if imaging_dir.exists() and not any(imaging_dir.iterdir()): imaging_dir.rmdir()

    def _run_record_safe(self, job, rid):
        rec = self.store.get_rec(job['id'], rid)
        if not rec: return
        rec['status'] = 'running'; rec['started_at'] = now_iso(); self.store.save_rec(rec)
        t0 = time.time()
        try:
            self._run_record(job, rec)
        except AlignError as e:
            where = f'「{job["event"]}」的模板' if job.get('event') else ('所選表單模板' if job.get('template_ids') else '任何已登錄的表單模板')
            hint = ('請把這張移到該場法會的批次重新辨識。' if rec.get('other_event') else
                    '請確認是本場法會的表單、掃描完整且未嚴重歪斜（建議 300dpi 掃描、避免手機斜拍）。')
            rec.update(status='REJECTED', reason=f'對不上{where}：{e}' if not rec.get('other_event') else str(e),
                       hint=hint + '為避免未遮蔽的影像留存，本張已不存檔。')
        except Exception as e:
            rec.update(status='ERROR', reason=f'{type(e).__name__}: {e}', trace=traceback.format_exc()[-1200:])
        finally:
            sp = self.store.job_dir(job['id']) / 'staged' / rec.get('staged', f'{rid}.png')
            if sp.exists(): sp.unlink()
            rec['elapsed_s'] = round(time.time() - t0, 1)
            rec['finished_at'] = now_iso()
            self.store.save_rec(rec)
            with self._count_lock:
                self.store.recount(job)

    def _other_event(self, img, cands):
        """本批次的模板都對不上時，看看是不是別場法會的表混進來了（只提示，不改用那個模板辨識）。
           只試原圖、不做透視校正，被拒收的頁才會多花這點時間。"""
        tried = {t.id for t in cands}
        for t in self.templates:
            if not t.active or t.id in tried: continue
            try:
                align_auto(img, t.data); return t
            except AlignError:
                pass
        return None

    @staticmethod
    def _normalize_crops(rec, rdir):
        """run.process 會把裁切存到 crops/<影像名>/；統一改指到本筆的 crops/<欄位>.png，並刪除重複目錄。"""
        import shutil
        for k, f in rec['fields'].items():
            if f.get('crop'): f['crop'] = f'crops/{k}.png'
        dup = rdir / 'crops' / 'image'
        if dup.exists(): shutil.rmtree(dup, ignore_errors=True)

    # ── 一筆 ────────────────────────────────────────────────
    def _run_record(self, job, rec):
        jid, rid, engine = job['id'], rec['rec_id'], job['engine']
        privacy = job.get('privacy', self.s.get('privacy_level')) if engine != 'local' else 'local'
        rdir = self.store.rec_dir(jid, rid); rdir.mkdir(parents=True, exist_ok=True)
        sp = self.store.job_dir(jid) / 'staged' / rec.get('staged', f'{rid}.png')
        pages = imaging.decode_upload(rec.get('staged', 'x.png'), sp.read_bytes())
        img = pages[0][1] if pages else None
        if img is None: raise RuntimeError('暫存影像讀取失敗')

        ta = time.time()
        ids = job.get('template_ids') or []           # 空 = 法會必選之前建立的舊批次：全部現行模板逐一嘗試
        cands = [t for t in self.templates if t.id in ids and not t.deleted] if ids else [t for t in self.templates if t.active]
        if not cands: raise AlignError(f'批次指定的模板已不存在：{"、".join(ids)}')
        try:
            tpl, mapper, diag, img = imaging.align_any(img, cands)
        except AlignError as e:
            other = self._other_event(img, cands) if ids else None
            if other:
                rec['other_event'] = dict(template_id=other.id, label=formtpl.event_label(other.event) or other.name)
                here = f'「{job["event"]}」' if job.get('event') else '本批次'
                raise AlignError(f'這張看起來是「{rec["other_event"]["label"]}」的表（模板 {other.id}），不屬於{here}') from None
            raise
        rec['template'] = tpl.name; rec['template_version'] = tpl.version; rec['template_id'] = tpl.id
        rec['align'] = {k: diag[k] for k in ('table_x', 'table_w', 'y_top', 'y_unit', 'rows_matched', 'scale_ratio', 'deskew_deg', 'perspective_corrected') if k in diag}
        rec['image_size'] = [int(img.shape[1]), int(img.shape[0])]
        timing = {'align': round(time.time() - ta, 2)}

        # 1) 身分證字號：任何引擎都先遮蔽，存檔的就是遮蔽版；原檔隨後刪除
        never = tpl.never_keys
        stored, boxes = imaging.mask_regions(img, mapper, tpl, never)
        stored = imaging.keep_rules(stored, img)      # 保留表格線，存檔影像才能再對位（重試錯誤／重跑）
        cv2.imwrite(str(rdir / 'image.png'), stored)
        rec['image'] = 'image.png'
        rec['privacy'] = dict(level=privacy, never_read=never, masked_boxes=boxes, sent_to_cloud=False)

        # 2) 欄位裁切（顯示 + 交叉訊號）—— 只裁可辨識欄位
        crops = imaging.write_crops(stored, mapper, tpl, tpl.readable_keys, str(rdir / 'crops'))
        pre = (mapper, diag, stored)
        rec['fields'] = {}; rec['flags'] = []

        if engine == 'local':
            tl = time.time()
            out = self.local.read(rdir / 'image.png', pre, tpl, rdir, skip=never)
            timing['local'] = round(time.time() - tl, 1)
            for k in ('fields', 'flags', 'amount', 'date', 'neitan_selected', 'serials', 'needs_review'):
                rec[k] = out.get(k)
            self._normalize_crops(rec, rdir)
            rec['engine_detail'] = dict(name='OvisOCR2 0.9B', device='mps', variants=3)
        else:
            cloud_keys = tpl.cloud_keys(privacy)
            mask_keys = [k for k in tpl.masked_keys(privacy) if k not in never]
            sent_img, extra_boxes = imaging.mask_regions(stored, mapper, tpl, mask_keys) if mask_keys else (stored, {})
            payload, off = imaging.payload_crop(sent_img, mapper, tpl, cloud_keys)
            cv2.imwrite(str(rdir / 'payload.png'), payload)
            rec['privacy'].update(sent_to_cloud=True, payload='payload.png', payload_offset=list(off),
                                  payload_size=[int(payload.shape[1]), int(payload.shape[0])],
                                  masked_boxes={**boxes, **extra_boxes}, cloud_fields=cloud_keys,
                                  masked_labels=[tpl.rois[k]['label'] for k in never + mask_keys])
            tc = time.time()
            from .engines.cloud_engine import build_fields, usage_summary
            if engine == 'docai':
                passes = self.docai.recognize(payload, off, mapper, tpl, cloud_keys,
                                              passes=job.get('passes') or int(self.s.get('docai_passes')))
            else:
                masked_labels = [tpl.rois[k]['label'] for k in never + mask_keys]
                passes = self.cloud.recognize(payload, tpl, cloud_keys, masked_labels, passes=job.get('passes'))
            timing['cloud'] = round(time.time() - tc, 1)
            rec['fields'] = build_fields(passes, tpl, cloud_keys, crops)
            rec['cloud'] = usage_summary(passes)
            if engine == 'docai':
                rec['cloud'].update(sync_only=True, n_symbols=[p.get('n_symbols') for p in passes],
                                    unassigned=[p.get('unassigned') for p in passes])
            else:
                rec['cloud'].update(zdr=bool(self.s.get('cloud_zdr')), data_collection=self.s.get('cloud_data_collection'),
                                    reasoning_effort=self.s.get('cloud_reasoning_effort'))
            name_keys = [k for k in tpl.name_keys if k not in cloud_keys]
            if engine == 'hybrid' and name_keys:
                tl = time.time()
                out = self.local.read(rdir / 'image.png', pre, tpl, rdir, skip=never, only=name_keys)
                timing['local'] = round(time.time() - tl, 1)
                rec['fields'].update({k: v for k, v in out['fields'].items() if k in name_keys})
                self._normalize_crops(rec, rdir)
                for k in name_keys: rec['fields'][k]['engine'] = 'local'
                self.local.reconcile_and_post(rec, stored, mapper, tpl)
            else:
                for k in name_keys:
                    roi = tpl.rois[k]
                    rec['fields'][k] = dict(label=roi['label'], type=roi['type'], coverage=crops[k][1],
                                            crop=f'crops/{k}.png', value=None, status='masked', confidence=None)
                R.post(rec, tpl.data)
            rec['engine_detail'] = dict(name=rec['cloud'].get('model'), provider=rec['cloud'].get('provider'), passes=rec['cloud']['passes'])

        rec['timing'] = timing
        rec['status'] = 'OK'
        rec['review'] = rec.get('review') or dict(confirmed=False, values=None)
