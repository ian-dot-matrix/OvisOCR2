# -*- coding: utf-8 -*-
"""清明懷恩法會認捐表校準：「清明懷恩大法會 認捐表」（2026-03-22，靈鷲山基隆講堂承辦）。
   與內壇樂捐表、先修法會認捐表是不同表種，欄位語意各自獨立，不沿用其他表的 key。

   21 張樣本（短期-清明懷恩21.pdf，拆頁後置於 待識別資料/清明懷恩/）皆為同一印刷版，
   各頁只差掃描位移（表上緣 354–379px）與 ≤0.2° 傾角。以 p03 量測。

   範圍：消災功德主 10 格、超渡牌位四類（歷代祖先／往生者／地基主／冤親債主）與各自陽上人、
   功德項目表（贊助法會、大士燄口、左右各 4 列隨喜功德）、緣金總額、捐贈者姓名、
   表尾服務委員／區／分會／暫收條編號。
   生日／聯絡電話／通訊地址／信用卡授權書／服務委員行動電話不辨識，但設為 pii="never"
   的遮蔽框 —— 雲端只收已遮蔽影像的欄位聯集裁切，捐贈者姓名到表尾的聯集會涵蓋這些列。"""
import json, os

# (參考圖, 表左, 表右, 表上緣, 緣金總額列下緣, 用於 row_v 的列線)
# 列線取各頁都偵測得到的整幅／半幅橫線（表上緣→信用卡區下緣，共 24 條）。
# 與先修法會認捐表同理：列距 ~70–180px，少數列線會巧合命中別的表，故用多列線＋min_rows。
REF = ("待識別資料/清明懷恩/p03.jpeg", 58, 2344, 356, 2278,
       [356, 480, 611, 689, 812, 950, 1132, 1283, 1363, 1523, 1685, 1755,
        1857, 1959, 2058, 2164, 2278, 2408, 2531, 2664, 2812, 2962, 3080, 3247])
MIN_ROWS, SNAP_TOL = 20, 0.008

# ---- p03 像素座標 ----
PX = {
 "serial_no":  (1660,   15, 2420,  285),     # 手寫於標題右側；下緣止於「填表日期」印刷列之上
 "front_no":   ( 105,  160,  640,  234),
 "fill_month": (2094,  265, 2153,  354),
 "fill_day":   (2200,  265, 2305,  354),
}
# 消災功德主：上下兩列各 5 格，格內左上印有序號 1–10
XZ_COLS = [408, 770, 1152, 1531, 1949, 2344]
for r, (t, b) in enumerate([(356, 480), (480, 611)]):
    for c in range(5):
        PX[f"xz_name_{r*5+c+1}"] = (XZ_COLS[c] + 6, t + 5, XZ_COLS[c+1] - 5, b - 5)
