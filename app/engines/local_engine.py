# -*- coding: utf-8 -*-
"""地端引擎：包一層 repo 既有的 OvisOCR2 流程（src/run.py）。
   torch 延遲載入 —— 雲端版部署的機器不需要裝 torch，也不需要 1.7GB 權重。"""
import sys, threading, time, importlib.util
from ..config import SRC, MODEL_DIR

if str(SRC) not in sys.path: sys.path.insert(0, str(SRC))


class LocalEngine:
    id, name = 'local', '地端 OvisOCR2'

    def __init__(self):
        self._ovis = None
        self._run = None
        self.state = 'cold'              # cold → loading → ready | error
        self.error = None
        self.load_s = None
        self._lock = threading.Lock()

    @property
    def installed(self):
        return importlib.util.find_spec('torch') is not None and (MODEL_DIR / 'model.safetensors').exists()

    def why_unavailable(self):
        if importlib.util.find_spec('torch') is None: return '此環境未安裝 torch（雲端版部署不需要）'
        if not (MODEL_DIR / 'model.safetensors').exists(): return f'找不到模型權重：{MODEL_DIR}（請依 README 下載）'
        return None

    def load(self):
        with self._lock:
            if self._ovis is not None: return self._ovis
            self.state = 'loading'; t0 = time.time()
            try:
                import run as run_mod                      # src/run.py（會 import torch）
                from engine import Ovis
                self._ovis = Ovis(path=str(MODEL_DIR))
                self._run = run_mod
                self.load_s = round(time.time() - t0, 1)
                self.state = 'ready'
            except Exception as e:
                self.state, self.error = 'error', f'{type(e).__name__}: {e}'
                raise
            return self._ovis

    def warmup_async(self):
        threading.Thread(target=self._safe_load, daemon=True, name='ovis-warmup').start()

    def _safe_load(self):
        try: self.load()
        except Exception: pass

    def read(self, image_path, pre, tpl, outdir, skip=(), only=None):
        """回傳 run.process 的 rec（fields / amount / date / flags …）。
           pre = (mapper, diag, img)：對位已在遮蔽前完成，這裡不重新對位。"""
        ovis = self.load()
        return self._run.process(str(image_path), ovis, outdir=str(outdir), tpl=tpl.data,
                                 skip=tuple(skip), pre=pre, only=only)

    def reconcile_and_post(self, rec, img, mapper, tpl):
        """混合模式：地端只讀了姓名欄，合併雲端欄位後再跑跨區調解與整表後處理。"""
        self._run._reconcile_names(rec, img, mapper, self._ovis, tpl.data)
        self._run._post(rec, tpl.data)
        return rec

    def public(self):
        return dict(id=self.id, name=self.name, installed=self.installed, state=self.state,
                    error=self.error, load_s=self.load_s, reason=self.why_unavailable(),
                    model='ATH-MaaS/OvisOCR2 0.9B', device='Apple Silicon MPS')
