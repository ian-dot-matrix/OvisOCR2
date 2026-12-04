# -*- coding: utf-8 -*-
"""Google OCR A/B 試跑：Vision / Document AI 與既有批次（通常是 Gemini）並排，以該批次的覆核確認值為正解。
   走與網頁端相同的「對位 → 遮蔽身分證字號 → 外送裁切」流程。

   輸出到 data/google_ab/<時間>/（data/ 已 gitignore —— 內含真實姓名、金額，只留本機、用完刪除）：
     report.html   每頁每欄：裁切圖、正解、各引擎值、狀態／信心，錯誤標紅，可只看錯誤
     run.json      每欄位的值、狀態、信心、延遲（不含 Google 原始回應）
     pages/<頁>/   外送影像、欄位框＋各引擎字框疊圖（只畫框不畫字）、欄位裁切
   終端機只印彙總，不印任何辨識值。

   用法（從專案根目錄；PDF 第 N 頁 ↔ 批次 rNNNN 記錄 pNN.jpeg）：
     PYTHONPATH=src python tests/google_ab.py \\
       --set 待識別資料/短期-先修三21.pdf:20260929-164307-dc16:17,20 \\
       --set 待識別資料/短期-清明懷恩21.pdf:20261012-115808-e52d:1
   排除頁（冒號後第三段，0 起算）用來跳過對位可疑、遮蔽不可信的頁面 —— 這些頁不會外送。

   覆核值更新後重新計分（不重新呼叫 Google；只納入 --set 列出的 PDF）：
     PYTHONPATH=src python tests/google_ab.py --rescore data/google_ab/<時間> \
       --set 待識別資料/短期-先修三21.pdf:20260929-164307-dc16:17,20 --tag 先修三"""
import argparse, html, json, sys, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import cv2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'src'))
from app.config import Settings, DATA                                       # noqa: E402
from app import imaging, formtpl, scoring as SC                             # noqa: E402
from app.engines.google_engine import VisionEngine, DocAIEngine, GoogleError, field_boxes   # noqa: E402
from app.engines.cloud_engine import build_fields                           # noqa: E402
from align import crop as roi_crop                                          # noqa: E402

ENGINE_COLORS = {'vision': (255, 120, 0), 'docai': (200, 0, 200)}           # BGR：藍、紫


def lev(a, b):
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1): prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1]


def load_pages(sets, templates, out):
    pages = []
    for spec in sets:
        pdf, jid, *rest = spec.split(':')
        skip = {int(x) for x in (rest[0].split(',') if rest and rest[0] else [])}
        p = Path(pdf) if Path(pdf).exists() else ROOT / 'src' / pdf
        for i, (_, img) in enumerate(imaging.decode_upload(p.name, p.read_bytes())):
            if i in skip: continue
            rf = DATA / 'jobs' / jid / f'r{i + 1:04d}' / 'result.json'
            if not rf.exists(): continue
            rec = json.loads(rf.read_text('utf-8'))
            gt = SC.gt_from_review(rec) if rec.get('file') == f'p{i + 1:02d}.jpeg' else None
            if not gt: continue
            tpl, mapper, diag, al = imaging.align_any(img, templates)
            if tpl.id != rec.get('template_id'):
                print(f'  跳過 {p.stem}#{i}：對到 {tpl.id}，與批次記錄 {rec.get("template_id")} 不符'); continue
            masked, _ = imaging.mask_regions(al, mapper, tpl, tpl.never_keys)
            ck = tpl.cloud_keys('standard')
            keys = [k for k in ck if tpl.rois[k]['type'] != 'checkbox']
            payload, off = imaging.payload_crop(masked, mapper, tpl, ck)
            pid = f'{p.stem}#{i}'; pdir = out / 'pages' / f'{p.stem}_{i:02d}'
            (pdir / 'crops').mkdir(parents=True, exist_ok=True)
            crops = {}
            for k in keys:
                c, cov = roi_crop(masked, mapper, tpl.rois[k]); crops[k] = (c, cov)
                if c is not None: cv2.imwrite(str(pdir / 'crops' / f'{k}.png'), c)
            cv2.imwrite(str(pdir / 'payload.png'), payload)
            pages.append(dict(id=pid, dir=pdir, tpl=tpl, mapper=mapper, payload=payload, off=off, keys=keys,
                              crops=crops, gt=gt, base=rec['fields'], base_engine=rec.get('engine_detail', {}).get('name')))
    return pages


