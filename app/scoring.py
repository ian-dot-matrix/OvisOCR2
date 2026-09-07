# -*- coding: utf-8 -*-
"""評測：以人工登錄結果（真值檔）或覆核確認值為基準，算四個指標：
   精準度（欄位級正確率、靜默錯誤、需覆核比例）、速度、成本、以及供安全性討論的外送資訊。
   關鍵口徑沿用 tests/score.py：靜默錯誤 = 答錯且沒被旗標攔下。"""
import csv, io, json, re, statistics, sys
from .config import SRC
if str(SRC) not in sys.path: sys.path.insert(0, str(SRC))
import fields as F     # noqa: E402

CLEAN = ('ok', 'empty', 'reconciled')
OOF = '__OUT_OF_FRAME__'
AMT = ('wan', 'qian', 'bai', 'shi', 'yuan')
CHK = {'chk_18': ('18', '延壽'), 'chk_17': ('17', '吉祥'), 'chk_16': ('16', '福壽'), 'chk_15': ('15', '如意'), 'chk_other': ('其它', '其他', 'other')}

ALIASES = {
    'file': ['file', 'filename', '檔名', '檔案', '檔案名稱', '影像'],
    'date': ['date', '日期'], 'date_year': ['date_year', '民國年', '年'], 'date_month': ['date_month', '月'], 'date_day': ['date_day', '日'],
    'amount': ['amount', 'total', '金額', '自由樂捐總額', '總額', '樂捐金額'],
    'amt_wan': ['amt_wan', '萬'], 'amt_qian': ['amt_qian', '仟', '千'], 'amt_bai': ['amt_bai', '佰', '百'], 'amt_shi': ['amt_shi', '拾', '十'], 'amt_yuan': ['amt_yuan', '元'],
    'form_no': ['form_no', '原樂捐表編號', '樂捐表編號', '編號'], 'hdr_annot': ['hdr_annot', '表頭加註編號', '加註編號'],
    'neitan': ['neitan', '內壇', '內壇類別', '內壇功德主類別', '功德主類別', '類別'],
    'chk_18': ['chk_18'], 'chk_17': ['chk_17'], 'chk_16': ['chk_16'], 'chk_15': ['chk_15'], 'chk_other': ['chk_other'],
    'other_txt': ['other_txt', '其它內容', '其它', '其他'],
    'name1': ['name1', '功德主姓名1', '功德主1', '姓名1'], 'name2': ['name2', '功德主姓名2', '功德主2', '姓名2'],
    'yankou': ['yankou', '燄口齋堂數', '焰口齋堂數', '堂數', '外壇堂數'], 'waitan': ['waitan', '外壇功德主', '外壇'],
    'donor_name': ['donor_name', '捐款人姓名', '捐款人', '姓名'],
}
_ALIAS_LOOKUP = {a.lower(): k for k, al in ALIASES.items() for a in al}

TEMPLATE_HEADERS = ['檔名', '民國年', '月', '日', '原樂捐表編號', '內壇類別', '其它內容', '功德主姓名1', '功德主姓名2',
                    '燄口齋堂數', '外壇功德主', '自由樂捐總額', '捐款人姓名']
TEMPLATE_EXAMPLE = ['scan_0001.png', '115', '8', '1', '2026801705', '18', '', '吳尚陽', '黃新貽', '', '', '150000', '吳尚陽']


def file_key(name):
    n = (name or '').strip().lower()
    n = re.sub(r'#p\d+$', lambda m: m.group(0), n)
    return re.sub(r'\.(png|jpe?g|pdf|heic|heif|webp|tiff?)$', '', n)


# ── 正規化與比對 ─────────────────────────────────────────────
def _to_int(v):
    if v is None or isinstance(v, bool): return None
    if isinstance(v, (int, float)): return int(v)
    s = re.sub(r'[^\d\-]', '', str(v))
    return int(s) if s.lstrip('-').isdigit() else None

