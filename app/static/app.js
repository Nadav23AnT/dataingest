const token = document.querySelector('meta[name=token]').content;
const $ = (id) => document.getElementById(id);
const fmt = (n) => Math.round(n || 0).toLocaleString('en-US');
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

const TYPE_LABELS = { pdf: 'PDF', word: 'Word', excel: 'Excel', ppt: 'PowerPoint', text: 'טקסט', mail: 'דוא"ל', images: 'תמונות סרוקות', archives: 'ארכיונים' };
const LEVEL_LABELS = { conservative: 'שמרני', balanced: 'מאוזן', strict: 'אגרסיבי' };
const REASONS = {
  temp_or_system: 'קובץ מערכת או זמני', type_not_selected: 'סוג קובץ שלא נבחר', empty: 'קובץ ריק',
  duplicate: 'כפילות מלאה', link: 'קיצור דרך', cloud_only: 'נמצא רק בענן',
  header_mismatch: 'התוכן לא תואם לסיומת', no_access: 'אין הרשאה', unreadable: 'לא ניתן לקריאה',
  older_version: 'גרסה ישנה', draft: 'טיוטה', draft_suspect: 'חשד לטיוטה', version_unclear: 'גרסה אחרונה לא ברורה',
  password_protected: 'מוגן בסיסמה', scanned_no_text: 'סרוק, בלי טקסט', corrupt: 'קובץ פגום', too_large: 'מסמך גדול מאוד', too_slow: 'הקריאה נתקעה', bad_name: 'שם קובץ לא תקין', no_text: 'כמעט בלי טקסט',
  user_rule: 'חוק תיקייה שמור', user_excluded: 'הוחרג בתור האישור',
  ai_irrelevant: 'AI: לא רלוונטי למאגר', ai_unsure: 'AI לא הצליח להכריע',
};
const WHY = {
  cloud_only: 'הקבצים האלה יושבים ב-OneDrive ולא הורדו למחשב. אישור יוריד אותם בשלב ההעלאה.',
  header_mismatch: 'הסיומת אומרת דבר אחד והתוכן דבר אחר, למשל קובץ HTML שנשמר בשם pdf.',
  draft_suspect: 'שם הקובץ מרמז על טיוטה, ואין לידו גרסה סופית.',
  version_unclear: 'יש כמה גרסאות של אותו מסמך באותה תיקייה.',
  password_protected: 'אי אפשר לקרוא את התוכן בלי סיסמה, ולכן גם סוכן AI לא יוכל.',
  scanned_no_text: 'המסמך הוא תמונה סרוקה בלי שכבת טקסט. בלי OCR הוא ריק לסוכנים.',
  corrupt: 'הקובץ לא נפתח כמו שצריך. ייתכן שהוא שבור.',
  no_text: 'כמעט אין בקובץ טקסט.',
  too_large: 'המסמך גדול מ-200MB ולכן לא נפתח כאן. אפשר לאשר אותו להעלאה בלי בדיקת תוכן.',
  too_slow: 'קריאת המסמך לא הסתיימה תוך דקה ונעצרה, כדי לא לתקוע את הריצה.',
  ai_unsure: 'שני המודלים לא היו בטוחים מספיק, אז ההחלטה אצלך.',
};
const STATE = { excluded: 'הוחרג', review: 'לאישור', failed: 'נכשל' };
const LAYERS = { rules: 'חוקים', scan: 'סריקה', content: 'תוכן וגרסאות', ai: 'AI', user: 'החלטה שלך' };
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
  $('tokSrc').textContent = picked.length === 0 ? 'בחירת מקור' : picked.length === 1 ? picked[0].name : `${picked.length} מקורות`;
  const names = Object.keys(cfgTypes).filter((id) => sel.types.has(id)).map((id) => TYPE_LABELS[id] || id);
  $('tokTypes').textContent = reached < 2 ? '…' : names.length === 0 ? 'בחירת סוגים' : names.length <= 2 ? names.join(' ו-') : `${names[0]}, ${names[1]} ועוד ${names.length - 2}`;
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
    const del = el('button', { class: 'del', 'aria-label': 'להסיר את ' + s.name + ' מהרשימה' }, '×');
    del.onclick = async () => renderSources(await api('/api/sources/' + s.id, { method: 'DELETE' }));
    const row = el('div', { class: 'src' }, pick);
    if (!s.reachable) row.append(el('span', { class: 'gone' }, 'אין גישה כרגע'));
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
    const btn = el('button', { type: 'button', class: 'plain' }, 'לבחור תיקייה');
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

