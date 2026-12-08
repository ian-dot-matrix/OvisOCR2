/* 模板編輯器（#/templates）：已登錄模板與樣本、草稿、建立草稿；草稿編輯器（#/templates/<草稿 id>）。
   後端見 app/tpledit.py。座標：參考影像像素（px）↔ 模板 u,v（以草稿 frame 換算）。
   本檔在 app.js 之前載入，只定義函式；$、api、esc、toast 等工具於呼叫時才取用。 */
'use strict';

const TE = {
  d: null, rois: {}, ident: [], sel: null, mode: 'fields', zoom: 0, dirty: false, hist: [], fut: [],
  snap: true, lines: true, cat: {}, lint: { err: [], warn: [] }, test: null, anchor: null, filter: '', busy: false,
  ai: null,       // 「AI 建議欄位」面板：{ stage: setup|running|result, engines, engine, ok, res, on: Set }
  naming: null,   // 「依標籤命名」面板：{ res, pick: {目前 key: 新 key}, on: Set, terms: {}, loading }
};
const TE_TYPES = { person: '人名', checkbox: '勾選框', money: '金額（阿拉伯數字）', cjk_num: '國字數字', digits: '數字', serial: '流水號', freetext: '自由文字', roc_id: '身分證字號' };
const TE_CHECK = { own: '自己的樣本未對上', steal: '誤收其他模板的樣本', stolen: '被其他模板誤收' };
const TE_EVENT_TYPES = ['水陸空大法會', '先修法會', '清明懷恩法會', '梁皇寶懺', '大悲懺', '瑜伽燄口'];

async function viewTemplates(did) { return did ? viewTplEditor(did) : viewTplList(); }

// ═════════════════════════ 模板清單 ═════════════════════════
async function viewTplList() {
  const v = $('#view');
  let drafts = [];
  try { [state.templates, drafts] = await Promise.all([api.get('/api/templates'), api.get('/api/tpl-drafts')]); }
  catch (e) { v.innerHTML = `<div class="notice red">${esc(e.message)}</div>`; return; }
  const tpls = state.templates;
  const evTypes = [...new Set(tpls.map(t => t.event?.type).filter(Boolean).concat(TE_EVENT_TYPES))];
  const evSessions = [...new Set(tpls.map(t => t.event?.session).filter(Boolean))];
  const live = tpls.filter(t => t.status === 'active'), old = tpls.filter(t => t.status === 'retired'), gone = tpls.filter(t => t.status === 'deleted');
  const tplRow = t => t.status === 'deleted' ? `<tr data-t="${esc(t.id)}" class="muted">
      <td><b class="mono">${esc(t.id)}</b><div class="tiny">${esc(t.name)}</div></td>
      <td>${esc(t.version)}</td><td class="small">${esc(t.event_label || '—')}</td>
      <td><span class="pill muted">已刪除</span><div class="tiny">${fmtTime(t.deleted_at)}</div></td><td></td>
      <td><button class="btn sm" data-act="samples">樣本 ${t.samples}</button></td>
      <td class="right nowrap"><button class="btn sm" data-act="restore" title="回到刪除前的狀態">復原</button>
        <button class="btn sm danger" data-act="purge" title="連同參考影像、樣本一起刪除；有紀錄用過的模板不能永久刪除">永久刪除</button></td></tr>
      <tr class="te-samples-row" data-for="${esc(t.id)}" hidden><td colspan="7"></td></tr>` : `<tr data-t="${esc(t.id)}" class="${t.status === 'retired' ? 'muted' : ''}">
      <td class="te-name"><b class="mono">${esc(t.id)}</b><div class="tiny">${esc(t.name)} <button class="btn sm ghost" data-act="rename" title="修改顯示名稱（id 不變：舊紀錄靠 id 找模板）">✎</button></div></td>
      <td>${esc(t.version)}</td>
      <td class="te-ev">${t.event_key ? esc(t.event_label) : (t.status === 'retired' ? '<span class="tiny">—</span>' : '<span class="pill warn" title="批次選不到沒標法會的模板">未標</span>')}
        ${t.status === 'retired' ? '' : `<button class="btn sm ghost" data-act="event" title="修改法會標記：只影響哪個批次選得到它，不影響對位">✎</button>`}</td>
      <td>${t.status === 'retired' ? `<span class="pill muted">已停用</span>` : '<span class="pill ok">使用中</span>'}</td>
      <td>${t.identity?.length ? `<span class="pill ok">${t.identity.length} 區</span>` : '<span class="pill warn" title="沒有識別區：格線相同的別場法會表可能被誤收">無</span>'}</td>
      <td><button class="btn sm" data-act="samples">樣本 ${t.samples}</button></td>
      <td class="right nowrap">${t.status === 'retired' ? '' : `<button class="btn sm" data-act="supersede" title="建立此模板的新版（例：補上識別區）；發佈後舊版停用">建立新版</button>`}
        <button class="btn sm" data-act="copy" title="以此模板為起點建立新法會／新年度的模板">複製為新表</button>
        <button class="btn sm danger" data-act="delete" title="停止使用並排除於互撞測試；檔案保留給舊紀錄，可復原">刪除</button></td></tr>
      <tr class="te-samples-row" data-for="${esc(t.id)}" hidden><td colspan="7"></td></tr>`;
  v.innerHTML = `<h1>表單模板</h1>
  <div class="sub">一年 20 多場法會的表單格線幾乎相同，只靠格線會互相誤收。新表單一律：上傳樣本 → 複製最像的既有模板 → 調整欄位框與錨定列線 → 框選表頭<b>識別區</b> → 通過<b>互撞測試</b> → 發佈。已發佈的模板不再修改，要改就建立新版。</div>
  <div class="grid2">
    <div class="card"><h2>建立草稿</h2>
      <div class="settings-grid">
        <label>樣本頁</label><div><input type="file" id="nd-file" accept=".png,.jpg,.jpeg,.tif,.tiff,.pdf,.heic,.webp"><div class="tiny">最好用<b>空白表</b>。有填寫的話，起始模板的個資欄位會先遮蔽才存。</div></div>
        <label for="nd-page">PDF 第幾頁</label><input type="number" id="nd-page" min="1" value="1" style="width:100px">
        <label for="nd-base">起始模板</label><select id="nd-base"><option value="">（空白開始：需自行框所有欄位）</option>${tpls.filter(t => t.status !== 'deleted').map(t => `<option value="${esc(t.id)}">${esc(t.id)} — ${esc(t.name)}${t.status === 'retired' ? '（已停用）' : ''}</option>`).join('')}</select>
        <label>用途</label><div><label class="opt"><input type="radio" name="nd-mode" value="copy" checked> 新法會／新年度的表（複製後重新框識別區）</label>
          <label class="opt"><input type="radio" name="nd-mode" value="supersede"> 起始模板的新版（發佈後舊版停用）</label></div>
        <label for="nd-name">表單名稱</label><input type="text" id="nd-name" placeholder="例：靈鷲山-梁皇寶懺暨瑜伽燄口法會認捐表(2025水陸第三場先修法會)">
        <label>法會</label><div class="row" style="gap:6px"><input type="text" id="nd-ev-year" placeholder="年度" style="width:90px"><input type="text" id="nd-ev-type" list="nd-ev-types" placeholder="類型"><input type="text" id="nd-ev-session" list="nd-ev-sessions" placeholder="場次（選填）"></div>
      </div><datalist id="nd-ev-types">${evTypes.map(x => `<option value="${esc(x)}">`).join('')}</datalist><datalist id="nd-ev-sessions">${evSessions.map(x => `<option value="${esc(x)}">`).join('')}</datalist>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="nd-go">建立草稿並開始校準</button><span id="nd-msg" class="tiny"></span></div>
    </div>
    <div class="card"><h2>草稿</h2>${drafts.length ? `<table><tr><th>名稱</th><th>起始</th><th>測試</th><th>更新</th><th></th></tr>${drafts.map(d => `<tr>
        <td><a href="#/templates/${d.id}">${esc(d.name || '（未命名）')}</a><div class="tiny">${d.event?.type ? esc(`${d.event.year || ''} ${d.event.type} ${d.event.session || ''}`) : ''}</div></td>
        <td class="small">${esc(d.base || '—')}${d.supersedes ? ' <span class="pill info">新版</span>' : ''}</td>
        <td>${d.tested ? '<span class="pill ok">通過</span>' : '<span class="pill muted">未通過</span>'}</td>
        <td class="small">${fmtTime(d.updated_at)}</td>
        <td class="right"><button class="btn sm danger" data-del="${d.id}">刪除</button></td></tr>`).join('')}</table>` : '<div class="muted">沒有草稿。</div>'}</div>
  </div>
  <div class="card"><h2>已登錄模板</h2>
    <div class="tiny" style="margin-bottom:8px">樣本是互撞測試的依據：每個模板都要有幾張<b>實際填寫過</b>的表（含影印本、手機翻拍），否則測不出它會不會誤收別張表。樣本只存遮蔽個資後的版本。</div>
    <table><tr><th>模板</th><th>版本</th><th>法會</th><th>狀態</th><th>識別區</th><th>樣本</th><th></th></tr>${live.map(tplRow).join('')}
    ${old.length ? `<tr><td colspan="7" class="tiny" style="background:#fafbfc">已停用（保留給舊紀錄的覆核頁）</td></tr>${old.map(tplRow).join('')}` : ''}
    ${gone.length ? `<tr><td colspan="7" class="tiny" style="background:#fafbfc"><a href="javascript:void 0" id="te-show-del">${TE_SHOW_DELETED ? '▾' : '▸'} 已刪除 ${gone.length} 個</a>（不參與批次與互撞測試；保留給舊紀錄的覆核頁）</td></tr>${TE_SHOW_DELETED ? gone.map(tplRow).join('') : ''}` : ''}</table></div>`;
  if ($('#te-show-del')) $('#te-show-del').onclick = () => { TE_SHOW_DELETED = !TE_SHOW_DELETED; viewTplList(); };

  $('#nd-base').onchange = e => {
    const t = tpls.find(x => x.id === e.target.value); if (!t) return;
    if (!$('#nd-ev-type').value && t.event?.type) $('#nd-ev-type').value = t.event.type;
  };
  $('#nd-go').onclick = async () => {
    const f = $('#nd-file').files[0]; if (!f) return toast('請選擇樣本頁', 'err');
    const fd = new FormData(); fd.append('file', f); fd.append('page', $('#nd-page').value || 1);
    const base = $('#nd-base').value, sup = $('input[name=nd-mode]:checked').value === 'supersede';
    if (sup && !base) return toast('建立新版需要選起始模板', 'err');
    fd.append('base', base); fd.append('supersede', sup); fd.append('name', $('#nd-name').value);
    fd.append('event_year', $('#nd-ev-year').value); fd.append('event_type', $('#nd-ev-type').value); fd.append('event_session', $('#nd-ev-session').value);
    const b = $('#nd-go'); b.disabled = true; $('#nd-msg').innerHTML = '<span class="spin"></span>對位中…';
    try { const d = await api.form('/api/tpl-drafts', fd); nav('#/templates/' + d.id); }
    catch (e) { toast(e.message, 'err'); $('#nd-msg').textContent = ''; } finally { b.disabled = false; }
  };
  $$('[data-del]').forEach(b => b.onclick = async () => {
    if (!confirm('刪除這份草稿（含其樣本）？')) return;
    try { await api.del('/api/tpl-drafts/' + b.dataset.del); viewTplList(); } catch (e) { toast(e.message, 'err'); }
  });
  $$('tr[data-t] [data-act]').forEach(b => b.onclick = () => {
    const tid = b.closest('tr').dataset.t, act = b.dataset.act;
    if (act === 'samples') return toggleTplSamples(tid);
    if (act === 'event') return editTplEvent(b.closest('td'), tpls.find(x => x.id === tid));
    if (act === 'rename') return editTplName(b.closest('td'), tpls.find(x => x.id === tid));
    if (act === 'delete' || act === 'restore' || act === 'purge') return tplLifecycle(act, tpls.find(x => x.id === tid));
    $('#nd-base').value = tid; $$('input[name=nd-mode]').forEach(r => r.checked = r.value === act);
    const t = tpls.find(x => x.id === tid);
    if (act === 'supersede') { $('#nd-name').value = t.name; $('#nd-ev-type').value = t.event?.type || ''; $('#nd-ev-year').value = t.event?.year || ''; $('#nd-ev-session').value = t.event?.session || ''; }
    $('#nd-file').focus(); window.scrollTo({ top: 0, behavior: 'smooth' });
    toast(act === 'supersede' ? `建立 ${tid} 的新版：選一張樣本頁後按「建立草稿」` : `以 ${tid} 為起點：選新表的樣本頁、填名稱與法會後按「建立草稿」`);
  });
}