PX.update({
 # 超渡牌位：左半為類別與內容，右半（x≥1494）為陽上人；冤親債主列無內容欄、陽上人自 x=499 起
 "cd_zuxian":        (  86,  722,  141,  776),
 "cd_zuxian_name":   ( 150,  700,  410,  806),     # 「＿＿氏 歷代祖先」的姓氏留白
 "cd_zuxian_yang":   (1690,  695, 2340,  806),
 "cd_wangsheng":     (  86,  818,  141,  873),
 "cd_wangsheng_txt": ( 383,  818, 1488,  944),     # 緊接印刷「：」之後
 "cd_wangsheng_yang":(1690,  818, 2340,  944),
 "cd_dijizhu":       (  85,  955,  141, 1010),
 "cd_dijizhu_addr":  ( 565,  956, 1488, 1126),     # 標籤「地基主一地址：」右側
 "cd_dijizhu_addr2": ( 148, 1035,  565, 1126),     # 換行寫到標籤正下方的部分（框不含印刷字，墨跡判斷才可靠）
 "cd_dijizhu_yang":  (1690,  956, 2340, 1126),
 "cd_yuanqin":       (  85, 1175,  141, 1229),
 "cd_yuanqin_yang":  ( 700, 1138, 2340, 1277),
 # 功德項目表上半：功德金 384–705、功德主 705–1151；右側為印刷說明不辨識
 "zz_amt":     ( 390, 1369,  700, 1518),
 "zz_donor":   ( 711, 1369, 1146, 1518),
 "ds_count":   (  66, 1560,  148, 1670),           # 「＿大士燄口」的數量留白
 "ds_amt":     ( 390, 1528,  700, 1680),
 "ds_donor":   ( 711, 1528, 1146, 1680),
 # 隨喜功德 左半：品項 59–384、功德金 384–705、功德主 705–1148
 "hg_amt":     ( 390, 1760,  700, 1852),
 "hg_donor":   ( 711, 1760, 1143, 1852),
 "dz_amt":     ( 390, 1862,  700, 1954),
 "dz_donor":   ( 711, 1862, 1143, 1954),
 "yk_tang":    ( 190, 1964,  234, 2031),           # 「燄口＿堂」的堂數留白：止於印刷「堂」(x≥237) 與底線 (y≈2036) 之前
 "yk_amt":     ( 390, 1964,  700, 2053),
 "yk_donor":   ( 711, 1964, 1143, 2053),
 "yksx_amt":   ( 390, 2063,  700, 2160),
 "yksx_donor": ( 711, 2063, 1143, 2160),
 # 隨喜功德 右半：品項 1148–1529、功德金 1529–1749、功德主 1749–2344
 "bm_amt":     (1535, 1760, 1744, 1852),
 "bm_donor":   (1755, 1760, 2339, 1852),
 "xq_amt":     (1535, 1862, 1744, 1954),
 "xq_donor":   (1755, 1862, 2339, 1954),
 "lh_amt":     (1535, 1964, 1744, 2053),
 "lh_donor":   (1755, 1964, 2339, 2053),
 "gd_amt":     (1535, 2063, 1744, 2160),
 "gd_donor":   (1755, 2063, 2339, 2160),
 # 緣金總額：手寫在印刷單位字前方留白（新台幣｜拾萬｜萬｜仟｜佰｜拾｜元整）
 "tot_shiwan": ( 605, 2170,  815, 2273),
 "tot_wan":    ( 945, 2170, 1156, 2273),
 "tot_qian":   (1224, 2170, 1435, 2273),
 "tot_bai":    (1497, 2170, 1708, 2273),
 "tot_shi":    (1776, 2170, 1981, 2273),
 "tot_yuan":   (2043, 2170, 2186, 2273),
 # 捐贈者資料
 "donor_name":  ( 446, 2284,  911, 2403),
 "donor_birth": ( 921, 2284, 1413, 2403),
 "id_no":       (1630, 2284, 2340, 2403),
 "donor_phone": ( 446, 2413, 2340, 2526),
 "donor_addr":  ( 446, 2536, 2340, 2659),
 "card_block":  (  58, 2664, 2344, 3247),
 # 表尾（辦事處填寫）
 "service_member": ( 330, 3290,  735, 3385),
 "service_area":   ( 738, 3290,  965, 3385),     # 「＿＿區」
 "service_branch": (1015, 3290, 1212, 3385),     # 「＿＿分會」
 "service_phone":  ( 330, 3386, 1100, 3480),     # 手寫常超出底線右端，遮蔽框放寬
 "receipt_no":     (1750, 3375, 2300, 3480),
})

NAME = dict(type="person", max_new=16, optional=True, pii="name")
CHK = lambda label: dict(type="checkbox", label=label)
MONEY = lambda label: dict(type="money", label=label, max_new=12, optional=True, range=[1, 9999999])
# 遮蔽邊界 [左,右,上,下]（u/v 單位）：同先修法會認捐表，逐欄指定緊邊界，避免遮到相鄰的
# 緣金總額與捐贈者姓名。
TIGHT = [0.003, 0.003, 0.003, 0.003]
NEVER = lambda label: dict(type="freetext", label=label, pii="never", mask_pad=TIGHT)   # 只做遮蔽定位

