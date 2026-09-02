# -*- coding: utf-8 -*-
"""OvisOCR2 地端推論封裝 (Apple Silicon / MPS)。
   官方建議的 vLLM+Triton 是 CUDA 路線，在 macOS 上不可用，故走 transformers。"""
import re, torch, numpy as np, cv2
from PIL import Image
from transformers import AutoProcessor, Qwen3_5ForConditionalGeneration

def _dedupe(s):
    """模型在極小裁切圖上不吐 EOS 會無限重複，取第一個週期。"""
    t = s.strip()
    if not t: return t
    n = len(t)
    for p in range(1, n // 2 + 1):
        if p > 60: break
        if t[:p] * (n // p) + t[:n % p] == t and n // p >= 2:
            return t[:p].strip()
    # 行層級重複
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    if len(lines) >= 4:
        for p in range(1, len(lines) // 2 + 1):
            if lines[:p] * (len(lines) // p) == lines[:len(lines) // p * p]:
                return '\n'.join(lines[:p])
    return t

class Ovis:
    def __init__(self, path='models/OvisOCR2', device='mps', dtype=torch.float32):
        self.device = device
        self.proc = AutoProcessor.from_pretrained(path)
        self.model = Qwen3_5ForConditionalGeneration.from_pretrained(path, dtype=dtype).to(device).eval()

    @staticmethod
    def _prep(crop, min_h=110, max_w=1400):
        """小欄位放大有助辨識；加白邊避免筆劃貼邊。"""
        h, w = crop.shape[:2]
        s = max(1.0, min_h / max(h, 1))
        if w * s > max_w: s = max_w / w
        if s != 1.0:
            crop = cv2.resize(crop, (int(w * s), int(h * s)), interpolation=cv2.INTER_CUBIC)
        crop = cv2.copyMakeBorder(crop, 18, 18, 18, 18, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        return Image.fromarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))

    @staticmethod
    def _variants(crop):
        """三種前處理：原圖 / 對比增強 / 二值化去線。三者共識才算高信心。"""
        v1 = crop
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        v2 = cv2.cvtColor(cv2.createCLAHE(2.5, (8, 8)).apply(g), cv2.COLOR_GRAY2BGR)
        b = cv2.threshold(cv2.GaussianBlur(g, (3, 3), 0), 0, 255,
                          cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        w = b.shape[1]
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(12, int(w * 0.55)), 1))
        lines = cv2.dilate(cv2.morphologyEx(255 - b, cv2.MORPH_OPEN, k),
                           cv2.getStructuringElement(cv2.MORPH_RECT, (1, 3)))
        v3 = cv2.cvtColor(cv2.bitwise_or(b, lines), cv2.COLOR_GRAY2BGR)
        return [v1, v2, v3]

    @staticmethod
    def _variants_extra(crop):
        """升級變體：加寬留白 / 更大放大倍率 / 銳化。用於約束檢查失敗時的重試。"""
        pad = cv2.copyMakeBorder(crop, 10, 10, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        big = cv2.resize(crop, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_LANCZOS4)
        sharp = cv2.filter2D(crop, -1, np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]], np.float32))
        return [pad, big, sharp]

    def read_per_glyph(self, crop, boxes, prompt="Read the single handwritten digit. Output only the digit."):
        """把欄位依連通元件切成單字後逐一辨識再串接。
           用於模型在整段上穩定漏字、但字數已由影像獨立確認的情況。"""
        out = []
        H = crop.shape[0]
        for x1, x2 in boxes:
            m = max(6, int((x2 - x1) * 0.25))
            g = crop[:, max(0, x1 - m):min(crop.shape[1], x2 + m)]
            if g.size == 0: continue
            out.append(self.read(g, prompt, 8))
        return out

    def read_all(self, crop, prompt="Read all text in this image.", max_new=32, extra=False):
        vs = self._variants(crop) + (self._variants_extra(crop) if extra else [])
        return [self.read(v, prompt, max_new) for v in vs]

    @torch.no_grad()
    def read(self, crop, prompt="Read all text in this image.", max_new=32):
        im = self._prep(crop)
        msgs = [{"role": "user", "content": [{"type": "image", "image": im},
                                             {"type": "text", "text": prompt}]}]
        inp = self.proc.apply_chat_template(msgs, tokenize=True, add_generation_prompt=True,
                                            return_dict=True, return_tensors='pt').to(self.device)
        out = self.model.generate(**inp, max_new_tokens=max_new, do_sample=False,
                                  repetition_penalty=1.05)
        gen = out[0][inp['input_ids'].shape[1]:]
        return _dedupe(self.proc.decode(gen, skip_special_tokens=True))