const AX = { src: 0.90, m1: 0.68, m2: 0.46, keep: 0.29, drop: 0.17, ask: 0.06 };
const ATINT = { keep: '#0E8A62', drop: '#7C858F', ask: '#B87400', unsure: '#B87400', none: '#1F3FE0' };
const smooth = (u) => (u < 0.5 ? 4 * u ** 3 : 1 - ((-2 * u + 2) ** 3) / 2);
document.querySelectorAll('.lbl').forEach((l) => { l.style.right = ((1 - Number(l.dataset.x)) * 100) + '%'; });

function drawAi(ctx, W, H, t) {
  const a = last.ai, base = H - 78, total = Math.max(1, a.total);
  [AX.m1, AX.m2].forEach((x, k) => {
    ctx.strokeStyle = '#E9EDF2'; ctx.lineWidth = 1.5; ctx.globalAlpha = 0.9;
    ctx.beginPath(); ctx.ellipse(x * W, H * 0.4, 16, 52, 0, 0, 6.3); ctx.stroke();
    ctx.globalAlpha = 0.25; ctx.beginPath(); ctx.ellipse(x * W, H * 0.4, 24 + 4 * Math.sin(t / 400 + k), 62, 0, 0, 6.3); ctx.stroke();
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
  if (sorter.aiQueue.length && t - sorter.lastSpawn > 110) {
    sorter.lastSpawn = t;
    sorter.aiFlying.push({ ...sorter.aiQueue.shift(), t0: t });
  }
  sorter.aiFlying = sorter.aiFlying.filter((f) => t - f.t0 < (f.second ? 3400 : 2400));
  const leg = (p, q, v) => p + (q - p) * smooth(Math.max(0, Math.min(1, v)));
  for (const f of sorter.aiFlying) {
    const u = (t - f.t0) / (f.second ? 3400 : 2400), laneY = H * f.lane, endX = AX[f.out] * W, endY = tops[f.out] - 12;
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
  const trays = [...$('trays').children].map((t) => { const r = t.getBoundingClientRect(); return r.left - box.left + r.width / 2; });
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
  const t = now || performance.now();
  if (sorter.queue.length && t - sorter.lastSpawn > 90) {
    sorter.lastSpawn = t;
    sorter.flying.push({ k: sorter.queue.shift(), t0: t, dur: 900 + Math.random() * 500, sx: W / 2 + (Math.random() - 0.5) * 60, rot: (Math.random() - 0.5) * 1.2 });
  }
  sorter.flying = sorter.flying.filter((f) => t - f.t0 < f.dur);
  for (const f of sorter.flying) {
    const u = (t - f.t0) / f.dur, e = u < 0.5 ? 4 * u ** 3 : 1 - ((-2 * u + 2) ** 3) / 2;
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
  const titles = { scanning: 'סורק את הקבצים', dedup: 'מחפש כפילויות', content: 'בודק תוכן וגרסאות', ai: 'AI מסווג את מה שנשאר', upload: 'מעלה ל-bucket', done: s.delivered ? 'ההעלאה הסתיימה' : s.ai.ran ? 'המיון הסתיים' : 'המיון המקומי הסתיים', stopped: 'הריצה נעצרה', error: 'הריצה נכשלה' };
  $('runTitle').textContent = titles[s.phase] || s.phase;
  $('runRoot').textContent = s.root;
  const upFail = s.upload.failed && !active ? `${fmt(s.upload.failed)} קבצים לא עלו. הם נשארו ברשימה, ואפשר לנסות שוב. ` : '';
  $('runError').textContent = s.error || upFail || (s.ai_error ? `סיווג ה-AI נעצר: ${s.ai_error} המיון המקומי נשמר במלואו. אפשר לבדוק את החיבור ב"חיבור ויעד" ולנסות שוב.` : '');
  $('stopBtn').hidden = !active;
  $('newBtn').hidden = active;
  $('reviewBtn').hidden = active || s.review === 0;
  if (active) { $('aiBtn').hidden = true; $('aiNote').hidden = true; }
  const toUpload = s.pending - s.upload.done;
  $('uploadBtn').hidden = active || s.review > 0 || aiLeft > 0 || toUpload <= 0 || needsApproval;
  $('uploadBtn').textContent = s.upload.failed ? `לנסות שוב את מה שלא עלה (${fmt(toUpload)})` : `השלב הבא: העלאה ל-bucket (${fmt(toUpload)})`;
  $('handoffBtn').hidden = active || !s.delivered;
  $('handoffBtn').className = toUpload > 0 ? 'plain' : 'go';
  $('upBar').hidden = !s.upload.ran;
  $('upBar').firstElementChild.style.width = (s.upload.bytes_total ? 100 * s.upload.bytes_done / s.upload.bytes_total : s.upload.ran ? 100 : 0) + '%';
  $('aWait').textContent = fmt(s.ai.total - s.ai.done); $('aKeep').textContent = fmt(s.ai.keep);
  $('aDrop').textContent = fmt(s.ai.drop); $('aAsk').textContent = fmt(s.ai.ask);
  $('reviewBtn').className = aiLeft > 0 ? 'plain' : 'go';
  $('reviewBtn').textContent = aiLeft > 0 ? `לדלג על AI ולעבור לאישור (${fmt(s.review)})` : `השלב הבא: תור האישור (${fmt(s.review)})`;

  const afterRules = s.scanned - s.decided_rules;
  const afterContent = afterRules - s.decided_content;
  setNum('nScanned', s.scanned);
  setNum('trScanned', s.scanned);
  setNum('nAfterRules', afterRules);
  setNum('nAfterContent', afterContent);
  const tokens = s.ai.tokens_in + s.ai.tokens_out;
  setNum('nTokens', tokens);
  $('tokSub').textContent = s.ai.ran ? `טוקנים, ב-${fmt(s.ai.calls)} קריאות. ${fmt(s.ai.cached)} תשובות מהמטמון` : 'טוקנים של AI עד כאן';
  if (s.ai.ran) { setNum('nAfterAi', afterContent - s.decided_ai); $('aiSub').textContent = `אחרי סיווג AI. ${fmt(s.ai.second_opinions)} קיבלו חוות דעת שנייה`; }
  else { $('nAfterAi').textContent = '–'; shown.delete('nAfterAi'); $('aiSub').textContent = 'אחרי סיווג AI'; }
  setNum('tPending', s.pending);
  setNum('tExcluded', s.excluded);
  setNum('tReview', s.review);
  setNum('tFailed', s.failed);

  let live = '';
  if (s.phase === 'dedup') live = `${fmt(s.hash_done)} / ${fmt(s.hash_total)}`;
  if (s.phase === 'content') live = `${fmt(s.extract_done)} / ${fmt(s.extract_total)}`;
  if (s.phase === 'ai') live = `${fmt(s.ai.done)} / ${fmt(s.ai.total)}`;
  if (s.phase === 'upload') live = `${fmt(s.upload.done)} / ${fmt(s.upload.total)}`;
  $('progress').textContent = active ? [live, s.current].filter(Boolean).join('  ') : `${s.elapsed} שניות`;

  const sum = s.pending + s.excluded + s.review + s.failed;
  const inv = $('invariant');
  inv.className = 'note num' + (sum === s.scanned ? '' : ' off');
  inv.textContent = sum === s.scanned
    ? `כל ${fmt(s.scanned)} הקבצים שנסרקו נמצאים באחת מארבע הערימות. אף קובץ לא נעלם בדרך.`
    : `אי התאמה: נסרקו ${fmt(s.scanned)} אבל בערימות יש ${fmt(sum)}.`;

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
  $('aiBtn').textContent = `השלב הבא: סיווג AI (${fmt(e.files)})`;
  $('aiNote').textContent = `ה-AI עובר קודם על ${fmt(e.files)} קבצים, כולל החשודים כטיוטה, כדי שתור האישור שלך יהיה קצר ככל האפשר. הערכה: כ-${fmt(e.tokens)} טוקנים. נשלח רק תקציר קצר של כל קובץ, לא הקובץ עצמו.`;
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
      const x1 = p.left - box.left, y1 = p.top + p.height / 2 - box.top, x2 = c.right - box.left, y2 = c.top + c.height / 2 - box.top, mid = (x1 + x2) / 2;
      const path = svgEl('path'); path.setAttribute('d', `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`); svg.append(path);
    });
  });
}
window.addEventListener('resize', drawTreeLines);