let TE_SHOW_DELETED = false;

// 刪除（軟刪除，可復原）／復原／永久刪除（server: tpledit.delete_template / restore_template / purge_template）
async function tplLifecycle(act, t) {
  const msg = {
    delete: `刪除模板 ${t.id}？\n\n・新批次選不到它，也不再參與自動判斷與互撞測試\n・檔案與樣本保留，舊紀錄的覆核頁照常可用，之後可復原` +
            (t.supersedes && t.status === 'active' ? `\n・它取代的舊版 ${t.supersedes} 會恢復使用中` : ''),
    restore: `復原模板 ${t.id}？` + (t.supersedes ? `\n（若它曾取代 ${t.supersedes}，該舊版會再次停用）` : ''),
    purge: `永久刪除 ${t.id}？模板檔、參考影像、樣本都會刪掉，無法復原。\n（有紀錄用過的模板不能永久刪除）`,
  }[act];
  if (!confirm(msg)) return;
  try {
    const r = act === 'restore' ? await api.post(`/api/templates/${t.id}/restore`, {})
            : await api.del(`/api/templates/${t.id}${act === 'purge' ? '?purge=true' : ''}`);
    toast({ delete: `已刪除 ${t.id}${r.reactivated ? `，${r.reactivated} 恢復使用中` : ''}`,
            restore: `已復原 ${t.id}${r.retired ? `，${r.retired} 已停用` : ''}`, purge: `已永久刪除 ${t.id}` }[act], 'ok');
    await refreshStatus(); viewTplList();
  } catch (e) { toast(e.message, 'err'); }
}

function editTplName(td, t) {
  td.innerHTML = `<b class="mono">${esc(t.id)}</b><div class="row" style="gap:4px;margin-top:4px">
    <input type="text" class="en-n" value="${esc(t.name)}" style="width:320px">
    <button class="btn sm primary en-ok">存</button><button class="btn sm en-no">取消</button></div>
    <div class="tiny">只改顯示名稱；模板 id 不變（舊紀錄、版本鏈、樣本庫都靠 id 找它）。</div>`;
  const save = async () => {
    try { await api.put(`/api/templates/${t.id}/name`, { name: $('.en-n', td).value }); toast(`已改名：${t.id}`, 'ok'); await refreshStatus(); viewTplList(); }
    catch (e) { toast(e.message, 'err'); }
  };
  $('.en-no', td).onclick = () => viewTplList();
  $('.en-ok', td).onclick = save;
  $('.en-n', td).onkeydown = e => { if (e.key === 'Enter') save(); else if (e.key === 'Escape') viewTplList(); };
  $('.en-n', td).select();
}

// 已發佈模板可原地改的只有法會標記與顯示名稱（server: tpledit.set_template_event / rename_template）
function editTplEvent(td, t) {
  const ev = t.event || {};
  td.innerHTML = `<div class="row" style="gap:4px;flex-wrap:wrap">
    <input type="text" class="ee-y" value="${esc(ev.year || '')}" placeholder="年度" style="width:64px">
    <input type="text" class="ee-t" value="${esc(ev.type || '')}" list="nd-ev-types" placeholder="類型" style="width:150px">
    <input type="text" class="ee-s" value="${esc(ev.session || '')}" list="nd-ev-sessions" placeholder="場次" style="width:80px">
    <button class="btn sm primary ee-ok">存</button><button class="btn sm ee-no">取消</button></div>
    <div class="tiny">場次寫「3」「第3場」都會存成「第三場」。同一場法會的模板要填得一樣，批次才會一起選到。</div>`;
  $('.ee-no', td).onclick = () => viewTplList();
  $('.ee-ok', td).onclick = async () => {
    try {
      const r = await api.put(`/api/templates/${t.id}/event`, { year: $('.ee-y', td).value, type: $('.ee-t', td).value, session: $('.ee-s', td).value });
      toast(`${t.id} → ${r.event_label}`, 'ok'); viewTplList();
    } catch (e) { toast(e.message, 'err'); }
  };
  $('.ee-y', td).focus();
}

async function toggleTplSamples(tid) {
  const row = $(`tr.te-samples-row[data-for="${CSS.escape(tid)}"]`); if (!row) return;
  if (!row.hidden) { row.hidden = true; return; }
  row.hidden = false; const cell = row.firstElementChild; cell.innerHTML = '<span class="spin"></span>';
  const render = async () => {
    const { samples } = await api.get(`/api/templates/${tid}/samples`);
    const url = n => `/api/templates/${tid}/samples/${n}`;
    cell.innerHTML = `<div class="te-thumbs">${samples.map(n => `<div class="te-thumb"><img src="${url(n)}" loading="lazy" data-n="${esc(n)}"><button class="x" data-rm="${esc(n)}" title="刪除樣本">×</button></div>`).join('') || '<span class="muted small">尚無樣本</span>'}</div>
      <div class="row center" style="margin-top:8px;gap:8px"><input type="file" multiple accept=".png,.jpg,.jpeg,.tif,.tiff,.pdf,.heic,.webp" class="te-up"><button class="btn sm blue te-upb">加入樣本</button><span class="tiny te-upmsg">每頁會先用此模板對位，對得上才遮蔽後存檔。</span></div>`;
    $$('img', cell).forEach(i => i.onclick = () => lightbox(i.src, `${tid} / ${i.dataset.n}`));
    $$('[data-rm]', cell).forEach(b => b.onclick = async () => { if (!confirm('刪除這張樣本？')) return; await api.del(url(b.dataset.rm)); render(); });
    $('.te-upb', cell).onclick = async () => {
      const fs = $('.te-up', cell).files; if (!fs.length) return;
      const fd = new FormData(); for (const f of fs) fd.append('files', f);
      $('.te-upmsg', cell).innerHTML = '<span class="spin"></span>對位、遮蔽中…';
      try {
        const r = await api.form(`/api/templates/${tid}/samples`, fd); const ok = r.results.filter(x => x.ok).length;
        toast(`加入 ${ok}／${r.results.length} 頁`, ok ? 'ok' : 'err'); await render();
        const bad = r.results.filter(x => !x.ok); if (bad.length) $('.te-upmsg', cell).innerHTML = bad.map(x => `<div>✗ ${esc(x.page)}：${esc(x.error)}</div>`).join('');
        state.templates = await api.get('/api/templates');
        const btn = $(`tr[data-t="${CSS.escape(tid)}"] [data-act=samples]`); if (btn) btn.textContent = '樣本 ' + (state.templates.find(t => t.id === tid)?.samples ?? '');
      } catch (e) { toast(e.message, 'err'); $('.te-upmsg', cell).textContent = ''; }
    };
  };
  try { await render(); } catch (e) { cell.innerHTML = `<span class="notice red">${esc(e.message)}</span>`; }
}

// ═════════════════════════ 草稿編輯器 ═════════════════════════
async function viewTplEditor(did) {
  const v = $('#view'); v.innerHTML = '<div class="loading">載入草稿…</div>';
  let d;
  try { [d, TE.cat] = await Promise.all([api.get('/api/tpl-drafts/' + did), api.get('/api/tpl-catalog')]); }
  catch (e) { v.innerHTML = `<div class="notice red">${esc(e.message)} <a href="#/templates">回模板清單</a></div>`; return; }
  Object.assign(TE, { sel: null, mode: 'fields', zoom: 0, dirty: false, hist: [], fut: [], test: null, filter: '', anchor: null, naming: null, ai: null });
  teLoad(d);
  v.className = 'te-page';
  v.innerHTML = `
  <div class="te-bar">
    <a href="#/templates" class="btn sm ghost">← 模板</a>
    <b id="te-title" class="te-title"></b><span id="te-dirty" class="pill warn" hidden>未儲存</span>
    <span id="te-self" class="te-self"></span>
    <span class="grow"></span>
    <div class="te-modes">${[['fields', '欄位'], ['anchor', '錨定列線'], ['identity', '識別區'], ['test', '樣本與測試']].map(([m, l]) => `<button class="chip" data-mode="${m}">${l}</button>`).join('')}</div>
    <span class="grow"></span>
    <button class="btn sm" id="te-undo" title="復原（⌘Z）">↶</button><button class="btn sm" id="te-redo" title="重做（⇧⌘Z）">↷</button>
    <button class="btn sm" id="te-zo">−</button><span id="te-zl" class="small nowrap" style="width:42px;text-align:center"></span><button class="btn sm" id="te-zi">＋</button><button class="btn sm" id="te-zf">適寬</button>
    <label class="opt small"><input type="checkbox" id="te-snap" ${TE.snap ? 'checked' : ''}> 吸附格線</label>
    <label class="opt small"><input type="checkbox" id="te-lines" ${TE.lines ? 'checked' : ''}> 顯示格線</label>
    <button class="btn sm primary" id="te-save" title="儲存（⌘S）">儲存</button>
  </div>
  <div class="te">
    <div class="panel"><div class="ph" id="te-lh"></div><div class="pb" id="te-left"></div></div>
    <div class="panel"><div class="pb te-viewport" id="te-vp"><div class="te-stage" id="te-stage"><img id="te-img" src="/api/tpl-drafts/${did}/image" draggable="false"><svg id="te-svg" preserveAspectRatio="none"></svg><div id="te-ov"></div></div></div></div>
    <div class="panel"><div class="pb" id="te-right"></div></div>
  </div>`;
  const img = $('#te-img');
  img.onload = () => { if (!TE.zoom) teFit(); else teApplyZoom(); };
  $$('.te-modes [data-mode]').forEach(b => b.onclick = () => teSetMode(b.dataset.mode));
  $('#te-save').onclick = () => teSave();
  $('#te-undo').onclick = teUndo; $('#te-redo').onclick = teRedo;
  $('#te-zi').onclick = () => teSetZoom(TE.zoom * 1.25); $('#te-zo').onclick = () => teSetZoom(TE.zoom / 1.25); $('#te-zf').onclick = teFit;
  $('#te-snap').onchange = e => TE.snap = e.target.checked;
  $('#te-lines').onchange = e => { TE.lines = e.target.checked; teRenderLines(); };
  teBindStage();
  document.onkeydown = teKeys;
  window.onbeforeunload = () => TE.dirty ? '尚未儲存' : undefined;
  window.onViewLeave = () => { document.onkeydown = null; window.onbeforeunload = null; if (TE.dirty) teSave(true); };
  teSetMode('fields');
  if (d.note) toast(d.note);
}

function teLoad(d) {
  TE.d = d;
  TE.rois = JSON.parse(JSON.stringify(d.template.rois || {}));
  TE.ident = JSON.parse(JSON.stringify(d.template.identity || []));
  if (d.lint_errors) TE.lint = { err: d.lint_errors, warn: d.warnings || [] };
  if (TE.sel && TE.sel.kind === 'roi' && !TE.rois[TE.sel.k]) TE.sel = null;
  if (TE.sel && TE.sel.kind === 'ident' && !TE.ident[TE.sel.i]) TE.sel = null;
}

// ── 座標 ──
const teFr = () => TE.d.frame;
const teTw = () => teFr().x1 - teFr().x0;
function teToPx(r) { const f = teFr(), tw = teTw(); return [f.x0 + r.u1 * tw, f.y0 + r.v1 * f.yunit, f.x0 + r.u2 * tw, f.y0 + r.v2 * f.yunit]; }
function teFromPx(b) { const f = teFr(), tw = teTw(); const r6 = x => Math.round(x * 1e6) / 1e6; return { u1: r6((b[0] - f.x0) / tw), v1: r6((b[1] - f.y0) / f.yunit), u2: r6((b[2] - f.x0) / tw), v2: r6((b[3] - f.y0) / f.yunit) }; }
function teEvPx(e) { const r = $('#te-stage').getBoundingClientRect(); return [(e.clientX - r.left) / TE.zoom, (e.clientY - r.top) / TE.zoom]; }

