# -*- coding: utf-8 -*-
"""網頁模板編輯器的後端：草稿、樣本庫、互撞測試、發佈。

一年 20+ 場法會、表格長得幾乎一樣 —— 只靠格線會把 2025 先修表當成 2026 先修 B 版（實測 30 張
有 22 張被誤收）。所以新模板一律走：草稿 → 校準（框位、錨定列線、識別區）→ 互撞測試 → 發佈。

規則（不是建議）：
  * 已發佈的模板不原地修改：每次改動都是新版本；被取代的舊版只改 status=retired。
    舊紀錄靠 template_id 找欄位定義，原地改框會讓舊紀錄的覆核頁默默換了意思。
  * 發佈前必須通過互撞測試：自己的樣本都要對上、其他模板的樣本都不能對上、
    其他模板也不能對上自己的樣本。測試結果綁定模板內容雜湊，改了任何東西就要重測。
  * 一定要有 pii="never" 的身分證欄位（遮蔽位置），一定要有識別區。
  * 樣本影像只存遮蔽後的版本（身分證、姓名、電話、地址等 pii 欄位），原檔不落地。
"""
import copy, hashlib, json, math, re, shutil, threading, time, uuid
from pathlib import Path

import cv2, numpy as np

from .config import DATA, TEMPLATE_DIR
from . import imaging, formtpl
from align import align_auto, align, deskew, detect_lines, identity_patch, AlignError, IDENTITY_MIN, IDENTITY_PPU

DRAFTS = DATA / 'tpl_drafts'          # 草稿：draft.json + ref.png + samples/
SAMPLES = DATA / 'tpl_samples'        # 已發佈模板的樣本庫：<模板 id>/<n>.jpg（遮蔽後，互撞測試用）
REFS = DATA / 'tpl_refs'              # 已發佈模板的參考影像（遮蔽後）

TYPES = {'person', 'checkbox', 'money', 'freetext', 'cjk_num', 'digits', 'serial', 'roc_id'}
PII = {None, 'never', 'name'}
KEY_RE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
TID_RE = re.compile(r'^[a-z0-9][a-z0-9_]{1,47}$')
ANCHOR_OPTS = ('min_rows', 'snap_tol', 'outer_alts', 'above_lines')

_lock = threading.RLock()


class EditError(ValueError):
    """使用者可修正的錯誤（→ HTTP 400）。"""


def _now(): return time.strftime('%Y-%m-%dT%H:%M:%S')
def _png(img): return cv2.imencode('.png', img)[1].tobytes()


# ── 遮蔽：樣本與參考影像只存這個版本 ─────────────────────────
class _T:
    """把模板 dict 包成 imaging.mask_regions 要的形狀。"""
    def __init__(self, data): self.data, self.rois = data, data['rois']

def _rule_mask(img):
    """印刷表格線的像素遮罩（與 align.detect_lines 同樣的形態學運算，再略為加粗）。"""
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    hz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, w // 25), 1)))
    vt = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, h // 18))))
    return cv2.dilate(cv2.bitwise_or(hz, vt), np.ones((3, 3), np.uint8)) > 0

def scrub(img, mapper, tpl_data):
    """遮蔽所有 pii 欄位（身分證＝never；姓名／電話／地址等＝name），但保留遮蔽範圍內的印刷表格線
       —— 樣本存在的目的就是之後拿來測對位，大片遮蔽會把表格右框線整段抹掉（實測先修 B 版因此對不上）。
       手寫筆跡不是長直線，不會被當成表格線留下。"""
    keys = [k for k, r in tpl_data['rois'].items() if r.get('pii') in ('never', 'name')]
    masked, _ = imaging.mask_regions(img, mapper, _T(tpl_data), keys)
    keep = _rule_mask(img)
    masked[keep] = img[keep]
    return masked

def _frame_mapper(fr):
    tw = fr['x1'] - fr['x0']
    return (lambda u, v: (fr['x0'] + u * tw, fr['y0'] + v * fr['yunit'])), tw


# ── 檢查 ─────────────────────────────────────────────────────
def catalog(templates):
    """所有已登錄模板的欄位 key → 型別／標籤。匯出欄位靠 key 對齊，編輯器據此提示沿用既有 key。"""
    out = {}
    for t in templates:
        if t.deleted: continue
        for k, r in t.rois.items():
            e = out.setdefault(k, dict(type=r.get('type'), types=[], label=r.get('label'), pii=r.get('pii'), templates=[]))
            if r.get('type') not in e['types']: e['types'].append(r.get('type'))
            e['templates'].append(t.id)
    return out

