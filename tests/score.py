# -*- coding: utf-8 -*-
"""比對辨識結果與人工地面真值。
   關鍵指標不是總正確率，而是【靜默錯誤】——答錯又沒被旗標攔下的數量。
   靜默錯誤 > 0 時以非零碼結束，可直接掛 CI。"""
import json, sys

CLEAN = ('ok', 'empty', 'reconciled')      # 系統自認可信的狀態

def check(want, got, status):
    if want == '__OUT_OF_FRAME__': return status == 'out_of_frame'
    if want is None: return got in (None, [], 0) and status in ('empty', 'out_of_frame')
    return got == want

def main():
    gt = json.load(open('tests/gt.json'))
    res = {r['file']: r for r in json.load(open('out/result.json'))}
    total, correct, flagged, silent, rows = 0, 0, 0, 0, []

    for fn, g in gt.items():
        if fn.startswith('_'): continue
        r = res.get(fn)
        if not r:
            print(f'缺少辨識結果: {fn}'); silent += 1; continue
        for k, want in g['fields'].items():
            f = r['fields'].get(k, {})
            got, st = f.get('value'), f.get('status')
            total += 1
            if check(want, got, st):
                correct += 1; continue
            if st in CLEAN: silent += 1; tag = '★靜默錯誤'
            else:           flagged += 1; tag = '已標記待覆核'
            rows.append((fn[-10:], k, want, got, st, tag))
        for key, lbl in (('date', '日期'), ('amount', '金額')):
            want = g[key]; got = r[key]['roc'] if key == 'date' else r[key]['total']
            total += 1
            if got == want: correct += 1
            else:
                silent += 1; rows.append((fn[-10:], lbl, want, got, '-', '★靜默錯誤'))

    print(f'\n欄位總數 {total}   正確 {correct}   正確率 {correct/total*100:.1f}%')
    print(f'錯誤 {total-correct}   已標記待覆核 {flagged}   靜默錯誤 {silent}')
    if rows:
        print('\n  檔案        欄位          真值 → 辨識 [狀態]')
        for a, b, c, d, e, t in rows:
            print(f'  {a} {b:11s} {c!r} → {d!r} [{e}] {t}')

    k3 = '截圖 2026-09-02 晚上8.57.16.png'
    exp = set(gt[k3]['serials_expected']); got = set(res[k3]['serials'])
    print(f'\n表頭散落加註編號涵蓋 {len(exp & got)}/{len(exp)}  未擷取={sorted(exp - got)}')
    return 1 if silent else 0

if __name__ == '__main__':
    sys.exit(main())