def run_engine(eng, pages, workers):
    def one(pg):
        try:
            ps = eng.recognize(pg['payload'], pg['off'], pg['mapper'], pg['tpl'], pg['keys'])
        except GoogleError as e:
            return dict(error=f'{e.kind}: {e}')
        p0 = ps[0]
        return dict(fields=build_fields(ps, pg['tpl'], pg['keys'], pg['crops']), latency_s=p0['latency_s'],
                    n_symbols=p0['n_symbols'], unassigned=p0['unassigned'], quality=p0.get('quality'), _boxes=p0['boxes'])
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, pages))


def overlay(pg, results):
    img = imaging.limit_width(pg['payload']).copy()
    scale = img.shape[1] / pg['payload'].shape[1]
    for k, (a, b, c, d) in field_boxes(pg['tpl'], pg['keys'], pg['mapper'], pg['off'], scale).items():
        cv2.rectangle(img, (int(a), int(b)), (int(c), int(d)), (0, 160, 0), 2)
        cv2.putText(img, k, (int(a) + 2, int(b) + 12), 0, 0.4, (0, 120, 0), 1)
    for name, r in results.items():
        for (a, b, c, d) in r.get('_boxes') or []:
            cv2.rectangle(img, (int(a), int(b)), (int(c), int(d)), ENGINE_COLORS[name], 1)
    cv2.imwrite(str(pg['dir'] / 'overlay.png'), img)


def show(v):
    if v is None: return ''
    if isinstance(v, (list, tuple)): return ' '.join(map(str, v))
    return str(v)


def job_of(sets):
    """--set 規格 → {PDF 檔名主幹: (批次ID, 排除頁)}"""
    out = {}
    for spec in sets:
        pdf, jid, *rest = spec.split(':')
        out[Path(pdf).stem] = (jid, {int(x) for x in (rest[0].split(',') if rest and rest[0] else [])})
    return out


def load_truth(jid, i):
    """批次 rNNNN 的覆核確認值（含異常標記）與原引擎欄位。沒有確認值回傳 None。"""
    rf = DATA / 'jobs' / jid / f'r{i + 1:04d}' / 'result.json'
    if not rf.exists(): return None
    rec = json.loads(rf.read_text('utf-8'))
    gt = SC.gt_from_review(rec) if rec.get('file') == f'p{i + 1:02d}.jpeg' else None
    return (rec, gt) if gt else None