def lint(tpl, templates=(), for_publish=False):
    """回傳 (errors, warnings)。errors 擋發佈；草稿存檔只擋結構上無法使用的錯誤。"""
    err, warn = [], []
    if not (tpl.get('name') or '').strip(): err.append('缺少表單名稱 name')
    anc = tpl.get('anchor') or {}
    rv = anc.get('row_v') or []
    if not (isinstance(anc.get('aspect'), (int, float)) and anc['aspect'] > 0): err.append('anchor.aspect 必須 > 0')
    if len(rv) < 3: err.append('錨定列線至少 3 條')
    elif any(b <= a for a, b in zip(rv, rv[1:])): err.append('anchor.row_v 必須嚴格遞增')
    elif abs(rv[0]) > 1e-6 or not any(abs(v - 1) < 1e-6 for v in rv):
        err.append('anchor.row_v 必須包含 0（表上緣）與 1（單位列線）')
    mr = anc.get('min_rows', 3)
    if rv and not (3 <= mr <= len(rv)): err.append(f'anchor.min_rows={mr} 必須在 3–{len(rv)} 之間')
    if rv and mr < max(3, math.ceil(0.75 * len(rv))) and len(rv) >= 8:
        warn.append(f'min_rows={mr} 偏低（列線 {len(rv)} 條）：門檻太鬆容易巧合命中別張表')

    rois = tpl.get('rois') or {}
    if not rois: err.append('沒有任何欄位')
    cat = catalog(templates)
    for k, r in rois.items():
        if not KEY_RE.match(k): err.append(f'欄位 key「{k}」只能用小寫英數與底線、英文字母開頭')
        try:
            if not (r['u1'] < r['u2'] and r['v1'] < r['v2']): err.append(f'{k}: 框的座標必須左上 < 右下')
        except (KeyError, TypeError): err.append(f'{k}: 缺少 u1/v1/u2/v2'); continue
        if not (-0.1 <= r['u1'] and r['u2'] <= 1.1): warn.append(f'{k}: 框超出表格左右邊界很多')
        if r.get('type') not in TYPES: err.append(f'{k}: 型別「{r.get("type")}」不支援（{"、".join(sorted(TYPES))}）')
        if r.get('pii') not in PII: err.append(f'{k}: pii 只能是 never／name／不設')
        if r.get('type') == 'roc_id' and r.get('pii') != 'never':
            err.append(f'{k}: 身分證字號欄位必須設 pii="never"（永不辨識，只用來定位遮蔽）')
        if 'range' in r and not (isinstance(r['range'], list) and len(r['range']) == 2):
            err.append(f'{k}: range 必須是 [最小, 最大]')
        if not (r.get('label') or '').strip(): warn.append(f'{k}: 沒有標籤')
        c = cat.get(k)
        if c and r.get('type') not in c['types']:
            warn.append(f'{k}: 既有模板中此 key 是 {"／".join(map(str, c["types"]))}，這裡是 {r.get("type")} —— 匯出欄位會混在一起')
    if rois and not any(r.get('pii') == 'never' for r in rois.values()):
        (err if for_publish else warn).append('沒有 pii="never" 的身分證欄位：遮蔽無從定位')

    ident = tpl.get('identity') or []
    if not ident:
        (err if for_publish else warn).append('沒有識別區：格線相同的別場法會表會被誤收（請框選表頭標題）')
    for i, r in enumerate(ident):
        name = r.get('text') or f'識別區 #{i+1}'
        if not r.get('patch'): err.append(f'{name}: 尚未擷取參考影像')
        for k, f in rois.items():
            if f.get('pii') and not (r['u2'] <= f['u1'] or f['u2'] <= r['u1'] or r['v2'] <= f['v1'] or f['v2'] <= r['v1']):
                err.append(f'{name} 與個資欄位 {k} 重疊：識別區必須是印刷字樣，不能含填寫內容')
    if not formtpl.event_key(tpl.get('event')):
        (err if for_publish else warn).append('未填法會類型／年度：批次是依法會選模板的，沒有法會的模板選不到')
    return err, warn