def _to_bool(v):
    if isinstance(v, bool): return v
    if v is None: return None
    s = str(v).strip().lower()
    if s in ('1', 'true', 'y', 'yes', 'v', '✓', '✔', '是', '有', '勾', 'x', '☑'): return True
    if s in ('0', 'false', 'n', 'no', '否', '無', '', '☐'): return False
    return None

def _serials(v):
    if v is None: return ()
    if isinstance(v, list): items = [str(x) for x in v]
    else: items = re.findall(r'\d{6,}', str(v))
    return tuple(sorted(set(items)))

def norm(v, ftype):
    if v == OOF: return OOF
    if ftype == 'checkbox': return _to_bool(v)
    if ftype in ('digits', 'cjk_num'):
        i = _to_int(v)
        return None if (i is None or (ftype == 'cjk_num' and i == 0)) else i
    if ftype == 'serial': return _serials(v) or None
    if v is None: return None
    if isinstance(v, list): v = ' '.join(map(str, v))
    s = F.to_trad(str(v)).replace(' ', '').replace('　', '').strip()
    return s or None

def equal(want, got, ftype, status):
    if want == OOF: return status == 'out_of_frame'
    w, g = norm(want, ftype), norm(got, ftype)
    return w == g

def roc_date(v):
    """接受 115年8月1日 / 115/8/1 / 2026-08-01 / 20260801 → '115年8月1日'"""
    if v is None: return None
    s = str(v).strip()
    m = re.match(r'^(\d{2,3})\D+(\d{1,2})\D+(\d{1,2})\D*$', s)
    if m:
        y, mo, d = map(int, m.groups())
        if y > 1911: y -= 1911
        return f'{y}年{mo}月{d}日'
    m = re.match(r'^(\d{4})(\d{2})(\d{2})$', s)
    if m:
        y, mo, d = map(int, m.groups()); return f'{y-1911}年{mo}月{d}日'
    return s or None


# ── 真值匯入 ────────────────────────────────────────────────
def parse_gt(filename, data: bytes):
    """回傳 {file_key: {'file':原名,'fields':{...},'date':str|None,'amount':int|None}}"""
    text = data.decode('utf-8-sig', errors='replace')
    if filename.lower().endswith('.json'):
        raw = json.loads(text); out = {}
        for fn, g in raw.items():
            if fn.startswith('_'): continue
            out[file_key(fn)] = dict(file=fn, fields=g.get('fields', {}), date=roc_date(g.get('date')), amount=_to_int(g.get('amount')),
                                     serials_expected=g.get('serials_expected'))
        return out
    dialect = csv.excel_tab if text.count('\t') > text.count(',') else csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows: return {}
    header = [_ALIAS_LOOKUP.get(h.strip().lower(), h.strip()) for h in rows[0]]
    out = {}
    for r in rows[1:]:
        if not any(x.strip() for x in r): continue
        row = {header[i]: r[i].strip() for i in range(min(len(header), len(r)))}
        fn = row.get('file') or ''
        if not fn: continue
        f = {}
        for k in ('date_year', 'date_month', 'date_day', 'yankou', 'amt_wan', 'amt_qian', 'amt_bai', 'amt_shi', 'amt_yuan'):
            if k in row and row[k] != '': f[k] = _to_int(row[k])
        for k in ('form_no', 'hdr_annot'):
            if k in row: f[k] = list(_serials(row[k]))
        for k in ('other_txt', 'name1', 'name2', 'waitan', 'donor_name'):
            if k in row: f[k] = row[k] or None
        for k in CHK:
            if k in row and row[k] != '': f[k] = _to_bool(row[k])
        if 'neitan' in row:
            sel = row['neitan']
            for k, tags in CHK.items():
                f[k] = any(t in sel for t in tags)
        amt = _to_int(row.get('amount')) if row.get('amount') else None
        if amt is None and all(f.get(f'amt_{p}') is not None for p in AMT):
            amt = f['amt_wan'] * 10000 + f['amt_qian'] * 1000 + f['amt_bai'] * 100 + f['amt_shi'] * 10 + f['amt_yuan']
        date = roc_date(row.get('date')) if row.get('date') else None
        if date is None and all(f.get(k) is not None for k in ('date_year', 'date_month', 'date_day')):
            date = f'{f["date_year"]}年{f["date_month"]}月{f["date_day"]}日'
        out[file_key(fn)] = dict(file=fn, fields=f, date=date, amount=amt)
    return out