def score(out, entries, names, base_name, tag=''):
    """entries: [dict(id, rel, tpl, keys, gt, base, per{引擎: {fields, latency_s, …}}, has_crop{key})]。
       計分、寫 run*.json 與 report*.html，回傳彙總。"""
    cols = ['base'] + names
    stats = {c: defaultdict(float) for c in cols}
    by_tag = {c: defaultdict(lambda: defaultdict(float)) for c in cols}
    run_pages, html_pages = [], []
    for en in entries:
        rows, rec_fields = [], {}
        tags = en['gt'].get('tags') or {}
        for k in en['keys']:
            roi = en['tpl'].rois[k]; t = roi['type']
            has_truth = k in en['gt']['fields'] and en['gt']['fields'][k] != SC.ILL   # 確認為空白也是正解
            want = en['gt']['fields'].get(k)
            cells = {}
            for c in cols:
                f = en['base'].get(k) if c == 'base' else (en['per'][c].get('fields') or {}).get(k)
                if f is None: cells[c] = None; continue
                conf = 1.0 if f.get('confidence') is None else f['confidence']
                clean = f.get('status') in SC.CLEAN and conf >= 1.0
                good = SC.equal(want, f.get('value'), t, f.get('status')) if has_truth else None
                cells[c] = dict(value=show(f.get('value')), status=f.get('status'), confidence=f.get('confidence'),
                                good=good, silent=(good is False and clean))
                if good is None: continue
                for s in [stats[c]] + [by_tag[c][g] for g in (tags.get(k) or [SC.CLEAN_TAG])]:
                    s['n'] += 1; s['ok'] += good; s['silent'] += cells[c]['silent']
                if t == 'person':
                    w = SC.norm(want, t) or ''
                    if w: stats[c]['cer_e'] += lev(w, SC.norm(f.get('value'), t) or ''); stats[c]['cer_n'] += len(w)
            rec_fields[k] = dict(label=roi['label'], type=t, truth=show(want), tags=tags.get(k, []), **cells)
            rows.append((k, roi['label'], t, want, tags.get(k, []), cells))
        run_pages.append(dict(page=en['id'], template=en['tpl'].id, fields=rec_fields,
                              engines={n: {kk: vv for kk, vv in en['per'][n].items() if kk not in ('fields', '_boxes')} for n in names}))
        html_pages.append((en, rows))

    pct = lambda a, b: round(100 * a / b, 1) if b else None
    summary = {}
    for c in cols:
        s = stats[c]; ov = by_tag[c].get('overflow', {})
        summary[c] = dict(n=int(s['n']), accuracy=pct(s['ok'], s['n']), silent_rate=pct(s['silent'], s['n']),
                          name_cer=pct(s['cer_e'], s['cer_n']),
                          accuracy_excl_overflow=pct(s['ok'] - ov.get('ok', 0), s['n'] - ov.get('n', 0)),
                          per_tag={g: dict(n=int(v['n']), accuracy=pct(v['ok'], v['n']), silent_rate=pct(v['silent'], v['n']))
                                   for g, v in sorted(by_tag[c].items())})
    suffix = f'-{tag}' if tag else ''
    (out / f'run{suffix}.json').write_text(json.dumps(dict(summary=summary, base_engine=base_name, pages=run_pages),
                                                      ensure_ascii=False, indent=1), 'utf-8')
    write_html(out / f'report{suffix}.html', html_pages, cols, names, summary, base_name)
    label = lambda c: base_name if c == 'base' else c
    print('\n欄位數／正確率／排除超出格線／靜默錯誤率／姓名 CER')
    for c in cols:
        s = summary[c]
        print(f'  {label(c):<26}{s["n"]:>6}{s["accuracy"]:>8}%{s["accuracy_excl_overflow"]:>8}%{s["silent_rate"]:>8}%  {s["name_cer"]}%')
    groups = sorted({g for c in cols for g in summary[c]['per_tag']}, key=lambda g: (g != SC.CLEAN_TAG, g))
    print('\n依異常標記（欄位數 正確率／靜默錯誤率）')
    for g in groups:
        print(f'  {SC.TAGS.get(g, "正常填寫"):<8}' + ''.join(
            f'  {label(c)[:14]:<14} {summary[c]["per_tag"].get(g, {}).get("n", 0):>4} '
            f'{summary[c]["per_tag"].get(g, {}).get("accuracy")}%/{summary[c]["per_tag"].get(g, {}).get("silent_rate")}%' for c in cols))
    print(f'\n報告：{out / f"report{suffix}.html"}')
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--set', action='append', required=True, help='PDF:批次ID[:排除頁,...]')
    ap.add_argument('--engines', default='vision,docai')
    ap.add_argument('--docai-workers', type=int, default=1, help='Document AI 每分鐘配額低，預設逐張')
    ap.add_argument('--rescore', metavar='RUN_DIR', help='不重新呼叫 Google：沿用該次 run.json 的引擎結果，'
                    '以批次目前的覆核值重新計分；只納入 --set 列出的 PDF。報告寫在 RUN_DIR/report-<tag>.html')
    ap.add_argument('--tag', default='', help='重新計分報告的檔名標籤（預設 rescore-<時間>）')
    a = ap.parse_args()
    if a.rescore: return rescore(Path(a.rescore), a)

    out = DATA / 'google_ab' / time.strftime('%Y%m%d-%H%M%S'); out.mkdir(parents=True)
    S = Settings(profile='cloud')
    pages = load_pages(a.set, formtpl.load_all(), out)
    print(f'有覆核正解的頁數：{len(pages)}  輸出：{out}')
    engines = {'vision': (VisionEngine(S), 4), 'docai': (DocAIEngine(S), a.docai_workers)}
    names = [n for n in a.engines.split(',') if n in engines]
    res = {}
    for n in names:
        t0 = time.time(); res[n] = run_engine(engines[n][0], pages, engines[n][1])
        print(f'  {n}: {round(time.time() - t0)}s，失敗 {sum("error" in r for r in res[n])} 頁')
    entries = []
    for idx, pg in enumerate(pages):
        per = {n: res[n][idx] for n in names}
        overlay(pg, per)
        entries.append(dict(id=pg['id'], rel=pg['dir'].relative_to(out).as_posix(), tpl=pg['tpl'], keys=pg['keys'],
                            gt=pg['gt'], base=pg['base'], per=per, has_crop={k: pg['crops'][k][0] is not None for k in pg['keys']}))
    score(out, entries, names, pages[0]['base_engine'] if pages else 'base')


