# -*- coding: utf-8 -*-
"""內壇樂捐表 — 模板鎖定辨識主流程。
   只服務這一種表：對位失敗即拒收，不做通用 OCR 猜測。
   每個欄位跑三種前處理取共識；不一致或違反欄位規則者標記 REVIEW，不靜默填值。"""
import cv2, json, glob, os, re, sys, time
from collections import Counter
from align import align_auto, crop, AlignError
from engine import Ovis
import fields as F

TPL = json.load(open('template/neitan_v1.json'))
PROMPT = {
 "person":  "Read the handwritten Chinese name in this image. Output only the name.",
 "cjk_num": "Read the handwritten Chinese character in this image. Output only the character.",
 "digits":  "Read the handwritten number in this image. Output only the number.",
 "roc_id":  "Read the characters in the boxes from left to right. Output only the characters.",
 "serial":  "Read all handwritten numbers in this image.",
 "freetext":"Read all text in this image.",
}
MIN_COVERAGE = 0.75          # 低於此覆蓋率視為未入鏡

def _parse(t, raw, roi):
    if   t == 'person':  return F.parse_person(raw, roi.get('strip_prefix'))
    elif t == 'cjk_num': return F.parse_cjk_num(raw)
    elif t == 'digits':  return F.parse_digits(raw)
    elif t == 'roc_id':  return F.parse_roc_id(raw)
    elif t == 'serial':  return F.parse_serial(raw)
    return (F.to_trad(F._clean(raw, first_line=True)) or None, 'ok')

def _vote(raws, roi, require=None):
    cands = [_parse(roi['type'], r, roi) for r in raws]
    keyed = [(json.dumps(v, ensure_ascii=False), st) for v, st in cands]
    pool = keyed
    if require is not None:
        pool = [(k, st) for k, st in keyed if require(json.loads(k))] or []
        if not pool: return None, 'unparsed', 0.0, sorted({k for k, _ in keyed})
    vote = Counter(k for k, _ in pool).most_common(1)[0]
    v = json.loads(vote[0]); st = next(s for k, s in pool if k == vote[0])
    return v, st, round(vote[1] / len(keyed), 2), sorted({k for k, _ in keyed})

def _ok(v, st, roi, glyphs):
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

def process(path, ovis, outdir='out'):
    img = cv2.imread(path)
    base = os.path.splitext(os.path.basename(path))[0]
    rec = dict(file=os.path.basename(path), template=TPL['name'], fields={}, flags=[])
    try:
        mapper, diag, img = align_auto(img, TPL)
    except AlignError as e:
        rec.update(status='REJECTED', reason=str(e)); return rec
    rec['status'] = 'OK'
    rec['align'] = {k: diag[k] for k in
        ('table_w','y_top','y_unit','rows_matched','scale_ratio','deskew_deg')}

    cdir = os.path.join(outdir, 'crops', base); os.makedirs(cdir, exist_ok=True)
    for key, roi in TPL['rois'].items():
        c, cov = crop(img, mapper, roi)
        ent = dict(label=roi['label'], type=roi['type'], coverage=cov)
        if c is None or cov < MIN_COVERAGE:
            ent.update(value=None, status='out_of_frame', confidence=0.0)
            rec['fields'][key] = ent; continue
        cv2.imwrite(os.path.join(cdir, f'{key}.png'), c)
        ent['crop'] = f'crops/{base}/{key}.png'

        if roi['type'] == 'checkbox':
            st, ratio = F.checkbox_state(c)
            ent.update(value=bool(st), status='ok', ink=ratio,
                       confidence=1.0 if (ratio > 0.16 or ratio < 0.05) else 0.5)
            rec['fields'][key] = ent; continue

        inked, ratio = F.has_ink(c); ent['ink'] = ratio
        if not inked:
            blank = 0 if roi['type'] == 'cjk_num' else ([] if roi['type'] == 'serial' else None)
            ent.update(value=blank, raw=[], status='empty', confidence=1.0)
            rec['fields'][key] = ent; continue

        prompt = PROMPT.get(roi['type'], PROMPT['freetext'])
        glyphs = F.count_glyphs(c) if roi['type'] in ('digits', 'roc_id') else None
        ent['glyphs'] = glyphs

        raws = ovis.read_all(c, prompt, roi.get('max_new', 32))
        v, st, conf, cands = _vote(raws, roi)
        # 約束檢查失敗 → 加跑升級變體，挑出符合約束的候選（不是挑「看起來對」的）
        if not _ok(v, st, roi, glyphs):
            raws += ovis.read_all(c, prompt, roi.get('max_new', 32), extra=True)[3:]
            v2, st2, conf2, cands = _vote(raws, roi, require=lambda x: _ok(x, 'ok', roi, glyphs))
            if v2 is not None and _ok(v2, st2, roi, glyphs):
                v, st, conf = v2, st2, round(conf2 * 0.8, 2)   # 重試取得者信心打折
                ent['recovered'] = True
            else:
                boxes = F.glyph_boxes(c) if roi['type'] == 'digits' else []
                if len(boxes) > 1:
                    per = ovis.read_per_glyph(c, boxes)
                    # 每個切格只該有一個字：各取第一個數字，避免模型重複輸出灌爆位數
                    digs = [re.search(r'\d', F._clean(x, first_line=True)) for x in per]
                    joined = ''.join(m.group(0) for m in digs if m)
                    pv, pst = F.parse_digits(joined)
                    ent['per_glyph'] = per
                    if pv is not None and _ok(pv, pst, roi, len(boxes)):
                        v, st, conf = pv, 'ok', 0.6
                        ent['recovered'] = 'per_glyph'
                    else:
                        st, conf = 'constraint_fail', min(conf, 0.4)
                else:
                    st = st if st != 'ok' else 'constraint_fail'
                    conf = min(conf, 0.5)
        ent.update(value=v, raw=raws, status=st, confidence=conf,
                   candidates=cands if conf < 1.0 else None)
        rec['fields'][key] = ent

    _reconcile_names(rec, img, mapper, ovis)
    _post(rec)
    return rec