def content_hash(tpl, sample_names):
    blob = json.dumps(dict(t=tpl, s=sorted(sample_names)), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()[:16]


# ── 草稿 ─────────────────────────────────────────────────────
def _ddir(did):
    if not re.match(r'^[0-9a-f]{12}$', did or ''): raise EditError('草稿 id 不正確')
    d = DRAFTS / did
    if not (d / 'draft.json').exists(): raise KeyError(did)
    return d

def load(did):
    return json.loads((_ddir(did) / 'draft.json').read_text('utf-8'))

def _save(d):
    p = DRAFTS / d['id']; p.mkdir(parents=True, exist_ok=True)
    d['updated_at'] = _now()
    tmp = p / 'draft.tmp'; tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), 'utf-8'); tmp.replace(p / 'draft.json')

def list_drafts():
    out = []
    if DRAFTS.exists():
        for p in sorted(DRAFTS.glob('*/draft.json')):
            try: d = json.loads(p.read_text('utf-8'))
            except Exception: continue
            out.append(dict(id=d['id'], name=d['template'].get('name'), event=d['template'].get('event'),
                            base=d.get('base'), supersedes=d.get('supersedes'), updated_at=d.get('updated_at'),
                            tested=bool((d.get('test') or {}).get('passed'))))
    return out

def public(d):
    """前端用：草稿全文（識別區不含 patch）＋ 參考影像尺寸、框架、偵測到的格線、自我對位結果。"""
    o = copy.deepcopy(d)
    for r in o['template'].get('identity') or []: r['has_patch'] = bool(r.pop('patch', None))
    o['samples'] = sample_names(d)
    o['test_current'] = bool(d.get('test')) and d['test'].get('hash') == content_hash(d['template'], o['samples'])
    return o

def create(img, base=None, supersedes=None, event=None, name=None):
    """以一張樣本頁（最好是空白表）建立草稿。有 base 時複製其模板並對位；對位失敗仍建立草稿，
       只是框架改用偵測到的最外框線估計，要使用者重新點選錨定列線。"""
    if supersedes and (not base or supersedes.id != base.id):
        raise EditError('取代舊版時，起始模板必須就是被取代的那個模板')
    d = dict(id=uuid.uuid4().hex[:12], created_at=_now(), base=base.id if base else None,
             supersedes=supersedes.id if supersedes else None, test=None)
    note = None
    if base:
        tpl = copy.deepcopy(base.data)
        for k in ('status', 'supersedes', 'created_at', 'ref_image', 'retired_at', 'superseded_by', 'event_history',
              'name_history', 'deleted_at', 'deleted_from'): tpl.pop(k, None)
        if supersedes:      # 同一張表的新版：版本號遞增，其餘沿用
            m_ = re.match(r'^(.*?)(\d+)$', str(tpl.get('version') or 'v1'))
            tpl['version'] = f'{m_.group(1)}{int(m_.group(2)) + 1}' if m_ else f'{tpl.get("version")}_2'
        else:               # 新法會／新年度：舊表的識別區、版本、說明一定不適用
            tpl.pop('identity', None); tpl.pop('event', None)
            tpl.update(version='v1', note=f'由 {base.id} 複製後校準。')
        try:
            mapper, diag, img = align_auto(img, {k: v for k, v in tpl.items() if k != 'identity'})
            fr = dict(x0=float(diag['table_x'][0]), x1=float(diag['table_x'][1]), y0=diag['y_top'], yunit=diag['y_unit'])
            d['base_align'] = dict(ok=True, rows_matched=diag['rows_matched'], rows=len(tpl['anchor']['row_v']))
            img = scrub(img, mapper, tpl)
        except AlignError as e:
            img, _ = deskew(img); fr = _guess_frame(img, tpl)
            d['base_align'] = dict(ok=False, error=str(e))
            note = '起始模板對不上這張樣本：框架為粗估，請重新點選錨定列線，並確認畫面上沒有未遮蔽的個資。'
    else:
        img, _ = deskew(img)
        tpl = dict(name='', version='v1', note='', anchor=dict(aspect=1.0, row_v=[0.0, 0.5, 1.0]), rois={})
        fr = _guess_frame(img, tpl)
        note = '從空白開始：參考影像未遮蔽任何欄位 —— 請使用空白表。'
    if event: tpl['event'] = formtpl.normalize_event(event)
    if name: tpl['name'] = name
    d.update(template=tpl, frame=fr, ref_size=[int(img.shape[1]), int(img.shape[0])], note=note)
    vp, hp = detect_lines(img)
    d['lines'] = dict(v=[int(x) for x in vp], h=[int(y) for y in hp])
    p = DRAFTS / d['id']; (p / 'samples').mkdir(parents=True, exist_ok=True)
    (p / 'ref.png').write_bytes(_png(img))
    if supersedes:          # 新版必須照樣接受舊版的樣本
        for n in template_samples(supersedes.id):
            shutil.copy2(SAMPLES / supersedes.id / n, p / 'samples' / f'prev_{n}')
    d['self_check'] = self_check(d, img)
    _save(d)
    return d