// ── 縮放 ──
function teFit() { const vp = $('#te-vp'); const [W] = TE.d.ref_size; teSetZoom((vp.clientWidth - 30) / W); }
function teSetZoom(z) { TE.zoom = Math.max(0.1, Math.min(4, z)); teApplyZoom(); }
function teApplyZoom() {
  const [W, H] = TE.d.ref_size, st = $('#te-stage'); if (!st) return;
  st.style.width = W * TE.zoom + 'px'; st.style.height = H * TE.zoom + 'px';
  $('#te-zl').textContent = Math.round(TE.zoom * 100) + '%';
  teRenderLines();
}

// ── 狀態列 ──
function teRenderBar() {
  const t = TE.d.template;
  $('#te-title').textContent = t.name || '（未命名草稿）';
  $('#te-dirty').hidden = !TE.dirty;
  const sc = TE.d.self_check || {};
  $('#te-self').innerHTML = sc.ok
    ? `<span class="pill ok" title="草稿模板能對上自己的參考影像">自我對位 ✓ ${sc.rows_matched}/${sc.rows} 列${sc.identity ? ' · 識別 ' + sc.identity.map(s => s.toFixed(2)).join('／') : ''}</span>`
    : `<span class="pill bad" title="${esc(sc.error || '')}">自我對位失敗</span>`;
  $('#te-undo').disabled = !TE.hist.length; $('#te-redo').disabled = !TE.fut.length;
  $$('.te-modes [data-mode]').forEach(b => b.classList.toggle('sel', b.dataset.mode === TE.mode));
}

function teSetMode(m) {
  TE.mode = m;
  if (m === 'anchor') teAnchorInit();
  if (m !== 'fields' && TE.sel?.kind === 'roi') TE.sel = null;
  if (m !== 'identity' && TE.sel?.kind === 'ident') TE.sel = null;
  $('#te-stage').dataset.mode = m;
  teRenderAll();
}
function teRenderAll() { teRenderBar(); teRenderLines(); teRenderOverlay(); teRenderLeft(); teRenderRight(); }

// ── 歷史 ──
function teSnapshot() { return JSON.stringify({ r: TE.rois, i: TE.ident }); }
function tePush() { TE.hist.push(teSnapshot()); if (TE.hist.length > 100) TE.hist.shift(); TE.fut = []; TE.dirty = true; }
function teRestore(s) { const o = JSON.parse(s); TE.rois = o.r; TE.ident = o.i; TE.dirty = true; if (TE.sel?.kind === 'roi' && !TE.rois[TE.sel.k]) TE.sel = null; if (TE.sel?.kind === 'ident' && !TE.ident[TE.sel.i]) TE.sel = null; teRenderAll(); }
function teUndo() { if (!TE.hist.length) return; TE.fut.push(teSnapshot()); teRestore(TE.hist.pop()); }
function teRedo() { if (!TE.fut.length) return; TE.hist.push(teSnapshot()); teRestore(TE.fut.pop()); }

// ── 格線 ──
function teRenderLines() {
  const svg = $('#te-svg'); const [W, H] = TE.d.ref_size; svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const L = TE.d.lines; let s = '';
  const sw = Math.max(1, 1.2 / (TE.zoom || 1));
  if (TE.mode === 'anchor' && TE.anchor) {
    const A = TE.anchor;
    for (const y of L.h) {
      const on = A.rows.has(y), unit = A.unit === y;
      s += `<line x1="0" x2="${W}" y1="${y}" y2="${y}" class="${unit ? 'te-l-unit' : on ? 'te-l-on' : 'te-l-off'}" stroke-width="${(unit || on ? 3 : 1.5) * sw}"/>`;
    }
    for (const x of L.v) {
      const on = x === A.x0 || x === A.x1;
      s += `<line y1="0" y2="${H}" x1="${x}" x2="${x}" class="${on ? 'te-l-frame' : 'te-l-off'}" stroke-width="${(on ? 3 : 1.5) * sw}"/>`;
    }
  } else if (TE.lines) {
    for (const y of L.h) s += `<line x1="0" x2="${W}" y1="${y}" y2="${y}" class="te-l-faint" stroke-width="${sw}"/>`;
    for (const x of L.v) s += `<line y1="0" y2="${H}" x1="${x}" x2="${x}" class="te-l-faint" stroke-width="${sw}"/>`;
  }
  svg.innerHTML = s;
}

// ── 框 ──
function teBoxClass(r) { return r.pii === 'never' ? 'k-never' : r.pii === 'name' ? 'k-name' : r.type === 'checkbox' ? 'k-chk' : 'k-plain'; }
function teBoxHtml(kind, id, b, cls, label, sel) {
  const [W, H] = TE.d.ref_size, p = (x, t) => (x / t * 100).toFixed(4) + '%';
  const hs = sel ? ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'].map(d => `<i class="h h-${d}" data-h="${d}"></i>`).join('') : '';
  return `<div class="te-box ${cls} ${sel ? 'sel' : ''}" data-kind="${kind}" data-id="${esc(id)}" style="left:${p(b[0], W)};top:${p(b[1], H)};width:${p(b[2] - b[0], W)};height:${p(b[3] - b[1], H)}"><span class="lab">${esc(label)}</span>${hs}</div>`;
}
// 存檔後實際會遮蔽的範圍（與 app/imaging.py::mask_regions 相同的規則；新框的 never 欄位存檔時後端會補 mask_pad）
function teMaskPx(r, k) {
  const f = teFr(), tw = teTw(), W = TE.d.ref_size[0];
  const box = (l, rr, t, b) => [f.x0 + (r.u1 - l) * tw, f.y0 + (r.v1 - t) * f.yunit, f.x0 + (r.u2 + rr) * tw, f.y0 + (r.v2 + b) * f.yunit];
  let b;
  const inherited = TE.d.base && (TE.cat[k]?.templates || []).includes(TE.d.base);
  let pad = r.mask_pad, edge = r.mask_to_edge;
  if (!pad && r.pii === 'never' && !inherited) { pad = r.type === 'roc_id' ? [0.01, 0.05, 0.003, 0.005] : [0.003, 0.003, 0.003, 0.003]; edge = r.type === 'roc_id'; }   // 存檔時 tpledit._default_mask_pad 會補上
  if (pad) { b = box(...pad); if (edge) b[2] = W; }
  else if (r.pii === 'never') { b = box(0.09, 0.05, 0.04, 0.09); b[2] = W; }
  else b = box(0.006, 0.006, 0.02, 0.02);
  return b;
}
function teRenderOverlay() {
  const ov = $('#te-ov'); let s = '';
  const showRois = TE.mode === 'fields' || TE.mode === 'test';
  if (TE.mode === 'fields') for (const [k, r] of Object.entries(TE.rois)) if (r.pii) {
    const [W, H] = TE.d.ref_size, b = teMaskPx(r, k), p = (x, t) => (x / t * 100).toFixed(4) + '%';
    s += `<div class="te-mask" title="存檔後遮蔽範圍：${esc(r.label || k)}" style="left:${p(b[0], W)};top:${p(b[1], H)};width:${p(b[2] - b[0], W)};height:${p(b[3] - b[1], H)}"></div>`;
  }
  for (const [k, r] of Object.entries(TE.rois)) {
    const sel = TE.sel?.kind === 'roi' && TE.sel.k === k;
    s += teBoxHtml('roi', k, teToPx(r), teBoxClass(r) + (showRois ? '' : ' dim'), r.label || k, sel && TE.mode === 'fields');
  }
  TE.ident.forEach((r, i) => {
    const sel = TE.sel?.kind === 'ident' && TE.sel.i === i;
    s += teBoxHtml('ident', i, teToPx(r), 'k-ident' + (TE.mode === 'identity' || TE.mode === 'test' ? '' : ' dim'), '識別：' + (r.text || `#${i + 1}`), sel && TE.mode === 'identity');
  });
  if (TE.mode === 'fields' && TE.ai?.res) for (const p of TE.ai.res.proposals)
    s += teBoxHtml('prop', p.id, teToPx(p), 'k-prop ' + teBoxClass(p) + (TE.ai.on.has(p.id) ? '' : ' off') + (TE.ai.hl === p.id ? ' hl' : ''), (p.label || '?') + (p.key ? ` · ${p.key}` : ''), false);
  ov.innerHTML = s;
}

// ── 吸附 ──
function teInset() { return Math.max(1, Math.round(teTw() * 0.002)); }
function teSnapEdge(val, lines, side) {   // side: +1 = 框內在線的正方向（左／上邊），-1 = 右／下邊
  if (!TE.snap) return [val, Infinity];
  const thr = 8 / TE.zoom, ins = teInset(); let best = [val, Infinity];
  for (const l of lines) { const t = l + side * ins, dd = Math.abs(t - val); if (dd < thr && dd < best[1]) best = [t, dd]; }
  return best;
}
function teSnapBox(b, dir) {   // dir：'move' 或 'n'/'se'… 只吸附被拖的邊
  const L = TE.d.lines; b = b.slice();
  if (dir === 'move') {
    const w = b[2] - b[0], h = b[3] - b[1];
    const [l, dl] = teSnapEdge(b[0], L.v, 1), [r, dr] = teSnapEdge(b[2], L.v, -1);
    if (dl <= dr && dl < Infinity) { b[0] = l; b[2] = l + w; } else if (dr < Infinity) { b[2] = r; b[0] = r - w; }
    const [t, dt] = teSnapEdge(b[1], L.h, 1), [bt, db] = teSnapEdge(b[3], L.h, -1);
    if (dt <= db && dt < Infinity) { b[1] = t; b[3] = t + h; } else if (db < Infinity) { b[3] = bt; b[1] = bt - h; }
    return b;
  }
  if (dir.includes('w')) b[0] = teSnapEdge(b[0], L.v, 1)[0];
  if (dir.includes('e')) b[2] = teSnapEdge(b[2], L.v, -1)[0];
  if (dir.includes('n')) b[1] = teSnapEdge(b[1], L.h, 1)[0];
  if (dir.includes('s')) b[3] = teSnapEdge(b[3], L.h, -1)[0];
  return b;
}