def _reconcile_names(rec, img, mapper, ovis):
    """本表同一組人名會出現兩次（內壇功德主姓名、外壇功德主），是兩個獨立影像區域。
       兩處讀法不同時，把雙方所有變體讀法彙整後「逐字投票」——
       這是跨區域多視角共識，不是挑順眼的答案。仍有平手的字位就標記待覆核。"""
    fl = rec['fields']
    wt = fl.get('waitan', {})
    if wt.get('status') in (None, 'empty', 'out_of_frame'): return
    wt_tokens = []
    for r in wt.get('raw') or []:
        v, st = F.parse_person(r)
        if v: wt_tokens.append(v.split())
    if not wt_tokens: return

    for i, key in enumerate(('name1', 'name2')):
        ent = fl.get(key, {})
        if ent.get('status') in (None, 'empty', 'out_of_frame'): continue
        pool = [F.parse_person(r, TPL['rois'][key].get('strip_prefix'))[0] for r in (ent.get('raw') or [])]
        pool += [t[i] for t in wt_tokens if len(t) > i]
        pool = [p for p in pool if p]
        if len(set(pool)) <= 1: continue                      # 兩處一致，無須調解

        # 分歧 → 兩區各再跑升級變體，擴大票源
        for k2 in (key, 'waitan'):
            c2, cov = crop(img, mapper, TPL['rois'][k2])
            if c2 is None or cov < MIN_COVERAGE: continue
            for r in ovis.read_all(c2, PROMPT['person'], TPL['rois'][k2].get('max_new', 24), extra=True)[3:]:
                v, _ = F.parse_person(r, TPL['rois'][k2].get('strip_prefix') if k2 == key else None)
                if not v: continue
                pool.append(v.split()[i] if k2 == 'waitan' and len(v.split()) > i else
                            (v if k2 == key else None))
        pool = [p for p in pool if p]
        L = Counter(len(p) for p in pool).most_common(1)[0][0]
        same = [p for p in pool if len(p) == L]
        # 勝出字元同意度低於此門檻，視同兩區僵持，不採用投票結果。
        # 6:5 這種比數不是共識，硬選比誠實標記更危險。
        DECIDE = 0.65
        resolved, agree, tied = '', [], []
        for j in range(L):
            cnt = Counter(p[j] for p in same).most_common()
            a = cnt[0][1] / len(same)
            if len(cnt) > 1 and a < DECIDE: tied.append(j)
            resolved += cnt[0][0]; agree.append(a)
        ent['name_votes'] = dict(pool=sorted(set(pool)), resolved=resolved,
                                 per_char_agreement=[round(a, 2) for a in agree])
        if tied:
            ent['status'] = 'cross_check_tie'
            ent['confidence'] = 0.3
            rec['flags'].append(
                f"{ent['label']}第{[t+1 for t in tied]}字兩區讀法僵持: " +
                '; '.join(f"第{t+1}字 " + '/'.join(f'{ch}×{n}' for ch, n in
                          Counter(p[t] for p in same).most_common()) for t in tied) +
                " → 需人工確認")
        else:
            ent['value'], ent['status'] = resolved, 'reconciled'
            ent['confidence'] = round(min(agree), 2)
            ent['recovered'] = 'cross_region_vote'

