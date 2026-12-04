# -*- coding: utf-8 -*-
"""雲端引擎：透過 OpenRouter 呼叫 Gemini（預設 google/gemini-3.8-flash）。
   外送的永遠是「遮蔽後、只含模板欄位區域」的影像；請求層再加 ZDR / 不收集資料 的路由限制。
   模型輸出的是「轉寫」（例如金額欄的國字大寫），數值解析與欄位約束全部在地端用 src/rules.py 做，
   和地端引擎口徑一致。"""
import sys, time, json, re, threading
from concurrent.futures import ThreadPoolExecutor
import httpx, numpy as np
from ..config import SRC
from .. import imaging

if str(SRC) not in sys.path: sys.path.insert(0, str(SRC))
import fields as F           # noqa: E402
import rules as R            # noqa: E402

APP_HEADERS = {'HTTP-Referer': 'https://github.com/local/OvisOCR2', 'X-Title': 'OvisOCR2 NeitanForm (LJM)'}

FIELD_GUIDE = {
    'date_year':  '日期的民國年，3 位阿拉伯數字（例 115）',
    'date_month': '日期的月，1–12',
    'date_day':   '日期的日，1–31',
    'form_no':    '「原樂捐表編號」欄位手寫的 10 碼編號；若有多個以空格分隔；沒寫則空字串',
    'hdr_annot':  '表頭區域（標題附近、日期旁）散落加註的所有 10 碼流水號（常帶圈號①②…），以空格分隔全部列出；沒有則空字串',
    'chk_18':     '內壇「18.延壽功德主」前方方框是否被勾選/打叉/塗黑',
    'chk_17':     '內壇「17.吉祥功德主」方框是否勾選',
    'chk_16':     '內壇「16.福壽功德主」方框是否勾選',
    'chk_15':     '內壇「15.如意功德主」方框是否勾選',
    'chk_other':  '內壇「其它」方框是否勾選',
    'other_txt':  '「其它：」後方手寫的內容；沒有則空字串',
    'name1':      '「功德主姓名」欄第 1 列（1.）的手寫姓名，正體中文，不含「1.」',
    'name2':      '「功德主姓名」欄第 2 列（2.）的手寫姓名，正體中文，不含「2.」',
    'yankou':     '外壇「燄口齋 ___ 堂」底線上手寫的堂數，阿拉伯數字；沒寫則空字串',
    'waitan':     '外壇「功德主：」底線上手寫的姓名，多位以空格分隔；沒寫則空字串',
    'amt_wan':    '「自由樂捐總額 新台幣」的「萬」位前手寫的國字大寫（例 壹拾伍、貳、叁），原樣抄寫，不要換算成阿拉伯數字；空白或畫線則空字串',
    'amt_qian':   '「仟」位前的國字大寫，同上規則',
    'amt_bai':    '「佰」位前的國字大寫，同上規則',
    'amt_shi':    '「拾」位前的國字大寫，同上規則',
    'amt_yuan':   '「元」位前的國字大寫，同上規則',
    'donor_name': '最下方「姓名」欄的手寫姓名，正體中文',
}


class CloudError(RuntimeError):
    def __init__(self, msg, kind='error', detail=None):
        super().__init__(msg); self.kind = kind; self.detail = detail