def gt_template_csv():
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(TEMPLATE_HEADERS); w.writerow(TEMPLATE_EXAMPLE)
    return '﻿' + buf.getvalue()


def gt_from_review(rec):
    """覆核確認值作為基準：只比較有被確認的欄位。"""
    rv = (rec.get('review') or {})
    if not rv.get('confirmed') or not rv.get('values'): return None
    v = rv['values']
    f = {k: v[k] for k in v if k in rec.get('fields', {})}
    date = None
    if all(v.get(k) not in (None, '') for k in ('date_year', 'date_month', 'date_day')):
        date = f'{_to_int(v["date_year"])}年{_to_int(v["date_month"])}月{_to_int(v["date_day"])}日'
    amt = None
    if all(v.get(f'amt_{p}') not in (None, '') for p in AMT):
        amt = sum(_to_int(v[f'amt_{p}']) * m for p, m in zip(AMT, (10000, 1000, 100, 10, 1)))
    return dict(file=rec['file'], fields=f, date=date, amount=amt)


# ── 計分 ───────────────────────────────────────────────────
def score_job(job, recs, gt_map=None, mode='gt', settings=None):
    usd_twd = float(settings.get('usd_twd')) if settings else 32.5
    annual = int(settings.get('annual_volume')) if settings else 13000
    ok_recs = [r for r in recs if r.get('status') == 'OK']
    m = dict(job_id=job['id'], name=job.get('name'), engine=job['engine'], privacy=job.get('privacy'),
             n_records=len(recs), n_ok=len(ok_recs),
             n_rejected=sum(1 for r in recs if r.get('status') == 'REJECTED'),
             n_error=sum(1 for r in recs if r.get('status') == 'ERROR'),
             matched=0, fields_total=0, correct=0, wrong_flagged=0, wrong_silent=0,
             records_need_review=sum(1 for r in ok_recs if r.get('needs_review')),
             fields_flagged=0, fields_all=0, per_field={}, errors=[])
    for r in ok_recs:
        for k, f in r['fields'].items():
            m['fields_all'] += 1
            conf = f.get('confidence'); conf = 1.0 if conf is None else conf
            if f['status'] not in CLEAN or conf < 1.0: m['fields_flagged'] += 1
    # 速度
    el = [r.get('elapsed_s') for r in ok_recs if r.get('elapsed_s')]
    m['mean_elapsed_s'] = round(statistics.mean(el), 1) if el else None
    m['median_elapsed_s'] = round(statistics.median(el), 1) if el else None
    wall = None
    if job.get('started_at') and job.get('finished_at'):
        import time as _t
        f = lambda s: _t.mktime(_t.strptime(s, '%Y-%m-%dT%H:%M:%S'))
        wall = max(1.0, f(job['finished_at']) - f(job['started_at']))
    m['wall_s'] = round(wall, 1) if wall else None
    done = len([r for r in recs if r.get('status') in ('OK', 'REJECTED', 'ERROR')])
    m['throughput_per_hour'] = round(done / wall * 3600, 1) if wall and done else (round(3600 / m['mean_elapsed_s'], 1) if m['mean_elapsed_s'] else None)
    # 成本
    cost = sum((r.get('cloud') or {}).get('cost_usd', 0) for r in ok_recs)
    m['cost_usd'] = round(cost, 4)
    m['cost_per_form_usd'] = round(cost / len(ok_recs), 5) if ok_recs else 0.0
    m['cost_per_form_twd'] = round(m['cost_per_form_usd'] * usd_twd, 3)
    m['annual_twd'] = round(m['cost_per_form_twd'] * annual)
    m['tokens'] = dict(prompt=sum((r.get('cloud') or {}).get('prompt_tokens', 0) for r in ok_recs),
                       completion=sum((r.get('cloud') or {}).get('completion_tokens', 0) for r in ok_recs))
    # 外送資訊（安全性討論用）
    m['sent_to_cloud'] = sum(1 for r in ok_recs if (r.get('privacy') or {}).get('sent_to_cloud'))
    m['providers'] = sorted({(r.get('cloud') or {}).get('provider') for r in ok_recs if (r.get('cloud') or {}).get('provider')})
    # 覆核修正（不需真值也能看）
    m['confirmed'] = sum(1 for r in ok_recs if (r.get('review') or {}).get('confirmed'))
    m['corrected_fields'] = sum(len((r.get('review') or {}).get('changed') or []) for r in ok_recs)

    # 精準度
    for r in ok_recs:
        g = gt_map.get(file_key(r['file'])) if mode == 'gt' and gt_map else gt_from_review(r)
        if not g: continue
        m['matched'] += 1
        for k, want in (g.get('fields') or {}).items():
            f = r['fields'].get(k)
            if f is None: continue
            got, st = f.get('value'), f.get('status')
            conf = f.get('confidence'); conf = 1.0 if conf is None else conf
            _tally(m, k, f['label'], want, got, st, equal(want, got, f['type'], st), st in CLEAN and conf >= 1.0, r['file'])
        if g.get('date') is not None:
            got = (r.get('date') or {}).get('roc'); st = 'ok' if (r.get('date') or {}).get('confidence', 0) >= 1.0 else 'low'
            _tally(m, 'date', '日期（整體）', g['date'], got, st, roc_date(got) == g['date'], st == 'ok', r['file'])
        if g.get('amount') is not None:
            got = (r.get('amount') or {}).get('total'); st = 'ok' if (r.get('amount') or {}).get('confidence', 0) >= 1.0 else 'low'
            _tally(m, 'amount', '金額（整體）', g['amount'], got, st, got == g['amount'], st == 'ok', r['file'])
    m['accuracy'] = round(m['correct'] / m['fields_total'] * 100, 1) if m['fields_total'] else None
    m['silent_rate'] = round(m['wrong_silent'] / m['fields_total'] * 100, 2) if m['fields_total'] else None
    m['review_rate'] = round(m['records_need_review'] / len(ok_recs) * 100, 1) if ok_recs else None
    m['field_flag_rate'] = round(m['fields_flagged'] / m['fields_all'] * 100, 1) if m['fields_all'] else None
    for pf in m['per_field'].values():
        pf['accuracy'] = round(pf['correct'] / pf['n'] * 100, 1) if pf['n'] else None
    m['errors'].sort(key=lambda e: (e['kind'] != 'silent', e['file']))
    return m


def _tally(m, k, label, want, got, st, good, clean, file):
    pf = m['per_field'].setdefault(k, dict(label=label, n=0, correct=0, flagged=0, silent=0))
    m['fields_total'] += 1; pf['n'] += 1
    if good:
        m['correct'] += 1; pf['correct'] += 1; return
    if clean:
        m['wrong_silent'] += 1; pf['silent'] += 1; kind = 'silent'
    else:
        m['wrong_flagged'] += 1; pf['flagged'] += 1; kind = 'flagged'
    m['errors'].append(dict(file=file, field=k, label=label, want=_show(want), got=_show(got), status=st, kind=kind))


def _show(v):
    if v is None or v == [] or v == '': return '（空白）'
    if v is True: return '已勾選'
    if v is False: return '未勾選'
    if isinstance(v, list): return '、'.join(map(str, v))
    return str(v)
