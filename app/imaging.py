# -*- coding: utf-8 -*-
"""影像層：解碼上傳檔（PNG/JPG/PDF/HEIC）、對位、遮蔽、外送裁切、欄位裁切。
   這一層不依賴任何模型 —— 地端與雲端引擎都先經過這裡，遮蔽發生在任何辨識之前。"""
import io, os, sys, base64
import numpy as np, cv2
from .config import SRC, MODEL_DIR

if str(SRC) not in sys.path: sys.path.insert(0, str(SRC))
from align import align_auto, crop as roi_crop, AlignError      # noqa: E402
from rectify import try_rectify, confident                       # noqa: E402
import fields as F                                              # noqa: E402

IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp'}
MASK_COLOR = (230, 230, 230)          # 淺灰：肉眼可見已遮蔽，但不會產生干擾表格線偵測的強邊緣
MAX_PDF_PAGES = 30


def decode_upload(filename: str, data: bytes):
    """回傳 [(頁名, BGR影像)]。PDF 逐頁轉 200dpi；HEIC 走 pillow-heif。"""
    ext = os.path.splitext(filename)[1].lower()
    base = os.path.splitext(os.path.basename(filename))[0]
    if ext == '.pdf':
        import pymupdf
        doc = pymupdf.open(stream=data, filetype='pdf')
        out = []
        for i, page in enumerate(doc):
            if i >= MAX_PDF_PAGES: break
            pix = page.get_pixmap(matrix=pymupdf.Matrix(200 / 72, 200 / 72), alpha=False)
            arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)
            bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR) if pix.n == 3 else cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
            out.append((f'{base}.pdf#p{i+1}' if len(doc) > 1 else filename, bgr))
        return out
    if ext in ('.heic', '.heif'):
        from PIL import Image
        import pillow_heif
        pillow_heif.register_heif_opener()
        im = Image.open(io.BytesIO(data)).convert('RGB')
        return [(filename, cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR))]
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        # 副檔名不明時再用 PIL 試一次（例如 EXIF 旋轉的 JPG）
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
        arr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    if ext in ('.jpg', '.jpeg'):
        try:
            from PIL import Image, ImageOps
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
            arr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
        except Exception:
            pass
    return [(filename, arr)]


def align_any(img, templates):
    """依序嘗試所有已登錄模板；全部失敗才拒收，並保留每個模板的失敗原因。
       全部模板對原圖都失敗時，才試一次透視校正（手機斜拍救援），再用校正後的影像
       整輪重跑同一個迴圈 —— 原圖就能對上的情況完全不會走到這裡。"""
    errors, hits = [], []
    for t in templates:
        try:
            mapper, diag, img2 = align_auto(img, t.data)
            hits.append((diag['rows_matched'] / len(t.data['anchor']['row_v']), t, mapper, diag, img2))
        except AlignError as e:
            errors.append(f'{t.version}: {e}')
    if hits:
        # 不取「第一個通過的」：列線少的模板（內壇樂捐表 5 條、門檻 3 條）會巧合命中
        # 別種表單，實測先修法會認捐表有 8/21 張被 neitan_renew_v1 以 3/5 列線接受。
        # 取列線命中比例最高者；同分時保留原本的模板順序。
        _, t, mapper, diag, img2 = max(hits, key=lambda h: h[0])
        return t, mapper, diag, img2

    rectified = try_rectify(img)
    if rectified is not None:
        for t in templates:
            try:
                mapper, diag, img2 = align_auto(rectified, t.data)
                if not confident(diag, t.data):
                    # 見 rectify.confident：校正後僅勉強壓線通過比誠實拒收更危險。
                    raise AlignError(f"僅 {diag['rows_matched']}/{len(t.data['anchor']['row_v'])} 列線通過，信心不足")
                diag['perspective_corrected'] = True
                return t, mapper, diag, img2
            except AlignError as e:
                errors.append(f'{t.version} (透視校正後): {e}')
    raise AlignError('；'.join(errors))


def mapper_from_diag(diag):
    x0, tw, y0, yu = diag['table_x'][0], diag['table_w'], diag['y_top'], diag['y_unit']
    return lambda u, v: (x0 + u * tw, y0 + v * yu)


def roi_box(mapper, roi, pad_u=(0, 0), pad_v=(0, 0)):
    x1, y1 = mapper(roi['u1'] - pad_u[0], roi['v1'] - pad_v[0])
    x2, y2 = mapper(roi['u2'] + pad_u[1], roi['v2'] + pad_v[1])
    return [int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))]