// ── 滑鼠 ──
function teBindStage() {
  const st = $('#te-stage'); let drag = null;
  st.onpointerdown = e => {
    if (e.button !== 0) return;
    const p = teEvPx(e);
    if (TE.mode === 'anchor') return teAnchorClick(p, e);
    if (TE.mode !== 'fields' && TE.mode !== 'identity') return;
    const kind = TE.mode === 'fields' ? 'roi' : 'ident';
    const box = e.target.closest('.te-box'), h = e.target.dataset.h;
    if (box && box.dataset.kind === kind) {
      const id = kind === 'roi' ? box.dataset.id : +box.dataset.id;
      teSelect(kind === 'roi' ? { kind, k: id } : { kind, i: id });
      const r = kind === 'roi' ? TE.rois[id] : TE.ident[id];
      drag = { kind, id, dir: h || 'move', p0: p, b0: teToPx(r), before: teSnapshot(), moved: false };
    } else {
      drag = { kind, create: true, p0: p, b0: [p[0], p[1], p[0], p[1]], before: teSnapshot(), moved: false };
    }
    st.setPointerCapture(e.pointerId); e.preventDefault();
  };
  st.onpointermove = e => {
    if (!drag) return;
    const p = teEvPx(e), dx = p[0] - drag.p0[0], dy = p[1] - drag.p0[1];
    if (!drag.moved && Math.hypot(dx, dy) * TE.zoom < 4) return;
    drag.moved = true;
    let b = drag.b0.slice();
    if (drag.create) { b = [Math.min(drag.p0[0], p[0]), Math.min(drag.p0[1], p[1]), Math.max(drag.p0[0], p[0]), Math.max(drag.p0[1], p[1])]; b = teSnapBox(b, (p[0] >= drag.p0[0] ? 'e' : 'w') + (p[1] >= drag.p0[1] ? 's' : 'n')); }
    else if (drag.dir === 'move') { b = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]; if (!e.altKey) b = teSnapBox(b, 'move'); }
    else {
      if (drag.dir.includes('w')) b[0] += dx; if (drag.dir.includes('e')) b[2] += dx;
      if (drag.dir.includes('n')) b[1] += dy; if (drag.dir.includes('s')) b[3] += dy;
      if (!e.altKey) b = teSnapBox(b, drag.dir);
    }
    if (b[2] - b[0] < 3) b[2] = b[0] + 3; if (b[3] - b[1] < 3) b[3] = b[1] + 3;
    drag.b = b;
    teDrawDrag(drag);
  };
  st.onpointerup = () => {
    if (!drag) return; const g = drag; drag = null;
    if (!g.moved) { if (g.create) { teSelect(null); } return; }
    if (g.create) {
      if ((g.b[2] - g.b[0]) * TE.zoom < 6 || (g.b[3] - g.b[1]) * TE.zoom < 6) { teRenderOverlay(); return; }
      TE.hist.push(g.before); TE.fut = []; TE.dirty = true;
      if (g.kind === 'roi') {
        let n = Object.keys(TE.rois).length + 1, k; do { k = 'field_' + n++; } while (TE.rois[k]);
        TE.rois[k] = { ...teFromPx(g.b), type: 'freetext', label: '' }; TE.sel = { kind: 'roi', k };
      } else { TE.ident.push({ ...teFromPx(g.b), text: '' }); TE.sel = { kind: 'ident', i: TE.ident.length - 1 }; }
    } else {
      TE.hist.push(g.before); TE.fut = []; TE.dirty = true;
      const r = g.kind === 'roi' ? TE.rois[g.id] : TE.ident[g.id]; Object.assign(r, teFromPx(g.b));
    }
    teRenderAll();
    if (g.create) setTimeout(() => { const el = $(g.kind === 'roi' ? '#tp-key' : '#ti-text'); if (el) { el.focus(); el.select(); } }, 0);
  };
}
function teDrawDrag(g) {
  const [W, H] = TE.d.ref_size, p = (x, t) => (x / t * 100).toFixed(4) + '%';
  let el = g.create ? $('#te-ov .te-box.creating') : $(`#te-ov .te-box[data-kind="${g.kind}"][data-id="${CSS.escape(String(g.id))}"]`);
  if (!el && g.create) { el = h(`<div class="te-box creating ${g.kind === 'roi' ? 'k-plain' : 'k-ident'}"></div>`); $('#te-ov').appendChild(el); }
  if (!el) return;
  Object.assign(el.style, { left: p(g.b[0], W), top: p(g.b[1], H), width: p(g.b[2] - g.b[0], W), height: p(g.b[3] - g.b[1], H) });
}
function teSelect(s) { TE.sel = s; teRenderOverlay(); teRenderLeft(); teRenderRight(); }
function teScrollTo(b) {
  const vp = $('#te-vp'), z = TE.zoom;
  vp.scrollTo({ left: Math.max(0, b[0] * z - vp.clientWidth / 2), top: Math.max(0, b[1] * z - vp.clientHeight / 3), behavior: 'smooth' });
}

// ── 鍵盤 ──
function teKeys(e) {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName);
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); teSave(); return; }
  if (typing) return;
  if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? teRedo() : teUndo(); return; }
  if (!TE.sel) return;
  if (e.key === 'Escape') { teSelect(null); return; }
  if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); teDeleteSel(); return; }
  if (mod && e.key.toLowerCase() === 'd' && TE.sel.kind === 'roi') { e.preventDefault(); teDuplicate(); return; }
  const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  if (arrows[e.key]) {
    e.preventDefault(); const [ax, ay] = arrows[e.key], st = e.shiftKey ? 10 : 1;
    const r = TE.sel.kind === 'roi' ? TE.rois[TE.sel.k] : TE.ident[TE.sel.i]; if (!r) return;
    tePush(); const b = teToPx(r);
    if (e.altKey) { b[2] += ax * st; b[3] += ay * st; } else { b[0] += ax * st; b[2] += ax * st; b[1] += ay * st; b[3] += ay * st; }
    Object.assign(r, teFromPx(b)); teRenderOverlay(); teRenderBar(); teRenderRight();
  }
}
function teDeleteSel() {
  if (!TE.sel) return; tePush();
  if (TE.sel.kind === 'roi') delete TE.rois[TE.sel.k]; else TE.ident.splice(TE.sel.i, 1);
  TE.sel = null; teRenderAll();
}
function teDuplicate() {   // 往右複製一格（勾選框成排時用）
  const k = TE.sel.k, r = TE.rois[k]; tePush();
  const b = teToPx(r), w = b[2] - b[0]; const nb = [b[2] + w * 0.5, b[1], b[2] + w * 1.5, b[3]];
  let n = 2, nk; do { nk = `${k}_${n++}`; } while (TE.rois[nk]);
  TE.rois[nk] = { ...JSON.parse(JSON.stringify(r)), ...teFromPx(nb), label: (r.label || '') + '（複製）' };
  TE.sel = { kind: 'roi', k: nk }; teRenderAll();
}

// ── 左欄 ──
function teRenderLeft() {
  const lh = $('#te-lh'), L = $('#te-left');
  if (TE.mode === 'fields') {
    const keys = Object.keys(TE.rois), f = TE.filter.toLowerCase();
    lh.innerHTML = `<b>欄位</b><span class="pill muted">${keys.length}</span><span class="grow"></span><button class="btn sm ${TE.ai ? 'primary' : ''}" id="te-ai" title="人先框個資，AI 找其餘欄位">AI 建議</button><button class="btn sm ${TE.naming ? 'primary' : ''}" id="te-naming" title="依中文標籤，沿用既有模板的 key 或依詞彙組出新 key">依標籤命名</button><input type="text" id="te-filter" placeholder="搜尋" value="${esc(TE.filter)}" style="width:90px;padding:3px 8px">`;
    $('#te-naming').onclick = () => { TE.ai = null; if (TE.naming) { TE.naming = null; teRenderAll(); } else teNamingOpen(); };
    $('#te-ai').onclick = () => { TE.naming = null; if (TE.ai) { TE.ai = null; teRenderAll(); } else teAiOpen(); };
    L.innerHTML = `<div class="tiny" style="padding:8px 12px">在影像空白處<b>拖曳</b>新增框；拖框移動、拖控制點縮放（按住 ⌥ 暫停吸附）。⌘D 往右複製、Delete 刪除、方向鍵微調。</div>` +
      keys.filter(k => !f || k.toLowerCase().includes(f) || (TE.rois[k].label || '').toLowerCase().includes(f)).map(k => {
        const r = TE.rois[k], sel = TE.sel?.kind === 'roi' && TE.sel.k === k;
        return `<div class="te-item ${sel ? 'sel' : ''}" data-k="${esc(k)}"><i class="sw ${teBoxClass(r)}"></i><div class="grow"><div class="small">${esc(r.label || '（無標籤）')}</div><div class="tiny mono">${esc(k)} · ${esc(TE_TYPES[r.type] || r.type)}${r.pii ? ` · pii=${r.pii}` : ''}</div></div></div>`;
      }).join('');
    const fi = $('#te-filter'); fi.oninput = () => { TE.filter = fi.value; const pos = fi.selectionStart; teRenderLeft(); const n = $('#te-filter'); n.focus(); n.setSelectionRange(pos, pos); };
    $$('.te-item', L).forEach(it => it.onclick = () => { teSelect({ kind: 'roi', k: it.dataset.k }); teScrollTo(teToPx(TE.rois[it.dataset.k])); });
  } else if (TE.mode === 'identity') {
    const sc = TE.d.self_check?.identity || [];
    lh.innerHTML = `<b>識別區</b><span class="pill muted">${TE.ident.length}</span>`;
    L.innerHTML = `<div class="tiny" style="padding:8px 12px;line-height:1.6">識別區是<b>表頭的印刷字樣</b>（例：「2025 年 水陸第三場先修法會」），用來區分格線相同的不同法會／年度。在影像上拖曳框選。<br>
      ・選<b>黑色、高對比</b>的字：彩色橫幅上的淺色字在影印本會褪掉。<br>・要選<b>這場法會才有</b>的字（年度、法會名）；各場共用的字（「認捐表」）沒有鑑別力。<br>・不可含手寫或個資欄位。</div>` +
      TE.ident.map((r, i) => `<div class="te-item ${TE.sel?.kind === 'ident' && TE.sel.i === i ? 'sel' : ''}" data-i="${i}"><i class="sw k-ident"></i><div class="grow"><div class="small">${esc(r.text || '（未填字樣）')}</div><div class="tiny">${sc[i] != null && !TE.dirty ? `自我比對 ${sc[i].toFixed(2)}` : '儲存後計算比對分數'}</div></div></div>`).join('');
    $$('.te-item', L).forEach(it => it.onclick = () => { teSelect({ kind: 'ident', i: +it.dataset.i }); teScrollTo(teToPx(TE.ident[+it.dataset.i])); });
  } else if (TE.mode === 'anchor') {
    const A = TE.anchor;
    lh.innerHTML = `<b>錨定列線</b><span class="pill muted">${A.rows.size}</span>`;
    L.innerHTML = `<div class="tiny" style="padding:8px 12px;line-height:1.7">錨定列線定義座標系，辨識時用來把影像對到模板。<br>
      ・<b>點橫線</b>：加入／移除錨定列線（<span class="te-key on"></span>）。第一條（最上面）＝表上緣。<br>
      ・<b>⇧ 點橫線</b>：設為單位列線 v=1（<span class="te-key unit"></span>），通常選總額列下緣。<br>
      ・<b>點直線</b>：設為表格左／右框線（<span class="te-key frame"></span>），必須是最外側的框線。<br>
      選得越多、越分散，對位越穩；但只選<b>每張表都印得清楚</b>的整幅橫線。框與識別區在影像上的位置不會變，只重算座標。</div>
      <div style="padding:0 12px 12px"><div class="kv small"><b>左框線</b><span>${A.x0 ?? '—'}</span><b>右框線</b><span>${A.x1 ?? '—'}</span><b>表上緣</b><span>${A.rows.size ? Math.min(...A.rows) : '—'}</span><b>單位列線</b><span>${A.unit ?? '<span style="color:var(--red)">未設定</span>'}</span></div>
      <div class="row" style="gap:6px;margin-top:10px;flex-wrap:wrap"><button class="btn sm" id="ta-all">選取表格範圍內全部橫線</button><button class="btn sm" id="ta-reset">還原目前設定</button></div></div>`;
    $('#ta-all').onclick = () => { const lo = Math.min(...A.rows), hi = Math.max(...A.rows, A.unit ?? 0); TE.d.lines.h.filter(y => y >= lo - 2 && y <= hi + 2).forEach(y => A.rows.add(y)); A.changed = true; teRenderAll(); };
    $('#ta-reset').onclick = () => { TE.anchor = null; teAnchorInit(); teRenderAll(); };
  } else {
    lh.innerHTML = '<b>草稿樣本</b>';
    L.innerHTML = '<div id="te-samples" style="padding:10px 12px"><span class="spin"></span></div>';
    teRenderSamples();
  }
}

