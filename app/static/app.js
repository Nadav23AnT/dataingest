const token = document.querySelector('meta[name=token]').content;
const $ = (id) => document.getElementById(id);
const fmt = (n) => Math.round(n || 0).toLocaleString('en-US');
const I18N = JSON.parse($('i18n').textContent);
const LANG = I18N.language, RTL = document.documentElement.dir === 'rtl';
// the English text is the key; a text with no translation is shown in English
const t = (text, vars) => (I18N.texts[text] || text).replace(/\{(\w+)\}/g, (all, k) => (!vars || vars[k] === undefined ? all : typeof vars[k] === 'number' ? fmt(vars[k]) : vars[k]));
const still = window.matchMedia('(prefers-reduced-motion: reduce)');

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { 'X-Token': token, 'Content-Type': 'application/json' } });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (e) { /* not JSON */ }
    throw new Error(msg);
  }
  return res.json();
}
const post = (path, body) => api(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined });

// the page is written in English: translate its texts, and place the elements of data-t sentences where the language wants them
document.querySelectorAll('[data-t]').forEach((e) => {
  const slots = Object.fromEntries([...e.querySelectorAll(':scope > [data-slot]')].map((x) => [x.dataset.slot, x]));
  e.replaceChildren(...t(e.dataset.t).split(/(\{\w+\})/).map((part) => slots[part.slice(1, -1)] || part));
  e.dataset.done = '1';
});
(function translatePage() {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walk.nextNode(); n; n = walk.nextNode()) {
    const text = n.data.trim();
    if (text && !n.parentElement.closest('[data-done],script,[translate=no]')) n.data = n.data.replace(text, () => t(text));
  }
  for (const a of ['aria-label', 'placeholder']) document.querySelectorAll(`[${a}]`).forEach((e) => e.setAttribute(a, t(e.getAttribute(a))));
}());

const TYPE_LABELS = { pdf: 'PDF', word: 'Word', excel: 'Excel', ppt: 'PowerPoint', text: t('Text'), mail: t('Email'), images: t('Scanned images'), archives: t('Archives') };
const LEVEL_LABELS = { conservative: t('Conservative'), balanced: t('Balanced'), strict: t('Strict') };
const REASONS = {
  temp_or_system: t('System or temporary file'), type_not_selected: t('File type not selected'), empty: t('Empty file'),
  duplicate: t('Exact duplicate'), link: t('Shortcut'), cloud_only: t('Only in the cloud'),
  header_mismatch: t('Content does not match the extension'), no_access: t('No permission'), unreadable: t('Cannot be read'),
  older_version: t('Older version'), draft: t('Draft'), draft_suspect: t('Possible draft'), version_unclear: t('Latest version unclear'),
  password_protected: t('Password-protected'), scanned_no_text: t('Scanned, no text'), corrupt: t('Damaged file'), too_large: t('Very large document'), too_slow: t('Reading got stuck'), bad_name: t('Invalid file name'), no_text: t('Almost no text'),
  user_rule: t('Saved folder rule'), user_excluded: t('Excluded in the review queue'),
  ai_irrelevant: t('AI: not relevant'), ai_unsure: t('AI could not decide'),
};
const WHY = {
  cloud_only: t('These files are in OneDrive and were not downloaded to this computer. Approving them downloads them during the upload.'),
  header_mismatch: t('The extension says one thing and the content another, for example an HTML file saved as pdf.'),
  draft_suspect: t('The name suggests a draft, and there is no final version beside it.'),
  version_unclear: t('There are several versions of the same document in this folder.'),
  password_protected: t('The content cannot be read without a password, so an AI agent could not read it either.'),
  scanned_no_text: t('The document is a scanned image with no text layer. Without OCR it is empty for agents.'),
  corrupt: t('The file did not open properly. It may be broken.'),
  no_text: t('There is almost no text in the file.'),
  too_large: t('The document is larger than 200 MB, so it was not opened here. You can approve it for upload without a content check.'),
  too_slow: t('Reading the document did not finish within a minute and was stopped, so that the run could go on.'),
  ai_unsure: t('Neither model was sure enough, so the decision is yours.'),
};
const STATE = { excluded: t('Excluded'), review: t('For review'), failed: t('Failed') };
const LAYERS = { rules: t('Rules'), scan: t('Scan'), content: t('Content and versions'), ai: 'AI', user: t('Your decision') };
const ACTIVE = ['scanning', 'dedup', 'content', 'ai', 'upload'];
const KEYS = ['pending', 'excluded', 'review', 'failed'];
const TINT = { pending: '#0E8A62', excluded: '#7C858F', review: '#B87400', failed: '#CC3D36' };

const sel = { types: new Set(), level: 'balanced', sources: new Set() };
let savedSources = [];
const COMMON = ['pdf', 'word', 'excel', 'ppt'];
let timer = null;
let last = null;
let lastView = 'setup';
let aiLeft = 0;                 // files the AI has not classified yet
let needsApproval = false;      // new branches wait for the user's approval before upload
let cfgTypes = {};
const rev = { reason: null, files: [], picked: new Set(), current: null };

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v; else e.setAttribute(k, v);
  }
  e.append(...kids);
  return e;
}
const pressOne = (box, btn) => box.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', b === btn));