def rescore(run_dir, a):
    run = json.loads((run_dir / 'run.json').read_text('utf-8'))
    tpls = {t.id: t for t in formtpl.load_all()}
    jobs = job_of(a.set)
    names = [n for n in a.engines.split(',') if run['pages'] and n in run['pages'][0]['engines']]
    entries, base_name = [], run.get('base_engine', 'base')
    for p in run['pages']:
        stem, i = p['page'].rsplit('#', 1); i = int(i)
        if stem not in jobs or i in jobs[stem][1]: continue
        got = load_truth(jobs[stem][0], i)
        if not got: print(f'  跳過 {p["page"]}：批次中沒有確認的覆核值'); continue
        rec, gt = got
        keys = list(p['fields'])
        per = {n: dict(p['engines'].get(n) or {},
                       fields={k: dict(value=(p['fields'][k].get(n) or {}).get('value') or None,
                                       status=(p['fields'][k].get(n) or {}).get('status'),
                                       confidence=(p['fields'][k].get(n) or {}).get('confidence'))
                               for k in keys if p['fields'][k].get(n)}) for n in names}
        rel = f'pages/{stem}_{i:02d}'
        entries.append(dict(id=p['page'], rel=rel, tpl=tpls[p['template']], keys=keys, gt=gt, base=rec['fields'], per=per,
                            has_crop={k: (run_dir / rel / 'crops' / f'{k}.png').exists() for k in keys}))
        base_name = rec.get('engine_detail', {}).get('name') or base_name
    print(f'重新計分：{run_dir.name}，{len(entries)} 頁（不重新呼叫 Google）')
    score(run_dir, entries, names, base_name, a.tag or f'rescore-{time.strftime("%Y%m%d-%H%M%S")}')


CSS = '''body{font:14px -apple-system,"PingFang TC",sans-serif;margin:16px;color:#222}
table{border-collapse:collapse;margin:8px 0 28px}td,th{border:1px solid #ddd;padding:4px 6px;vertical-align:middle}
th{background:#f4f4f4;position:sticky;top:0}td img.crop{max-height:48px;max-width:260px}
.bad{background:#fde2e2}.silent{background:#f8b4b4;font-weight:600}.good{background:#e6f6e6}
.meta{color:#888;font-size:11px}h2{margin-top:36px;border-top:2px solid #333;padding-top:8px}
.tag{display:inline-block;font-size:11px;background:#fff3cd;border:1px solid #e6c860;border-radius:3px;padding:0 4px;margin:2px 2px 0 0}
.onlybad tr.okrow{display:none}details img{max-width:100%}.legend span{padding:2px 8px;margin-right:6px}'''


