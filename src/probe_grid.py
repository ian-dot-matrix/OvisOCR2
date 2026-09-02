import cv2, numpy as np, sys, glob, os, json

def grid(path):
    img = cv2.imread(path)
    h, w = img.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = cv2.adaptiveThreshold(g,255,cv2.ADAPTIVE_THRESH_MEAN_C,cv2.THRESH_BINARY_INV,25,15)
    # horizontal lines: long horizontal structuring element
    hk = cv2.getStructuringElement(cv2.MORPH_RECT,(max(30,w//25),1))
    vk = cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(15,h//18)))
    H = cv2.morphologyEx(bw, cv2.MORPH_OPEN, hk)
    V = cv2.morphologyEx(bw, cv2.MORPH_OPEN, vk)
    # collapse to 1-D profiles
    hp = (H>0).sum(axis=1); vp = (V>0).sum(axis=0)
    def peaks(prof, thr_frac, span):
        thr = prof.max()*thr_frac
        idx = np.where(prof>thr)[0]
        out=[]; 
        if len(idx)==0: return out
        start=idx[0]; prev=idx[0]
        for i in idx[1:]:
            if i-prev>span:
                out.append(int((start+prev)//2)); start=i
            prev=i
        out.append(int((start+prev)//2))
        return out
    return dict(file=os.path.basename(path), w=w, h=h,
                hlines=peaks(hp,0.45,8), vlines=peaks(vp,0.45,8))

for p in sorted(glob.glob('待識別資料/*.png')):
    r = grid(p)
    print(json.dumps(r, ensure_ascii=False))