def mask_regions(img, mapper, tpl, keys):
    """把指定欄位塗成淺灰。身分證字號欄向左延伸涵蓋「身分證字號」印刷標籤、向右到影像邊緣、
       上下各加安全邊 —— 寧可多遮，不可漏遮。回傳 (新影像, {key: [x1,y1,x2,y2]})。"""
    out = img.copy(); h, w = img.shape[:2]; boxes = {}
    for k in keys:
        roi = tpl.rois[k]
        if roi.get('mask_pad'):
            # 模板自訂遮蔽邊界 [左, 右, 上, 下]（u/v 單位）：欄位緊鄰其他要辨識的欄位時，
            # 預設的大安全邊會把鄰欄一起遮掉（例：先修法會認捐表身分證列正上方就是緣金總額）
            l, r, t_, b_ = roi['mask_pad']
            b = roi_box(mapper, roi, pad_u=(l, r), pad_v=(t_, b_))
            if roi.get('mask_to_edge'): b[2] = w
        elif roi.get('pii') == 'never':
            b = roi_box(mapper, roi, pad_u=(0.09, 0.05), pad_v=(0.04, 0.09))
            b[2] = w
        else:
            b = roi_box(mapper, roi, pad_u=(0.006, 0.006), pad_v=(0.02, 0.02))
        x1, y1 = max(0, b[0]), max(0, b[1]); x2, y2 = min(w, b[2]), min(h, b[3])
        if x2 > x1 and y2 > y1:
            out[y1:y2, x1:x2] = MASK_COLOR
        boxes[k] = [x1, y1, x2, y2]
    return out, boxes


def rule_mask(img):
    """印刷表格線的像素遮罩（與 align.detect_lines 同樣的形態學運算，再略為加粗）。"""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    hz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, w // 25), 1)))
    vt = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 18))))
    return cv2.dilate(cv2.bitwise_or(hz, vt), np.ones((3, 3), np.uint8)) > 0


def keep_rules(masked, img):
    """遮蔽後把遮蔽範圍內的印刷表格線還原（手寫筆跡不是長直線，不會留下）。
       大片遮蔽（例：身分證列 mask_to_edge）會把表格右框線整段抹掉，存檔影像就無法再對位 ——
       「重試錯誤」「重跑」與模板樣本都要從存檔影像重新對位。"""
    out = masked.copy(); keep = rule_mask(img)
    out[keep] = img[keep]
    return out


def payload_crop(img, mapper, tpl, keys, margin=0.045):
    """外送影像 = 所有要辨識欄位 ROI 的聯集（加一點邊）。模板沒定義的區域一律不外送。"""
    h, w = img.shape[:2]
    us = [tpl.rois[k]['u1'] for k in keys] + [tpl.rois[k]['u2'] for k in keys]
    vs = [tpl.rois[k]['v1'] for k in keys] + [tpl.rois[k]['v2'] for k in keys]
    x1, y1 = mapper(min(us) - margin, min(vs) - margin)
    x2, y2 = mapper(max(us) + margin, max(vs) + margin)
    X1, Y1 = max(0, int(x1)), max(0, int(y1)); X2, Y2 = min(w, int(x2) + 1), min(h, int(y2) + 1)
    return img[Y1:Y2, X1:X2].copy(), (X1, Y1)


def write_crops(img, mapper, tpl, keys, cdir):
    """為顯示與交叉訊號（墨跡、字數、勾選）產生欄位裁切。永不辨識的欄位不會出現在這裡。"""
    os.makedirs(cdir, exist_ok=True)
    out = {}
    for k in keys:
        c, cov = roi_crop(img, mapper, tpl.rois[k])
        if c is None: out[k] = (None, cov); continue
        cv2.imwrite(os.path.join(cdir, f'{k}.png'), c)
        out[k] = (c, cov)
    return out


def variant_clahe(img):
    """第二讀的前處理變體：局部對比增強 + 輕度銳化。與第一讀共識才算高信心。"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.createCLAHE(2.0, (8, 8)).apply(g)
    g = cv2.filter2D(g, -1, np.array([[0, -0.5, 0], [-0.5, 3, -0.5], [0, -0.5, 0]], np.float32))
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def limit_width(img, max_w=2400):
    h, w = img.shape[:2]
    if w <= max_w: return img
    s = max_w / w
    return cv2.resize(img, (max_w, int(h * s)), interpolation=cv2.INTER_AREA)


def to_data_url(img, prefer_png=True):
    """外送用 base64。PNG 保真；超過 3MB 才退回高品質 JPEG。"""
    ok, buf = cv2.imencode('.png', img, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if ok and buf.nbytes <= 3_000_000:
        return 'data:image/png;base64,' + base64.b64encode(buf.tobytes()).decode(), buf.nbytes, 'png'
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode(), buf.nbytes, 'jpeg'


def local_model_present():
    return (MODEL_DIR / 'model.safetensors').exists() and (MODEL_DIR / 'config.json').exists()