function nodeEl(n, depth, order) {
  const box = el('button', { class: 'box', type: 'button', 'aria-pressed': editing === n.id }, el('strong', {}, n.name), el('span', { class: 'num' }, fmt(n.count)));
  if (n.new) box.append(el('small', {}, 'חדש בריצה הזו'));
  box.style.animationDelay = (depth * 0.25 + order.i++ * 0.03) + 's';
  box.onclick = () => openEditor(n);
  const kids = n.kids.map((k) => nodeEl(k, depth + 1, order));
  if (n.more) kids.push(el('p', { class: 'mute' }, `ועוד ${fmt(n.more)} ענפים קטנים יותר`));
  return el('div', { class: 'n' + (kids.length ? '' : ' leaf') }, box, ...(kids.length ? [el('div', { class: 'kids' }, ...kids)] : []));
}

function renderForest() {
  const f = forestData;
  $('ctx').hidden = f.trees.length === 0;
  const filter = $('srcFilter');
  filter.replaceChildren(el('span', { class: 'mute' }, 'להציג:'), ...['כל המקורות', ...f.sources].map((name, i) => {
    const b = el('button', { type: 'button', 'aria-pressed': (ctxSource === null ? 0 : ctxSource + 1) === i }, name);
    b.onclick = () => { ctxSource = i === 0 ? null : i - 1; loadContext(); };
    return b;
  }));
  filter.hidden = f.sources.length < 2;
  $('forestN').textContent = fmt(f.total);
  const order = { i: 0 };
  $('forest').replaceChildren(svgEl('svg'), ...f.trees.map((t) => nodeEl(t, 0, order)));
  $('approve').hidden = !f.needs_approval;
  $('approveTitle').textContent = `נוספו ${fmt(f.new_count)} ענפים חדשים, ולכן המבנה מחכה לאישור שלך.`;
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
  $('neTitle').textContent = 'עריכת הענף: ' + n.name;
  $('neName').value = n.name;
  const fixed = n.id === 'general' || n.id === 'unclassified';
  const others = forestData.nodes.filter((x) => x.id !== n.id && x.id !== 'general');
  $('neMove').replaceChildren(el('option', { value: '' }, 'שורש (בלי הורה)'), ...others.map((x) => el('option', { value: x.id }, x.name)));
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
  $('hWarn').textContent = h.failed ? `${fmt(h.failed)} קבצים לא עלו ולכן אינם ב-manifest. אפשר לחזור למיון ולנסות שוב.` : '';
  const tile = (n, text) => el('div', {}, el('strong', { class: 'num' }, fmt(n)), el('span', {}, text));
  $('hSum').replaceChildren(tile(h.documents, 'קבצים ב-bucket'), tile(h.collections.length, `נושאים ב-${fmt(h.forest.length)} עצים`),
    tile(h.needs_ocr, 'מסומנים "דורש OCR"'), tile(h.sources.filter((x) => x.count).length, 'מקורות'));
  const item = (n) => el('li', {}, el('div', {}, el('b', {}, n.name, ...(n.kids.length || n === n.root ? [el('code', {}, n.id)] : [])), el('span', { class: 'num' }, fmt(n.count))),
    ...(n.kids.length ? [el('ul', {}, ...n.kids.map(item))] : []));
  $('hColls').replaceChildren(...h.forest.map((r) => { r.root = r; return item(r); }));
  const pad = (a, b) => a + ' '.repeat(Math.max(2, 34 - a.length)) + b;
  $('hLayout').textContent = [h.bucket, '  raw/', ...h.sources.filter((x) => x.count).map((x) => pad(`    ${x.id}/`, `${fmt(x.count)}  ${x.name}`)),
    '  manifest/', `    run_id=${h.run_id}/`, pad('      documents.jsonl', `${fmt(h.documents)} rows`),
    pad('      collections.jsonl', `${fmt(h.collections.length)} rows`)].join('\n');
  $('hSql').replaceChildren(...h.sql.map((q, i) => {
    const pre = el('pre', {}, q.sql);
    const btn = el('button', {}, 'להעתיק');
    btn.onclick = async () => {
      try { await navigator.clipboard.writeText(q.sql); btn.textContent = 'הועתק'; }
      catch (e) { const r = document.createRange(); r.selectNodeContents(pre); getSelection().removeAllRanges(); getSelection().addRange(r); btn.textContent = 'סומן, Ctrl+C'; }
      setTimeout(() => { btn.textContent = 'להעתיק'; }, 1800);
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
  try { $('exportMsg').textContent = 'הדוח נשמר: ' + (await post('/api/run/export')).path; } catch (e) { $('runError').textContent = e.message; }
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
  $('groupTitle').textContent = `${REASONS[rev.reason] || rev.reason}, ${fmt(count)} קבצים`;
  $('groupWhy').textContent = WHY[rev.reason] || '';
  rev.files = await api('/api/run/review?reason=' + encodeURIComponent(rev.reason));
  rev.picked.clear();
  $('revNote').textContent = rev.files.length < count ? `מוצגים ${fmt(rev.files.length)} הראשונים מתוך ${fmt(count)}.` : '';
  $('revRows').replaceChildren(...rev.files.map((f) => {
    const box = el('input', { type: 'checkbox', 'aria-label': 'לסמן את ' + f.name });
    box.onclick = (ev) => { ev.stopPropagation(); if (box.checked) rev.picked.add(f.id); else rev.picked.delete(f.id); syncPicked(); };
    const date = f.mtime ? new Date(f.mtime * 1000).toLocaleDateString('he-IL') : '';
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
  const key = ev.key.toLowerCase();
  if (key === 'a' || key === 'ש') $('dOk').click();
  else if (key === 'x' || key === 'ס') $('dEx').click();
  else if (ev.key === 'ArrowDown' && rev.files[i + 1]) showDetail(rev.files[i + 1]);
  else if (ev.key === 'ArrowUp' && rev.files[i - 1]) showDetail(rev.files[i - 1]);
  else return;
  ev.preventDefault();
});

/* ---------- settings ---------- */
const SET = { project: 'setProject', location: 'setLocation', bucket: 'setBucket', bq_dataset: 'setDataset', split_ratio: 'setSplitRatio', split_min: 'setSplitMin',
  base_url: 'setBase', claude_location: 'setClaudeLoc', scan_workers: 'setScanW', extract_workers: 'setExtractW', ai_workers: 'setAiW', upload_workers: 'setUploadW' };
const pick = { fast: { provider: 'vertex', model: '' }, strong: { provider: 'vertex', model: '' } };
let provs = [], modelList = { groups: [], for: '' }, claudeOn = 0, showOff = false;
const prov = (id) => provs.find((p) => p.id === id) || { name: id, family: 'custom' };

// our own marks: a letter on a tint. A file in static/providers/ takes its place.
const MARKS = { gemini: 'G', claude: 'C', openai: 'O', deepseek: 'D', mistral: 'M', custom: '⌁' };
function mark(id) {
  const p = prov(id);
  if (p.icon) return el('img', { class: 'mark', src: p.icon, alt: '' });
  return el('span', { class: 'mark m-' + p.family, 'aria-hidden': 'true' }, MARKS[p.family] || '?');
}

function readSettings() {
  const out = Object.fromEntries(Object.entries(SET).map(([k, id]) => {
    const f = $(id);
    return [k, f.type === 'number' ? (f.value === '' ? null : Number(f.value)) : f.value.trim()];
  }));
  return { ...out, claude_on_vertex: claudeOn, provider_fast: pick.fast.provider, model_fast: pick.fast.model, provider_strong: pick.strong.provider, model_strong: pick.strong.model };
}
function fillSettings(cfg) {
  Object.entries(SET).forEach(([k, id]) => { $(id).value = cfg[k] ?? ''; });
  claudeOn = cfg.claude_on_vertex;
  Object.assign(pick.fast, { provider: cfg.provider_fast, model: cfg.model_fast });
  Object.assign(pick.strong, { provider: cfg.provider_strong, model: cfg.model_strong });
  $('aFast').replaceChildren(mark(cfg.provider_fast), cfg.model_fast);
  $('aStrong').replaceChildren(mark(cfg.provider_strong), cfg.model_strong);
}

function radio(which, provider, m) {
  const on = pick[which].provider === provider && pick[which].model === m.id;
  const r = el('input', { type: 'radio', name: 'pick-' + which, 'aria-label': (which === 'fast' ? 'סיווג ראשון: ' : 'חוות דעת שנייה: ') + m.id });
  r.checked = on;
  r.disabled = !m.ok && !on;
  r.onchange = () => { Object.assign(pick[which], { provider, model: m.id }); $('setMsg').textContent = 'הבחירה עוד לא נשמרה.'; };
  return el('td', { class: 'pick' }, r);
}
function renderModels() {
  const t = $('modelTable');
  t.querySelectorAll('tbody').forEach((b) => b.remove());
  let off = 0, on = 0;
  modelList.groups.forEach((g) => {
    const p = prov(g.provider), body = el('tbody', {});
    body.append(el('tr', { class: 'grp' }, el('th', { colspan: '4', scope: 'rowgroup' }, mark(g.provider), p.name,
      p.in_project ? '' : el('span', { class: 'out' }, 'הטקסט יוצא מהפרויקט שלך אל הספק'))));
    if (g.error) body.append(el('tr', {}, el('td', { colspan: '4', class: 's-no' }, g.error)));
    g.models.forEach((m) => {
      const chosen = ['fast', 'strong'].some((w) => pick[w].provider === g.provider && pick[w].model === m.id);
      if (m.ok) on++; else off++;
      if (!m.ok && !showOff && !chosen) return;
      body.append(el('tr', { class: m.ok ? '' : 'off' }, el('td', { class: 'name' }, mark(g.provider), el('span', { class: 'path' }, m.id)),
        radio('fast', g.provider, m), radio('strong', g.provider, m),
        el('td', { class: m.ok ? 's-ok' : 's-no', title: m.note }, m.ok ? 'זמין' : 'לא זמין', !m.ok && showOff ? el('span', { class: 'why path' }, m.note) : '')));
    });
    t.append(body);
  });
  t.hidden = !modelList.groups.length;
  $('showOff').hidden = !off;
  $('showOff').textContent = showOff ? 'להסתיר את הלא זמינים' : `להציג גם ${off} שלא זמינים בפרויקט ובאזור`;
  return on;
}
$('showOff').onclick = () => { showOff = !showOff; renderModels(); };

async function loadModels() {
  if (!$('setProject').value.trim() || !$('setLocation').value.trim()) { $('modelsMsg').textContent = 'ממלאים Project ID ואזור, ואז אפשר למשוך את הרשימה.'; return; }
  $('loadModels').disabled = true;
  $('modelsMsg').textContent = 'מושך את הרשימה ובודק כל מודל מול הפרויקט והאזור.';
  try {
    modelList = await post('/api/models', readSettings());
    const n = renderModels();
    $('modelsMsg').textContent = n ? `${n} מודלים זמינים. בוחרים אחד לכל שלב ושומרים.` : 'לא נמצא מודל זמין. הפירוט בטבלה.';
  } catch (e) { $('modelsMsg').textContent = e.message; }
  $('loadModels').disabled = false;
}
$('loadModels').onclick = loadModels;

function syncProvider() {
  const p = prov($('keyProvider').value), claude = p.id === 'vertex_claude', custom = p.id === 'custom';
  const active = claude ? !!claudeOn : custom ? !!$('setBase').value : !!p.key;
  $('keyField').hidden = claude; $('baseField').hidden = !custom; $('claudeField').hidden = !claude;
  $('dropProvider').hidden = !active || p.key === 'env';
  $('keyMsg').textContent = p.key === 'env' ? `המפתח נלקח ממשתנה הסביבה ${p.env}.` : p.key === 'saved' ? 'יש מפתח שמור.' : '';
  $('keyValue').value = '';
}
$('keyProvider').onchange = syncProvider;
async function setProvider(add) {
  const p = prov($('keyProvider').value);
  try {
    if (p.id === 'vertex_claude') claudeOn = add ? 1 : 0;
    else {
      const key = $('keyValue').value.trim();
      if (p.id === 'custom' && !add) $('setBase').value = '';
      if (add && p.auth === 'key' && !key && !p.key) { $('keyMsg').textContent = 'חסר מפתח.'; return; }
      if (key || !add) provs = await post('/api/keys', { provider: p.id, key: add ? key : '' });
    }
    syncProvider();
    await loadModels();
  } catch (e) { $('keyMsg').textContent = e.message; }
}
$('addProvider').onclick = () => setProvider(true);
$('dropProvider').onclick = () => setProvider(false);

$('settingsBtn').onclick = async () => {
  $('setMsg').textContent = ''; $('setError').textContent = ''; $('checkOut').hidden = true; $('modelsMsg').textContent = '';
  const cfg = await api('/api/settings');
  modelList = await api('/api/models');
  fillSettings(cfg); renderModels(); syncProvider(); show('settings');
  if (cfg.project && cfg.location && modelList.for !== `${cfg.project}/${cfg.location}`) loadModels();
};
$('settingsBack').onclick = () => { show(lastView); if (lastView === 'run' && last && !ACTIVE.includes(last.phase)) loadAiEstimate(); };
$('saveSettings').onclick = async () => {
  $('setError').textContent = '';
  try { fillSettings(await post('/api/settings', readSettings())); $('setMsg').textContent = 'נשמר.'; } catch (e) { $('setError').textContent = e.message; }
};
$('checkAi').onclick = async () => {
  $('setError').textContent = ''; $('setMsg').textContent = 'בודק, זה לוקח כמה שניות.'; $('checkOut').hidden = true;
  try {
    const r = await post('/api/ai/check', readSettings());
    fillSettings(r.settings);
    $('setMsg').textContent = 'נשמר.';
    $('checkOut').replaceChildren(...r.stages.map((x) => el('li', {}, mark(x.provider), el('span', { class: 'path' }, x.model || '–'),
      el('span', { class: x.ok ? 's-ok' : 's-no' }, (x.stage === 'fast' ? 'סיווג ראשון: ' : 'חוות דעת שנייה: ') + (x.ok ? 'עונה' : x.error)))));
    $('checkOut').hidden = false;
  } catch (e) { $('setMsg').textContent = ''; $('setError').textContent = e.message; }
};

/* ---------- continue the last run ---------- */
api('/api/last-run').then(({ run }) => {
  if (!run || run.delivered) return;
  $('lastRunText').textContent = `יש ריצה שלא הושלמה: ${fmt(run.scanned)} קבצים מ-${run.roots.join(', ')}. ${fmt(run.review)} לאישור, ${fmt(run.uploaded)} הועלו.`;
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
  $('keyProvider').replaceChildren(...provs.filter((p) => p.id !== 'vertex').map((p) => el('option', { value: p.id }, p.name)));
  fillSettings(await api('/api/settings'));
}).catch(() => {});
api('/api/config').then(renderSetup).catch((e) => { $('setupError').textContent = e.message; });
