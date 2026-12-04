# -*- coding: utf-8 -*-
"""手機斜拍的透視校正 —— 僅在 align.align_auto() 已經失敗後才被呼叫的救援步驟。
   不認模板、不判斷內容，只找畫面中最像「表格外框」的四邊形並攤平回矩形；
   攤平後仍要通過 align.py 原本的格線 snap／尺度檢查，這裡的把關只是擋掉明顯不合理的
   幾何（避免拿雜訊當表格線硬套），真正決定接受或拒收的仍是 align_auto() 既有邏輯。"""
import math
import cv2, numpy as np

_MARGIN = 0.06          # 交點容許超出畫面邊界的比例（雜訊/抓線誤差留一點餘裕）
_MIN_AREA_FRAC = 0.15   # 四邊形面積至少要佔畫面這個比例，否則視為抓錯線


def _segments(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    e = cv2.Canny(g, 60, 180)
    h, w = img.shape[:2]
    lines = cv2.HoughLinesP(e, 1, np.pi / 360, threshold=100,
                            minLineLength=int(min(w, h) * 0.2), maxLineGap=25)
    if lines is None: return []
    return [tuple(int(v) for v in l) for l in np.asarray(lines).reshape(-1, 4)]


def _classify(segs):
    """依角度分成「偏水平」「偏垂直」兩族，角度不要求接近 0°/90°
       —— 斜拍造成的透視會讓上緣與下緣不再平行，仍要能各自被分進同一族。"""
    horiz, vert = [], []
    for x1, y1, x2, y2 in segs:
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180
        if ang > 90: ang -= 180        # 折疊到 (-90, 90]，線本身無方向性
        (horiz if abs(ang) <= 45 else vert).append((x1, y1, x2, y2))
    return horiz, vert


def _group(segs, pos, span):
    """依位置（橫向線取平均 y、縱向線取平均 x）分群：同一條實體線常因反鋸齒
       被 Hough 拆成數段、偏移數 px，需先合併才量得出完整長度。span 故意抓得很小
       ——只用來黏合同一條線的碎片，不該把畫面上不同的線混成一群。"""
    if not segs: return []
    segs = sorted(segs, key=pos)
    groups = [[segs[0]]]
    for s in segs[1:]:
        (groups[-1].append(s) if pos(s) - pos(groups[-1][-1]) <= span else groups.append([s]))
    return groups


def _fit(group):
    """群內所有端點做最小平方直線擬合，保留實際斜率（透視下線並非正水平/正垂直）。
       回傳 (line_coeffs, span)；span = 端點沿線方向的最大跨距，決定這條線夠不夠長。"""
    pts = np.array([p for seg in group for p in ((seg[0], seg[1]), (seg[2], seg[3]))], np.float32)
    vx, vy, x0, y0 = [float(v) for v in cv2.fitLine(pts, cv2.DIST_L2, 0, 0.01, 0.01).flatten()]
    proj = pts[:, 0] * vx + pts[:, 1] * vy
    span = float(proj.max() - proj.min())
    p1, p2 = (x0 - vx * 1e4, y0 - vy * 1e4), (x0 + vx * 1e4, y0 + vy * 1e4)
    a, b = p2[1] - p1[1], p1[0] - p2[0]
    return (a, b, a * p1[0] + b * p1[1]), span


def _intersect(l1, l2):
    a1, b1, c1 = l1; a2, b2, c2 = l2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-6: return None
    return ((c1 * b2 - c2 * b1) / det, (a1 * c2 - a2 * c1) / det)


def _convex(pts):
    signs = []
    for i in range(4):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % 4]; x3, y3 = pts[(i + 2) % 4]
        signs.append((x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2))
    return all(s > 0 for s in signs) or all(s < 0 for s in signs)


def _area(pts):
    s = sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4))
    return abs(s) / 2.0


def _qualified(groups, thresh):
    """回傳依位置排序、合併後跨距達門檻的 (a,b,c) 線方程式。"""
    out = []
    for g in groups:
        coeffs, span = _fit(g)
        if span >= thresh: out.append(coeffs)
    return out


def find_quad(img):
    """找表格外框的四個角點 (TL, TR, BR, BL)，找不到或幾何不合理回傳 None。"""
    h, w = img.shape[:2]
    horiz, vert = _classify(_segments(img))
    hgroups = _group(horiz, lambda s: (s[1] + s[3]) / 2, max(10, 0.02 * h))
    vgroups = _group(vert, lambda s: (s[0] + s[2]) / 2, max(10, 0.02 * w))
    # 直向門檻比橫向寬鬆許多：表格本身可能只佔一張直拍全頁照片高度的一小部分
    # （橫向填滿畫面是既有的拍攝建議，align.py 的 table_w 檢查也只約束橫向）。
    hlines = _qualified(hgroups, 0.5 * w)
    vlines = _qualified(vgroups, 0.15 * h)
    if len(hlines) < 2 or len(vlines) < 2: return None

    top, bot = hlines[0], hlines[-1]
    left, right = vlines[0], vlines[-1]
    tl, tr = _intersect(top, left), _intersect(top, right)
    bl, br = _intersect(bot, left), _intersect(bot, right)
    if None in (tl, tr, bl, br): return None

    quad = [tl, tr, br, bl]
    for x, y in quad:
        if not (-_MARGIN * w <= x <= (1 + _MARGIN) * w and -_MARGIN * h <= y <= (1 + _MARGIN) * h):
            return None
    if not _convex(quad): return None
    if _area(quad) < _MIN_AREA_FRAC * w * h: return None
    return quad


def try_rectify(img):
    """找到四邊形就攤平成正矩形回傳新影像；找不到或幾何不合理回傳 None
       （呼叫端在 None 時應照舊拒收，不是本函式的責任去判斷內容是否為本表單）。"""
    quad = find_quad(img)
    if quad is None: return None
    tl, tr, br, bl = quad
    W = max(math.hypot(tr[0] - tl[0], tr[1] - tl[1]), math.hypot(br[0] - bl[0], br[1] - bl[1]))
    H = max(math.hypot(bl[0] - tl[0], bl[1] - tl[1]), math.hypot(br[0] - tr[0], br[1] - tr[1]))
    if W < 10 or H < 10: return None

    src = np.float32([tl, tr, br, bl])
    dst = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, M, (int(round(W)), int(round(H))),
                               flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def confident(diag, tpl):
    """校正後的影像殘留的透視失真，常讓 align.py 自身的格線偵測只抓到稀疏、
       部分錯誤的候選線，卻仍巧合通過「至少 3 條列線」這個寬鬆門檻 —— 數字上
       自洽（scale_ratio 接近 1）不代表真的對到正確的列，曾實測抓到對位到
       錯誤列、但通過所有既有檢查的案例。校正後的結果因此要求「每一條列線都
       snap 到」，用掃描件本來就毫不費力達到的標準，過濾掉這種巧合式誤鎖定。"""
    return diag.get('rows_matched', 0) >= len(tpl['anchor']['row_v'])
