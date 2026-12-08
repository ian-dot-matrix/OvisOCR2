/* 法會捐款表辨識 — 前端（無建置流程的單頁應用）。
   原則：每一個辨識值旁邊都看得到原件裁切；需要人看的欄位一律標紅置頂；一鍵確認、鍵盤可走完整流程。 */
'use strict';

// ───────────────────────── 工具 ─────────────────────────
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const h = html => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const fmtMoney = n => n == null ? '—' : 'NT$ ' + Number(n).toLocaleString('zh-TW');
const fmtUSD = n => n == null ? '—' : '$' + Number(n).toFixed(4);
const fmtBytes = b => b < 1e6 ? (b / 1e3).toFixed(0) + ' KB' : (b / 1e6).toFixed(1) + ' MB';
const fmtTime = s => s ? s.replace('T', ' ').slice(5, 16) : '';
const sleep = ms => new Promise(r => setTimeout(r, ms));

const api = {
  async req(method, url, body, isForm, retried) {
    const opt = { method, headers: {} };
    if (body !== undefined) {
      if (isForm) opt.body = body; else { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    }
    const tok = localStorage.getItem('adminToken'); if (tok) opt.headers['X-Admin-Token'] = tok;
    const r = await fetch(url, opt);
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = j.detail || j.error || JSON.stringify(j); } catch (e) { }
      // 模板編輯等管理操作：伺服器設了 OCR_ADMIN_TOKEN 時要求輸入一次，存在這台瀏覽器
      if (r.status === 403 && msg.includes('X-Admin-Token') && !retried) {
        const t = prompt('此操作需要管理權杖（伺服器的 OCR_ADMIN_TOKEN）：');
        if (t) { localStorage.setItem('adminToken', t.trim()); return api.req(method, url, body, isForm, true); }
      }
      throw new Error(msg);
    }
    const ct = r.headers.get('content-type') || '';
    return ct.includes('json') ? r.json() : r.text();
  },
  get: url => api.req('GET', url), post: (url, b) => api.req('POST', url, b), put: (url, b) => api.req('PUT', url, b),
  patch: (url, b) => api.req('PATCH', url, b), del: url => api.req('DELETE', url), form: (url, fd) => api.req('POST', url, fd, true),
};

let toastTimer;
function toast(msg, kind = '') {
  const t = $('#toast'); t.textContent = msg; t.className = 'toast ' + kind; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, kind === 'err' ? 6000 : 3000);
}
function lightbox(src, title) {
  const lb = $('#lightbox'); lb.querySelector('img').src = src; lb.querySelector('.lb-title').textContent = title || ''; lb.hidden = false;
}
$('#lightbox').addEventListener('click', e => { if (e.target.id === 'lightbox' || e.target.classList.contains('lb-hint')) $('#lightbox').hidden = true; });

// ───────────────────────── 狀態 ─────────────────────────
const state = {
  status: null, templates: null, jobs: [], route: { view: 'recognize', args: [] },
  rec: { engine: null, event: '', template: '', privacy: 'standard', passes: 2, blind: false, files: [], name: '', uploading: false, folder: null, folderRecursive: true },
  rv: { jid: null, rid: null, rec: null, draft: {}, ill: new Set(), filter: 'all', focus: null, reviewer: localStorage.getItem('reviewer') || '', boxes: localStorage.getItem('rv-boxes') !== '0' },
  ex: { jobs: new Set(), scope: 'all', format: 'csv', preview: null },
  ev: { gt: 'review', jobs: new Set(), result: null, gts: [] },
  poll: null,
};

const ST = {
  ok: ['通過', 'ok'], empty: ['空白', 'muted'], reconciled: ['跨區調解', 'info'], out_of_frame: ['未入鏡', 'warn'],
  masked: ['已遮蔽・請人工填寫', 'warn'], disagree: ['兩讀不一致', 'bad'], cross_check_tie: ['兩區僵持', 'bad'], cross_check_fail: ['交叉校驗不符', 'bad'],
  constraint_fail: ['違反欄位約束', 'bad'], unparsed: ['無法解析', 'bad'], len_mismatch: ['長度不符', 'bad'], partial_len_mismatch: ['部分長度不符', 'warn'],
  suspicious_length: ['長度可疑', 'warn'], checksum_fail: ['檢查碼錯', 'bad'], out_of_range: ['超出值域', 'bad'], checkbox_conflict: ['勾選判定不一致', 'bad'],
  ink_conflict: ['有墨跡但讀為空白', 'bad'], no_ink: ['無墨跡卻讀出字', 'bad'], not_read: ['未辨識', 'muted'], queued: ['排隊中', 'muted'], running: ['辨識中', 'info'],
};
const CLEAN = new Set(['ok', 'empty', 'reconciled']);
const isFlagged = f => !CLEAN.has(f.status) || (f.confidence != null && f.confidence < 1);
const stClass = f => { if (!f) return 'st-empty'; if (isFlagged(f)) return (ST[f.status] || ['', 'bad'])[1] === 'bad' ? 'st-bad' : 'st-warn'; return f.status === 'empty' ? 'st-empty' : f.status === 'reconciled' ? 'st-info' : 'st-ok'; };
const GROUPS = [
  { title: '日期', keys: ['date_year', 'date_month', 'date_day'], composite: 'date' },
  { title: '原樂捐表編號', keys: ['form_no', 'hdr_annot'] },
  { title: '內壇功德主類別', keys: ['chk_18', 'chk_17', 'chk_16', 'chk_15', 'chk_other', 'other_txt'] },
  { title: '功德主姓名', keys: ['name1', 'name2'] },
  { title: '外壇', keys: ['yankou', 'waitan'] },
  { title: '自由樂捐總額', keys: ['amt_wan', 'amt_qian', 'amt_bai', 'amt_shi', 'amt_yuan'], composite: 'amount' },
  { title: '姓名', keys: ['donor_name'] },
];
const ENGINE_BADGE = { local: ['地端', 'local'], cloud: ['雲端', 'cloud'], hybrid: ['混合', 'both'], docai: ['DocAI', 'amber'], blind: ['盲測', 'gray'] };
const defaultPasses = eng => (eng === 'docai' ? state.status.settings.docai_passes : state.status.settings.cloud_passes) || 2;

// ───────────────────────── 路由 ─────────────────────────
window.addEventListener('hashchange', route);
async function boot() {
  try {
    [state.status, state.templates] = await Promise.all([api.get('/api/status'), api.get('/api/templates')]);
  } catch (e) { $('#view').innerHTML = `<div class="notice red">無法連線到後端：${esc(e.message)}</div>`; return; }
  renderHeader();
  if (!state.rec.engine) {
    const first = state.status.engines.find(e => e.available) || state.status.engines[0];
    state.rec.engine = first && first.id;
  }
  state.rec.privacy = state.status.settings.privacy_level || 'standard';
  state.rec.passes = defaultPasses(state.rec.engine);
  route();
  setInterval(refreshStatus, 8000);
}
async function refreshStatus() {
  try { state.status = await api.get('/api/status'); renderHeader(); } catch (e) { }
}
function renderHeader() {
  const s = state.status;
  const b = $('#profile-badge'); b.textContent = s.profile_label; b.className = 'badge ' + s.profile;
  const dots = s.engines.map(e => {
    const cls = !e.available ? 'off' : ((e.id === 'local' || e.id === 'hybrid') && s.local.state === 'loading') ? 'busy' : 'on';
    const extra = e.id === 'local' && s.local.state === 'loading' ? '（載入模型中）' : (e.id !== 'local' && e.model ? ' · ' + e.model.replace('google/', '') : '');
    return `<span title="${esc(e.reason || '')}"><i class="dot ${cls}"></i>${esc(e.name)}${esc(extra)}</span>`;
  });
  $('#engine-dots').innerHTML = dots.join('');
  const c = $('#nav-review-count'); c.hidden = !s.counts.need_review; c.textContent = s.counts.need_review;
}
function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  const view = parts[0] || 'recognize';
  state.route = { view, args: parts.slice(1).map(decodeURIComponent) };
  $$('#nav a').forEach(a => a.classList.toggle('active', a.dataset.view === view));
  stopPoll();
  if (window.onViewLeave) { const f = window.onViewLeave; window.onViewLeave = null; f(); }   // 例：模板編輯器離開前存檔
  const v = $('#view'); v.className = '';
  ({ recognize: viewRecognize, review: viewReview, export: viewExport, eval: viewEval, settings: viewSettings, templates: viewTemplates }[view] || viewRecognize)(...state.route.args);
}
function nav(hash) { location.hash = hash; }
function stopPoll() { if (state.poll) { clearInterval(state.poll); state.poll = null; } }

