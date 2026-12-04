# -*- coding: utf-8 -*-
"""欄位型別約束與後處理。每種型別有自己的合法字集與驗證規則，
   OCR 只是候選來源，最終值一定要通過該欄位的規則才算 accepted。"""
import re, cv2, numpy as np
from opencc import OpenCC
_t = OpenCC('s2twp')                       # 簡→正體(台灣用字)

CJK_DIGIT = {'零':0,'〇':0,'○':0,'0':0,'壹':1,'一':1,'1':1,'貳':2,'贰':2,'二':2,'兩':2,'两':2,'2':2,
             '參':3,'叁':3,'三':3,'3':3,'肆':4,'四':4,'4':4,'伍':5,'五':5,'5':5,'陸':6,'陆':6,'六':6,'6':6,
             '柒':7,'七':7,'7':7,'捌':8,'八':8,'8':8,'玖':9,'九':9,'9':9}
CJK_TEN = {'拾','十'}
EMPTY_MARK = {'x','X','×','✗','╳','/','／','-','—','_','﹏','∕'}

def to_trad(s): return _t.convert(s or '')

def _clean(s, first_line=False):
    s = (s or '')
    s = re.sub(r'<think>.*?</think>', ' ', s, flags=re.S)   # 模型會吐 think 區塊
    s = re.sub(r'<[^>]*>?', ' ', s)                        # 含未閉合的 <img src="...
    s = re.sub(r'!\[[^\]]*\]\([^)]*\)', ' ', s)
    s = re.sub(r'```(?:markdown|md)?', ' ', s)
    s = re.sub(r'[|*#>]', ' ', s)                          # markdown 殘留
    if first_line:
        for ln in s.splitlines():
            if ln.strip(): s = ln; break
    return re.sub(r'\s+', ' ', s).strip()

def parse_cjk_num(s):
    """國字大寫 → int。支援單字(貳=2)與複合(壹拾伍=15)。空白/打叉 → 0。
       金額欄位設計上只寫國字大寫，故此處「不接受阿拉伯數字」——
       避免模型把印刷刪節線或雜訊吐成 '1' 而污染金額。
       逐行掃描：取第一個含國字數字的行；都沒有但出現打叉/空白則視為零。"""
    raw = _clean(s)
    lines = [l for l in re.split(r'[\n]+', re.sub(r'<think>.*?</think>', ' ', s or '', flags=re.S)) if l.strip()]
    lines = [_clean(l) for l in lines] or [raw]
    saw_mark = False
    for ln in lines:
        core = ''.join(ch for ch in ln if (ch in CJK_DIGIT and not ch.isascii()) or ch in CJK_TEN)
        if core:
            total, cur, seen = 0, None, False
            for ch in core:
                if ch in CJK_TEN:
                    total += (cur if cur is not None else 1) * 10; cur = None; seen = True
                else:
                    cur = CJK_DIGIT[ch]; seen = True
            if cur is not None: total += cur
            return (total, 'ok')
        stripped = re.sub(r'[\s_.:;,\-—–]', '', ln)
        if stripped and all(c in EMPTY_MARK for c in stripped): saw_mark = True
        if not stripped: saw_mark = True
    return (0, 'empty') if saw_mark else (None, 'unparsed')

def parse_digits(s, lo=None, hi=None):
    s = _clean(s, first_line=True)
    m = re.findall(r'\d+', s)
    if not m: return (None, 'empty' if not s else 'unparsed')
    v = int(m[0])
    if lo is not None and not (lo <= v <= hi): return (v, 'out_of_range')
    return (v, 'ok')

def parse_money(s):
    """阿拉伯數字金額（功德金欄）→ int。容許千分位逗號與「元」字；
       與 parse_digits 不同，'2,500' 是一個數而不是 2；功德金皆為整數元，
       手寫逗號常被讀成句點，故「.後接恰 3 位」也視為千分位。"""
    s = _clean(s, first_line=True)
    m = re.search(r'\d{1,3}(?:[,，.]\d{3})+(?!\d)|\d+', s)
    if not m: return (None, 'empty' if not s else 'unparsed')
    return (int(re.sub(r'\D', '', m.group(0))), 'ok')

def parse_roc_id(s):
    s = re.sub(r'[^0-9A-Za-z]', '', _clean(s)).upper()
    m = re.search(r'[A-Z]\d{9}', s)
    if m:
        v = m.group(0)
        return (v, 'ok' if _roc_id_ok(v) else 'checksum_fail')
    return (s or None, 'empty' if not s else 'unparsed')