def _guess_frame(img, tpl):
    vp, hp = detect_lines(img)
    h, w = img.shape[:2]
    x0, x1 = (vp[0], vp[-1]) if len(vp) >= 2 else (0, w)
    y0 = hp[0] if hp else 0
    yunit = (tpl['anchor']['aspect'] * (x1 - x0)) if tpl['anchor'].get('aspect') else (hp[-1] - y0 if len(hp) > 1 else h)
    return dict(x0=float(x0), x1=float(x1), y0=float(y0), yunit=float(max(1.0, yunit)))

def _rescrub_ref(d):
    """依目前的個資框再遮蔽一次參考影像（只增不減；原圖從未保存）。複製別張表當起點時，
       起始模板的個資框不一定對得上這張表 —— 使用者每修正一次框，參考影像就跟著遮乾淨一點。"""
    if not any(r.get('pii') in ('never', 'name') for r in d['template'].get('rois', {}).values()): return
    p = _ddir(d['id']) / 'ref.png'
    img = cv2.imread(str(p))
    if img is None: return
    mapper, _ = _frame_mapper(d['frame'])
    try: out = scrub(img, mapper, d['template'])
    except (KeyError, TypeError, ValueError): return
    if not np.array_equal(out, img): p.write_bytes(_png(out))

def ref_image(did):
    return cv2.imread(str(_ddir(did) / 'ref.png'))

def _refresh_identity(d, img=None):
    """依目前框架從參考影像重新擷取每個識別區的 patch。"""
    ident = d['template'].get('identity') or []
    if not ident: return
    img = ref_image(d['id']) if img is None else img
    mapper, tw = _frame_mapper(d['frame'])
    for r in ident:
        r['ppu'] = float(r.get('ppu') or IDENTITY_PPU)
        try: r['patch'] = identity_patch(img, mapper, tw, r, r['ppu'])
        except ValueError as e: raise EditError(f'識別區「{r.get("text") or "?"}」：{e}')

def self_check(d, img=None):
    """草稿模板能否對上自己的參考影像（含識別區）。即時回饋給編輯器。"""
    img = ref_image(d['id']) if img is None else img
    if img is None: return dict(ok=False, error='參考影像遺失')
    try:
        _, diag = align(img, d['template'])
        return dict(ok=True, rows_matched=diag['rows_matched'], rows=len(d['template']['anchor']['row_v']),
                    identity=diag.get('identity'), table_x=diag['table_x'], y_top=round(diag['y_top'], 1),
                    y_unit=round(diag['y_unit'], 1))
    except (AlignError, KeyError, ValueError, TypeError) as e:
        return dict(ok=False, error=str(e))

# 新框的「永不辨識」欄位一律寫明遮蔽邊界。imaging.mask_regions 對沒有 mask_pad 的 never 欄位用內壇表的
# 預設（左 0.09 表寬、右到影像邊、上下 0.04／0.09 個 v 單位）：內壇表很扁（aspect 0.19）所以只是一條，
# 高的表（aspect 0.7–0.8）上下會吃掉好幾列、右邊整片 —— 先修、清明表都是手動補 mask_pad 才正常。
# 沿用自起始模板的欄位不動（內壇的身分證遮蔽行為不變）。
MASK_PAD_TIGHT = [0.003, 0.003, 0.003, 0.003]
MASK_PAD_ID = [0.01, 0.05, 0.003, 0.005]     # 身分證：左邊多蓋到印刷標籤，右到影像邊（mask_to_edge）