FIELDS = {
 # 編號為手寫流水號（樣本 995–1026，3–4 碼），非固定長度，故用 digits＋range 而非 serial
 "serial_no":  dict(type="digits", label="認捐表編號", max_new=8, range=[1, 99999]),
 "front_no":   dict(type="freetext", label="前端報名編號", max_new=24, optional=True),
 "fill_month": dict(type="digits", label="填表日期-月", max_new=6, range=[1, 12]),
 "fill_day":   dict(type="digits", label="填表日期-日", max_new=6, range=[1, 31]),
 "cd_zuxian":         CHK("超渡-氏歷代祖先"),
 "cd_zuxian_name":    dict(type="freetext", label="超渡-歷代祖先姓氏", max_new=8, optional=True, pii="name"),
 "cd_zuxian_yang":    dict(NAME, label="超渡-歷代祖先-陽上人", max_new=32),
 "cd_wangsheng":      CHK("超渡-往生者"),
 "cd_wangsheng_txt":  dict(NAME, label="超渡-往生者姓名", max_new=32),
 "cd_wangsheng_yang": dict(NAME, label="超渡-往生者-陽上人", max_new=32),
 "cd_dijizhu":        CHK("超渡-地基主"),
 "cd_dijizhu_addr":   dict(type="freetext", label="超渡-地基主地址", max_new=64, optional=True, pii="name"),
 "cd_dijizhu_addr2":  dict(type="freetext", label="超渡-地基主地址(標籤下方)", max_new=32, optional=True, pii="name"),
 "cd_dijizhu_yang":   dict(NAME, label="超渡-地基主-陽上人", max_new=32),
 "cd_yuanqin":        CHK("超渡-冤親債主"),
 "cd_yuanqin_yang":   dict(NAME, label="超渡-冤親債主-陽上人", max_new=32),
 "zz_amt":     MONEY("贊助法會-功德金"),
 "zz_donor":   dict(NAME, label="贊助法會-功德主", max_new=48),
 "ds_count":   dict(type="digits", label="大士燄口-數量", max_new=6, range=[1, 99], optional=True),
 "ds_amt":     MONEY("大士燄口-功德金"),
 "ds_donor":   dict(NAME, label="大士燄口-功德主", max_new=48),
 "hg_amt":     MONEY("供花果-功德金"),
 "hg_donor":   dict(NAME, label="供花果-功德主", max_new=48),
 "dz_amt":     MONEY("打齋-功德金"),
 "dz_donor":   dict(NAME, label="打齋-功德主", max_new=48),
 "yk_tang":    dict(type="digits", label="燄口-堂數", max_new=6, range=[1, 99], optional=True),
 "yk_amt":     MONEY("燄口-功德金"),
 "yk_donor":   dict(NAME, label="燄口-功德主", max_new=48),
 "yksx_amt":   MONEY("隨喜燄口-功德金"),
 "yksx_donor": dict(NAME, label="隨喜燄口-功德主", max_new=48),
 "bm_amt":     MONEY("白米贊普-功德金"),
 "bm_donor":   dict(NAME, label="白米贊普-功德主", max_new=48),
 "xq_amt":     MONEY("孝親燈-功德金"),
 "xq_donor":   dict(NAME, label="孝親燈-功德主", max_new=48),
 "lh_amt":     MONEY("蓮花燈-功德金"),
 "lh_donor":   dict(NAME, label="蓮花燈-功德主", max_new=48),
 "gd_amt":     MONEY("供燈-功德金"),
 "gd_donor":   dict(NAME, label="供燈-功德主", max_new=48),
 "tot_shiwan": dict(type="cjk_num", label="緣金總額-拾萬位", max_new=10),
 "tot_wan":    dict(type="cjk_num", label="緣金總額-萬位", max_new=8),
 "tot_qian":   dict(type="cjk_num", label="緣金總額-仟位", max_new=8),
 "tot_bai":    dict(type="cjk_num", label="緣金總額-佰位", max_new=8),
 "tot_shi":    dict(type="cjk_num", label="緣金總額-拾位", max_new=8),
 "tot_yuan":   dict(type="cjk_num", label="緣金總額-元位", max_new=8),
 "donor_name":  dict(type="person", label="捐贈者姓名", max_new=16, pii="name"),
 "id_no":       dict(type="roc_id", label="身分證字號", max_new=20, pii="never",
                     mask_pad=[0.01, 0.05, 0.003, 0.005], mask_to_edge=True),
 "donor_birth": NEVER("捐贈者生日"),
 "donor_phone": NEVER("連絡電話"),
 "donor_addr":  NEVER("通訊地址"),
 "card_block":  NEVER("信用卡捐款授權書"),
 "service_member": dict(NAME, label="服務委員"),
 "service_area":   dict(type="freetext", label="服務委員-區", max_new=12, optional=True),
 "service_branch": dict(type="freetext", label="服務委員-分會", max_new=12, optional=True),
 "service_phone":  NEVER("服務委員行動電話"),
 "receipt_no":     dict(type="serial", label="暫收條編號", max_new=24, serial_len=8, optional=True),
}
for i in range(1, 11):
    FIELDS[f"xz_name_{i}"] = dict(NAME, label=f"消災功德主{i}", strip_prefix=f"{i}")

def _norm(ref, px):
    _, ax0, ax1, ay0, ay1, _ = ref
    W, H = ax1 - ax0, ay1 - ay0
    x1, y1, x2, y2 = px
    return dict(u1=round((x1-ax0)/W, 6), v1=round((y1-ay0)/H, 6),
                u2=round((x2-ax0)/W, 6), v2=round((y2-ay0)/H, 6))

def build(ref, version, note):
    path, ax0, ax1, ay0, ay1, lines = ref
    rois = {k: dict(_norm(ref, PX[k]), **FIELDS[k]) for k in PX}
    return dict(
        name="靈鷲山-清明懷恩大法會認捐表(2026)", version=version,
        note=note + " 座標系: u=(x-表左)/表寬, v=(y-表上緣)/(緣金總額列下緣-表上緣)",
        anchor=dict(aspect=round((ay1-ay0)/(ax1-ax0), 6),
                    row_v=[round((y-ay0)/(ay1-ay0), 6) for y in lines],
                    min_rows=MIN_ROWS, snap_tol=SNAP_TOL, outer_alts=True),
        ref_image=os.path.basename(path), rois=rois)

def main():
    assert set(PX) == set(FIELDS), set(PX) ^ set(FIELDS)
    t = build(REF, "v1", "單一印刷版：綠色「超渡牌位」橫幅、消災功德主 10 格。")
    os.makedirs("template", exist_ok=True)
    json.dump(t, open("template/qingming_v1.json", "w"), ensure_ascii=False, indent=1)
    print(f"模板已產生: template/qingming_v1.json  欄位數={len(t['rois'])}  aspect={t['anchor']['aspect']}  列線={len(t['anchor']['row_v'])}")

if __name__ == "__main__":
    main()