def _roc_id_ok(v):
    L = "ABCDEFGHJKLMNPQRSTUVXYWZIO"
    if len(v) != 10 or v[0] not in L: return False
    n = L.index(v[0]) + 10
    tot = n // 10 + (n % 10) * 9
    for i, c in enumerate(v[1:9]): tot += int(c) * (8 - i)
    return (tot + int(v[9])) % 10 == 0

SERIAL_LEN = 10          # 內壇樂捐表原樂捐表編號固定 10 碼；其他表單由模板 serial_len 指定

def parse_serial(s, optional=False, n=SERIAL_LEN):
    s = _clean(s)
    nums = sorted(set(re.findall(r'\d{%d,}' % min(6, n), s)))
    if not nums:
        return ([], 'empty')
    good = [x for x in nums if len(x) == n]
    if good:
        return (good, 'ok' if len(good) == len(nums) else 'partial_len_mismatch')
    return (nums, 'len_mismatch')

def parse_person(s, strip_prefix=None):
    s = _clean(to_trad(s), first_line=True)
    if strip_prefix: s = re.sub(r'^\s*' + re.escape(strip_prefix) + r'\s*', '', s)
    s = re.sub(r'^[0-9]+[.、,]\s*', '', s)
    s = re.sub(r'[^一-鿿A-Za-z·\s]', '', s).strip()
    if not s: return (None, 'empty')
    return (s, 'ok' if 2 <= len(s.replace(' ', '')) <= 12 else 'suspicious_length')

def checkbox_state(crop):
    """打勾用影像密度判定，不用 OCR —— 印刷方框內部有筆劃即視為勾選。"""
    if crop is None or crop.size == 0: return (None, 0.0)
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (64, 64), interpolation=cv2.INTER_AREA)
    bw = (g < 150).astype(np.uint8)
    inner = bw[16:48, 16:48]                     # 內縮 25%，排除印刷框線
    ratio = float(inner.mean())
    return (ratio > 0.10, round(ratio, 4))

def strip_rules(crop, frac=0.55):
    """移除印刷格線（長橫線＋長直線），只留手寫筆劃。
       身分證字號欄是逐字方格，直線不扣掉會讓空白欄位誤判為有字。"""
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    bw = (g < 150).astype(np.uint8) * 255
    h, w = bw.shape
    hk = cv2.getStructuringElement(cv2.MORPH_RECT, (max(12, int(w * frac)), 1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(10, int(h * 0.70))))
    lines = cv2.bitwise_or(cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk),
                           cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk))
    lines = cv2.dilate(lines, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    return cv2.subtract(bw, lines)

def has_ink(crop, thr=0.010):
    """是否有手寫墨跡。先扣掉印刷長橫線，否則空欄位的刪節線會被誤判成有字，
       模型再從一條線幻覺出數字。"""
    if crop is None or crop.size == 0: return (False, 0.0)
    ink = strip_rules(crop) > 0
    r = float(ink.mean())
    return (r > thr, round(r, 5))


def glyph_boxes(crop, min_area_frac=0.006, top_max=0.72):
    """回傳手寫字的水平切分範圍 [(x1,x2), ...]（已扣印刷格線、依 x 排序）。
       以「框頂位置」而非質心過濾：真正的干擾是從下緣侵入的鄰欄文字（框頂很低），
       而本欄寫得偏低偏長的筆劃框頂仍在上半部，不該被誤刪。"""
    if crop is None or crop.size == 0: return []
    ink = strip_rules(crop)
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE,
                           cv2.getStructuringElement(cv2.MORPH_RECT, (3, 9)))
    n, _, stats, cent = cv2.connectedComponentsWithStats((ink > 0).astype(np.uint8), 8)
    H, W = ink.shape; A = H * W
    keep = [stats[i] for i in range(1, n)
            if stats[i, cv2.CC_STAT_AREA] > A * min_area_frac
            and stats[i, cv2.CC_STAT_TOP] < top_max * H]
    if not keep: return []
    keep.sort(key=lambda b: b[cv2.CC_STAT_LEFT])
    merged = []
    for b in keep:
        x1, w = b[cv2.CC_STAT_LEFT], b[cv2.CC_STAT_WIDTH]; x2 = x1 + w
        if merged and x1 < merged[-1][1] - w * 0.35:
            merged[-1][1] = max(merged[-1][1], x2)
        else:
            merged.append([x1, x2])
    return [(int(a), int(b)) for a, b in merged]

def count_glyphs(crop, min_area_frac=0.006, top_max=0.72):
    """數手寫連通元件的個數（扣掉印刷格線）。這是與 OCR 互相獨立的訊號：
       字數對不上模型輸出長度，代表模型漏字或多字。"""
    return len(glyph_boxes(crop, min_area_frac, top_max))
