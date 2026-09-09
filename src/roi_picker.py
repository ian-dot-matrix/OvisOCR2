# -*- coding: utf-8 -*-
"""互動式量測工具：在新的參考圖（空白表）上用滑鼠框選/點選，直接印出可貼進
   calibrate.py 的座標，取代肉眼讀像素尺標再手key的流程。

用法：
  # 框選模式：拖曳畫框選多個欄位，Enter確認每個框、再畫下一個，Esc/q結束。
  # 對應 calibrate.py 的 PX = {...}
  python src/roi_picker.py 待識別資料/新表.png --mode box

  # 點選模式：單擊記錄每個點的 (x,y)，用來量表格外框 AX0/AX1/AY0/AY1
  # （例如依序點：表左緣、表右緣、表上緣、金額列下緣）
  python src/roi_picker.py 待識別資料/新表.png --mode point

畫面會依螢幕寬度自動縮小顯示，但印出的座標一律換算回原圖像素。
"""
import cv2, sys, argparse

MAX_DISP_W = 1400


def _load_scaled(path):
    img = cv2.imread(path)
    if img is None:
        sys.exit(f'讀不到影像: {path}')
    h, w = img.shape[:2]
    scale = min(1.0, MAX_DISP_W / w)
    disp = cv2.resize(img, (int(w * scale), int(h * scale))) if scale < 1.0 else img.copy()
    return img, disp, scale


def box_mode(path):
    img, disp, scale = _load_scaled(path)
    print('拖曳畫框 → Enter/Space 確認該框 → 繼續畫下一個 → Esc 結束全部')
    boxes = cv2.selectROIs('拖曳框選欄位 (Esc結束)', disp, showCrosshair=True, fromCenter=False)
    cv2.destroyAllWindows()
    if len(boxes) == 0:
        print('沒有選取任何框。'); return
    print(f'\n共 {len(boxes)} 個框，依序輸入欄位名稱（對應 calibrate.py 的 PX 鍵名）：\n')
    px = {}
    for i, (x, y, w, h) in enumerate(boxes):
        x1, y1 = round(x / scale), round(y / scale)
        x2, y2 = round((x + w) / scale), round((y + h) / scale)
        name = input(f'  框{i+1} 像素=({x1},{y1},{x2},{y2}) 欄位名稱: ').strip() or f'field_{i+1}'
        px[name] = (x1, y1, x2, y2)
    print('\n# 貼進 calibrate.py 的 PX = { ... }：')
    for k, (x1, y1, x2, y2) in px.items():
        print(f' "{k}": ({x1}, {y1}, {x2}, {y2}),')


def point_mode(path):
    img, disp, scale = _load_scaled(path)
    pts = []
    win = '單擊記錄座標 (按任意鍵結束)'

    def on_click(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN:
            ox, oy = round(x / scale), round(y / scale)
            pts.append((ox, oy))
            print(f'  點{len(pts)}: x={ox}, y={oy}')
            cv2.drawMarker(disp, (x, y), (0, 0, 255), cv2.MARKER_CROSS, 14, 2)
            cv2.imshow(win, disp)

    print('依序單擊要量測的點（例如：表左緣→表右緣→表上緣→金額列下緣），任意鍵結束視窗。')
    cv2.imshow(win, disp)
    cv2.setMouseCallback(win, on_click)
    cv2.waitKey(0)
    cv2.destroyAllWindows()
    if pts:
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        print(f'\n所有點: {pts}')
        print(f'# 若依序點了 表左/表右/表上/金額列下緣，可直接對應：')
        print(f'# AX0, AX1 = {xs[0] if len(xs)>0 else "?"}, {xs[1] if len(xs)>1 else "?"}')
        print(f'# AY0, AY1 = {ys[2] if len(ys)>2 else "?"}, {ys[3] if len(ys)>3 else "?"}')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('image')
    ap.add_argument('--mode', choices=['box', 'point'], default='box')
    a = ap.parse_args()
    (box_mode if a.mode == 'box' else point_mode)(a.image)
