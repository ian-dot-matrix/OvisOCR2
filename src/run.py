# -*- coding: utf-8 -*-
"""內壇樂捐表 — 模板鎖定辨識主流程。
   只服務這一種表：對位失敗即拒收，不做通用 OCR 猜測。
   每個欄位跑三種前處理取共識；不一致或違反欄位規則者標記 REVIEW，不靜默填值。"""
import cv2, json, glob, os, re, sys, time
from collections import Counter
from align import align_auto, crop, AlignError
from rectify import try_rectify, confident
from engine import Ovis
import fields as F
from rules import parse as _parse, vote as _vote, ok as _ok, post as _post_rules, MIN_COVERAGE

TPL = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'template', 'neitan_renew_v1.json'), encoding='utf-8'))
PROMPT = {
 "person":  "Read the handwritten Chinese name in this image. Output only the name.",
 "cjk_num": "Read the handwritten Chinese character in this image. Output only the character.",
 "digits":  "Read the handwritten number in this image. Output only the number.",
 "roc_id":  "Read the characters in the boxes from left to right. Output only the characters.",
 "serial":  "Read all handwritten numbers in this image.",
 "freetext":"Read all text in this image.",
}
def process(path, ovis, outdir='out', tpl=None, skip=(), pre=None, only=None):
    """tpl: 模板（預設 neitan_renew_v1，現行續報單版；neitan_v1 為舊版，已停用）。
       skip: 不辨識、不存裁切圖的欄位（例如身分證字號）。
       pre: 已完成的 (mapper, diag, img)，避免對遮蔽後影像重新對位。
       only: 只辨識這些欄位（混合模式下地端僅負責姓名欄）。"""
    tpl = tpl or TPL
    base = os.path.splitext(os.path.basename(path))[0]
    rec = dict(file=os.path.basename(path), template=tpl['name'], fields={}, flags=[])
    if pre is not None:
        mapper, diag, img = pre
    else:
        img = cv2.imread(path)
        try:
            mapper, diag, img = align_auto(img, tpl)
        except AlignError as e:
            # 掃描件對不上時才試透視校正（手機斜拍的救援路徑）；校正影像仍要
            # 通過 align_auto 原本的格線/尺度檢查，救不回來就照舊拒收。
            rectified = try_rectify(img)
            if rectified is None:
                rec.update(status='REJECTED', reason=str(e)); return rec
            try:
                mapper, diag, img = align_auto(rectified, tpl)
                if not confident(diag, tpl):
                    # 校正後仍只勉強壓線通過（見 rectify.confident 註解）—— 這種
                    # 巧合式命中比誠實拒收更危險，一律當作救不回來處理。
                    raise AlignError(f"透視校正後僅 {diag['rows_matched']}/{len(tpl['anchor']['row_v'])} 列線通過，信心不足")
                diag['perspective_corrected'] = True
            except AlignError as e2:
                rec.update(status='REJECTED', reason=str(e2)); return rec
    rec['status'] = 'OK'
    rec['align'] = {k: diag[k] for k in
        ('table_x','table_w','y_top','y_unit','rows_matched','scale_ratio','deskew_deg',
         'perspective_corrected') if k in diag}

    cdir = os.path.join(outdir, 'crops', base); os.makedirs(cdir, exist_ok=True)
    for key, roi in tpl['rois'].items():
        if key in skip or (only is not None and key not in only): continue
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

    if only is None:
        _reconcile_names(rec, img, mapper, ovis, tpl)
        _post(rec, tpl)
    return rec

def _reconcile_names(rec, img, mapper, ovis, tpl=None):
    """本表同一組人名會出現兩次（內壇功德主姓名、外壇功德主），是兩個獨立影像區域。
       兩處讀法不同時，把雙方所有變體讀法彙整後「逐字投票」——
       這是跨區域多視角共識，不是挑順眼的答案。仍有平手的字位就標記待覆核。"""
    tpl = tpl or TPL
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
        pool = [F.parse_person(r, tpl['rois'][key].get('strip_prefix'))[0] for r in (ent.get('raw') or [])]
        pool += [t[i] for t in wt_tokens if len(t) > i]
        pool = [p for p in pool if p]
        if len(set(pool)) <= 1: continue                      # 兩處一致，無須調解

        # 分歧 → 兩區各再跑升級變體，擴大票源
        for k2 in (key, 'waitan'):
            c2, cov = crop(img, mapper, tpl['rois'][k2])
            if c2 is None or cov < MIN_COVERAGE: continue
            for r in ovis.read_all(c2, PROMPT['person'], tpl['rois'][k2].get('max_new', 24), extra=True)[3:]:
                v, _ = F.parse_person(r, tpl['rois'][k2].get('strip_prefix') if k2 == key else None)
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

def _post(rec, tpl=None):
    """整表後處理已移至 rules.post（與雲端引擎共用）。"""
    return _post_rules(rec, tpl or TPL)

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
