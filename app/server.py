# -*- coding: utf-8 -*-
"""HTTP 層：FastAPI。所有辨識與檔案都在這台機器；雲端引擎只外送遮蔽後的欄位區域影像。"""
import io, os, sys, json, time, shutil, argparse, threading, webbrowser
from pathlib import Path
from typing import List, Optional
import cv2
from fastapi import FastAPI, File, UploadFile, Form, HTTPException, Request, Body
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles

import subprocess, platform
from .config import Settings, DATA, ROOT, PROFILES
from . import formtpl, imaging, scoring, export, tpledit, keynames, fieldsuggest
from .store import Store, now_iso
from .runner import Runner, ENGINE_INFO
from .engines.local_engine import LocalEngine
from .engines.cloud_engine import CloudEngine, CloudError
from .engines.google_engine import DocAIEngine, GoogleError

VERSION = '0.9.0-dev'
STATIC = Path(__file__).parent / 'static'

app = FastAPI(title='法會捐款表辨識', version=VERSION, docs_url=None, redoc_url=None)

@app.middleware('http')
async def no_cache(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith(('/static', '/api')) or request.url.path == '/':
        resp.headers['Cache-Control'] = 'no-cache'
    return resp
S: Settings = None; STORE: Store = None; TPLS = []; LOCAL: LocalEngine = None; CLOUD: CloudEngine = None; DOCAI: DocAIEngine = None; RUNNER: Runner = None


def init(profile=None):
    global S, STORE, TPLS, LOCAL, CLOUD, DOCAI, RUNNER
    S = Settings(profile)
    STORE = Store()
    TPLS = formtpl.load_all()
    LOCAL, CLOUD, DOCAI = LocalEngine(), CloudEngine(S), DocAIEngine(S)
    RUNNER = Runner(STORE, S, TPLS, LOCAL, CLOUD, DOCAI)
    n = STORE.cleanup(int(S.get('retention_days')))
    if n: print(f'[retention] 已刪除 {n} 個超過 {S.get("retention_days")} 天的批次')
    if S.profile in ('local', 'both') and LOCAL.installed:
        LOCAL.warmup_async()
    return app


def engines_allowed():
    allowed = {'local': ['local'], 'cloud': ['cloud', 'docai'], 'both': ['local', 'cloud', 'hybrid', 'docai']}[S.profile]
    out = []
    for e in allowed:
        info = dict(id=e, **ENGINE_INFO[e])
        if e == 'local':   info.update(available=LOCAL.installed, reason=LOCAL.why_unavailable(), state=LOCAL.state)
        elif e == 'cloud': info.update(available=CLOUD.installed, reason=CLOUD.why_unavailable(), model=S.get('cloud_model'))
        elif e == 'docai': info.update(available=DOCAI.installed, reason=DOCAI.why_unavailable(), model=DOCAI.model_label())
        else:              info.update(available=LOCAL.installed and CLOUD.installed,
                                       reason=LOCAL.why_unavailable() or CLOUD.why_unavailable(), state=LOCAL.state, model=S.get('cloud_model'))
        out.append(info)
    return out


# ── 靜態 / 狀態 ─────────────────────────────────────────────
@app.get('/', response_class=HTMLResponse)
def index():
    return (STATIC / 'index.html').read_text('utf-8')

@app.get('/api/status')
def status():
    jobs = STORE.list_jobs()
    return dict(version=VERSION, profile=S.profile,
                profile_label={'local': '地端版', 'cloud': '雲端版', 'both': '評測版（地端＋雲端）'}[S.profile],
                engines=engines_allowed(), local=LOCAL.public(), cloud=CLOUD.public(), docai=DOCAI.public(), settings=S.public(),
                templates=[dict(id=t.id, name=t.name, version=t.version) for t in TPLS],
                review_tags=scoring.TAGS,
                running={k: v for k, v in RUNNER.current.items()},
                counts=dict(jobs=len(jobs), records=sum(len(j['records']) for j in jobs),
                            need_review=sum(j['totals'].get('needs_review', 0) for j in jobs)),
                disk_bytes=STORE.disk_usage(), data_dir=str(DATA), now=now_iso())

@app.get('/api/templates')
def templates():
    return [t.public() | dict(samples=len(tpledit.template_samples(t.id))) for t in TPLS]

@app.get('/api/settings')
def get_settings():
    return S.public()

@app.put('/api/settings')
def put_settings(patch: dict = Body(...)):
    S.update(patch)
    return S.public()

# ── 雲端帳戶 ───────────────────────────────────────────────
@app.get('/api/cloud/key')
def cloud_key():
    try: return dict(ok=True, **CLOUD.check_key())
    except CloudError as e: return dict(ok=False, error=str(e), kind=e.kind)
    except Exception as e: return dict(ok=False, error=f'{type(e).__name__}: {e}', kind='error')

@app.get('/api/docai/check')
def docai_check():
    """只取得／刷新 ADC token，不呼叫任何計費 API。"""
    try:
        DOCAI._auth_headers()
        return dict(ok=True, processor=S.get('docai_processor'), quota_project=S.get('docai_quota_project'))
    except GoogleError as e: return dict(ok=False, error=str(e), kind=e.kind)
    except Exception as e: return dict(ok=False, error=f'{type(e).__name__}', kind='error')

@app.get('/api/cloud/models')
def cloud_models():
    try: return CLOUD.list_models()
    except Exception as e: raise HTTPException(502, f'無法取得模型清單：{e}')

# ── 批次 ───────────────────────────────────────────────────
def _check_engine(engine):
    allowed = {e['id']: e for e in engines_allowed()}
    if engine not in allowed: raise HTTPException(400, f'此版本（{S.profile}）不提供引擎 {engine}')
    if not allowed[engine]['available']: raise HTTPException(400, allowed[engine]['reason'] or '引擎不可用')

SUPPORTED_EXT = {'.png', '.jpg', '.jpeg', '.pdf', '.heic', '.heif', '.webp', '.tif', '.tiff', '.bmp'}

def _stage(job, items):
    """items: [(檔名, bytes)]。影像原檔直接複製到 staged/（快），PDF 逐頁轉成 PNG；每頁一筆紀錄。
       staged/ 內是未遮蔽的暫存原檔，處理完該筆即刪除；啟動時也會整批清掉。"""
    staged = STORE.job_dir(job['id']) / 'staged'; staged.mkdir(parents=True, exist_ok=True)
    skipped = []
    for filename, data in items:
        ext = os.path.splitext(filename)[1].lower()
        if ext not in SUPPORTED_EXT: skipped.append(f'{filename}: 不支援的格式'); continue
        try:
            if ext == '.pdf':
                pages = imaging.decode_upload(filename, data)
                for page_name, img in pages:
                    rid = f'r{len(job["records"]) + 1:04d}'
                    cv2.imwrite(str(STORE.staged_path(job['id'], rid, 'png')), img)
                    STORE.save_rec(dict(job_id=job['id'], rec_id=rid, file=page_name, staged=f'{rid}.png', status='queued', created_at=now_iso()))
                    job['records'].append(rid)
            else:
                rid = f'r{len(job["records"]) + 1:04d}'
                STORE.staged_path(job['id'], rid, ext).write_bytes(data)
                STORE.save_rec(dict(job_id=job['id'], rec_id=rid, file=filename, staged=f'{rid}{ext}', status='queued', created_at=now_iso()))
                job['records'].append(rid)
        except Exception as e:
            skipped.append(f'{filename}: {e}')
    job['progress']['total'] = len(job['records']); job['skipped'] = skipped

def _resolve_templates(sel):
    """批次的模板選擇 → (候選模板 id 清單, 法會)。一個批次只處理一場法會：
         'event:<鍵>' = 該法會所有現行模板（各版本間自動判斷）；
         '<模板 id>'  = 只用這一個模板（必須是現行版）。
       不再有「全部模板逐一嘗試」：別場法會的表格線幾乎一樣，混在一起只會互相誤收。"""
    sel = (sel or '').strip()
    if not sel: raise HTTPException(400, '請先選擇這批表單屬於哪一場法會')
    if sel.startswith('form:'): raise HTTPException(400, '已改為依法會選擇模板，請重新選擇法會')
    if sel.startswith('event:'):
        key = sel[6:]
        ts = [t for t in TPLS if t.active and t.event_key == key]
        if not ts: raise HTTPException(400, f'找不到這場法會的現行模板：{key.replace("|", " ").strip()}')
        return [t.id for t in ts], formtpl.event_label(ts[0].event)
    t = next((t for t in TPLS if t.id == sel), None)
    if not t: raise HTTPException(400, f'找不到模板：{sel}')
    if not t.active: raise HTTPException(400, f'模板 {t.id} 已被 {t.data.get("superseded_by") or "新版"} 取代，請改選新版')
    return [t.id], formtpl.event_label(t.event) or t.name

def _rerun_sel(src):
    """舊批次（法會必選之前建立的）沒有法會：從它成功紀錄實際對上的模板推回來。"""
    sel = src.get('template_sel') or ''
    if sel and not sel.startswith('form:'): return sel
    used = {r.get('template_id') for r in STORE.list_recs(src['id']) if r.get('status') == 'OK'}
    ts = [t for t in TPLS if t.id in used]
    keys = {t.event_key for t in ts}
    if len(keys) == 1 and None not in keys:
        key = keys.pop()
        return f'event:{key}' if any(t.active and t.event_key == key for t in TPLS) else ''
    if len(ts) == 1: return ts[0].id
    return ''

def _job_model(engine):
    return {'local': 'OvisOCR2', 'docai': DOCAI.model_label()}.get(engine) or S.get('cloud_model')

def _new_job(engine, privacy, passes, blind, name, template='', **extra):
    _check_engine(engine)
    template_ids, event = _resolve_templates(template)
    if privacy not in ('standard', 'strict'): privacy = 'standard'
    if engine == 'hybrid': privacy = 'strict'
    return STORE.new_job(engine=engine, privacy=privacy, passes=max(1, min(3, int(passes))), blind=bool(blind),
                         name=(name or '').strip() or f'{ENGINE_INFO[engine]["short"]} {time.strftime("%m/%d %H:%M")}',
                         model=_job_model(engine),
                         template_sel=(template or '').strip(), template_ids=template_ids, event=event, **extra)

def _finish_create(job):
    if not job['records']:
        STORE.delete_job(job['id']); raise HTTPException(400, '沒有可處理的影像。' + ' '.join(job.get('skipped') or []))
    STORE.save_job(job); RUNNER.submit(job)
    return job

@app.post('/api/jobs')
async def create_job(files: List[UploadFile] = File(...), engine: str = Form('local'), privacy: str = Form('standard'),
                     passes: int = Form(2), blind: bool = Form(False), name: str = Form(''), template: str = Form('')):
    job = _new_job(engine, privacy, passes, blind, name, template=template, source='upload')
    items = [(up.filename, await up.read()) for up in files]
    _stage(job, items)
    return _finish_create(job)

# ── 本機資料夾當輸入 ────────────────────────────────────────
def _list_folder(path: str, recursive: bool):
    p = Path(os.path.expanduser(path or '')).resolve()
    if not p.is_dir(): raise HTTPException(400, f'不是資料夾：{p}')
    it = p.rglob('*') if recursive else p.glob('*')
    files, other = [], 0
    for f in sorted(it):
        if not f.is_file() or f.name.startswith('.'): continue
        if f.suffix.lower() in SUPPORTED_EXT: files.append(f)
        else: other += 1
    return p, files, other

@app.get('/api/folder')
def folder_info(path: str = '', recursive: bool = True):
    p, files, other = _list_folder(path, recursive)
    by = {}
    for f in files: by[f.suffix.lower()] = by.get(f.suffix.lower(), 0) + 1
    return dict(path=str(p), count=len(files), by_type=by, other=other, bytes=sum(f.stat().st_size for f in files),
                sample=[str(f.relative_to(p)) for f in files[:8]])

@app.post('/api/browse')
def browse_folder(body: dict = Body(default={})):
    """開啟原生資料夾選取對話框（伺服器與使用者在同一台 Mac 時可用）。"""
    if platform.system() != 'Darwin':
        raise HTTPException(501, '原生資料夾對話框目前只支援 macOS；請直接貼上資料夾路徑')
    start = body.get('start') or str(Path.home())
    script = f'POSIX path of (choose folder with prompt "選擇含掃描檔的資料夾" default location POSIX file "{start}")'
    try:
        r = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return dict(cancelled=True)
    if r.returncode != 0:
        if 'canceled' in (r.stderr or '').lower() or '-128' in (r.stderr or ''): return dict(cancelled=True)
        raise HTTPException(500, f'無法開啟對話框：{r.stderr.strip()[:200]}')
    return dict(path=r.stdout.strip().rstrip('/'))

@app.post('/api/jobs/from-folder')
def create_job_from_folder(body: dict = Body(...)):
    p, files, other = _list_folder(body.get('path', ''), bool(body.get('recursive', True)))
    if not files: raise HTTPException(400, f'資料夾內沒有支援的影像／PDF：{p}')
    job = _new_job(body.get('engine', 'local'), body.get('privacy', 'standard'), body.get('passes', 2), body.get('blind', False),
                   body.get('name') or p.name, template=body.get('template', ''), source='folder', folder=str(p))
    _stage(job, [(str(f.relative_to(p)), f.read_bytes()) for f in files])
    return _finish_create(job)

@app.post('/api/jobs/{jid}/rerun')
def rerun_job(jid: str, body: dict = Body(...)):
    src = STORE.get_job(jid)
    if not src: raise HTTPException(404)
    engine = body.get('engine', src['engine']); _check_engine(engine)
    privacy = body.get('privacy', src.get('privacy', 'standard'))
    if engine == 'hybrid': privacy = 'strict'
    template = body.get('template') or _rerun_sel(src)
    template_ids, event = _resolve_templates(template)
    job = STORE.new_job(engine=engine, privacy=privacy, passes=int(body.get('passes', src.get('passes', 2))), blind=bool(body.get('blind', False)),
                        name=(body.get('name') or f'{src.get("name")} → {ENGINE_INFO[engine]["short"]}'),
                        model=_job_model(engine), rerun_of=jid,
                        template_sel=template, template_ids=template_ids, event=event)
    staged = STORE.job_dir(job['id']) / 'staged'; staged.mkdir(parents=True, exist_ok=True)
    for r in STORE.list_recs(jid):
        if r.get('status') != 'OK': continue
        rid = f'r{len(job["records"]) + 1:04d}'
        shutil.copy(STORE.rec_dir(jid, r['rec_id']) / 'image.png', STORE.staged_path(job['id'], rid, 'png'))
        STORE.save_rec(dict(job_id=job['id'], rec_id=rid, file=r['file'], staged=f'{rid}.png', status='queued', created_at=now_iso()))
        job['records'].append(rid)
    job['progress']['total'] = len(job['records'])
    if not job['records']:
        STORE.delete_job(job['id']); raise HTTPException(400, '來源批次沒有可重跑的成功紀錄')
    STORE.save_job(job); RUNNER.submit(job)
    return job

@app.post('/api/jobs/{jid}/retry')
def retry_errors(jid: str):
    """把同一批次裡「錯誤」的頁（例如雲端 429 配額用盡、逾時）放回佇列，在原批次原紀錄上重跑。
       用的是已存檔的遮蔽版影像（原檔早已刪除）；錯誤發生在存檔之前的頁沒有影像可重跑，只能重新上傳。
       拒收（對不上模板）的頁不重試：影像沒有留存，而且重跑結果也不會不同。"""
    job = STORE.get_job(jid)
    if not job: raise HTTPException(404)
    if jid in RUNNER.current.values() or RUNNER.queue_position(jid):
        raise HTTPException(409, '批次執行中或排隊中，請等它結束再重試')
    _check_engine(job['engine'])
    staged = STORE.job_dir(jid) / 'staged'; staged.mkdir(parents=True, exist_ok=True)
    n, missing = 0, []
    for r in STORE.list_recs(jid):
        if r.get('status') != 'ERROR': continue
        img = STORE.rec_dir(jid, r['rec_id']) / 'image.png'
        if not img.exists(): missing.append(r['file']); continue
        rid = r['rec_id']
        shutil.copy(img, STORE.staged_path(jid, rid, 'png'))
        STORE.save_rec(dict(job_id=jid, rec_id=rid, file=r['file'], staged=f'{rid}.png', status='queued',
                            created_at=r.get('created_at') or now_iso(), retries=int(r.get('retries') or 0) + 1,
                            last_error=r.get('reason')))
        n += 1
    if not n:
        if not staged.exists() or not any(staged.iterdir()): shutil.rmtree(staged, ignore_errors=True)
        raise HTTPException(400, '沒有可重試的錯誤頁' + (f'（{len(missing)} 頁在存檔前就出錯，沒有影像，請重新上傳：{"、".join(missing[:5])}）' if missing else ''))
    job.update(status='queued', retried_at=now_iso()); job.pop('finished_at', None); job.pop('error', None)
    STORE.recount(job); STORE.save_job(job); RUNNER.submit(job)
    return dict(ok=True, retried=n, missing=missing)

@app.get('/api/jobs')
def list_jobs():
    out = []
    for j in STORE.list_jobs():
        d = dict(j); d['queue_position'] = RUNNER.queue_position(j['id']); out.append(d)
    return out

@app.get('/api/jobs/{jid}')
def get_job(jid: str, records: bool = True):
    j = STORE.get_job(jid)
    if not j: raise HTTPException(404)
    d = dict(j); d['queue_position'] = RUNNER.queue_position(jid)
    if records:
        d['records_detail'] = [_rec_summary(r) for r in STORE.list_recs(jid)]
    return d

def _rec_summary(r):
    e = export.effective(r) if r.get('status') == 'OK' else None
    return dict(rec_id=r['rec_id'], file=r['file'], status=r.get('status'), reason=r.get('reason'), elapsed_s=r.get('elapsed_s'),
                needs_review=r.get('needs_review'), confirmed=bool((r.get('review') or {}).get('confirmed')),
                flags=len(r.get('flags') or []), cost_usd=(r.get('cloud') or {}).get('cost_usd'),
                date=e and e['date_roc'], amount=e and e['amount'], name1=e and e['values'].get('name1'),
                neitan=e and e['neitan'], other_event=r.get('other_event'))

@app.delete('/api/jobs/{jid}')
def delete_job(jid: str):
    if jid in RUNNER.current.values(): raise HTTPException(409, '批次執行中，請先取消')
    STORE.delete_job(jid); return dict(ok=True)

@app.post('/api/jobs/{jid}/cancel')
def cancel_job(jid: str):
    RUNNER.cancel.add(jid); return dict(ok=True)

@app.patch('/api/jobs/{jid}')
def patch_job(jid: str, body: dict = Body(...)):
    j = STORE.get_job(jid)
    if not j: raise HTTPException(404)
    for k in ('name', 'blind'):
        if k in body: j[k] = body[k]
    STORE.save_job(j); return j

# ── 單筆 ───────────────────────────────────────────────────
@app.get('/api/records/{jid}/{rid}')
def get_record(jid: str, rid: str):
    r = STORE.get_rec(jid, rid)
    if not r: raise HTTPException(404)
    j = STORE.get_job(jid)
    r = dict(r); r['effective'] = export.effective(r) if r.get('status') == 'OK' else None
    r['job'] = dict(id=j['id'], name=j.get('name'), engine=j['engine'], blind=j.get('blind'), privacy=j.get('privacy'), records=j['records'])
    if j.get('blind'):
        r.pop('cloud', None); r.pop('engine_detail', None); r['job']['engine'] = 'blind'
    return r

@app.get('/api/records/{jid}/{rid}/file/{path:path}')
def record_file(jid: str, rid: str, path: str):
    base = STORE.rec_dir(jid, rid).resolve()
    p = (base / path).resolve()
    if base not in p.parents or not p.exists(): raise HTTPException(404)
    return FileResponse(str(p), headers={'Cache-Control': 'no-store'})

@app.put('/api/records/{jid}/{rid}/review')
def put_review(jid: str, rid: str, body: dict = Body(...)):
    r = STORE.get_rec(jid, rid)
    if not r or r.get('status') != 'OK': raise HTTPException(404)
    values = body.get('values') or {}
    changed = []
    for k, v in values.items():
        f = r['fields'].get(k)
        if not f or v == scoring.ILL: continue   # 標為無法辨識不算「修正」，另存於 illegible
        if scoring.norm(v, f['type']) != scoring.norm(f.get('value'), f['type']): changed.append(k)
    illegible = [k for k, v in values.items() if v == scoring.ILL and k in r['fields']]
    tags = scoring.clean_tags(body.get('tags'), r['fields'])
    r['review'] = dict(confirmed=bool(body.get('confirmed')), values=values, changed=changed, illegible=illegible, tags=tags,
                       by=(body.get('reviewer') or '').strip()[:40], at=now_iso())
    STORE.save_rec(r)
    j = STORE.get_job(jid); STORE.recount(j)
    return dict(ok=True, changed=changed, review=r['review'])

# ── 真值 / 評測 ────────────────────────────────────────────
@app.get('/api/gt')
def list_gt():
    return STORE.list_gt()

@app.get('/api/gt/template.csv')
def gt_template():
    return Response(scoring.gt_template_csv(), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': 'attachment; filename="ground_truth_template.csv"'})

@app.post('/api/gt')
async def upload_gt(file: UploadFile = File(...)):
    data = await file.read()
    try: gt = scoring.parse_gt(file.filename, data)
    except Exception as e: raise HTTPException(400, f'無法解析真值檔：{e}')
    if not gt: raise HTTPException(400, '真值檔沒有任何有效列（需有「檔名」欄）')
    name = STORE.save_gt(os.path.splitext(file.filename)[0], gt)
    return dict(name=name, records=len(gt))

@app.delete('/api/gt/{name}')
def delete_gt(name: str):
    STORE.delete_gt(name); return dict(ok=True)

@app.get('/api/eval')
def evaluate(jobs: str = '', gt: str = ''):
    ids = [x for x in jobs.split(',') if x]
    gt_map = STORE.get_gt(gt) if gt and gt != 'review' else None
    mode = 'gt' if gt_map else 'review'
    out = []
    for jid in ids:
        j = STORE.get_job(jid)
        if not j: continue
        out.append(scoring.score_job(j, STORE.list_recs(jid), gt_map, mode, S))
    return dict(mode=mode, gt=gt if gt_map else None, jobs=out)

# ── 匯出 ───────────────────────────────────────────────────
@app.get('/api/export')
def do_export(jobs: str = '', format: str = 'csv', scope: str = 'all'):
    rows, recs_all = [], []
    for jid in [x for x in jobs.split(',') if x]:
        j = STORE.get_job(jid)
        if not j: continue
        recs = STORE.list_recs(jid)
        if scope == 'confirmed': recs = [r for r in recs if (r.get('review') or {}).get('confirmed')]
        elif scope == 'ok': recs = [r for r in recs if r.get('status') == 'OK']
        if format == 'json': recs_all.append(export.to_json(j, recs))
        else: rows += export.rows_for(j, recs)
    stamp = time.strftime('%Y%m%d-%H%M')
    if format == 'json':
        merged = '[' + ','.join(s.strip()[1:-1] for s in recs_all if s.strip() not in ('[]', '')) + ']'
        return Response(merged, media_type='application/json', headers={'Content-Disposition': f'attachment; filename="neitan_{stamp}.json"'})
    return Response(export.to_csv(rows), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="neitan_{stamp}.csv"'})

@app.get('/api/export/preview')
def export_preview(jobs: str = '', scope: str = 'all'):
    rows = []
    for jid in [x for x in jobs.split(',') if x]:
        j = STORE.get_job(jid)
        if not j: continue
        recs = STORE.list_recs(jid)
        if scope == 'confirmed': recs = [r for r in recs if (r.get('review') or {}).get('confirmed')]
        elif scope == 'ok': recs = [r for r in recs if r.get('status') == 'OK']
        rows += export.rows_for(j, recs)
    return dict(columns=export.COLS, rows=rows[:200], total=len(rows))

# ── 模板編輯器 ─────────────────────────────────────────────
# 寫入 template/ 會改變所有人的辨識結果，故需管理權限：設了 OCR_ADMIN_TOKEN 就要帶
# X-Admin-Token 標頭；沒設則只接受本機連線（預設 --host 127.0.0.1）。
_LOOPBACK = {'127.0.0.1', '::1', 'localhost'}

def _admin(request: Request):
    tok = os.environ.get('OCR_ADMIN_TOKEN')
    if tok:
        if request.headers.get('x-admin-token') != tok: raise HTTPException(403, '需要管理權限（X-Admin-Token）')
    elif (request.client.host if request.client else '') not in _LOOPBACK:
        raise HTTPException(403, '模板編輯只限本機操作；遠端使用請設定 OCR_ADMIN_TOKEN')

def _tpl(tid):
    t = next((t for t in TPLS if t.id == tid), None)
    if not t: raise HTTPException(404, f'找不到模板：{tid}')
    return t

def _draft_call(fn, *a, **kw):
    try: return fn(*a, **kw)
    except KeyError: raise HTTPException(404, '找不到草稿')
    except tpledit.EditError as e: raise HTTPException(400, str(e))

async def _pages(files, page=0):
    """上傳檔 → [(頁名, 影像)]；page>0 只取該頁（PDF 第幾頁，從 1 起）。"""
    out = []
    for f in files:
        try: pages = imaging.decode_upload(f.filename or 'x.png', await f.read())
        except Exception as e: raise HTTPException(400, f'{f.filename}: 無法讀取（{e}）')
        out += [p for p in pages if p[1] is not None]
    if page: out = out[page - 1:page]
    if not out: raise HTTPException(400, '沒有可用的影像頁')
    return out

def _reload_templates():
    TPLS[:] = formtpl.load_all()          # 原地替換：Runner 持有同一個 list

@app.get('/api/tpl-catalog')
def tpl_catalog():
    return tpledit.catalog(TPLS)

@app.post('/api/tpl-keys/suggest')
def tpl_keys_suggest(body: dict = Body(...)):
    """依標籤建議 key。body: {rois: {目前 key: {label, type}}, terms?: {中文詞: 片段}（臨時，不存檔）}。"""
    rois = body.get('rois') or {}
    if not isinstance(rois, dict): raise HTTPException(400, 'rois 必須是物件')
    return dict(results=keynames.suggest(rois, TPLS, body.get('terms') or {}))

@app.get('/api/tpl-keys/terms')
def tpl_keys_terms():
    return [dict(term=k, frag=f, source=s) for k, (f, s) in sorted(keynames.vocabulary(TPLS).items())]

@app.put('/api/tpl-keys/terms')
def tpl_keys_terms_put(request: Request, body: dict = Body(...)):
    """存使用者命名的詞：{中文詞: 片段}，片段空字串＝刪除。"""
    _admin(request)
    try: keynames.save_terms({str(k): str(v or '').strip() for k, v in (body.get('terms') or {}).items()})
    except ValueError as e: raise HTTPException(400, str(e))
    return tpl_keys_terms()

@app.get('/api/events')
def events():
    """新批次可選的法會：每場法會列出它的現行模板。未標法會的現行模板另列，選不到、需先補上。"""
    ev = {}
    for t in TPLS:
        if not t.active or not t.event_key: continue
        e = ev.setdefault(t.event_key, dict(key=t.event_key, label=formtpl.event_label(t.event), event=t.event, templates=[]))
        e['templates'].append(dict(id=t.id, name=t.name, version=t.version, samples=len(tpledit.template_samples(t.id))))
    out = sorted(ev.values(), key=lambda e: (-e['event']['year'], e['event']['type'], e['event'].get('session', '')))
    return dict(events=out, untagged=[dict(id=t.id, name=t.name, version=t.version) for t in TPLS if t.active and not t.event_key])

@app.put('/api/templates/{tid}/event')
def tpl_set_event(tid: str, request: Request, body: dict = Body(...)):
    _admin(request); _tpl(tid)
    ev = _draft_call(tpledit.set_template_event, tid, body, TPLS)
    _reload_templates()
    return dict(event=ev, event_key=formtpl.event_key(ev), event_label=formtpl.event_label(ev))

def _no_running(what):
    if any(RUNNER.current.values()): raise HTTPException(409, f'有批次執行中，請等它結束再{what}（避免同一批次前後用到不同模板集）')

@app.put('/api/templates/{tid}/name')
def tpl_rename(tid: str, request: Request, body: dict = Body(...)):
    _admin(request); _tpl(tid)
    name = _draft_call(tpledit.rename_template, tid, body.get('name'), TPLS)
    _reload_templates()
    return dict(name=name)

@app.delete('/api/templates/{tid}')
def tpl_delete(tid: str, request: Request, purge: bool = False):
    """預設軟刪除（可復原）；purge=true 永久刪除已軟刪除、且沒有紀錄用過的模板。"""
    _admin(request); _tpl(tid); _no_running('刪除模板')
    if purge:
        used = [j['id'] for j in STORE.list_jobs() if any(r.get('template_id') == tid for r in STORE.list_recs(j['id']))]
        _draft_call(tpledit.purge_template, tid, TPLS, used)
        _reload_templates(); return dict(ok=True, purged=True)
    restored = _draft_call(tpledit.delete_template, tid, TPLS)
    _reload_templates(); return dict(ok=True, reactivated=restored)

@app.post('/api/templates/{tid}/restore')
def tpl_restore(tid: str, request: Request):
    _admin(request); _tpl(tid); _no_running('復原模板')
    retired = _draft_call(tpledit.restore_template, tid, TPLS)
    _reload_templates(); return dict(ok=True, retired=retired)

@app.get('/api/templates/{tid}/samples')
def tpl_samples(tid: str):
    _tpl(tid); return dict(samples=tpledit.template_samples(tid))

@app.post('/api/templates/{tid}/samples')
async def tpl_add_samples(tid: str, request: Request, files: List[UploadFile] = File(...)):
    _admin(request); t = _tpl(tid)
    return dict(results=tpledit.add_template_samples(t, await _pages(files)))

@app.get('/api/templates/{tid}/samples/{name}')
def tpl_sample_file(tid: str, name: str):
    _tpl(tid); p = _draft_call(tpledit.safe_sample_path, tpledit.SAMPLES / tid, name)
    if not p.exists(): raise HTTPException(404)
    return FileResponse(p)

@app.delete('/api/templates/{tid}/samples/{name}')
def tpl_delete_sample(tid: str, name: str, request: Request):
    _admin(request); _tpl(tid)
    _draft_call(tpledit.delete_sample, _draft_call(tpledit.safe_sample_path, tpledit.SAMPLES / tid, name))
    return dict(ok=True)

@app.get('/api/tpl-drafts')
def drafts_list():
    return tpledit.list_drafts()

@app.post('/api/tpl-drafts')
async def drafts_create(request: Request, file: UploadFile = File(...), base: str = Form(''), supersede: bool = Form(False),
                        page: int = Form(1), name: str = Form(''), event_type: str = Form(''), event_year: str = Form(''),
                        event_session: str = Form('')):
    """上傳一張樣本頁（最好空白表）建立草稿。base=起始模板 id；supersede=true 表示這是 base 的新版
       （發佈後 base 停用）；否則是新法會／新年度的表，識別區要重新框。"""
    _admin(request)
    b = _tpl(base) if base else None
    if supersede and not b: raise HTTPException(400, '取代舊版需要指定起始模板')
    if b and supersede and not b.active: raise HTTPException(400, f'{b.id} 已停用，不能再被取代')
    (_, img), = await _pages([file], max(1, page))
    year = int(event_year) if event_year.strip().isdigit() else None
    d = _draft_call(tpledit.create, img, base=b, supersedes=b if supersede else None,
                    event=dict(type=event_type.strip(), year=year, session=event_session.strip()), name=name.strip())
    return tpledit.public(d)

@app.get('/api/tpl-drafts/{did}')
def drafts_get(did: str):
    d = _draft_call(tpledit.load, did)
    err, warn = tpledit.lint(d['template'], TPLS, for_publish=True)
    return tpledit.public(d) | dict(lint_errors=err, warnings=warn)

@app.get('/api/tpl-drafts/{did}/image')
def drafts_image(did: str):
    _draft_call(tpledit.load, did)
    return FileResponse(tpledit.DRAFTS / did / 'ref.png')

@app.put('/api/tpl-drafts/{did}')
def drafts_update(did: str, request: Request, body: dict = Body(...)):
    _admin(request)
    d, err, warn = _draft_call(tpledit.update, did, body, TPLS)
    return tpledit.public(d) | dict(lint_errors=err, warnings=warn)

@app.post('/api/tpl-drafts/{did}/anchor')
def drafts_anchor(did: str, request: Request, body: dict = Body(...)):
    """body: {x0, x1, rows:[y...], unit_row: y, opts?: {min_rows, snap_tol, outer_alts, above_lines}}（參考影像像素）"""
    _admin(request)
    try: args = (float(body['x0']), float(body['x1']), list(body['rows']), float(body['unit_row']))
    except (KeyError, TypeError, ValueError): raise HTTPException(400, '需要 x0、x1、rows、unit_row')
    return tpledit.public(_draft_call(tpledit.set_anchor, did, *args, opts=body.get('opts')))

@app.post('/api/tpl-drafts/{did}/samples')
async def drafts_add_samples(did: str, request: Request, files: List[UploadFile] = File(...)):
    _admin(request); _draft_call(tpledit.load, did)
    return dict(results=_draft_call(tpledit.add_draft_samples, did, await _pages(files)))

@app.get('/api/tpl-drafts/{did}/samples/{name}')
def drafts_sample_file(did: str, name: str):
    _draft_call(tpledit.load, did)
    p = _draft_call(tpledit.safe_sample_path, tpledit.DRAFTS / did / 'samples', name)
    if not p.exists(): raise HTTPException(404)
    return FileResponse(p)

@app.delete('/api/tpl-drafts/{did}/samples/{name}')
def drafts_delete_sample(did: str, name: str, request: Request):
    _admin(request); _draft_call(tpledit.load, did)
    _draft_call(tpledit.delete_sample, _draft_call(tpledit.safe_sample_path, tpledit.DRAFTS / did / 'samples', name))
    return dict(ok=True)

@app.get('/api/tpl-ai/engines')
def tpl_ai_engines():
    """「AI 建議欄位」可用的模型：雲端（OpenRouter）與本機 Ollama。"""
    import httpx
    base, model = S.get('ollama_base_url'), S.get('ollama_model')
    try:
        tags = [m.get('name') for m in httpx.get(base.rstrip('/') + '/api/tags', timeout=2).json().get('models', [])]
        ol = None if model in tags or f'{model}:latest' in tags else f'Ollama 沒有模型 {model}（ollama pull {model}）'
    except Exception:
        ol = f'連不到本機 Ollama（{base}）'
    strict = S.get('privacy_level') == 'strict'
    cw = '此設定檔（--engine local）不使用雲端' if S.profile == 'local' else CLOUD.why_unavailable()
    if not cw and strict: cw = '隱私等級為「強化」：整頁影像不外送'
    return dict(cloud=dict(model=S.get('cloud_model'), unavailable=cw, zdr=bool(S.get('cloud_zdr'))),
                ollama=dict(model=model, unavailable=ol))

@app.post('/api/tpl-drafts/{did}/ai-suggest')
def drafts_ai_suggest(did: str, request: Request, body: dict = Body(...)):
    """AI 建議其餘欄位（只送遮蔽後的參考影像）。body: {engine: cloud|ollama}。不改草稿，只回傳建議。"""
    _admin(request)
    try: return _draft_call(fieldsuggest.suggest, did, TPLS, S, None if S.profile == 'local' else CLOUD, body.get('engine') or 'cloud')
    except fieldsuggest.SuggestError as e: raise HTTPException(400, str(e))
    except CloudError as e: raise HTTPException(502, str(e))

@app.post('/api/tpl-drafts/{did}/test')
def drafts_test(did: str, request: Request):
    _admin(request)
    return _draft_call(tpledit.run_test, did, TPLS)

@app.post('/api/tpl-drafts/{did}/publish')
def drafts_publish(did: str, request: Request, body: dict = Body(...)):
    _admin(request)
    _no_running('發佈')
    res = _draft_call(tpledit.publish, did, (body.get('id') or '').strip(), TPLS)
    _reload_templates()
    return res

@app.delete('/api/tpl-drafts/{did}')
def drafts_delete(did: str, request: Request):
    _admin(request); _draft_call(tpledit.delete, did); return dict(ok=True)

# ── 清除 ───────────────────────────────────────────────────
@app.post('/api/purge')
def purge(body: dict = Body(...)):
    if body.get('confirm') != 'DELETE': raise HTTPException(400, '需要 confirm=DELETE')
    if any(RUNNER.current.values()): raise HTTPException(409, '有批次執行中，請先取消')
    STORE.purge_all(); return dict(ok=True)


app.mount('/static', StaticFiles(directory=str(STATIC)), name='static')


def main(argv=None):
    ap = argparse.ArgumentParser(description='法會捐款表辨識 — 地端 / 雲端 雙版本應用程式')
    ap.add_argument('--engine', choices=PROFILES, default=os.environ.get('OCR_ENGINE', 'both'),
                    help='local=地端版（OvisOCR2）；cloud=雲端版（OpenRouter Gemini）；both=評測版')
    ap.add_argument('--port', type=int, default=int(os.environ.get('PORT', 8765)))
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--open', action='store_true', help='啟動後開啟瀏覽器')
    a = ap.parse_args(argv)
    init(a.engine)
    import uvicorn
    url = f'http://{a.host}:{a.port}'
    print(f'法會捐款表辨識 {VERSION}  版本={a.engine}  資料夾={DATA}\n→ {url}')
    if a.open: threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=a.host, port=a.port, log_level='warning')