def _default_mask_pad(d, templates):
    base = next((t for t in templates if t.id == d.get('base')), None)
    inherited = set(base.rois) if base else set()
    for k, r in d['template'].get('rois', {}).items():
        if r.get('pii') != 'never' or 'mask_pad' in r or k in inherited: continue
        if r.get('type') == 'roc_id': r.update(mask_pad=list(MASK_PAD_ID), mask_to_edge=True)
        else: r['mask_pad'] = list(MASK_PAD_TIGHT)

def update(did, patch, templates=()):
    """存草稿。patch 可含 template 的 name/version/note/event/rois/identity/identity_min，
       以及 anchor 的選用參數（min_rows/snap_tol/outer_alts/above_lines）。
       aspect/row_v 只能透過 set_anchor 改（它要同時換算所有框的座標）。"""
    with _lock:
        d = load(did); tpl = d['template']
        p = patch.get('template', patch)
        for k in ('name', 'version', 'note', 'event', 'rois', 'identity', 'identity_min'):
            if k in p: tpl[k] = p[k]
        if 'event' in p: tpl['event'] = formtpl.normalize_event(p['event'])
        if 'identity_min' in tpl and tpl['identity_min'] is None: tpl.pop('identity_min')
        if 'identity' in p:
            tpl['identity'] = [{k: r[k] for k in ('u1', 'v1', 'u2', 'v2', 'text', 'ppu', 'search') if k in r} for r in p['identity'] or []]
        for k in ANCHOR_OPTS:
            if k in (p.get('anchor') or {}):
                v = p['anchor'][k]
                if v is None: tpl['anchor'].pop(k, None)
                else: tpl['anchor'][k] = v
        if not tpl.get('identity'): tpl.pop('identity', None)
        _default_mask_pad(d, templates)
        _rescrub_ref(d)
        _refresh_identity(d)
        err, warn = lint(tpl, templates)
        hard = [e for e in err if '型別' in e or '座標' in e or 'u1/v1' in e or 'key' in e]
        if hard: raise EditError('；'.join(hard))
        d['self_check'] = self_check(d)
        _save(d)
        return d, err, warn

def set_anchor(did, x0, x1, rows, unit_row, opts=None):
    """以參考影像上的像素位置重新定義座標系：表左右框線 x0/x1、錨定列線 rows（含表上緣）、
       單位列線 unit_row（v=1）。所有框與識別區保持在影像上的同一位置，只換算 u,v。"""
    with _lock:
        d = load(did); tpl = d['template']
        rows = sorted({float(y) for y in rows} | {float(unit_row)})
        x0, x1 = float(x0), float(x1)
        if x1 - x0 < 50: raise EditError('表格左右框線距離太小')
        if len(rows) < 3: raise EditError('至少要點選 3 條錨定列線（含表上緣與單位列線）')
        y0 = rows[0]; yunit = float(unit_row) - y0
        if yunit <= 10: raise EditError('單位列線必須在表上緣下方')
        old_map, _ = _frame_mapper(d['frame'])
        nf = dict(x0=x0, x1=x1, y0=y0, yunit=yunit); ntw = x1 - x0
        def conv(r):
            ax, ay = old_map(r['u1'], r['v1']); bx, by = old_map(r['u2'], r['v2'])
            r.update(u1=round((ax - x0) / ntw, 6), v1=round((ay - y0) / yunit, 6),
                     u2=round((bx - x0) / ntw, 6), v2=round((by - y0) / yunit, 6))
        for r in tpl['rois'].values(): conv(r)
        for r in tpl.get('identity') or []: conv(r)
        anc = {k: v for k, v in tpl['anchor'].items() if k in ANCHOR_OPTS}
        anc.update(aspect=round(yunit / ntw, 6), row_v=[round((y - y0) / yunit, 6) for y in rows])
        anc['min_rows'] = min(len(rows), max(3, math.ceil(0.75 * len(rows))))   # 列線多就要求大多數對上
        for k, v in (opts or {}).items():
            if k in ANCHOR_OPTS:
                if v is None: anc.pop(k, None)
                else: anc[k] = v
        tpl['anchor'] = anc
        d['frame'] = nf
        _refresh_identity(d)
        d['self_check'] = self_check(d)
        _save(d)
        return d

def delete(did):
    shutil.rmtree(_ddir(did), ignore_errors=True)


# ── 樣本庫 ───────────────────────────────────────────────────
def _imgs(p: Path):
    return sorted(f.name for f in p.iterdir() if f.suffix in ('.jpg', '.png')) if p.exists() else []