// ── 右欄 ──
function teRenderRight() {
  const R = $('#te-right');
  if (TE.mode === 'fields' && TE.ai) return teAiPanel(R);
  if (TE.mode === 'fields' && TE.naming) return teNamingPanel(R);
  if (TE.mode === 'fields' && TE.sel?.kind === 'roi') return teRoiProps(R);
  if (TE.mode === 'identity' && TE.sel?.kind === 'ident') return teIdentProps(R);
  if (TE.mode === 'anchor') return teAnchorProps(R);
  if (TE.mode === 'test') return teTestPanel(R);
  teInfoPanel(R);
}
function teLintHtml() {
  const { err, warn } = TE.lint;
  return (err.length ? `<div class="notice red small" style="margin-bottom:8px"><b>發佈前必須修正</b>${err.map(x => `<div>・${esc(x)}</div>`).join('')}</div>` : '') +
    (warn.length ? `<div class="notice warn small"><b>提醒</b>${warn.map(x => `<div>・${esc(x)}</div>`).join('')}</div>` : '') +
    (!err.length && !warn.length ? '<div class="notice small">檢查通過。</div>' : '');
}
function teInfoPanel(R) {
  const t = TE.d.template, ev = t.event || {}, sc = TE.d.self_check || {};
  R.innerHTML = `<div style="padding:14px">
    ${!sc.ok ? `<div class="notice red small" style="margin-bottom:10px"><b>草稿對不上自己的參考影像</b><div>${esc(sc.error || '')}</div><div style="margin-top:4px">請先到「錨定列線」重新點選表格框線與列線。</div></div>` : ''}
    ${TE.d.note ? `<div class="notice warn small" style="margin-bottom:10px">${esc(TE.d.note)}</div>` : ''}
    <h2>表單資訊</h2>
    <label class="field-label">表單名稱</label><input type="text" id="ti-name" value="${esc(t.name || '')}">
    <div class="row" style="gap:8px;margin-top:8px"><div class="grow"><label class="field-label">版本</label><input type="text" id="ti-ver" value="${esc(t.version || '')}"></div>
      <div class="grow"><label class="field-label">年度</label><input type="text" id="ti-year" value="${esc(ev.year || '')}"></div></div>
    <div class="row" style="gap:8px;margin-top:8px"><div class="grow"><label class="field-label">法會類型</label><input type="text" id="ti-type" list="ti-types" value="${esc(ev.type || '')}"></div>
      <div class="grow"><label class="field-label">場次</label><input type="text" id="ti-sess" value="${esc(ev.session || '')}"></div></div>
    <datalist id="ti-types">${TE_EVENT_TYPES.map(x => `<option value="${esc(x)}">`).join('')}</datalist>
    <label class="field-label" style="margin-top:8px">說明</label><textarea id="ti-note" rows="3">${esc(t.note || '')}</textarea>
    <div class="tiny" style="margin-top:6px">起始模板：${esc(TE.d.base || '（空白）')}${TE.d.supersedes ? `，發佈後取代 <b>${esc(TE.d.supersedes)}</b>` : ''}</div>
    <hr><h2>檢查</h2>${teLintHtml()}
    <hr><div class="tiny">色塊：<i class="sw k-plain"></i>一般 <i class="sw k-chk"></i>勾選 <i class="sw k-name"></i>個資（姓名等） <i class="sw k-never"></i>永不辨識（身分證） <i class="sw k-ident"></i>識別區</div></div>`;
  const bind = (id, fn) => { const el = $('#' + id); el.onchange = () => { tePush(); fn(el.value.trim()); teRenderBar(); }; };
  const tt = () => TE.d.template, ee = () => (tt().event = tt().event || {});
  bind('ti-name', v => tt().name = v); bind('ti-ver', v => tt().version = v); bind('ti-note', v => tt().note = v);
  bind('ti-year', v => ee().year = /^\d+$/.test(v) ? +v : v); bind('ti-type', v => ee().type = v); bind('ti-sess', v => ee().session = v);
}
function teRoiProps(R) {
  const k = TE.sel.k, r = TE.rois[k]; if (!r) return teInfoPanel(R);
  const extraKeys = ['strip_prefix', 'serial_len', 'mask_pad', 'mask_to_edge', 'glyphs'];
  const extra = Object.fromEntries(extraKeys.filter(x => x in r).map(x => [x, r[x]]));
  const cat = TE.cat[k];
  R.innerHTML = `<div style="padding:14px">
    <div class="row center"><h2 class="grow" style="margin:0">欄位</h2><button class="btn sm danger" id="tp-del">刪除</button></div>
    <label class="field-label" style="margin-top:10px">key（匯出欄位名稱，跨模板沿用）</label>
    <input type="text" id="tp-key" class="mono" list="tp-cat" value="${esc(k)}">
    <datalist id="tp-cat">${Object.entries(TE.cat).map(([ck, c]) => `<option value="${esc(ck)}">${esc(c.label || '')} · ${esc(c.type)}</option>`).join('')}</datalist>
    <div class="tiny" id="tp-keyhint">${cat ? `既有欄位：${esc(cat.label || '')}（${esc(cat.types.join('／'))}），用於 ${cat.templates.length} 個模板` : '新的 key：確定別的模板沒有同義欄位再用'}</div>
    <label class="field-label" style="margin-top:8px">標籤（照表上印的字，例：燄口-功德金）</label><input type="text" id="tp-label" value="${esc(r.label || '')}">
    <div id="tp-sugg" class="tiny" style="margin-top:4px"></div>
    <div class="row" style="gap:8px;margin-top:8px">
      <div class="grow"><label class="field-label">型別</label><select id="tp-type">${Object.entries(TE_TYPES).map(([t, l]) => `<option value="${t}" ${r.type === t ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
      <div class="grow"><label class="field-label">個資</label><select id="tp-pii"><option value="">否</option><option value="name" ${r.pii === 'name' ? 'selected' : ''}>個資（強化模式不外送）</option><option value="never" ${r.pii === 'never' ? 'selected' : ''}>永不辨識（只用來遮蔽）</option></select></div></div>
    <div class="row" style="gap:8px;margin-top:8px">
      <div class="grow"><label class="field-label">值域（最小～最大）</label><div class="row" style="gap:4px"><input type="number" id="tp-rmin" value="${r.range ? r.range[0] : ''}"><input type="number" id="tp-rmax" value="${r.range ? r.range[1] : ''}"></div></div>
      <div style="width:90px"><label class="field-label">max_new</label><input type="number" id="tp-max" value="${r.max_new ?? ''}"></div></div>
    <label class="opt small" style="margin-top:8px"><input type="checkbox" id="tp-opt" ${r.optional ? 'checked' : ''}> 選填（空白不算錯）</label>
    <label class="field-label" style="margin-top:8px">其他屬性（JSON）</label>
    <textarea id="tp-extra" rows="3" class="mono" placeholder='例：{"strip_prefix": ["陽上"], "mask_pad": [0.09,0.05,0.01,0.02]}'>${Object.keys(extra).length ? esc(JSON.stringify(extra)) : ''}</textarea>
    <div class="tiny">座標：u ${r.u1.toFixed(4)}–${r.u2.toFixed(4)} · v ${r.v1.toFixed(4)}–${r.v2.toFixed(4)}</div>
    ${r.type === 'roc_id' && r.pii !== 'never' ? '<div class="notice red small" style="margin-top:8px">身分證字號欄位必須設為「永不辨識」。</div>' : ''}
  </div>`;
  const ch = (id, fn) => { $('#' + id).onchange = e => { tePush(); fn(e.target); teRenderOverlay(); teRenderLeft(); teRenderBar(); }; };
  $('#tp-del').onclick = teDeleteSel;
  $('#tp-key').onchange = e => {
    const nk = e.target.value.trim();
    if (nk === k) return;
    if (!teRenameKeys({ [k]: nk })) e.target.value = k;
  };
  ch('tp-label', el => { r.label = el.value.trim(); teRoiSuggest(k); });
  teRoiSuggest(k);
  ch('tp-type', el => { r.type = el.value; if (el.value === 'roc_id') r.pii = 'never'; teRoiProps(R); });
  ch('tp-pii', el => { if (el.value) r.pii = el.value; else delete r.pii; teRoiProps(R); });
  const rng = () => { const a = $('#tp-rmin').value, b = $('#tp-rmax').value; if (a === '' && b === '') delete r.range; else r.range = [+a || 0, +b || 0]; };
  ch('tp-rmin', rng); ch('tp-rmax', rng);
  ch('tp-max', el => { if (el.value === '') delete r.max_new; else r.max_new = +el.value; });
  ch('tp-opt', el => { if (el.checked) r.optional = true; else delete r.optional; });
  $('#tp-extra').onchange = e => {
    let o = {}; const s = e.target.value.trim();
    if (s) { try { o = JSON.parse(s); if (typeof o !== 'object' || Array.isArray(o)) throw 0; } catch (_) { toast('其他屬性必須是 JSON 物件', 'err'); return; } }
    tePush(); for (const x of extraKeys) delete r[x];
    for (const [x, val] of Object.entries(o)) if (!['u1', 'v1', 'u2', 'v2', 'type', 'label', 'pii'].includes(x)) r[x] = val;
    teRenderBar();
  };
}
function teIdentProps(R) {
  const i = TE.sel.i, r = TE.ident[i]; if (!r) return teInfoPanel(R);
  const sc = TE.d.self_check?.identity?.[i];
  R.innerHTML = `<div style="padding:14px">
    <div class="row center"><h2 class="grow" style="margin:0">識別區 #${i + 1}</h2><button class="btn sm danger" id="ti-del">刪除</button></div>
    <label class="field-label" style="margin-top:10px">框內印刷字樣（說明用，也會顯示在拒收原因）</label>
    <input type="text" id="ti-text" value="${esc(r.text || '')}" placeholder="例：2025 年 水陸第三場先修法會">
    <div class="tiny" style="margin-top:8px">${sc != null && !TE.dirty ? `參考影像自我比對 ${sc.toFixed(2)}（門檻 ${(TE.d.template.identity_min ?? 0.6).toFixed(2)}）` : '儲存後擷取參考影像並計算比對分數。'}</div>
    <hr><label class="field-label">比對門檻（整份模板共用，預設 0.60）</label>
    <input type="number" id="ti-min" step="0.05" min="0.3" max="0.95" value="${TE.d.template.identity_min ?? ''}" placeholder="0.60" style="width:120px">
    <div class="tiny" style="margin-top:6px">實測：同一張表 0.83–1.00；格線相同的別年度表 ≤0.38。除非互撞測試顯示需要，否則不必調。</div></div>`;
  $('#ti-del').onclick = teDeleteSel;
  $('#ti-text').onchange = e => { tePush(); r.text = e.target.value.trim(); teRenderOverlay(); teRenderLeft(); teRenderBar(); };
  $('#ti-min').onchange = e => { tePush(); const v = e.target.value; if (v === '') delete TE.d.template.identity_min; else TE.d.template.identity_min = +v; teRenderBar(); };
}

// ── 錨定 ──
function teAnchorInit() {
  if (TE.anchor) return;
  const f = teFr(), rv = TE.d.template.anchor.row_v || [], L = TE.d.lines;
  const near = (arr, v, tol) => { let b = null; for (const x of arr) if (Math.abs(x - v) <= tol && (b == null || Math.abs(x - v) < Math.abs(b - v))) b = x; return b; };
  const tol = Math.max(6, f.yunit * (TE.d.template.anchor.snap_tol ?? 0.035));   // 與 align.py 相同的容許誤差
  const rows = new Set(); let unit = null;
  for (const v of rv) { const y = near(L.h, f.y0 + v * f.yunit, tol); if (y != null) { rows.add(y); if (Math.abs(v - 1) < 1e-6) unit = y; } }
  TE.anchor = { rows, unit, x0: near(L.v, f.x0, 6), x1: near(L.v, f.x1, 6), changed: false, unmatched: rv.length - rows.size };
  const a = TE.d.template.anchor;
  TE.anchor.opts = { min_rows: a.min_rows ?? '', snap_tol: a.snap_tol ?? '', outer_alts: !!a.outer_alts, above_lines: a.above_lines ? a.above_lines.join(',') : '' };
}
function teAnchorClick(p, e) {
  const A = TE.anchor, L = TE.d.lines, thr = 8 / TE.zoom;
  const dh = L.h.map(y => [Math.abs(y - p[1]), y]).sort((a, b) => a[0] - b[0])[0];
  const dv = L.v.map(x => [Math.abs(x - p[0]), x]).sort((a, b) => a[0] - b[0])[0];
  if (dv && dv[0] < thr && (!dh || dv[0] < dh[0])) {
    const x = dv[1], mid = (TE.d.ref_size[0]) / 2;
    if (x < mid) A.x0 = x; else A.x1 = x;
  } else if (dh && dh[0] < thr) {
    const y = dh[1];
    if (e.shiftKey) { A.unit = y; A.rows.add(y); }
    else if (A.rows.has(y)) { A.rows.delete(y); if (A.unit === y) A.unit = null; }
    else A.rows.add(y);
  } else return;
  A.changed = true; teRenderLines(); teRenderLeft(); teRenderRight();
}
function teAnchorProps(R) {
  const A = TE.anchor, o = A.opts, n = A.rows.size;
  const top = n ? Math.min(...A.rows) : null;
  const problems = [];
  if (A.x0 == null || A.x1 == null) problems.push('左右框線未設定');
  if (n < 3) problems.push('至少 3 條錨定列線');
  if (A.unit == null) problems.push('單位列線未設定（⇧ 點橫線）');
  else if (A.unit <= top) problems.push('單位列線必須在表上緣下方');
  R.innerHTML = `<div style="padding:14px"><h2>對位參數</h2>
    ${A.unmatched > 0 && !A.changed ? `<div class="notice warn small" style="margin-bottom:8px">目前模板有 ${A.unmatched} 條錨定列線在這張參考影像上找不到對應的橫線（起始模板的列線不完全吻合這張表）。建議重新點選。</div>` : ''}
    <div class="settings-grid" style="grid-template-columns:110px 1fr">
      <label>最少對上列數</label><input type="number" id="ta-min" min="3" value="${esc(o.min_rows)}" placeholder="預設 ${Math.max(3, Math.ceil(n * 0.75))}">
      <div class="desc">列線多的表要求大多數都對上，門檻太低容易巧合命中別張表。</div>
      <label>容許誤差</label><input type="number" id="ta-tol" step="0.005" value="${esc(o.snap_tol)}" placeholder="0.035">
      <div class="desc">v=1 高度的比例。列距密集的表用 0.008–0.025。</div>
      <label>外框候選</label><label class="opt small"><input type="checkbox" id="ta-outer" ${o.outer_alts ? 'checked' : ''}> 也試去掉最外側直線</label>
      <div class="desc">掃描器頁緣陰影會被當成外框線時開啟。</div>
      <label>表頭橫線數</label><input type="text" id="ta-above" value="${esc(o.above_lines)}" placeholder="例：1,9（空白＝不檢查）">
      <div class="desc">同格線不同表頭版式（例：A／B 版）用。區分不同法會請用識別區。</div>
    </div>
    ${problems.length ? `<div class="notice red small" style="margin-top:10px">${problems.map(x => `<div>・${esc(x)}</div>`).join('')}</div>` : ''}
    <div class="row" style="margin-top:12px;gap:8px"><button class="btn primary" id="ta-apply" ${problems.length ? 'disabled' : ''}>套用錨定</button><span class="tiny">會先儲存目前的修改。</span></div></div>`;
  const rd = () => { o.min_rows = $('#ta-min').value; o.snap_tol = $('#ta-tol').value; o.outer_alts = $('#ta-outer').checked; o.above_lines = $('#ta-above').value; A.changed = true; };
  ['ta-min', 'ta-tol', 'ta-outer', 'ta-above'].forEach(id => $('#' + id).onchange = rd);
  $('#ta-apply').onclick = teApplyAnchor;
}
async function teApplyAnchor() {
  const A = TE.anchor, o = A.opts;
  const opts = { min_rows: o.min_rows === '' ? undefined : +o.min_rows, snap_tol: o.snap_tol === '' ? null : +o.snap_tol, outer_alts: o.outer_alts || null };
  if (o.above_lines.trim()) { const p = o.above_lines.split(/[,，\s]+/).map(Number); if (p.length !== 2 || p.some(isNaN)) return toast('表頭橫線數格式：最少,最多（例 1,9）', 'err'); opts.above_lines = p; } else opts.above_lines = null;
  if (opts.min_rows === undefined) delete opts.min_rows;
  if (TE.dirty && !(await teSave())) return;
  try {
    const d = await api.post(`/api/tpl-drafts/${TE.d.id}/anchor`, { x0: A.x0, x1: A.x1, rows: [...A.rows], unit_row: A.unit, opts });
    teLoad(d); TE.hist = []; TE.fut = []; TE.anchor = null; teAnchorInit();
    toast(d.self_check?.ok ? `已套用：自我對位 ${d.self_check.rows_matched}/${d.self_check.rows} 列` : '已套用，但自我對位失敗：' + (d.self_check?.error || ''), d.self_check?.ok ? 'ok' : 'err');
    teRenderAll();
  } catch (e) { toast(e.message, 'err'); }
}

// ── 儲存 ──
async function teSave(silent) {
  if (TE.busy) return false;
  const t = TE.d.template;
  const body = { template: { name: t.name || '', version: t.version || '', note: t.note || '', event: t.event || {}, rois: TE.rois, identity: TE.ident, identity_min: t.identity_min } };
  if (body.template.identity_min == null) delete body.template.identity_min;
  TE.busy = true; const b = $('#te-save'); if (b) b.disabled = true;
  try {
    const d = await api.put('/api/tpl-drafts/' + TE.d.id, body);
    const keepSel = TE.sel; teLoad(d); TE.sel = keepSel; TE.dirty = false;
    const im = $('#te-img'); if (im) im.src = `/api/tpl-drafts/${d.id}/image?t=${Date.now()}`;   // 存檔時後端會依新的個資框再遮蔽參考影像
    if (!silent) { toast(d.self_check?.ok ? '已儲存' : '已儲存，但自我對位失敗：' + (d.self_check?.error || ''), d.self_check?.ok ? 'ok' : 'err'); if ($('#te-stage')) teRenderAll(); }
    return true;
  } catch (e) { toast('儲存失敗：' + e.message, 'err'); return false; }
  finally { TE.busy = false; if (b) b.disabled = false; }
}

// ── 樣本與測試 ──
async function teRenderSamples() {
  const box = $('#te-samples'); if (!box) return;
  const names = TE.d.samples || [];
  const url = n => `/api/tpl-drafts/${TE.d.id}/samples/${n}`;
  box.innerHTML = `<div class="tiny" style="margin-bottom:8px">放幾張<b>實際填寫過</b>的這種表（含影印本、翻拍）。每頁先用草稿模板對位，對得上才遮蔽個資後存檔。${TE.d.supersedes ? '「舊版」樣本由被取代的模板帶入，新版必須照樣接受。' : ''}</div>
    <div class="te-thumbs"><div class="te-thumb"><img src="/api/tpl-drafts/${TE.d.id}/image" data-n="參考影像"><span class="cap">參考影像</span></div>
    ${names.map(n => `<div class="te-thumb"><img src="${url(n)}" loading="lazy" data-n="${esc(n)}"><span class="cap">${n.startsWith('prev_') ? '舊版' : ''}</span><button class="x" data-rm="${esc(n)}" title="刪除">×</button></div>`).join('')}</div>
    <input type="file" id="ts-up" multiple accept=".png,.jpg,.jpeg,.tif,.tiff,.pdf,.heic,.webp" style="margin-top:10px">
    <button class="btn sm blue" id="ts-upb" style="margin-top:6px">加入樣本</button><div id="ts-msg" class="tiny" style="margin-top:6px"></div>`;
  $$('img', box).forEach(i => i.onclick = () => lightbox(i.src, i.dataset.n));
  $$('[data-rm]', box).forEach(b => b.onclick = async () => { if (!confirm('刪除這張樣本？')) return; try { await api.del(url(b.dataset.rm)); await teReload(); } catch (e) { toast(e.message, 'err'); } });
  $('#ts-upb').onclick = async () => {
    const fs = $('#ts-up').files; if (!fs.length) return;
    if (TE.dirty && !(await teSave(true))) return;
    const fd = new FormData(); for (const f of fs) fd.append('files', f);
    $('#ts-msg').innerHTML = '<span class="spin"></span>對位、遮蔽中…';
    try {
      const r = await api.form(`/api/tpl-drafts/${TE.d.id}/samples`, fd);
      const ok = r.results.filter(x => x.ok).length; toast(`加入 ${ok}／${r.results.length} 頁`, ok ? 'ok' : 'err');
      await teReload();
      const bad = r.results.filter(x => !x.ok);
      if (bad.length && $('#ts-msg')) $('#ts-msg').innerHTML = `<b>未加入：</b>` + bad.map(x => `<div>✗ ${esc(x.page)}：${esc(x.error)}</div>`).join('');
    } catch (e) { toast(e.message, 'err'); $('#ts-msg').textContent = ''; }
  };
}
async function teReload() {
  const d = await api.get('/api/tpl-drafts/' + TE.d.id);
  const keepSel = TE.sel; teLoad(d); TE.sel = keepSel; teRenderAll();
}
function teSampleUrl(s) {
  if (s === 'ref.png') return `/api/tpl-drafts/${TE.d.id}/image`;
  if (s.startsWith('samples/')) return `/api/tpl-drafts/${TE.d.id}/samples/${s.slice(8)}`;
  const [tid, n] = s.split('/'); return `/api/templates/${tid}/samples/${n}`;
}
function teFailGroups(fails) {
  if (!fails.length) return '';
  const groups = new Map();
  for (const r of fails) {
    const tid = r.check === 'steal' ? r.sample.split('/')[0] : r.check === 'stolen' ? r.template : '';
    const key = r.check + '|' + tid;
    if (!groups.has(key)) groups.set(key, { check: r.check, tid, rows: [] });
    groups.get(key).rows.push(r);
  }
  const noIdent = tid => { const t = (state.templates || []).find(x => x.id === tid); return t && !(t.identity || []).length; };
  return [...groups.values()].map(g => {
    const title = g.check === 'own' ? '草稿對不上自己的樣本' : g.check === 'stolen' ? `被 <b class="mono">${esc(g.tid)}</b> 誤收` : `草稿誤收 <b class="mono">${esc(g.tid)}</b> 的樣本`;
    const hint = g.check === 'own' ? '檢查錨定列線（是否每張都印得清楚）或識別區是否選到會變動的字（彩色淺字、手寫附近）。'
      : g.check === 'stolen' ? (noIdent(g.tid) ? `${esc(g.tid)} 沒有識別區，格線相同就會收。到模板清單替它「建立新版」補上識別區。` : `${esc(g.tid)} 的識別區分不出這張表：替它建立新版，改框更有鑑別力的字。`)
      : '草稿的識別區分不出這兩張表：改框這場法會才有的字（年度、法會名稱）。';
    const why = r => r.error ? esc(r.error) : `${r.rows_matched} 列${r.identity ? ' · 識別 ' + r.identity.join('／') : ''}`;
    return `<div class="te-fail"><div class="row center"><span class="grow">${title}</span><span class="pill bad">${g.rows.length} 張</span></div>
      <div class="tiny" style="margin:4px 0 6px">${hint}</div>
      <div class="te-thumbs">${g.rows.map(r => `<div class="te-thumb sm" title="${esc(r.sample)}：${why(r)}"><img src="${esc(teSampleUrl(r.sample))}" loading="lazy" data-img="${esc(teSampleUrl(r.sample))}" data-cap="${esc(r.sample + '：' + (r.error || ''))}"></div>`).join('')}</div></div>`;
  }).join('');
}
function teTestPanel(R) {
  const T = TE.test, cur = TE.d.test_current && TE.d.test, passed = cur && TE.d.test.passed;
  const sup = TE.d.supersedes;
  const suggest = sup ? sup.replace(/(\d+)$/, m => +m + 1) : '';
  const fails = T ? T.rows.filter(r => !r.pass) : (cur ? TE.d.test.fail_rows || [] : []);
  R.innerHTML = `<div style="padding:14px">
    <h2>互撞測試</h2>
    <div class="tiny" style="margin-bottom:8px">檢查三件事：草稿接受自己的每張樣本；草稿拒收其他模板的樣本；其他模板也拒收草稿的樣本。被取代的舊版不算在內。模板越多越久（每個模板的每張樣本都要對位一次）。</div>
    <button class="btn blue" id="tt-run">${TE.dirty ? '儲存並' : ''}執行測試</button> <span id="tt-msg" class="tiny"></span>
    <div style="margin-top:12px">${cur || T ? `
      <div class="notice ${passed ? '' : 'red'} small"><b>${passed ? '通過' : '未通過'}</b> · 檢查 ${(T || TE.d.test).checked} 項、失敗 ${(T || TE.d.test).failures} 項 · ${fmtTime((T || TE.d.test).at)}${!cur ? ' · <b>測試後又有修改，需重測</b>' : ''}</div>
      ${((T || TE.d.test).lint_errors || []).map(x => `<div class="flag" style="border-color:var(--red);background:var(--red-bg)">${esc(x)}</div>`).join('')}
      ${((T || TE.d.test).warnings || []).map(x => `<div class="flag">${esc(x)}</div>`).join('')}
      ${teFailGroups(fails)}` : '<div class="muted small">尚未測試。</div>'}</div>
    <hr><h2>發佈</h2>
    <label class="field-label">模板 id（檔名，小寫英數與底線）</label>
    <input type="text" id="tt-id" class="mono" value="${esc(suggest)}" placeholder="例：xianxiu_2025_v1">
    <button class="btn primary" id="tt-pub" style="margin-top:8px" ${passed && !TE.dirty ? '' : 'disabled'}>發佈${sup ? `並停用 ${esc(sup)}` : ''}</button>
    <div class="tiny" style="margin-top:6px">${passed && !TE.dirty ? '發佈後立即生效，新批次會自動嘗試此模板。' : '通過互撞測試且沒有未儲存的修改才能發佈。'}</div></div>`;
  $$('[data-img]', R).forEach(a => a.onclick = e => { e.preventDefault(); lightbox(a.dataset.img, a.dataset.cap); });
  $('#tt-run').onclick = async () => {
    if (TE.dirty && !(await teSave(true))) return;
    const b = $('#tt-run'); b.disabled = true; $('#tt-msg').innerHTML = '<span class="spin"></span>測試中…';
    try { TE.test = await api.post(`/api/tpl-drafts/${TE.d.id}/test`); await teReload(); }
    catch (e) { toast(e.message, 'err'); if ($('#tt-msg')) $('#tt-msg').textContent = ''; }
  };
  $('#tt-pub').onclick = async () => {
    const id = $('#tt-id').value.trim(); if (!id) return toast('請填模板 id', 'err');
    if (!confirm(`發佈為 ${id}？${sup ? `\n${sup} 將停用（舊紀錄仍可覆核）。` : ''}`)) return;
    try {
      const r = await api.post(`/api/tpl-drafts/${TE.d.id}/publish`, { id });
      TE.dirty = false; window.onViewLeave = null; document.onkeydown = null; window.onbeforeunload = null;
      state.templates = await api.get('/api/templates'); await refreshStatus();
      toast(`已發佈 ${r.id}${r.retired ? `，${r.retired} 已停用` : ''}`, 'ok'); nav('#/templates');
    } catch (e) { toast(e.message, 'err'); }
  };
}

// ── 依標籤命名 key（後端 app/keynames.py）──
// 一次改多個 key（可互換）。沿用既有 key 時補上既有欄位的型別與個資設定。失敗回傳 false。
function teRenameKeys(map) {
  map = Object.fromEntries(Object.entries(map).filter(([a, b]) => b && a !== b && TE.rois[a]));
  if (!Object.keys(map).length) return true;
  const bad = Object.values(map).filter(nk => !/^[a-z][a-z0-9_]{0,63}$/.test(nk));
  if (bad.length) { toast(`key 只能用小寫英數與底線、英文字母開頭：${bad.join('、')}`, 'err'); return false; }
  const next = Object.keys(TE.rois).map(k => map[k] || k), dup = next.filter((k, i) => next.indexOf(k) !== i);
  if (dup.length) { toast(`key 重複：${[...new Set(dup)].join('、')}`, 'err'); return false; }
  tePush();
  TE.rois = Object.fromEntries(Object.entries(TE.rois).map(([k, v]) => [map[k] || k, v]));
  for (const nk of Object.values(map)) {
    const c = TE.cat[nk], rr = TE.rois[nk];
    if (!c) continue;
    if (!rr.label) rr.label = c.label || '';
    if (rr.type === 'freetext' && c.type) rr.type = c.type;
    if (!rr.pii && c.pii) rr.pii = c.pii;     // 既有欄位是個資 → 這裡也是，寧可多遮
  }
  if (TE.sel?.kind === 'roi' && map[TE.sel.k]) TE.sel = { kind: 'roi', k: map[TE.sel.k] };
  teRenderAll();
  return true;
}

const TE_SRC = { existing: ['既有欄位', 'ok'], composed: ['依詞彙組成', 'info'], similar: ['相近欄位', 'warn'] };
let teSuggSeq = 0;
async function teRoiSuggest(k) {
  const box = $('#tp-sugg'), r = TE.rois[k]; if (!box || !r) return;
  if (!r.label) { box.innerHTML = '填入標籤後會建議 key。'; return; }
  const seq = ++teSuggSeq;
  let res;
  try { res = (await api.post('/api/tpl-keys/suggest', { rois: { [k]: { label: r.label, type: r.type } } })).results[k]; }
  catch (e) { if (seq === teSuggSeq) box.textContent = '無法取得建議：' + e.message; return; }
  if (seq !== teSuggSeq || !$('#tp-sugg') || TE.sel?.k !== k) return;
  const chip = (nk, title) => nk === k ? '' : `<button class="chip mono" data-k="${esc(nk)}" title="${esc(title)}" ${TE.rois[nk] ? 'disabled' : ''}>${esc(nk)}</button>`;
  let h = '';
  if (res.proposed && res.proposed === k) h += '<span class="pill ok">key 與標籤相符</span> ';
  else if (res.proposed) h += `建議：${chip(res.proposed, '套用')} <span class="pill ${TE_SRC[res.source][1]}">${TE_SRC[res.source][0]}</span> `;
  const others = res.matches.filter(m => m.key !== res.proposed && m.key !== k);
  if (others.length) h += `<div style="margin-top:4px">相近：${others.map(m => chip(m.key, `${m.label}（${m.types.join('／')}）相似度 ${m.score}`)).join(' ')}</div>`;
  if (res.unknown.length) h += `<div style="margin-top:4px">詞彙表沒有：${res.unknown.map(t => `<b>${esc(t)}</b>`).join('、')} —— 用「依標籤命名」替它取一次片段，之後每張表都沿用。</div>`;
  if (!h) h = '沒有相近的既有欄位：這是新欄位。';
  box.innerHTML = h;
  $$('[data-k]', box).forEach(b => b.onclick = () => teRenameKeys({ [k]: b.dataset.k }));
}

async function teNamingOpen() {
  TE.naming = { res: null, pick: {}, on: new Set(), terms: {}, loading: true };
  teRenderLeft(); teRenderRight();
  await teNamingRun();
}
async function teNamingRun() {
  const N = TE.naming; if (!N) return;
  N.loading = true; teRenderRight();
  const rois = Object.fromEntries(Object.entries(TE.rois).map(([k, r]) => [k, { label: r.label || '', type: r.type }]));
  try { N.res = (await api.post('/api/tpl-keys/suggest', { rois, terms: N.terms })).results; }
  catch (e) { toast(e.message, 'err'); N.res = {}; }
  N.pick = {}; N.on = new Set();
  for (const [k, x] of Object.entries(N.res)) {
    if (!x.proposed || x.proposed === k) continue;
    N.pick[k] = x.proposed;
    if (x.confident) N.on.add(k);
  }
  N.loading = false;
  if (TE.naming === N && TE.mode === 'fields') teRenderRight();
}
function teNamingPanel(R) {
  const N = TE.naming;
  const head = `<div class="row center"><h2 class="grow" style="margin:0">依標籤命名 key</h2><button class="btn sm" id="tn-close">關閉</button></div>
    <div class="tiny" style="margin:6px 0 10px;line-height:1.6">標籤與既有模板相同 → 沿用既有 key（匯出欄位才會對齊）；否則依詞彙組出新 key（例：燄口→yk、功德金→amt）。
    先在每個框填上表上印的標籤，再來這裡一次改名。</div>`;
  if (N.loading || !N.res) { R.innerHTML = `<div style="padding:14px">${head}<span class="spin"></span></div>`; $('#tn-close').onclick = teNamingClose; return; }
  const rows = Object.entries(N.res).filter(([k]) => TE.rois[k]);
  const change = rows.filter(([k]) => N.pick[k]);
  const ok = rows.filter(([k, x]) => x.proposed === k).length;
  const nolabel = rows.filter(([, x]) => !x.label).map(([k]) => k);
  const stuck = rows.filter(([k, x]) => x.label && !x.proposed);
  const unknown = [...new Set(rows.flatMap(([, x]) => x.unknown))];
  const srcPill = x => { const [l, c] = TE_SRC[x.source] || ['', 'muted']; return `<span class="pill ${x.taken ? 'bad' : c}" title="${x.taken ? '同一個 key 被建議給多個框' : ''}">${x.taken ? '撞名' : l}</span>`; };
  R.innerHTML = `<div style="padding:14px">${head}
    <div class="small" style="margin-bottom:8px">${ok} 個已相符 · ${change.length} 個建議改名${stuck.length ? ` · ${stuck.length} 個無建議` : ''}${nolabel.length ? ` · ${nolabel.length} 個沒有標籤` : ''}</div>
    ${unknown.length ? `<div class="notice warn small" style="margin-bottom:10px"><b>新詞：替每個詞取一個 key 片段</b>（小寫英數，例：梁皇寶懺 → lhbc）。存下後每張表都沿用；已用過的片段請勿重複（蓮花燈已是 lh）。
      ${unknown.map(t => `<div class="row center" style="gap:6px;margin-top:6px"><span class="grow">${esc(t)}</span><input type="text" class="mono tn-term" data-t="${esc(t)}" value="${esc(N.terms[t] || '')}" style="width:110px;padding:3px 6px"></div>`).join('')}
      <div class="row" style="gap:6px;margin-top:8px"><button class="btn sm" id="tn-try">試算</button><button class="btn sm primary" id="tn-save-terms">存入詞彙並重算</button></div></div>` : ''}
    ${change.length ? `<label class="opt small"><input type="checkbox" id="tn-all" ${change.every(([k]) => N.on.has(k)) ? 'checked' : ''}> 全選</label>
    <table class="tbl small" style="width:100%;margin-top:4px"><tbody>${change.map(([k, x]) => `<tr data-k="${esc(k)}">
      <td style="width:20px"><input type="checkbox" class="tn-on" ${N.on.has(k) ? 'checked' : ''}></td>
      <td><div class="tn-lab" style="cursor:pointer">${esc(x.label)}</div><div class="tiny mono">${esc(k)} →</div>
        <input type="text" class="mono tn-key" value="${esc(N.pick[k])}" style="width:100%;padding:2px 6px;margin-top:2px">
        <div style="margin-top:3px">${srcPill(x)} ${x.matches.filter(m => m.key !== N.pick[k]).slice(0, 2).map(m => `<button class="chip mono tn-alt" data-v="${esc(m.key)}" title="${esc(m.label)} · ${m.score}">${esc(m.key)}</button>`).join(' ')}
        ${x.matches[0] && x.matches[0].key === N.pick[k] && !x.matches[0].type_ok ? `<div class="tiny" style="color:var(--red)">型別不同：既有為 ${esc(x.matches[0].types.join('／'))}</div>` : ''}</div></td></tr>`).join('')}</tbody></table>
    <button class="btn primary" id="tn-apply" style="margin-top:10px;width:100%">套用勾選的 ${N.on.size} 個</button>` : '<div class="notice small">沒有需要改名的欄位。</div>'}
    ${stuck.length ? `<div class="tiny" style="margin-top:10px"><b>無建議</b>（補新詞或手動命名）：${stuck.map(([k, x]) => `<a href="#" class="tn-go" data-k="${esc(k)}">${esc(x.label)}</a>`).join('、')}</div>` : ''}
    ${nolabel.length ? `<div class="tiny" style="margin-top:6px"><b>沒有標籤</b>：${nolabel.map(k => `<a href="#" class="tn-go mono" data-k="${esc(k)}">${esc(k)}</a>`).join('、')}</div>` : ''}
  </div>`;
  $('#tn-close').onclick = teNamingClose;
  const readTerms = () => $$('.tn-term', R).forEach(i => { const v = i.value.trim(); if (v) N.terms[i.dataset.t] = v; else delete N.terms[i.dataset.t]; });
  if ($('#tn-try')) $('#tn-try').onclick = () => { readTerms(); teNamingRun(); };
  if ($('#tn-save-terms')) $('#tn-save-terms').onclick = async () => {
    readTerms();
    if (!Object.keys(N.terms).length) return toast('請先填片段', 'err');
    try { await api.put('/api/tpl-keys/terms', { terms: N.terms }); toast('已存入詞彙', 'ok'); N.terms = {}; teNamingRun(); }
    catch (e) { toast(e.message, 'err'); }
  };
  if ($('#tn-all')) $('#tn-all').onchange = e => { change.forEach(([k]) => e.target.checked ? N.on.add(k) : N.on.delete(k)); teNamingPanel(R); };
  $$('tr[data-k]', R).forEach(tr => {
    const k = tr.dataset.k;
    $('.tn-on', tr).onchange = e => { e.target.checked ? N.on.add(k) : N.on.delete(k); $('#tn-apply').textContent = `套用勾選的 ${N.on.size} 個`; };
    $('.tn-key', tr).onchange = e => { N.pick[k] = e.target.value.trim(); N.on.add(k); teNamingPanel(R); };
    $$('.tn-alt', tr).forEach(b => b.onclick = () => { N.pick[k] = b.dataset.v; N.on.add(k); teNamingPanel(R); });
    $('.tn-lab', tr).onclick = () => { TE.sel = { kind: 'roi', k }; teRenderOverlay(); teRenderLeft(); teScrollTo(teToPx(TE.rois[k])); };
  });
  $$('.tn-go', R).forEach(a => a.onclick = e => { e.preventDefault(); TE.naming = null; teSelect({ kind: 'roi', k: a.dataset.k }); teScrollTo(teToPx(TE.rois[a.dataset.k])); });
  if ($('#tn-apply')) $('#tn-apply').onclick = () => {
    const map = Object.fromEntries([...N.on].filter(k => N.pick[k]).map(k => [k, N.pick[k]]));
    if (!Object.keys(map).length) return toast('沒有勾選', 'err');
    if (teRenameKeys(map)) { toast(`已改名 ${Object.keys(map).length} 個欄位（未儲存）`, 'ok'); teNamingRun(); }
  };
}
function teNamingClose() { TE.naming = null; teRenderLeft(); teRenderRight(); }

// ── AI 建議欄位（後端 app/fieldsuggest.py）──
// 人先框個資並存檔（參考影像隨即遮蔽），再把「遮蔽後的參考影像」交給模型找其餘欄位。
// 模型只給標籤與粗略的框；框吸附格線、key 由 app/keynames.py 依標籤決定。建議不會自動寫入草稿。
async function teAiOpen() {
  TE.ai = { stage: 'setup', engines: null, engine: null, ok: false, res: null, on: new Set() };
  teRenderAll();
  try { TE.ai.engines = await api.get('/api/tpl-ai/engines'); } catch (e) { toast(e.message, 'err'); TE.ai.engines = {}; }
  const E = TE.ai.engines;
  TE.ai.engine = !E.cloud?.unavailable ? 'cloud' : !E.ollama?.unavailable ? 'ollama' : null;
  if (TE.ai.stage === 'setup') teRenderRight();
}
function teAiClose() { TE.ai = null; teRenderAll(); }
async function teAiRun() {
  const A = TE.ai;
  A.stage = 'running'; A.t0 = Date.now(); teRenderRight();
  const tick = setInterval(() => { const el = $('#ta-elapsed'); if (el) el.textContent = Math.round((Date.now() - A.t0) / 1000) + ' 秒'; else clearInterval(tick); }, 1000);
  try {
    A.res = await api.post(`/api/tpl-drafts/${TE.d.id}/ai-suggest`, { engine: A.engine });
    A.on = new Set(A.res.proposals.filter(p => !p.taken).map(p => p.id));
    A.stage = 'result';
  } catch (e) { toast('AI 建議失敗：' + e.message, 'err'); A.stage = 'setup'; }
  finally { clearInterval(tick); }
  if (TE.ai === A) teRenderAll();
}
function teAiPanel(R) {
  const A = TE.ai, E = A.engines;
  const head = `<div class="row center"><h2 class="grow" style="margin:0">AI 建議欄位</h2><button class="btn sm" id="ta-close">關閉</button></div>`;
  if (A.stage === 'running') {
    R.innerHTML = `<div style="padding:14px">${head}<div style="margin-top:14px"><span class="spin"></span> ${A.engine === 'ollama' ? '本機模型辨識中，可能需要數分鐘' : '雲端模型辨識中'}…（<span id="ta-elapsed">0 秒</span>）</div></div>`;
    $('#ta-close').onclick = teAiClose; return;
  }
  if (A.stage === 'setup') {
    const hasNever = Object.values(TE.rois).some(r => r.pii === 'never');
    const chk = (ok, txt) => `<div style="margin:3px 0">${ok ? '<span style="color:var(--green)">✓</span>' : '<span style="color:var(--red)">✗</span>'} ${txt}</div>`;
    const eng = (id, label) => { const x = E?.[id]; if (!x) return ''; return `<label class="opt small" style="display:block;margin:4px 0;${x.unavailable ? 'opacity:.55' : ''}"><input type="radio" name="ta-eng" value="${id}" ${A.engine === id ? 'checked' : ''} ${x.unavailable ? 'disabled' : ''}> ${label} <span class="mono">${esc(x.model)}</span>${x.unavailable ? `<div class="tiny" style="margin-left:20px">${esc(x.unavailable)}</div>` : ''}</label>`; };
    const ready = hasNever && !TE.dirty && A.engine && A.ok;
    R.innerHTML = `<div style="padding:14px">${head}
      <div class="tiny" style="margin:6px 0 10px;line-height:1.6">人先框個資，AI 找其餘欄位：模型讀表上印的欄名並粗略框出填寫區，框會吸附格線，key 依標籤沿用既有欄位或依詞彙組成。建議要你逐一確認才會加入。</div>
      <div class="small">${chk(hasNever, '已框「永不辨識」欄位（身分證字號等）')}${chk(!TE.dirty, '已存檔（存檔時依個資框遮蔽參考影像）')}
        ${TE.dirty ? '<button class="btn sm" id="ta-save" style="margin:4px 0 0 18px">儲存</button>' : ''}</div>
      <hr><label class="field-label">模型</label>${E ? eng('cloud', '雲端 OpenRouter') + eng('ollama', '本機 Ollama') : '<span class="spin"></span>'}
      ${A.engine === 'cloud' ? `<div class="tiny">整頁影像會送到 OpenRouter${E.cloud.zdr ? '（限零資料保留端點）' : ''}。這是全系統唯一送出整頁的功能。</div>` : A.engine === 'ollama' ? '<div class="tiny">影像不離開這台電腦。<b>實驗性</b>：實測 gemma4:e4b 會讀錯字、框位幾乎全錯，建議只用來試其他本機模型（設定 ollama_model）。</div>' : ''}
      <hr><label class="field-label">將送出的影像（目前存檔的參考影像）</label>
      <img src="/api/tpl-drafts/${TE.d.id}/image?t=${TE.d.updated_at || ''}" id="ta-prev" style="width:100%;border:1px solid var(--line);border-radius:4px;cursor:zoom-in">
      <label class="opt small" style="margin-top:8px;align-items:flex-start"><input type="checkbox" id="ta-ok" ${A.ok ? 'checked' : ''}> <span>我已看過上圖：這是空白表，或所有手寫個資都已被灰色遮蔽。</span></label>
      <button class="btn primary" id="ta-go" style="margin-top:10px;width:100%" ${ready ? '' : 'disabled'}>送出</button></div>`;
    $('#ta-close').onclick = teAiClose;
    $('#ta-prev').onclick = () => lightbox($('#ta-prev').src, '將送出的影像');
    if ($('#ta-save')) $('#ta-save').onclick = async () => { if (await teSave()) { A.ok = false; teRenderRight(); } };
    $$('input[name=ta-eng]', R).forEach(i => i.onchange = () => { A.engine = i.value; teAiPanel(R); });
    $('#ta-ok').onchange = e => { A.ok = e.target.checked; teAiPanel(R); };
    $('#ta-go').onclick = teAiRun;
    return;
  }
  // 結果
  const P = A.res.proposals, missed = P.filter(p => p.missed_pii), rest = P.filter(p => !p.missed_pii);
  const unknown = [...new Set(P.flatMap(p => p.unknown))];
  const m = A.res, dr = m.dropped || {};
  const row = p => `<tr data-id="${p.id}"><td style="width:20px"><input type="checkbox" class="ta-on" ${A.on.has(p.id) ? 'checked' : ''}></td>
    <td><input type="text" class="ta-label" value="${esc(p.label)}" style="width:100%;padding:2px 6px">
      <input type="text" class="mono ta-key" value="${esc(p.key || '')}" placeholder="（無建議，暫用 field_N）" style="width:100%;padding:2px 6px;margin-top:2px">
      <div class="tiny" style="margin-top:2px">${esc(TE_TYPES[p.type] || p.type)}${p.pii ? ` · <b>pii=${p.pii}</b>` : ''}
        ${p.key_source ? ` · <span class="pill ${p.taken ? 'bad' : TE_SRC[p.key_source][1]}">${p.taken ? '撞名' : TE_SRC[p.key_source][0]}</span>` : ''}</div></td></tr>`;
  R.innerHTML = `<div style="padding:14px">${head}
    <div class="tiny" style="margin:6px 0 8px">${esc(m.model || '')} · ${m.latency_s ?? '?'} 秒${m.cost_usd ? ` · US$${(+m.cost_usd).toFixed(4)}` : ''} · ${P.length} 個建議${dr.overlap ? `（另 ${dr.overlap} 個與已框欄位重疊，略過）` : ''}${dr.invalid ? `（${dr.invalid} 個框無效）` : ''}</div>
    ${missed.length ? `<div class="notice red small" style="margin-bottom:8px"><b>可能漏框的個資（${missed.length}）</b><div>這些格子送出時沒有被遮蔽。建議接受（存檔後即遮蔽），並確認參考影像上沒有手寫內容。</div></div>
      <table style="width:100%"><tbody>${missed.map(row).join('')}</tbody></table><hr>` : ''}
    ${rest.length ? `<label class="opt small"><input type="checkbox" id="ta-all" ${rest.every(p => A.on.has(p.id)) ? 'checked' : ''}> 全選</label>
      <table style="width:100%;margin-top:4px"><tbody>${rest.map(row).join('')}</tbody></table>` : (missed.length ? '' : '<div class="notice small">沒有新的建議。</div>')}
    ${unknown.length ? `<div class="tiny" style="margin-top:8px">新詞 ${unknown.map(t => `<b>${esc(t)}</b>`).join('、')}：接受後用「依標籤命名」命名一次即可。</div>` : ''}
    <div class="row" style="gap:6px;margin-top:10px"><button class="btn primary grow" id="ta-accept">接受勾選的 ${A.on.size} 個</button><button class="btn" id="ta-retry">重新設定</button></div></div>`;
  $('#ta-close').onclick = teAiClose;
  $('#ta-retry').onclick = () => { A.stage = 'setup'; A.res = null; A.ok = false; teRenderAll(); };
  if ($('#ta-all')) $('#ta-all').onchange = e => { rest.forEach(p => e.target.checked ? A.on.add(p.id) : A.on.delete(p.id)); teAiPanel(R); teRenderOverlay(); };
  $$('tr[data-id]', R).forEach(tr => {
    const p = P.find(x => x.id === tr.dataset.id);
    $('.ta-on', tr).onchange = e => { e.target.checked ? A.on.add(p.id) : A.on.delete(p.id); $('#ta-accept').textContent = `接受勾選的 ${A.on.size} 個`; teRenderOverlay(); };
    $('.ta-label', tr).onchange = e => { p.label = e.target.value.trim(); };
    $('.ta-key', tr).onchange = e => { p.key = e.target.value.trim(); };
    tr.onmouseenter = () => { A.hl = p.id; teRenderOverlay(); };
    tr.onclick = e => { if (e.target.tagName !== 'INPUT') teScrollTo(teToPx(p)); };
  });
  R.onmouseleave = () => { if (A.hl) { A.hl = null; teRenderOverlay(); } };
  $('#ta-accept').onclick = teAiAccept;
}
function teAiAccept() {
  const A = TE.ai, pick = A.res.proposals.filter(p => A.on.has(p.id));
  if (!pick.length) return toast('沒有勾選', 'err');
  tePush();
  let n = Object.keys(TE.rois).length + 1, fallback = 0, pii = 0;
  for (const p of pick) {
    let k = p.key;
    if (!k || !/^[a-z][a-z0-9_]{0,63}$/.test(k) || TE.rois[k]) { do { k = 'field_' + n++; } while (TE.rois[k]); fallback++; }
    const r = { u1: p.u1, v1: p.v1, u2: p.u2, v2: p.v2, type: p.type, label: p.label };
    if (p.pii) { r.pii = p.pii; pii++; }
    TE.rois[k] = r;
  }
  TE.ai = null; teRenderAll();
  toast(`已加入 ${pick.length} 個欄位（未儲存）` + (fallback ? `；${fallback} 個暫用 field_N，可用「依標籤命名」改名` : '') + (pii ? `；含 ${pii} 個個資框，存檔後遮蔽` : ''), 'ok');
}
