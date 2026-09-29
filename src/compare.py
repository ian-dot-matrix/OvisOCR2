# -*- coding: utf-8 -*-
"""辨識結果比較圖：把「原件位置 / 手寫影像 / 辨識值 / 人工真值 / 判定」擺在同一張圖，
   讓錯誤與其被標記的狀態一眼可見。"""
import cv2, json, os, numpy as np
from PIL import Image, ImageDraw, ImageFont
from align import align_auto

FONT = '/System/Library/Fonts/Hiragino Sans GB.ttc'
F = lambda s: ImageFont.truetype(FONT, s)
W = 1860                                    # 畫布寬
COL = {'ok':(26,127,55), 'reconciled':(9,105,218), 'empty':(139,148,158),
       'out_of_frame':(154,103,0), 'BAD':(207,34,41)}
CLEAN = ('ok', 'empty', 'reconciled')

def color(st): return COL.get(st, COL['BAD'])

def txt(d, xy, s, f, fill=(31,35,40), anchor=None):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)

def tick(d, x, y, c, s=9):
    d.line([(x-s, y), (x-s*0.25, y+s*0.72), (x+s, y-s*0.75)], fill=c, width=3, joint='curve')

def cross(d, x, y, c, s=8):
    d.line([(x-s, y-s), (x+s, y+s)], fill=c, width=3)
    d.line([(x-s, y+s), (x+s, y-s)], fill=c, width=3)

def chkbox(d, x, y, checked, c, s=9):
    d.rectangle([x-s, y-s, x+s, y+s], outline=c, width=2)
    if checked: tick(d, x, y, c, s-2)

def fmt(v):
    if v is None or v == []: return '（空白）'
    if v is True: return '已勾選'
    if v is False: return '未勾選'
    if isinstance(v, list): return '、'.join(map(str, v))
    return str(v)