class CloudEngine:
    id, name = 'cloud', '雲端 Gemini（OpenRouter）'

    def __init__(self, settings):
        self.s = settings
        self._models_cache = (0, None)

    @property
    def installed(self):
        return bool(self.s.api_key)

    def why_unavailable(self):
        if not self.s.api_key:
            return '未設定 OpenRouter API 金鑰（設定頁或 .env 的 OPENROUTER_API_KEY）'
        return None

    def _client(self, timeout=None):
        return httpx.Client(base_url=self.s.get('cloud_base_url'),
                            headers={'Authorization': f'Bearer {self.s.api_key}', **APP_HEADERS},
                            timeout=httpx.Timeout(timeout or self.s.get('cloud_timeout_s'), connect=15))

    # ── 帳戶 / 模型 ────────────────────────────────────────
    def check_key(self):
        """回傳 OpenRouter 上這把金鑰的名稱、額度與用量。金鑰本身不回傳。"""
        if not self.s.api_key: raise CloudError('尚未設定 API 金鑰', 'no_key')
        with self._client(20) as c:
            r = c.get('/key')
            if r.status_code == 401: raise CloudError('API 金鑰無效（OpenRouter 回應 401）', 'auth')
            r.raise_for_status()
            d = r.json().get('data', {})
            out = dict(label=d.get('label'), usage=d.get('usage'), limit=d.get('limit'),
                       limit_remaining=d.get('limit_remaining'), is_free_tier=d.get('is_free_tier'))
            try:
                cr = c.get('/credits')
                if cr.status_code == 200:
                    cd = cr.json().get('data', {})
                    out['credits_total'] = cd.get('total_credits'); out['credits_used'] = cd.get('total_usage')
            except Exception:
                pass
            return out

    def list_models(self):
        ts, cached = self._models_cache
        if cached and time.time() - ts < 3600: return cached
        with httpx.Client(base_url=self.s.get('cloud_base_url'), timeout=30) as c:
            r = c.get('/models'); r.raise_for_status()
        out = []
        for m in r.json().get('data', []):
            arch = m.get('architecture') or {}
            if 'image' not in (arch.get('input_modalities') or []): continue
            if 'response_format' not in (m.get('supported_parameters') or []): continue
            p = m.get('pricing') or {}
            out.append(dict(id=m['id'], name=m.get('name'), prompt=float(p.get('prompt') or 0) * 1e6,
                            completion=float(p.get('completion') or 0) * 1e6, created=m.get('created')))
        out.sort(key=lambda x: (not x['id'].startswith('google/gemini'), -(x['created'] or 0)))
        self._models_cache = (time.time(), out)
        return out

    # ── 辨識 ────────────────────────────────────────────────
    def _schema(self, keys, tpl):
        props, conf = {}, {}
        for k in keys:
            t = tpl.rois[k]['type']
            props[k] = ({'type': 'boolean'} if t == 'checkbox' else {'type': 'string'})
            props[k]['description'] = FIELD_GUIDE.get(k, tpl.rois[k]['label'])
            conf[k] = {'type': 'number', 'description': '0–1，對此欄位轉寫的把握'}
        props['confidence'] = {'type': 'object', 'properties': conf, 'required': list(keys), 'additionalProperties': False}
        props['notes'] = {'type': 'string', 'description': '難以辨認之處的簡短說明；無則空字串'}
        return {'type': 'object', 'properties': props, 'required': list(keys) + ['confidence', 'notes'],
                'additionalProperties': False}

    def _prompt(self, keys, tpl, masked_labels):
        lines = [f'你是宗教團體的表單登錄助理。影像是「{tpl.name}」的掃描件，'
                 '請逐欄「轉寫」手寫內容，輸出 JSON。',
                 '規則：',
                 '1. 只轉寫影像上實際寫的字，不要推測、不要補全；空白欄位回傳空字串；被打叉或畫刪除線的欄位視為空白。',
                 '2. 手寫人名輸出正體中文；看不清的字依最可能的寫法輸出並在 confidence 給低分（<0.6）。',
                 '3. 金額欄位抄寫國字大寫（壹貳叁肆伍陸柒捌玖拾零），不要換算成阿拉伯數字。印刷的「萬仟佰拾元」不是手寫內容。',
                 '4. 日期與堂數輸出阿拉伯數字。編號為 10 碼阿拉伯數字。',
                 '5. 勾選欄位：印刷方框內有 ✓、✗ 或塗黑即 true，否則 false。',
                 ]
        if masked_labels:
            lines.append(f'6. 影像中的淺灰色矩形是依個資規範刻意遮蔽的區域（{"、".join(masked_labels)}），不要嘗試辨識，其對應欄位不在輸出中。')
        lines.append('欄位說明：')
        for k in keys: lines.append(f'- {k}：{FIELD_GUIDE.get(k, tpl.rois[k]["label"])}')
        return '\n'.join(lines)

    def _request(self, data_url, prompt, schema, seed, max_tokens=4096, schema_name='neitan_form', timeout=None):
        body = {
            'model': self.s.get('cloud_model'),
            'messages': [{'role': 'user', 'content': [
                {'type': 'text', 'text': prompt},
                {'type': 'image_url', 'image_url': {'url': data_url}}]}],
            'temperature': 0, 'seed': seed, 'max_tokens': max_tokens,
            'response_format': {'type': 'json_schema', 'json_schema': {'name': schema_name, 'strict': True, 'schema': schema}},
            'reasoning': {'effort': self.s.get('cloud_reasoning_effort'), 'exclude': True},
            'provider': {'data_collection': self.s.get('cloud_data_collection'),
                         'require_parameters': bool(self.s.get('cloud_require_parameters')),
                         'allow_fallbacks': True},
        }
        if self.s.get('cloud_zdr'): body['provider']['zdr'] = True
        if self.s.get('cloud_reasoning_effort') == 'none': body['reasoning'] = {'enabled': False}
        tier = self.s.get('cloud_service_tier')
        if tier and tier != 'default': body['service_tier'] = tier
        last = None
        for attempt in range(3):
            t0 = time.time()
            try:
                with self._client(timeout) as c:
                    r = c.post('/chat/completions', json=body)
            except httpx.TimeoutException as e:
                last = CloudError(f'雲端請求逾時（{timeout or self.s.get("cloud_timeout_s")}s）', 'timeout', str(e)); time.sleep(2); continue
            except httpx.HTTPError as e:
                last = CloudError(f'連線失敗：{e}', 'network', str(e)); time.sleep(2); continue
            if r.status_code == 200:
                j = r.json()
                if 'error' in j and not j.get('choices'):
                    raise CloudError(f'供應端錯誤：{j["error"].get("message")}', 'provider', j['error'])
                j['_latency_s'] = round(time.time() - t0, 2)
                return j
            msg = ''
            try: msg = r.json().get('error', {}).get('message', '')
            except Exception: msg = r.text[:300]
            if r.status_code == 401: raise CloudError('API 金鑰無效或已撤銷（401）', 'auth', msg)
            if r.status_code == 402: raise CloudError('OpenRouter 額度不足（402），請儲值', 'credits', msg)
            if r.status_code == 404 or 'No endpoints' in msg or 'no endpoints' in msg.lower():
                raise CloudError('沒有符合隱私條件的供應端點（ZDR／不收集資料／JSON schema）。'
                                 '可在設定頁調整路由限制，或換一個模型。', 'routing', msg)
            if r.status_code in (429, 500, 502, 503, 524):
                last = CloudError(f'供應端暫時無法服務（{r.status_code}）', 'retry', msg); time.sleep(2 + attempt * 2); continue
            raise CloudError(f'OpenRouter 回應 {r.status_code}：{msg}', 'http', msg)
        raise last

    @staticmethod
    def _parse_json(j):
        msg = j['choices'][0]['message']
        txt = msg.get('content') or ''
        if isinstance(txt, list): txt = ''.join(p.get('text', '') for p in txt if isinstance(p, dict))
        txt = txt.strip()
        txt = re.sub(r'^```(?:json)?\s*|\s*```$', '', txt)
        try:
            return json.loads(txt)
        except Exception:
            m = re.search(r'\{.*\}', txt, re.S)
            if not m: raise CloudError('模型未回傳合法 JSON', 'parse', txt[:500])
            return json.loads(m.group(0))

    def recognize(self, payload_img, tpl, keys, masked_labels, passes=None):
        """對外送影像跑 N 讀（不同前處理），回傳每讀的原始 JSON 與用量。"""
        passes = passes or int(self.s.get('cloud_passes'))
        schema = self._schema(keys, tpl); prompt = self._prompt(keys, tpl, masked_labels)
        variants = [imaging.limit_width(payload_img)]
        if passes >= 2: variants.append(imaging.variant_clahe(variants[0]))
        variants = variants[:passes]
        def one(i):
            url, nbytes, fmt = imaging.to_data_url(variants[i])
            j = self._request(url, prompt, schema, seed=7 + i)
            return dict(raw=self._parse_json(j), usage=j.get('usage') or {}, provider=j.get('provider'),
                        model=j.get('model'), gen_id=j.get('id'), latency_s=j['_latency_s'],
                        image_bytes=nbytes, image_fmt=fmt, variant='original' if i == 0 else 'clahe')
        with ThreadPoolExecutor(max_workers=len(variants)) as ex:
            return list(ex.map(one, range(len(variants))))

    def public(self):
        return dict(id=self.id, name=self.name, installed=self.installed, reason=self.why_unavailable(),
                    model=self.s.get('cloud_model'), key_name=self.s.get('cloud_key_name'),
                    key_last4=(self.s.api_key[-4:] if self.s.api_key else None), key_source=self.s.key_source,
                    zdr=bool(self.s.get('cloud_zdr')), data_collection=self.s.get('cloud_data_collection'),
                    service_tier=self.s.get('cloud_service_tier'), base_url=self.s.get('cloud_base_url'))


