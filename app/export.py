# -*- coding: utf-8 -*-
"""匯出：以覆核確認值為準（未確認者用辨識值並標記），輸出 CSV（UTF-8 BOM，Excel 直接開）或 JSON。
   身分證字號不在任何輸出中。"""
import csv, io, json
from .scoring import _to_int, ILL, TAGS

ILL_TXT = '（無法辨識）'

AMT = ('wan', 'qian', 'bai', 'shi', 'yuan')
COLS = ['批次', '檔名', '引擎', '覆核狀態', '日期(民國)', '日期(西元)', '原樂捐表編號', '表頭加註編號', '內壇類別', '其它內容',
        '功德主姓名1', '功德主姓名2', '燄口齋堂數', '外壇功德主', '自由樂捐總額', '萬', '仟', '佰', '拾', '元',
        '捐款人姓名', '無法辨識欄位', '異常標記', '需確認欄位', '系統旗標', '雲端費用USD', '處理秒數', '拒收原因']
CHK_LABEL = {'chk_18': '18.延壽功德主', 'chk_17': '17.吉祥功德主', 'chk_16': '16.福壽功德主', 'chk_15': '15.如意功德主', 'chk_other': '其它'}


def effective(rec):
    """回傳這筆最終應採用的值：已確認 → 覆核值；否則 → 辨識值。"""
    fl = rec.get('fields') or {}
    rv = rec.get('review') or {}
    vals = {k: f.get('value') for k, f in fl.items()}
    confirmed = bool(rv.get('confirmed') and rv.get('values'))
    if confirmed:
        for k, v in rv['values'].items():
            if k in fl or k.startswith(('chk_', 'amt_', 'date_')) or k in ('name1', 'name2', 'waitan', 'donor_name', 'yankou', 'form_no', 'hdr_annot', 'other_txt'):
                vals[k] = v
    y, mo, d = (_to_int(vals.get('date_year')), _to_int(vals.get('date_month')), _to_int(vals.get('date_day')))
    roc = f'{y}年{mo}月{d}日' if None not in (y, mo, d) else None
    greg = f'{y+1911:04d}-{mo:02d}-{d:02d}' if None not in (y, mo, d) and 1 <= mo <= 12 and 1 <= d <= 31 else None
    parts = {p: _to_int(vals.get(f'amt_{p}')) for p in AMT}
    total = sum((parts[p] or 0) * m for p, m in zip(AMT, (10000, 1000, 100, 10, 1))) if any(v is not None for v in parts.values()) else None
    # 覆核標為「無法辨識」的欄位：值一律當 None，另以 illegible 列出（不可與「原件空白」混為一談）
    ill = [k for k, v in vals.items() if v == ILL]
    for k in ill: vals[k] = None
    if any(k in ill for k in ('date_year', 'date_month', 'date_day')): roc = greg = None
    else:
        y, mo, d = (_to_int(vals.get('date_year')), _to_int(vals.get('date_month')), _to_int(vals.get('date_day')))
        roc = f'{y}年{mo}月{d}日' if None not in (y, mo, d) else None
        greg = f'{y+1911:04d}-{mo:02d}-{d:02d}' if None not in (y, mo, d) and 1 <= mo <= 12 and 1 <= d <= 31 else None
    parts = {p: _to_int(vals.get(f'amt_{p}')) for p in AMT}
    total = sum((parts[p] or 0) * m for p, m in zip(AMT, (10000, 1000, 100, 10, 1))) if any(v is not None for v in parts.values()) else None
    if any(f'amt_{p}' in ill for p in AMT): total = None
    sel = [CHK_LABEL[k] for k in CHK_LABEL if vals.get(k)]
    tags = {k: ts for k, ts in (rv.get('tags') or {}).items() if k in fl}   # 異常標記與確認與否無關，草稿也保留
    return dict(values=vals, confirmed=confirmed, date_roc=roc, date_greg=greg, amount=total, parts=parts, neitan=sel, illegible=ill, tags=tags)


