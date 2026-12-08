# -*- coding: utf-8 -*-
"""設定：環境變數 / .env / data/settings.json 三層。API 金鑰只在後端持有，前端永遠只看得到末四碼。"""
import json, os, threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC  = ROOT / 'src'
TEMPLATE_DIR = Path(os.environ.get('OCR_TEMPLATE_DIR') or (ROOT / 'template')).resolve()
MODEL_DIR = ROOT / 'models' / 'OvisOCR2'

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
except Exception:
    pass

DATA = Path(os.environ.get('OCR_DATA_DIR') or (ROOT / 'data')).resolve()
PROFILES = ('local', 'cloud', 'both')

DEFAULTS = dict(
    cloud_model='google/gemini-3.8-flash',
    cloud_base_url='https://openrouter.ai/api/v1',
    cloud_key_name='信眾服務部-OCR-隱私端點',      # OpenRouter 上該把金鑰的名稱（顯示用；實際名稱以 /key 查回為準）
    cloud_zdr=True,                               # 只路由到零資料保留 (ZDR) 端點
    cloud_data_collection='deny',                 # 排除可能保存資料的供應端
    cloud_require_parameters=True,                # 只用支援 JSON schema 的端點
    cloud_reasoning_effort='low',                 # 辨識是感知任務，低推理即可；可調
    cloud_service_tier='default',                 # OpenRouter service tier：default／priority（快，貴）／flex（慢，便宜）
    cloud_passes=2,                               # 兩種前處理各讀一次取共識
    cloud_concurrency=3,
    cloud_timeout_s=120,
    # Google OCR 引擎（app/engines/google_engine.py）：只用同步呼叫、影像內嵌 base64，見 shuilu-ocr-fde-guide.md
    gvision_base_url='https://vision.googleapis.com/v1',
    gvision_model='builtin/latest',               # 會隨 Google 更新變動；要可重現改 builtin/stable
    docai_base_url='https://asia-southeast1-documentai.googleapis.com/v1',
    docai_processor='projects/442363174097/locations/asia-southeast1/processors/a1a1f1972651655c'
                    '/processorVersions/pretrained-ocr-v2.1.1-2025-01-31',   # 一律指定版本，不用預設的 v1.0
    docai_quota_project='ljm-shuilu-ocr',
    docai_language_hints='',                      # 逗號分隔，例 zh-Hant；空 = 不設（A/B 對照用）
    docai_passes=2,                               # 原圖＋CLAHE 各讀一次；兩讀不一致即送覆核（每讀 US$0.0015）
    docai_quality_scores=False,                   # 2026-10 實測：此處理器 v2.1.1 開啟會回 400 INVALID_ARGUMENT（指南建議開，但不支援）
    docai_rpm=60,                                 # 每分鐘最多送幾次（全部批次共用）；Document AI 線上處理配額是每處理器類型每區域每分鐘計，超過回 429。0 = 不限
    google_timeout_s=60,
    ollama_base_url='http://127.0.0.1:11434',     # 模板編輯器「AI 建議欄位」的本機模型（app/fieldsuggest.py）
    ollama_model='gemma4:e4b',
    privacy_level='standard',                    # standard: 遮蔽身分證字號；strict: 再遮蔽所有姓名欄
    retention_days=30,
    usd_twd=32.5,
    annual_volume=13000,
    review_threshold=1.0,                         # 信心低於此值即列入待確認
)
EDITABLE = set(DEFAULTS) | {'openrouter_api_key'}
KEY_ENV = 'OPENROUTER_API_KEY'
VISION_KEY_ENV = 'VISION_API_KEY'


class Settings:
    def __init__(self, profile=None):
        self.path = DATA / 'settings.json'
        self._lock = threading.Lock()
        self._file = {}
        self.profile = profile or os.environ.get('OCR_ENGINE') or 'both'
        if self.profile not in PROFILES:
            raise SystemExit(f'--engine 必須是 {PROFILES}，收到 {self.profile!r}')
        self.mock_cloud_note = None
        self.load()

    def load(self):
        if self.path.exists():
            try: self._file = json.loads(self.path.read_text('utf-8'))
            except Exception: self._file = {}
        for k, v in DEFAULTS.items():
            env = os.environ.get('OCR_' + k.upper())
            if env is not None:
                self._file.setdefault(k, type(v)(env) if not isinstance(v, bool) else env.lower() in ('1', 'true', 'yes'))
        if os.environ.get('OPENROUTER_BASE_URL'):
            self._file['cloud_base_url'] = os.environ['OPENROUTER_BASE_URL']

    def save(self):
        DATA.mkdir(parents=True, exist_ok=True)
        with self._lock:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self._file, ensure_ascii=False, indent=1), 'utf-8')
            os.replace(tmp, self.path)
            try: os.chmod(self.path, 0o600)
            except Exception: pass

    def get(self, k):
        return self._file.get(k, DEFAULTS.get(k))

    def update(self, patch: dict):
        for k, v in patch.items():
            if k not in EDITABLE: continue
            if k == 'openrouter_api_key':
                v = (v or '').strip()
                if not v: self._file.pop(k, None); continue
            elif k in DEFAULTS and DEFAULTS[k] is not None:
                t = type(DEFAULTS[k])
                if t is bool: v = bool(v) if not isinstance(v, str) else v.lower() in ('1', 'true', 'yes', 'on')
                elif t in (int, float):
                    try: v = t(v)
                    except Exception: continue
                else: v = str(v)
            self._file[k] = v
        self.save()

    # ── API 金鑰 ────────────────────────────────────────────
    @property
    def api_key(self):
        return os.environ.get(KEY_ENV) or self._file.get('openrouter_api_key') or ''

    @property
    def key_source(self):
        if os.environ.get(KEY_ENV): return 'env'
        if self._file.get('openrouter_api_key'): return 'file'
        return None

    @property
    def vision_api_key(self):
        """Google Vision 金鑰只從環境變數 / .env 讀（不進 settings.json）。"""
        return os.environ.get(VISION_KEY_ENV) or ''

    def public(self):
        d = {k: self.get(k) for k in DEFAULTS}
        k = self.api_key
        d.update(profile=self.profile, key_present=bool(k), key_source=self.key_source,
                 key_last4=k[-4:] if k else None, data_dir=str(DATA))
        return d