# ── 把雲端輸出變成與地端相同 schema 的 fields ───────────────────────────
INK_HIGH, INK_NONE = 0.03, 0.004

def build_fields(passes, tpl, keys, crops, prev_fields=None):
    """passes: recognize() 的輸出。crops: {key: (影像, 覆蓋率)} 供墨跡/字數/勾選等地端交叉訊號。
       共識 + 欄位約束 + 影像訊號 三者制衡；不確定就標記，不硬選。"""
    fields = dict(prev_fields or {})
    raws = [p['raw'] for p in passes]
    reads_cb = all(p.get('reads_checkbox', True) for p in passes)
    for k in keys:
        roi = tpl.rois[k]; t = roi['type']
        c, cov = crops.get(k, (None, 0.0))
        ent = dict(label=roi['label'], type=t, coverage=cov, crop=f'crops/{k}.png' if c is not None else None)
        if c is None or cov < R.MIN_COVERAGE:
            ent.update(value=None, status='out_of_frame', confidence=0.0); fields[k] = ent; continue
        vals = [r.get(k) for r in raws]
        confs = [float((r.get('confidence') or {}).get(k, 1.0) or 0) for r in raws]
        self_conf = round(min(confs), 2) if confs else None
        ent['raw'] = vals; ent['self_conf'] = self_conf
        if t == 'checkbox' and not reads_cb:
            # 純 OCR 引擎（Google）讀不出勾選：只用墨跡密度，門檻與地端 src/run.py 相同
            local_st, ratio = F.checkbox_state(c)
            ent.update(value=bool(local_st), status='ok', ink=ratio, raw=None, self_conf=None,
                       confidence=1.0 if (ratio > 0.16 or ratio < 0.05) else 0.5)
            fields[k] = ent; continue
        if t == 'checkbox':
            local_st, ratio = F.checkbox_state(c)
            model_vals = [bool(v) for v in vals]
            agree_model = len(set(model_vals)) == 1
            mv = model_vals[0]
            ent['ink'] = ratio
            if agree_model and bool(local_st) == mv:
                ent.update(value=mv, status='ok', confidence=1.0 if (ratio > 0.16 or ratio < 0.05) else 0.8)
            else:
                ent.update(value=mv, status='checkbox_conflict', confidence=0.5,
                           candidates=[f'模型:{mv}', f'墨跡密度:{bool(local_st)}({ratio})'])
            fields[k] = ent; continue

        inked, ratio = F.has_ink(c); ent['ink'] = ratio
        glyphs = F.count_glyphs(c) if t in ('digits',) else None
        ent['glyphs'] = glyphs
        parsed = [R.parse(t, str(v or ''), roi) for v in vals]
        keyed = [json.dumps(p[0], ensure_ascii=False) for p in parsed]
        cands = sorted(set(keyed))
        v, st = parsed[0]
        if len(cands) == 1:
            conf = 1.0
        else:
            good = [(pv, ps) for pv, ps in parsed if R.ok(pv, ps, roi, glyphs)]
            if len({json.dumps(g[0], ensure_ascii=False) for g in good}) == 1:
                v, st = good[0]; conf = 0.7; ent['recovered'] = 'constraint_pick'
            else:
                conf = 0.5; st = 'disagree'
        if st != 'disagree' and not R.ok(v, st, roi, glyphs):
            st = st if st not in ('ok', 'empty') else 'constraint_fail'; conf = min(conf, 0.4)
        # 影像訊號制衡：模型讀出字但欄位幾乎沒墨跡；或欄位墨跡明顯但模型說空白
        blank = v in (None, 0, [], '')
        if not blank and ratio < INK_NONE and t != 'serial':
            st, conf = 'no_ink', min(conf, 0.3)
        elif blank and ratio > INK_HIGH and t not in ('cjk_num', 'serial'):
            st, conf = 'ink_conflict', min(conf, 0.3)
        if self_conf is not None and self_conf < 0.6 and st in ('ok', 'empty'):
            conf = min(conf, self_conf)
        ent.update(value=v, status=st, confidence=round(conf, 2), candidates=cands if conf < 1.0 else None)
        fields[k] = ent
    return fields


def usage_summary(passes):
    tok_in = sum(int((p['usage'] or {}).get('prompt_tokens') or 0) for p in passes)
    tok_out = sum(int((p['usage'] or {}).get('completion_tokens') or 0) for p in passes)
    cost = sum(float((p['usage'] or {}).get('cost') or 0) for p in passes)
    return dict(passes=len(passes), prompt_tokens=tok_in, completion_tokens=tok_out, cost_usd=round(cost, 6),
                provider=next((p.get('provider') for p in passes if p.get('provider')), None),
                model=next((p.get('model') for p in passes if p.get('model')), None),
                gen_ids=[p.get('gen_id') for p in passes], latency_s=[p['latency_s'] for p in passes],
                image_bytes=[p['image_bytes'] for p in passes], notes=[(p['raw'].get('notes') or '') for p in passes])
