'use strict';

/* ==================== Core DOM, Formatting & API Helpers ==================== */
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function I(k, cls = '') {
  const paths = (icons[k] || icons['info'])
    .map(([tag, at]) => `<${tag} ${Object.entries(at).map(([n, v]) => `${n}="${esc(v)}"`).join(' ')}/>`)
    .join('');
  return `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
}

const icon = (k, hue = '') => `<span class="tint ${hue}">${I(k, 'lg')}</span>`;
const btn = (act, txt, i = '', cls = 'white', extra = '') => `<button type="button" class="${cls}" data-do="${act}" ${extra}>${i ? I(i) : ''}${txt}</button>`;
const link = (act, txt, extra = '') => `<button data-do="${act}" class="link" ${extra}>${txt} ${I('chevron-right', 'sm')}</button>`;
const chip = (v, c = '') => `<span class="tag ${c}">${esc(v)}</span>`;
const progress = n => `<div class="progress"><i style="width:${Math.min(100, n)}%"></i></div>`;
const empty = (k, t, p = '', action = '') => `<div class="empty">${icon(k)}<h3>${esc(t)}</h3><p>${esc(p)}</p>${action}</div>`;
const opts = (l, val) => l.map(([k, t]) => `<option value="${esc(k)}" ${k === val ? 'selected' : ''}>${esc(t)}</option>`).join('');
const field = (id, ph, v = '') => `<div class="field">${I('search')}<input id="${id}" value="${esc(v)}" placeholder="${esc(ph)}" aria-label="${esc(ph)}"></div>`;
const bytes = n => !n ? '0 B' : n >= 1073741824 ? (n / 1073741824).toFixed(2) + ' GB' : n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
const fmtDur = s => s ? [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map(x => String(x).padStart(2, '0')).join(':') : '时长未知';
const pagehead = (title, subtitle = '', act = '') => `<div class="pagehead between"><div><h1>${esc(title)}</h1>${subtitle ? `<p class="sub">${esc(subtitle)}</p>` : ''}</div><div class="line">${act}</div></div>`;
const mainTarget = () => $('#wbMain') || panel;

/* ==================== Application State ==================== */
const panel = document.getElementById('page');
const dlg = document.getElementById('modal');
const inbox = '00_自动归类';
const controls = [
  ['idle_seconds', '空闲时间（秒）', 30, 3600],
  ['cpu_percent', 'CPU 使用率上限（%）', 5, 95],
  ['gpu_percent', 'GPU 使用率上限（%）', 5, 95],
  ['minimum_free_mb', '最低可用显存（MB）', 256, 16384],
];

let D;
let view = 'home';
let files = new Map();
let rev = 0;
let toastTimer;
let modalRev = 0;
let manual = {};
let busy = false;
let uploading = false;
let current = '';
let dirPath = '';
let docSearch = '';
let docStatus = '';
let docSort = 'name';
let reader = null, dragged = null;
let rememberQueue = Promise.resolve();
let docView = 'list';
let searchOrigin = null, listObserver = null;
function capturePosition() {
  const row=scrollY>0 ? $$('.dmRow').find(el=>el.getBoundingClientRect().bottom>50) : null;
  return {top:scrollY, index:Number(row?.dataset.index)||0, path:row?.querySelector('.dmPick').value, offset:row?.getBoundingClientRect().top,
    focus:document.activeElement.closest('.dmRow')?.querySelector('.dmPick').value,
    side:$('.wbSide')?.scrollTop || 0};
}
function restorePosition(pos) {
  if (!pos) return;
  const rows=$$('.dmRow');
  const find=path=>rows.find(el=>el.querySelector('.dmPick').value===path);
  const anchor=pos.path && find(pos.path);
  if(pos.focus) find(pos.focus)?.querySelector('button')?.focus({preventScroll:true});
  if($('.wbSide')) $('.wbSide').scrollTop=pos.side;
  window.scrollTo({top:anchor ? scrollY+anchor.getBoundingClientRect().top-pos.offset : pos.top,behavior:'instant'});
}
function searchDocs(query) {
  if(!query) return view==='docs'?clearDocs():selectCourse('');
  if(!docSearch) searchOrigin=view==='docs' ? {dirPath,docStatus,position:capturePosition()} : null;
  docSearch=query;
  dirPath=docStatus='';
  picked.clear();
  go('docs');
}
function clearDocs() {
  const prev=docSearch && searchOrigin;
  searchOrigin=null;
  if(!prev) return selectCourse(dirPath);
  picked.clear();
  dirPath=prev.dirPath;
  docStatus=prev.docStatus;
  docSearch='';
  go('docs',prev.position);
}
let tick2 = 0;
let lastSig = '';
let polling = false;
let slots = 0;
let observer;
let fetchTimer = 0;
let dlTimer = 0;
let styleDraft = null;
let styleCourse = '';
const queue = [];

const C = () => D.catalog;
const indexed = () => D.files.filter(x => x.status !== 'pending').length;
const shelves = () => C().libs.map(x => [x.key, x.name]);
const display = k => C().libs.find(x => x.key === k)?.name || k || '资料根目录';
const visualProgress = () => `<p class="sub">已提取结构 ${D.visual.done} 页 · 已核对 ${D.visual.verified} 页</p>`;
const keyAttr = k => `data-k="${esc(k)}"`;
const isImg = f => ['png', 'jpg', 'jpeg', 'webp', 'bmp'].includes(f.ext);
const thumb = f => isImg(f) ? `<img class="thumb" alt="" data-img="${f.id}">` : icon('file-text', f.ext === 'pdf' ? 'gold' : 'blue');
const label = f => f.status === 'ready' ? chip('已索引') : f.status === 'warn' ? chip('需核对', 'amber') : chip('待索引', 'neutral');
const frameState = m => m.visual ? ({ pending: '待分析', scan: '筛选中', paused: '已暂停', reading: '识别中', failed: '未完成', risk: '有疑点', done: '完成' })[m.visual.state] : '';
const speechState = m => ({ done: '转写完成', running: '转写中', paused: '已暂停', failed: '转写失败', error: '读取失败', silent: '无可用语音', risk: '有疑点', pending: '待转写' })[m.state] || '已登记';

/* ==================== Network, Toast & Modal ==================== */
function say(msg) {
  clearTimeout(toastTimer);
  $('#toast').textContent = msg;
  toastTimer = setTimeout(() => { $('#toast').textContent = ''; }, 3500);
}

function fail(e) {
  const msg = e.message === 'Failed to fetch' ? '本机会话已结束，请重新打开管理中心。' : e.message;
  if (dlg.open && $('#err')) $('#err').textContent = msg;
  else say(msg);
}

function modal(title, body, actions = '', wide = false) {
  modalRev++;
  dlg.task = {};
  dlg.oninput = null;
  dlg.className = wide ? 'wide' : '';
  dlg.innerHTML = `<div class="modalhead between"><h2 class="clip">${esc(title)}</h2>${btn('close', '', 'x', 'icon', 'aria-label="关闭"')}</div><div class="modalbody">${body}<div class="error" id="err"></div></div>${actions ? `<div class="modalfoot">${actions}</div>` : ''}`;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTo(0, 0);
  return modalRev;
}

dlg.onclose = () => {
  if (!dlg.open) {
    modalRev++;
    dlg.task = {};
    dlg.innerHTML = '';
  }
};

async function refresh(reset = false) {
  if (busy) {
    if (reset) {
      while (busy) await new Promise(r => setTimeout(r, 60));
      return refresh(true);
    }
    return;
  }
  busy = true;
  $('#refresh svg').classList.add('spin');
  try {
    D = await api('home');
    files = new Map(D.files.map(f => [f.id, f]));
    foot();
    if (reset) {
      const sameDirectory=view==='docs' && $('.dmTop .crumb:last-child')?.dataset.k===dirPath;
      go(view,sameDirectory ? capturePosition() : null);
    }
  } finally {
    busy = false;
    $('#refresh svg').classList.remove('spin');
  }
}