// ═════════════════════════ 辨識 ═════════════════════════
async function viewRecognize() {
  const v = $('#view');
  v.innerHTML = `
  <h1>辨識新一批表單</h1>
  <div class="sub">上傳掃描檔 → 系統自動對位、遮蔽身分證字號、逐欄辨識 → 低信心欄位標紅交人工確認 → 匯出。</div>
  <div class="card">
    <h2>1. 選擇辨識引擎</h2>
    <div class="engine-cards" id="ecards"></div>
    <div id="eopts" style="margin-top:14px"></div>
  </div>
  <div class="card">
    <h2>2. 這批是哪一場法會？</h2>
    <div class="row center wrap" style="gap:10px"><select id="evsel" style="max-width:360px"></select><select id="tplsel" style="max-width:320px"></select></div>
    <div class="tiny" id="tplhint" style="margin-top:6px"></div>
  </div>
  <div class="card">
    <h2>3. 加入表單影像</h2>
    <div class="drop" id="drop"><b>拖曳掃描檔到這裡，或點擊選擇</b>支援 PNG／JPG／PDF（多頁自動拆頁）／HEIC，可一次多選。建議 300 dpi 掃描、整張入鏡、避免手機斜拍。</div>
    <input type="file" id="fileinput" multiple accept=".png,.jpg,.jpeg,.pdf,.heic,.heif,.webp,.tif,.tiff" hidden>
    <div class="files" id="files"></div>
    <div class="row wrap center" style="gap:8px;margin-top:12px">
      <span class="small muted">或直接用本機資料夾當輸入（不必上傳）：</span>
      <button class="btn" id="pick-folder" title="開啟 macOS 資料夾選取視窗">📁 選擇資料夾…</button>
      <input type="text" id="folder-path" placeholder="或貼上資料夾路徑，例如 /Users/name/掃描/2026-09" style="max-width:360px" value="${esc(state.rec.folder?.path || '')}">
      <button class="btn sm" id="scan-folder">讀取</button>
      <label class="opt small"><input type="checkbox" id="folder-recursive" ${state.rec.folderRecursive ? 'checked' : ''}> 含子資料夾</label>
      <input type="file" id="dirinput" webkitdirectory directory multiple hidden>
      <a href="javascript:void 0" class="tiny" id="dir-browser" title="由瀏覽器讀取資料夾內的檔案後上傳（伺服器在別台機器時用）">從瀏覽器選資料夾</a>
    </div>
    <div id="folder-info"></div>
    <div class="row center wrap" style="margin-top:14px;gap:10px">
      <input type="text" id="jobname" placeholder="批次名稱（選填，例：9月第1週）" style="max-width:280px" value="${esc(state.rec.name)}">
      <label class="opt small"><input type="checkbox" id="blind" ${state.rec.blind ? 'checked' : ''}> 盲測（覆核時不顯示引擎與費用）</label>
      <span class="grow"></span>
      <span id="filecount" class="muted small"></span>
      <button class="btn primary lg" id="start" disabled>開始辨識</button>
    </div>
    <div id="upload-progress" style="margin-top:10px" hidden><div class="bar"><i style="width:0"></i></div><div class="tiny" style="margin-top:4px">上傳中…</div></div>
  </div>
  <div class="card"><div class="row center"><h2 style="margin:0">最近批次</h2><span class="grow"></span><span class="tiny">每 1.5 秒自動更新</span></div><div class="jobs" id="jobs"><div class="muted small" style="padding:10px 0">尚無批次</div></div></div>`;
  renderEngineCards(); renderFiles(); renderTemplateSelect();
  const drop = $('#drop'), fi = $('#fileinput');
  drop.onclick = () => fi.click();
  fi.onchange = () => { addFiles(fi.files); fi.value = ''; };
  ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', e => {
    const items = e.dataTransfer.items;
    if (items && items.length && items[0].webkitGetAsEntry) {
      const entries = [...items].map(i => i.webkitGetAsEntry()).filter(Boolean);
      if (entries.some(en => en.isDirectory)) { collectEntries(entries).then(fs => { addFiles(fs); toast(`已從資料夾加入 ${fs.length} 個檔案`); }); return; }
    }
    addFiles(e.dataTransfer.files);
  });
  $('#pick-folder').onclick = async () => {
    const b = $('#pick-folder'); b.disabled = true; b.textContent = '請在跳出的視窗選擇…';
    try { const r = await api.post('/api/browse', { start: state.rec.folder?.path || '' }); if (!r.cancelled) { $('#folder-path').value = r.path; await scanFolder(r.path); } }
    catch (e) { toast(e.message, 'err'); } finally { b.disabled = false; b.textContent = '📁 選擇資料夾…'; }
  };
  $('#scan-folder').onclick = () => scanFolder($('#folder-path').value);
  $('#folder-path').onkeydown = e => { if (e.key === 'Enter') scanFolder(e.target.value); };
  $('#folder-recursive').onchange = e => { state.rec.folderRecursive = e.target.checked; if (state.rec.folder) scanFolder(state.rec.folder.path); };
  $('#dir-browser').onclick = () => $('#dirinput').click();
  $('#dirinput').onchange = () => { addFiles($('#dirinput').files); $('#dirinput').value = ''; };
  renderFolderInfo();
  $('#jobname').oninput = e => state.rec.name = e.target.value;
  $('#blind').onchange = e => state.rec.blind = e.target.checked;
  $('#start').onclick = startJob;
  await loadJobs(); state.poll = setInterval(loadJobs, 1500);
}
// 批次的模板選擇（server._resolve_templates）：一個批次只處理一場法會。
//   state.rec.event    = 法會鍵（必選）
//   state.rec.template = '' 該法會所有現行版本間自動判斷；或單一模板 id
function templateSel() { return state.rec.template || (state.rec.event ? 'event:' + state.rec.event : ''); }
function templateLabel(sel) {
  if (!sel) return '自動判斷';
  if (sel.startsWith('event:')) return sel.slice(6).split('|').filter(Boolean).join(' ');
  if (sel.startsWith('form:')) return sel.slice(5) + '（所有版本）';
  const t = state.templates.find(x => x.id === sel); return t ? `${t.event_label || t.name} · ${t.version}` : sel;
}
function liveEvents() {
  const ev = {};
  for (const t of state.templates) {
    if (t.status === 'retired' || t.status === 'deleted' || !t.event_key) continue;      // 已被取代的只留給舊紀錄的覆核頁
    (ev[t.event_key] = ev[t.event_key] || { key: t.event_key, label: t.event_label, year: t.event.year, ts: [] }).ts.push(t);
  }
  return Object.values(ev).sort((a, b) => b.year - a.year || a.label.localeCompare(b.label, 'zh-Hant'));
}
function renderTemplateSelect() {
  const es = $('#evsel'), ts = $('#tplsel'); if (!es) return;
  const evs = liveEvents();
  const untagged = state.templates.filter(t => t.status !== 'retired' && t.status !== 'deleted' && !t.event_key);
  if (state.rec.event && !evs.some(e => e.key === state.rec.event)) { state.rec.event = ''; state.rec.template = ''; }
  const opt = (v, label, cur, dis) => `<option value="${esc(v)}" ${cur === v ? 'selected' : ''} ${dis ? 'disabled' : ''}>${esc(label)}</option>`;
  es.innerHTML = opt('', '— 請選擇法會 —', state.rec.event) +
    evs.map(e => opt(e.key, `${e.label}（${e.ts.length} 個模板）`, state.rec.event)).join('') +
    (untagged.length ? `<optgroup label="未標法會（到「模板」頁補上後才能選）">${untagged.map(t => opt('x:' + t.id, `${t.name} · ${t.version}`, '', true)).join('')}</optgroup>` : '');
  const cur = evs.find(e => e.key === state.rec.event);
  if (state.rec.template && !(cur && cur.ts.some(t => t.id === state.rec.template))) state.rec.template = '';
  ts.hidden = !cur;
  if (cur) ts.innerHTML = opt('', cur.ts.length > 1 ? `所有版本（${cur.ts.map(t => t.version).join('／')}，自動判斷）` : `${cur.ts[0].version} · ${cur.ts[0].file}`, state.rec.template) +
    (cur.ts.length > 1 ? cur.ts.map(t => opt(t.id, `只用 ${t.version} · ${t.file}`, state.rec.template)).join('') : '');
  $('#tplhint').innerHTML = !evs.length ? '還沒有任何標了法會的模板 —— 到 <a href="#/templates">模板</a> 頁替模板填上法會。'
    : !cur ? '每批只放同一場法會的表。別場法會的表會被拒收，並註明它看起來屬於哪一場。'
    : state.rec.template ? '只用這一個模板對位；同場法會的其他版本也會被拒收。'
    : '只在這場法會的模板之間判斷；混進來的別場法會表單會被拒收並註明。';
  es.onchange = e => { state.rec.event = e.target.value; state.rec.template = ''; renderTemplateSelect(); updateStart(); };
  ts.onchange = e => { state.rec.template = e.target.value; renderTemplateSelect(); };
}
function renderEngineCards() {
  const s = state.status; const wrap = $('#ecards'); wrap.innerHTML = '';
  const tags = {
    local: ['資料不離機', '免費・不需網路', '約 25 秒/張', '3 變體共識'],
    cloud: ['先遮蔽身分證字號', 'ZDR 零保留路由', '約 5–15 秒/張', '按張計費'],
    hybrid: ['姓名不外送', '雲端讀勾選/金額/日期/編號', '地端讀姓名'],
    docai: ['先遮蔽身分證字號', '同步呼叫・不落地', '勾選看墨跡密度', 'US$0.0015/讀'],
  };
  for (const e of s.engines) {
    const sel = state.rec.engine === e.id;
    const c = h(`<div class="ecard ${sel ? 'sel' : ''} ${e.available ? '' : 'off'}" title="${esc(e.reason || '')}">
      <div class="t">${esc(e.name)} ${sel ? '<span class="pill ok">已選</span>' : ''} ${!e.available ? '<span class="pill bad">不可用</span>' : ''}</div>
      <div class="d">${esc(e.desc)}${e.model ? `<div class="tiny" style="margin-top:3px">模型：${esc(e.model)}</div>` : ''}</div>
      <div class="tags">${(tags[e.id] || []).map(t => `<span class="pill muted">${esc(t)}</span>`).join('')}</div>
      ${!e.available ? `<div class="tiny" style="margin-top:8px;color:var(--red)">${esc(e.reason || '')}</div>` : ''}</div>`);
    c.onclick = () => { if (!e.available) { toast(e.reason || '此引擎不可用', 'err'); return; } if (state.rec.engine !== e.id) state.rec.passes = defaultPasses(e.id); state.rec.engine = e.id; renderEngineCards(); updateStart(); };
    wrap.appendChild(c);
  }
  const eng = state.rec.engine; const o = $('#eopts');
  if (eng === 'cloud') {
    o.innerHTML = `<div class="grid2">
      <div><span class="field-label">外送前的地端遮蔽（隱私等級）</span>
        <label class="opt"><input type="radio" name="priv" value="standard" ${state.rec.privacy === 'standard' ? 'checked' : ''}> <span><b>標準</b> — 遮蔽身分證字號，其餘欄位（含姓名）送雲端辨識</span></label>
        <label class="opt" style="margin-top:6px"><input type="radio" name="priv" value="strict" ${state.rec.privacy === 'strict' ? 'checked' : ''}> <span><b>強化</b> — 再遮蔽所有姓名欄，雲端只讀勾選、金額、日期、編號；姓名由人工於覆核時填寫</span></label>
      </div>
      <div><span class="field-label">讀取次數</span>
        <select id="passes"><option value="1" ${state.rec.passes == 1 ? 'selected' : ''}>1 讀（最快、最省）</option><option value="2" ${state.rec.passes == 2 ? 'selected' : ''}>2 讀取共識（建議：兩種前處理各讀一次，不一致即標記）</option><option value="3" ${state.rec.passes == 3 ? 'selected' : ''}>3 讀</option></select>
        <div class="tiny" style="margin-top:6px">外送內容 = 遮蔽後、只含模板欄位區域的影像；覆核頁可逐張檢視「實際外送影像」。路由限制：ZDR ${state.status.settings.cloud_zdr ? '開' : '關'}、資料收集 ${state.status.settings.cloud_data_collection === 'deny' ? '拒絕' : '允許'}（設定頁可調）。</div>
      </div></div>`;
    $$('input[name=priv]', o).forEach(r => r.onchange = () => state.rec.privacy = r.value);
    $('#passes', o).onchange = e => state.rec.passes = +e.target.value;
  } else if (eng === 'docai') {
    o.innerHTML = `<div class="grid2">
      <div><span class="field-label">外送前的地端遮蔽（隱私等級）</span>
        <label class="opt"><input type="radio" name="priv" value="standard" ${state.rec.privacy === 'standard' ? 'checked' : ''}> <span><b>標準</b> — 遮蔽身分證字號，其餘欄位（含姓名）送 Google 辨識</span></label>
        <label class="opt" style="margin-top:6px"><input type="radio" name="priv" value="strict" ${state.rec.privacy === 'strict' ? 'checked' : ''}> <span><b>強化</b> — 再遮蔽所有姓名欄；姓名由人工於覆核時填寫</span></label>
      </div>
      <div><span class="field-label">讀取次數</span>
        <select id="passes"><option value="1" ${state.rec.passes == 1 ? 'selected' : ''}>1 讀（US$0.0015/張）</option><option value="2" ${state.rec.passes != 1 ? 'selected' : ''}>2 讀取共識（建議，US$0.003/張：原圖＋對比強化各讀一次，不一致即標記）</option></select>
        <div class="tiny" style="margin-top:6px">外送內容與雲端 Gemini 相同（遮蔽後、只含模板欄位區域的影像）。只用同步呼叫、影像內嵌於請求，Google 端不落地。Document AI 只回傳文字與字框，勾選欄由地端墨跡密度判定。</div>
      </div></div>`;
    $$('input[name=priv]', o).forEach(r => r.onchange = () => state.rec.privacy = r.value);
    $('#passes', o).onchange = e => state.rec.passes = +e.target.value;
  } else if (eng === 'hybrid') {
    o.innerHTML = `<div class="notice">混合模式固定使用「強化」遮蔽：身分證字號與四個姓名欄在地端遮蔽後才外送，雲端只讀勾選、金額、日期、編號、堂數；姓名由地端 OvisOCR2 辨識。速度介於兩者之間（雲端 + 地端姓名約 10–20 秒）。</div>
      <div style="margin-top:10px;max-width:420px"><span class="field-label">雲端讀取次數</span><select id="passes"><option value="1" ${state.rec.passes == 1 ? 'selected' : ''}>1 讀</option><option value="2" ${state.rec.passes == 2 ? 'selected' : ''}>2 讀取共識（建議）</option></select></div>`;
    $('#passes', o).onchange = e => state.rec.passes = +e.target.value;
  } else if (eng === 'local') {
    o.innerHTML = `<div class="notice">地端模式：影像完全不離開這台電腦。身分證字號一樣不辨識、不儲存（存檔即為遮蔽版）。${s.local.state === 'loading' ? '模型載入中，送出批次後會自動等候。' : s.local.state === 'ready' ? '模型已就緒。' : ''}</div>`;
  } else o.innerHTML = '';
}
async function collectEntries(entries) {
  const out = [];
  async function walk(en) {
    if (en.isFile) { out.push(await new Promise((res, rej) => en.file(res, rej))); }
    else if (en.isDirectory) { const reader = en.createReader(); let batch; do { batch = await new Promise((res, rej) => reader.readEntries(res, rej)); for (const c of batch) await walk(c); } while (batch.length); }
  }
  for (const en of entries) await walk(en);
  return out;
}
async function scanFolder(path) {
  path = (path || '').trim(); if (!path) return toast('請輸入資料夾路徑', 'err');
  try {
    const info = await api.get(`/api/folder?path=${encodeURIComponent(path)}&recursive=${state.rec.folderRecursive}`);
    state.rec.folder = { path: info.path, info };
    if (state.rec.files.length) { state.rec.files = []; renderFiles(); toast('已改用資料夾輸入，先前加入的檔案已清除'); }
    if (!state.rec.name) { state.rec.name = info.path.split('/').filter(Boolean).pop() || ''; const jn = $('#jobname'); if (jn) jn.value = state.rec.name; }
    renderFolderInfo(); updateStart();
  } catch (e) { toast(e.message, 'err'); }
}
function renderFolderInfo() {
  const el = $('#folder-info'); if (!el) return; const f = state.rec.folder;
  if (!f) { el.innerHTML = ''; return; }
  const by = Object.entries(f.info.by_type).map(([k, n]) => `${k.replace('.', '').toUpperCase()} ${n}`).join('、');
  el.innerHTML = `<div class="notice" style="margin-top:10px"><div class="row center wrap" style="gap:10px"><b>📁 ${esc(f.path)}</b><span>${f.info.count} 個檔案（${by || '—'}）· ${fmtBytes(f.info.bytes)}${f.info.other ? ` · 略過非影像 ${f.info.other} 個` : ''}</span><span class="grow"></span><button class="btn sm" id="folder-clear">改用上傳</button></div>
    ${f.info.count ? `<div class="tiny" style="margin-top:4px">例如：${f.info.sample.map(esc).join('、')}${f.info.count > f.info.sample.length ? '…' : ''}</div>` : '<div class="tiny" style="margin-top:4px;color:var(--red)">這個資料夾沒有支援的影像／PDF</div>'}
    <div class="tiny" style="margin-top:4px">處理時會直接讀取資料夾內的檔案（原檔不會被修改或搬移）；PDF 會逐頁拆成一筆。</div></div>`;
  $('#folder-clear').onclick = () => { state.rec.folder = null; const fp = $('#folder-path'); if (fp) fp.value = ''; renderFolderInfo(); updateStart(); };
}
function addFiles(list) {
  const ok = /\.(png|jpe?g|pdf|heic|heif|webp|tiff?)$/i;
  if (state.rec.folder && list.length) { state.rec.folder = null; const fp = $('#folder-path'); if (fp) fp.value = ''; renderFolderInfo(); }
  for (const f of list) {
    if (!ok.test(f.name)) { toast(`略過不支援的檔案：${f.name}`, 'err'); continue; }
    if (state.rec.files.some(x => x.name === f.name && x.size === f.size)) continue;
    state.rec.files.push(f);
  }
  renderFiles();
}
function renderFiles() {
  const wrap = $('#files'); if (!wrap) return; wrap.innerHTML = '';
  for (const [i, f] of state.rec.files.entries()) {
    const isImg = /\.(png|jpe?g|webp)$/i.test(f.name);
    const el = h(`<div class="file"><img alt="" ${isImg ? '' : 'hidden'}><span class="n" title="${esc(f.name)}">${esc(f.name)}<br><span class="tiny">${fmtBytes(f.size)}${/\.pdf$/i.test(f.name) ? ' · PDF' : ''}</span></span><button class="x" title="移除">✕</button></div>`);
    if (isImg) { const r = new FileReader(); r.onload = () => el.querySelector('img').src = r.result; r.readAsDataURL(f); }
    el.querySelector('.x').onclick = () => { state.rec.files.splice(i, 1); renderFiles(); };
    wrap.appendChild(el);
  }
  const n = state.rec.files.length; const fc = $('#filecount');
  if (fc) fc.textContent = n ? `${n} 個檔案 · ${fmtBytes(state.rec.files.reduce((a, f) => a + f.size, 0))}` : '';
  updateStart();
}
function updateStart() {
  const b = $('#start'); if (!b) return;
  const e = state.status.engines.find(x => x.id === state.rec.engine);
  const n = state.rec.files.length || (state.rec.folder?.info?.count || 0);
  b.disabled = !n || !e || !e.available || !state.rec.event || state.rec.uploading;
  b.textContent = !state.rec.event ? '請先選擇法會' : n ? `開始辨識（${n} 個檔案 · ${e ? e.name : ''}）` : '開始辨識';
}
function afterJobCreated(job) {
  state.rec.files = []; state.rec.name = ''; state.rec.folder = null; renderFiles(); renderFolderInfo();
  const jn = $('#jobname'); if (jn) jn.value = ''; const fp = $('#folder-path'); if (fp) fp.value = '';
  toast(`批次已送出：${job.progress.total} 張`, 'ok');
  if (job.skipped && job.skipped.length) toast('略過：' + job.skipped.join('；'), 'err');
  loadJobs(); $('#jobs').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
async function startJob() {
  if (state.rec.folder && !state.rec.files.length) {
    state.rec.uploading = true; updateStart();
    try {
      const job = await api.post('/api/jobs/from-folder', { path: state.rec.folder.path, recursive: state.rec.folderRecursive, engine: state.rec.engine,
        template: templateSel(), privacy: state.rec.privacy, passes: state.rec.passes, blind: state.rec.blind, name: state.rec.name || '' });
      afterJobCreated(job);
    } catch (e) { toast('建立批次失敗：' + e.message, 'err'); }
    finally { state.rec.uploading = false; updateStart(); }
    return;
  }
  const fd = new FormData();
  state.rec.files.forEach(f => fd.append('files', f, f.webkitRelativePath || f.name));
  fd.append('engine', state.rec.engine); fd.append('privacy', state.rec.privacy); fd.append('passes', state.rec.passes);
  fd.append('blind', state.rec.blind); fd.append('name', state.rec.name || ''); fd.append('template', templateSel());
  state.rec.uploading = true; updateStart();
  const up = $('#upload-progress'); up.hidden = false;
  const xhr = new XMLHttpRequest(); xhr.open('POST', '/api/jobs');
  xhr.upload.onprogress = e => { if (e.lengthComputable) $('i', up).style.width = (e.loaded / e.total * 100).toFixed(0) + '%'; };
  xhr.onload = () => {
    state.rec.uploading = false; up.hidden = true; $('i', up).style.width = '0';
    if (xhr.status >= 200 && xhr.status < 300) {
      afterJobCreated(JSON.parse(xhr.responseText));
    } else { let m = xhr.statusText; try { m = JSON.parse(xhr.responseText).detail; } catch (e) { } toast('送出失敗：' + m, 'err'); updateStart(); }
  };
  xhr.onerror = () => { state.rec.uploading = false; up.hidden = true; toast('上傳失敗', 'err'); updateStart(); };
  xhr.send(fd);
}
let jobsExpanded = null, jobsLoading = false, jobsAgain = false;
async function loadJobs() {
  // 每 1.5 秒輪詢：先在畫面外組好整份清單（含展開的明細），最後一次替換。
  // 若先清空再 await 明細，頁面高度會瞬間縮短，瀏覽器就把捲動位置拉回頂端。
  if (jobsLoading) { jobsAgain = true; return; }       // 進行中：結束後再跑一次（例如點了「明細」）
  jobsLoading = true;
  try { do { jobsAgain = false; await renderJobs(); } while (jobsAgain); } finally { jobsLoading = false; }
}
async function renderJobs() {
  try { state.jobs = await api.get('/api/jobs'); } catch (e) { return; }
  const wrap = $('#jobs'); if (!wrap) return;
  if (!state.jobs.length) { wrap.innerHTML = '<div class="muted small" style="padding:10px 0">尚無批次</div>'; return; }
  const running = state.jobs.find(j => j.status === 'running');
  if (running && jobsExpanded == null) jobsExpanded = running.id;
  const frag = document.createDocumentFragment();
  for (const j of state.jobs.slice(0, 12)) {
    const t = j.totals, p = j.progress; const pct = p.total ? Math.round(p.done / p.total * 100) : 0;
    const eb = ENGINE_BADGE[j.blind ? 'blind' : j.engine] || ['?', 'gray'];
    const stLabel = { queued: `排隊中${j.queue_position ? `（第 ${j.queue_position} 位）` : ''}`, running: (j.stage || '辨識中'), done: '完成', cancelled: '已取消', error: '錯誤', interrupted: '中斷（重啟前未完成）' }[j.status] || j.status;
    const el = h(`<div class="job">
      <div><div class="name"><a href="#/review/${j.id}">${esc(j.name || j.id)}</a> <span class="badge ${eb[1]}">${eb[0]}</span>${j.privacy === 'strict' && !j.blind ? ' <span class="badge gray">強化遮蔽</span>' : ''}${j.event || j.template_sel ? ` <span class="badge gray" title="${esc(j.template_sel || '')}">${esc(j.event || templateLabel(j.template_sel))}</span>` : ''}</div>
        <div class="meta">${fmtTime(j.created_at)} · ${p.total} 張${j.model && !j.blind && j.engine !== 'local' ? ' · ' + esc(j.model.replace('google/', '')) : ''}${t.cost_usd && !j.blind ? ' · ' + fmtUSD(t.cost_usd) : ''}</div></div>
      <div><div class="bar"><i class="${j.status === 'error' ? 'red' : ''}" style="width:${pct}%"></i></div><div class="stage">${j.status === 'running' ? '<span class="spin"></span>' : ''}${esc(stLabel)} · ${p.done}/${p.total}</div></div>
      <div class="small">${t.rejected ? `<span class="pill bad">拒收 ${t.rejected}</span> ` : ''}${t.other_event ? `<span class="pill warn" title="這些頁看起來是別場法會的表，請移到該場的批次">其中 ${t.other_event} 張屬別場法會</span> ` : ''}${t.errors ? `<span class="pill bad">錯誤 ${t.errors}</span> ` : ''}${t.needs_review ? `<span class="pill warn">待覆核 ${t.needs_review}</span> ` : ''}${t.confirmed ? `<span class="pill ok">已確認 ${t.confirmed}</span>` : ''}${p.done && !t.needs_review && !t.rejected && j.status === 'done' && !t.confirmed ? '<span class="pill ok">全部通過</span>' : ''}</div>
      <div class="row" style="gap:6px"><button class="btn sm" data-a="toggle">${jobsExpanded === j.id ? '收合' : '明細'}</button><a class="btn sm blue" href="#/review/${j.id}">覆核</a>
        ${j.status === 'running' || j.status === 'queued' ? '<button class="btn sm danger" data-a="cancel">取消</button>' : `${t.errors ? `<button class="btn sm" data-a="retry" title="把錯誤的頁（例如配額用盡 429、逾時）在這個批次裡重新辨識">重試錯誤 ${t.errors}</button>` : ''}<button class="btn sm" data-a="rerun" title="用同一批（遮蔽後）影像跑另一個引擎，做同批盲測">重跑</button><button class="btn sm danger" data-a="del">刪除</button>`}</div></div>`);
    el.querySelector('[data-a=toggle]').onclick = () => { jobsExpanded = jobsExpanded === j.id ? null : j.id; loadJobs(); };
    const c = el.querySelector('[data-a=cancel]'); if (c) c.onclick = async () => { await api.post(`/api/jobs/${j.id}/cancel`); toast('已要求取消，將在目前這張完成後停止'); };
    const d = el.querySelector('[data-a=del]'); if (d) d.onclick = async () => { if (!confirm(`刪除批次「${j.name}」及其所有影像與結果？`)) return; await api.del(`/api/jobs/${j.id}`); toast('已刪除'); loadJobs(); refreshStatus(); };
    const r = el.querySelector('[data-a=rerun]'); if (r) r.onclick = () => rerunDialog(j);
    const rt = el.querySelector('[data-a=retry]'); if (rt) rt.onclick = async () => {
      rt.disabled = true;
      try {
        const res = await api.post(`/api/jobs/${j.id}/retry`);
        toast(`已重新排入 ${res.retried} 頁` + (res.missing.length ? `；${res.missing.length} 頁在存檔前就出錯、沒有影像，需重新上傳` : ''), 'ok');
        jobsExpanded = j.id; loadJobs();
      } catch (e) { toast(e.message, 'err'); rt.disabled = false; }
    };
    frag.appendChild(el);
    if (jobsExpanded === j.id) frag.appendChild(await jobDetail(j));
  }
  wrap.replaceChildren(frag);
}
async function jobDetail(j) {
  let d; try { d = await api.get(`/api/jobs/${j.id}`); } catch (e) { return h('<div></div>'); }
  const rows = d.records_detail.map(r => {
    const st = r.status === 'OK' ? (r.confirmed ? '<span class="pill ok">已確認</span>' : r.needs_review ? `<span class="pill warn">待覆核 ${r.flags} 項</span>` : '<span class="pill ok">全部通過</span>')
      : r.status === 'REJECTED' ? (r.other_event ? `<span class="pill warn" title="${esc(r.reason || '')}">別場法會</span>` : `<span class="pill bad" title="${esc(r.reason || '')}">拒收</span>`) : r.status === 'ERROR' ? `<span class="pill bad" title="${esc(r.reason || '')}">錯誤</span>` : r.status === 'running' ? '<span class="pill info"><span class="spin"></span>辨識中</span>' : '<span class="pill muted">排隊中</span>';
    const sum = r.status === 'OK' ? `${r.date || '—'} · ${fmtMoney(r.amount)} · ${esc(r.name1 || '—')}` : esc(r.reason || '');
    return `<a class="rec-progress" href="#/review/${j.id}/${r.rec_id}" style="color:inherit;padding:4px 0;border-bottom:1px solid var(--line2)"><span>${esc(r.file)}<span class="tiny" style="margin-left:8px">${sum}</span></span><span class="tiny">${r.elapsed_s ? r.elapsed_s + 's' : ''}</span><span class="st">${st}</span></a>`;
  }).join('');
  return h(`<div style="padding:6px 8px 14px 8px;background:#fafbfc;border-radius:8px;margin-bottom:8px">${rows || '<span class="muted small">無紀錄</span>'}${d.error ? `<div class="notice red" style="margin-top:8px">${esc(d.error)}</div>` : ''}</div>`);
}
function rerunDialog(j) {
  const opts = state.status.engines.filter(e => e.available);
  if (!opts.length) { toast('沒有可用的引擎', 'err'); return; }
  const pick = prompt(`用同一批影像重跑。可選引擎：${opts.map(e => e.id).join(' / ')}\n輸入引擎代號：`, opts.find(e => e.id !== j.engine)?.id || opts[0].id);
  if (!pick) return;
  if (!opts.find(e => e.id === pick)) { toast('無此引擎', 'err'); return; }
  const blind = confirm('要標記為盲測（覆核時不顯示引擎）嗎？');
  api.post(`/api/jobs/${j.id}/rerun`, { engine: pick, blind, privacy: pick === 'hybrid' ? 'strict' : (j.privacy || state.status.settings.privacy_level) })
    .then(nj => { toast(`已建立批次：${nj.name}`, 'ok'); jobsExpanded = nj.id; loadJobs(); })
    .catch(e => toast(e.message, 'err'));
}

// ═════════════════════════ 覆核 ═════════════════════════
async function viewReview(jid, rid) {
  const v = $('#view');
  if (!jid) {
    state.jobs = await api.get('/api/jobs');
    v.innerHTML = `<h1>覆核</h1><div class="sub">選擇批次。標紅欄位是系統沒把握的，請對照右側原件裁切確認；其餘欄位一鍵確認即可。</div>
      <div class="card"><table><tr><th>批次</th><th>引擎</th><th>張數</th><th>待覆核</th><th>已確認</th><th>拒收</th><th>狀態</th><th></th></tr>
      ${state.jobs.map(j => { const eb = ENGINE_BADGE[j.blind ? 'blind' : j.engine] || ['?', 'gray']; return `<tr class="clickable" onclick="location.hash='#/review/${j.id}'"><td><b>${esc(j.name || j.id)}</b><div class="tiny">${fmtTime(j.created_at)}</div></td><td><span class="badge ${eb[1]}">${eb[0]}</span></td><td>${j.progress.total}</td><td>${j.totals.needs_review ? `<span class="pill warn">${j.totals.needs_review}</span>` : '0'}</td><td>${j.totals.confirmed || 0}</td><td>${j.totals.rejected || 0}</td><td class="small">${esc({ done: '完成', running: '辨識中', queued: '排隊中', cancelled: '已取消', error: '錯誤', interrupted: '中斷' }[j.status] || j.status)}</td><td><a class="btn sm blue" href="#/review/${j.id}">開啟</a></td></tr>`; }).join('') || '<tr><td colspan="8" class="muted">尚無批次，請先到「辨識」建立。</td></tr>'}</table></div>`;
    return;
  }
  v.className = 'review-page';
  v.innerHTML = `<div class="review">
    <div class="panel list"><div class="ph"><a href="#/review" class="btn sm ghost" title="回批次列表">←</a><b id="rv-jobname" class="grow" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></b></div>
      <div class="ph chips" id="rv-chips"></div><div class="pb" id="rv-list"></div></div>
    <div class="panel viewer"><div class="ph" id="rv-toolbar"></div><div class="pb" id="rv-viewer"></div></div>
    <div class="panel fields"><div id="rv-summary" class="review-summary"></div><div class="pb" id="rv-fields"></div><div class="foot" id="rv-foot"></div></div>
  </div>`;
  state.rv.jid = jid; state.rv.rid = rid || null; state.rv.rec = null;
  await loadReviewJob();
  document.onkeydown = reviewKeys;
  state.poll = setInterval(async () => { const j = state.rv.job; if (j && (j.status === 'running' || j.status === 'queued')) await loadReviewJob(false); }, 2000);
}
async function loadReviewJob(pickFirst = true) {
  const j = await api.get(`/api/jobs/${state.rv.jid}`); state.rv.job = j;
  $('#rv-jobname').textContent = j.name || j.id; $('#rv-jobname').title = j.name || j.id;
  renderRecList();
  if (pickFirst && !state.rv.rid) {
    const first = j.records_detail.find(r => r.status === 'OK' && r.needs_review && !r.confirmed) || j.records_detail.find(r => r.status === 'OK') || j.records_detail[0];
    if (first) { state.rv.rid = first.rec_id; }
  }
  if (state.rv.rid && (!state.rv.rec || state.rv.rec.rec_id !== state.rv.rid)) await loadRecord();
  else if (!state.rv.rid) { $('#rv-viewer').innerHTML = '<div class="muted" style="padding:30px">此批次尚無紀錄</div>'; }
}
function renderRecList() {
  const j = state.rv.job; const f = state.rv.filter;
  const counts = { all: j.records_detail.length, review: j.records_detail.filter(r => r.status === 'OK' && r.needs_review && !r.confirmed).length, confirmed: j.records_detail.filter(r => r.confirmed).length, rejected: j.records_detail.filter(r => r.status === 'REJECTED' || r.status === 'ERROR').length };
  $('#rv-chips').innerHTML = [['all', '全部'], ['review', '待覆核'], ['confirmed', '已確認'], ['rejected', '拒收']].map(([k, l]) => `<span class="chip ${f === k ? 'sel' : ''}" data-k="${k}">${l} ${counts[k]}</span>`).join('');
  $$('#rv-chips .chip').forEach(c => c.onclick = () => { state.rv.filter = c.dataset.k; renderRecList(); });
  const list = $('#rv-list'); const frag = document.createDocumentFragment();   // 輪詢重繪時一次替換，不讓清單捲回頂端
  const rows = j.records_detail.filter(r => f === 'all' || (f === 'review' && r.status === 'OK' && r.needs_review && !r.confirmed) || (f === 'confirmed' && r.confirmed) || (f === 'rejected' && (r.status === 'REJECTED' || r.status === 'ERROR')));
  for (const r of rows) {
    const ico = r.status === 'OK' ? (r.confirmed ? '✅' : r.needs_review ? '🔶' : '🟢') : r.status === 'REJECTED' ? '⛔' : r.status === 'ERROR' ? '❌' : r.status === 'running' ? '⏳' : '·';
    const el = h(`<div class="rec ${r.rec_id === state.rv.rid ? 'sel' : ''}"><span class="ico">${ico}</span><div class="grow" style="min-width:0"><div class="fn" title="${esc(r.file)}">${esc(r.file)}</div><div class="sm">${r.status === 'OK' ? `${r.date || '—'} · ${fmtMoney(r.amount)}${r.name1 ? ' · ' + esc(r.name1) : ''}` : esc(r.reason || ST[r.status]?.[0] || r.status)}</div></div></div>`);
    el.onclick = () => { state.rv.rid = r.rec_id; nav(`#/review/${state.rv.jid}/${r.rec_id}`); };
    frag.appendChild(el);
  }
  list.replaceChildren(frag);
  if (!rows.length) list.innerHTML = '<div class="muted small" style="padding:14px">沒有符合的紀錄</div>';
}
async function loadRecord() {
  const { jid, rid } = state.rv;
  let rec; try { rec = await api.get(`/api/records/${jid}/${rid}`); } catch (e) { toast(e.message, 'err'); return; }
  state.rv.rec = rec; state.rv.focus = null;
  state.rv.draft = {}; state.rv.ill = new Set(rec.effective?.illegible || []);
  state.rv.tags = Object.fromEntries(Object.entries(rec.effective?.tags || {}).map(([k, ts]) => [k, new Set(ts)])); state.rv.tagOpen = null;
  if (rec.status === 'OK') for (const [k, f] of Object.entries(rec.fields)) state.rv.draft[k] = toDraft(rec.effective.values[k], f.type);
  renderRecList(); renderToolbar(); renderViewer(); renderFields();
  if (rec.status === 'OK') { const first = firstFlagged(); if (first) focusField(first, false); }
}
function toDraft(v, t) {
  if (t === 'checkbox') return !!v;
  if (v == null) return '';
  if (Array.isArray(v)) return v.join(' ');
  return String(v);
}
function fromDraft(v, t) {
  if (t === 'checkbox') return !!v;
  if (t === 'serial') return (String(v).match(/\d+/g) || []);   // 碼數依表單而異（內壇 10 碼、先修 4 碼），覆核者輸入的每段數字都保留
  if (t === 'digits' || t === 'cjk_num' || t === 'money') { const s = String(v).replace(/[^\d]/g, ''); return s === '' ? (t === 'cjk_num' ? 0 : null) : parseInt(s, 10); }
  const s = String(v).trim(); return s === '' ? null : s;
}
function firstFlagged() { const r = state.rv.rec; return Object.keys(r.fields).find(k => isFlagged(r.fields[k])) || null; }
function fileUrl(name) { return `/api/records/${state.rv.jid}/${state.rv.rid}/file/${name}`; }
function renderToolbar() {
  const r = state.rv.rec; const j = r.job; const tb = $('#rv-toolbar');
  const eb = ENGINE_BADGE[j.engine] || ['?', 'gray'];
  const idx = j.records.indexOf(r.rec_id);
  tb.innerHTML = `<b title="${esc(r.file)}" style="max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.file)}</b>
    <span class="badge ${eb[1]}">${eb[0]}${j.engine !== 'blind' && r.engine_detail?.name ? ' · ' + esc(String(r.engine_detail.name).replace('google/', '')) : ''}</span>
    ${r.template_version ? `<span class="pill muted" title="${esc(r.template || '')}">模板 ${esc(r.template_version)}</span>` : ''}
    ${r.elapsed_s ? `<span class="tiny">${r.elapsed_s}s${r.timing?.cloud ? `（雲端 ${r.timing.cloud}s）` : ''}</span>` : ''}
    ${r.cloud && j.engine !== 'blind' ? `<span class="tiny" title="供應端：${esc(r.cloud.provider || '')}">${fmtUSD(r.cloud.cost_usd)}${r.cloud.zdr ? ' · ZDR' : ''}${r.cloud.sync_only ? ' · 同步不落地' : ''}</span>` : ''}
    <span class="grow"></span>
    ${r.status === 'OK' ? `<button class="btn sm ${state.rv.boxes ? '' : 'ghost'}" id="btn-boxes" title="顯示／隱藏欄位框">${state.rv.boxes ? '隱藏框線' : '顯示框線'}</button>` : ''}
    ${r.privacy?.payload ? `<button class="btn sm" id="btn-payload" title="這就是實際送到雲端的影像（遮蔽後、只含欄位區域）">查看外送影像</button>` : ''}
    <button class="btn sm ghost" id="btn-prev" ${idx <= 0 ? 'disabled' : ''} title="上一張 (Alt+←)">‹</button><span class="tiny">${idx + 1}/${j.records.length}</span><button class="btn sm ghost" id="btn-next" ${idx >= j.records.length - 1 ? 'disabled' : ''} title="下一張 (Alt+→)">›</button>`;
  const bp = $('#btn-payload'); if (bp) bp.onclick = () => lightbox(fileUrl(r.privacy.payload), `實際外送影像 · ${r.privacy.payload_size?.join('×') || ''} px · 遮蔽：${(r.privacy.masked_labels || []).join('、')}`);
  const bb = $('#btn-boxes'); if (bb) bb.onclick = () => {
    state.rv.boxes = !state.rv.boxes; localStorage.setItem('rv-boxes', state.rv.boxes ? '1' : '0');
    $('#imgwrap')?.classList.toggle('no-ov', !state.rv.boxes); renderToolbar();
  };
  $('#btn-prev').onclick = () => stepRecord(-1); $('#btn-next').onclick = () => stepRecord(1);
}
function stepRecord(d) {
  const j = state.rv.rec.job; const i = j.records.indexOf(state.rv.rid) + d;
  if (i < 0 || i >= j.records.length) return;
  state.rv.rid = j.records[i]; nav(`#/review/${state.rv.jid}/${state.rv.rid}`);
}
function renderViewer() {
  const r = state.rv.rec; const vw = $('#rv-viewer');
  if (r.status !== 'OK') {
    vw.innerHTML = `<div style="padding:30px;max-width:640px"><div class="notice red"><b>${r.status === 'REJECTED' ? '拒收' : '處理錯誤'}</b><div style="margin-top:6px">${esc(r.reason || '')}</div>${r.hint ? `<div class="small" style="margin-top:8px">${esc(r.hint)}</div>` : ''}</div>${r.status === 'REJECTED' ? '<div class="tiny" style="margin-top:10px">拒收的影像不會留存於系統（避免未遮蔽的身分證字號落地）。修正掃描後請重新上傳。</div>' : ''}</div>`;
    $('#rv-fields').innerHTML = ''; $('#rv-summary').innerHTML = ''; $('#rv-foot').innerHTML = ''; return;
  }
  // 以 id 找模板：同表種的不同版本共用名稱但 ROI 不同（例：先修法會認捐表 A/B 版）
  const tpl = state.templates.find(t => t.id === r.template_id) || state.templates.find(t => t.name === r.template) || state.templates[0];
  const [W, H] = r.image_size; const a = r.align; const m = (u, v) => [a.table_x[0] + u * a.table_w, a.y_top + v * a.y_unit];
  const pct = (x, tot) => (x / tot * 100).toFixed(3) + '%';
  let ovs = '';
  for (const [k, f] of Object.entries(r.fields)) {
    const roi = tpl.fields[k]; if (!roi || f.status === 'out_of_frame') continue;
    const [x1, y1] = m(roi.u1, roi.v1), [x2, y2] = m(roi.u2, roi.v2);
    ovs += `<div class="ov ${stClass(f)}" data-k="${k}" style="left:${pct(x1, W)};top:${pct(y1, H)};width:${pct(x2 - x1, W)};height:${pct(y2 - y1, H)}" title="${esc(f.label)}"><span class="tag">${esc(f.label)}</span></div>`;
  }
  for (const [k, b] of Object.entries(r.privacy?.masked_boxes || {})) {
    const lab = tpl.fields[k]?.label || k;
    ovs += `<div class="ov mask" style="left:${pct(b[0], W)};top:${pct(b[1], H)};width:${pct(b[2] - b[0], W)};height:${pct(b[3] - b[1], H)}" title="已遮蔽：${esc(lab)}"><span class="tag">已遮蔽 ${esc(lab)}</span></div>`;
  }
  vw.innerHTML = `<div class="imgwrap ${state.rv.boxes ? '' : 'no-ov'}" id="imgwrap"><img src="${fileUrl(r.image)}" alt="${esc(r.file)}" style="width:min(100%, ${W}px)">${ovs}</div>`;
  $$('#imgwrap .ov[data-k]').forEach(o => o.onclick = () => focusField(o.dataset.k, true));
}
function renderFields() {
  const r = state.rv.rec; const wrap = $('#rv-fields'); wrap.innerHTML = '';
  const flagged = Object.entries(r.fields).filter(([k, f]) => isFlagged(f));
  const rv = r.review || {};
  $('#rv-summary').innerHTML = `<div class="row center" style="gap:8px">${rv.confirmed ? `<span class="pill ok">已確認</span><span class="tiny">${esc(rv.by || '')} ${fmtTime(rv.at)}${rv.changed?.length ? ` · 修正 ${rv.changed.length} 欄` : ''}</span>` : flagged.length ? `<span class="pill bad">請確認 ${flagged.length} 項</span>` : '<span class="pill ok">全部通過 · 請按確認</span>'}</div>
    ${flagged.length ? `<div class="need">${flagged.map(([k, f]) => `<a href="javascript:void 0" data-k="${k}">${esc(f.label)}</a>`).join('')}</div>` : ''}
    ${r.flags?.length ? `<details class="flags"><summary>系統旗標 ${r.flags.length} 則</summary>${r.flags.map(x => `<div class="flag">⚑ ${esc(x)}</div>`).join('')}</details>` : ''}`;
  $$('#rv-summary a[data-k]').forEach(a => a.onclick = () => focusField(a.dataset.k, true));
  const used = new Set();
  const groups = GROUPS.map(g => ({ ...g, keys: g.keys.filter(k => r.fields[k] && used.add(k)) })).filter(g => g.keys.length);
  const rest = Object.keys(r.fields).filter(k => !used.has(k)); if (rest.length) groups.push({ title: '其他欄位', keys: rest });
  for (const g of groups) {
    const el = h(`<div class="fgroup" data-g="${g.title}"><h4>${esc(g.title)}</h4></div>`);
    for (const k of g.keys) el.appendChild(fieldRow(k, r.fields[k]));
    if (g.composite) { const c = h('<div class="composite"></div>'); c.dataset.c = g.composite; el.appendChild(c); }
    wrap.appendChild(el);
  }
  wrap.appendChild(h(`<div class="fgroup"><h4>身分證字號</h4><div class="tiny">依信服部要求：<b>不辨識、不儲存</b>。影像存檔時已遮蔽該區域（畫面上斜線區）。</div></div>`));
  updateComposites();
  $('#rv-foot').innerHTML = `<input type="text" id="reviewer" placeholder="覆核者（選填）" value="${esc(state.rv.reviewer)}" style="max-width:130px">
    <button class="btn sm" id="btn-draft" title="儲存但不標記為已確認">儲存草稿</button><span class="grow"></span>
    <button class="btn primary" id="btn-confirm" title="⌘/Ctrl + Enter">${rv.confirmed ? '重新確認' : '確認此筆'} → 下一張</button>`;
  $('#reviewer').onchange = e => { state.rv.reviewer = e.target.value; localStorage.setItem('reviewer', e.target.value); };
  $('#btn-draft').onclick = () => saveReview(false); $('#btn-confirm').onclick = () => saveReview(true);
}
const ILL = '__ILLEGIBLE__';
function fieldRow(k, f) {
  const [lab, cls] = ST[f.status] || [f.status, 'bad'];
  const flagged = isFlagged(f); const d = state.rv.draft[k]; const ill = state.rv.ill.has(k);
  const orig = f.value; const changed = !ill && !sameVal(k, f);
  let input;
  if (ill) input = `<input type="text" data-k="${k}" value="" disabled placeholder="（無法辨識）">`;
  else if (f.type === 'checkbox') input = `<button class="toggle ${d ? 'on' : ''}" data-k="${k}" title="切換勾選"></button><span class="small">${d ? '已勾選' : '未勾選'}</span>`;
  else if (f.type === 'digits' || f.type === 'cjk_num' || f.type === 'money') input = `<input type="text" inputmode="numeric" data-k="${k}" value="${esc(d)}" class="${changed ? 'changed' : ''}" placeholder="${f.type === 'cjk_num' ? '0' : '空白'}" style="max-width:110px">${f.type === 'cjk_num' ? '<span class="tiny">原件為國字大寫，這裡填數字</span>' : ''}`;
  else input = `<input type="text" data-k="${k}" value="${esc(d)}" class="${changed ? 'changed' : ''}" placeholder="${f.status === 'masked' ? '雲端未讀，請看左側原件填寫' : f.type === 'serial' ? '多個編號以空格分隔' : '空白'}">`;
  const cand = f.candidates && f.candidates.length > 1 ? `<span title="各讀取結果">候選：${f.candidates.map(c => esc(String(c).replace(/^"|"$/g, ''))).join(' / ')}</span>` : '';
  const conf = f.confidence == null ? '' : `信心 ${f.confidence}`;
  const eng = f.engine === 'local' ? '<span class="pill local" style="background:var(--green-bg);color:var(--green)">地端</span>' : '';
  input += `<button class="btn sm ill-btn ${ill ? 'on' : 'ghost'}" title="人工也無法辨識：匯出標示（無法辨識），評測時不計入精準度">${ill ? '✕ 無法辨識' : '無法辨識'}</button>`;
  const tags = state.rv.tags[k] || new Set(); const open = state.rv.tagOpen === k;
  input += `<button class="btn sm tag-btn ${tags.size ? 'on' : 'ghost'}" title="填寫方式異常（可複選）：值仍填填寫者原意，評測時另分組統計">標記${tags.size ? ' ' + tags.size : ''}${open ? ' ▴' : ' ▾'}</button>`;
  const shown = Object.entries(state.status.review_tags || {}).filter(([t]) => open || tags.has(t));
  const tagRow = shown.length ? `<div class="tags">${shown.map(([t, lab]) => `<button class="chip ${tags.has(t) ? 'on' : ''}" data-t="${t}">${esc(lab)}</button>`).join('')}</div>` : '';
  const el = h(`<div class="frow ${flagged ? 'flag' : ''} ${ill ? 'ill' : ''}" data-k="${k}">
    <div class="lab">${esc(f.label)}${eng}<span class="k">${k}</span></div>
    <div class="val">${input}</div>
    ${tagRow}
    ${f.crop ? `<div class="crop"><img src="${fileUrl(f.crop)}" alt="" title="點擊放大"></div>` : ''}
    <div class="st"><span class="pill ${cls}">${lab}</span>${conf ? `<span>${conf}</span>` : ''}${f.glyphs != null ? `<span title="影像上數到的連通元件數">字數 ${f.glyphs}</span>` : ''}${cand}${changed ? `<span style="color:var(--blue)">已修改（辨識值：${esc(showVal(orig))}）</span>` : ''}${ill ? `<span style="color:var(--amber)">已標為無法辨識（辨識值：${esc(showVal(orig))}）</span>` : ''}</div></div>`);
  const img = el.querySelector('.crop img'); if (img) img.onclick = () => lightbox(img.src, f.label);
  el.querySelector('.ill-btn').onclick = () => { state.rv.ill.has(k) ? state.rv.ill.delete(k) : state.rv.ill.add(k); refreshRow(k); };
  el.querySelector('.tag-btn').onclick = () => { const prev = state.rv.tagOpen; state.rv.tagOpen = prev === k ? null : k; refreshRow(k); if (prev && prev !== k) refreshRow(prev); };
  el.querySelectorAll('.tags .chip').forEach(c => c.onclick = () => {
    if (state.rv.tagOpen !== k) { state.rv.tagOpen = k; return refreshRow(k); }   // 收合時點已選標記 → 先展開
    const ts = state.rv.tags[k] ||= new Set(); ts.has(c.dataset.t) ? ts.delete(c.dataset.t) : ts.add(c.dataset.t); refreshRow(k);
  });
  const tg = el.querySelector('.toggle'); if (tg) tg.onclick = () => { state.rv.draft[k] = !state.rv.draft[k]; refreshRow(k); };
  const inp = el.querySelector('input:not([disabled])'); if (inp) { inp.oninput = () => { state.rv.draft[k] = inp.value; inp.classList.toggle('changed', !sameVal(k, f)); updateComposites(); }; inp.onfocus = () => focusField(k, false, true); }
  return el;
}
function showVal(v) { if (v == null || v === '' || (Array.isArray(v) && !v.length)) return '（空白）'; if (v === true) return '已勾選'; if (v === false) return '未勾選'; return Array.isArray(v) ? v.join(' ') : String(v); }
function sameVal(k, f) { const a = fromDraft(state.rv.draft[k], f.type), b = f.value; return JSON.stringify(norm(a)) === JSON.stringify(norm(b)); }
function norm(v) { if (v == null || v === '') return null; if (Array.isArray(v)) return v.slice().sort(); if (typeof v === 'string') return v.replace(/\s+/g, ''); return v; }
function refreshRow(k) { const r = state.rv.rec; const old = $(`.frow[data-k="${k}"]`); const nu = fieldRow(k, r.fields[k]); old.replaceWith(nu); updateComposites(); }
function updateComposites() {
  const d = state.rv.draft; const g = k => fromDraft(d[k] ?? '', state.rv.rec.fields[k]?.type || 'digits');
  const anyIll = ks => ks.some(k => state.rv.ill.has(k));
  const dc = $('.composite[data-c=date]'); if (dc && anyIll(['date_year', 'date_month', 'date_day'])) dc.innerHTML = '<b style="color:var(--amber)">日期含無法辨識欄位</b>';
  else if (dc) { const y = g('date_year'), m = g('date_month'), dd = g('date_day'); const ok = y != null && m >= 1 && m <= 12 && dd >= 1 && dd <= 31; dc.innerHTML = `<span>民國 ${y ?? '—'} 年 ${m ?? '—'} 月 ${dd ?? '—'} 日</span><b style="color:${ok ? 'inherit' : 'var(--red)'}">${ok ? `${y + 1911}-${String(m).padStart(2, '0')}-${String(dd).padStart(2, '0')}` : '日期不完整'}</b>`; }
  const ac = $('.composite[data-c=amount]'); if (ac && anyIll(['amt_wan', 'amt_qian', 'amt_bai', 'amt_shi', 'amt_yuan'])) ac.innerHTML = '<b style="color:var(--amber)">金額含無法辨識欄位</b>';
  else if (ac) { const p = ['amt_wan', 'amt_qian', 'amt_bai', 'amt_shi', 'amt_yuan'].map(k => g(k) || 0); const tot = p[0] * 10000 + p[1] * 1000 + p[2] * 100 + p[3] * 10 + p[4]; ac.innerHTML = `<span>萬 ${p[0]} · 仟 ${p[1]} · 佰 ${p[2]} · 拾 ${p[3]} · 元 ${p[4]}</span><b>${fmtMoney(tot)}</b>`; }
}
function focusField(k, scrollImg, fromInput) {
  $$('.frow.focus').forEach(e => e.classList.remove('focus')); $$('.ov.focus').forEach(e => e.classList.remove('focus'));
  const row = $(`.frow[data-k="${k}"]`); const ov = $(`.ov[data-k="${k}"]`);
  if (row) { row.classList.add('focus'); if (!fromInput) { row.scrollIntoView({ block: 'center', behavior: 'smooth' }); const i = row.querySelector('input'); if (i) i.focus({ preventScroll: true }); } }
  if (ov) { ov.classList.add('focus'); if (scrollImg) ov.scrollIntoView({ block: 'center', behavior: 'smooth' }); }
  state.rv.focus = k;
}
async function saveReview(confirmed) {
  const r = state.rv.rec; const values = {}; const wasConfirmed = !!r.review?.confirmed;
  for (const [k, f] of Object.entries(r.fields)) values[k] = state.rv.ill.has(k) ? ILL : fromDraft(state.rv.draft[k] ?? '', f.type);
  if (confirmed) {
    const missing = Object.entries(r.fields).filter(([k, f]) => f.status === 'masked' && (values[k] == null || values[k] === '')).map(([k, f]) => f.label);
    if (missing.length && !confirm(`以下欄位雲端未辨識且尚未填寫：${missing.join('、')}\n仍要確認為空白嗎？`)) return;
  }
  try {
    const tags = Object.fromEntries(Object.entries(state.rv.tags).filter(([, ts]) => ts.size).map(([k, ts]) => [k, [...ts]]));
    const res = await api.put(`/api/records/${state.rv.jid}/${state.rv.rid}/review`, { values, confirmed, tags, reviewer: state.rv.reviewer });
    const nTag = Object.keys(res.review.tags || {}).length;
    toast((confirmed ? `已確認${res.changed.length ? `，修正 ${res.changed.length} 欄` : ''}` : '草稿已儲存') + (nTag ? `（異常標記 ${nTag} 欄）` : ''), 'ok');
    refreshStatus();
    if (confirmed) {
      const j = await api.get(`/api/jobs/${state.rv.jid}`); state.rv.job = j;
      const cur = j.records.indexOf(state.rv.rid);
      // 重新確認（例：補異常標記）時依序往下一張走，不跳去別處的待確認紀錄
      const nxt = wasConfirmed ? j.records_detail.slice(cur + 1).find(x => x.status === 'OK') : j.records_detail.slice(cur + 1).find(x => x.status === 'OK' && x.needs_review && !x.confirmed) || j.records_detail.find(x => x.status === 'OK' && x.needs_review && !x.confirmed) || j.records_detail.slice(cur + 1).find(x => x.status === 'OK' && !x.confirmed);
      if (nxt) { state.rv.rid = nxt.rec_id; nav(`#/review/${state.rv.jid}/${nxt.rec_id}`); } else { await loadRecord(); toast(wasConfirmed ? '已是這個批次最後一張' : '這個批次沒有其他待確認的紀錄了 🎉', 'ok'); }
    } else await loadRecord();
  } catch (e) { toast('儲存失敗：' + e.message, 'err'); }
}
function reviewKeys(e) {
  if (e.key === 'Escape') { $('#lightbox').hidden = true; return; }
  if (state.route.view !== 'review' || !state.rv.rec) return;
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); saveReview(true); }
  else if (e.altKey && e.key === 'ArrowLeft') { e.preventDefault(); stepRecord(-1); }
  else if (e.altKey && e.key === 'ArrowRight') { e.preventDefault(); stepRecord(1); }
}

