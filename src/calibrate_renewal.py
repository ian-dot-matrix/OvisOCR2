# -*- coding: utf-8 -*-
"""續報單版校準：內壇樂捐表「續報」版面（表頭多了「2027年續報單／原樂捐表編號」，
   且日期／金額欄位是「印刷單位字＋前方留白手寫」而非新報版的獨立框格）。
   範圍比照 neitan_v1：只到「捐款人姓名／身分證字號」列，不含下方「捐款方式／
   信用卡捐贈授權書」整塊（信用卡卡號等欄位暫不做辨識，見 README 換新表單章節）。

   沒有空白續報單可用，三張樣本（001/002/003）皆為已填寫真跡，故直接以印刷格線
   （表格外框＋內壇/外壇/金額/捐贈者資料列的分隔線）為基準量測，不受手寫內容干擾；
   量測時鎖定 001_scan.tiff 作參考圖，並已用三張樣本跑過 align_auto 交叉驗證
   （見 src/verify_calibrate_renewal.py）。"""
import json, os

REF = "待識別資料/001_scan.tiff"
AX0, AX1 = 54, 809       # 表格左/右外框 (px on REF，與 align.py 執行時期偵測值一致)
AY0, AY1 = 144, 287      # 內壇列上緣 / 自由樂捐總額列下緣 (px on REF)
W, H = AX1 - AX0, AY1 - AY0

# 參考圖上量測的像素框 (x1,y1,x2,y2)
# 日期／金額欄沒有印刷格線，是「印刷單位字（年/月/日、萬/仟/佰/拾/元）前方留白手寫」，
# 框選的是留白區，不含單位字本身。
PX = {
 "date_year":   (88,   93,  133,  122),
 "date_month":  (158,  93,  178,  122),
 "date_day":    (201,  93,  227,  122),
 "form_no":     (185, 122,  270,  143),
 "hdr_annot":   (340,   0,  700,   25),
 "chk_18":      (104, 146,  127,  173),
 "chk_17":      (231, 146,  257,  173),
 "chk_16":      (367, 146,  393,  173),
 "chk_15":      (99,  180,  121,  208),
 "chk_other":   (227, 180,  249,  208),
 "other_txt":   (280, 180,  465,  208),
 "name1":       (590, 146,  805,  178),
 "name2":       (590, 180,  805,  213),
 "yankou":      (163, 217,  203,  249),
 "waitan":      (307, 217,  550,  249),
 "amt_wan":     (262, 250,  326,  288),
 "amt_qian":    (352, 252,  428,  286),
 "amt_bai":     (478, 252,  540,  286),
 "amt_shi":     (580, 252,  650,  286),
 "amt_yuan":    (695, 252,  750,  286),
 "donor_name":  (176, 290,  437,  324),
 "id_no":       (519, 290,  806,  324),
}

# 欄位語意跟 neitan_v1 一致（同一張表的同一批欄位，只是印刷位置換了）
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
 "id_no":      dict(type="roc_id",  label="身分證字號", max_new=20, pii="never"),
}

def main():
    rois = {}
    for k,(x1,y1,x2,y2) in PX.items():
        rois[k] = dict(
            u1=round((x1-AX0)/W, 6), v1=round((y1-AY0)/H, 6),
            u2=round((x2-AX0)/W, 6), v2=round((y2-AY0)/H, 6), **FIELDS[k])
    tpl = dict(
        name="靈鷲山水陸空大法會-內壇樂捐表(續報單)", version="renew_v1",
        note="僅適用「續報單」版面（表頭含 2027年續報單／原樂捐表編號）。"
             "範圍同 neitan_v1，不含捐款方式／信用卡捐贈授權書。"
             "座標系: u=(x-表左)/表寬, v=(y-內壇列上緣)/(自由樂捐總額列下緣-內壇列上緣)",
        anchor=dict(aspect=round(H/W, 6),
                    row_v=[0.0, 0.496503, 0.748252, 1.0, 1.27972]),
        ref_image=os.path.basename(REF), rois=rois)
    os.makedirs("template", exist_ok=True)
    json.dump(tpl, open("template/neitan_renew_v1.json","w"), ensure_ascii=False, indent=1)
    print(f"模板已產生: template/neitan_renew_v1.json  欄位數={len(rois)}  aspect={tpl['anchor']['aspect']}")

if __name__ == "__main__":
    main()
