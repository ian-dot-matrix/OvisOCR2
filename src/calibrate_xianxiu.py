# -*- coding: utf-8 -*-
"""先修法會認捐表校準：「大悲懺暨瑜伽燄口法會 認捐表」（2026 年水陸第三場先修法會）。
   與內壇樂捐表是不同表種，欄位語意各自獨立，不沿用 neitan 的 key。

   同一批 21 張樣本（短期-先修三21.pdf）有兩種印刷版，格線完全相同，差在：
     - A 版（p01–p04）：白底表頭，編號手寫在標題右側；平安功德主列為「□消災 □超度」；
       下方左半「大士燄口／燄口／燄口隨喜」三列等高約 97px，隨喜列特別高。
     - B 版（p05–p21）：綠色橫幅表頭，編號手寫在橫幅右上；平安功德主列為
       「□個人超度01 □個人消災01」（順序相反）；下方左半三列約 151/155/178px。
   兩版皆以 B 版 p05 為主量測，A 版只覆寫不同之處（以 p01 量測、各自換算）。
   兩版格線對位都會成功，故以 anchor.above_lines（表上方整幅橫線數：B 版橫幅上下緣
   ≥1 條、A 版 0 條）區分，見 align.py。

   範圍：牌位／超度內容、下方功德項目表、緣金總額、捐贈者姓名、表尾暫收條編號與服務委員。
   聯絡電話／通訊地址／E-mail／生日／信用卡授權書／服務委員行動電話不辨識，但設為
   pii="never" 的遮蔽框 —— 雲端只收已遮蔽影像的欄位聯集裁切，而捐贈者姓名到表尾暫收條
   編號的聯集會涵蓋這些列，不遮就會外送。"""
import json, os

# (參考圖, 表左, 表右, 表上緣, 緣金總額列下緣, 用於 row_v 的列線)
# 列線取兩版共有、各頁都偵測得到的整幅／半幅橫線（表上緣→信用卡區下緣，共 24 條）。
# 本表每列僅 ~90px，少數列線加上預設容許誤差會巧合命中內壇樂捐表或本表橫幅
# （實測 6 條列線時 001_scan.tiff 內壇樂捐表 6/6 全中），故用多列線＋min_rows。
REF_B = ("待識別資料/先修三/p05.jpeg", 100, 2379, 475, 2069,
         [475, 562, 654, 741, 831, 918, 1008, 1122, 1379, 1395, 1489, 1592,
          1695, 1795, 1973, 2069, 2173, 2280, 2386, 2497, 2591, 2686, 2781, 2927])
REF_A = ("待識別資料/先修三/p01.jpeg", 106, 2381, 468, 2063,
         [468, 555, 646, 733, 823, 910, 1000, 1114, 1370, 1387, 1481, 1578,
          1675, 1773, 1970, 2063, 2167, 2273, 2380, 2490, 2584, 2679, 2774, 2945])
MIN_ROWS, SNAP_TOL = 18, 0.025

def _row(c, h=26): return (c - h, c + h)