// ═════════════════════════ 匯出 ═════════════════════════
async function viewExport() {
  state.jobs = await api.get('/api/jobs');
  const v = $('#view'); const ex = state.ex;
  if (!ex.jobs.size) state.jobs.filter(j => j.status === 'done').slice(0, 1).forEach(j => ex.jobs.add(j.id));
  v.innerHTML = `<h1>匯出</h1><div class="sub">已確認的紀錄以覆核值輸出；未確認者用辨識值並在「覆核狀態」欄標示。輸出不含身分證字號。CSV 為 UTF-8（含 BOM），Excel 可直接開啟。</div>
  <div class="grid2"><div class="card"><h2>選擇批次</h2><div id="ex-jobs">${state.jobs.map(j => `<label class="opt" style="padding:4px 0"><input type="checkbox" value="${j.id}" ${ex.jobs.has(j.id) ? 'checked' : ''}> <span>${esc(j.name || j.id)} <span class="tiny">${fmtTime(j.created_at)} · ${j.progress.total} 張 · 已確認 ${j.totals.confirmed || 0}</span></span></label>`).join('') || '<span class="muted">尚無批次</span>'}</div></div>
  <div class="card"><h2>範圍與格式</h2>
    <span class="field-label">範圍</span>
    <label class="opt"><input type="radio" name="scope" value="all" ${ex.scope === 'all' ? 'checked' : ''}> 全部（含拒收列，方便追蹤）</label>
    <label class="opt"><input type="radio" name="scope" value="ok" ${ex.scope === 'ok' ? 'checked' : ''}> 只有辨識成功的</label>
    <label class="opt"><input type="radio" name="scope" value="confirmed" ${ex.scope === 'confirmed' ? 'checked' : ''}> 只有人工已確認的（正式匯入建議）</label>
    <span class="field-label" style="margin-top:10px">格式</span>
    <label class="opt"><input type="radio" name="fmt" value="csv" ${ex.format === 'csv' ? 'checked' : ''}> CSV（Excel）</label>
    <label class="opt"><input type="radio" name="fmt" value="json" ${ex.format === 'json' ? 'checked' : ''}> JSON（系統串接）</label>
    <div style="margin-top:14px"><button class="btn primary" id="ex-dl">下載</button> <span class="tiny" id="ex-count"></span></div>
    <div class="tiny" style="margin-top:10px">信服部系統的匯入欄位格式確認後，可在此增加對應的欄位映射。</div></div></div>
  <div class="card"><h2>預覽（前 200 列）</h2><div class="table-wrap" id="ex-preview"><div class="muted small" style="padding:10px">載入中…</div></div></div>`;
  $$('#ex-jobs input').forEach(c => c.onchange = () => { c.checked ? ex.jobs.add(c.value) : ex.jobs.delete(c.value); preview(); });
  $$('input[name=scope]').forEach(r => r.onchange = () => { ex.scope = r.value; preview(); });
  $$('input[name=fmt]').forEach(r => r.onchange = () => ex.format = r.value);
  $('#ex-dl').onclick = () => { if (!ex.jobs.size) return toast('請先選批次', 'err'); location.href = `/api/export?jobs=${[...ex.jobs].join(',')}&format=${ex.format}&scope=${ex.scope}`; };
  async function preview() {
    const p = $('#ex-preview'); if (!ex.jobs.size) { p.innerHTML = '<div class="muted small" style="padding:10px">請選擇批次</div>'; return; }
    const d = await api.get(`/api/export/preview?jobs=${[...ex.jobs].join(',')}&scope=${ex.scope}`);
    $('#ex-count').textContent = `共 ${d.total} 列`;
    const cols = d.columns.filter(c => !['系統旗標', '萬', '仟', '佰', '拾', '元', '拒收原因'].includes(c));
    p.innerHTML = `<table><tr>${cols.map(c => `<th class="nowrap">${esc(c)}</th>`).join('')}</tr>${d.rows.map(r => `<tr>${cols.map(c => `<td class="nowrap small">${esc(r[c])}</td>`).join('')}</tr>`).join('') || '<tr><td class="muted">沒有資料</td></tr>'}</table>`;
  }
  preview();
}

