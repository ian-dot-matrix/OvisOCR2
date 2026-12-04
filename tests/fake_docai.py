# -*- coding: utf-8 -*-
"""開發用假 Document AI：只為了在沒有 Google 憑證時測通 docai 引擎的 HTTP / 字框對應 / 用量 / 錯誤路徑。
   回傳的是固定格點上的假字（明顯標示），不讀影像、不代表任何辨識能力。
   用法：
     python tests/fake_docai.py 8798
     DOCAI_ACCESS_TOKEN=test OCR_DOCAI_BASE_URL=http://127.0.0.1:8798/v1 python -m app --engine both
   錯誤路徑：處理器路徑（設定 docai_processor）含 err401 / err429 / err500 / err400 時回對應錯誤。"""
import json, sys, time, base64
from http.server import BaseHTTPRequestHandler, HTTPServer

GLYPHS = '測試一二三1234567890'   # 假字輪流使用


def fake_document(step=0.04):
    """以 step 為間距鋪滿整張的假字，每字一個 symbol（normalizedVertices，座標 0 時照 Google 慣例省略該鍵）。"""
    text, symbols, i = '', [], 0
    y = step / 2
    while y < 1:
        x = step / 2
        while x < 1:
            ch = GLYPHS[i % len(GLYPHS)]; i += 1
            s = len(text); text += ch
            x1, y1, x2, y2 = x - step * 0.3, y - step * 0.3, x + step * 0.3, y + step * 0.3
            pts = [{'x': x1, 'y': y1}, {'x': x2, 'y': y1}, {'x': x2, 'y': y2}, {'x': x1, 'y': y2}]
            anchor = {'textSegments': [{'endIndex': str(s + 1)} if s == 0 else {'startIndex': str(s), 'endIndex': str(s + 1)}]}
            symbols.append({'layout': {'textAnchor': anchor, 'confidence': 0.9 if i % 7 else 0.4,
                                       'boundingPoly': {'normalizedVertices': pts}}})
            x += step
        y += step
    return {'text': text, 'pages': [{'pageNumber': 1, 'symbols': symbols}]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def _err(self, code, status, msg):
        return self._json(code, {'error': {'code': code, 'status': status, 'message': msg}})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0); body = json.loads(self.rfile.read(n) or b'{}')
        if not self.path.endswith(':process'): return self._err(404, 'NOT_FOUND', 'only :process is supported (batchProcess is forbidden)')
        if self.headers.get('Authorization', '') != 'Bearer test' or 'err401' in self.path:
            return self._err(401, 'UNAUTHENTICATED', 'Request had invalid authentication credentials.')
        for code, status in ((429, 'RESOURCE_EXHAUSTED'), (500, 'INTERNAL'), (400, 'INVALID_ARGUMENT')):
            if f'err{code}' in self.path: return self._err(code, status, f'fake {status}')
        raw = body.get('rawDocument') or {}
        if not raw.get('content'): return self._err(400, 'INVALID_ARGUMENT', 'rawDocument.content is required (gs:// is not allowed)')
        base64.b64decode(raw['content'])                  # 確認是合法 base64
        if (body.get('processOptions') or {}).get('ocrConfig', {}).get('enableImageQualityScores'):
            return self._err(400, 'INVALID_ARGUMENT', 'Image quality scores are not supported by this processor version.')
        time.sleep(0.3)
        self._json(200, {'document': fake_document()})


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8798
    print(f'fake document ai on http://127.0.0.1:{port}/v1  (DOCAI_ACCESS_TOKEN=test)')
    HTTPServer(('127.0.0.1', port), H).serve_forever()