# ---- B 版（p05 像素座標）----
PAI = {"dabei": (562, 654), "daci": (654, 741), "puti": (741, 831), "yuanman": (831, 918), "pingan": (918, 1008)}
PX_B = {
 "serial_no":   (1600,   10, 2380,  320),     # 手寫位置不固定（橫幅右上～標題右側）
 "front_no":    ( 125,  198,  570,  272),
 "fill_month":  (2072,  360, 2172,  470),
 "fill_day":    (2222,  360, 2330,  470),
}
for k, (t, b) in PAI.items():
    y1, y2 = _row((t + b) // 2)
    PX_B[f"pw_{k}"] = (248, y1, 297, y2)
    if k != "pingan":
        PX_B[f"pw_{k}_xz"] = (675, y1, 723, y2)
        PX_B[f"pw_{k}_cd"] = (848, y1, 897, y2)
    PX_B[f"pw_{k}_amt"] = (1310, t + 4, 1596, b - 4)
PX_B["pw_pingan_cd"] = (644, 937, 692, 989)       # B 版：□個人超度01 在前
PX_B["pw_pingan_xz"] = (890, 937, 938, 989)       #        □個人消災01 在後
for i, (t, b) in enumerate(PAI.values()):
    PX_B[f"xz_name_{i+1}"] = (1606, t + 3, 1946, b - 3)
    PX_B[f"xz_name_{i+6}"] = (1953, t + 3, 2374, b - 3)
PX_B.update({
 "yang_1":           (1476, 1015, 1905, 1118),
 "yang_2":           (1960, 1015, 2376, 1118),
 "cd_leijie":        ( 250, 1165,  296, 1214),
 "cd_bingzhang":     ( 796, 1165,  850, 1214),
 "cd_yewu":          (1466, 1165, 1522, 1214),
 "cd_zuxian":        ( 250, 1250,  296, 1299),
 "cd_zuxian_name":   ( 300, 1222,  485, 1305),
 "cd_wangsheng":     ( 796, 1250,  850, 1299),
 "cd_wangsheng_txt": (1050, 1222, 1450, 1305),
 "cd_other":         (1466, 1250, 1522, 1299),
 "cd_other_txt":     (1705, 1222, 2375, 1305),
 "cd_dijizhu":       ( 250, 1328,  296, 1384),
 "cd_dijizhu_addr":  ( 725, 1310, 2375, 1390),
 # 下方功德項目表 左半（A/B 版列高不同，A 版另見 PX_A）
 "ds_chk":     ( 125, 1540,  172, 1592),
 "ds_count":   ( 170, 1515,  310, 1600),
 "ds_amt":     ( 572, 1494,  830, 1636),
 "ds_donor":   ( 840, 1494, 1298, 1636),
 "yk_chk":     ( 125, 1690,  172, 1742),
 "yk_tang":    ( 278, 1665,  385, 1760),
 "yk_amt":     ( 572, 1644,  830, 1791),
 "yk_donor":   ( 840, 1644, 1298, 1791),
 "yksx_chk":   ( 125, 1853,  172, 1905),
 "yksx_amt":   ( 572, 1799,  830, 1969),
 "yksx_donor": ( 840, 1799, 1298, 1969),
 # 右半（兩版相同）
 "gy_chk":     (1336, 1522, 1382, 1572),
 "gy_amt":     (1606, 1493, 1840, 1589),
 "gy_donor":   (1848, 1493, 2375, 1589),
 "dz_chk":     (1336, 1616, 1382, 1666),
 "dz_amt":     (1606, 1596, 1840, 1692),
 "dz_donor":   (1848, 1596, 2375, 1692),
 "hg_chk":     (1336, 1720, 1382, 1770),
 "hg_amt":     (1606, 1699, 1840, 1792),
 "hg_donor":   (1848, 1699, 2375, 1792),
 "dbd_chk":    (1336, 1831, 1382, 1881),
 "dbd_amt":    (1606, 1799, 1840, 1969),
 "dbd_xz":     (1945, 1799, 2375, 1879),     # 避開印刷「消災」「亡者」小字
 "dbd_wz":     (1945, 1885, 2375, 1969),
 # 緣金總額：手寫在印刷單位字前方留白
 "tot_shiwan": ( 800, 1978,  935, 2066),
 "tot_wan":    (1005, 1978, 1195, 2066),
 "tot_qian":   (1265, 1978, 1465, 2066),
 "tot_bai":    (1527, 1978, 1730, 2066),
 "tot_shi":    (1792, 1978, 1990, 2066),
 "tot_yuan":   (2056, 1978, 2226, 2066),
 # 捐贈者資料
 "donor_name":  ( 483, 2073,  868, 2170),
 "donor_birth": (1020, 2073, 1450, 2170),
 "id_no":       (1727, 2073, 2375, 2170),
 "donor_phone": ( 483, 2176, 2375, 2277),
 "donor_addr":  ( 483, 2283, 2375, 2383),
 "donor_email": ( 483, 2389, 2375, 2494),
 "card_block":  ( 100, 2500, 2379, 2927),
 # 表尾（辦事處填寫）
 "service_member": ( 360, 3185,  760, 3300),
 "service_phone":  ( 340, 3330,  760, 3425),
 "receipt_no":     (2010, 3190, 2410, 3300),
})

# ---- A 版覆寫（p01 像素座標）----
PX_A = {
 "serial_no":    (1930,  110, 2400,  330),
 "front_no":     ( 123,  262,  575,  336),
 "fill_month":   (2066,  362, 2166,  464),
 "fill_day":     (2210,  362, 2325,  464),
 "pw_pingan_xz": ( 681,  929,  724,  981),    # A 版：□消災 在前
 "pw_pingan_cd": ( 853,  929,  897,  981),    #        □超度 在後
 "ds_chk":     ( 132, 1522,  175, 1572),
 "ds_count":   ( 172, 1500,  315, 1578),
 "ds_amt":     ( 577, 1485,  833, 1575),
 "ds_donor":   ( 843, 1485, 1303, 1575),
 "yk_chk":     ( 132, 1620,  175, 1672),
 "yk_tang":    ( 278, 1595,  380, 1675),
 "yk_amt":     ( 577, 1582,  833, 1672),
 "yk_donor":   ( 843, 1582, 1303, 1672),
 "yksx_chk":   ( 132, 1715,  175, 1767),
 "yksx_amt":   ( 577, 1679,  833, 1966),
 "yksx_donor": ( 843, 1679, 1303, 1966),
 "card_block":   ( 106, 2493, 2381, 2950),    # A 版信用卡區下緣低約 18px
 # A 版表尾比 B 版高約 50px
 "service_member": ( 360, 3160,  760, 3262),
 "service_phone":  ( 340, 3262,  760, 3350),
 "receipt_no":     (2010, 3160, 2410, 3262),
}

NAME = dict(type="person", max_new=16, optional=True, pii="name")
CHK = lambda label: dict(type="checkbox", label=label)
MONEY = lambda label: dict(type="money", label=label, max_new=12, optional=True, range=[1, 9999999])
# 遮蔽邊界 [左,右,上,下]（u/v 單位）。app 對 pii=never 預設的安全邊（左 9%、上 4%、下 9%）
# 是為內壇樂捐表的單一身分證欄設計；本表身分證列正上方就是緣金總額、聯絡資料列緊貼
# 捐贈者姓名，套預設會把要辨識的金額與姓名一起遮掉，故逐欄指定緊的邊界。
TIGHT = [0.003, 0.003, 0.003, 0.003]
NEVER = lambda label: dict(type="freetext", label=label, pii="never", mask_pad=TIGHT)   # 只做遮蔽定位

PAI_LABEL = {"dabei": "大悲功德主50", "daci": "大慈功德主30", "puti": "菩提功德主10",
             "yuanman": "圓滿功德主05", "pingan": "平安功德主01"}
FIELDS = {
 "serial_no":  dict(type="serial", label="認捐表編號", max_new=16, serial_len=4),
 "front_no":   dict(type="freetext", label="前端編號", max_new=24, optional=True),
 "fill_month": dict(type="digits", label="填表日期-月", max_new=6, range=[1, 12]),
 "fill_day":   dict(type="digits", label="填表日期-日", max_new=6, range=[1, 31]),
 "cd_leijie":        CHK("超度-累劫冤親債主"),
 "cd_bingzhang":     CHK("超度-病障之冤親債主"),
 "cd_yewu":          CHK("超度-業務往來之冤親債主"),
 "cd_zuxian":        CHK("超度-氏歷代祖先"),
 "cd_zuxian_name":   dict(type="freetext", label="超度-歷代祖先姓氏", max_new=8, optional=True, pii="name"),
 "cd_wangsheng":     CHK("超度-往生者"),
 "cd_wangsheng_txt": dict(NAME, label="超度-往生者姓名", max_new=24),
 "cd_other":         CHK("超度-其他"),
 "cd_other_txt":     dict(type="freetext", label="超度-其他內容", max_new=32, optional=True),
 "cd_dijizhu":       CHK("超度-地基主"),
 "cd_dijizhu_addr":  dict(type="freetext", label="超度-地基主地址", max_new=64, optional=True, pii="name"),
 "yang_1": dict(NAME, label="陽上人1", strip_prefix="1."),
 "yang_2": dict(NAME, label="陽上人2", strip_prefix="2."),
 "ds_chk":     CHK("大士燄口"),
 "ds_count":   dict(type="digits", label="大士燄口-數量", max_new=6, range=[1, 99], optional=True),
 "ds_amt":     MONEY("大士燄口-功德金"),
 "ds_donor":   dict(NAME, label="大士燄口-功德主", max_new=48),
 "yk_chk":     CHK("燄口"),
 "yk_tang":    dict(type="digits", label="燄口-堂數", max_new=6, range=[1, 99], optional=True),
 "yk_amt":     MONEY("燄口-功德金"),
 "yk_donor":   dict(NAME, label="燄口-功德主", max_new=48),
 "yksx_chk":   CHK("燄口隨喜"),
 "yksx_amt":   MONEY("燄口隨喜-功德金"),
 "yksx_donor": dict(NAME, label="燄口隨喜-功德主", max_new=48),
 "gy_chk":     CHK("供養三寶"),
 "gy_amt":     MONEY("供養三寶-功德金"),
 "gy_donor":   dict(NAME, label="供養三寶-功德主", max_new=48),
 "dz_chk":     CHK("打齋"),
 "dz_amt":     MONEY("打齋-功德金"),
 "dz_donor":   dict(NAME, label="打齋-功德主", max_new=48),
 "hg_chk":     CHK("供花果"),
 "hg_amt":     MONEY("供花果-功德金"),
 "hg_donor":   dict(NAME, label="供花果-功德主", max_new=48),
 "dbd_chk":    CHK("大悲燈"),
 "dbd_amt":    MONEY("大悲燈-功德金"),
 "dbd_xz":     dict(NAME, label="大悲燈-消災", max_new=48),
 "dbd_wz":     dict(NAME, label="大悲燈-亡者", max_new=48),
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
 "donor_phone": NEVER("聯絡電話"),
 "donor_addr":  NEVER("通訊地址"),
 "donor_email": NEVER("E-mail"),
 "card_block":  NEVER("信用卡捐款授權書"),
 "service_member": dict(NAME, label="服務委員"),
 "service_phone":  NEVER("服務委員行動電話"),
 "receipt_no":     dict(type="serial", label="暫收條編號", max_new=24, serial_len=8, optional=True),
}
for k, lab in PAI_LABEL.items():
    FIELDS[f"pw_{k}"] = CHK(f"牌位-{lab}")
    FIELDS[f"pw_{k}_xz"] = CHK(f"牌位-{lab}-{'個人' if k == 'pingan' else ''}消災")
    FIELDS[f"pw_{k}_cd"] = CHK(f"牌位-{lab}-{'個人' if k == 'pingan' else ''}超度")
    FIELDS[f"pw_{k}_amt"] = MONEY(f"牌位-{lab}-功德金")
for i in range(1, 11):
    FIELDS[f"xz_name_{i}"] = dict(NAME, label=f"消災闔家姓名{i}", strip_prefix=f"{i}.")

def _norm(ref, px):
    _, ax0, ax1, ay0, ay1, _ = ref
    W, H = ax1 - ax0, ay1 - ay0
    x1, y1, x2, y2 = px
    return dict(u1=round((x1-ax0)/W, 6), v1=round((y1-ay0)/H, 6),
                u2=round((x2-ax0)/W, 6), v2=round((y2-ay0)/H, 6))

def build(ref, overrides, version, note, above_lines):
    path, ax0, ax1, ay0, ay1, lines = ref
    rois = {}
    for k in PX_B:
        geom = _norm(ref, overrides[k]) if k in overrides else _norm(REF_B, PX_B[k])
        rois[k] = dict(geom, **FIELDS[k])
    return dict(
        name="靈鷲山-大悲懺暨瑜伽燄口法會認捐表(2026水陸第三場先修法會)", version=version,
        note=note + " 座標系: u=(x-表左)/表寬, v=(y-表上緣)/(緣金總額列下緣-表上緣)",
        anchor=dict(aspect=round((ay1-ay0)/(ax1-ax0), 6),
                    row_v=[round((y-ay0)/(ay1-ay0), 6) for y in lines],
                    above_lines=above_lines, min_rows=MIN_ROWS, snap_tol=SNAP_TOL,
                    outer_alts=True),
        ref_image=os.path.basename(path), rois=rois)

def main():
    assert set(PX_B) == set(FIELDS), set(PX_B) ^ set(FIELDS)
    assert set(PX_A) <= set(PX_B)
    tpls = {
        "xianxiu_b_v1": build(REF_B, {}, "b_v1", "B 版：綠色橫幅表頭、平安功德主列為「個人超度／個人消災」。", [1, 9]),
        "xianxiu_a_v1": build(REF_A, PX_A, "a_v1", "A 版：白底表頭、平安功德主列為「消災／超度」。", [0, 0]),
    }
    os.makedirs("template", exist_ok=True)
    for name, t in tpls.items():
        json.dump(t, open(f"template/{name}.json", "w"), ensure_ascii=False, indent=1)
        print(f"模板已產生: template/{name}.json  欄位數={len(t['rois'])}  aspect={t['anchor']['aspect']}  列線={len(t['anchor']['row_v'])}")

if __name__ == "__main__":
    main()
