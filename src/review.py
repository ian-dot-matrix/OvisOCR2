# -*- coding: utf-8 -*-
"""產生人工覆核頁：每個欄位並列「裁切影像 / 辨識值 / 狀態 / 信心」，
   需覆核者置頂。模板系統的產出必須可被人眼在數秒內驗證。"""
import json, os, html, base64

STAT = {'ok':('通過','#1a7f37'), 'reconciled':('跨區調解','#0969da'), 'empty':('空白','#6e7781'),
        'out_of_frame':('未入鏡','#9a6700'), 'cross_check_tie':('兩區僵持','#cf222e'),
        'cross_check_fail':('交叉校驗不符','#cf222e'), 'constraint_fail':('違反欄位約束','#cf222e'),
        'unparsed':('無法解析','#cf222e'), 'len_mismatch':('長度不符','#cf222e'),
        'partial_len_mismatch':('部分長度不符','#9a6700'), 'suspicious_length':('長度可疑','#9a6700'),
        'checksum_fail':('檢查碼錯','#cf222e'), 'out_of_range':('超出值域','#cf222e')}

def b64(p):
    if not p or not os.path.exists(p): return ''
    return 'data:image/png;base64,' + base64.b64encode(open(p,'rb').read()).decode()

def build(results, outdir='out'):
    P=['<meta charset="utf-8"><title>內壇樂捐表 覆核</title><style>',
       'body{font:14px/1.6 -apple-system,"PingFang TC",sans-serif;margin:0;padding:24px;background:#f6f8fa;color:#1f2328}',
       'h1{font-size:20px;margin:0 0 4px}.sub{color:#656d76;margin-bottom:22px}',
       '.card{background:#fff;border:1px solid #d1d9e0;border-radius:10px;padding:18px;margin-bottom:20px}',
       '.hd{display:flex;gap:14px;align-items:baseline;flex-wrap:wrap;border-bottom:1px solid #eaeef2;padding-bottom:10px;margin-bottom:12px}',
       '.hd b{font-size:16px}.pill{padding:2px 9px;border-radius:20px;font-size:12px;font-weight:600}',
       '.sum{display:flex;gap:26px;flex-wrap:wrap;margin-bottom:14px;font-size:15px}',
       '.sum div span{color:#656d76;font-size:12px;display:block}',
       'table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #eaeef2;padding:7px 8px;text-align:left;vertical-align:middle}',
       'th{font-size:12px;color:#656d76;font-weight:600}img{max-height:52px;background:#fff;border:1px solid #eaeef2;border-radius:4px}',
       '.v{font-size:16px;font-weight:600}.warn{background:#fff8f0}',
       '.fl{background:#fff8c5;border-left:3px solid #d4a72c;padding:9px 12px;margin:5px 0;border-radius:0 6px 6px 0;font-size:13px}',
       '</style>']
    P.append('<h1>靈鷲山水陸空大法會 — 內壇樂捐表 辨識覆核</h1>')
    P.append('<div class="sub">模板鎖定辨識（僅此表種）· OvisOCR2 0.9B 地端 / Apple Silicon MPS'
             ' · 標紅欄位請以原件為準</div>')
    for r in results:
        need = r.get('needs_review')
        P.append('<div class="card">')
        P.append(f'<div class="hd"><b>{html.escape(r["file"])}</b>'
                 f'<span class="pill" style="background:{"#ffebe9" if need else "#dafbe1"};'
                 f'color:{"#cf222e" if need else "#1a7f37"}">'
                 f'{"需人工覆核" if need else "全部通過"}</span>'
                 f'<span style="color:#656d76;font-size:12px">{r.get("elapsed_s")}s</span></div>')
        if r['status'] == 'REJECTED':
            P.append(f'<div class="fl">拒收：{html.escape(r.get("reason",""))}</div></div>'); continue
        am, dt = r.get('amount',{}), r.get('date',{})
        P.append('<div class="sum">'
                 f'<div><span>日期</span>{dt.get("roc") or "—"}</div>'
                 f'<div><span>金額</span>{"NT$ {:,}".format(am["total"]) if am.get("total") is not None else "—"}</div>'
                 f'<div><span>內壇</span>{"、".join(r.get("neitan_selected") or ["—"])}</div>'
                 f'<div><span>編號</span>{"、".join(r.get("serials") or ["—"])}</div></div>')
        for f in r.get('flags', []): P.append(f'<div class="fl">⚑ {html.escape(f)}</div>')
        P.append('<table><tr><th style="width:26%">欄位</th><th style="width:34%">影像</th>'
                 '<th style="width:22%">辨識值</th><th>狀態 / 信心</th></tr>')
        items = sorted(r['fields'].items(),
                       key=lambda kv: (kv[1]['status'] in ('ok','empty'), list(r['fields']).index(kv[0])))
        for k, v in items:
            lbl, col = STAT.get(v['status'], (v['status'], '#656d76'))
            bad = v['status'] not in ('ok','empty','reconciled')
            val = v.get('value')
            val = '（空白）' if val is None or val == [] else (
                  '☑ 已勾選' if val is True else '☐ 未勾選' if val is False else
                  '、'.join(map(str,val)) if isinstance(val,list) else str(val))
            src = b64(os.path.join(outdir, v['crop'])) if v.get('crop') else ''
            cell = f'<img src="{src}">' if src else ''
            P.append(f'<tr class="{"warn" if bad else ""}"><td>{html.escape(v["label"])}'
                     f'<div style="color:#8c959f;font-size:11px">{k}</div></td>'
                     f'<td>{cell}</td>'
                     f'<td class="v">{html.escape(val)}</td>'
                     f'<td><span style="color:{col};font-weight:600">{lbl}</span>'
                     f'<div style="color:#8c959f;font-size:12px">信心 {v.get("confidence","—")}</div></td></tr>')
        P.append('</table></div>')
    out = os.path.join(outdir, 'review.html')
    open(out,'w').write('\n'.join(P))
    return out

if __name__ == '__main__':
    print(build(json.load(open('out/result.json'))))
