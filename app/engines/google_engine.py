# -*- coding: utf-8 -*-
"""Google OCR 引擎：Cloud Vision（DOCUMENT_TEXT_DETECTION）與 Document AI Enterprise OCR（v2.1.1）。
   兩者都只回傳「整張的文字 + 每字框」，不會依欄位分好 —— 這裡用模板座標把每個字分配到
   中心點落在的欄位框，再組成與雲端 Gemini 同形的 raw（{key: 文字, confidence: {...}}），
   之後的約束檢查、投票、評分全部沿用 cloud_engine.build_fields / src/rules.py。

   資料處理規則（shuilu-ocr-fde-guide.md §一）：
   - 只用同步呼叫（images:annotate、:process），影像以 base64 內嵌，不用 gs://、不用 batch/async。
   - 錯誤訊息只帶 HTTP 狀態與 Google 錯誤碼，不帶回應內容；本模組不寫任何 log。
   - 原始回應解析完即釋放，只回傳每欄位文字與信心值。"""
import os, time, threading, importlib.util
from concurrent.futures import ThreadPoolExecutor
import httpx
from ..config import VISION_KEY_ENV
from .. import imaging

PRICE_PER_CALL = 0.0015          # 兩者皆為每千張／頁 $1.50（每月前 1,000 免費，這裡不扣）
SCOPES = ['https://www.googleapis.com/auth/cloud-platform']


class GoogleError(RuntimeError):
    def __init__(self, msg, kind='error'):
        super().__init__(msg); self.kind = kind


def _encode(img):
    """回傳 (base64 字串, mime, 位元組數)。PNG 保真，過大才退 JPEG（沿用 imaging.to_data_url 的門檻）。"""
    url, nbytes, fmt = imaging.to_data_url(img)
    return url.split(',', 1)[1], f'image/{fmt}', nbytes


def _error_msg(api, r):
    """只取 Google 標準錯誤物件的 code / status / message，不帶任何回應本文。"""
    try:
        e = r.json().get('error') or {}
        return f'{api} 回應 {r.status_code} {e.get("status") or ""}：{(e.get("message") or "")[:200]}'.strip()
    except Exception:
        return f'{api} 回應 {r.status_code}'


class RateLimiter:
    """每分鐘最多 rpm 次請求（滑動 60 秒窗），跨執行緒共用。Document AI 的線上處理配額是
       「每處理器類型、每區域、每分鐘」計算，同時處理多張 × 每張多讀很容易一次打滿。"""
    def __init__(self):
        self._lock = threading.Lock(); self._sent = []

    def wait(self, rpm):
        if not rpm or rpm <= 0: return
        while True:
            with self._lock:
                now = time.time()
                self._sent = [t for t in self._sent if now - t < 60]
                if len(self._sent) < rpm:
                    self._sent.append(now); return
                delay = 60 - (now - self._sent[0]) + 0.05
            time.sleep(delay)


def _retry_after(r):
    try: return max(1.0, min(60.0, float(r.headers.get('Retry-After'))))
    except (TypeError, ValueError): return None


def _post(api, url, headers, body, timeout, limiter=None, rpm=0):
    """同步 POST。5xx 重試兩次；429（配額用盡）退避 10/20/40 秒再試，合計約 70 秒，足以跨過一個配額分鐘。
       仍失敗就記為錯誤，之後可在批次上按「重試錯誤」。回傳解析後的 JSON 與延遲秒數。"""
    last = None
    for attempt in range(4):
        if attempt == 3 and getattr(last, 'kind', None) != 'quota': break   # 第 4 次只留給 429
        if limiter: limiter.wait(rpm)
        t0 = time.time()
        try:
            with httpx.Client(timeout=httpx.Timeout(timeout, connect=15)) as c:
                r = c.post(url, headers={'Content-Type': 'application/json; charset=utf-8', **headers}, json=body)
        except httpx.TimeoutException:
            last = GoogleError(f'{api} 請求逾時（{timeout}s）', 'timeout'); time.sleep(2); continue
        except httpx.HTTPError as e:
            last = GoogleError(f'{api} 連線失敗：{type(e).__name__}', 'network'); time.sleep(2); continue
        if r.status_code == 200:
            return r.json(), round(time.time() - t0, 2)
        msg = _error_msg(api, r)
        if r.status_code in (401, 403): raise GoogleError(msg, 'auth')
        if r.status_code == 429:
            last = GoogleError(msg, 'quota')
            if attempt < 3: time.sleep(_retry_after(r) or 10 * 2 ** attempt)
            continue
        if r.status_code in (500, 502, 503, 504):
            last = GoogleError(msg, 'retry')
            if attempt < 2: time.sleep(2 + attempt * 2)
            continue
        raise GoogleError(msg, 'http')
    raise last