// ═════════════════════════ 評測 ═════════════════════════
async function viewEval() {
  const v = $('#view'); const ev = state.ev;
  [state.jobs, ev.gts] = await Promise.all([api.get('/api/jobs'), api.get('/api/gt')]);
  if (!ev.jobs.size) state.jobs.filter(j => j.status === 'done').slice(0, 2).forEach(j => ev.jobs.add(j.id));
  v.innerHTML = `<h1>評測：地端 vs 雲端</h1><div class="sub">同一批樣本、同一套欄位規則，四個指標並排：精準度（含靜默錯誤）、需覆核比例、速度、成本。基準可用人工登錄的真值檔，或直接用覆核確認後的值。</div>
  <div class="grid2">
    <div class="card"><h2>比對基準</h2>
      <label class="opt"><input type="radio" name="gt" value="review" ${ev.gt === 'review' ? 'checked' : ''}> <span><b>覆核確認值</b> — 不需另備真值檔；只計算已確認的紀錄</span></label>
      ${ev.gts.map(g => `<label class="opt" style="margin-top:6px"><input type="radio" name="gt" value="${esc(g.name)}" ${ev.gt === g.name ? 'checked' : ''}> <span><b>${esc(g.name)}</b> <span class="tiny">${g.records} 筆 · ${g.mtime}</span> <a href="javascript:void 0" class="tiny" data-delgt="${esc(g.name)}">刪除</a></span></label>`).join('')}
      <hr><div class="row center wrap" style="gap:8px"><input type="file" id="gtfile" accept=".csv,.json,.tsv,.txt" hidden><button class="btn sm" id="gt-upload">上傳真值檔（CSV / JSON）</button><a class="btn sm" href="/api/gt/template.csv">下載 CSV 範本</a></div>
      <div class="tiny" style="margin-top:8px">CSV 第一列為欄名：檔名、民國年、月、日、原樂捐表編號、內壇類別（填 18/17/16/15/其它）、其它內容、功德主姓名1、功德主姓名2、燄口齋堂數、外壇功德主、自由樂捐總額、捐款人姓名。以「檔名」對應影像（副檔名可省略）。空白格 = 原件空白；人也讀不出的欄位填 <b>?</b> 或「無法辨識」（不計入精準度，引擎若未標記則列為警示）。填寫方式異常可加一欄「異常標記」，格式 <code>欄位:標記,標記;欄位:標記</code>（例 <code>萬:非標準格式;姓名1:塗改</code>；標記：${Object.values(state.status.review_tags || {}).join('、')}），值仍填填寫者原意。也接受 tests/gt.json 格式。</div></div>
    <div class="card"><h2>要比較的批次</h2><div id="ev-jobs">${state.jobs.filter(j => j.status !== 'queued').map(j => { const eb = ENGINE_BADGE[j.engine] || ['?', 'gray']; return `<label class="opt" style="padding:4px 0"><input type="checkbox" value="${j.id}" ${ev.jobs.has(j.id) ? 'checked' : ''}> <span>${esc(j.name || j.id)} <span class="badge ${eb[1]}">${eb[0]}</span> <span class="tiny">${fmtTime(j.created_at)} · ${j.progress.total} 張 · 已確認 ${j.totals.confirmed || 0}</span></span></label>`; }).join('') || '<span class="muted">尚無批次</span>'}</div>
      <div style="margin-top:12px"><button class="btn primary" id="ev-run">計算</button> <span class="tiny">提示：在「辨識」頁對同一批次按「重跑」，即可用另一個引擎產生可並排比較的批次。</span></div></div></div>
  <div id="ev-result"></div>`;
  $$('input[name=gt]').forEach(r => r.onchange = () => ev.gt = r.value);
  $$('#ev-jobs input').forEach(c => c.onchange = () => c.checked ? ev.jobs.add(c.value) : ev.jobs.delete(c.value));
  $$('[data-delgt]').forEach(a => a.onclick = async () => { if (!confirm('刪除此真值檔？')) return; await api.del(`/api/gt/${a.dataset.delgt}`); viewEval(); });
  $('#gt-upload').onclick = () => $('#gtfile').click();
  $('#gtfile').onchange = async () => { const f = $('#gtfile').files[0]; if (!f) return; const fd = new FormData(); fd.append('file', f); try { const r = await api.form('/api/gt', fd); toast(`已匯入 ${r.records} 筆真值`, 'ok'); ev.gt = r.name; viewEval(); } catch (e) { toast(e.message, 'err'); } };
  $('#ev-run').onclick = runEval;
  if (ev.result) renderEval(ev.result);
}
async function runEval() {
  const ev = state.ev; if (!ev.jobs.size) return toast('請選擇批次', 'err');
  const r = await api.get(`/api/eval?jobs=${[...ev.jobs].join(',')}&gt=${encodeURIComponent(ev.gt)}`); ev.result = r; renderEval(r);
}
function renderEval(res) {
  const wrap = $('#ev-result'); const J = res.jobs; if (!J.length) { wrap.innerHTML = '<div class="notice">沒有可評測的批次</div>'; return; }
  const s = state.status.settings;
  const card = (t, v, sub, cls = '') => `<div class="metric ${cls}"><div class="h">${t}</div><div class="v">${v}</div><div class="s">${sub}</div></div>`;
  const pct = x => x == null ? '—' : x + '%';
  let html = `<div class="card"><div class="row center"><h2 style="margin:0">結果</h2><span class="tiny" style="margin-left:10px">基準：${res.mode === 'gt' ? '真值檔 ' + esc(res.gt) : '覆核確認值'}</span></div>
  <div class="cmp" style="grid-template-columns:repeat(${J.length},1fr)">${J.map(m => {
    const eb = ENGINE_BADGE[m.engine] || ['?', 'gray'];
    return `<div><div class="row center" style="gap:8px;margin:10px 0"><b>${esc(m.name || m.job_id)}</b><span class="badge ${eb[1]}">${eb[0]}</span>${m.privacy && m.engine !== 'local' ? `<span class="pill muted">${m.privacy === 'strict' ? '強化遮蔽' : '標準遮蔽'}</span>` : ''}<span class="tiny">${m.n_ok}/${m.n_records} 張成功${m.n_rejected ? `・拒收 ${m.n_rejected}` : ''}${m.n_error ? `・錯誤 ${m.n_error}` : ''}</span></div>
      <div class="metric-grid">
        ${card('精準度（欄位級）', pct(m.accuracy), m.fields_total ? `${m.correct}/${m.fields_total} 欄位正確 · 比對 ${m.matched} 張${m.illegible ? ` · 另 ${m.illegible} 欄人工無法辨識（不計）` : ''}${m.accuracy_excl_overflow != null ? ` · 排除超出格線 ${m.accuracy_excl_overflow}%` : ''}` : '沒有可比對的基準（請先覆核確認或上傳真值檔）', m.accuracy == null ? '' : m.accuracy >= 98 ? 'good' : m.accuracy >= 90 ? 'warn' : 'bad')}
        ${card('靜默錯誤', m.fields_total ? m.wrong_silent : '—', m.fields_total ? `答錯又沒被攔下 · 另有 ${m.wrong_flagged} 個錯誤已標記待覆核（${pct(m.silent_rate)} 靜默率）` : '', m.fields_total ? (m.wrong_silent === 0 ? 'good' : 'bad') : '')}
        ${card('需人工複核比例', pct(m.review_rate), `${m.records_need_review}/${m.n_ok} 張有待確認欄位 · 欄位級 ${pct(m.field_flag_rate)}（${m.fields_flagged}/${m.fields_all}）`)}
        ${card('速度', m.mean_elapsed_s != null ? m.mean_elapsed_s + ' 秒/張' : '—', `中位數 ${m.median_elapsed_s ?? '—'} 秒 · 批次吞吐約 ${m.throughput_per_hour ?? '—'} 張/小時${m.wall_s ? ` · 全批 ${m.wall_s} 秒` : ''}`)}
        ${card('成本', m.engine === 'local' ? 'NT$ 0 API' : `NT$ ${m.cost_per_form_twd}/張`, m.engine === 'local' ? '地端主機 + 維護人力另計' : m.engine === 'docai' ? `本批 US$${m.cost_usd} · 按讀計費（US$1.5／千讀）· 年 ${(s.annual_volume || 13000).toLocaleString()} 張約 NT$ ${m.annual_twd.toLocaleString()}（匯率 ${s.usd_twd}）` : `本批 US$${m.cost_usd} · ${m.tokens.prompt.toLocaleString()} 入 / ${m.tokens.completion.toLocaleString()} 出 tokens · 年 ${(s.annual_volume || 13000).toLocaleString()} 張約 NT$ ${m.annual_twd.toLocaleString()}（匯率 ${s.usd_twd}）`)}
        ${card('安全性', m.engine === 'local' ? '資料不離機' : `外送 ${m.sent_to_cloud} 張`, m.engine === 'local' ? '看主機安全、備份與更新維護' : `身分證字號一律遮蔽${m.privacy === 'strict' ? '、姓名遮蔽' : ''} · ${m.engine === 'docai' ? 'Google 同步呼叫、不落地' : 'ZDR 路由'} · 供應端：${(m.providers || []).join('、') || '—'}`)}
        ${card('覆核修正', m.confirmed ? m.corrected_fields : '—', m.confirmed ? `${m.confirmed} 張已確認，人工共修正 ${m.corrected_fields} 個欄位` : '尚未有已確認的紀錄')}
      </div></div>`; }).join('')}</div></div>`;
  const allFields = {}; J.forEach(m => Object.entries(m.per_field).forEach(([k, pf]) => allFields[k] = pf.label));
  if (Object.keys(allFields).length) {
    html += `<div class="card"><h2>各欄位正確率</h2><div class="table-wrap"><table><tr><th>欄位</th>${J.map(m => `<th>${esc(m.name || m.job_id)}</th>`).join('')}</tr>
      ${Object.entries(allFields).map(([k, lab]) => `<tr><td>${esc(lab)}<div class="tiny">${k}</div></td>${J.map(m => { const pf = m.per_field[k]; if (!pf) return '<td class="muted">—</td>'; const illTxt = `${pf.illegible ? ` · 無法辨識 ${pf.illegible}` : ''}${pf.warn ? ` · <span class="errkind flagged">⚠ 警示 ${pf.warn}</span>` : ''}`; if (pf.accuracy == null) return `<td><span class="tiny">${illTxt.slice(3)}</span></td>`; const c = pf.accuracy >= 99 ? 'var(--green)' : pf.accuracy >= 90 ? 'var(--amber)' : 'var(--red)'; return `<td><div class="row center" style="gap:8px"><b style="color:${c};min-width:52px">${pf.accuracy}%</b><div class="bar mini grow" style="max-width:160px"><i style="width:${pf.accuracy}%;background:${c}"></i></div><span class="tiny">${pf.correct}/${pf.n}${pf.silent ? ` · <span class="errkind silent">靜默 ${pf.silent}</span>` : ''}${pf.flagged ? ` · 已標記 ${pf.flagged}` : ''}${illTxt}</span></div></td>`; }).join('')}</tr>`).join('')}</table></div></div>`;
  }
  const allTags = {}; J.forEach(m => Object.entries(m.per_tag || {}).forEach(([t, pt]) => allTags[t] = pt.label));
  if (Object.keys(allTags).length > 1 || !allTags.__clean__ && Object.keys(allTags).length) {
    const order = ['__clean__', ...Object.keys(state.status.review_tags || {})].filter(t => allTags[t]);
    html += `<div class="card"><h2>依填寫狀況</h2><div class="tiny" style="margin-bottom:8px">依覆核者的異常標記分組（一欄可同時屬於多組）。<b>攔截率</b>＝該組欄位中引擎沒有「有把握」作答、而是標記待覆核的比例（含人工也讀不出的）——異常填寫時，攔下比猜對更重要。超出格線的字在裁切框外，引擎看不到，偏向模板 ROI 問題。</div><div class="table-wrap"><table><tr><th>填寫狀況</th>${J.map(m => `<th>${esc(m.name || m.job_id)}</th>`).join('')}</tr>
      ${order.map(t => `<tr><td>${esc(allTags[t])}</td>${J.map(m => { const pt = (m.per_tag || {})[t]; if (!pt) return '<td class="muted">—</td>';
        const c = pt.accuracy == null ? 'var(--muted)' : pt.accuracy >= 99 ? 'var(--green)' : pt.accuracy >= 90 ? 'var(--amber)' : 'var(--red)';
        return `<td><b style="color:${c}">${pct(pt.accuracy)}</b> <span class="tiny">${pt.correct}/${pt.n}${pt.silent ? ` · <span class="errkind silent">靜默 ${pt.silent}</span>` : ''}${pt.illegible ? ` · 無法辨識 ${pt.illegible}` : ''}${t !== '__clean__' ? ` · 攔截率 <b>${pct(pt.catch_rate)}</b>（${pt.caught}/${pt.total}）` : ''}</span></td>`; }).join('')}</tr>`).join('')}</table></div></div>`;
  }
  const errs = J.flatMap(m => m.errors.map(e => ({ ...e, job: m.name || m.job_id })));
  if (errs.length) html += `<div class="card"><h2>錯誤清單（${errs.length}）</h2><div class="table-wrap"><table><tr><th>類型</th><th>批次</th><th>檔名</th><th>欄位</th><th>基準值</th><th>辨識值</th><th>系統狀態</th><th>異常標記</th></tr>
    ${errs.map(e => `<tr><td class="errkind ${e.kind}">${e.kind === 'silent' ? '★ 靜默錯誤' : '已標記'}</td><td class="small">${esc(e.job)}</td><td class="small">${esc(e.file)}</td><td>${esc(e.label)}</td><td>${esc(e.want)}</td><td>${esc(e.got)}</td><td class="small">${esc((ST[e.status] || [e.status])[0])}</td><td class="small">${esc((e.tags || []).join('、'))}</td></tr>`).join('')}</table></div></div>`;
  const warns = J.flatMap(m => (m.warnings || []).map(e => ({ ...e, job: m.name || m.job_id })));
  if (warns.length) html += `<div class="card"><h2>⚠ 警示：人工無法辨識，引擎卻未標記（${warns.length}）</h2><div class="tiny" style="margin-bottom:8px">沒有正解可比，不計入精準度與靜默率；但引擎對人都讀不出的欄位給出「有把握」的答案（含判為空白），代表過度自信，值得留意。</div><div class="table-wrap"><table><tr><th>批次</th><th>檔名</th><th>欄位</th><th>辨識值</th><th>系統狀態</th><th>異常標記</th></tr>
    ${warns.map(e => `<tr><td class="small">${esc(e.job)}</td><td class="small">${esc(e.file)}</td><td>${esc(e.label)}</td><td>${esc(e.got)}</td><td class="small">${esc((ST[e.status] || [e.status])[0])}</td><td class="small">${esc((e.tags || []).join('、'))}</td></tr>`).join('')}</table></div></div>`;
  wrap.innerHTML = html;
}