/* numbers glide to their new value instead of jumping */
const shown = new Map();
function setNum(id, value) {
  const node = $(id);
  const from = shown.get(id) || 0;
  shown.set(id, value);
  if (still.matches || from === value) { node.textContent = fmt(value); return; }
  const t0 = performance.now();
  const step = (t) => {
    if (shown.get(id) !== value) return;
    const u = Math.min(1, (t - t0) / 500);
    node.textContent = fmt(from + (value - from) * (1 - (1 - u) ** 3));
    if (u < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function barList(items) {
  const max = Math.max(1, ...items.map((i) => i.count));
  return items.map((i) => {
    const fill = el('i');
    fill.style.width = Math.max(1.5, 100 * i.count / max) + '%';
    fill.style.background = i.color;
    return el('li', {}, el('div', { class: 'row' }, el('span', {}, i.label), el('strong', { class: 'num' }, fmt(i.count))), el('div', { class: 'track2' }, fill));
  });
}

/* ---------- setup: three confirmed steps that write one sentence ---------- */
const STEPS = [['tokSrc', 'panSrc'], ['tokTypes', 'panTypes'], ['tokLevel', 'panLevel']];
let reached = 1;

function goStep(n) {
  reached = Math.max(reached, n);
  STEPS.forEach(([tok, pan], i) => {
    $(tok).disabled = i + 1 > reached;
    $(tok).setAttribute('aria-expanded', i + 1 === n);
    $(pan).hidden = i + 1 !== n;
  });
  syncSentence();
}
STEPS.forEach(([tok], i) => { $(tok).onclick = () => goStep(i + 1); });

function syncSentence() {
  const picked = savedSources.filter((s) => sel.sources.has(s.id));
  $('tokSrc').textContent = picked.length === 0 ? t('choose a source') : picked.length === 1 ? picked[0].name : t('{n} sources', { n: picked.length });
  const names = Object.keys(cfgTypes).filter((id) => sel.types.has(id)).map((id) => TYPE_LABELS[id] || id);
  $('tokTypes').textContent = reached < 2 ? '…' : names.length === 0 ? t('choose types') : names.length === 1 ? names[0] : t(names.length === 2 ? '{a} and {b}' : '{a}, {b} and {n} more', { a: names[0], b: names[1], n: names.length - 2 });
  $('tokLevel').textContent = reached < 3 ? '…' : LEVEL_LABELS[sel.level];
  $('next1').disabled = picked.length === 0;
  $('next2').disabled = sel.types.size === 0;
}

function renderSources(list) {
  savedSources = list;
  sel.sources = new Set([...sel.sources].filter((id) => list.some((s) => s.id === id && s.reachable)));
  $('noSources').hidden = list.length > 0;
  $('sources').replaceChildren(...list.map((s) => {
    const pick = el('button', { class: 'chk', 'aria-pressed': sel.sources.has(s.id) }, el('span', {}, el('strong', {}, s.name), el('small', { class: 'path' }, s.path)));
    pick.disabled = !s.reachable;
    pick.onclick = () => { if (sel.sources.has(s.id)) sel.sources.delete(s.id); else sel.sources.add(s.id); renderSources(savedSources); };
    const del = el('button', { class: 'del', 'aria-label': t('Remove {name} from the list', { name: s.name }) }, '×');
    del.onclick = async () => renderSources(await api('/api/sources/' + s.id, { method: 'DELETE' }));
    const row = el('div', { class: 'src' }, pick);
    if (!s.reachable) row.append(el('span', { class: 'gone' }, t('Not reachable now')));
    row.append(del);
    return row;
  }));
  syncSentence();
}

function syncTypes() {
  document.querySelectorAll('#types button').forEach((b) => b.setAttribute('aria-pressed', sel.types.has(b.dataset.id)));
  syncSentence();
}

function syncLevel() {
  document.querySelectorAll('#levels thead button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.level === sel.level));
  const col = ['conservative', 'balanced', 'strict'].indexOf(sel.level);
  document.querySelectorAll('#levels tbody tr').forEach((tr) => [...tr.querySelectorAll('td')].forEach((td, i) => td.classList.toggle('on', i === col)));
  syncSentence();
}

function renderSetup(cfg) {
  cfgTypes = cfg.types;
  const drives = $('drives');
  drives.replaceChildren();
  for (const d of cfg.drives) {
    const btn = el('button', { type: 'button', class: 'plain path' }, d.path);
    btn.onclick = () => { $('srcPath').value = d.path; };
    drives.append(btn);
  }
  if (cfg.has_dialog) {
    const btn = el('button', { type: 'button', class: 'plain' }, t('Choose a folder'));
    btn.onclick = async () => { const r = await post('/api/pick-folder'); if (r.path) $('srcPath').value = r.path; };
    drives.append(btn);
  }
  $('addSrc').onsubmit = async (ev) => {
    ev.preventDefault();
    $('srcError').textContent = '';
    try {
      const before = new Set(savedSources.map((s) => s.id));
      const list = await post('/api/sources', { name: $('srcName').value, path: $('srcPath').value });
      list.filter((s) => !before.has(s.id)).forEach((s) => sel.sources.add(s.id));
      $('srcName').value = ''; $('srcPath').value = '';
      renderSources(list);
    } catch (e) { $('srcError').textContent = e.message; }
  };
  api('/api/sources').then(renderSources);

  const types = $('types');
  types.replaceChildren();
  for (const [id, exts] of Object.entries(cfg.types)) {
    const btn = el('button', { class: 'chk', 'data-id': id, 'aria-pressed': 'false' }, el('span', {}, TYPE_LABELS[id] || id), el('small', {}, exts.join(' ')));
    btn.onclick = () => { if (sel.types.has(id)) sel.types.delete(id); else sel.types.add(id); syncTypes(); };
    types.append(btn);
  }
  $('pickCommon').onclick = () => { sel.types = new Set(COMMON); syncTypes(); };
  $('pickAll').onclick = () => { sel.types = new Set(Object.keys(cfgTypes)); syncTypes(); };
  $('pickNone').onclick = () => { sel.types.clear(); syncTypes(); };
  document.querySelectorAll('#levels thead button').forEach((b) => { b.onclick = () => { sel.level = b.dataset.level; syncLevel(); }; });
  $('next1').onclick = () => goStep(2);
  $('next2').onclick = () => goStep(3);
  syncLevel();
  goStep(1);
}

function show(view) {
  if (view !== 'settings') lastView = view;
  for (const v of ['setup', 'run', 'review', 'handoff', 'settings']) $(v).hidden = v !== view;
  const order = { setup: 1, run: 2, review: 3, handoff: 4 }[view === 'settings' ? lastView : view];
  [1, 2, 3, 4].forEach((i) => { $('step' + i).className = i === order ? 'on' : (i < order ? 'done' : ''); });
  window.scrollTo(0, 0);
  if (view === 'run') { drawStage(); drawTreeLines(); }
}

/* ---------- the sorting table ---------- */
const sorter = { aiQueue: [], aiFlying: [], aiPrev: null, queue: [], flying: [], prev: null, counts: { pending: 0, excluded: 0, review: 0, failed: 0 }, total: 1, raf: 0, lastSpawn: 0 };
const jitter = (i, k) => ((Math.sin(i * 12.9898 + k * 78.233) * 43758.5453) % 1 + 1) % 1;

function feed(s) {
  const prev = sorter.prev || { pending: 0, excluded: 0, review: 0, failed: 0 };
  const adds = [];
  for (const k of KEYS) {
    const d = s[k] - prev[k];
    if (d > 0) for (let i = 0; i < Math.min(9, Math.ceil(Math.log2(d + 1))); i++) adds.push(k);
  }
  adds.sort(() => Math.random() - 0.5);
  if (!still.matches && s.phase !== 'ai') sorter.queue.push(...adds.slice(0, Math.max(0, 60 - sorter.queue.length)));
  sorter.prev = Object.fromEntries(KEYS.map((k) => [k, s[k]]));
  sorter.counts = sorter.prev;
  sorter.total = Math.max(1, s.scanned);
  // AI mode: one sheet per few decisions, through the cheap model and sometimes the strong one
  const ap = sorter.aiPrev || { keep: 0, drop: 0, ask: 0 };
  if (!still.matches && s.phase === 'ai') {
    const second = s.ai.done ? s.ai.second_opinions / s.ai.done : 0;
    for (const k of ['keep', 'drop', 'ask']) {
      const d = s.ai[k] - ap[k];
      for (let i = 0; i < Math.min(8, Math.ceil(Math.log2(d + 1))) && sorter.aiQueue.length < 50; i++) {
        sorter.aiQueue.push({ out: k, second: k === 'ask' || Math.random() < second, lane: 0.3 + Math.random() * 0.16 });
      }
    }
    sorter.aiQueue.sort(() => Math.random() - 0.5);
  }
  sorter.aiPrev = { keep: s.ai.keep, drop: s.ai.drop, ask: s.ai.ask };
  drawStage();
}

// written for right to left; mirrored for left to right
const AX = Object.fromEntries(Object.entries({ src: 0.90, m1: 0.68, m2: 0.46, keep: 0.29, drop: 0.17, ask: 0.06 }).map(([k, x]) => [k, RTL ? x : 1 - x]));
const ATINT = { keep: '#0E8A62', drop: '#7C858F', ask: '#B87400', unsure: '#B87400', none: '#1F3FE0' };
const smooth = (u) => (u < 0.5 ? 4 * u ** 3 : 1 - ((-2 * u + 2) ** 3) / 2);
document.querySelectorAll('.lbl').forEach((l) => { l.style.insetInlineStart = ((1 - Number(l.dataset.x)) * 100) + '%'; });

function drawAi(ctx, W, H, now) {
  const a = last.ai, base = H - 78, total = Math.max(1, a.total);
  [AX.m1, AX.m2].forEach((x, k) => {
    ctx.strokeStyle = '#E9EDF2'; ctx.lineWidth = 1.5; ctx.globalAlpha = 0.9;
    ctx.beginPath(); ctx.ellipse(x * W, H * 0.4, 16, 52, 0, 0, 6.3); ctx.stroke();
    ctx.globalAlpha = 0.25; ctx.beginPath(); ctx.ellipse(x * W, H * 0.4, 24 + 4 * Math.sin(now / 400 + k), 62, 0, 0, 6.3); ctx.stroke();
    ctx.globalAlpha = 1;
  });
  const stack = (x, count, tint) => {
    const n = count > 0 ? Math.max(1, Math.round(26 * Math.log1p(count) / Math.log1p(total))) : 0;
    for (let i = 0; i < n; i++) {
      const w = 70 + jitter(i, x * 10) * 12, sx = x * W - w / 2 + (jitter(i, x * 20) - 0.5) * 8, y = base - i * 5;
      ctx.fillStyle = 'rgba(233,237,242,.92)'; ctx.fillRect(sx, y, w, 3);
      ctx.fillStyle = tint; ctx.fillRect(sx + w - 9, y, 9, 3);
    }
    ctx.fillStyle = 'rgba(147,160,178,.5)'; ctx.fillRect(x * W - 52, base + 8, 104, 1);
    return base - n * 5;
  };
  const tops = { keep: stack(AX.keep, a.keep, ATINT.keep), drop: stack(AX.drop, a.drop, ATINT.drop), ask: stack(AX.ask, a.ask, ATINT.ask) };
  const srcTop = stack(AX.src, a.total - a.done, ATINT.none);
  if (sorter.aiQueue.length && now - sorter.lastSpawn > 110) {
    sorter.lastSpawn = now;
    sorter.aiFlying.push({ ...sorter.aiQueue.shift(), t0: now });
  }
  sorter.aiFlying = sorter.aiFlying.filter((f) => now - f.t0 < (f.second ? 3400 : 2400));
  const leg = (p, q, v) => p + (q - p) * smooth(Math.max(0, Math.min(1, v)));
  for (const f of sorter.aiFlying) {
    const u = (now - f.t0) / (f.second ? 3400 : 2400), laneY = H * f.lane, endX = AX[f.out] * W, endY = tops[f.out] - 12;
    let x, y, tint = ATINT.none;
    if (!f.second) {
      if (u < 0.38) { x = leg(AX.src * W, AX.m1 * W, u / 0.38); y = leg(srcTop - 12, laneY, u / 0.38); }
      else { const v = (u - 0.38) / 0.62; x = leg(AX.m1 * W, endX, v); y = laneY + (endY - laneY) * v * v; tint = ATINT[f.out]; }
    } else if (u < 0.27) { x = leg(AX.src * W, AX.m1 * W, u / 0.27); y = leg(srcTop - 12, laneY, u / 0.27); }
    else if (u < 0.55) { x = leg(AX.m1 * W, AX.m2 * W, (u - 0.27) / 0.28); y = laneY; tint = ATINT.unsure; }
    else { const v = (u - 0.55) / 0.45; x = leg(AX.m2 * W, endX, v); y = laneY + (endY - laneY) * v * v; tint = ATINT[f.out]; }
    ctx.save(); ctx.translate(x, y);
    ctx.fillStyle = '#F2F3F1'; ctx.fillRect(-11, -15, 22, 30);
    ctx.fillStyle = 'rgba(15,20,25,.28)'; [-9, -4, 1].forEach((ly) => ctx.fillRect(-7, ly, 12, 1.5));
    ctx.fillStyle = tint; ctx.fillRect(-11, 10, 22, 5);
    ctx.restore();
  }
}

function drawStage(now) {
  sorter.raf = 0;
  const cv = $('sort');
  const box = cv.getBoundingClientRect();
  if (!box.width) return;
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(box.width * dpr)) { cv.width = Math.round(box.width * dpr); cv.height = Math.round(box.height * dpr); }
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = box.width, H = box.height, base = H - 44;
  ctx.clearRect(0, 0, W, H);
  const aiMode = !!last && (last.phase === 'ai' || sorter.aiQueue.length > 0 || sorter.aiFlying.length > 0);
  $('stage').classList.toggle('ai', aiMode);
  if (aiMode) {
    drawAi(ctx, W, H, now || performance.now());
    if (!$('run').hidden && !still.matches) sorter.raf = requestAnimationFrame(drawStage);
    return;
  }
  const trays = [...$('trays').children].map((x) => { const r = x.getBoundingClientRect(); return r.left - box.left + r.width / 2; });
  const top = {};

  // the four stacks: one thin line per sheet, log-scaled so small piles stay visible
  KEYS.forEach((k, ti) => {
    const c = sorter.counts[k];
    const n = c > 0 ? Math.max(1, Math.round(46 * Math.log1p(c) / Math.log1p(sorter.total))) : 0;
    for (let i = 0; i < n; i++) {
      const w = 84 + jitter(i, ti) * 14, x = trays[ti] - w / 2 + (jitter(i, ti + 9) - 0.5) * 10, y = base - i * 5;
      ctx.fillStyle = 'rgba(233,237,242,.92)';
      ctx.fillRect(x, y, w, 3);
      ctx.fillStyle = TINT[k];
      ctx.fillRect(x + w - 10, y, 10, 3);
    }
    top[k] = base - n * 5;
    ctx.fillStyle = 'rgba(147,160,178,.5)';
    ctx.fillRect(trays[ti] - 64, base + 8, 128, 1);
  });

  // sheets in flight
  const at = now || performance.now();
  if (sorter.queue.length && at - sorter.lastSpawn > 90) {
    sorter.lastSpawn = at;
    sorter.flying.push({ k: sorter.queue.shift(), t0: at, dur: 900 + Math.random() * 500, sx: W / 2 + (Math.random() - 0.5) * 60, rot: (Math.random() - 0.5) * 1.2 });
  }
  sorter.flying = sorter.flying.filter((f) => at - f.t0 < f.dur);
  for (const f of sorter.flying) {
    const u = (at - f.t0) / f.dur, e = u < 0.5 ? 4 * u ** 3 : 1 - ((-2 * u + 2) ** 3) / 2;
    const tx = trays[KEYS.indexOf(f.k)], ty = top[f.k] - 14;
    const x = f.sx + (tx - f.sx) * e, y = -30 + (ty + 30) * u * u;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(f.rot * (1 - e));
    ctx.fillStyle = '#F2F3F1';
    ctx.fillRect(-13, -17, 26, 34);
    ctx.fillStyle = 'rgba(15,20,25,.28)';
    [-9, -4, 1].forEach((ly) => ctx.fillRect(-9, ly, 14, 1.5));
    ctx.fillStyle = TINT[f.k];
    ctx.globalAlpha = Math.min(1, u * 2.5);
    ctx.fillRect(-13, 12, 26, 5);
    ctx.restore();
  }
  if ((sorter.queue.length || sorter.flying.length) && !$('run').hidden) sorter.raf = requestAnimationFrame(drawStage);
}
window.addEventListener('resize', () => { if (!sorter.raf) drawStage(); });

/* ---------- run ---------- */
function renderRun(s) {
  last = s;
  const active = ACTIVE.includes(s.phase);
  const titles = { scanning: t('Scanning files'), dedup: t('Looking for duplicates'), content: t('Checking content and versions'), ai: t('AI is classifying the rest'), upload: t('Saving to the target'), done: s.delivered ? t('Upload finished') : s.ai.ran ? t('Sorting finished') : t('Local sorting finished'), stopped: t('Run stopped'), error: t('Run failed') };
  $('runTitle').textContent = titles[s.phase] || s.phase;
  $('runRoot').textContent = s.root;
  const upFail = s.upload.failed && !active ? t('Files not uploaded: {n}. They are still on the list, and you can try again.', { n: s.upload.failed }) : '';
  $('runError').textContent = s.error || upFail || (s.ai_error ? t('The AI step stopped: {error} The local sorting is fully saved. Check the connection under "Connection and target" and try again.', { error: s.ai_error.replace(/[^.!?]$/, '$&.') }) : '');
  $('stopBtn').hidden = !active;
  $('newBtn').hidden = active;
  $('reviewBtn').hidden = active || s.review === 0;
  if (active) { $('aiBtn').hidden = true; $('aiNote').hidden = true; }
  const toUpload = s.pending - s.upload.done;
  $('uploadBtn').hidden = active || s.review > 0 || aiLeft > 0 || toUpload <= 0 || needsApproval;
  $('uploadBtn').textContent = s.upload.failed ? t('Retry the files that failed ({n})', { n: toUpload }) : t('Next: save files and table ({n})', { n: toUpload });
  $('handoffBtn').hidden = active || !s.delivered;
  $('handoffBtn').className = toUpload > 0 ? 'plain' : 'go';
  $('upBar').hidden = !s.upload.ran;
  $('upBar').firstElementChild.style.width = (s.upload.bytes_total ? 100 * s.upload.bytes_done / s.upload.bytes_total : s.upload.ran ? 100 : 0) + '%';
  $('aWait').textContent = fmt(s.ai.total - s.ai.done); $('aKeep').textContent = fmt(s.ai.keep);
  $('aDrop').textContent = fmt(s.ai.drop); $('aAsk').textContent = fmt(s.ai.ask);
  $('reviewBtn').className = aiLeft > 0 ? 'plain' : 'go';
  $('reviewBtn').textContent = aiLeft > 0 ? t('Skip AI and go to review ({n})', { n: s.review }) : t('Next: review queue ({n})', { n: s.review });

  const afterRules = s.scanned - s.decided_rules;
  const afterContent = afterRules - s.decided_content;
  setNum('nScanned', s.scanned);
  setNum('trScanned', s.scanned);
  setNum('nAfterRules', afterRules);
  setNum('nAfterContent', afterContent);
  const tokens = s.ai.tokens_in + s.ai.tokens_out;
  setNum('nTokens', tokens);
  $('tokSub').textContent = s.ai.ran ? t('tokens in {calls} calls. Answers from cache: {cached}', { calls: s.ai.calls, cached: s.ai.cached }) : t('AI tokens so far');
  if (s.ai.ran) { setNum('nAfterAi', afterContent - s.decided_ai); $('aiSub').textContent = t('after AI classification. Second opinions: {n}', { n: s.ai.second_opinions }); }
  else { $('nAfterAi').textContent = '–'; shown.delete('nAfterAi'); $('aiSub').textContent = t('after AI classification'); }
  setNum('tPending', s.pending);
  setNum('tExcluded', s.excluded);
  setNum('tReview', s.review);
  setNum('tFailed', s.failed);

  let live = '';
  if (s.phase === 'dedup') live = `${fmt(s.hash_done)} / ${fmt(s.hash_total)}`;
  if (s.phase === 'content') live = `${fmt(s.extract_done)} / ${fmt(s.extract_total)}`;
  if (s.phase === 'ai') live = `${fmt(s.ai.done)} / ${fmt(s.ai.total)}`;
  if (s.phase === 'upload') live = `${fmt(s.upload.done)} / ${fmt(s.upload.total)}`;
  $('progress').textContent = active ? [live, s.current].filter(Boolean).join('  ') : t('{n} seconds', { n: String(s.elapsed) });

  const sum = s.pending + s.excluded + s.review + s.failed;
  const inv = $('invariant');
  inv.className = 'note num' + (sum === s.scanned ? '' : ' off');
  inv.textContent = sum === s.scanned
    ? t('All {n} scanned files are in one of the four stacks. None was lost on the way.', { n: s.scanned })
    : t('Mismatch: {n} files scanned, but the stacks hold {sum}.', { n: s.scanned, sum });

  $('recent').replaceChildren(...s.recent.map((r) => el('tr', {},
    el('td', {}, r.name), el('td', { class: 'mute' }, LAYERS[r.layer] || ''),
    el('td', { class: 's-' + r.state }, STATE[r.state] || r.state), el('td', {}, REASONS[r.reason] || r.reason || ''))));
  $('reasons').replaceChildren(...barList(s.reasons.map((r) => ({ label: REASONS[r.reason] || r.reason, count: r.count, color: TINT[r.state] }))));
  $('nSkipped').textContent = fmt(s.skipped_dirs);
  feed(s);
  return active;
}

async function loadExcludedTypes() {
  const rows = await api('/api/run/excluded-types');
  $('typesBlock').hidden = rows.length === 0;
  $('extList').replaceChildren(...barList(rows.map((r) => ({ label: r.ext, count: r.count, color: TINT.excluded }))));
}

async function loadAiEstimate() {
  const e = await api('/api/run/ai-estimate');
  aiLeft = e.files;
  $('aiBtn').hidden = e.files === 0;
  $('aiNote').hidden = e.files === 0;
  $('aiBtn').textContent = t('Next: AI classification ({n})', { n: e.files });
  $('aiNote').textContent = t('The AI goes over {n} files first, including possible drafts, to keep your review queue short. Estimate: about {tokens} tokens. Only a short extract of each file is sent, not the file itself.', { n: e.files, tokens: e.tokens });
  if (last) renderRun(last);
}

/* ---------- the topic forest ---------- */
let forestData = null, ctxSource = null, editing = null;
const svgEl = (tag) => document.createElementNS('http://www.w3.org/2000/svg', tag);

function drawTreeLines() {
  const forest = $('forest'), box = forest.getBoundingClientRect(), svg = forest.querySelector('svg');
  if (!svg || !box.width) return;
  svg.replaceChildren();
  forest.querySelectorAll('.n').forEach((n) => {
    const kids = n.querySelector(':scope > .kids');
    if (!kids) return;
    const p = n.querySelector(':scope > .box').getBoundingClientRect();
    kids.querySelectorAll(':scope > .n > .box').forEach((cb) => {
      const c = cb.getBoundingClientRect();
      const x1 = (RTL ? p.left : p.right) - box.left, y1 = p.top + p.height / 2 - box.top, x2 = (RTL ? c.right : c.left) - box.left, y2 = c.top + c.height / 2 - box.top, mid = (x1 + x2) / 2;
      const path = svgEl('path'); path.setAttribute('d', `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`); svg.append(path);
    });
  });
}
window.addEventListener('resize', drawTreeLines);

function nodeEl(n, depth, order) {
  const box = el('button', { class: 'box', type: 'button', 'aria-pressed': editing === n.id }, el('strong', {}, n.name), el('span', { class: 'num' }, fmt(n.count)));
  if (n.new) box.append(el('small', {}, t('new in this run')));
  box.style.animationDelay = (depth * 0.25 + order.i++ * 0.03) + 's';
  box.onclick = () => openEditor(n);
  const kids = n.kids.map((k) => nodeEl(k, depth + 1, order));
  if (n.more) kids.push(el('p', { class: 'mute' }, t('smaller branches: {n} more', { n: n.more })));
  return el('div', { class: 'n' + (kids.length ? '' : ' leaf') }, box, ...(kids.length ? [el('div', { class: 'kids' }, ...kids)] : []));
}

function renderForest() {
  const f = forestData;
  $('ctx').hidden = f.trees.length === 0;
  const filter = $('srcFilter');
  filter.replaceChildren(el('span', { class: 'mute' }, t('Show:')), ...[t('All sources'), ...f.sources].map((name, i) => {
    const b = el('button', { type: 'button', 'aria-pressed': (ctxSource === null ? 0 : ctxSource + 1) === i }, name);
    b.onclick = () => { ctxSource = i === 0 ? null : i - 1; loadContext(); };
    return b;
  }));
  filter.hidden = f.sources.length < 2;
  $('forestN').textContent = fmt(f.total);
  const order = { i: 0 };
  $('forest').replaceChildren(svgEl('svg'), ...f.trees.map((x) => nodeEl(x, 0, order)));
  $('approve').hidden = !f.needs_approval;
  $('approveTitle').textContent = t('New branches: {n}. The structure is waiting for your approval.', { n: f.new_count });
  needsApproval = f.needs_approval;
  if (last) renderRun(last);
  drawTreeLines();
  setTimeout(drawTreeLines, 700);       // again once the entrance animation has settled
}

async function loadContext() {
  forestData = await api('/api/run/context' + (ctxSource === null ? '' : '?source=' + ctxSource));
  renderForest();
}

function openEditor(n) {
  editing = n.id;
  $('nodeEdit').hidden = false;
  $('neError').textContent = '';
  $('neTitle').textContent = t('Edit branch: {name}', { name: n.name });
  $('neName').value = n.name;
  const fixed = n.id === 'general' || n.id === 'unclassified';
  const others = forestData.nodes.filter((x) => x.id !== n.id && x.id !== 'general');
  $('neMove').replaceChildren(el('option', { value: '' }, t('Root (no parent)')), ...others.map((x) => el('option', { value: x.id }, x.name)));
  $('neMerge').replaceChildren(...forestData.nodes.filter((x) => x.id !== n.id).map((x) => el('option', { value: x.id }, x.name)));
  $('neMoveBtn').disabled = $('neMergeBtn').disabled = fixed;
  document.querySelectorAll('#forest .box').forEach((b) => b.setAttribute('aria-pressed', 'false'));
}

async function structure(body, keepOpen) {
  $('neError').textContent = '';
  try {
    forestData = await post('/api/run/structure', body);
    if (!keepOpen) { editing = null; $('nodeEdit').hidden = true; }
    if (ctxSource !== null) await loadContext(); else renderForest();
  } catch (e) { $('neError').textContent = e.message; $('runError').textContent = body.op === 'approve' ? e.message : ''; }
}
$('nodeEdit').onsubmit = (ev) => { ev.preventDefault(); structure({ op: 'rename', node_id: editing, name: $('neName').value }); };
$('neMoveBtn').onclick = () => structure({ op: 'move', node_id: editing, target: $('neMove').value || null });
$('neMergeBtn').onclick = () => structure({ op: 'merge', node_id: editing, target: $('neMerge').value });
$('neClose').onclick = () => { editing = null; $('nodeEdit').hidden = true; };
$('approveBtn').onclick = () => structure({ op: 'approve' });

/* ---------- handoff ---------- */
async function openHandoff() {
  const h = await api('/api/run/handoff');
  $('hBucket').textContent = h.bucket;
  $('hTitle').textContent = h.target === 'local' ? t('Everything is in the folder, and the SQL table is ready') : h.target === 'aws' ? t('Everything is in the bucket. Continue in Athena') : t('Everything is in the bucket. Continue in BigQuery');
  $('hSqlTitle').textContent = h.target === 'local' ? t('Queries to start from') : t('Queries, in the order to run them');
  $('hWarn').textContent = h.failed ? t('Files not uploaded: {n}. They are not in the manifest. Go back to sorting to try again.', { n: h.failed }) : '';
  const tile = (n, text) => el('div', {}, el('strong', { class: 'num' }, fmt(n)), el('span', {}, text));
  $('hSum').replaceChildren(tile(h.documents, t('files saved')), tile(h.collections.length, t('topics in {n} trees', { n: h.forest.length })),
    tile(h.needs_ocr, t('marked "needs OCR"')), tile(h.sources.filter((x) => x.count).length, t('sources')));
  const item = (n) => el('li', {}, el('div', {}, el('b', {}, n.name, ...(n.kids.length || n === n.root ? [el('code', {}, n.id)] : [])), el('span', { class: 'num' }, fmt(n.count))),
    ...(n.kids.length ? [el('ul', {}, ...n.kids.map(item))] : []));
  $('hColls').replaceChildren(...h.forest.map((r) => { r.root = r; return item(r); }));
  const pad = (a, b) => a + ' '.repeat(Math.max(2, 34 - a.length)) + b;
  $('hLayout').textContent = [h.bucket, '  raw/', ...h.sources.filter((x) => x.count).map((x) => pad(`    ${x.id}/`, `${fmt(x.count)}  ${x.name}`)),
    '  manifest/', `    run_id=${h.run_id}/`, pad('      documents-*.jsonl', `${fmt(h.documents)} rows`),
    pad('      collections.jsonl', `${fmt(h.collections.length)} rows`), ...(h.target === 'local' ? [pad('  siftgrove.db', 'SQLite: documents, collections')] : [])].join('\n');
  $('hSql').replaceChildren(...h.sql.map((q, i) => {
    const pre = el('pre', {}, q.sql);
    const btn = el('button', {}, t('Copy'));
    btn.onclick = async () => {
      try { await navigator.clipboard.writeText(q.sql); btn.textContent = t('Copied'); }
      catch (e) { const r = document.createRange(); r.selectNodeContents(pre); getSelection().removeAllRanges(); getSelection().addRange(r); btn.textContent = t('Selected, press Ctrl+C'); }
      setTimeout(() => { btn.textContent = t('Copy'); }, 1800);
    };
    return el('div', { class: 'qstep' }, el('header', {}, el('h3', {}, `${i + 1}. ${q.title}`), btn), el('p', { class: 'mute' }, q.why), pre);
  }));
  show('handoff');
}

async function poll() {
  try {
    if (!renderRun(await api('/api/run'))) {
      clearInterval(timer); timer = null;
      loadExcludedTypes();
      loadAiEstimate();
      loadContext();
    }
  } catch (e) { $('runError').textContent = e.message; }
}

$('startBtn').onclick = async () => {
  $('setupError').textContent = '';
  try {
    const s = await post('/api/run', { roots: savedSources.filter((x) => sel.sources.has(x.id)).map((x) => x.path), types: [...sel.types], level: sel.level });
    $('typesBlock').hidden = true;
    $('aiBtn').hidden = true; $('aiNote').hidden = true; aiLeft = 0;
    $('exportMsg').textContent = '';
    sorter.prev = null; sorter.queue = []; sorter.flying = []; sorter.aiPrev = null; sorter.aiQueue = []; sorter.aiFlying = [];
    $('ctx').hidden = true; needsApproval = false; ctxSource = null; editing = null; $('nodeEdit').hidden = true;
    shown.clear();
    show('run');
    renderRun(s);
    timer = setInterval(poll, 600);
  } catch (e) { $('setupError').textContent = e.message; }
};
$('aiBtn').onclick = async () => {
  $('runError').textContent = '';
  try {
    const s = await post('/api/run/ai');
    aiLeft = 0;
    renderRun(s);
    $('aiBtn').hidden = true; $('aiNote').hidden = true;
    if (!timer) timer = setInterval(poll, 600);
  } catch (e) { $('runError').textContent = e.message; }
};
$('uploadBtn').onclick = async () => {
  $('runError').textContent = '';
  try {
    renderRun(await post('/api/run/upload'));
    if (!timer) timer = setInterval(poll, 600);
  } catch (e) { $('runError').textContent = e.message; }
};
$('handoffBtn').onclick = () => openHandoff().catch((e) => { $('runError').textContent = e.message; });
$('handoffBack').onclick = () => show('run');
$('stopBtn').onclick = () => post('/api/run/stop');
$('newBtn').onclick = () => show('setup');
$('exportBtn').onclick = async () => {
  try { $('exportMsg').textContent = t('Report saved: {path}', await post('/api/run/export')); } catch (e) { $('runError').textContent = e.message; }
};

/* ---------- review ---------- */
function renderGroups() {
  const groups = last.reasons.filter((r) => r.state === 'review');
  $('revLeft').textContent = fmt(last.review);
  $('revEmpty').hidden = groups.length > 0;
  $('revBody').hidden = groups.length === 0;
  if (!groups.length) return;
  if (!groups.some((g) => g.reason === rev.reason)) rev.reason = groups[0].reason;
  $('groups').replaceChildren(...groups.map((g) => {
    const b = el('button', { 'aria-pressed': g.reason === rev.reason }, el('span', {}, REASONS[g.reason] || g.reason), el('span', { class: 'num' }, fmt(g.count)));
    b.onclick = () => { rev.reason = g.reason; openGroup(); };
    return b;
  }));
}

function syncPicked() {
  const n = rev.picked.size;
  $('okSel').disabled = $('exSel').disabled = n === 0;
  $('allBox').checked = n > 0 && n === rev.files.length;
}

function showDetail(f) {
  rev.current = f;
  $('detail').hidden = !f;
  if (!f) return;
  $('dName').textContent = f.name;
  $('dFolder').textContent = f.folder;
  $('dSnippet').hidden = !f.snippet;
  $('dSnippet').textContent = (f.ai_reason ? 'AI: ' + f.ai_reason + '\n\n' : '') + (f.snippet || '');
  $('dSnippet').hidden = !f.snippet && !f.ai_reason;
  document.querySelectorAll('#revRows tr').forEach((tr) => {
    const on = Number(tr.dataset.id) === f.id;
    tr.classList.toggle('sel', on);
    if (on) tr.scrollIntoView({ block: 'nearest' });
  });
}

async function openGroup() {
  renderGroups();
  if (!last.review) { showDetail(null); return; }
  const count = (last.reasons.find((r) => r.state === 'review' && r.reason === rev.reason) || {}).count || 0;
  $('groupTitle').textContent = `${REASONS[rev.reason] || rev.reason} (${fmt(count)})`;
  $('groupWhy').textContent = WHY[rev.reason] || '';
  rev.files = await api('/api/run/review?reason=' + encodeURIComponent(rev.reason));
  rev.picked.clear();
  $('revNote').textContent = rev.files.length < count ? t('Showing the first {shown} of {n}.', { shown: rev.files.length, n: count }) : '';
  $('revRows').replaceChildren(...rev.files.map((f) => {
    const box = el('input', { type: 'checkbox', 'aria-label': t('Select {name}', { name: f.name }) });
    box.onclick = (ev) => { ev.stopPropagation(); if (box.checked) rev.picked.add(f.id); else rev.picked.delete(f.id); syncPicked(); };
    const date = f.mtime ? new Date(f.mtime * 1000).toLocaleDateString((LANG === 'en' ? 'en-GB' : LANG) + '-u-nu-latn', { day: 'numeric', month: 'short', year: 'numeric' }) : '';
    const tr = el('tr', { 'data-id': f.id }, el('td', {}, box), el('td', {}, f.name), el('td', { class: 'path mute' }, f.folder), el('td', { class: 'num' }, date));
    tr.onclick = () => showDetail(f);
    return tr;
  }));
  syncPicked();
  showDetail(rev.files[0] || null);
}

async function decide(body) {
  $('revError').textContent = '';
  try {
    if (body.ids && !still.matches) {
      document.querySelectorAll('#revRows tr').forEach((tr) => { if (body.ids.includes(Number(tr.dataset.id))) tr.classList.add('leaving'); });
      await new Promise((r) => setTimeout(r, 220));
    }
    const r = await post('/api/run/review/decide', body);
    renderRun(r.status);
    await openGroup();
  } catch (e) { $('revError').textContent = e.message; }
}

$('reviewBtn').onclick = () => { show('review'); openGroup(); };
$('backBtn').onclick = () => show('run');
$('allBox').onclick = () => {
  rev.picked = new Set($('allBox').checked ? rev.files.map((f) => f.id) : []);
  document.querySelectorAll('#revRows input').forEach((b) => { b.checked = $('allBox').checked; });
  syncPicked();
};
$('okSel').onclick = () => decide({ action: 'approve', ids: [...rev.picked] });
$('exSel').onclick = () => decide({ action: 'exclude', ids: [...rev.picked] });
$('okAll').onclick = () => decide({ action: 'approve', reason: rev.reason });
$('exAll').onclick = () => decide({ action: 'exclude', reason: rev.reason });
$('dOk').onclick = () => decide({ action: 'approve', ids: [rev.current.id] });
$('dEx').onclick = () => decide({ action: 'exclude', ids: [rev.current.id] });
$('dOkFolder').onclick = () => decide({ action: 'approve', folder: rev.current.folder, save_rule: true });
$('dExFolder').onclick = () => decide({ action: 'exclude', folder: rev.current.folder, save_rule: true });
$('dOpen').onclick = () => post('/api/run/open/' + rev.current.id).catch((e) => { $('revError').textContent = e.message; });

// keyboard in the review queue: A approves, X excludes, arrows move
document.addEventListener('keydown', (ev) => {
  if ($('review').hidden || !rev.current || ev.ctrlKey || ev.altKey || ev.metaKey) return;
  if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
  const i = rev.files.indexOf(rev.current);
  const typed = ev.key.toLowerCase();
  const key = /^[a-z]$/.test(typed) ? typed : ev.code.replace('Key', '').toLowerCase();    // the same keys work on a non-Latin layout
  if (key === 'a') $('dOk').click();
  else if (key === 'x') $('dEx').click();
  else if (ev.key === 'ArrowDown' && rev.files[i + 1]) showDetail(rev.files[i + 1]);
  else if (ev.key === 'ArrowUp' && rev.files[i - 1]) showDetail(rev.files[i - 1]);
  else return;
  ev.preventDefault();
});

/* ---------- settings ---------- */
const SET = { project: 'setProject', location: 'setLocation', bucket: 'setBucket', s3_bucket: 'setS3', local_dir: 'setDir', bq_dataset: 'setDataset', aws_region: 'setAwsRegion', split_ratio: 'setSplitRatio', split_min: 'setSplitMin',
  base_url: 'setBase', content_language: 'setTopicLang', claude_location: 'setClaudeLoc', scan_workers: 'setScanW', extract_workers: 'setExtractW', ai_workers: 'setAiW', upload_workers: 'setUploadW' };
const pick = { fast: { provider: 'vertex', model: '' }, strong: { provider: 'vertex', model: '' } };
const use = { ai: 'google', target: 'google' };
let provs = [], modelList = { groups: [], for: '' }, showOff = false;
const prov = (id) => provs.find((p) => p.id === id) || { name: id, family: 'custom' };

// our own symbols, from the sprite in index.html. A file in static/providers/ takes its place.
const MARKS = { gemini: 'twins', claude: 'talk', openai: 'door', deepseek: 'deep', mistral: 'wind', aws: 'layers', openrouter: 'sign', custom: 'server' };
function mark(id) {
  const p = prov(id);
  if (p.icon) return el('img', { class: 'mark', src: p.icon, alt: '' });
  const m = el('span', { class: 'mark m-' + p.family, 'aria-hidden': 'true' });
  m.innerHTML = `<svg><use href="#i-${MARKS[p.family] || 'server'}"/></svg>`;
  return m;
}

function readSettings() {
  const out = Object.fromEntries(Object.entries(SET).map(([k, id]) => {
    const f = $(id);
    return [k, f.type === 'number' ? (f.value === '' ? null : Number(f.value)) : f.value.trim()];
  }));
  return { ...out, ai_service: use.ai, target: use.target, other_provider: $('keyProvider').value, provider_fast: pick.fast.provider, model_fast: pick.fast.model, provider_strong: pick.strong.provider, model_strong: pick.strong.model };
}
function fillSettings(cfg) {
  Object.entries(SET).forEach(([k, id]) => { $(id).value = cfg[k] ?? ''; });
  use.ai = cfg.ai_service; use.target = cfg.target;
  $('keyProvider').value = cfg.other_provider;
  Object.assign(pick.fast, { provider: cfg.provider_fast, model: cfg.model_fast });
  Object.assign(pick.strong, { provider: cfg.provider_strong, model: cfg.model_strong });
  $('aFast').replaceChildren(mark(cfg.provider_fast), cfg.model_fast);
  $('aStrong').replaceChildren(mark(cfg.provider_strong), cfg.model_strong);
  syncChoice();
}
function syncChoice() {
  document.querySelectorAll('[data-ai]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.ai === use.ai));
  document.querySelectorAll('[data-target]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.target === use.target));
  const keyed = use.ai === 'openrouter' || use.ai === 'other';
  $('keyBox').hidden = !keyed; $('providerField').hidden = use.ai !== 'other';
  $('leaves').hidden = !keyed || (use.ai === 'other' && $('keyProvider').value === 'custom');
  $('googleBox').hidden = use.ai !== 'google' && use.target !== 'google';
  $('claudeField').hidden = use.ai !== 'google';
  $('awsBox').hidden = use.ai !== 'aws' && use.target !== 'aws';
  $('gsField').hidden = use.target !== 'google'; $('s3Field').hidden = use.target !== 'aws';
  $('dirField').hidden = use.target !== 'local'; $('pickDir').hidden = use.target !== 'local' || !canPick;
  $('dsField').hidden = use.target === 'local';
  if (keyed) syncProvider();
  renderChosen();
}
function renderChosen() {
  $('chosen').textContent = pick.fast.model || pick.strong.model ? `${t('First pass')}: ${pick.fast.model || '–'}  |  ${t('Second opinion')}: ${pick.strong.model || '–'}` : '';
}
let canPick = false;
api('/api/config').then((c) => { canPick = c.has_dialog; syncChoice(); }).catch(() => {});
$('pickDir').onclick = async () => { const r = await post('/api/pick-folder').catch(() => null); if (r && r.path) $('setDir').value = r.path; };
// a new choice is saved at once, so the account and model parts below always speak about it
async function choose(what, value) {
  if (use[what] === value) return;
  use[what] = value;
  if (what === 'ai') {                       // follow with the target, unless one was already set up
    const set = { google: 'setBucket', aws: 'setS3', local: 'setDir' }[use.target];
    if (use.target === 'local' || !$(set).value.trim()) use.target = value === 'google' || value === 'aws' ? value : 'local';
  }
  $('setError').textContent = ''; $('setMsg').textContent = ''; $('modelsMsg').textContent = ''; $('findModel').value = '';
  syncChoice();
  try { fillSettings(await post('/api/settings', readSettings())); } catch (e) { $('setError').textContent = e.message; return; }
  await refresh();
}
document.querySelectorAll('[data-ai]').forEach((b) => { b.onclick = () => choose('ai', b.dataset.ai); });
document.querySelectorAll('[data-target]').forEach((b) => { b.onclick = () => choose('target', b.dataset.target); });
/* load the state of what is on screen, and the models once the service can be reached */
async function refresh() {
  const cfg = await api('/api/settings');
  modelList = await api('/api/models');
  if (modelList.for !== cfg.models_key) modelList = { groups: [], for: '' };
  renderModels();
  const [g, a] = await Promise.all([$('googleBox').hidden ? null : checkGoogle(), $('awsBox').hidden ? null : checkAws()]);
  const ready = { google: g && g.state === 'ok' && cfg.project && cfg.location, aws: a && a.state === 'ok' && cfg.aws_region,
    openrouter: prov('openrouter').key, other: prov(cfg.other_provider).key || (cfg.other_provider === 'custom' && cfg.base_url) }[use.ai];
  if (ready && !modelList.groups.length) await loadModels();
}

function radio(which, provider, m) {
  const on = pick[which].provider === provider && pick[which].model === m.id;
  const r = el('input', { type: 'radio', name: 'pick-' + which, 'aria-label': t(which === 'fast' ? 'First pass' : 'Second opinion') + ': ' + m.id });
  r.checked = on;
  r.disabled = !m.ok && !on;
  r.onchange = () => { Object.assign(pick[which], { provider, model: m.id }); renderChosen(); $('setMsg').textContent = t('The choice is not saved yet.'); };
  return el('td', { class: 'pick' }, r);
}
function renderModels() {
  const table = $('modelTable');
  table.querySelectorAll('tbody').forEach((b) => b.remove());
  let off = 0, on = 0, shown = 0;
  const all = modelList.groups.reduce((n, g) => n + g.models.length, 0), want = $('findModel').value.trim().toLowerCase();
  $('findField').hidden = all <= 25;
  modelList.groups.forEach((g) => {
    const p = prov(g.provider), body = el('tbody', {});
    body.append(el('tr', { class: 'grp' }, el('th', { colspan: '4', scope: 'rowgroup' }, mark(g.provider), p.name,
      p.in_project ? '' : el('span', { class: 'out' }, t('the text leaves your project and goes to the provider')))));
    if (g.error) body.append(el('tr', {}, el('td', { colspan: '4', class: 's-no' }, g.error)));
    g.models.forEach((m) => {
      const chosen = ['fast', 'strong'].some((w) => pick[w].provider === g.provider && pick[w].model === m.id);
      if (m.ok) on++; else off++;
      if (!m.ok && !showOff && !chosen) return;
      if (all > 25 && !chosen && (want ? !want.split(/\s+/).every((w) => m.id.toLowerCase().includes(w)) : false)) return;
      if (all > 25 && !chosen && ++shown > 40) return;
      body.append(el('tr', { class: m.ok ? '' : 'off' }, el('td', { class: 'name' }, mark(g.provider), el('span', { class: 'path' }, m.id), m.price ? el('small', { class: 'price', dir: 'ltr' }, `$${m.price[0]} / $${m.price[1]}`) : ''),
        radio('fast', g.provider, m), radio('strong', g.provider, m),
        el('td', { class: m.ok ? 's-ok' : 's-no', title: m.note }, m.ok ? t('available') : t('not available'), !m.ok && showOff ? el('span', { class: 'why path' }, m.note) : '')));
    });
    table.append(body);
  });
  if (shown > 40) table.append(el('tbody', {}, el('tr', {}, el('td', { colspan: '4', class: 'mute' }, t('{n} more. Search to narrow the list.', { n: shown - 40 })))));
  table.hidden = !modelList.groups.length;
  $('showOff').hidden = !off;
  $('showOff').textContent = showOff ? t('Hide unavailable models') : t('Also show {n} that are unavailable in this project and region', { n: off });
  return on;
}
$('findModel').oninput = renderModels;
$('showOff').onclick = () => { showOff = !showOff; renderModels(); };

async function loadModels() {
  if (use.ai === 'google' && (!$('setProject').value.trim() || !$('setLocation').value.trim())) { $('modelsMsg').textContent = t('Fill in the Project ID and region to fetch the list.'); return; }
  $('loadModels').disabled = true;
  $('modelsMsg').textContent = use.ai === 'google' || use.ai === 'aws' ? t('Fetching the list and testing each model in your project and region.') : t('Fetching the list.');
  try {
    modelList = await post('/api/models', readSettings());
    fillSettings(modelList.settings);
    const n = renderModels(), priced = modelList.groups.some((g) => g.models.some((m) => m.price));
    $('modelsMsg').textContent = (n ? t('Available models: {n}. A starting pair is already chosen where one was missing.', { n }) : t('No available model was found. See the table for details.'))
      + (priced ? ' ' + t('Prices are for a million tokens in and out.') : '');
  } catch (e) { $('modelsMsg').textContent = e.message; }
  $('loadModels').disabled = false;
}
$('loadModels').onclick = loadModels;

/* ---------- API keys ---------- */
const keyId = () => (use.ai === 'openrouter' ? 'openrouter' : $('keyProvider').value);
function syncProvider() {
  const p = prov(keyId()), custom = p.id === 'custom';
  $('baseField').hidden = !custom;
  $('dropProvider').hidden = p.key !== 'saved';
  $('getKey').hidden = p.id !== 'openrouter' || !!p.key;
  $('keyMsg').className = p.key ? 's-ok' : 'mute';
  $('keyMsg').textContent = p.key === 'env' ? t('The key comes from the environment variable {env}.', { env: p.env }) : p.key === 'saved' ? t('A key is saved.') : '';
}
$('keyProvider').onchange = async () => {
  $('keyValue').value = ''; $('modelsMsg').textContent = '';
  syncChoice();
  try { fillSettings(await post('/api/settings', readSettings())); await refresh(); } catch (e) { $('setError').textContent = e.message; }
};
async function setProvider(add) {
  const p = prov(keyId()), key = $('keyValue').value.trim();
  try {
    if (add && p.auth === 'key' && !key && !p.key) { $('keyMsg').textContent = t('The key is missing.'); return; }
    if (add && p.id === 'custom' && !$('setBase').value.trim()) { $('keyMsg').textContent = t('Fill in the address of the server.'); return; }
    if (key || !add) provs = await post('/api/keys', { provider: p.id, key: add ? key : '' });
    $('keyValue').value = '';
    syncProvider();
    if (add) await loadModels(); else { modelList = { groups: [], for: '' }; renderModels(); $('modelsMsg').textContent = ''; }
  } catch (e) { $('keyMsg').className = 'mute'; $('keyMsg').textContent = e.message; }
}
$('addProvider').onclick = () => setProvider(true);
$('dropProvider').onclick = () => setProvider(false);
$('getKey').onclick = () => post('/api/open-link/openrouter');

/* ---------- Google Cloud account ---------- */
let signTimer = 0;
async function checkGoogle(waited) {
  clearTimeout(signTimer);
  let s;
  try { s = await api('/api/google'); } catch (e) { $('signMsg').textContent = e.message; return null; }
  const running = s.state === 'running', ok = s.state === 'ok';
  $('signIn').hidden = running || !s.can_sign_in; $('signIn').className = ok ? 'plain' : '';
  $('signIn').textContent = ok ? t('Switch user') : t('Sign in with Google');
  $('signCancel').hidden = !running; $('saFile').hidden = running; $('signOut').hidden = !s.saved;
  const text = running ? t('Finish signing in, in the browser window that opened.')
    : ok ? (s.account ? t('Signed in as {account}.', { account: s.account }) : t('Signed in to Google Cloud.'))
    : s.state === 'expired' ? t('The sign-in has expired. Sign in again.')
    : s.state === 'unknown' ? t('A sign-in was found, but Google could not be reached to check it.')
    : t('Not signed in to Google Cloud.');
  $('signMsg').className = ok ? 's-ok' : 'mute';
  $('signMsg').textContent = s.error ? text + ' ' + s.error : text;
  if (running) signTimer = setTimeout(() => checkGoogle(true), 1500);
  else if (waited && ok && use.ai === 'google' && $('setProject').value.trim() && $('setLocation').value.trim()) loadModels();
  return s;
}
const google = async (path, method, body) => {
  try { const r = await api('/api/google' + path, { method, body: body && JSON.stringify(body) }); checkGoogle(true); return r; } catch (e) { $('signMsg').className = 'mute'; $('signMsg').textContent = e.message; return null; }
};
$('signIn').onclick = () => google('/signin', 'POST');
$('signCancel').onclick = () => google('/signin', 'DELETE');
$('signOut').onclick = () => google('', 'DELETE');
$('saFile').onclick = () => $('saInput').click();
$('saInput').onchange = async () => {
  const f = $('saInput').files[0];
  $('saInput').value = '';
  if (!f) return;
  const r = await google('/file', 'POST', { text: f.size < 100000 ? await f.text() : '' });
  if (r && r.project && !$('setProject').value.trim()) $('setProject').value = r.project;
};

/* ---------- AWS account ---------- */
function renderAws(s) {
  const ok = s.state === 'ok';
  $('awsMsg').className = ok ? 's-ok' : 'mute';
  $('awsMsg').textContent = ok ? t('Connected as {account}.', { account: s.account }) : s.state === 'none' ? t('Not connected to AWS.')
    : s.state === 'expired' ? t('AWS did not accept the keys: {error}', { error: s.error }) : t('Keys were found, but AWS could not be reached to check them.');
  $('awsKeys').hidden = ok; $('awsEdit').hidden = !ok; $('awsOut').hidden = !s.saved;
  return s;
}
async function checkAws() { try { return renderAws(await api('/api/aws')); } catch (e) { $('awsMsg').textContent = e.message; return null; } }
$('awsEdit').onclick = () => { $('awsKeys').hidden = false; $('awsId').focus(); };
$('awsOut').onclick = async () => renderAws(await api('/api/aws', { method: 'DELETE' }));
$('awsId').onpaste = (ev) => {              // the portal's block: export AWS_ACCESS_KEY_ID="..." or aws_access_key_id=...
  const text = ev.clipboardData.getData('text'), get = (name) => (text.match(new RegExp(name + '\\s*=\\s*["\']?([^"\'\\s]+)', 'i')) || [])[1];
  if (!get('aws_access_key_id')) return;
  ev.preventDefault();
  $('awsId').value = get('aws_access_key_id'); $('awsSecret').value = get('aws_secret_access_key') || ''; $('awsToken').value = get('aws_session_token') || '';
};
$('awsSave').onclick = async () => {
  try {
    await post('/api/settings', readSettings());         // the region is part of the check
    const s = renderAws(await post('/api/aws', { access_key: $('awsId').value, secret_key: $('awsSecret').value, session_token: $('awsToken').value }));
    if (s.state === 'ok') { ['awsId', 'awsSecret', 'awsToken'].forEach((id) => { $(id).value = ''; }); if (use.ai === 'aws') await loadModels(); }
  } catch (e) { $('awsMsg').className = 'mute'; $('awsMsg').textContent = e.message; }
};

async function openSettings() {
  $('setMsg').textContent = ''; $('setError').textContent = ''; $('checkOut').hidden = true; $('modelsMsg').textContent = '';
  fillSettings(await api('/api/settings'));
  renderModels(); show('settings');
  refresh().catch((e) => { $('setError').textContent = e.message; });
}
$('settingsBtn').onclick = openSettings;
$('settingsBack').onclick = () => { show(lastView); if (lastView === 'run' && last && !ACTIVE.includes(last.phase)) loadAiEstimate(); };
$('saveSettings').onclick = async () => {
  $('setError').textContent = '';
  try { fillSettings(await post('/api/settings', readSettings())); $('setMsg').textContent = t('Saved.'); } catch (e) { $('setError').textContent = e.message; }
};
$('checkAi').onclick = async () => {
  $('setError').textContent = ''; $('setMsg').textContent = t('Testing, this takes a few seconds.'); $('checkOut').hidden = true;
  try {
    const r = await post('/api/ai/check', readSettings());
    fillSettings(r.settings);
    $('setMsg').textContent = t('Saved.');
    $('checkOut').replaceChildren(...r.stages.map((x) => el('li', {}, mark(x.provider), el('span', { class: 'path' }, x.model || '–'),
      el('span', { class: x.ok ? 's-ok' : 's-no' }, t(x.stage === 'fast' ? 'First pass' : 'Second opinion') + ': ' + (x.ok ? t('answers') : x.error)))));
    $('checkOut').hidden = false;
  } catch (e) { $('setMsg').textContent = ''; $('setError').textContent = e.message; }
};

/* ---------- language ---------- */
$('langSel').replaceChildren(...I18N.languages.map((l) => el('option', { value: l.id, lang: l.id }, l.name)));
$('langSel').value = LANG;
$('setTopicLang').replaceChildren(el('option', { value: '' }, t('Same as the interface')), ...I18N.languages.map((l) => el('option', { value: l.id }, l.name)));
$('langSel').onchange = async () => {
  await post('/api/language', { language: $('langSel').value });
  const open = !$('settings').hidden;       // keep what was chosen or typed and not saved yet
  sessionStorage.setItem('keep', JSON.stringify({ types: [...sel.types], level: sel.level, sources: [...sel.sources], reached, setup: lastView === 'setup', settings: open ? readSettings() : null }));
  location.reload();
};
async function restore() {
  let kept = null;
  try { kept = JSON.parse(sessionStorage.getItem('keep')); sessionStorage.removeItem('keep'); } catch (e) { /* nothing kept */ }
  const run = await api('/api/run').catch(() => null);
  if (run && !(kept && kept.setup)) {
    show('run');
    if (renderRun(run)) timer = setInterval(poll, 600); else await poll();
  }
  if (!kept) return;
  sel.types = new Set(kept.types); sel.level = kept.level; sel.sources = new Set(kept.sources);
  renderSources(await api('/api/sources')); syncTypes(); syncLevel(); goStep(kept.reached);
  if (kept.settings) { await openSettings(); fillSettings(kept.settings); renderModels(); }
}

/* ---------- continue the last run ---------- */
api('/api/last-run').then(({ run }) => {
  if (!run || run.delivered) return;
  $('lastRunText').textContent = t('An unfinished run: {n} files from {roots}. For review: {review}. Uploaded: {uploaded}.', { n: run.scanned, roots: run.roots.join(', '), review: run.review, uploaded: run.uploaded });
  $('lastRun').hidden = false;
}).catch(() => {});
$('resumeBtn').onclick = async () => {
  try { renderRun(await post('/api/run/resume')); show('run'); await poll(); } catch (e) { $('setupError').textContent = e.message; }
};

document.querySelectorAll('a[data-link]').forEach((a) => {
  a.onclick = (ev) => { ev.preventDefault(); post('/api/open-link/' + a.dataset.link); };
});

api('/api/providers').then(async (list) => {
  provs = list;
  $('keyProvider').replaceChildren(...provs.filter((p) => p.auth.startsWith('key') && p.id !== 'openrouter').map((p) => el('option', { value: p.id }, t(p.name))));
  fillSettings(await api('/api/settings'));
  await setupReady;
  await restore();
}).catch(() => {});
const setupReady = api('/api/config').then(renderSetup).catch((e) => { $('setupError').textContent = e.message; });
