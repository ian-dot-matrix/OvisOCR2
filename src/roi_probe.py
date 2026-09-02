import cv2, numpy as np
ref = cv2.imread('待識別資料/截圖 2026-09-02 晚上8.57.16.png')
R = {
 'date_year'  : (170,  95, 275,180),
 'date_month' : (285,  95, 378,180),
 'date_day'   : (385,  95, 492,180),
 'form_no'    : (360, 190, 640,262),
 'chk_16'     : (893, 285, 942,338),
 'other_txt'  : (700, 345, 1240,410),
 'yankou'     : (352, 428, 470,502),
 'waitan'     : (700, 428, 1430,502),
 'amt_wan'    : (545, 518, 890,612),
 'amt_qian'   : (945, 518, 1178,612),
 'amt_bai'    : (1230,518, 1448,612),
 'amt_shi'    : (1495,518, 1758,612),
 'amt_yuan'   : (1808,518, 1978,612),
}
os_=[]
for k,(x1,y1,x2,y2) in R.items():
    c = ref[y1:y2, x1:x2]
    lab = np.full((28, c.shape[1], 3), 240, np.uint8)
    cv2.putText(lab, k, (3,21), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0,0,180), 2)
    os_.append(np.vstack([lab, c]))
W = max(o.shape[1] for o in os_)
rows=[np.hstack([o, np.full((o.shape[0], W-o.shape[1],3),255,np.uint8)]) for o in os_]
sheet = np.vstack([np.vstack([r, np.full((5,W,3),120,np.uint8)]) for r in rows])
cv2.imwrite('out/_roi_sheet.png', sheet); print(sheet.shape)