def _post(rec):
    g  = lambda k: rec['fields'][k].get('value')
    cf = lambda k: rec['fields'][k].get('confidence', 0)

    parts = {k: g(f'amt_{k}') for k in ('wan','qian','bai','shi','yuan')}
    if all(v is not None for v in parts.values()):
        rec['amount'] = dict(total=parts['wan']*10000 + parts['qian']*1000 +
                             parts['bai']*100 + parts['shi']*10 + parts['yuan'],
                             parts=parts,
                             confidence=round(min(cf(f'amt_{k}') for k in parts), 2))
    else:
        rec['amount'] = dict(total=None, parts=parts, confidence=0.0)
        rec['flags'].append('金額欄位無法完整解析')

    y, m, d = g('date_year'), g('date_month'), g('date_day')
    ok = None not in (y, m, d) and 100 <= (y or 0) <= 199 and 1 <= (m or 0) <= 12 and 1 <= (d or 0) <= 31
    rec['date'] = dict(roc=f'{y}年{m}月{d}日' if None not in (y,m,d) else None,
                       gregorian=f'{y+1911:04d}-{m:02d}-{d:02d}' if ok else None,
                       confidence=round(min(cf('date_year'), cf('date_month'), cf('date_day')), 2))
    if None not in (y, m, d) and not ok:
        rec['flags'].append(f'日期不合理: 民國{y}年{m}月{d}日')

    rec['neitan_selected'] = [TPL['rois'][k]['label'] for k in
        ('chk_18','chk_17','chk_16','chk_15','chk_other') if rec['fields'][k].get('value')]
    if not rec['neitan_selected']: rec['flags'].append('內壇項目未勾選')

    # 交叉校驗：內壇功德主姓名 與 外壇功德主 應為同一組人名。
    # 兩處由不同筆跡區域獨立辨識，不一致代表其中一處讀錯 —— 標記而不自動改。
    outer = (g('waitan') or '').split()
    if outer:
        for k in ('name1', 'name2'):
            v = g(k)
            if not v or rec['fields'][k]['status'] == 'cross_check_tie': continue
            if v.replace(' ', '') not in ''.join(outer):
                rec['fields'][k]['status'] = 'cross_check_fail'
                rec['flags'].append(f"{rec['fields'][k]['label']}({v}) 與外壇功德主{outer}不符 → 需人工確認")
    inner = [n for n in (g('name1'), g('name2')) if n]

    dn = g('donor_name')
    if dn and inner and dn.replace(' ', '') not in ''.join(inner).replace(' ', ''):
        rec['flags'].append(f'捐款人姓名({dn})不在功德主名單{inner}')

    # 編號：合併 form_no 與表頭加註中所有 10 碼流水號
    ser = []
    for k in ('form_no', 'hdr_annot'):
        v = g(k)
        if isinstance(v, list): ser += [x for x in v if len(x) == 10]
    rec['serials'] = sorted(set(ser))

    low = [f"{v['label']}({v.get('confidence')})" for v in rec['fields'].values()
           if v.get('confidence', 1) < 1.0 and v['status'] != 'out_of_frame']
    if low: rec['flags'].append('低共識欄位需覆核: ' + ', '.join(low))
    oof = [v['label'] for v in rec['fields'].values() if v['status'] == 'out_of_frame']
    if oof: rec['flags'].append('未入鏡(影像被裁切): ' + ', '.join(oof))
    bad = [v['label'] for v in rec['fields'].values()
           if v['status'] in ('unparsed','suspicious_length','checksum_fail','out_of_range')]
    if bad: rec['flags'].append('欄位規則未通過: ' + ', '.join(bad))
    rec['needs_review'] = bool(rec['flags'])

if __name__ == '__main__':
    t0 = time.time(); ovis = Ovis(); print(f'模型載入 {time.time()-t0:.1f}s', file=sys.stderr)
    files = sys.argv[1:] or sorted(glob.glob('待識別資料/*.png'))
    out = []
    for p in files:
        t = time.time(); r = process(p, ovis); r['elapsed_s'] = round(time.time()-t, 1)
        out.append(r); print(f"  {r['file']}  {r['status']}  {r['elapsed_s']}s "
                             f"flags={len(r.get('flags',[]))}", file=sys.stderr)
    json.dump(out, open('out/result.json','w'), ensure_ascii=False, indent=1)
    print('→ out/result.json')
