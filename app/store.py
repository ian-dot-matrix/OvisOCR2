# -*- coding: utf-8 -*-
"""儲存層：純 JSON 檔 + 目錄，肉眼可查、可整批刪除。
   data/jobs/<job>/job.json、data/jobs/<job>/<rec>/{result.json,image.png,payload.png,crops/}
   永遠不存原始上傳檔：對位成功即以遮蔽版取代，失敗即刪除。"""
import json, os, shutil, threading, time, uuid, glob
from pathlib import Path
from .config import DATA

JOBS = DATA / 'jobs'
GT   = DATA / 'gt'


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def _write_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), 'utf-8')
    os.replace(tmp, path)


class Store:
    def __init__(self):
        JOBS.mkdir(parents=True, exist_ok=True); GT.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.jobs = {}
        self._load()

    def _load(self):
        for p in sorted(JOBS.glob('*/job.json')):
            try:
                j = json.loads(p.read_text('utf-8'))
                if j.get('status') == 'running': j['status'] = 'interrupted'
                self.jobs[j['id']] = j
            except Exception:
                pass
        # 上次未處理完的暫存原檔一律清掉（含未遮蔽影像）
        for st in JOBS.glob('*/staged'):
            shutil.rmtree(st, ignore_errors=True)

    # ── jobs ───────────────────────────────────────────────
    def new_job(self, **meta):
        jid = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:4]
        job = dict(id=jid, created_at=now_iso(), status='queued', records=[], progress=dict(done=0, total=0),
                   totals=dict(cost_usd=0.0, elapsed_s=0.0, needs_review=0, rejected=0, confirmed=0), **meta)
        with self._lock:
            self.jobs[jid] = job; self.save_job(job)
        return job

    def save_job(self, job):
        with self._lock:
            _write_json(JOBS / job['id'] / 'job.json', job)

    def get_job(self, jid):
        return self.jobs.get(jid)

    def list_jobs(self):
        return sorted(self.jobs.values(), key=lambda j: j['created_at'], reverse=True)

    def delete_job(self, jid):
        with self._lock:
            self.jobs.pop(jid, None)
            shutil.rmtree(JOBS / jid, ignore_errors=True)

    def job_dir(self, jid): return JOBS / jid
    def rec_dir(self, jid, rid): return JOBS / jid / rid
    def staged_path(self, jid, rid, ext='png'): return JOBS / jid / 'staged' / f'{rid}.{ext.lstrip(".")}'

    # ── records ────────────────────────────────────────────
    def save_rec(self, rec):
        _write_json(self.rec_dir(rec['job_id'], rec['rec_id']) / 'result.json', rec)

    def get_rec(self, jid, rid):
        p = self.rec_dir(jid, rid) / 'result.json'
        if not p.exists(): return None
        return json.loads(p.read_text('utf-8'))

    def list_recs(self, jid):
        job = self.jobs.get(jid)
        if not job: return []
        out = []
        for rid in job['records']:
            r = self.get_rec(jid, rid)
            if r: out.append(r)
        return out

    def recount(self, job):
        """從磁碟上的 record 重算 job 統計（覆核確認後也會呼叫）。"""
        recs = self.list_recs(job['id'])
        t = job['totals']
        t['needs_review'] = sum(1 for r in recs if r.get('status') == 'OK' and r.get('needs_review') and not (r.get('review') or {}).get('confirmed'))
        t['rejected']     = sum(1 for r in recs if r.get('status') == 'REJECTED')
        t['other_event']  = sum(1 for r in recs if r.get('status') == 'REJECTED' and r.get('other_event'))
        t['confirmed']    = sum(1 for r in recs if (r.get('review') or {}).get('confirmed'))
        t['errors']       = sum(1 for r in recs if r.get('status') == 'ERROR')
        t['cost_usd']     = round(sum((r.get('cloud') or {}).get('cost_usd', 0) for r in recs), 6)
        t['elapsed_s']    = round(sum(r.get('elapsed_s', 0) for r in recs), 1)
        done = [r for r in recs if r.get('status') in ('OK', 'REJECTED', 'ERROR')]
        job['progress']['done'] = len(done)
        self.save_job(job)
        return job

    # ── ground truth ───────────────────────────────────────
    def save_gt(self, name, obj):
        safe = ''.join(ch for ch in name if ch.isalnum() or ch in '-_.') or 'gt'
        if not safe.endswith('.json'): safe += '.json'
        _write_json(GT / safe, obj); return safe

    def list_gt(self):
        out = []
        for p in sorted(GT.glob('*.json')):
            try:
                d = json.loads(p.read_text('utf-8'))
                out.append(dict(name=p.name, records=len([k for k in d if not k.startswith('_')]),
                                mtime=time.strftime('%Y-%m-%d %H:%M', time.localtime(p.stat().st_mtime))))
            except Exception:
                pass
        return out

    def get_gt(self, name):
        p = GT / name
        return json.loads(p.read_text('utf-8')) if p.exists() else None

    def delete_gt(self, name):
        p = GT / name
        if p.exists(): p.unlink()

    # ── 保存期限 / 全部清除 ─────────────────────────────────
    def cleanup(self, retention_days):
        if not retention_days or retention_days <= 0: return 0
        cutoff = time.time() - retention_days * 86400; n = 0
        for j in list(self.jobs.values()):
            p = JOBS / j['id'] / 'job.json'
            if p.exists() and p.stat().st_mtime < cutoff and j.get('status') != 'running':
                self.delete_job(j['id']); n += 1
        return n

    def purge_all(self):
        with self._lock:
            self.jobs.clear()
            shutil.rmtree(JOBS, ignore_errors=True); shutil.rmtree(GT, ignore_errors=True)
            JOBS.mkdir(parents=True, exist_ok=True); GT.mkdir(parents=True, exist_ok=True)

    def disk_usage(self):
        total = 0
        for p in DATA.rglob('*'):
            if p.is_file(): total += p.stat().st_size
        return total