def _s(v):
    if v is None: return ''
    if isinstance(v, list): return ' '.join(map(str, v))
    if isinstance(v, bool): return '1' if v else '0'
    return str(v)


def rows_for(job, recs):
    out = []
    for r in recs:
        if r.get('status') != 'OK':
            out.append({c: '' for c in COLS} | {'批次': job.get('name') or job['id'], '檔名': r['file'], '引擎': job['engine'],
                                                '覆核狀態': '拒收' if r.get('status') == 'REJECTED' else '錯誤', '拒收原因': r.get('reason', '')})
            continue
        e = effective(r); v = e['values']; ill = set(e['illegible'])
        s = lambda k: ILL_TXT if k in ill else _s(v.get(k))
        p = lambda q: ILL_TXT if f'amt_{q}' in ill else _s(e['parts'][q])
        date_ill = bool(ill & {'date_year', 'date_month', 'date_day'}); amt_ill = any(f'amt_{q}' in ill for q in AMT)
        neitan = '、'.join(e['neitan'] + ([ILL_TXT] if ill & set(CHK_LABEL) else []))
        need = [f['label'] for k, f in r['fields'].items() if f['status'] not in ('ok', 'empty', 'reconciled') or (f.get('confidence') or 1) < 1.0]
        out.append({
            '批次': job.get('name') or job['id'], '檔名': r['file'], '引擎': job['engine'],
            '覆核狀態': '已確認' if e['confirmed'] else ('待覆核' if r.get('needs_review') else '未確認(全部通過)'),
            '日期(民國)': ILL_TXT if date_ill else e['date_roc'] or '', '日期(西元)': ILL_TXT if date_ill else e['date_greg'] or '',
            '原樂捐表編號': s('form_no'), '表頭加註編號': s('hdr_annot'),
            '內壇類別': neitan, '其它內容': s('other_txt'),
            '功德主姓名1': s('name1'), '功德主姓名2': s('name2'),
            '燄口齋堂數': s('yankou'), '外壇功德主': s('waitan'),
            '自由樂捐總額': ILL_TXT if amt_ill else '' if e['amount'] is None else str(e['amount']),
            '萬': p('wan'), '仟': p('qian'), '佰': p('bai'), '拾': p('shi'), '元': p('yuan'),
            '捐款人姓名': s('donor_name'),
            '無法辨識欄位': '、'.join(r['fields'][k]['label'] for k in e['illegible'] if k in r['fields']),
            '異常標記': '；'.join(f"{r['fields'][k]['label']}:{'、'.join(TAGS.get(t, t) for t in ts)}" for k, ts in e['tags'].items()),
            '需確認欄位': '、'.join(need), '系統旗標': ' | '.join(r.get('flags') or []),
            '雲端費用USD': _s((r.get('cloud') or {}).get('cost_usd', '')), '處理秒數': _s(r.get('elapsed_s')), '拒收原因': '',
        })
    return out


def to_csv(rows):
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=COLS); w.writeheader()
    for r in rows: w.writerow(r)
    return '﻿' + buf.getvalue()


def to_json(job, recs):
    out = []
    for r in recs:
        if r.get('status') != 'OK':
            out.append(dict(job=job['id'], file=r['file'], status=r.get('status'), reason=r.get('reason'))); continue
        e = effective(r)
        out.append(dict(job=job['id'], file=r['file'], engine=job['engine'], confirmed=e['confirmed'],
                        date_roc=e['date_roc'], date_greg=e['date_greg'], amount=e['amount'], amount_parts=e['parts'],
                        neitan=e['neitan'], values={k: v for k, v in e['values'].items()}, illegible=e['illegible'], tags=e['tags'],
                        needs_review=r.get('needs_review'), flags=r.get('flags'), cost_usd=(r.get('cloud') or {}).get('cost_usd'),
                        elapsed_s=r.get('elapsed_s')))
    return json.dumps(out, ensure_ascii=False, indent=1)
