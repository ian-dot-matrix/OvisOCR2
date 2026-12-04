# -*- coding: utf-8 -*-
"""開發用假 OpenRouter：只為了在沒有 API 金鑰時測通雲端引擎的 HTTP / JSON / 用量 / 錯誤路徑。
   回傳內容是固定的假轉寫（明顯標示），不代表任何模型能力。
   用法：python tests/fake_openrouter.py 8799 ；再以 OPENROUTER_BASE_URL=http://127.0.0.1:8799/api/v1 啟動 app。"""
import json, sys, time, random
from http.server import BaseHTTPRequestHandler, HTTPServer

CANNED = {
 'date_year': '115', 'date_month': '8', 'date_day': '1', 'form_no': '2026801705', 'hdr_annot': '2026801698 2026801701 2026801702 2026801735',
 'chk_18': True, 'chk_17': False, 'chk_16': False, 'chk_15': False, 'chk_other': False, 'other_txt': '',
 'name1': '測試甲', 'name2': '測試乙', 'yankou': '', 'waitan': '',
 'amt_wan': '壹拾伍', 'amt_qian': '', 'amt_bai': '', 'amt_shi': '', 'amt_yuan': '', 'donor_name': '測試甲',
}

# 「AI 建議欄位」的固定回覆：框的位置是隨意的（不讀影像），只用來測通吸附、重疊、key、漏框個資的路徑
TPL_FIELDS = [
 {'label': '梁皇寶懺-功德金', 'type': 'money', 'pii': 'none', 'box_2d': [880, 120, 905, 300]},
 {'label': '梁皇寶懺-功德主', 'type': 'person', 'pii': 'name', 'box_2d': [880, 310, 905, 520]},
 {'label': '孝親燈 功德金', 'type': 'money', 'pii': 'none', 'box_2d': [910, 120, 935, 300]},
 {'label': '大士燄口', 'type': 'checkbox', 'pii': 'none', 'box_2d': [912, 560, 928, 575]},
 {'label': '聯絡電話', 'type': 'freetext', 'pii': 'never', 'box_2d': [940, 120, 960, 520]},
 {'label': '壞框', 'type': 'freetext', 'pii': 'none', 'box_2d': [1, 2, 3]},
]

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        auth = self.headers.get('Authorization', '')
        if self.path.endswith('/key'):
            if 'Bearer sk-test' not in auth: return self._json(401, {'error': {'message': 'User not found.', 'code': 401}})
            return self._json(200, {'data': {'label': '信眾服務部-OCR-隱私端點（假伺服器）', 'usage': 0.42, 'limit': 20, 'limit_remaining': 19.58, 'is_free_tier': False}})
        if self.path.endswith('/credits'):
            return self._json(200, {'data': {'total_credits': 20, 'total_usage': 0.42}})
        if self.path.endswith('/models'):
            return self._json(200, {'data': [{'id': 'google/gemini-3.8-flash', 'name': 'Google: Gemini 3.8 Flash (fake)', 'created': 1788362056,
                                              'architecture': {'input_modalities': ['text', 'image']}, 'supported_parameters': ['response_format'],
                                              'pricing': {'prompt': '0.00000075', 'completion': '0.00000375'}}]})
        self._json(404, {'error': {'message': 'not found'}})
    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0); body = json.loads(self.rfile.read(n) or b'{}')
        auth = self.headers.get('Authorization', '')
        if 'Bearer sk-test' not in auth: return self._json(401, {'error': {'message': 'User not found.', 'code': 401}})
        if 'fail' in (body.get('model') or ''):
            return self._json(404, {'error': {'message': 'No endpoints found matching your data policy (Zero data retention).', 'code': 404}})
        if body['response_format']['json_schema'].get('name') == 'tpl_fields':     # 模板編輯器「AI 建議欄位」
            time.sleep(0.4)
            return self._json(200, {'id': 'gen-fake-tpl', 'model': body.get('model'), 'provider': 'FakeOpenRouter(測試樁)',
                'choices': [{'message': {'role': 'assistant', 'content': json.dumps({'fields': TPL_FIELDS}, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 2600, 'completion_tokens': 300, 'total_tokens': 2900, 'cost': 0.0031}})
        schema = body['response_format']['json_schema']['schema']; keys = [k for k in schema['properties'] if k not in ('confidence', 'notes')]
        seed = body.get('seed', 0); time.sleep(0.4)
        out = {k: CANNED.get(k, '') for k in keys}
        # 第二讀（seed 不同）故意在一個欄位不一致，測試「兩讀不一致」的旗標
        if seed % 2 == 0 and 'date_day' in out: out['date_day'] = '7'
        out['confidence'] = {k: (0.55 if k == 'name2' else 0.97) for k in keys}
        out['notes'] = '假伺服器固定回覆（測試用）'
        resp = {'id': f'gen-fake-{random.randint(1000,9999)}', 'model': body.get('model'), 'provider': 'FakeOpenRouter(測試樁)',
                'choices': [{'message': {'role': 'assistant', 'content': json.dumps(out, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 1400, 'completion_tokens': 210, 'total_tokens': 1610, 'cost': 0.0018}}
        self._json(200, resp)

if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
    print(f'fake openrouter on http://127.0.0.1:{port}/api/v1  (key: sk-test-anything)')
    HTTPServer(('127.0.0.1', port), H).serve_forever()