def write_html(path, html_pages, cols, names, summary, base_name):
    e = html.escape
    label = {c: (f'原批次（{base_name}）' if c == 'base' else c) for c in cols}
    h = [f'<!doctype html><meta charset=utf-8><title>Google OCR A/B</title><style>{CSS}</style>',
         '<h1>Google OCR A/B 試跑</h1><p>⚠ 含真實個資，只限本機檢視；測試結束後刪除此資料夾。</p>',
         '<p class=legend><span class=good>正確</span><span class=bad>錯誤（已標記待確認）</span>'
         '<span class=silent>靜默錯誤（錯了卻沒標記）</span><span class=tag>覆核異常標記</span>'
         '　疊圖：綠＝欄位框，藍＝Vision 字框，紫＝Document AI 字框</p>',
         '<label><input type=checkbox onchange="document.body.classList.toggle(\'onlybad\',this.checked)"> 只看有錯的欄位</label>',
         '<table><tr><th>引擎</th><th>欄位數</th><th>正確率</th><th>排除超出格線</th><th>靜默錯誤率</th><th>姓名 CER</th></tr>']
    for c in cols:
        s = summary[c]
        h.append(f'<tr><td>{e(label[c])}</td><td>{s["n"]}</td><td>{s["accuracy"]}%</td><td>{s["accuracy_excl_overflow"]}%</td>'
                 f'<td>{s["silent_rate"]}%</td><td>{s["name_cer"]}%</td></tr>')
    h.append('</table>')
    groups = sorted({g for c in cols for g in summary[c]['per_tag']}, key=lambda g: (g != SC.CLEAN_TAG, g))
    h.append('<table><tr><th>異常標記</th>' + ''.join(f'<th>{e(label[c])}<div class=meta>欄位數　正確率／靜默錯誤率</div></th>' for c in cols) + '</tr>')
    for g in groups:
        tds = ''.join(f'<td>{pt.get("n", 0)}　{pt.get("accuracy")}%／{pt.get("silent_rate")}%</td>'
                      for pt in (summary[c]['per_tag'].get(g, {}) for c in cols))
        h.append(f'<tr><td>{e(SC.TAGS.get(g, "正常填寫"))}</td>{tds}</tr>')
    h.append('</table>')
    for en, rows in html_pages:
        rel, per = en['rel'], en['per']
        meta = '　'.join(f'{n}: ' + (e(per[n]['error']) if 'error' in per[n] else
                         f'{per[n].get("latency_s")}s，字 {per[n].get("n_symbols")}（未落入欄位 {per[n].get("unassigned")}）') for n in names)
        h.append(f'<h2>{e(en["id"])} <span class=meta>{e(en["tpl"].id)}　{meta}</span></h2>'
                 f'<details><summary>外送影像疊圖</summary><img src="{rel}/overlay.png"></details>'
                 '<table><tr><th>欄位</th><th>裁切</th><th>正解</th>' + ''.join(f'<th>{e(label[c])}</th>' for c in cols) + '</tr>')
        for k, lab, t, want, tags, cells in rows:
            allok = all(cells[c] is None or cells[c]['good'] is not False for c in cols)
            tds = []
            for c in cols:
                v = cells[c]
                if v is None: tds.append('<td></td>'); continue
                cls = '' if v['good'] is None else ('good' if v['good'] else ('silent' if v['silent'] else 'bad'))
                tds.append(f'<td class={cls}>{e(v["value"])}<div class=meta>{e(str(v["status"]))} {v["confidence"] if v["confidence"] is not None else ""}</div></td>')
            img = f'<img class=crop src="{rel}/crops/{k}.png">' if en['has_crop'][k] else ''
            tag_html = ''.join(f'<span class=tag>{e(SC.TAGS.get(x, x))}</span>' for x in tags)
            h.append(f'<tr class="{"okrow" if allok else ""}"><td>{e(lab)}<div class=meta>{k} · {t}</div></td><td>{img}</td>'
                     f'<td>{e(show(want))}{tag_html}</td>{"".join(tds)}</tr>')
        h.append('</table>')
    path.write_text('\n'.join(h), 'utf-8')


if __name__ == '__main__':
    main()
