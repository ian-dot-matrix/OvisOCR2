# -*- coding: utf-8 -*-
"""模板編輯器「AI 建議欄位」：人先框個資，AI 再找其餘欄位（第三層）。

分工：模型只負責「讀表上印的字、大概框出填寫區」；框的精確位置靠偵測到的格線吸附，
key 由 app/keynames.py 依標籤決定 —— 所以換模型（雲端 Gemini／本機 Ollama）不會換出不同的 key。

隱私（這是全系統唯一會送「整頁」出去的地方，所以條件比辨識流程更嚴）：
  * 只送草稿的參考影像 ref.png，送出前依目前的個資框再遮蔽一次（tpledit._rescrub_ref）。
  * 草稿必須已有 pii="never" 的框，且已存檔（前端另要求使用者確認是空白表或個資都已框好）。
  * 雲端走與辨識相同的 OpenRouter 路由限制（ZDR、不收集資料）；隱私等級為「強化」時不准用雲端，
    只能用本機 Ollama。
  * 模型若把某格判為個資（姓名、電話、地址…），回傳時標為「可能漏框的個資」：這張影像已經送出，
    但至少接受後下次存檔就會遮蔽。
"""
import base64, json, re, time

import cv2, httpx

from . import keynames, tpledit

TYPES = sorted(tpledit.TYPES - {'roc_id', 'serial'}) + ['roc_id', 'serial']
MAX_SIDE = 2000
SNAP_FRAC = 0.012          # 吸附容許距離：表寬的 1.2%
OVERLAP_DROP = 0.5         # 與既有框重疊超過較小者面積的一半 → 視為已框，不再建議


class SuggestError(ValueError):
    pass


def _schema():
    item = {'type': 'object', 'additionalProperties': False,
            'required': ['label', 'type', 'pii', 'box_2d'],
            'properties': {
                'label': {'type': 'string', 'description': '表上印的欄名，項目與欄名以「-」連接，例：燄口-功德金'},
                'type': {'type': 'string', 'enum': TYPES},
                'pii': {'type': 'string', 'enum': ['none', 'name', 'never']},
                'box_2d': {'type': 'array', 'items': {'type': 'integer'},
                           'description': '[ymin, xmin, ymax, xmax]，0–1000 正規化座標，框住「填寫區」而非印刷標籤'}}}
    return {'type': 'object', 'additionalProperties': False, 'required': ['fields'],
            'properties': {'fields': {'type': 'array', 'items': item}}}

def _prompt(known_labels, drawn_labels):
    L = ['影像是一張宗教法會認捐表／樂捐表（正體中文），已依個資規範把部分區域塗成淺灰色。',
         '請找出表上所有「讓人填寫的地方」，每一處輸出一筆：',
         '- label：表上印的欄名。若該格屬於某一列的項目與某一欄的欄名，用「項目-欄名」（例：燄口-功德金、燄口-功德主、大悲燈-消災）。'
         '若是勾選方框，label 用方框旁印的字（例：大士燄口）。同名多格依序加編號（例：消災闔家姓名1、消災闔家姓名2）。',
         '- type：person＝人名；checkbox＝印刷的勾選方框（只框方框本身）；money＝阿拉伯數字金額；cjk_num＝國字大寫金額的單一位數格'
         '（萬、仟、佰…各一格）；digits＝數字（日期、數量、堂數）；freetext＝其他文字（地址、電話、說明）；'
         'roc_id＝身分證字號；serial＝印好或蓋章的流水號。',
         '- pii：人名、往生者姓名、陽上人＝name；身分證、生日、電話、地址、E-mail、信用卡資料＝never；其餘＝none。',
         '- box_2d：[ymin, xmin, ymax, xmax]，0–1000，框住空白的填寫區（不含印刷欄名）；表格內的格子請框到格線為止。',
         '規則：淺灰色塗掉的區域與下列「已框好」的欄位不要重複輸出；表頭標題、說明文字、印好的選項說明不是欄位。']
    if drawn_labels: L.append('已框好的欄位：' + '、'.join(drawn_labels))
    if known_labels:
        L.append('既有表單用過的欄名（同義的欄位請沿用這些寫法，方便對齊）：' + '、'.join(known_labels))
    return '\n'.join(L)