# ── 字框 → 欄位 ────────────────────────────────────────────────
def _box(poly, w=None, h=None):
    """Vision 的 vertices（像素）或 Document AI 的 normalizedVertices（0–1，需乘影像寬高）。
       座標值為 0 時 Google 會省略該鍵，一律補 0。"""
    if w is None:
        pts = poly.get('vertices') or []
        xs = [p.get('x', 0) for p in pts]; ys = [p.get('y', 0) for p in pts]
    else:
        pts = poly.get('normalizedVertices') or []
        xs = [p.get('x', 0) * w for p in pts]; ys = [p.get('y', 0) * h for p in pts]
    if not xs: return None
    return min(xs), min(ys), max(xs), max(ys)


def map_symbols(symbols, field_boxes):
    """symbols: [(文字, 信心或None, (x1,y1,x2,y2))]，座標與 field_boxes 同一套（外送影像像素）。
       每個字依中心點分到包含它的欄位框；重疊時取面積最小的框。
       回傳 ({key: 文字}, {key: 最低信心}, 未落入任何欄位的字數)。"""
    per = {k: [] for k in field_boxes}
    unassigned = 0
    for text, conf, (x1, y1, x2, y2) in symbols:
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        hits = [k for k, (a, b, c, d) in field_boxes.items() if a <= cx <= c and b <= cy <= d]
        if not hits: unassigned += 1; continue
        k = min(hits, key=lambda k: (field_boxes[k][2] - field_boxes[k][0]) * (field_boxes[k][3] - field_boxes[k][1]))
        per[k].append((text, conf, x1, y1, x2, y2))
    texts, confs = {}, {}
    for k, syms in per.items():
        texts[k] = _reading_order(syms)
        cs = [s[1] for s in syms if s[1] is not None]
        if cs: confs[k] = round(min(cs), 3)
    return texts, confs, unassigned


