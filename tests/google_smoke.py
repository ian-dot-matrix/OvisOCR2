# -*- coding: utf-8 -*-
"""Google OCR 引擎冒煙測試：走與網頁端相同的「對位 → 遮蔽身分證字號 → 外送裁切」流程，
   對 Vision / Document AI 各呼叫一次，印出每欄位的字數與最低信心 —— 不印辨識文字。

   用法（從專案根目錄）：
     python tests/google_smoke.py 空白表.png                 # 兩個引擎都跑
     python tests/google_smoke.py 空白表.png --engine docai
     python tests/google_smoke.py 空白表.png --show-text     # 只限空白表／無個資的樣張！

   前置：.env 的 VISION_API_KEY；Document AI 需 gcloud auth application-default login
        並 set-quota-project ljm-shuilu-ocr（或以 DOCAI_ACCESS_TOKEN 直接給 token）。
   測試假伺服器：OCR_GVISION_BASE_URL / OCR_DOCAI_BASE_URL 指向本機即可。"""
import argparse, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings                                   # noqa: E402
from app import imaging, formtpl                                  # noqa: E402
from app.engines.google_engine import VisionEngine, DocAIEngine, GoogleError   # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('image')
    ap.add_argument('--engine', choices=('vision', 'docai', 'both'), default='both')
    ap.add_argument('--template', help='模板 id（template/<id>.json）；預設全部逐一嘗試')
    ap.add_argument('--passes', type=int, default=1)
    ap.add_argument('--show-text', action='store_true', help='印出辨識文字（只限空白表／無個資樣張）')
    a = ap.parse_args()

    s = Settings(profile='cloud')
    p = Path(a.image)
    pages = imaging.decode_upload(p.name, p.read_bytes())
    if not pages: sys.exit('影像解碼失敗')
    tpls = [t for t in formtpl.load_all() if not a.template or t.id == a.template]
    tpl, mapper, diag, img = imaging.align_any(pages[0][1], tpls)
    masked, _ = imaging.mask_regions(img, mapper, tpl, tpl.never_keys)
    keys = tpl.cloud_keys('standard')
    payload, off = imaging.payload_crop(masked, mapper, tpl, keys)
    print(f'模板={tpl.id}  外送裁切={payload.shape[1]}x{payload.shape[0]}  欄位={len(keys)}（遮蔽 {len(tpl.never_keys)} 個個資欄）')

    engines = {'vision': VisionEngine, 'docai': DocAIEngine}
    for name in (['vision', 'docai'] if a.engine == 'both' else [a.engine]):
        eng = engines[name](s)
        print(f'\n== {eng.name}  [{eng.model_label()}]')
        if not eng.installed: print(f'  無法使用：{eng.why_unavailable()}'); continue
        try:
            passes = eng.recognize(payload, off, mapper, tpl, keys, passes=a.passes)
        except GoogleError as e:
            print(f'  失敗（{e.kind}）：{e}'); continue
        for ps in passes:
            raw = ps['raw']; conf = raw['confidence']
            print(f'  [{ps["variant"]}] 延遲 {ps["latency_s"]}s  影像 {ps["image_bytes"] // 1024}KB {ps["image_fmt"]}  '
                  f'字數 {ps["n_symbols"]}（未落入欄位 {ps["unassigned"]}）'
                  + (f'  品質 {ps["quality"]}' if ps.get('quality') else ''))
            for k in keys:
                if tpl.rois[k]['type'] == 'checkbox': continue
                t = raw.get(k) or ''
                line = f'    {k:<20} {tpl.rois[k]["type"]:<9} 字數 {len(t.replace(" ", "")):>3}  信心 {conf.get(k, "-")}'
                if a.show_text: line += f'  「{t}」'
                print(line)


if __name__ == '__main__':
    main()