def _encode(img):
    h, w = img.shape[:2]
    s = min(1.0, MAX_SIDE / max(h, w))
    if s < 1: img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 88])     # 讀印刷字，JPEG 足夠
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode(), buf.nbytes, 'jpeg'


def _call_cloud(cloud, img, prompt):
    if not cloud or not cloud.installed: raise SuggestError(cloud.why_unavailable() if cloud else '雲端引擎未啟用')
    url, nbytes, _ = _encode(img)
    j = cloud._request(url, prompt, _schema(), seed=1, max_tokens=16000, schema_name='tpl_fields',
                       timeout=max(180, int(cloud.s.get('cloud_timeout_s'))))
    u = j.get('usage') or {}
    return cloud._parse_json(j), dict(engine='cloud', model=j.get('model') or cloud.s.get('cloud_model'),
                                      latency_s=j.get('_latency_s'), bytes=nbytes, cost_usd=u.get('cost'),
                                      tokens=[u.get('prompt_tokens'), u.get('completion_tokens')])

def _call_ollama(settings, img, prompt):
    url, nbytes, _ = _encode(img)
    model = settings.get('ollama_model')
    body = dict(model=model, stream=False, think=False, format=_schema(), options=dict(temperature=0, num_ctx=16384),
                messages=[dict(role='user', content=prompt, images=[url.split(',', 1)[1]])])
    t0 = time.time()
    try:
        r = httpx.post(settings.get('ollama_base_url').rstrip('/') + '/api/chat', json=body, timeout=httpx.Timeout(900, connect=5))
    except httpx.ConnectError:
        raise SuggestError(f'連不到本機 Ollama（{settings.get("ollama_base_url")}）：請先開啟 Ollama')
    except httpx.TimeoutException:
        raise SuggestError('本機模型逾時（15 分鐘）')
    if r.status_code == 404: raise SuggestError(f'Ollama 沒有模型 {model}：請先 ollama pull {model}')
    if r.status_code != 200: raise SuggestError(f'Ollama 回應 {r.status_code}：{r.text[:200]}')
    j = r.json(); txt = (j.get('message') or {}).get('content') or ''
    try: out = json.loads(re.sub(r'^```(?:json)?\s*|\s*```$', '', txt.strip()))
    except ValueError: raise SuggestError('本機模型未回傳合法 JSON')
    return out, dict(engine='ollama', model=model, latency_s=round(time.time() - t0, 1), bytes=nbytes,
                     cost_usd=0, tokens=[j.get('prompt_eval_count'), j.get('eval_count')])


def _snap(b, lines, tol, ins):
    """填寫區框的四邊各自吸附到最近的格線（容許 tol 像素），框內縮 ins，與編輯器手動吸附一致。"""
    def edge(val, arr, side):
        best = None
        for l in arr:
            t = l + side * ins
            if abs(t - val) <= tol and (best is None or abs(t - val) < abs(best - val)): best = t
        return val if best is None else best
    x1, y1, x2, y2 = b
    out = [edge(x1, lines['v'], 1), edge(y1, lines['h'], 1), edge(x2, lines['v'], -1), edge(y2, lines['h'], -1)]
    return out if out[2] - out[0] > 4 and out[3] - out[1] > 4 else list(b)

def _overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0]); h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0: return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / small if small > 0 else 0.0