def _reading_order(syms):
    """依行（中心 y）分群、行內依 x 排序；字距大於半個字高即插入空格，行與行之間也以空格分隔
       （與雲端 Gemini 「多個以空格分隔」的輸出慣例一致）。"""
    if not syms: return ''
    hs = sorted(s[5] - s[3] for s in syms); mh = max(hs[len(hs) // 2], 1)
    lines = []
    for s in sorted(syms, key=lambda s: (s[3] + s[5]) / 2):
        cy = (s[3] + s[5]) / 2
        if lines and abs(cy - lines[-1][0]) <= mh * 0.5:
            ln = lines[-1]; ln[1].append(s); ln[0] = sum((t[3] + t[5]) / 2 for t in ln[1]) / len(ln[1])
        else:
            lines.append([cy, [s]])
    out = []
    for _, ln in lines:
        ln.sort(key=lambda s: s[2])
        buf = ln[0][0]
        for prev, s in zip(ln, ln[1:]):
            buf += (' ' if s[2] - prev[4] > mh * 0.5 else '') + s[0]
        out.append(buf)
    return ' '.join(out)


def field_boxes(tpl, keys, mapper, offset, scale):
    """模板欄位框（頁面座標）→ 外送影像座標。scale = 外送寬 / 裁切寬（limit_width 縮放）。"""
    ox, oy = offset; out = {}
    for k in keys:
        x1, y1, x2, y2 = imaging.roi_box(mapper, tpl.rois[k])
        out[k] = ((x1 - ox) * scale, (y1 - oy) * scale, (x2 - ox) * scale, (y2 - oy) * scale)
    return out


# ── 引擎共用骨架 ──────────────────────────────────────────────
class _GoogleOCR:
    id = name = None

    def __init__(self, settings):
        self.s = settings

    def _call(self, b64, mime, w, h):
        """回傳 (symbols, 延遲秒數, 額外資訊 dict)。symbols 座標為外送影像像素。"""
        raise NotImplementedError

    def recognize(self, payload_img, offset, mapper, tpl, keys, passes=1):
        """payload_img 是 imaging.payload_crop 的結果（已遮蔽），offset 是它在頁面上的左上角。
           勾選欄位 OCR 讀不出來，不納入對應（由地端墨跡密度判斷）。"""
        text_keys = [k for k in keys if tpl.rois[k]['type'] != 'checkbox']
        base = imaging.limit_width(payload_img)
        scale = base.shape[1] / payload_img.shape[1]
        boxes = field_boxes(tpl, text_keys, mapper, offset, scale)
        variants = [base, imaging.variant_clahe(base)][:max(1, passes)]

        def one(i):
            img = variants[i]; h, w = img.shape[:2]
            b64, mime, nbytes = _encode(img)
            symbols, latency, extra = self._call(b64, mime, w, h)
            del b64
            texts, confs, unassigned = map_symbols(symbols, boxes)
            raw = dict(texts, confidence=confs, notes='')
            return dict(raw=raw, usage={'cost': PRICE_PER_CALL}, provider='google', model=self.model_label(),
                        gen_id=None, latency_s=latency, image_bytes=nbytes, image_fmt=mime.split('/')[1],
                        variant='original' if i == 0 else 'clahe', reads_checkbox=False,
                        n_symbols=len(symbols), unassigned=unassigned,
                        boxes=[[round(v, 1) for v in s[2]] for s in symbols],   # 只有座標（外送影像像素），供疊圖除錯
                        **extra)
        with ThreadPoolExecutor(max_workers=len(variants)) as ex:
            return list(ex.map(one, range(len(variants))))

    def public(self):
        return dict(id=self.id, name=self.name, installed=self.installed, reason=self.why_unavailable(),
                    model=self.model_label())


class VisionEngine(_GoogleOCR):
    id, name = 'gvision', 'Google Cloud Vision'

    @property
    def installed(self):
        return bool(self.s.vision_api_key)

    def why_unavailable(self):
        return None if self.installed else f'未設定 {VISION_KEY_ENV}（.env 或環境變數）'

    def model_label(self):
        return f'vision DOCUMENT_TEXT_DETECTION {self.s.get("gvision_model")}'

    def _call(self, b64, mime, w, h):
        if not self.installed: raise GoogleError(self.why_unavailable(), 'no_key')
        body = {'requests': [{'image': {'content': b64},
                              'features': [{'type': 'DOCUMENT_TEXT_DETECTION', 'model': self.s.get('gvision_model')}]}]}
        j, latency = _post('Vision', f'{self.s.get("gvision_base_url")}/images:annotate',
                           {'x-goog-api-key': self.s.vision_api_key}, body, self.s.get('google_timeout_s'))
        del body
        res = (j.get('responses') or [{}])[0]
        if res.get('error'):
            e = res['error']; raise GoogleError(f'Vision 錯誤 {e.get("code")}：{(e.get("message") or "")[:200]}', 'api')
        symbols = []
        for page in (res.get('fullTextAnnotation') or {}).get('pages') or []:
            for blk in page.get('blocks') or []:
                for para in blk.get('paragraphs') or []:
                    for word in para.get('words') or []:
                        for sym in word.get('symbols') or []:
                            b = _box(sym.get('boundingBox') or {})
                            if b and sym.get('text'): symbols.append((sym['text'], sym.get('confidence'), b))
        del j, res
        return symbols, latency, {}


class _HttpxAuthRequest:
    """google-auth 的 transport 介面（google.auth.transport.Request）用 httpx 實作，
       免得為了刷新 ADC token 多裝 requests/urllib3。"""
    class _Resp:
        def __init__(self, r): self.status, self.headers, self.data = r.status_code, r.headers, r.content

    def __call__(self, url, method='GET', body=None, headers=None, timeout=None, **kw):
        import google.auth.exceptions
        try:
            r = httpx.request(method, url, content=body, headers=headers, timeout=timeout or 30)
        except httpx.HTTPError as e:
            raise google.auth.exceptions.TransportError(f'{type(e).__name__}') from e
        return self._Resp(r)


class DocAIEngine(_GoogleOCR):
    id, name = 'docai', 'Google Document AI OCR'
    TOKEN_ENV = 'DOCAI_ACCESS_TOKEN'      # 測試用：直接給 token（例 gcloud auth print-access-token 或假伺服器）

    def __init__(self, settings):
        super().__init__(settings)
        self._creds = None; self._lock = threading.Lock(); self._miss_at = 0.0
        self._limiter = RateLimiter()

    NEG_TTL_S = 30   # 找不到憑證時，30 秒內不再重找（/api/status 每次輪詢都會問；非 GCP 主機上探測 metadata 伺服器可能卡數秒）

    def _credentials(self):
        """Application Default Credentials（gcloud auth application-default login）。Document AI 不收 API 金鑰。
           成功的結果永久快取；失敗只快取 NEG_TTL_S 秒 —— 執行中才登入也能生效，不必重啟。"""
        with self._lock:
            if self._creds is None and time.time() - self._miss_at >= self.NEG_TTL_S:
                try:
                    import google.auth
                    self._creds, _ = google.auth.default(scopes=SCOPES, quota_project_id=self.s.get('docai_quota_project'))
                except Exception:
                    self._miss_at = time.time()
            return self._creds

    @property
    def installed(self):
        return self.why_unavailable() is None

    def why_unavailable(self):
        if os.environ.get(self.TOKEN_ENV): return None
        if importlib.util.find_spec('google.auth') is None: return '此環境未安裝 google-auth（pip install google-auth）'
        if self._credentials() is None:
            return ('找不到 Google 應用程式預設憑證：請執行 gcloud auth application-default login 與 '
                    'gcloud auth application-default set-quota-project ljm-shuilu-ocr')
        return None

    def model_label(self):
        ver = self.s.get('docai_processor').rsplit('/', 1)[-1]
        hints = self.s.get('docai_language_hints')
        return f'docai {ver}' + (f' hints={hints}' if hints else '')

    def _auth_headers(self):
        tok = os.environ.get(self.TOKEN_ENV)
        if tok: return {'Authorization': f'Bearer {tok}', 'x-goog-user-project': self.s.get('docai_quota_project')}
        creds = self._credentials()
        if creds is None: raise GoogleError(self.why_unavailable(), 'no_key')
        headers = {}
        with self._lock:
            try:
                if not creds.valid: creds.refresh(_HttpxAuthRequest())
            except Exception as e:
                raise GoogleError(f'Google 憑證刷新失敗（{type(e).__name__}），請重新執行 gcloud auth application-default login', 'auth')
            creds.apply(headers)
        return headers

    def _call(self, b64, mime, w, h):
        ocr = {'enableSymbol': True}
        if self.s.get('docai_quality_scores'): ocr['enableImageQualityScores'] = True
        hints = [x.strip() for x in (self.s.get('docai_language_hints') or '').split(',') if x.strip()]
        if hints: ocr['hints'] = {'languageHints': hints}
        body = {'rawDocument': {'mimeType': mime, 'content': b64}, 'processOptions': {'ocrConfig': ocr}}
        j, latency = _post('Document AI', f'{self.s.get("docai_base_url")}/{self.s.get("docai_processor")}:process',
                           self._auth_headers(), body, self.s.get('google_timeout_s'),
                           limiter=self._limiter, rpm=int(self.s.get('docai_rpm') or 0))
        del body
        doc = j.get('document') or {}
        text = doc.get('text') or ''
        symbols, quality = [], None
        for page in doc.get('pages') or []:
            # 有 symbols（enableSymbol）就逐字分配；沒有才退回 tokens（CJK 的 token 可能跨欄位）
            items = page.get('symbols') or page.get('tokens') or []
            for it in items:
                lay = it.get('layout') or {}
                b = _box(lay.get('boundingPoly') or {}, w, h)
                t = _anchor_text(text, lay.get('textAnchor') or {}).strip()
                if b and t: symbols.append((t, lay.get('confidence'), b))
            q = page.get('imageQualityScores')
            if q and quality is None:
                quality = dict(score=q.get('qualityScore'),
                               defects={d.get('type', '').split('/')[-1]: round(d.get('confidence', 0), 3)
                                        for d in q.get('detectedDefects') or [] if d.get('confidence', 0) >= 0.5})
        del j, doc, text
        return symbols, latency, {'quality': quality}


def _anchor_text(text, anchor):
    """textAnchor.textSegments 的 startIndex 為 0 時會被省略（int64 以字串傳回）。"""
    return ''.join(text[int(s.get('startIndex', 0)):int(s.get('endIndex', 0))] for s in anchor.get('textSegments') or [])