def overlay(img, tpl, rec, scale):
    """在原件上畫出各欄位框，顏色 = 狀態，並標上與下方對照表相同的編號。"""
    m, _, img = align_auto(img, tpl)
    vis = img.copy()
    idx = {}
    for i, (k, roi) in enumerate(tpl['rois'].items(), 1):
        f = rec['fields'].get(k, {})
        if f.get('status') == 'out_of_frame' and f.get('coverage', 0) == 0: continue
        x1, y1 = m(roi['u1'], roi['v1']); x2, y2 = m(roi['u2'], roi['v2'])
        c = color(f.get('status', 'ok'))[::-1]                      # PIL RGB → cv2 BGR
        cv2.rectangle(vis, (int(x1), int(y1)), (int(x2), int(y2)), c, 3)
        idx[k] = i
    vis = cv2.resize(vis, (W, int(vis.shape[0] * W / vis.shape[1])), interpolation=cv2.INTER_AREA)
    pil = Image.fromarray(cv2.cvtColor(vis, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(pil); fn = F(21)
    s = W / img.shape[1]
    for k, i in idx.items():
        roi = tpl['rois'][k]
        x1, y1 = m(roi['u1'], roi['v1'])
        c = color(rec['fields'][k].get('status', 'ok'))
        bx, by = x1 * s, y1 * s - 25
        d.rectangle([bx, by, bx + 30, by + 24], fill=c)
        txt(d, (bx + 15, by + 12), str(i), fn, (255,255,255), anchor='mm')
    return pil, idx

def build(rec, gt, tpl, outdir='out'):
    img = cv2.imread(os.path.join('待識別資料', rec['file']))
    ov, idx = overlay(img, tpl, rec, 1.0)
    ROW, PAD, HD = 78, 26, 150
    rows = [(k, v) for k, v in rec['fields'].items() if k in idx]
    H = HD + ov.height + 46 + ROW * len(rows) + PAD
    cv = Image.new('RGB', (W + PAD*2, H + PAD), (246,248,250))
    d = ImageDraw.Draw(cv)

    need = rec.get('needs_review')
    txt(d, (PAD, 20), rec['file'], F(30))
    pill = (255,235,233) if need else (218,251,225)
    pc   = COL['BAD'] if need else COL['ok']
    lbl  = '需人工覆核' if need else '全部通過'
    bb = d.textbbox((0,0), lbl, font=F(20))
    d.rounded_rectangle([PAD, 62, PAD + bb[2] + 26, 94], 16, fill=pill)
    txt(d, (PAD+13, 78), lbl, F(20), pc, anchor='lm')
    am, dt = rec['amount'], rec['date']
    sub = (f'日期 {dt["roc"] or "—"}      金額 '
           f'{"NT$ {:,}".format(am["total"]) if am["total"] is not None else "—"}'
           f'      內壇 {"、".join(rec["neitan_selected"] or ["—"])}'
           f'      對位糾偏 {rec["align"]["deskew_deg"]}°')
    txt(d, (PAD + bb[2] + 50, 78), sub, F(22), (87,96,106), anchor='lm')
    txt(d, (PAD, 118), '框線顏色： 綠=通過   藍=跨區調解   紅=需覆核   橙=未入鏡   灰=空白',
        F(19), (139,148,158))

    cv.paste(ov, (PAD, HD))
    y = HD + ov.height + 14
    for x, t in ((0,'#'), (46,'欄位'), (300,'手寫原件'), (760,'辨識值'), (1180,'人工真值'), (1560,'判定')):
        txt(d, (PAD + x, y), t, F(20), (101,109,118))
    y += 32
    d.line([PAD, y, PAD+W, y], fill=(209,217,224), width=2); y += 4

    for k, v in rows:
        st = v.get('status'); c = color(st)
        got = v.get('value')
        has_gt = bool(gt) and k in gt['fields']
        if not has_gt:
            good, want_s, verdict, vc = None, '未列入真值', '不評分', (139,148,158)
        else:
            want = gt['fields'][k]
            if want == '__OUT_OF_FRAME__': good = st == 'out_of_frame'; want_s = '（未入鏡）'
            elif want is None: good = got in (None, [], 0) and st in ('empty','out_of_frame'); want_s = '（空白）'
            else: good = got == want; want_s = fmt(want)
            verdict = '正確' if good else ('錯誤 · 已標記' if st not in CLEAN else '錯誤 · 靜默')
            vc = COL['ok'] if good else COL['BAD']
        bg = (255,255,255) if good is not False else (255,245,244)
        d.rectangle([PAD, y, PAD+W, y+ROW-6], fill=bg)
        d.rectangle([PAD, y, PAD+5, y+ROW-6], fill=c)
        mid = y + (ROW-6)//2
        txt(d, (PAD+18, mid), str(idx[k]), F(20), c, anchor='lm')
        txt(d, (PAD+46, mid-11), v['label'], F(21), anchor='lm')
        txt(d, (PAD+46, mid+13), f"{k} · 信心 {v.get('confidence','—')}", F(16), (139,148,158), anchor='lm')
        cp = v.get('crop') and os.path.join(outdir, v['crop'])
        if cp and os.path.exists(cp):
            im = Image.open(cp); sc = min(430/im.width, (ROW-20)/im.height)
            im = im.resize((int(im.width*sc), int(im.height*sc)), Image.LANCZOS)
            cv.paste(im, (PAD+300, y + ((ROW-6)-im.height)//2))
        else:
            txt(d, (PAD+300, mid), '—', F(20), (191,198,205), anchor='lm')
        shown = '（未入鏡）' if st == 'out_of_frame' else fmt(got)
        if isinstance(got, bool):
            chkbox(d, PAD+772, mid, got, c); txt(d, (PAD+792, mid), fmt(got), F(23), c, anchor='lm')
        else:
            txt(d, (PAD+760, mid), shown[:22], F(23), c, anchor='lm')
        if has_gt and isinstance(gt['fields'][k], bool):
            chkbox(d, PAD+1192, mid, gt['fields'][k], (87,96,106))
            txt(d, (PAD+1212, mid), want_s, F(23), (87,96,106), anchor='lm')
        else:
            txt(d, (PAD+1180, mid), want_s[:20], F(23), (87,96,106), anchor='lm')
        if good is True:    tick(d, PAD+1570, mid, vc)
        elif good is False: cross(d, PAD+1570, mid, vc)
        txt(d, (PAD+1590, mid), verdict, F(21), vc, anchor='lm')
        y += ROW
        d.line([PAD, y-4, PAD+W, y-4], fill=(234,238,242))

    os.makedirs(f'{outdir}/compare', exist_ok=True)
    p = f"{outdir}/compare/{os.path.splitext(rec['file'])[0]}.png"
    cv.save(p); return p

# ── 總覽比較：三張表的關鍵欄位並排 ──────────────────────────────
KEY = [('date','日期'), ('amount','金額'), ('name1','功德主姓名1'), ('name2','功德主姓名2'),
       ('waitan','外壇功德主'), ('donor_name','捐款人姓名'), ('id_no','身分證字號'),
       ('form_no','原樂捐表編號'), ('yankou','燄口齋堂數')]

def summary(recs, gts, outdir='out'):
    CW, LW, RH, TOP = 520, 300, 92, 300
    Wd = LW + CW * len(recs) + 60
    H = TOP + RH * len(KEY) + 40
    cv = Image.new('RGB', (Wd, H), (246,248,250)); d = ImageDraw.Draw(cv)
    txt(d, (30, 26), '內壇樂捐表 — 三張待識別檔案辨識結果總覽', F(34))
    txt(d, (30, 74), '每格上排為辨識值、下排為人工真值；不一致者標紅。'
                     '括號內為系統自評狀態。', F(21), (87,96,106))

    tot = ok = silent = flagged = 0
    for rec, gt in zip(recs, gts):
        for k, want in (gt['fields'] if gt else {}).items():
            f = rec['fields'].get(k, {}); got, st = f.get('value'), f.get('status')
            good = (st == 'out_of_frame') if want == '__OUT_OF_FRAME__' else (
                   (got in (None,[],0) and st in ('empty','out_of_frame')) if want is None else got == want)
            tot += 1; ok += good
            if not good:
                if st in CLEAN: silent += 1
                else: flagged += 1
        if gt:
            for key, val in (('date', gt['date']), ('amount', gt['amount'])):
                cur = rec['date']['roc'] if key == 'date' else rec['amount']['total']
                tot += 1
                if cur == val: ok += 1
                else: silent += 1
    txt(d, (30, 118), f'欄位總數 {tot}     正確 {ok}（{ok/tot*100:.1f}%）     '
                      f'錯誤 {tot-ok}：已標記待覆核 {flagged}、靜默錯誤 {silent}', F(25), (31,35,40))
    bar_w = Wd - 60
    d.rectangle([30, 158, 30+bar_w, 182], fill=(230,234,238))
    d.rectangle([30, 158, 30+int(bar_w*ok/tot), 182], fill=COL['ok'])
    if flagged: d.rectangle([30+int(bar_w*ok/tot), 158, 30+int(bar_w*(ok+flagged)/tot), 182], fill=(212,167,44))
    if silent:  d.rectangle([30+int(bar_w*(ok+flagged)/tot), 158, 30+bar_w, 182], fill=COL['BAD'])
    txt(d, (30, 200), '綠=正確   黃=錯誤但已被系統標記   紅=靜默錯誤（答錯且未被攔下）',
        F(19), (139,148,158))

    for j, rec in enumerate(recs):
        x = LW + CW*j + 30
        txt(d, (x, TOP-60), rec['file'].replace('截圖 2026-09-02 ','').replace('.png',''), F(22))
        txt(d, (x, TOP-34), f"{rec['elapsed_s']}s · {'需覆核' if rec.get('needs_review') else '全部通過'}",
            F(18), COL['BAD'] if rec.get('needs_review') else COL['ok'])
    y = TOP
    d.line([30, y-6, Wd-30, y-6], fill=(180,190,200), width=2)
    for k, lbl in KEY:
        d.rectangle([30, y, Wd-30, y+RH-6], fill=(255,255,255))
        txt(d, (44, y+(RH-6)//2), lbl, F(23), anchor='lm')
        for j, (rec, gt) in enumerate(zip(recs, gts)):
            x = LW + CW*j + 30
            if k == 'date':   got, want, st = rec['date']['roc'], gt and gt['date'], 'ok'
            elif k == 'amount':
                t = rec['amount']['total']
                got  = f'NT$ {t:,}' if t is not None else '—'
                want = f"NT$ {gt['amount']:,}" if gt else None; st = 'ok'
            else:
                f = rec['fields'].get(k, {}); st = f.get('status')
                got  = '（未入鏡）' if st == 'out_of_frame' else fmt(f.get('value'))
                w = gt['fields'].get(k) if gt else None
                want = '（未入鏡）' if w == '__OUT_OF_FRAME__' else fmt(w)
            good = (got == want)
            c = COL['ok'] if good else COL['BAD']
            if not good: d.rectangle([x-14, y+4, x+CW-40, y+RH-12], fill=(255,245,244))
            txt(d, (x, y+26), got[:24], F(24), c, anchor='lm')
            if not good: txt(d, (x, y+56), f'真值 {want[:20]}', F(20), (87,96,106), anchor='lm')
            else:        txt(d, (x, y+56), f'({st})' if k not in ('date','amount') else '', F(18), (160,168,176), anchor='lm')
        y += RH
        d.line([30, y-4, Wd-30, y-4], fill=(234,238,242))
    p = f'{outdir}/compare/00_總覽.png'
    cv.save(p); return p

if __name__ == '__main__':
    tpl = json.load(open('template/neitan_renew_v1.json'))
    gts = json.load(open('tests/gt.json'))
    recs = json.load(open('out/result.json'))
    for rec in recs:
        print(build(rec, gts.get(rec['file']), tpl))
    print(summary(recs, [gts.get(r['file']) for r in recs]))
