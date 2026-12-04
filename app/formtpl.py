# -*- coding: utf-8 -*-
"""模板登錄：template/*.json 每個檔案是一個表單版本。新年度的表只需新增一個模板檔，
   對位時逐一嘗試，對上哪個就用哪個 —— 欄位語意（key）跨版本一致，座標各版本自理。"""
import json
from pathlib import Path
from .config import TEMPLATE_DIR

class Template:
    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text('utf-8'))
        self.name = self.data['name']
        self.version = self.data.get('version', path.stem)
        self.id = path.stem
        self.rois = self.data['rois']
        # status: active（預設）／retired（被新版取代：仍載入，讓舊紀錄的覆核頁找得到欄位定義，
        # 但不再參與自動判斷，新批次也不能指定）
        self.status = self.data.get('status', 'active')
        self.event = self.data.get('event') or {}

    @property
    def active(self):
        return self.status != 'retired'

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
                    supersedes=self.data.get('supersedes'),
                    identity=[{k: v for k, v in r.items() if k != 'patch'} for r in self.data.get('identity') or []])

def load_all():
    tpls = [Template(p) for p in sorted(TEMPLATE_DIR.glob('*.json'))]
    if not tpls: raise SystemExit(f'找不到模板：{TEMPLATE_DIR}/*.json')
    return tpls