def suggest(did, templates, settings, cloud=None, engine='cloud'):
    d = tpledit.load(did); tpl = d['template']; rois = tpl.get('rois') or {}
    if not any(r.get('pii') == 'never' for r in rois.values()):
        raise SuggestError('請先框出身分證字號等「永不辨識」欄位並存檔，再請 AI 建議其餘欄位')
    if engine not in ('cloud', 'ollama'): raise SuggestError(f'未知的引擎：{engine}')
    if engine == 'cloud' and settings.get('privacy_level') == 'strict':
        raise SuggestError('隱私等級為「強化」：整頁影像不外送，請改用本機模型')
    tpledit._rescrub_ref(d)                          # 送出前依目前的個資框再遮蔽一次
    img = tpledit.ref_image(did)
    if img is None: raise SuggestError('參考影像遺失')
    H, W = img.shape[:2]

    known = sorted({r.get('label') for t in templates for r in t.rois.values() if r.get('label')})
    drawn = [r.get('label') for r in rois.values() if r.get('label')]
    prompt = _prompt(known if engine == 'cloud' else [], drawn)   # 小模型會照抄這份清單而不讀影像
    raw, meta = _call_cloud(cloud, img, prompt) if engine == 'cloud' else _call_ollama(settings, img, prompt)

    mapper, tw = tpledit._frame_mapper(d['frame'])
    fr = d['frame']
    to_uv = lambda x, y: ((x - fr['x0']) / tw, (y - fr['y0']) / fr['yunit'])
    existing = []
    for r in rois.values():
        ax, ay = mapper(r['u1'], r['v1']); bx, by = mapper(r['u2'], r['v2']); existing.append([ax, ay, bx, by])
    tol, ins = tw * SNAP_FRAC, max(1, round(tw * 0.002))

    props, dropped = [], dict(overlap=0, invalid=0)
    for f in (raw.get('fields') or []) if isinstance(raw, dict) else []:
        bb = f.get('box_2d') if isinstance(f, dict) else None
        if not (isinstance(bb, list) and len(bb) == 4 and all(isinstance(v, (int, float)) for v in bb)):
            dropped['invalid'] += 1; continue
        y1, x1, y2, x2 = [max(0, min(1000, v)) / 1000 for v in bb]
        b = [min(x1, x2) * W, min(y1, y2) * H, max(x1, x2) * W, max(y1, y2) * H]
        if b[2] - b[0] < 4 or b[3] - b[1] < 4: dropped['invalid'] += 1; continue
        typ = f.get('type') if f.get('type') in tpledit.TYPES else 'freetext'
        if typ != 'checkbox': b = _snap(b, d['lines'], tol, ins)
        if any(_overlap(b, e) > OVERLAP_DROP for e in existing + [p['_px'] for p in props]):
            dropped['overlap'] += 1; continue
        pii = {'name': 'name', 'never': 'never'}.get(f.get('pii'))
        if typ == 'roc_id': pii = 'never'
        u1, v1 = to_uv(b[0], b[1]); u2, v2 = to_uv(b[2], b[3])
        props.append(dict(_px=b, label=str(f.get('label') or '').strip()[:60], type=typ, pii=pii,
                          u1=round(u1, 6), v1=round(v1, 6), u2=round(u2, 6), v2=round(v2, 6)))

    names = keynames.suggest({f'p{i}': dict(label=p['label'], type=p['type']) for i, p in enumerate(props)},
                              templates, learn_from_rois=False)     # p0、p1 是暫時 id，不是 key
    for i, p in enumerate(props):
        p.pop('_px')
        n = names[f'p{i}']
        p.update(id=f'p{i}', key=n['proposed'], key_source=n['source'], key_confident=n['confident'],
                 unknown=n['unknown'], taken=n['taken'] or (n['proposed'] in rois))
        m = n['matches'][0] if n['matches'] and n['matches'][0]['key'] == n['proposed'] else None
        if m and m.get('pii') and not p['pii']: p['pii'] = m['pii']          # 既有欄位是個資 → 這裡也是
        if m and n['source'] == 'existing' and m['types'] and p['type'] not in m['types']: p['type'] = m['types'][0]
        p['missed_pii'] = bool(p['pii'])            # 送出時這格沒有被遮
    return dict(proposals=props, dropped=dropped, **meta)