def sample_names(d):
    return _imgs(DRAFTS / d['id'] / 'samples')

def _add_samples(pages, tpl_data, dest: Path):
    """每頁先用該模板對位：對上才遮蔽後存檔，並確認遮蔽後仍對得上；對不上的不存。"""
    dest.mkdir(parents=True, exist_ok=True)
    res = []
    for name, img in pages:
        try:
            mapper, diag, img2 = align_auto(img, tpl_data)
            clean = scrub(img2, mapper, tpl_data)
            align_auto(clean, tpl_data)
            # JPEG、寬度 ≤1800：互撞測試只需要格線與表頭字樣；PNG 原尺寸一張 3MB，20+ 場法會很快就上 GB
            fn = f'{time.strftime("%Y%m%d%H%M%S")}_{uuid.uuid4().hex[:6]}.jpg'
            (dest / fn).write_bytes(cv2.imencode('.jpg', imaging.limit_width(clean, 1800), [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
            res.append(dict(page=name, ok=True, file=fn, rows_matched=diag['rows_matched'], identity=diag.get('identity')))
        except AlignError as e:
            res.append(dict(page=name, ok=False, error=str(e)))
    return res

def add_draft_samples(did, pages):
    with _lock:
        d = load(did)
        return _add_samples(pages, d['template'], _ddir(did) / 'samples')

def add_template_samples(t, pages):
    return _add_samples(pages, t.data, SAMPLES / t.id)

def template_samples(tid):
    return _imgs(SAMPLES / tid)

def delete_sample(path: Path):
    if path.suffix not in ('.jpg', '.png') or not path.exists(): raise KeyError(path.name)
    path.unlink()

def safe_sample_path(base: Path, name: str):
    if not re.match(r'^[\w\-]+\.(jpg|png)$', name or ''): raise EditError('樣本檔名不正確')
    return base / name


# ── 互撞測試 ─────────────────────────────────────────────────
def _try(img, tpl_data):
    try:
        _, diag, _ = align_auto(img, tpl_data)
        return True, dict(rows_matched=diag['rows_matched'], identity=diag.get('identity'))
    except AlignError as e:
        return False, dict(error=str(e))

def run_test(did, templates):
    """三種檢查，任何一項不符即不通過：
         own    草稿的樣本（含參考影像）→ 草稿模板必須接受
         steal  其他模板的樣本 → 草稿模板必須拒收（否則別場法會的表會被讀成這張）
         stolen 草稿的樣本 → 其他模板必須拒收（否則自動判斷可能挑錯版）
       被取代的舊版、已刪除的模板都不列入「其他模板」。沒有樣本的模板無法驗證，列為警告。"""
    with _lock:
        d = load(did)
    tpl = d['template']; ddir = _ddir(did)
    others = [t for t in templates if t.active and t.id != d.get('supersedes')]
    own = [('ref.png', ddir / 'ref.png')] + [(f'samples/{n}', ddir / 'samples' / n) for n in sample_names(d)]
    rows, t0 = [], time.time()
    for name, p in own:
        img = cv2.imread(str(p))
        ok, info = _try(img, tpl)
        rows.append(dict(check='own', sample=name, template='（草稿）', expect='accept', got='accept' if ok else 'reject', pass_=ok, **info))
        for t in others:
            ok, info = _try(img, t.data)
            rows.append(dict(check='stolen', sample=name, template=t.id, expect='reject', got='accept' if ok else 'reject', pass_=not ok, **info))
    uncovered = []
    for t in others:
        names = template_samples(t.id)
        if not names: uncovered.append(t.id)
        for n in names:
            ok, info = _try(cv2.imread(str(SAMPLES / t.id / n)), tpl)
            rows.append(dict(check='steal', sample=f'{t.id}/{n}', template='（草稿）', expect='reject', got='accept' if ok else 'reject', pass_=not ok, **info))
    err, warn = lint(tpl, templates, for_publish=True)
    if uncovered: warn.append('以下模板沒有樣本，無法驗證是否互撞：' + '、'.join(uncovered) + '（請先替它們加樣本）')
    if len(own) < 3: warn.append(f'草稿只有 {len(own)} 張樣本（含參考影像）；建議至少 3 張實際填寫過的表')
    fails = [r for r in rows if not r['pass_']]
    for r in rows: r['pass'] = r.pop('pass_')
    res = dict(at=_now(), hash=content_hash(tpl, sample_names(d)), passed=not fails and not err,
               lint_errors=err, warnings=warn, failures=len(fails), checked=len(rows),
               seconds=round(time.time() - t0, 1), rows=rows)
    with _lock:
        d2 = load(did)
        if content_hash(d2['template'], sample_names(d2)) == res['hash']:
            d2['test'] = {k: v for k, v in res.items() if k != 'rows'} | dict(fail_rows=[r for r in rows if not r['pass']])
            _save(d2)
    return res


# ── 已發佈模板的法會標記 ─────────────────────────────────────
def set_template_event(tid, event, templates):
    """唯一允許原地改已發佈模板的地方：event 只決定「哪個批次選得到它」，不影響對位與欄位，
       舊紀錄的覆核頁意思不變。改動記在 event_history，方便追查。"""
    t = next((x for x in templates if x.id == tid), None)
    if not t: raise KeyError(tid)
    if t.deleted: raise EditError(f'{tid} 已刪除；請先復原')
    if not t.active: raise EditError(f'{tid} 已停用；請改新版 {t.data.get("superseded_by") or ""} 的法會')
    ev = formtpl.normalize_event(event)
    if not formtpl.event_key(ev): raise EditError('法會類型與年度都要填')
    with _lock:
        raw = json.loads(t.path.read_text('utf-8'))
        old = formtpl.normalize_event(raw.get('event'))
        if old == ev: return ev
        hist = raw.get('event_history') or []
        hist.append(dict(at=_now(), old=old or None, new=ev))
        raw['event'] = ev; raw['event_history'] = hist[-20:]
        _write_raw(t.path, raw)
    return ev


def _write_raw(path: Path, raw):
    tmp = path.with_suffix('.tmp'); tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=1), 'utf-8'); tmp.replace(path)

def _find(tid, templates):
    t = next((x for x in templates if x.id == tid), None)
    if not t: raise KeyError(tid)
    return t

def rename_template(tid, name, templates):
    """改已發佈模板的顯示名稱（不是 id：舊紀錄、取代鏈、樣本庫都用 id 找它）。
       名稱不影響對位與欄位，跟法會標記一樣允許原地改，記在 name_history。"""
    t = _find(tid, templates)
    name = re.sub(r'\s+', ' ', str(name or '')).strip()
    if not name: raise EditError('名稱不能空白')
    if len(name) > 200: raise EditError('名稱太長（上限 200 字）')
    with _lock:
        raw = json.loads(t.path.read_text('utf-8'))
        if raw.get('name') == name: return name
        hist = raw.get('name_history') or []
        hist.append(dict(at=_now(), old=raw.get('name'), new=name))
        raw['name'] = name; raw['name_history'] = hist[-20:]
        _write_raw(t.path, raw)
    return name

def delete_template(tid, templates):
    """軟刪除：status=deleted，檔案、參考影像、樣本都留著（舊紀錄的覆核頁還要用它的欄位定義），
       但不再參與批次、自動判斷、互撞測試。若它是某舊版的取代者，舊版恢復使用中 ——
       刪掉建錯的新版等於退回上一版。回傳被恢復的舊版 id。"""
    t = _find(tid, templates)
    if t.deleted: raise EditError(f'{tid} 已刪除')
    with _lock:
        raw = json.loads(t.path.read_text('utf-8'))
        raw.update(status='deleted', deleted_at=_now(), deleted_from=t.status)
        _write_raw(t.path, raw)
        prev = next((x for x in templates if x.id == raw.get('supersedes')), None)
        if prev and prev.status == 'retired' and prev.data.get('superseded_by') == tid and t.status == 'active':
            p = json.loads(prev.path.read_text('utf-8'))
            p['status'] = 'active'
            for k in ('retired_at', 'superseded_by'): p.pop(k, None)
            _write_raw(prev.path, p)
            return prev.id
    return None

def restore_template(tid, templates):
    """復原軟刪除的模板，回到刪除前的狀態；它若是取代者，舊版再次停用。回傳被停用的舊版 id。"""
    t = _find(tid, templates)
    if not t.deleted: raise EditError(f'{tid} 沒有被刪除')
    with _lock:
        raw = json.loads(t.path.read_text('utf-8'))
        back = raw.pop('deleted_from', None) or 'active'
        raw.pop('deleted_at', None)
        prev = next((x for x in templates if x.id == raw.get('supersedes')), None)
        if back == 'active' and prev and prev.active:
            sb = prev.data.get('superseded_by')
            if sb and sb != tid: raise EditError(f'{prev.id} 已被 {sb} 取代，不能再復原 {tid}')
            p = json.loads(prev.path.read_text('utf-8'))
            p.update(status='retired', retired_at=_now(), superseded_by=tid)
            _write_raw(prev.path, p)
        else:
            prev = None
        raw['status'] = back
        _write_raw(t.path, raw)
    return prev.id if prev else None

def purge_template(tid, templates, used_by):
    """永久刪除：只限已軟刪除、且沒有任何紀錄用過的模板（used_by = 用過它的批次 id 清單）。
       模板檔、參考影像、樣本庫一起刪。"""
    t = _find(tid, templates)
    if not t.deleted: raise EditError('請先刪除（可復原），再永久刪除')
    if used_by: raise EditError(f'{tid} 被 {len(used_by)} 個批次的紀錄使用（{"、".join(used_by[:5])}…），永久刪除會讓它們的覆核頁找不到欄位定義；請先刪除那些批次')
    if any(x.data.get('supersedes') == tid or x.data.get('superseded_by') == tid for x in templates if x.id != tid):
        raise EditError(f'{tid} 在其他模板的版本鏈上，保留檔案以便追查')
    with _lock:
        t.path.unlink(missing_ok=True)
        (REFS / f'{tid}.png').unlink(missing_ok=True)
        shutil.rmtree(SAMPLES / tid, ignore_errors=True)


# ── 發佈 ─────────────────────────────────────────────────────
def publish(did, tid, templates):
    with _lock:
        d = load(did); tpl = copy.deepcopy(d['template'])
        if not TID_RE.match(tid or ''): raise EditError('模板 id 只能用小寫英數與底線（2–48 字）')
        dest = TEMPLATE_DIR / f'{tid}.json'
        if dest.exists() or any(t.id == tid for t in templates): raise EditError(f'模板 id「{tid}」已存在')
        test = d.get('test') or {}
        if not test.get('passed') or test.get('hash') != content_hash(tpl, sample_names(d)):
            raise EditError('草稿尚未通過互撞測試，或測試後又有修改 —— 請重新測試')
        err, _ = lint(tpl, templates, for_publish=True)
        if err: raise EditError('；'.join(err))
        sup = next((t for t in templates if t.id == d.get('supersedes')), None)
        if d.get('supersedes') and not (sup and sup.active):
            raise EditError(f'要取代的 {d["supersedes"]} 已停用或已刪除；請改用「複製為新表」重建草稿')
        tpl.update(status='active', created_at=_now(), ref_image=f'{tid}.png')
        if sup: tpl['supersedes'] = sup.id
        order = ['name', 'version', 'note', 'event', 'status', 'supersedes', 'created_at', 'anchor',
                 'identity_min', 'identity', 'ref_image', 'rois']
        out = {k: tpl[k] for k in order if k in tpl} | {k: v for k, v in tpl.items() if k not in order}
        TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix('.tmp'); tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), 'utf-8'); tmp.replace(dest)
        REFS.mkdir(parents=True, exist_ok=True); shutil.copy2(_ddir(did) / 'ref.png', REFS / f'{tid}.png')
        sdir = SAMPLES / tid; sdir.mkdir(parents=True, exist_ok=True)
        ref = cv2.imread(str(_ddir(did) / 'ref.png'))
        (sdir / 'ref.jpg').write_bytes(cv2.imencode('.jpg', imaging.limit_width(ref, 1800), [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
        for n in sample_names(d): shutil.copy2(_ddir(did) / 'samples' / n, sdir / n)
        if sup:     # 舊版只改狀態，其餘一字不動
            raw = json.loads(sup.path.read_text('utf-8'))
            raw.update(status='retired', retired_at=_now(), superseded_by=tid)
            t2 = sup.path.with_suffix('.tmp'); t2.write_text(json.dumps(raw, ensure_ascii=False, indent=1), 'utf-8'); t2.replace(sup.path)
        delete(did)
        return dict(id=tid, file=dest.name, retired=sup.id if sup else None)
