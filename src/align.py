# -*- coding: utf-8 -*-
"""以印刷表格線把任意掃描/截圖對位到模板座標系。
   對不上預期結構就 reject —— 本系統只服務「內壇樂捐表」這一種表。"""
import cv2, numpy as np

def _lines(bw, horizontal, w, h):
    if horizontal:
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, w // 25), 1))
        prof = (cv2.morphologyEx(bw, cv2.MORPH_OPEN, k) > 0).sum(axis=1)
    else:
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 18)))
        prof = (cv2.morphologyEx(bw, cv2.MORPH_OPEN, k) > 0).sum(axis=0)
    return prof

def _peaks(prof, thr_frac, span=8):
    if prof.max() == 0: return [], []
    idx = np.where(prof > prof.max() * thr_frac)[0]
    if len(idx) == 0: return [], []
    groups, start, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > span:
            groups.append((start, prev)); start = i
        prev = i
    groups.append((start, prev))
    pos = [int((a + b) // 2) for a, b in groups]
    strength = [float(prof[a:b + 1].max()) for a, b in groups]
    return pos, strength

class AlignError(RuntimeError): pass

def deskew(img, max_deg=15.0):
    """用長橫線的主導角度把掃描歪斜校正回水平。實體紙本掃描必然帶傾角，
       表格線對位對角度敏感，故先糾偏再對位。回傳 (影像, 角度)。"""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    e = cv2.Canny(g, 60, 180)
    lines = cv2.HoughLinesP(e, 1, np.pi / 720, threshold=120,
                            minLineLength=int(w * 0.30), maxLineGap=12)
    if lines is None: return img, 0.0
    angs = []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        a = np.degrees(np.arctan2(y2 - y1, x2 - x1))
        if abs(a) <= max_deg: angs.append(a)
    if len(angs) < 4: return img, 0.0
    a = float(np.median(angs))
    if abs(a) < 0.15: return img, 0.0
    M = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE), round(a, 2)

def align_auto(img, tpl):
    """先糾偏再對位；糾偏後失敗才回退原圖。回傳 (mapper, diag, 實際使用的影像)。
       即使只有 2° 傾斜也會讓格線偵測掉列，故糾偏放在對位之前而非之後。"""
    img2, a = deskew(img)
    if a != 0.0:
        try:
            m, d = align(img2, tpl); d['deskew_deg'] = a
            return m, d, img2
        except AlignError as e2:
            try:
                m, d = align(img, tpl); d['deskew_deg'] = 0.0
                return m, d, img
            except AlignError:
                raise AlignError(f'糾偏 {a}° 後仍不符模板: {e2}')
    m, d = align(img, tpl); d['deskew_deg'] = 0.0
    return m, d, img

def align(img, tpl):
    """回傳 (mapper, diag)。mapper(u,v)->(x,y) 像素座標。"""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    vp, vs = _peaks(_lines(bw, False, w, h), 0.35)
    hp, hs = _peaks(_lines(bw, True,  w, h), 0.40)
    if len(vp) < 2 or len(hp) < 2:
        raise AlignError(f"找不到表格外框 (vlines={len(vp)}, hlines={len(hp)})")

    anc    = tpl["anchor"]
    aspect = anc["aspect"]                    # (v=1 列線-表上) / 表寬
    row_v  = anc["row_v"]
    # 以下三項為選用，模板未指定時行為與原本完全相同：
    #   min_rows   至少要 snap 到幾條列線。列線間距密集的表（每列 ~90px）用寬鬆的 3 條
    #              門檻會巧合命中別的表或橫幅，故列線多的模板要求大多數都對上。
    #   snap_tol   snap 容許誤差（v=1 高度的比例），預設 0.035。
    #   outer_alts 外框候選也試「去掉最外側一條直線」—— 掃描器頁緣陰影會被當成表格外框。
    need = anc.get("min_rows", 3)
    tol  = anc.get("snap_tol", 0.035)
    frames = [(vp[0], vp[-1])]
    if anc.get("outer_alts") and len(vp) >= 3:
        frames += [(vp[0], vp[-2]), (vp[1], vp[-1])]
    frames = [(a, b) for a, b in frames if b - a >= w * 0.75]
    if not frames:
        raise AlignError(f"表格寬度異常 {vp[-1] - vp[0]}/{w}，可能不是已登錄的表單")

    # 表上緣 = 前幾條夠強的水平線之一；以它為起點，把預期列線 snap 到實測列線
    best = None
    for fx0, fx1 in frames:
        yunit_guess = aspect * (fx1 - fx0)    # 預期 v=1 對應的像素高度
        for cand_top in hp[:3]:
            pred = [cand_top + v * yunit_guess for v in row_v]
            pairs, resid = [], 0.0
            for v, py in zip(row_v, pred):
                near = min(hp, key=lambda y: abs(y - py))
                if abs(near - py) <= max(6, yunit_guess * tol):
                    pairs.append((v, near)); resid += (near - py) ** 2
            if len(pairs) >= need:
                score = (len(pairs), -resid)
                if best is None or score > best[0]:
                    best = (score, cand_top, pairs, fx0, fx1, yunit_guess)
    if best is None:
        raise AlignError(f"列線結構不符模板（無法 snap 至少 {need} 條列線）")

    _, y_top, pairs, x0, x1, yunit_guess = best
    tw = x1 - x0
    # 對 (v -> y) 做最小平方，求 y = y0 + v*yunit
    V = np.array([p[0] for p in pairs]); Y = np.array([p[1] for p in pairs], float)
    A = np.vstack([np.ones_like(V), V]).T
    (y0, yunit), *_ = np.linalg.lstsq(A, Y, rcond=None)
    if not (0.75 < (yunit / yunit_guess) < 1.25):
        raise AlignError(f"垂直尺度異常 ratio={yunit/yunit_guess:.3f}")

    # 同一格線、不同印刷版（例如表頭有無色塊橫幅）靠表上方的整幅橫線數區分；
    # 模板未指定則不檢查。否則兩版模板都對得上，align_any 會拿到錯版的 ROI。
    above = tpl["anchor"].get("above_lines")
    if above:
        n = sum(1 for y in hp if y0 - 0.35 * yunit < y < y0 - 0.04 * yunit)
        if not (above[0] <= n <= above[1]):
            raise AlignError(f"表頭版式不符（表上方整幅橫線 {n} 條，預期 {above[0]}–{above[1]}）")

    def mapper(u, v): return (x0 + u * tw, y0 + v * yunit)
    diag = dict(table_x=[int(x0), int(x1)], table_w=int(tw), y_top=float(y0),
                y_unit=float(yunit), rows_matched=len(pairs),
                scale_ratio=round(float(yunit / yunit_guess), 4),
                vlines=vp, hlines=hp)
    return mapper, diag

def crop(img, mapper, roi, pad=3):
    """回傳 (影像, 覆蓋率)。覆蓋率 = 實際取到的面積 / 模板要求的面積。
       截圖被裁掉的列（例如只拍到表格上半部）覆蓋率會偏低，上游據此標記
       out_of_frame，而不是拿殘缺條帶硬 OCR。"""
    h, w = img.shape[:2]
    x1, y1 = mapper(roi["u1"], roi["v1"]); x2, y2 = mapper(roi["u2"], roi["v2"])
    want = max(1.0, (x2 - x1) * (y2 - y1))
    X1, Y1 = max(0, int(x1) - pad), max(0, int(y1) - pad)
    X2, Y2 = min(w, int(x2) + pad), min(h, int(y2) + pad)
    if X2 <= X1 or Y2 <= Y1: return None, 0.0
    got = (min(w, x2) - max(0, x1)) * (min(h, y2) - max(0, y1))
    return img[Y1:Y2, X1:X2], round(max(0.0, got) / want, 3)
