# -*- coding: utf-8 -*-
"""欄位規則層（不依賴 torch）：候選投票、領域約束、整表後處理。
   地端 OvisOCR2 與雲端 Gemini 兩條路線共用同一套規則，
   讓「需覆核」的判定口徑一致 —— 評估比較的是辨識能力，不是各自的寬鬆程度。"""
import json
from collections import Counter
import fields as F

MIN_COVERAGE = 0.75          # 低於此覆蓋率視為未入鏡

def parse(t, raw, roi):
    if   t == 'person':  return F.parse_person(raw, roi.get('strip_prefix'))
    elif t == 'cjk_num': return F.parse_cjk_num(raw)
    elif t == 'digits':  return F.parse_digits(raw)
    elif t == 'roc_id':  return F.parse_roc_id(raw)
    elif t == 'money':   return F.parse_money(raw)
    elif t == 'serial':  return F.parse_serial(raw, n=roi.get('serial_len', F.SERIAL_LEN))
    v = F.to_trad(F._clean(raw, first_line=True)) or None
    return (v, 'ok' if v else 'empty')

def vote(raws, roi, require=None):
    cands = [parse(roi['type'], r, roi) for r in raws]
    keyed = [(json.dumps(v, ensure_ascii=False), st) for v, st in cands]
    pool = keyed
    if require is not None:
        pool = [(k, st) for k, st in keyed if require(json.loads(k))] or []
        if not pool: return None, 'unparsed', 0.0, sorted({k for k, _ in keyed})
    top = Counter(k for k, _ in pool).most_common(1)[0]
    v = json.loads(top[0]); st = next(s for k, s in pool if k == top[0])
    return v, st, round(top[1] / len(keyed), 2), sorted({k for k, _ in keyed})

def ok(v, st, roi, glyphs):
    """欄位是否通過本表的領域約束。約束來自表單設計，不是從辨識結果回推。"""
    if v is None: return st == 'empty'
    if st not in ('ok', 'empty'): return False
    rng = roi.get('range')
    if rng and isinstance(v, int) and not (rng[0] <= v <= rng[1]): return False
    if glyphs and roi['type'] == 'digits' and isinstance(v, int):
        if len(str(v)) != glyphs: return False          # 模型漏字/多字
    if glyphs and roi['type'] == 'roc_id' and isinstance(v, str):
        if glyphs >= 6 and len(v) != 10: return False
    return True

CHECKS = ('chk_18', 'chk_17', 'chk_16', 'chk_15', 'chk_other')
AMT    = ('wan', 'qian', 'bai', 'shi', 'yuan')
BAD_STATUS = ('unparsed', 'suspicious_length', 'checksum_fail', 'out_of_range',
              'constraint_fail', 'disagree', 'checkbox_conflict', 'ink_conflict', 'no_ink')

def post(rec, tpl):
    """整表後處理：金額合成、日期合理性、內壇勾選、跨區交叉校驗、編號彙整、旗標。
       任何引擎的 rec['fields'] 只要符合欄位 schema，就走同一段。"""
    fl = rec['fields']
    g  = lambda k: fl.get(k, {}).get('value')
    cf = lambda k: fl.get(k, {}).get('confidence', 0) or 0
    rec.setdefault('flags', [])

    parts = {k: g(f'amt_{k}') for k in AMT}
    if all(v is not None for v in parts.values()):
        rec['amount'] = dict(total=parts['wan']*10000 + parts['qian']*1000 +
                             parts['bai']*100 + parts['shi']*10 + parts['yuan'],
                             parts=parts,
                             confidence=round(min(cf(f'amt_{k}') for k in AMT), 2))
    else:
        rec['amount'] = dict(total=None, parts=parts, confidence=0.0)
        rec['flags'].append('金額欄位無法完整解析')

    y, m, d = g('date_year'), g('date_month'), g('date_day')
    good = None not in (y, m, d) and 100 <= (y or 0) <= 199 and 1 <= (m or 0) <= 12 and 1 <= (d or 0) <= 31
    rec['date'] = dict(roc=f'{y}年{m}月{d}日' if None not in (y, m, d) else None,
                       gregorian=f'{y+1911:04d}-{m:02d}-{d:02d}' if good else None,
                       confidence=round(min(cf('date_year'), cf('date_month'), cf('date_day')), 2))
    if None not in (y, m, d) and not good:
        rec['flags'].append(f'日期不合理: 民國{y}年{m}月{d}日')

    rec['neitan_selected'] = [tpl['rois'][k]['label'] for k in CHECKS if k in fl and fl[k].get('value')]
    if not rec['neitan_selected']: rec['flags'].append('內壇項目未勾選')

    # 交叉校驗：內壇功德主姓名 與 外壇功德主 應為同一組人名。
    # 兩處由不同筆跡區域獨立辨識，不一致代表其中一處讀錯 —— 標記而不自動改。
    outer = (g('waitan') or '').split()
    if outer:
        for k in ('name1', 'name2'):
            v = g(k)
            if not v or k not in fl or fl[k]['status'] in ('cross_check_tie', 'masked'): continue
            if v.replace(' ', '') not in ''.join(outer):
                fl[k]['status'] = 'cross_check_fail'
                rec['flags'].append(f"{fl[k]['label']}({v}) 與外壇功德主{outer}不符 → 需人工確認")
    inner = [n for n in (g('name1'), g('name2')) if n]

    dn = g('donor_name')
    if dn and inner and dn.replace(' ', '') not in ''.join(inner).replace(' ', ''):
        rec['flags'].append(f'捐款人姓名({dn})不在功德主名單{inner}')

    ser = []
    for k in ('form_no', 'hdr_annot'):
        v = g(k)
        if isinstance(v, list): ser += [x for x in v if len(x) == 10]
    rec['serials'] = sorted(set(ser))

    low = [f"{v['label']}({v.get('confidence')})" for v in fl.values()
           if (v.get('confidence') if v.get('confidence') is not None else 1) < 1.0
           and v['status'] not in ('out_of_frame', 'masked')]
    if low: rec['flags'].append('低共識欄位需覆核: ' + ', '.join(low))
    oof = [v['label'] for v in fl.values() if v['status'] == 'out_of_frame']
    if oof: rec['flags'].append('未入鏡(影像被裁切): ' + ', '.join(oof))
    masked = [v['label'] for v in fl.values() if v['status'] == 'masked']
    if masked: rec['flags'].append('已遮蔽未送雲端、待人工填寫: ' + ', '.join(masked))
    bad = [v['label'] for v in fl.values() if v['status'] in BAD_STATUS]
    if bad: rec['flags'].append('欄位規則未通過: ' + ', '.join(bad))
    rec['needs_review'] = bool(rec['flags'])
    return rec