// ═════════════════════════ 設定 ═════════════════════════
async function viewSettings() {
  const v = $('#view'); const s = await api.get('/api/settings'); const st = state.status;
  const eff = ['none', 'minimal', 'low', 'medium', 'high'];
  v.innerHTML = `<h1>設定</h1><div class="sub">目前執行的是 <span class="badge ${st.profile}">${esc(st.profile_label)}</span>。啟動時以 <code>python -m app --engine local|cloud|both</code> 決定版本。</div>
  <div class="grid2">
  <div class="card"><h2>地端引擎</h2><div class="kv">
    <b>狀態</b><span>${st.local.installed ? { cold: '未載入', loading: '載入中…', ready: `就緒（載入 ${st.local.load_s}s）`, error: '錯誤：' + esc(st.local.error || '') }[st.local.state] : esc(st.local.reason || '不可用')}</span>
    <b>模型</b><span>${esc(st.local.model)} · ${esc(st.local.device)}</span>
    <b>模板</b><span>${st.templates.map(t => `${esc(t.name)} <span class="pill muted">${esc(t.version)}</span>`).join('<br>')}<div class="tiny">新法會／新年度表單：到 <a href="#/templates">模板</a> 頁上傳樣本、複製既有模板校準，通過互撞測試後發佈。</div></span>
  </div></div>
  <div class="card"><h2>雲端引擎（OpenRouter）</h2>
    <div class="kv">
      <b>API 金鑰</b><span>${s.key_present ? `<span class="pill ok">已設定</span> 末四碼 ${esc(s.key_last4)} · 來源：${s.key_source === 'env' ? '環境變數 / .env' : '設定檔'}` : '<span class="pill bad">未設定</span>'} <button class="btn sm" id="chk-key">檢查金鑰</button><div id="key-info" class="tiny" style="margin-top:4px"></div></span>
      <b></b><span><div class="row" style="gap:6px"><input type="password" id="key-input" placeholder="貼上金鑰（只存在這台電腦的 data/settings.json，權限 600）" autocomplete="off"><button class="btn sm" id="key-save">儲存</button>${s.key_source === 'file' ? '<button class="btn sm danger" id="key-clear">移除</button>' : ''}</div><div class="tiny">建議金鑰名稱：${esc(s.cloud_key_name)}（在 OpenRouter 建立時設定額度上限）。</div></span>
    </div><hr>
    <div class="settings-grid">
      <label for="cloud_model">模型</label><div class="row" style="gap:6px"><input type="text" id="cloud_model" value="${esc(s.cloud_model)}"><button class="btn sm" id="load-models">清單</button></div>
      <div class="desc">預設 google/gemini-3.8-flash。清單只列出支援影像輸入與 JSON schema 的模型。</div>
      <label>零資料保留（ZDR）</label><div><button class="toggle ${s.cloud_zdr ? 'on' : ''}" data-s="cloud_zdr"></button></div>
      <div class="desc">只路由到承諾不保留提示與回應的端點（Google 走 Vertex 而非 AI Studio）。沒有符合端點時請求會失敗而不是降級。</div>
      <label>拒絕資料收集</label><div><button class="toggle ${s.cloud_data_collection === 'deny' ? 'on' : ''}" data-s="cloud_data_collection"></button></div>
      <div class="desc">排除可能將資料用於訓練或分析的供應端。</div>
      <label for="cloud_reasoning_effort">推理強度</label><select id="cloud_reasoning_effort">${eff.map(e => `<option ${s.cloud_reasoning_effort === e ? 'selected' : ''}>${e}</option>`).join('')}</select>
      <div class="desc">辨識是感知任務，low 通常足夠且較快較省；換模型時若不支援 none 請改回 low。</div>
      <label for="cloud_service_tier">服務等級</label><select id="cloud_service_tier">${['default', 'priority', 'flex'].map(v => `<option value="${v}" ${s.cloud_service_tier === v ? 'selected' : ''}>${{ default: 'default（標準）', priority: 'priority（快，較貴，無容量時自動退回標準）', flex: 'flex（慢，較便宜，無容量直接失敗）' }[v]}</option>`).join('')}</select>
      <div class="desc">OpenRouter <code>service_tier</code>：只影響路由優先序與計費，不影響辨識結果。</div>
      <label for="cloud_passes">預設讀取次數</label><input type="number" id="cloud_passes" min="1" max="3" value="${s.cloud_passes}">
      <label for="cloud_concurrency">同時處理張數</label><input type="number" id="cloud_concurrency" min="1" max="8" value="${s.cloud_concurrency}">
      <label for="cloud_timeout_s">逾時（秒）</label><input type="number" id="cloud_timeout_s" min="20" max="600" value="${s.cloud_timeout_s}">
      <label for="privacy_level">預設隱私等級</label><select id="privacy_level"><option value="standard" ${s.privacy_level === 'standard' ? 'selected' : ''}>標準（遮蔽身分證字號）</option><option value="strict" ${s.privacy_level === 'strict' ? 'selected' : ''}>強化（再遮蔽所有姓名欄）</option></select>
    </div></div>
  ${st.docai ? `<div class="card"><h2>Google Document AI</h2>
    <div class="kv">
      <b>憑證</b><span>${st.docai.installed ? '<span class="pill ok">已就緒</span>' : `<span class="pill bad">不可用</span> ${esc(st.docai.reason || '')}`} <button class="btn sm" id="chk-docai">測試連線</button><div id="docai-info" class="tiny" style="margin-top:4px"></div>
        <div class="tiny">使用 Google 應用程式預設憑證（<code>gcloud auth application-default login</code>），不收 API 金鑰、不存在設定檔。</div></span>
      <b>處理器</b><span><code style="word-break:break-all">${esc(s.docai_processor)}</code></span>
      <b>配額專案</b><span><code>${esc(s.docai_quota_project)}</code></span>
    </div><hr>
    <div class="settings-grid">
      <label for="docai_passes">預設讀取次數</label><input type="number" id="docai_passes" min="1" max="2" value="${s.docai_passes}">
      <div class="desc">2 讀＝原圖與對比強化各讀一次，不一致即送覆核；每讀 US$0.0015。</div>
      <label for="docai_language_hints">語言提示</label><input type="text" id="docai_language_hints" value="${esc(s.docai_language_hints)}" placeholder="空白＝不設，例 zh-Hant">
      <label for="docai_rpm">每分鐘請求上限</label><input type="number" id="docai_rpm" min="0" max="6000" value="${s.docai_rpm}">
      <div class="desc">所有批次共用。Document AI 線上處理配額以「每處理器類型、每區域、每分鐘」計，超過會回 429；請設在 Google Cloud 主控台「配額」頁顯示的上限以下。每張頁數 × 讀取次數都算一次。0＝不限。</div>
      <label for="google_timeout_s">逾時（秒）</label><input type="number" id="google_timeout_s" min="10" max="300" value="${s.google_timeout_s}">
      <div class="desc">處理器版本與配額專案固定於程式設定（<code>app/config.py</code>），不在此修改：版本變動會讓評測結果無法比較。</div>
    </div></div>` : ''}
  <div class="card"><h2>成本與評測參數</h2><div class="settings-grid">
    <label for="usd_twd">美元匯率</label><input type="number" id="usd_twd" step="0.1" value="${s.usd_twd}">
    <label for="annual_volume">年度張數</label><input type="number" id="annual_volume" value="${s.annual_volume}">
    <div class="desc">用於評測頁的年成本推估（信服部每年約 13,000 筆）。</div></div></div>
  <div class="card"><h2>資料保存</h2><div class="settings-grid">
    <label for="retention_days">自動刪除（天）</label><input type="number" id="retention_days" min="0" value="${s.retention_days}">
    <div class="desc">啟動時刪除超過天數的批次（0 = 不自動刪）。樣本僅供測試，測試完成後應清除。</div>
    <label>目前占用</label><div>${fmtBytes(st.disk_bytes)} · ${st.counts.jobs} 個批次 · ${st.counts.records} 張 <span class="tiny">（${esc(st.data_dir)}）</span></div>
    <label>清除全部</label><div><button class="btn danger" id="purge">刪除所有批次、影像、結果與真值檔</button></div></div></div>
  </div>
  <div class="row" style="margin-top:6px;gap:10px"><button class="btn primary" id="save-settings">儲存設定</button><span class="tiny">儲存後立即生效；執行中的批次沿用送出時的設定。</span></div>
  <div class="card" style="margin-top:16px"><h2>雲端外送內容說明（給信服部與資安審閱）</h2>
    <div class="step"><span class="n">1</span><div>影像先在地端對位到模板；對不上模板的影像直接拒收、不落地、不外送。</div></div>
    <div class="step"><span class="n">2</span><div>身分證字號區域塗灰後才存檔（任何引擎皆同）；強化模式再塗灰功德主姓名 1／2、外壇功德主、捐款人姓名。</div></div>
    <div class="step"><span class="n">3</span><div>外送的影像只裁到模板定義的欄位聯集範圍，表單其他區域不會離開電腦；覆核頁每一張都能看「實際外送影像」。</div></div>
    <div class="step"><span class="n">4</span><div>請求帶 <code>provider.zdr=true</code>、<code>data_collection=deny</code>，只路由到零保留、不收集資料的端點；回應只要求 JSON 轉寫，推理內容不回傳。</div></div>
    <div class="step"><span class="n">4b</span><div>Google Document AI：只用同步 <code>:process</code> 呼叫，影像以 base64 內嵌於請求、不經 <code>gs://</code>，Google 端只在記憶體處理不落地；本機不記錄回應內容。</div></div>
    <div class="step"><span class="n">5</span><div>本機只保存遮蔽後影像、欄位裁切、辨識結果與覆核值，依保存天數自動刪除，也可一鍵清除。</div></div></div>`;
  $$('.toggle[data-s]').forEach(t => t.onclick = () => t.classList.toggle('on'));
  $('#save-settings').onclick = async () => {
    const patch = {};
    for (const id of ['cloud_model', 'cloud_reasoning_effort', 'cloud_service_tier', 'cloud_passes', 'cloud_concurrency', 'cloud_timeout_s', 'privacy_level', 'usd_twd', 'annual_volume', 'retention_days', 'docai_passes', 'docai_language_hints', 'docai_rpm', 'google_timeout_s']) { const el = $('#' + id); if (el) patch[id] = el.value; }
    patch.cloud_zdr = $('.toggle[data-s=cloud_zdr]').classList.contains('on');
    patch.cloud_data_collection = $('.toggle[data-s=cloud_data_collection]').classList.contains('on') ? 'deny' : 'allow';
    try { await api.put('/api/settings', patch); toast('已儲存', 'ok'); await refreshStatus(); } catch (e) { toast(e.message, 'err'); }
  };
  $('#key-save').onclick = async () => { const k = $('#key-input').value.trim(); if (!k) return; try { await api.put('/api/settings', { openrouter_api_key: k }); $('#key-input').value = ''; toast('金鑰已儲存', 'ok'); await refreshStatus(); viewSettings(); } catch (e) { toast(e.message, 'err'); } };
  const kc = $('#key-clear'); if (kc) kc.onclick = async () => { await api.put('/api/settings', { openrouter_api_key: '' }); toast('已移除'); await refreshStatus(); viewSettings(); };
  $('#chk-key').onclick = async () => { const el = $('#key-info'); el.textContent = '檢查中…'; const r = await api.get('/api/cloud/key'); el.innerHTML = r.ok ? `<span style="color:var(--green)">有效</span> · 名稱：<b>${esc(r.label || '—')}</b> · 已用 US$${(r.usage ?? 0).toFixed ? (+r.usage).toFixed(3) : r.usage}${r.limit != null ? ` / 上限 US$${r.limit}` : ''}${r.credits_total != null ? ` · 帳戶額度 US$${r.credits_total}（已用 ${(+r.credits_used).toFixed(3)}）` : ''}` : `<span style="color:var(--red)">${esc(r.error)}</span>`; };
  const cd = $('#chk-docai'); if (cd) cd.onclick = async () => { const el = $('#docai-info'); el.textContent = '檢查中…'; const r = await api.get('/api/docai/check'); el.innerHTML = r.ok ? '<span style="color:var(--green)">憑證有效</span>（只取得 token，未呼叫計費 API）' : `<span style="color:var(--red)">${esc(r.error)}</span>`; await refreshStatus(); };
  $('#load-models').onclick = async () => {
    const b = $('#load-models'); b.disabled = true; b.textContent = '載入…';
    try { const ms = await api.get('/api/cloud/models'); const cur = $('#cloud_model').value;
      const sel = h(`<select id="cloud_model">${ms.map(m => `<option value="${esc(m.id)}" ${m.id === cur ? 'selected' : ''}>${esc(m.id)} — $${m.prompt.toFixed(2)}/$${m.completion.toFixed(2)} 每百萬 tokens</option>`).join('')}</select>`);
      if (!ms.find(m => m.id === cur)) sel.insertAdjacentHTML('afterbegin', `<option value="${esc(cur)}" selected>${esc(cur)}</option>`);
      $('#cloud_model').replaceWith(sel);
    } catch (e) { toast(e.message, 'err'); } finally { b.disabled = false; b.textContent = '清單'; }
  };
  $('#purge').onclick = async () => { if (prompt('這會刪除所有批次、影像、結果與真值檔，且無法復原。請輸入 DELETE 確認：') !== 'DELETE') return; try { await api.post('/api/purge', { confirm: 'DELETE' }); toast('已清除全部資料', 'ok'); await refreshStatus(); viewSettings(); } catch (e) { toast(e.message, 'err'); } };
}

boot();
