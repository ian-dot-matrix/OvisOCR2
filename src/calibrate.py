# -*- coding: utf-8 -*-
"""空白表校準：把參考圖上量到的像素 ROI，轉成以表格線為基準的正規化模板。
   基準：x 用表格左右外框，y 用表格上緣→自由樂捐總額列下緣，並保持長寬比。
   校準一次後產生 template/neitan_v1.json，之後所有同型表單都對位到這個座標系。"""
import json, os

REF = "待識別資料/截圖 2026-09-02 晚上8.57.16.png"
AX0, AX1 = 74, 2049      # 表格左/右外框 (px on REF)
AY0, AY1 = 264, 614      # 表格上緣 / 金額列下緣 (px on REF)
W, H = AX1 - AX0, AY1 - AY0

# 參考圖上目視校準後的像素框 (x1,y1,x2,y2)
PX = {
 "date_year":   (149,  95,  245, 180),
 "date_month":  (279,  95,  360, 180),
 "date_day":    (398,  95,  490, 180),
 "form_no":     (382, 193,  610, 258),
 "hdr_annot":   (278,   5,  728, 192),
 "chk_18":      (205, 285,  250, 338),
 "chk_17":      (547, 285,  594, 338),
 "chk_16":      (893, 285,  942, 338),
 "chk_15":      (205, 352,  250, 405),
 "chk_other":   (547, 352,  594, 405),
 "other_txt":   (700, 345, 1240, 410),
 "name1":      (1400, 270, 2045, 345),
 "name2":      (1400, 348, 2045, 420),
 "yankou":      (352, 428,  470, 502),
 "waitan":      (700, 428, 1430, 502),
 "amt_wan":     (545, 518,  890, 612),
 "amt_qian":    (945, 518, 1178, 612),
 "amt_bai":    (1230, 518, 1448, 612),
 "amt_shi":    (1495, 518, 1740, 612),
 "amt_yuan":   (1808, 518, 1978, 612),
 "donor_name":  (350, 618, 1010, 706),
 "id_no":      (1200, 618, 2045, 706),
}

# 欄位語意：型別決定 prompt、約束與後處理
# pii: "never" = 永不辨識/儲存（僅用於遮蔽定位）；"name" = 姓名類，雲端「強化隱私」模式下先遮蔽再外送
FIELDS = {
 "date_year":  dict(type="digits", label="日期-民國年", max_new=8, range=[100,199], glyphs=3),
 "date_month": dict(type="digits", label="日期-月",    max_new=6, range=[1,12]),
 "date_day":   dict(type="digits", label="日期-日",    max_new=6, range=[1,31]),
 "form_no":    dict(type="serial", label="原樂捐表編號", max_new=48),
 "hdr_annot":  dict(type="serial", label="表頭加註編號", max_new=72, optional=True),
 "chk_18":     dict(type="checkbox", label="18.延壽功德主"),
 "chk_17":     dict(type="checkbox", label="17.吉祥功德主"),
 "chk_16":     dict(type="checkbox", label="16.福壽功德主"),
 "chk_15":     dict(type="checkbox", label="15.如意功德主"),
 "chk_other":  dict(type="checkbox", label="其它"),
 "other_txt":  dict(type="freetext", label="其它-內容", max_new=24, optional=True),
 "name1":      dict(type="person",  label="功德主姓名1", max_new=16, strip_prefix="1.", pii="name"),
 "name2":      dict(type="person",  label="功德主姓名2", max_new=16, strip_prefix="2.", pii="name"),
 "yankou":     dict(type="digits",  label="外壇-燄口齋堂數", max_new=6, range=[1,99], optional=True),
 "waitan":     dict(type="person",  label="外壇-功德主", max_new=24, optional=True, pii="name"),
 "amt_wan":    dict(type="cjk_num", label="金額-萬位", max_new=10),
 "amt_qian":   dict(type="cjk_num", label="金額-仟位", max_new=8),
 "amt_bai":    dict(type="cjk_num", label="金額-佰位", max_new=8),
 "amt_shi":    dict(type="cjk_num", label="金額-拾位", max_new=8),
 "amt_yuan":   dict(type="cjk_num", label="金額-元位", max_new=8),
 "donor_name": dict(type="person",  label="捐款人姓名", max_new=16, pii="name"),
 # pii="never"：依信服部需求「身分證字號不辨識、不儲存」——只保留 ROI 供遮蔽定位，任何引擎都不讀取
 "id_no":      dict(type="roc_id",  label="身分證字號", max_new=20, pii="never"),
}

def main():
    rois = {}
    for k,(x1,y1,x2,y2) in PX.items():
        rois[k] = dict(
            u1=round((x1-AX0)/W, 6), v1=round((y1-AY0)/H, 6),
            u2=round((x2-AX0)/W, 6), v2=round((y2-AY0)/H, 6), **FIELDS[k])
    tpl = dict(
        name="靈鷲山水陸空大法會-內壇樂捐表", version="v1",
        note="僅適用此一表種。座標系: u=(x-表左)/表寬, v=(y-表上)/(金額列下緣-表上)",
        anchor=dict(aspect=round(H/W, 6),                 # 表寬→Y單位的比例，用於預測列線
                    row_v=[0.0, 0.451429, 0.677143, 0.725714, 1.0, 1.265714]),
        ref_image=os.path.basename(REF), rois=rois)
    os.makedirs("template", exist_ok=True)
    json.dump(tpl, open("template/neitan_v1.json","w"), ensure_ascii=False, indent=1)
    print(f"模板已產生: template/neitan_v1.json  欄位數={len(rois)}  aspect={tpl['anchor']['aspect']}")

if __name__ == "__main__":
    main()
