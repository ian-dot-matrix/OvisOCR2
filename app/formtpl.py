# -*- coding: utf-8 -*-
"""模板登錄：template/*.json 每個檔案是一個表單版本。新年度的表只需新增一個模板檔，
   對位時逐一嘗試，對上哪個就用哪個 —— 欄位語意（key）跨版本一致，座標各版本自理。"""
import json, re
from pathlib import Path
from .config import TEMPLATE_DIR

# ── 法會（event）────────────────────────────────────────────
# 一個批次只處理一場法會：event = {type, year, session}。手打的場次寫法不一（「3」「第3場」「第三場」），
# 正規化成同一個鍵，免得同一場法會在選單上分成兩項。
_CN = '〇一二三四五六七八九'
def _cn_num(n):
    if n < 10: return _CN[n]
    if n < 20: return '十' + (_CN[n % 10] if n % 10 else '')
    if n < 100: return _CN[n // 10] + '十' + (_CN[n % 10] if n % 10 else '')
    return str(n)

def normalize_event(ev):
    """清理 event：去空白、年度轉整數、純數字場次（含「第3場」）改寫成「第三場」。缺 type 或 year 回傳 {}。"""
    ev = dict(ev or {})
    out = {}
    t = re.sub(r'\s+', ' ', str(ev.get('type') or '').replace('|', ' ')).strip()     # | 是 event_key 的分隔字元
    y = str(ev.get('year') or '').strip()
    s = re.sub(r'[\s|]+', '', str(ev.get('session') or ''))
    m = re.fullmatch(r'第?(\d{1,2})場?', s)
    if m: s = f'第{_cn_num(int(m.group(1)))}場'
    if t: out['type'] = t
    if y.isdigit(): out['year'] = int(y)
    if s: out['session'] = s
    return out

def event_key(ev):
    ev = normalize_event(ev)
    if not (ev.get('type') and ev.get('year')): return None
    return f"{ev['year']}|{ev['type']}|{ev.get('session', '')}"

def event_label(ev):
    ev = normalize_event(ev)
    return ' '.join(str(x) for x in (ev.get('year'), ev.get('type'), ev.get('session')) if x)

class Template:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text('utf-8'))
        self.name = self.data['name']
        self.version = self.data.get('version', path.stem)
        self.id = path.stem
        self.rois = self.data['rois']
        # status: active（預設）／retired（被新版取代：仍載入，讓舊紀錄的覆核頁找得到欄位定義，
        # 但不再參與自動判斷，新批次也不能指定）／deleted（使用者刪除：同樣保留檔案給舊紀錄，
        # 但不參與任何判斷、互撞測試、key 命名學習，清單預設隱藏，可復原）
        self.status = self.data.get('status', 'active')
        self.event = normalize_event(self.data.get('event'))
        self.event_key = event_key(self.event)      # None = 未標法會：新批次選不到，需先補上

    @property
    def active(self):
        return self.status not in ('retired', 'deleted')

    @property
    def deleted(self):
        return self.status == 'deleted'

    @property
    def never_keys(self):            # 永不辨識、永不儲存（身分證字號）
        return [k for k, r in self.rois.items() if r.get('pii') == 'never']

    @property
    def name_keys(self):             # 姓名類欄位（強化隱私模式下不外送）
        return [k for k, r in self.rois.items() if r.get('pii') == 'name']

    @property
    def readable_keys(self):
        return [k for k in self.rois if k not in self.never_keys]

    def cloud_keys(self, privacy_level):
        """該隱私等級下允許外送雲端辨識的欄位。"""
        if privacy_level == 'strict':
            return [k for k in self.readable_keys if k not in self.name_keys]
        return list(self.readable_keys)

    def masked_keys(self, privacy_level):
        """外送前需在地端遮蔽的欄位。"""
        keys = list(self.never_keys)
        if privacy_level == 'strict': keys += self.name_keys
        return keys

    def public(self):
        return dict(id=self.id, name=self.name, version=self.version, file=self.path.name,
                    fields={k: {kk: vv for kk, vv in r.items()} for k, r in self.rois.items()},
                    never_keys=self.never_keys, name_keys=self.name_keys,
                    anchor=self.data.get('anchor'), status=self.status, event=self.event,
                    event_key=self.event_key, event_label=event_label(self.event),
                    supersedes=self.data.get('supersedes'), superseded_by=self.data.get('superseded_by'),
                    deleted_at=self.data.get('deleted_at'),
                    identity=[{k: v for k, v in r.items() if k != 'patch'} for r in self.data.get('identity') or []])

def load_all():
    tpls = [Template(p) for p in sorted(TEMPLATE_DIR.glob('*.json'))]
    if not tpls: raise SystemExit(f'找不到模板：{TEMPLATE_DIR}/*.json')
    return tpls
