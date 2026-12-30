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

let key = location.hash.slice(1) || sessionStorage.s;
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
async function api(path, body = {}, name) {
  const headers = { 'X-Session': key };
  if (name) headers['X-File'] = encodeURIComponent(name);
  const r = await fetch('/' + path, { method: 'POST', headers, body: name ? body : JSON.stringify(body), cache: 'no-store' });
  if (r.ok && ['image', 'videoFrame'].includes(path)) return r.blob();
  const j = await r.json();
  if (!r.ok) throw Error(j.error || '操作失败');
  return j;
}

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

/* ==================== Thumbnails & Image Loading ==================== */
function setImage(el, blob) {
  if (!el?.isConnected) return;
  const url = URL.createObjectURL(blob);
  el.onload = el.onerror = () => URL.revokeObjectURL(url);
  el.src = url;
}

async function pump() {
  while (slots < 3 && queue.length) {
    const el = queue.shift();
    if (!el.isConnected) continue;
    slots++;
    api('image', { id: el.dataset.img, small: true })
      .then(b => setImage(el, b))
      .catch(() => el.replaceWith(document.createTextNode('图片')))
      .finally(() => { slots--; pump(); });
  }
}

function thumbnails() {
  observer?.disconnect();
  observer = new IntersectionObserver(es => {
    for (const e of es) {
      if (e.isIntersecting) {
        observer.unobserve(e.target);
        queue.push(e.target);
      }
    }
    pump();
  }, { rootMargin: '70px' });
  $$('[data-img]').forEach(el => observer.observe(el));
}

/* ==================== Document Viewer & Outline ==================== */
function inkTree(o) {
  const spans = o.ink?.spans || [];
  const chars = Array.from(o.body || '');
  const palette = new Set(Array.from('红橙黄绿青蓝紫粉白黑'));
  let html = '';
  let pos = 0;
  for (const x of spans) {
    if (x.start < pos || x.end > chars.length || chars.slice(x.start, x.end).join('') !== x.text || !palette.has(x.color)) continue;
    html += esc(chars.slice(pos, x.start).join('')) + `<mark data-ink="${x.color}" title="原图 · ${x.color}色字">${esc(x.text)}</mark>`;
    pos = x.end;
  }
  return html + esc(chars.slice(pos).join(''));
}

function structureView(x) {
  const o = x.outline;
  if (!o) return '';
  if (o.state === 'pending') return '<div class="notice gap">千问视觉结构待提取。接电、空闲且低负载时自动继续。</div>';
  const ok = o.state === 'verified';
  const matched = o.audit === 'match';
  const risk = o.audit === 'risk' || o.audit === 'failed';
  const state = ok ? '人工已确认' : matched ? (o.basis || '自动通过') : o.state === 'failed' ? '提取失败' : risk ? '分析时看图' : '待本地核验';
  const palette = [...new Set((o.ink?.spans || []).map(a => a.color))];
  const legend = palette.length ? '<div class="inkLegend">原图字色 ' + palette.map(k => `<span data-ink="${esc(k)}">${esc(k)}色</span>`).join('') + '</div>' : '';
  const diff = o.diff ? `<details class="diff"><summary>查看首处文字差异</summary><p>首轮　${esc(o.diff[0])}</p><p>复查　${esc(o.diff[1])}</p></details>` : '';
  return `<section class="outline gap"><div class="between"><h3>千问视觉结构</h3>${chip(state, risk || o.state === 'failed' ? 'amber' : ok || matched ? '' : 'neutral')}</div>
  <p class="sub">${esc(o.reason || '结构由本地模型生成。')}${risk ? '。全量分析时由 AI 对照原图，无需逐页手动确认。' : ''}</p>
  ${diff}${legend}<pre class="tree">${inkTree(o)}</pre>
  <div id="visualEditor" hidden><p class="sub">一行一个节点，每级缩进两个空格，前面可加减号。仅确认与原图一致的内容。相同页面将共享本次修改，原件保持原样。</p><textarea id="editTree" spellcheck="false" maxlength="15000">${esc(o.body)}</textarea>
  <div class="line">${btn('stopEdit', '取消') + btn('verify', '与原图一致，确认保存', 'check', 'green')}</div></div>
  ${btn('editTree', ok ? '修订结构' : '核对与修订', 'pencil', 'white', 'id="beginEdit"')}</section>`;
}

// Cache only the active document. A fresh open always rechecks the source hash.
let reader=null, preloadTimer, rememberQueue=Promise.resolve();
function startReading(id,d) {
  clearTimeout(preloadTimer);
  reader={id,hash:d.h,total:d.total,page:d.page,images:new Map(),info:new Map([[d.page,Promise.resolve(d)]])};
}
function readPage(id,page,kind='info'){
  const session=reader;
  if(view!=='docs'||session?.id!==id) return api(kind,{id,page});
  const cache=kind==='info'?session.info:session.images;
  if(!cache.has(page)){
    const request=api(kind,{id,page,expectedHash:session.hash}).catch(err=>{
      cache.delete(page);
      throw err;
    });
    cache.set(page,request);
  }
  return cache.get(page);
}
function rememberReading(id,d){
  const session=reader;
  if(view!=='docs'||session?.id!==id||session.hash!==d.h)return;
  session.page=d.page;
  for(const cache of [session.info,session.images]){
    for(const n of cache.keys()) if(Math.abs(n-d.page)>1)cache.delete(n);
  }
  if(d.total<=1)return;
  rememberQueue=rememberQueue.then(()=>api('readingPage',{hash:d.h,page:d.page})).catch(()=>{});
  clearTimeout(preloadTimer);
  preloadTimer=setTimeout(async()=>{
    const visible=()=>reader===session && view==='docs' && session.page===d.page && !document.hidden && $('#drPage,#jumpnum');
    for(const n of [d.page+1,d.page-1]){
      if(n<1||n>d.total||!visible())continue;
      try{
        const next=await readPage(id,n);
        if(next.visual && visible())await readPage(id,n,'image');
      }catch{ /* Foreground access retries and reports errors. */ }
    }
  },450);
}
document.addEventListener('keydown',e=>{
  if(view!=='docs'||!reader||e.isComposing||$('#dmPopup'))return;
  const jump=dlg.open?$('#jumpnum'):$('#drPage');
  if(!jump || !jump.isConnected || (!dlg.open&&!$('.drawer.open')))return;
  if(e.ctrlKey&&e.key.toLowerCase()==='g'){
    e.preventDefault();jump.focus();jump.select();return;
  }
  if(e.ctrlKey||e.metaKey||e.altKey||e.shiftKey||e.target.closest('input,textarea,select,[contenteditable]'))return;
  const {id,total,page}=reader;
  const next={ArrowLeft:page-1,ArrowRight:page+1,Home:1,End:total}[e.key];
  if(!Number.isInteger(next))return;
  e.preventDefault();
  if(next<1||next>total||next===page)return;
  (dlg.open?window.fullPreview:window.openDoc)(id,next).catch(fail);
});

async function openDoc(id, page = 1, extract = false) {
  const f = files.get(id);
  if (!f) throw Error('资料已变化，请刷新');
  const ticket = modal(f.name, '正在读取…', '', true);
  const x = extract ? await api('info',{id,page,extract}) : await readPage(id,page);
  if (modalRev !== ticket || !dlg.open) return;
  if(view==='docs'){
    if(reader?.id!==id||reader.hash!==x.h||extract) startReading(id,x);
    rememberReading(id,x);
  }
  const more = x.total > 1
    ? `<div class="flex">${btn('pageBack', '', 'chevron-left', 'white', `data-id="${id}" data-n="${page - 1}" ${page === 1 ? 'disabled' : ''}`)}<input type="number" id="jumpnum" style="width:75px" value="${page}" min="1" max="${x.total}"> / ${x.total}${btn('pageNext', '', 'chevron-right', 'white', `data-id="${id}" data-n="${page + 1}" ${page === x.total ? 'disabled' : ''}`)}</div>`
    : '';
  modal(
    f.name,
    `<small class="clip" title="${esc(f.path)}">${esc(f.path)}</small>${x.visual ? '<div class="gap"><img id="preview" class="preview" alt="正在加载原图"></div>' : ''}
    ${structureView(x)}<div class="gap between"><h3>${x.preview ? '千问整页预览 · 待核对' : x.visual ? '文件自带文字与备注' : '原文'}</h3>${label(f)}</div>
    ${x.processed ? `<div class="doc">${esc(x.text || '此页没有额外的文本层，可对照整页原图和上方结构。')}</div>` : '<p class="sub">暂无文字缓存，可按需提取当前页。</p>'}`,
    more + '<div class="grow"></div>' + (x.visual && !x.processed ? btn('extract', '千问读取整页', 'scan-text', 'light', `data-id="${id}" data-n="${page}"`) : '') + btn('moveFileModal', '移动 / 重命名', 'folder-input', 'white', `data-k="${esc(f.path)}"`) + btn('deleteFileModal', '删除', 'trash', 'white', `data-k="${esc(f.path)}"`) + btn('editFile', '调整归类', 'pencil', 'green', `data-id="${id}" data-h="${x.h}"`),
    true
  );
  if ($('#beginEdit')) {
    const toggle = editing => {
      $('#beginEdit').hidden = editing;
      $('#visualEditor').hidden = !editing;
      $('.tree').hidden = editing;
      if (editing) $('#editTree').focus();
    };
    dlg.task = {
      editTree: () => toggle(true),
      stopEdit: () => toggle(false),
      verify: async () => {
        if (!$('#preview')?.naturalWidth) throw Error('请先等待原图加载并核对');
        const t = modalRev;
        await api('verify', { id, page, h: x.h, version: x.outline.version, body: $('#editTree').value });
        await refresh();
        if (t === modalRev && dlg.open) {
          reader?.info.delete(page);
          await (view==='docs' ? window.fullPreview : openDoc)(id, page);
          await refresh(true);
        }
      },
    };
  }
  if ($('#jumpnum')) {
    if (view==='docs') $('#jumpnum').onkeydown = e => { if (e.key === 'Enter') e.target.blur(); };
    $('#jumpnum').onchange = e => (view==='docs' ? window.fullPreview : openDoc)(id, Math.max(1, Math.min(x.total, parseInt(e.target.value, 10) || 1))).catch(fail);
  }
  const pic = $('#preview');
  if (pic) setImage(pic, await readPage(id,page,'image'));
}

/* ==================== Navigation, Progress & Overview ==================== */
function foot() {
  const m = D.monitor;
  $('#foot').innerHTML = `<button type="button" class="statusBtn" data-do="progress" title="查看本地处理进度"><i class="dot ${m.paused || !m.live ? 'wait' : ''}"></i>${m.paused ? '已暂停' : m.live ? '运行中' : '已停止'}</button>`;
}

function go(k) {
  view = k;
  rev++;
  $('#nav').innerHTML = [
    ['home', '总览', 'layout-dashboard'],
    ['docs', '资料管理', 'library-big'],
    ['style', '归纳设置', 'notebook-pen'],
    ['settings', '系统设置', 'settings-2'],
  ].map(([v, t, i]) => btn('go', t, i, view === v ? 'sel' : '', `data-v="${v}"`)).join('');
  window.scrollTo(0, 0);
  if (k === 'home') home();
  if (k === 'docs') docs();
  if (k === 'style') stylePage();
  if (k === 'settings') {
    settings();
    extras().catch(fail);
  }
}

function batchTrack(rem) {
  let base = 0;
  try {
    if (rem <= 0) {
      localStorage.removeItem('localrag_batch_base');
      return { base: 0, done: 0 };
    }
    base = Number(localStorage.getItem('localrag_batch_base') || 0);
    if (!base || rem > base) {
      base = rem;
      localStorage.setItem('localrag_batch_base', String(base));
    }
  } catch (_) {
    base = rem;
  }
  return { base, done: Math.max(0, base - rem) };
}

function progressTime(seconds) {
  const n = Math.max(0, Math.floor(seconds));
  return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
    .slice(n < 3600 ? 1 : 0).map(v => String(v).padStart(2, '0')).join(':');
}

// The top meter tracks the run, the lower one tracks the current unit of work.
const workGroups = [
  ['准备资料', ['准备处理','检查资料清单','归档投递箱','扫描资料目录','检查音视频']],
  ['音视频处理', ['音视频转写','转写音频片段','筛选关键帧','识别视频画面','校准语音时间','关联视频画面与语音']],
  ['文档索引', ['建立文档索引','清理失效索引']],
  ['视觉提取', ['提取视觉结构','更新资料分类']],
  ['复核整理', ['独立复查','章节整理','标注文字颜色']],
  ['结果检查', ['检查处理结果','核对跨页差异']]
];
let workRun = null;

function percentLabel(pct) {
  return pct === null ? '进行中' : pct > 0 && pct < 0.1 ? '<0.1%' : Number(pct.toFixed(1)) + '%';
}

function currentWork() {
  const m = D.monitor;
  const info = m.info || {};
  const background = (m.live || m.busy) && info.state?.startsWith('正在');
  if (!manual.running && !m.busy && !background) return null;
  const w = manual.running ? manual : background ? info : {};
  const phase = w.phase || w.state?.replace(/^正在/, '') || '准备处理';
  const n = w.current || w.position || 0, total = w.total || 0;
  const page = w.page || 0, pages = w.pages || 0;
  const index = phase === '建立文档索引';
  const visual = ['提取视觉结构','独立复查','标注文字颜色','检查处理结果'].includes(phase);
  const unit = visual ? '页' : ['转写音频片段','校准语音时间'].includes(phase) ? '段'
    : phase === '识别视频画面' ? '帧' : phase === '章节整理' ? '章' : phase === '更新资料分类' ? '项' : '份';
  const counter = !total ? '' : phase === '筛选关键帧'
    ? `${progressTime(Math.max(0,n-1))} / ${progressTime(total)}`
    : `第 ${n} / ${total} ${unit}`;
  const extracted = index && pages && w.step !== '提取页面';
  const location = index && pages ? `${extracted ? '已提取' : '第'} ${page} / ${pages} 页`
    : visual && page ? `原件第 ${page} 页` : '';
  const fileRatio = index && pages ? Math.max(0, page - (extracted ? 0 : 1)) / pages : 0;
  const phaseRatio = total ? Math.min(1, Math.max(0, (n - 1 + fileRatio) / total)) : 0;
  const local = index ? fileRatio : phaseRatio;
  const pct = local > 0 ? Math.min(99.9, local * 100) : null;

  const id = (manual.running ? 'manual' : 'idle') + (w.started || w.pid || '');
  if (workRun?.id !== id) workRun = {id, high:0, media:C().media.length > 0};
  if (workGroups[1][1].includes(phase) && (total || w.file)) workRun.media = true;
  const groups = workGroups.filter((_, i) => i !== 1 || workRun.media);
  const groupIndex = groups.findIndex(([, names]) => names.includes(phase));
  const group = groups[groupIndex];
  if (group) {
    // Repeated substeps (e.g. per-video frame scans) must not rewind the run.
    const names = group[1];
    const part = (names.indexOf(phase) + phaseRatio) / names.length;
    workRun.high = Math.max(workRun.high, Math.min(99.9, 100 * (groupIndex + part) / groups.length));
  }
  const overall = workRun.high || null;
  const stage = group ? `阶段 ${groupIndex + 1} / ${groups.length} · ${group[0]}` : phase;
  const now = Date.now() / 1000;
  const elapsed = w.started ? progressTime(now - w.started) : '';
  const age = w.updated ? Math.max(0, Math.floor(now - w.updated)) : 0;
  const timing = [elapsed && '已用 ' + elapsed, age >= 15 && '当前步骤 ' + progressTime(age)].filter(Boolean).join(' · ');
  const note = [counter, location, w.step].filter(Boolean).join(' · ');
  return { active:true, complete:false, phase, pct, overall, stage, badge:m.paused ? '正在暂停' : '处理中',
    label:percentLabel(pct), overallLabel:percentLabel(overall), note, file:w.file || '', timing, age, counter, location };
}

function progressInfo() {
  const work = currentWork();
  if (work) return work;
  const v = D.visual;
  const count = D.files.length;
  const doneFiles = indexed();
  const total = v.total || 0;
  const pending = v.pending || 0;
  const awaiting = v.awaiting_review || 0;
  const media = C().media;
  const finished = media.filter(x => ['done', 'risk', 'silent'].includes(x.state) && (!x.visual || ['done', 'risk'].includes(x.visual.state))).length;
  const remIndex = Math.max(0, count - doneFiles);
  const remMedia = Math.max(0, media.length - finished);
  const failed = (v.failed || 0) + (v.checks?.failed || 0);
  const rem = remIndex + pending + awaiting + remMedia + failed;
  const { base, done: batchDone } = batchTrack(rem);
  const hasData = count > 0 || media.length > 0;
  const complete = hasData && rem === 0;
  const pct = !hasData ? 0 : complete ? 100 : base ? Math.min(99.9, Math.round(1000 * batchDone / base) / 10) : 0;
  const m = D.monitor;
  let note = '等待导入资料';
  if (complete) {
    note = total ? `处理完成 · 共 ${total} 页` : `处理完成 · 共 ${count} 份`;
    if (media.length) note = (count ? note + ' · ' : '') + `音视频 ${finished} 份`;
  } else if (hasData) {
    const unit = (remIndex === 0 && remMedia === 0) ? '页' : '项';
    let phase = remIndex ? '待继续索引' : remMedia ? '待处理音视频' : pending ? '待继续提取' : '待继续核验';
    if (failed && rem === failed) phase = '有失败页，点击进度重试';
    note = `${phase} · 剩余 ${rem} ${unit}（本批 ${batchDone} / ${base}）`;
  }
  const badge = m.paused ? '已暂停' : complete ? '已就绪' : failed ? '待重试' : m.state || '等待中';
  if (!m.paused) workRun = null;
  const overall = complete ? 100 : workRun?.high || pct;
  const current = count ? 100 * doneFiles / count : media.length ? 100 * finished / media.length : 0;
  return { note, badge, complete, active:false, overall, stage:note, pct:current,
    overallLabel:overall ? percentLabel(overall) : hasData ? '待处理' : '暂无资料',
    phase:count ? '文档索引' : media.length ? '音视频处理' : '当前任务',
    counter:hasData ? `${count ? doneFiles : finished} / ${count || media.length} 份` : '',
    label:!hasData ? '—' : current ? percentLabel(current) : '待处理' };
}

function workTrack(info, overall = false) {
  const pct = overall ? info.overall : info.pct;
  const busy = pct === null;
  const aria = busy ? '' : `aria-valuenow="${Number(pct.toFixed(1))}"`;
  const style = busy ? `width:32%;animation-delay:-${Math.floor(performance.now() % 3200)}ms` : `width:${pct}%`;
  return `<span class="track ${overall ? 'runTrack' : 'stepTrack'}${busy ? ' workBusy' : ''}" role="progressbar" aria-label="${overall ? '整体进度' : '具体进度 · ' + esc(info.phase)}" aria-valuemin="0" aria-valuemax="100" ${aria}><i style="${style}"></i></span>`;
}

function compactWork(info = progressInfo()) {
  const main = `<span class="miniLine"><span>整体进度</span><b>${esc(info.overallLabel)}</b></span>
    ${workTrack(info,true)}`;
  if (!info.active) return main;
  return main + `<span class="miniLine miniStep"><span class="clip">${esc(info.phase)}</span><span>${esc(info.label)}</span></span>
    ${workTrack(info)}`;
}

function stepSummary(info) {
  if (!info.active) return '';
  const name = info.file.split(/[\\/]/).pop();
  const detail = [info.phase, info.file, info.note, info.timing].filter(Boolean).join(' · ');
  return `<span class="stepSummary" title="${esc(detail)}">
    <span class="stepSubject">${name ? I('file-text','sm') : ''}<span class="clip">${esc(name || info.phase)}</span></span>
    <span class="stepPosition">${esc(info.location || info.counter || info.timing)}</span>
    ${workTrack(info)}<span class="stepValue">${esc(info.label)}</span>
    ${info.age >= 60 ? '<span class="stepWait">等待响应</span>' : ''}
  </span>`;
}

function runMeter(info) {
  return `<span class="runHeading"><strong>整体进度</strong>
      <span class="runBadge${info.active ? ' processing' : ''}">${esc(info.badge)}</span>
    </span>
    <span class="runLine"><b>${esc(info.overallLabel)}</b><span>${esc(info.stage)}</span></span>
    ${workTrack(info,true)}`;
}

function stepMeter(info) {
  const file = info.file || '';
  return `<span class="stepHeading"><strong>具体进度</strong><span class="stepName">${esc(info.phase)}</span>
      <b>${esc(info.label)}</b></span>
    ${workTrack(info)}
    ${file ? `<span class="stepFile" title="${esc(file)}">${I('file-text','sm')}<span>${esc(file)}</span></span>` : ''}
    <span class="stepMeta"><span>${esc(info.active ? info.note : info.counter)}</span>
      ${info.timing ? `<span class="stepClock">${esc(info.timing)}</span>` : ''}</span>
    ${info.age >= 60 ? '<span class="stepWait">暂无新进度，等待当前步骤返回</span>' : ''}`;
}

const HERO_ART = `<svg class="heroArt" viewBox="0 0 360 170" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
<circle cx="255" cy="46" r="24" fill="#FFF7D6" opacity=".95"/>
<path d="M125 112c28-24 62-28 96-10 34 18 76 14 139-8v76H125v-58Z" fill="#9BC9F2" opacity=".45"/>
<path d="M60 126c52-22 108-20 162-2 42 14 90 12 138-6v52H60v-44Z" fill="#7AB6EC" opacity=".52"/>
<path d="M0 144c72-12 144-6 216 4 48 7 96 4 144-6v28H0v-26Z" fill="#5E9FE0" opacity=".32"/>
<path d="M196 122l14-34 10 34h-24Z" fill="#FFFFFF" opacity=".92"/>
<path d="M210 88l18 28-14 6-4-34Z" fill="#DCEBFF" opacity=".88"/>
<rect x="292" y="54" width="16" height="62" rx="3" fill="#FFFFFF"/>
<rect x="292" y="68" width="16" height="9" fill="#2A6EBC"/>
<rect x="292" y="88" width="16" height="9" fill="#2A6EBC"/>
<path d="M289 54h22l-3-11h-16l-3 11Z" fill="#2A6EBC"/>
<path d="M294 43h12l-6-9-6 9Z" fill="#1E62B0"/>
<path d="M262 128c14-14 34-18 56-16 16 1 30 6 42 14v22H252l10-20Z" fill="#2A6EBC" opacity=".78"/>
<path d="M180 42c6-4 12-4 18 0m18 10c5-3 10-3 15 0" stroke="#3B79C2" stroke-width="1.6" stroke-linecap="round" opacity=".55"/>
</svg>`;

function hero() {
  const v = D.visual;
  const m = D.monitor;
  const info = progressInfo();
  const { active } = info;
  const allCount = D.files.length + C().media.length;
  const totalSize = D.files.reduce((n, f) => n + (f.size || 0), 0) + C().media.reduce((n, f) => n + (f.size || 0), 0);
  const readyPages = (v.verified || 0) + ((v.checks || {}).vision || 0) + ((v.checks || {}).native || 0) + ((v.checks || {}).rules || 0);
  return `<button type="button" data-do="progress" class="dualHero" aria-label="查看整体进度和具体进度">
    <span class="heroBanner">${HERO_ART}<span class="heroTop">${runMeter(info)}</span></span>
    ${stepSummary(info)}
  </button>
  <div class="heroBody">
    <div class="heroStats">
      <div class="heroStat"><span>全部资料</span><b>${allCount} 份</b><small>${bytes(totalSize)}</small></div>
      <div class="heroStat ok"><span>已核验页面</span><b>${readyPages} 页</b><small>${v.total ? `共 ${v.total} 视觉页 · ` : ''}${shelves().length} 个知识库</small></div>
    </div>
    <div class="line">${btn('index', active ? '处理中' : '立即处理', 'play', 'green', active ? 'disabled' : '')}${m.paused || (!m.live && !active) ? btn('resume', '恢复', 'play', 'white') : btn('pause', '暂停', 'pause', 'white')}</div>
  </div>`;
}

function detailProgress(update = false) {
  const v = D.visual;
  const c = v.checks || {};
  const info = progressInfo();

  const ready = (v.verified || 0) + (c.vision || 0) + (c.native || 0) + (c.rules || 0);
  const needImg = v.review_pending ?? ((c.risk || 0) + (v.failed || 0) + (c.failed || 0));
  const wait = (v.pending || 0) + (v.awaiting_review || 0);
  const failed = (v.failed || 0) + (c.failed || 0);
  const footHtml = (needImg ? btn('health', '查看疑点页', 'scan-eye', 'white') : '') +
    (failed ? btn('retryIndex', '重试失败页', 'refresh-cw', 'green', manual.running || D.monitor.busy ? 'disabled' : '') : '');
  const content = `
    <div class="progHead dualHead">
      <div class="runPanel">${runMeter(info)}</div>
      ${info.active ? `<div class="stepPanel">${stepMeter(info)}</div>` : ''}
    </div>
    ${info.active ? '<div class="workHint">整体按阶段等权估算。具体进度跟随当前文件或步骤，切换时重新计数。</div>' : ''}
    <div class="workTotals">已索引 ${indexed()} / ${D.files.length} 份文档 · 视觉处理共 ${v.total || 0} 页</div>
    <div class="progGrid">
      <div class="progCard ok"><span>可直读正文</span><b>${ready}</b><small>含规则放行和机器核验</small></div>
      <div class="progCard warn"><span>需回查原图</span><b>${needImg}</b><small>含疑点及超长/异常页</small></div>
      <div class="progCard"><span>待本地处理</span><b>${wait}</b><small>${v.pending ? `待提取 ${v.pending} · ` : ''}待核验 ${v.awaiting_review || 0}</small></div>
    </div>
    <details class="progMore"><summary>查看详细分类</summary>
      <div class="between row"><span>人工已确认</span><b>${v.verified || 0} 页</b></div>
      <div class="between row"><span>视觉核验通过</span><b>${c.vision || 0} 页</b></div>
      <div class="between row"><span>文本对照 / 规则放行</span><b>${(c.native || 0) + (c.rules || 0)} 页</b></div>
      <div class="between row"><span>机器识别疑点（含已复核）</span><b>${c.risk || 0} 页</b></div>
      <div class="between row"><span>提取失败 / 复核失败</span><b>${v.failed || 0} / ${c.failed || 0} 页</b></div>
    </details>`;
  if (update) {
    const box = $('#liveProgress');
    if (!box) return;
    const expanded = box.querySelector('details')?.open;
    box.innerHTML = content;
    if (expanded) box.querySelector('details').open = true;
    const actions = $('#workActions');
    if (actions && actions.innerHTML !== footHtml) actions.innerHTML = footHtml;
    return;
  }
  modal('本地知识处理', `<div id="liveProgress">${content}</div>
    <div id="workActions" class="line">${footHtml}</div>
    <p class="sub gap">接电且电脑空闲时后台自动推进；重试会同步资料并重新处理失败项。公式和疑点请对照原图确认。</p>`);
  poll();
}

function libraryCards() {
  const libs = shelves();
  if (D.files.some(f => !f.shelf)) libs.push(['', '资料根目录']);
  return `<div class="between section"><h2>知识库</h2>${link('go', '全部资料', 'data-v="docs"')}</div><div class="shelves">${libs.map(([k, t]) => {
    const fs = D.files.filter(x => x.shelf === k);
    const ms = C().media.filter(m => m.path.startsWith(k + '/'));
    const total = fs.length + ms.length;
    const done = fs.filter(x => x.status !== 'pending').length + ms.filter(x => ['done', 'risk', 'silent'].includes(x.state) && (!x.visual || ['done', 'risk'].includes(x.visual.state))).length;
    const chs = new Set(fs.map(x => x.chapter).filter(Boolean)).size;
    return `<button class="shelf" data-do="collection" ${keyAttr(k)}><span class="cover">${I('folder', 'lg')}</span><span class="grow"><strong class="clip">${esc(t)}</strong><small class="clip">已就绪 ${done} / ${total} 份${chs ? ` · ${chs} 章节` : ''}</small><span class="track"><span style="width:${total ? 100 * done / total : 0}%"></span></span></span>${I('chevron-right', 'sm')}</button>`;
  }).join('')}</div>`;
}

function wireDrop() {
  if ($('#shelf')) $('#shelf').onchange = e => { current = e.target.value; };
  for (const el of $$('[data-drop]')) {
    el.ondragover = e => { e.preventDefault(); el.classList.add('over'); };
    el.ondragleave = () => el.classList.remove('over');
    el.ondrop = e => {
      e.preventDefault();
      el.classList.remove('over');
      const k = el.dataset.drop === 'auto' ? inbox : $('#shelf')?.value;
      if (!k) return say('请先新建知识库');
      if ([...e.dataTransfer.items].some(x => x.webkitGetAsEntry?.()?.isDirectory)) return importBox(k);
      upload([...e.dataTransfer.files], k).catch(fail);
    };
  }
}

const GUIDE_STEPS = [
  ['1', '准备本地模型', '按本机硬件推荐一键后台下载检索与视觉模型，支持断点续传。', 'modelWizard', '打开模型管理 →'],
  ['2', '导入课程资料', '拖入 PDF / PPT / 图片 / 音视频，或通过视频链接直接归入对应知识库。', 'importHub', '去导入资料 →'],
  ['3', '本地建立索引', '点上方「立即处理」或等接电空闲自动推进，完成文本与视觉结构核验。', 'progress', '查看处理进度 →'],
  ['4', '接入 AI 工具', '一键接入 DeepSeek Harness、Antigravity、Claude Desktop 或 Cursor，即可让 AI 读取本地知识库。', 'mcpSetup', '接入 AI 工具 →'],
];

function guideDismissed() {
  try { return localStorage.getItem('anchorrag_guide_dismissed') === '1'; } catch (_) { return false; }
}

function guideStepsHtml() {
  return `<div class="guideSteps">${GUIDE_STEPS.map(([n, title, desc, action, cta, extra = '']) =>
    `<button type="button" class="guideStep" data-do="${action}" ${extra}><span class="stepNum">${n}</span><b>${esc(title)}</b><small>${esc(desc)}</small><span class="guideGo">${esc(cta)}</span></button>`
  ).join('')}</div>`;
}

function guideCard() {
  if (guideDismissed()) return '';
  return `<section class="panel guideCard" id="guideCard">
    <div class="between">
      <div><h2>初次使用 · 4 步上手流程</h2><p class="sub">所有资料留在本机处理，只需按以下四步即可让 AI 精准读取你的知识库</p></div>
      ${btn('dismissGuide', '我知道了，不再显示', 'check', 'white')}
    </div>
    ${guideStepsHtml()}
  </section>`;
}

function openGuideModal() {
  modal(
    'AnchorRAG 使用流程指引',
    `<p class="sub">按以下 4 步即可完成本地多模态知识库搭建，并在 AI 客户端中精准检索与整理课程资料：</p>
     ${guideStepsHtml()}
     <div class="notice gap"><b>小贴士：</b>日常问答直接让 AI 调用 <code>search</code>；整理资料先用 <code>summary_plan</code>，按返回模式和任务号继续。资料均保存在本地 <code>Documents/</code> 目录，随时可在文件管理器中整理。</div>`,
    btn('close', '关闭', '', 'green'),
    true
  );
}

function home() {
  const pendingInbox = C().inbox.length;
  const inboxBar = pendingInbox
    ? `<div class="inboxBar"><span>投递箱有 <b>${pendingInbox}</b> 份待确认或待处理资料</span><div class="line">${btn('inbox', '查看投递箱', 'inbox', 'white')}${btn('shelfFolder', '打开目录', 'folder-open', 'white', keyAttr(inbox))}</div></div>`
    : '';
  mainTarget().innerHTML =
    pagehead('知识库总览', '', btn('guideModal', '使用指引', 'info', 'white') + btn('new', '新建知识库', 'plus', 'white') + btn('importHub', '导入资料', 'upload', 'green'))
    + `<section class="panel hero heroFull">${hero()}</section>`
    + (D.moveWarning ? '<section class="panel" role="alert"><b>资料移动需要核对</b><p>' + esc(D.moveWarning) + '</p><p>文件已保留。请在资源管理器中核对两处内容，确认原件位置后刷新。</p></section>' : '')
    + guideCard()
    + inboxBar
    + libraryCards()
    + '<div class="dropStrip" data-drop="auto">拖入文件到此处自动归类，或点右上角「导入资料」选择课程与视频链接</div>';
  wireDrop();
  thumbnails();
}

/* ==================== Documents Browser ==================== */
const picked = new Set();
const docParent = path => path.split('/').slice(0,-1).join('/');
const docName = path => path.split('/').pop();
let shown = [], lastPick = -1, pickScope = '', dragged = null;
const docApi = (op, args) => api('documents', {op, ...args});

function docs(position=null) {
  listObserver?.disconnect();
  listObserver=null;
  const dirs = new Set([...D.dirs, ...shelves().map(([k]) => k)]);
  while (dirPath && !dirs.has(dirPath)) dirPath = docParent(dirPath);
  current = dirPath.split('/')[0];
  const scope = JSON.stringify([dirPath, docSearch, docStatus]);
  if (pickScope !== scope) picked.clear();
  pickScope = scope;
  lastPick = -1;
  const query = docSearch.toLowerCase().replaceAll('\\','/');
  const filtering = !!(query || docStatus);
  const crumbs = [btn('cd','全部资料','','crumb',keyAttr(''))];
  let path = '';
  for (const part of dirPath ? dirPath.split('/') : []) {
    path += (path ? '/' : '') + part;
    crumbs.push(btn('cd',esc(path === current ? display(part) : part),'','crumb',keyAttr(path)));
  }
  const media = C().media.map((m,i) => ({
    ...m, media:true, id:'media'+i, name:docName(m.path), ext:docName(m.path).split('.').pop().toLowerCase(),
    status:m.error || [m.state,m.visual?.state].includes('failed') ? 'failed' :
      [m.state,m.visual?.state].includes('risk') ? 'warn' :
      ['done','silent'].includes(m.state) && (!m.visual || m.visual.state === 'done') ? 'ready':'pending'
  }));
  const pool = [...D.files,...media].filter(f => !dirPath || f.path.startsWith(dirPath+'/'));
  const folders = new Map();
  for (const path of dirs) {
    if(docStatus || (query ? !path.toLowerCase().includes(query) &&
      !display(docName(path)).toLowerCase().includes(query) : docParent(path)!==dirPath)) continue;
    folders.set(path,{path,name:dirPath ? docName(path) : display(path),dir:true,count:0,size:0,mtime:0});
  }
  const state = f => f.status==='failed' ? 'failed' : f.risks || f.status==='warn' ? 'risk' :
    f.status==='pending' ? 'pending' : 'ready';
  for (const f of pool) {
    let parent=docParent(f.path);
    const flag=state(f);
    while(parent) {
      const d=folders.get(parent);
      if(d){
        d.count++;
        d.size+=f.size || 0;
        d.mtime=Math.max(d.mtime,f.mtime || 0);
        d[flag]=(d[flag]||0)+1;
      }
      parent=docParent(parent);
    }
  }
  const sort = (a,b) => (docSort !== 'name' && (b[docSort] || 0)-(a[docSort] || 0)) ||
    a.name.localeCompare(b.name,'zh-CN',{numeric:true});
  const matches = pool.filter(f => (filtering || docParent(f.path)===dirPath) &&
    f.path.toLowerCase().includes(query) && (!docStatus || state(f)===docStatus)).sort(sort);
  const all = [...[...folders.values()].sort(sort),...matches];
  if(query) {
    const rank=f=>f.name.toLowerCase()===query ? 0 : f.name.toLowerCase().includes(query) ? 1 : 2;
    all.sort((a,b)=>rank(a)-rank(b));
  }
  const available = new Set(all.map(f=>f.path));
  for (const path of picked) if (!available.has(path)) picked.delete(path);
  const grid = docView==='grid';
  shown=all;
  const chunk=grid?40:64;
  let rendered=Math.min(all.length,Math.max(chunk,position ? Math.max(position.index,all.findIndex(f=>f.path===position.path))+chunk : 0));
  function row(f,i) {
    const flag = f.dir ? ['failed','risk','pending'].find(k=>f[k]) : state(f);
    const label = {failed:'处理失败',risk:'机器提示',pending:'待处理'}[flag];
    const badge = label ? chip((f.dir ? f[flag]+' 份' : '') + (f.media && flag==='pending'
      ? (f.visual ? frameState(f) : speechState(f)) || label : label),flag==='pending'?'neutral':'amber') : '';
    const name = `<b class="clip" title="${esc(f.path)}">${esc(f.name)}</b>`;
    const note=noteButton(f.path);
    const glyph = I(f.dir?'folder':isImg(f)?'image':f.media?'files':'file-text','sm');
    const info=f.dir ? (flag ? '' : f.count ? f.count+' 份资料' : '空文件夹') : bytes(f.size);
    const summary=f.dir ? `共 ${f.count} 份资料 · ${bytes(f.size)} · 待处理 ${f.pending||0} · 机器提示 ${f.risk||0} · 失败 ${f.failed||0}` : '';
    const location = filtering && docParent(f.path) ? `<small class="clip">${esc(docParent(f.path))}</small>` : '';
    const body = grid ? (f.dir ? `<span class="dmFolder">${glyph}</span>` : thumb(f)) +
      name+location+`<small>${info}</small>`+badge :
      `<span class="dmGlyph${f.dir?' dmFolderIcon':''}">${glyph}</span><span class="grow">${name}${location}</span>${badge}${info?`<small class="dmSize">${info}</small>`:''}`;
    return `<div class="dmRow ${grid?'tileWrap':'docrowWrap'}" data-index="${i}" title="${summary}" draggable="true">
      <input class="dmPick" type="checkbox" aria-label="选择 ${esc(f.name)}" value="${esc(f.path)}">
      <button type="button" class="${grid?'tile panel':'docrow'}" data-do="${f.dir?'cd':f.media?'mediaList':'open'}"
        ${keyAttr(f.path)} data-id="${esc(f.id)}">${body}</button>
      ${note}<div class="${grid?'tileOps':'docOps'}">${btn('docMenu','','ellipsis-vertical','icon','aria-label="更多操作"')}</div>
    </div>`;
  }
  mainTarget().innerHTML = `<section class="dm">
    <div class="dmTop"><div class="crumbs">${crumbs.join('<span class="sep">/</span>')}</div>
      <div class="line">${dirPath ? noteButton(dirPath) : ''}${dirPath ? btn('newSubdir','新建','folder-plus','white','title="新建文件夹"') : ''}
      ${dirPath ? btn('fetchModal','视频下载','download','white',keyAttr(dirPath)+' title="粘贴 B 站等视频链接，下载到当前文件夹"') : ''}
      ${dirPath ? btn('import','移动导入','upload','green',keyAttr(dirPath)+' title="移动所选文件，原位置不保留。Ctrl+V 按剪切或复制粘贴"') : btn('importHub','导入资料','upload','green')}
      ${btn('docMore','','ellipsis-vertical','icon','aria-label="目录操作"')}</div></div>
    <div class="dmBar" id="dmTools">
      <select id="docState" aria-label="筛选状态">${opts([['','全部状态'],['pending','待处理'],['risk','机器提示'],['failed','处理失败'],['ready','已就绪']],docStatus)}</select>
      <select id="docSort" aria-label="排序">${opts([['name','按名称'],['mtime','最近修改'],['size','从大到小']],docSort)}</select>
      ${filtering ? btn('clearDocs','清除筛选','x','link') : ''}
      <div class="toggle">${['list','grid'].map((v,i)=>btn('docView','',i?'grid-2x2':'list',docView===v?'sel':'',keyAttr(v)+' aria-label="'+(i?'网格':'列表')+'"')).join('')}</div>
    </div>
    <div class="dmBar" id="dmBatch" hidden></div>
    <div id="filelist">${all.length ? `<div class="${grid?'filegrid':'panel doclist'}">${shown.slice(0,rendered).map(row).join('')}</div>` :
    empty('inbox', filtering?'没有匹配的资料':'当前目录暂无资料',filtering?'清除筛选后可查看全部内容':dirPath?'拖入文件可复制到这里，也可以拖入视频链接或点击「视频下载」':'点击左侧 ＋ 新建知识库')}
    ${all.length ? `<small id="dmCount">共 ${all.length} 项</small>` : ''}</div>
    </section>`;
  $('#docState').onchange = e => { docStatus=e.target.value; docs(); };
  $('#docSort').onchange = e => { docSort=e.target.value; docs(); };
  bindDocRows();
  syncSelection();
  if(grid) thumbnails();
  if(rendered<shown.length) {
    const marker=$('#dmCount'), list=$('#filelist').firstElementChild;
    listObserver=new IntersectionObserver(([entry],batch)=>{
      if(!entry.isIntersecting || !list.isConnected) return;
      batch.unobserve(marker);
      const start=rendered;
      rendered=Math.min(shown.length,start+chunk);
      list.insertAdjacentHTML('beforeend',shown.slice(start,rendered).map((f,i)=>row(f,start+i)).join(''));
      bindDocRows(start);
      syncSelection();
      if(grid) for(const el of list.querySelectorAll('.dmRow:nth-child(n+'+(start+1)+') [data-img]')) observer?.observe(el);
      if(rendered<shown.length) batch.observe(marker);
    },{rootMargin:'650px'});
    listObserver.observe(marker);
  }
  restorePosition(position);
}

function syncSelection() {
  const count = picked.size;
  $('#dmTools').hidden = !!count;
  const bar = $('#dmBatch');
  bar.hidden = !count;
  $('.dm').classList.toggle('choosing',!!count);
  for (const box of $$('.dmPick')) {
    box.checked = picked.has(box.value);
    box.parentElement.classList.toggle('chosen',box.checked);
  }
  if (!count) { lastPick=-1; bar.replaceChildren(); return; }
  bar.innerHTML = `<label class="line"><input id="dmAll" type="checkbox" aria-label="全选当前结果">已选 ${count} 项</label>
    ${btn('dmMove','移动','folder-input','link')+btn('dmCopy','复制','copy','link')+btn('dmDelete','删除','trash','link')}
    ${btn('dmCancel','','x','icon','aria-label="取消选择"')}`;
  const all = $('#dmAll');
  all.checked = shown.every(f=>picked.has(f.path));
  all.indeterminate = !all.checked && shown.some(f=>picked.has(f.path));
  all.onchange = () => selectResults(all.checked);
}
function selectResults(on) {
  for (const f of shown) on ? picked.add(f.path) : picked.delete(f.path);
  syncSelection();
}
function pickRow(i, range) {
  if (range && lastPick>=0) {
    for (let j=Math.min(lastPick,i);j<=Math.max(lastPick,i);j++) picked.add(shown[j].path);
  } else {
    const path = shown[i].path;
    if (picked.has(path)) picked.delete(path); else picked.add(path);
    lastPick=i;
  }
  syncSelection();
}

function hideMenu() { $('#dmPopup')?.remove(); }
function popupMenu(anchor, point, fill, editing=false) {
  hideMenu();
  const menu=document.createElement('div');
  menu.id='dmPopup';

  menu.className='panel';
  function add(text,icon,run) {
    const b=document.createElement('button');
    b.type='button';
    b.innerHTML=(icon ? I(icon,'sm') : '')+text;
    if(icon==='trash') b.className='dmDanger';
    b.onclick=()=>{ hideMenu(); Promise.resolve().then(run).catch(fail); };
    menu.append(b);
  }
  fill(add);
  if (!menu.childElementCount) return;
  if (editing) {
    // Keep the input selection, including in a modal or an inline rename.
    menu.onmousedown=e=>e.preventDefault();
    menu.setAttribute('popover','manual');
    menu.style.cssText='margin:0;inset:auto';
  }
  (dlg.open ? dlg : document.body).append(menu);
  if (editing) menu.showPopover();
  const r=anchor.getBoundingClientRect();
  const x=point?.clientX ?? r.right-menu.offsetWidth;
  const y=point?.clientY ?? r.bottom+4;
  menu.style.left=Math.max(6,Math.min(x,innerWidth-menu.offsetWidth-8))+'px';
  menu.style.top=Math.max(6,Math.min(y,innerHeight-menu.offsetHeight-8))+'px';
  if (!editing) menu.firstChild.focus({preventScroll:true});
}

function docMenu(anchor, item, point) {
  popupMenu(anchor,point,add=>{
    const path=item?.path ?? dirPath;
    const sidebar=anchor.closest('.wbSide');
    if(item && !sidebar && picked.size) {
      if(!picked.has(path)){picked.clear();picked.add(path);syncSelection();}
      if(picked.size>1){
        add('移动 '+picked.size+' 项…','folder-input',()=>operate('move'));
        add('复制 '+picked.size+' 项…','copy',()=>operate('copy'));
        add('移入回收站','trash',()=>operate('delete'));
        return;
      }
    }
    if (sidebar) add('移动导入','upload',()=>chooseFiles(path));
    if (!item && dirPath && view==='docs') add('移动导入文件夹','folder-plus',()=>chooseFiles(path,true));
    add(item?.dir||!item?'打开目录':'打开所在目录','folder-open',()=>docApi('open',{path}));
    if (!item && current) add('章节目录','list-tree',()=>act({dataset:{do:'sections'}}));
    if (path) {
      add('重命名','pencil',()=>renameDoc(path,sidebar ? anchor : null));
      if (item && !sidebar) {
        add('移动到…','folder-input',()=>operate('move',[path]));
        add('复制到…','copy',()=>operate('copy',[path]));
      }
      if (!sidebar) add(!docParent(path) && (item?.dir||!item)?'删除知识库':'移入回收站','trash',()=>operate('delete',[path]));
    }
  });
}

function editMenu(input,point) {
  const selected=input.selectionStart!==input.selectionEnd;
  popupMenu(input,point,add=>{
    if(selected && input.type!=='password') {
      if(!input.readOnly) add('剪切','',()=>document.execCommand('cut'));
      add('复制','copy',()=>document.execCommand('copy'));
    }
    if(!input.readOnly) add('粘贴','',async()=>{
      try {
        const text=await navigator.clipboard.readText();
        if(input.isConnected && document.activeElement===input && text &&
           !document.execCommand('insertText',false,text)) say('请按 Ctrl+V 粘贴');
      } catch { say('请按 Ctrl+V 粘贴'); }
    });
    if(input.value) add('全选','',()=>input.select());
  },true);
}

// The console runs inside Edge. Suppress browser page commands on every view.
window.addEventListener('contextmenu',e=>{
  e.preventDefault();
  const target=e.target;
  if(!(target instanceof Element) || target.closest('#dmPopup')) return;
  hideMenu();
  const input=target.closest('input, textarea');
  if(input) {
    if(!input.disabled && input.selectionStart!==null) editMenu(input,e);
    return;
  }
  const course=target.closest('#dmCourses [data-wb-course]');
  if(course) return docMenu(course,{dir:true,path:course.dataset.wbCourse},e);
  const row=target.closest('.dmRow');
  if(row) return docMenu(row.querySelector('[data-do=docMenu]'),shown[Number(row.dataset.index)],e);
  const selection=window.getSelection();
  if(selection && !selection.isCollapsed && selection.containsNode(target,true)) {
    const text=selection.toString();
    popupMenu(target,e,add=>add('复制','copy',()=>navigator.clipboard.writeText(text)),true);
  }
},true);
window.addEventListener('keydown',e=>{
  if(e.key==='Escape' && $('#dmPopup')) {
    e.preventDefault();
    e.stopPropagation();
    hideMenu();
  }
},true);
document.addEventListener('scroll',hideMenu,true);
document.addEventListener('pointerdown',e=>{ if(!e.target.closest('#dmPopup')) hideMenu(); });
document.addEventListener('dragend',()=>{dragged=null;});
document.addEventListener('focusin',e=>{ if(!e.target.closest('#dmPopup')) hideMenu(); });
window.addEventListener('blur',hideMenu);
window.addEventListener('resize',hideMenu);

function offerUndo(token, previous, destination) {
  const toast=$('#toast');
  const action=document.createElement('button');
  action.type='button';
  action.textContent='撤销';
  action.id='dmUndo';
  toast.append(action);
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>{toast.textContent='';},10000);
  action.onclick=async()=>{
    action.disabled=true;
    try {
      await docApi('undoMove',{token});
      if(view==='docs' && (dirPath===destination || dirPath.startsWith(destination+'/')))
        dirPath=previous+dirPath.slice(destination.length);
      await refresh(true);
      say('已撤销');
    } catch(err){fail(err);}
  };
}
async function finishDoc(op, paths, extra={}) {
  const result=await docApi(op,{paths,...extra});
  if (op==='rename' && dirPath.startsWith(paths[0]+'/')) dirPath=result.destination+dirPath.slice(paths[0].length);
  if (op!=='copy' && paths.includes(dirPath)) dirPath=op==='rename'?result.destination:docParent(dirPath);
  picked.clear();
  if (dlg.open) dlg.close();
  await refresh(true);
  say({move:'已移动',copy:'已复制',rename:'已重命名',delete:'已移入 Windows 回收站'}[op]);
  if(result.undo) offerUndo(result.undo,paths[0],result.destination);
}
function renameDoc(path, anchor = null) {
  const row=$$('.dmPick').find(b=>b.value===path)?.parentElement;
  const target=anchor || row?.querySelector('button[data-do]') || (path===dirPath && $('.dmTop .crumb:last-child'));
  if(!target) return say('请在列表中定位到该项再重命名');
  const field=document.createElement('input');
  field.id='dmName';
  field.value=docName(path);
  field.maxLength=180;
  field.setAttribute('aria-label','新名称');
  target.replaceWith(field);
  field.focus();
  const dot=field.value.lastIndexOf('.');
  field.setSelectionRange(0,dot>0&&!D.dirs.includes(path)?dot:field.value.length);
  field.onblur=()=>{if (!field.disabled) field.replaceWith(target);};
  field.onkeydown=async e=>{
    if(e.isComposing) return;
    if(e.key==='Escape') return field.blur();
    if(e.key!=='Enter') return;
    const name=field.value.trim();
    if(!name || name===docName(path)) return field.blur();
    field.disabled=true;
    try { await finishDoc('rename',[path],{name}); }
    catch(err){field.disabled=false;field.focus();fail(err);}
  };
}
function actionPaths(paths) {
  // Search results can contain both a folder and its descendants.
  const selected=new Set(paths);
  return paths.filter(path=>{
    for(let parent=docParent(path); parent; parent=docParent(parent))
      if(selected.has(parent)) return false;
    return true;
  });
}
function targetPicker(paths) {
  const chosen=new Set(paths);
  const parents=new Set(paths.map(docParent));
  const dirs=D.dirs.filter(path=>{
    for(let p=path;p;p=docParent(p)) if(chosen.has(p)) return false;
    return true;
  }).sort((a,b)=>a.localeCompare(b,'zh-CN',{numeric:true}));
  if(paths.every(p=>D.dirs.includes(p) && docParent(p))) dirs.unshift('');
  const root=$('#dmTargets'), submit=$('[data-do=dmApply]');
  const name=$('#dmNewFolder');
  const expanded=new Set();
  let target;
  function update(){
    const newName=name.value.trim();
    submit.disabled=target===undefined || (parents.has(target) && !newName) || (!name.hidden && !newName);
    $('#dmDestination').textContent=target===undefined?'请选择目标目录':(target || '全部资料')+(newName?' / '+newName:'');
  }
  const branches=new Set(dirs.map(docParent));
  function draw(){
    const q=$('#dmFind').value.trim().toLowerCase();
    root.innerHTML=dirs.map((path,i)=>{
      if(q && !path.toLowerCase().includes(q))return '';
      if(!q) for(let p=docParent(path);p;p=docParent(p)) if(!expanded.has(p)) return '';
      const fold=path && !q && branches.has(path);
      const indent=q?0:Math.min(8,path.split('/').length-1)*16;
      return `<div class="dmDir" style="padding-left:${indent}px">
        ${fold?`<button type="button" aria-label="展开或折叠" data-fold="${i}">${I(expanded.has(path)?'chevron-down':'chevron-right','sm')}</button>`:'<span></span>'}
        <button type="button" data-target="${i}" aria-pressed="${path===target}" title="${esc(path)}">${I('folder','sm')}<span class="clip">${esc(path?(q?path:docName(path)):'全部资料（转为知识库）')}</span></button></div>`;
    }).join('')||'<p class="sub">没有匹配的目录</p>';
    update();
  }
  root.onclick=e=>{
    const b=e.target.closest('button');
    if(!b)return;
    if(b.dataset.fold!==undefined){
      const path=dirs[b.dataset.fold];
      if(expanded.has(path)) expanded.delete(path); else expanded.add(path);
    }else target=dirs[b.dataset.target];
    draw();
  };
  $('#dmFind').oninput=()=>{target=undefined;draw();};
  $('#dmCreate').onclick=()=>{
    name.hidden=!name.hidden;
    name.value='';
    if(!name.hidden) name.focus();
    $('#dmCreate').textContent=name.hidden?'＋ 新建文件夹':'取消新建';
    update();
  };
  name.oninput=update;
  name.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)submit.click();};
  draw();
  return ()=>({target,newFolder:name.value.trim()});
}
async function operate(op,paths=[...picked]) {
  paths=actionPaths(paths);
  if (!paths.length) return;
  const title={delete:'移入 Windows 回收站',move:'移动到',copy:'复制到'}[op];
  let body=`<p class="clip" title="${esc(paths.join('\n'))}">${esc(paths.length===1?paths[0]:'已选择 '+paths.length+' 项')}</p>`;
  let extra={};
  if(op==='delete'){
    const info=await docApi('preview',{paths});
    extra.stamp=info.stamp;
    if(info.references) body+='<p class="notice warn gap">全量分析记录引用了其中 '+info.references+' 份资料。记录将保留，恢复原件前无法回查。</p>';
    body+=`<p class="notice warn gap">共 ${info.count} 个文件，${bytes(info.size)}。将一并移除目录内的附件及关联字幕。</p>`;
  }else{
    body+=`<input id="dmFind" placeholder="搜索目标目录" aria-label="搜索目标目录">
      <div id="dmTargets"></div><button id="dmCreate" class="link" type="button">＋ 新建文件夹</button>
      <input hidden id="dmNewFolder" placeholder="新文件夹名称" maxlength="90"><p id="dmDestination" class="sub"></p>`;
  }
  modal(title,body,btn('close','取消')+btn('dmApply',op==='delete'?'确认移入':'确定','',op==='delete'?'danger':'green'));
  const destination=op==='delete'?()=>extra:targetPicker(paths);
  dlg.task={dmApply:()=>finishDoc(op,paths,destination())};
}

async function droppedFiles(transfer) {
  const entries=Array.from(transfer.items || [],i=>i.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.some(e=>e.isDirectory)) return [...transfer.files];
  const list=[];
  async function visit(entry) {
    if(entry.isFile) {
      const file=await new Promise((ok,err)=>entry.file(ok,err));
      Object.defineProperty(file,'webkitRelativePath',{value:entry.fullPath.slice(1)});
      list.push(file);
    } else {
      const reader=entry.createReader();
      while(true){
        const children=await new Promise((ok,err)=>reader.readEntries(ok,err));
        if(!children.length) break;
        for(const child of children) await visit(child);
      }
    }
  }
  for(const entry of entries) await visit(entry);
  return list;
}
function bindDrop(zone,target) {
  zone.ondragover=e=>{e.preventDefault();e.stopPropagation();zone.classList.add('over');};
  zone.ondragleave=e=>{if(!zone.contains(e.relatedTarget))zone.classList.remove('over');};
  zone.ondrop=async e=>{
    e.preventDefault(); e.stopPropagation(); zone.classList.remove('over');
    try {
      if(dragged) {
        const paths=actionPaths(dragged); dragged=null;
        if(paths.every(p=>docParent(p)===target))return;
        await finishDoc('move',paths,{target});
      } else {
        const dt=e.dataTransfer;
        if(!dt.types.includes('Files')) {
          const link=videoLink(dt.getData('text/uri-list') || dt.getData('text/plain'));
          if(link) return openFetchModal(target,link);
          return say('请拖入本地文件或视频网址');
        }
        await upload(await droppedFiles(dt),target);
      }
    }catch(err){fail(err);}
  };
}
function bindDocRows(start=0) {
  if(dirPath) bindDrop($('#filelist'),dirPath);
  mainTarget().onclick=e=>{
    if(view==='docs' && picked.size && !e.target.closest('.dmRow,.dmTop,.dmBar,button,input,select')){
      picked.clear();
      syncSelection();
    }
  };
  for(const row of $$('.dmRow').slice(start)){
    const i=Number(row.dataset.index), item=shown[i];
    row.onclick=e=>{
      if(e.target.closest('[data-do=docMenu],.dmNote'))return;
      if(e.target.closest('input:not(.dmPick)'))return;
      if(e.target.matches('.dmPick')||e.ctrlKey||e.shiftKey||picked.size){
        e.stopPropagation(); pickRow(i,e.shiftKey);
      }
    };
    row.ondragstart=e=>{
      dragged=picked.has(item.path)?[...picked]:[item.path];
      e.dataTransfer.setData('text/plain',item.path);
      e.dataTransfer.effectAllowed='move';
    };
    row.ondragend=()=>{ dragged=null; };
    if(item.dir)bindDrop(row,item.path);
  }
}
document.addEventListener('keydown',e=>{
  if(view!=='docs'||dlg.open||e.isComposing||$('.drawer.open')) return;
  if(e.target.closest('input:not(.dmPick),textarea,select'))return;
  if(e.key==='Escape'){
    if(picked.size){picked.clear();syncSelection();}
    else if(docSearch||docStatus)clearDocs();
  }
  if(e.ctrlKey&&e.key.toLowerCase()==='a'){e.preventDefault();selectResults(true);}
  if(e.key==='F2'&&picked.size===1){e.preventDefault();renameDoc([...picked][0]);}
  if(e.key==='Delete'&&picked.size){e.preventDefault();operate('delete').catch(fail);}
});


function selectCourse(k) {
  searchOrigin=null;
  picked.clear();
  current = k;
  dirPath = k;
  docSearch = '';
  docStatus = '';

  go('docs');
}

/* ==================== Output Style Studio ==================== */
const STYLE_MODE = [
  ['自动判断', '推荐。先看目标、章节、公式与图形。简单资料可跨文件直读，混合课件按单元简记、建卡或两轮核图。'],
  ['轻量直读', '连续读完指定范围，按章列出主题和可能漏项。疑难页按需核图，不建立完整知识卡。含音视频请用全量模式。'],
  ['深度全量', '适合系统复习。连续推导可以共用讲解，逐页保留依据、公式与疑点，按风险核图和复核。'],
  ['严格全图', '可视文档逐页两轮看整图，不合并重复页。首轮提取，次轮查漏纠错。纯文字按段复核，媒体按时间轴处理。'],
];
const STYLE_FORMAT = [
  ['自动选择','根据任务和客户端能力选择'],
  ['Markdown 文件 (.md)', '排版清晰，完美支持公式与表格（推荐）'],
  ['Word 文档 (.docx)', '适合二次编辑、批注或直接打印'],
  ['PDF 文档 (.pdf)', '版式固定，适合平板阅读与分享'],
  ['仅在对话中展示', '不额外生成本地文件，直接在线阅读'],
];
const STYLE_DETAIL = [
  ['精炼摘要', '只保留主干结论与核心要点，适合快速浏览'],
  ['标准精讲', '结构清晰、重点展开，适合系统学习（推荐）'],
  ['全面详述', '保留完整细节、前提条件与展开说明'],
];
const STYLE_DEFAULT = () => ({ mode: '自动判断', scope: '全部内容', format: 'Markdown 文件 (.md)', detail: '标准精讲', tone: '循序讲解', addons: ['重点标注', '表格对比', '易混辨析', '来源标注'], custom: '' });

function buildPromptText(s, course) {
  const target = course ? `《${display(course)}》` : '当前资料';
  const scope = (s.scope || '全部内容').trim();
  const mode = s.mode || '自动判断';
  const lite = '轻量直读用 read_pages 带 plan_id，从计划起始页沿 next_page 读至空。保留角标和异色，pending_local 等待后重读或整页核图并 save_visual_check，R3 核 original_image 并 save_visual_check，未解项内部记录 partial 和页码，R2 先看上下文。对照 topic、missing_sections 和 checks.sections.review_hints 核查章节。';
  const full = '全量沿用返回的 job，不重复 full_start。full_prepare 至 pending=0，仅对待处理单元 full_read 分批分析，按 required 调 page_image，save_batch 检查 retry，完成 full_status.review，连续推导可在 save_batch 用 chapter、note、parts 共享说明，每页单列依据。没有有效严格复核记录的严格页第二轮按 verify 和 cross_check 查错。长篇 chapter_save，再 full_report(job, overview, plan_id=本次计划号) 查缺口。';
  const modeGuide = {
    '自动判断': '按 summary_plan 返回的 mode 选择一条流程。混合任务跟随 depth，lite 单元可简记，strict 单元没有有效严格复核记录时两轮核图。' + lite + full,
    '轻量直读': lite,
    '深度全量': 'balanced 按风险核图。' + full,
    '严格全图': 'strict 认可同版已完成的严格复核，其他可视文档页逐页两轮看整图，不合并重复页。纯文字按段复核，媒体按时间轴。' + full,
  }[mode];
  const parts = [
    `请基于本地知识库整理${target}（总结范围：${scope}）：`,
    `- 分析模式：${mode}。先 library 定位，再 summary_plan，传入本次 mode 和各项 style。章节先定位页码。保留 plan_id。${modeGuide}`,
    `- 保存格式：${s.format || 'Markdown 文件 (.md)'}`,
    `- 内容详略：${s.detail}`,
    `- 组织方式：${s.tone}`,
    '- 基本要求：按范围完整分析，按详略组织成品，补充解释单独标注。',
    '- 公式 R0 直接使用，R1 只恢复排版，不额外看图。R2 用同页原文消歧（至少6字，轻量 summary_check 的 formula_context 按页序字符串传，深度填卡片 reason），仍不明则核图。R3 必须核图，纯文字未解标疑点。严格模式仍两轮核图。保留符号与条件，分式用数学块，勿凭常识补式。',
    '- 精炼摘要和仅重点与例题允许压缩一般细节，仍须覆盖核心结论和标星重点。formula_conflicts 表示公式符号或上下标存在差异，先对照原件修正，不能用 omissions 跳过。',
    '- 交付前用 verify_facts 按 next_start 分批查证，处理 review 后再 summary_check(plan_id, body=成品全文, stars=标星重点原文列表, output_format=实际格式)。漏项补齐重查，误报、摘要取舍与未解项按编号逐项说明并披露。仅 complete=true 才能称通过。',
  ];
  if ((s.custom || '').trim()) parts.push(`- 用户自定义要求（优先）：${s.custom.trim()}`);
  if(s.format==='自动选择')parts.push('根据任务和客户端能力选择 Word 文档 (.docx)、Markdown 文件 (.md)、PDF 文档 (.pdf) 或仅在对话中展示。验收时传上述实际格式名称，不传自动选择。');
  parts.push(Studio.instructions(s));
  return parts.join('\n');
}

function stylePage() { Studio.render(); }

/* ==================== Settings, Modals & Import ==================== */
function stateBox() {
  const m = D.monitor;
  return `<h2>${esc(manual.running ? '正在手动更新索引' : m.state)}</h2><p class="sub gap">${m.ac === true ? '已接电' : m.ac === false ? '使用电池' : '未确认电源'} · 电脑空闲 ${m.idle} 秒</p><p class="sub">${indexed()} / ${files.size} 份已索引</p>${visualProgress()}<div class="line gap">${m.paused || (!m.live && !manual.running) ? btn('resume', '启动或恢复', 'play', 'green') : btn('pause', '暂停处理', 'pause', 'white')}</div>`;
}

function settings() {
  const m = D.monitor;
  mainTarget().innerHTML =
    pagehead('后台设置', '自动预处理仅在接电、空闲且负载较低时执行。')
    + `<div class="grid"><section class="panel"><h2>启动条件</h2>${controls.map(([k, n, min, max]) => `<label for="${k}">${n}</label><input type="number" min="${min}" max="${max}" id="${k}" value="${m.settings[k]}">`).join('')}<div class="gap">${btn('saveConfig', '保存设置', 'check', 'green')}${btn('resetAsk', '恢复默认')}</div></section><div><section class="panel" id="state">${stateBox()}</section><section class="panel"><h2>数据与维护</h2>${m.backup_error ? chip(m.backup_error, 'amber') : ''}<p class="sub gap">${esc(D.root)}</p><div class="line gap">${btn('backups', '备份与恢复', 'download', 'light')}${btn('diagnose', '运行诊断', 'eye')}${btn('folder', '打开知识库目录', 'folder-open', 'white', 'data-folder="base"')}</div></section></div></div>`;
}

async function extras() {
  const t = rev;
  const x = await api('machine');
  if (t !== rev) return;
  const p = x.profile || {};
  const activeLabel = { '9B': 'Qwen3.5-9B', '4B': 'Qwen3.5-4B', off: '已关闭（云端看图）' }[x.model_active] || x.model_active;
  const recLabel = { '9B': 'Qwen3.5-9B', '4B': 'Qwen3.5-4B', off: '关闭本地视觉（云端看图）' }[p.recommended] || p.recommended;
  const modelOpts = [
    ['auto', `自动按配置匹配（推荐 · 当前 ${activeLabel}）`],
    ['9B', `Qwen3.5-9B · 10 GB+ 显存${p.has_9b ? '' : '（未下载）'}`],
    ['4B', `Qwen3.5-4B · 6–8 GB 显存${p.has_4b ? '' : '（未下载）'}`],
    ['off', '关闭本地视觉（核显/无独显 · 本地检索+云端看图）'],
  ];
  mainTarget().insertAdjacentHTML('beforeend', `<div class="grid gap"><section class="panel"><div class="between"><h2>模型与设备</h2>${btn('welcome', '安装向导')}${btn('modelWizard', '模型管理与下载', 'download', 'light')}</div>
  <p class="sub gap">CPU ${x.cpu}%　内存 ${x.ram}%　磁盘可用 ${bytes(x.free)}</p>
  <p class="sub">当前 CPU 温度 · ${x.cpu_sensor?.value == null ? '未检测到可用传感器' : Number(x.cpu_sensor.value) + '°C · ' + esc(x.cpu_sensor.name)}</p>
  ${x.alignment_status?.provider ? `<p class="sub">最近逐词对齐（${esc(x.alignment_status.time)}） · ${esc(x.alignment_status.provider)} · ${esc(x.alignment_status.reason)} · ${Number(x.alignment_status.elapsed)} 秒 · ${Number(x.alignment_status.words)} 词</p>` : ''}
  ${x.asr_status?.provider ? `<p class="sub">最近一次语音识别（${esc(x.asr_status.time)}） · ${esc(x.asr_status.provider.toUpperCase())} · ${Number(x.asr_status.threads)} 线程 · ${esc(x.asr_status.reason)}<br>音频 ${Number(x.asr_status.duration)} 秒，推理 ${Number(x.asr_status.seconds)} 秒 · CPU 温度${x.asr_status.temperature == null ? '不可用' : Number(x.asr_status.temperature) + '°C'}</p>` : '<p class="sub">语音识别将在首次转写时按本机资源选择设备。</p>'}
  <p class="sub">${esc(x.gpu?.name || '未检测到独立显卡')}　${x.gpu ? `${x.gpu.used} / ${x.gpu.total} MB` : ''}</p>
  <div class="hwBanner gap"><div class="between"><b>本机推荐：${esc(recLabel)}</b><span class="tag">${esc(p.tier || 'L0')}</span></div><small class="sub">${esc(p.reason || '')}</small></div>
  <label for="model">视觉模型选择（支持自动匹配或手动指定）</label><div class="line"><select id="model">${opts(modelOpts, x.model_pref || 'auto')}</select>${btn('model', '应用', '', 'green')}</div>
  <details class="gap"><summary>模型组件 · ${x.models.filter(m => m.ok).length}/${x.models.length}</summary>${x.models.map(m => `<div class="between gap"><span>${esc(m.name)}</span>${chip(m.ok ? '已安装' : '缺失', m.ok ? '' : 'amber')}</div>`).join('')}</details></section>
  <section class="panel"><h2>维护与记录</h2><div class="line gap">${btn('mcpSetup', '接入 AI 工具', 'plug-zap', 'light')}${btn('health', '处理警告', 'eye')}${btn('purgeRemoved', '清理已移除缓存', 'trash', 'white')}${btn('history', '归档记录', 'list')}${btn('memoryWindow', '记忆与经验', 'notebook-tabs')}${btn('folder', '分析报告', 'folder-open', 'white', 'data-folder="reports"')}${btn('guideModal', '使用指引', 'info', 'white')}${btn('updateInfo', '软件更新', 'refresh-cw', 'white')}${btn('about', '关于与反馈', 'info')}</div><p class="sub gap">当前版本 AnchorRAG v${esc(D.version || '—')} · 已登记音视频 ${C().media.length} 份</p><p class="sub gap">资料保存在本机。云端 AI 客户端调用的原文与图片可能进入云端上下文。</p></section></div>`);
}

async function upload(list, target) {
  if (!list.length || uploading) return;
  uploading = true;
  list = Array.from(list).sort((a, b) => Number(/\.(srt|vtt|ssa|ass)$/i.test(b.name)) - Number(/\.(srt|vtt|ssa|ass)$/i.test(a.name)));
  let n = 0;
  const failed = [];
  const t = modal('正在导入', '<div id="upload"></div>');
  try {
    for (const f of list) {
      const name = f.webkitRelativePath || f.name;
      if (t === modalRev && $('#upload')) {
        $('#upload').innerHTML = `<p class="clip">${esc(name)}</p>${progress(100 * n / list.length)}<small>${n} / ${list.length}</small>`;
      }
      try {
        await api('import', f, target + '/' + name);
      } catch (e) {
        failed.push(name + '　' + e.message);
      }
      n++;
    }
    const msg = `已导入 ${n - failed.length} 份，跳过 ${failed.length} 份`;
    if(view==='docs' && !failed.length && t===modalRev && dlg.open){
      dlg.close();
      say('已导入 '+n+' 份资料');
    } else if (t === modalRev && dlg.open) {
      modal(msg, `<p class="sub">资料已复制到 ${esc(target)}，按后台条件处理。</p><div class="doc">${esc(failed.join('\n'))}</div>`, btn('close', '完成', 'check', 'green'));
    } else {
      say(msg);
    }
    await refresh(true);
  } finally {
    uploading = false;
  }
}

function noteButton(path) {
  const labels=D.notePreviews || {};
  const text=Object.hasOwn(labels,path) ? labels[path].trim() : '';
  const label=text || '备注';
  const title=esc(docName(path)+' · '+(text || '写给 AI 的备注'));
  return btn('materialNote',`<span class="clip">${esc(label)}</span>`,'notebook-pen',
    'dmNote'+(text?' written':''),keyAttr(path)+` title="${title}" aria-label="${esc(docName(path))} 的备注"`);
}

async function editMaterialNote(path) {
  const request=modalRev;
  const notes=await api('materialNote',{path});
  if(request!==modalRev || view!=='docs')return;
  const previous=Object.hasOwn(notes,path) ? notes[path] : '';
  const inherited=Object.entries(notes).filter(([name])=>name!==path);
  const folder=D.dirs.includes(path) || !docParent(path);
  const ticket=modal('给 AI 的备注',`<small class="dmNotePath">${esc(path)}</small>
    ${inherited.length?`<details class="dmInherited"><summary>上级备注（${inherited.length}）</summary>${inherited.map(([p,text])=>`<b>${esc(p)}</b><div>${esc(text)}</div>`).join('')}</details>`:''}
    <textarea id="dmNoteBody" rows="5" maxlength="2000" aria-label="备注" placeholder="比如，复习时多讲讲标星的例题。">${esc(previous)}</textarea>
    <small>${folder?'文件夹里的资料都会用到这条备注。':''}AI 读取资料时会先看到备注。</small>`,
    (previous?btn('removeNote','删除备注','','link'):'')+btn('close','取消')+btn('saveNote','保存','','green'));
  const input=$('#dmNoteBody');
  input.focus();
  input.setSelectionRange(input.value.length,input.value.length);
  let saving=false;
  const save=async body=>{
    if(saving)return;
    if(body===previous)return dlg.close();
    saving=true;
    try {
      const saved=await api('materialNote',{path,body,previous});
      D.notePreviews={...D.notePreviews,[path]:saved.preview};
      for(const button of $$('.dmNote')){
        if(button.dataset.k===path)button.outerHTML=noteButton(path);
      }
      if(ticket===modalRev)dlg.close();
      say(body?'备注已保存':'备注已删除');
    } finally { saving=false; }
  };
  dlg.task={saveNote:()=>save(input.value.trim()),removeNote:()=>save('')};
  input.onkeydown=e=>{if(e.ctrlKey && e.key==='Enter' && !e.isComposing){e.preventDefault();$('[data-do=saveNote]').click();}};
}

async function desktopImport(target,folder,paste) {
  if(uploading)return say('正在导入，请稍候');
  uploading=true;
  const title=paste?'正在粘贴':'移动导入';
  const ticket=modal(title,`<p class="sub">${paste?'粘贴到':'将选中的资料移至'} ${esc(target)}。${paste?'剪切的项目将移至这里，复制的项目保留原件。':'成功后原位置不再保留。'}同名项目会跳过。</p>`);
  try {
    const result=await api(paste?'pasteImport':'chooseImport',{target,folder});
    if(ticket===modalRev && dlg.open)dlg.close();
    if(result.empty) {
      if(paste)say('请先在文件资源管理器中剪切或复制文件或文件夹');
      return;
    }
    await refresh(true);
    const msg=(paste?(result.move?'已移动 ':'已复制 '):'已移动导入 ')+result.count+' 项';
    if(result.errors.length && !dlg.open)
      modal(msg+'，'+result.errors.length+' 项需检查',`<div class="doc">${esc(result.errors.join('\n'))}</div>`,btn('close','关闭'));
    else say(msg+(result.errors.length?'，部分项目需检查':''));
  } catch(err) {
    if(ticket===modalRev && dlg.open)dlg.close();
    fail(err);
  } finally { uploading=false; }
}
function chooseFiles(target,folder=false) {
  return desktopImport(target,folder,false);
}
document.addEventListener('keydown',e=>{
  if(!e.ctrlKey || e.altKey || e.shiftKey || e.key.toLowerCase()!=='v' || e.repeat)return;
  if(!e.isTrusted || view!=='docs' || dlg.open || e.target.closest('input,textarea,select,[contenteditable]'))return;
  e.preventDefault();
  if(!dirPath)return say('请先进入要粘贴的知识库或文件夹');
  desktopImport(dirPath,false,true);
});
function importHubModal() {
  const ls = [...shelves(), [inbox, '00_自动归类（投递箱）']];
  const defShelf = current || ls[0]?.[0] || inbox;
  modal('导入资料', `
    <div class="importCards">
      <div class="importCard">
        <b>本地文件 / 文件夹</b>
        <p class="sub">导入 PDF、PPT、Word、图片或本地音视频，选择文件或文件夹将移走原件，同名项目会跳过。</p>
        <label for="hubShelf">目标位置</label>
        <select id="hubShelf">${opts(ls, defShelf)}</select>
        <div class="line gap">${btn('hubPickFile', '移动文件', 'upload', 'green')}${btn('dmPickFolder','移动文件夹','folder-plus')}${btn('hubOpenDir', '打开目录', 'folder-open', 'white')}</div>
      </div>
      <div class="importCard">
        <b>视频网址导入</b>
        <p class="sub">粘贴 B 站、YouTube、公开课或直链，自动解析并下载到指定知识库，同时拉取可用字幕。</p>
        <div class="line gap">${btn('fetchModal', '打开链接导入', 'download', 'white')}</div>
      </div>
    </div>`, btn('close', '关闭'));
  dlg.task = {
    fetchModal: () => openFetchModal($('#hubShelf').value),
    hubPickFile: () => chooseFiles($('#hubShelf').value),
    dmPickFolder: () => chooseFiles($('#hubShelf').value,true),
    hubOpenDir: () => api('openShelf', { shelf: $('#hubShelf').value }),
  };
}

function importBox(k) {
  if (uploading) return say('正在导入，请稍候');
  modal('导入到 ' + (k === inbox ? '自动归类投递箱' : display(k)), `<div class="drop">${icon('upload')}<h3>拖放文件或选择资料</h3><small>图片、PDF、PPTX、DOCX、TXT 和 MD</small><div class="line">${btn('pick', '移动文件', 'files', 'green') + btn('directory', '移动文件夹', 'folder-plus')}</div></div>
  <p class="sub gap">按钮移动导入，拖放复制到 Documents / ${esc(k)}，跳过同名文件。音视频优先使用同名 SRT、VTT、ASS 或内嵌字幕，无字幕时段由本机转写。</p>`,btn('fetchModal','视频下载','download','white',keyAttr(k)));
  dlg.task={pick:()=>chooseFiles(k),directory:()=>chooseFiles(k,true)};
  $('.drop').ondragover = e => e.preventDefault();
  $('.drop').ondrop = e => { e.preventDefault(); upload([...e.dataTransfer.files], k).catch(fail); };
}

async function mutation(method, data) {
  await api(method, data);
  dlg.close();
  await refresh(true);
  say('已保存');
}

function logRow(x) {
  const undo = x.status === 'done' && x.method !== '撤销' && x.src !== x.dst;
  return `<div class="row">${icon('folder-input')}<div class="grow"><b class="clip">${esc(x.dst.split('/').at(-1))}</b><small class="clip" title="${esc(x.why)}">${esc(x.method)} · ${new Date(x.ts * 1000).toLocaleString('zh-CN')}</small></div><div class="grow"><b class="clip" title="${esc(x.dst)}">${esc(x.dst)}</b><small>${esc(x.status === 'undone' ? '已撤销' : x.why)}</small></div>${undo ? btn('undo', '撤销', '', 'white', `data-n="${x.seq}"`) : ''}</div>`;
}

function pendingBox() {
  modal(
    '投递箱 · ' + C().inbox.length + ' 份',
    C().inbox.map((x, i) => `<div class="row"><div class="grow"><b class="clip" title="${esc(x.src)}">${esc(x.src.split('/').slice(1).join('/'))}</b><small>${esc(x.why)}</small></div>${btn('assign', '指定归属', '', 'white', `data-n="${i}"`)}</div>`).join('') || empty('inbox', '投递箱已清空'),
    btn('shelfFolder', '打开目录', 'folder-open', 'white', keyAttr(inbox)) + btn('import', '导入资料', 'plus', 'green', keyAttr(inbox))
  );
}

function fileEditor(f, h) {
  const ls = shelves();
  if (!f.shelf) ls.unshift(['', '资料根目录']);
  modal('调整归类', `<div class="sub">${esc(f.path)}</div><label for="move">实体目录 · 改变后将移动原件</label><select id="move">${opts(ls, f.shelf)}</select>
  <label for="category">虚拟分类</label><select id="category">${opts(C().types.map(t => [t, t]), f.kind)}</select><label for="ch">章节</label><input id="ch" value="${esc(f.chapter)}"><label for="tags">标签 · 用逗号分隔</label><input id="tags" value="${esc(f.tags.join('，'))}">`, btn('close', '取消') + btn('moveFile', '保存调整', 'save', 'green'));
  dlg.task = {
    moveFile: () => mutation('correct', { src: f.path, h, shelf: $('#move').value, kind: $('#category').value, chapter: $('#ch').value, tags: $('#tags').value }),
  };
}

function collectSubdirs(shelfKey) {
  const set = new Set();
  const prefix = shelfKey + '/';
  for (const d of (D.dirs || [])) {
    if (d.startsWith(prefix)) set.add(d.slice(prefix.length));
  }
  for (const f of [...D.files, ...C().media]) {
    if (!f.path.startsWith(prefix)) continue;
    const rel = f.path.slice(prefix.length);
    const idx = rel.lastIndexOf('/');
    if (idx > 0) set.add(rel.slice(0, idx));
  }
  return [...set].sort((a, b) => a.localeCompare(b, 'zh-CN', { numeric: true }));
}

async function openMcpSetupModal(tab = 'dsh') {
  const cfg = await api('mcpConfig');
  const profOpts = [['', '全局生效（cordis.patch.yml · 推荐）'], ...(cfg.dsh_profiles || []).map(p => [p, `仅 ${p} profile（profiles/${p}/cordis.patch.yml）`])];
  const tabs = [
    ['dsh', 'DeepSeek Harness（推荐）'],
    ['antigravity', 'Antigravity'],
    ['claude', 'Claude Desktop'],
    ['cursor', 'Cursor'], ['codex','Codex'], ['vscode','VS Code'], ['generic','Cherry Studio / 其他'],
  ];
  const labelMap = {
    dsh: 'DeepSeek Harness',
    antigravity: 'Antigravity',
    claude: 'Claude Desktop',
    cursor: 'Cursor', codex: 'Codex', vscode: 'VS Code', generic: '通用 JSON',
  };

  const renderTab = active => {
    if (!labelMap[active]) active = 'dsh';
    const tabBar = `<div class="tabs">${tabs.map(([id, lbl]) => `<button type="button" class="${active === id ? 'sel' : ''}" data-do="mcpTab" data-k="${id}">${esc(lbl)}</button>`).join('')}</div>`;
    let body = '';
    let copyText = cfg.generic_json;

    if (active === 'dsh') {
      copyText = cfg.dsh_yaml;
      body = `<div class="hwBanner">
        <div class="between"><b>DeepSeek Harness</b>${chip(cfg.dsh_global_installed ? '已接入' : cfg.dsh_exists ? '已检测到安装目录' : '将自动创建配置目录', cfg.dsh_global_installed ? '' : 'neutral')}</div>
        <small class="sub">配置目录：${esc(cfg.dsh_home)}</small>
      </div>
      <label for="dshProf">写入位置（自动备份 .bak，不覆盖其他已有配置）</label>
      <div class="line">
        <select id="dshProf" class="grow">${opts(profOpts, '')}</select>
        ${btn('installClientBtn', '一键接入 DeepSeek Harness', 'plug-zap', 'green')}
      </div>
      <label>配置预览（<code>cordis.patch.yml</code>）</label>
      <pre class="promptPreview">${esc(cfg.dsh_yaml)}</pre>`;
    } else if (active === 'generic') {
      body = `<p>在客户端的 MCP 设置中导入 JSON，或创建 stdio 服务并填写 command 和 args。</p><pre class="promptPreview">${esc(copyText)}</pre>`;
    } else {
      const info = (cfg.clients || {})[active] || { path: '', exists: false, installed: false };
      const name = labelMap[active];
      copyText = info.preview || cfg.generic_json;
      body = `<div class="hwBanner">
        <div class="between"><b>${esc(name)}</b>${chip(info.installed ? '已接入' : info.exists ? '已检测到配置文件' : '将自动创建配置文件', info.installed ? '' : 'neutral')}</div>
        <small class="sub">配置文件：${esc(info.path)}</small>
      </div>
      <div class="line gap">${btn('installClientBtn', '一键接入 ' + name, 'plug-zap', 'green')}</div>
      <p class="sub gap">点击一键接入会自动安全合并进上方配置文件（自动备份 <code>.bak</code>，不覆盖其他已接入的工具），也可手动复制下方配置：</p>
      <pre class="promptPreview gap">${esc(copyText)}</pre>`;
    }

    modal(
      '接入 AI 工具',
      tabBar + body,
      btn('copyMcpCfg', '复制配置', 'copy', 'white') + btn('close', '完成', '', 'light'),
      true
    );
    dlg.task = {
      mcpTab: () => {},
      installClientBtn: async () => {
        const payload = active === 'dsh'
          ? { client: 'dsh', profile: $('#dshProf')?.value || '' }
          : { client: active };
        const res = await api('installClient', payload);
        if (active === 'dsh') {
          cfg.dsh_exists = true;
          cfg.dsh_global_installed = cfg.dsh_global_installed || !payload.profile;
        } else if (cfg.clients && cfg.clients[active]) {
          cfg.clients[active].exists = true;
          cfg.clients[active].installed = true;
        }
        say(`已接入 ${labelMap[active]}（${res.path}），重启客户端即可生效`);
        renderTab(active);
      },
      copyMcpCfg: async () => {
        await navigator.clipboard.writeText(copyText);
        say('已复制配置到剪贴板');
      },
    };
    for (const b of dlg.querySelectorAll('[data-do="mcpTab"]')) {
      b.onclick = e => { e.stopPropagation(); renderTab(b.dataset.k); };
    }
  };

  renderTab(tab);
}

function openNewSubdirModal() {
  if (!dirPath) return say('请先进入某个知识库');
  modal(
    '新建子目录',
    `<p class="sub">当前位置：${esc(dirPath)}</p>
     <label for="subDirName">文件夹名称</label>
     <input id="subDirName" maxlength="90" placeholder="例如：第一章 或 复习资料">`,
    btn('close', '取消') + btn('doMkdir', '创建', 'folder-plus', 'green')
  );
  $('#subDirName').focus();
  $('#subDirName').onkeydown=e=>{ if(e.key==='Enter'&&!e.isComposing) $('[data-do=doMkdir]').click(); };
  dlg.task = {
    doMkdir: async () => {
      const r = await api('mkdir', { parent: dirPath, name: $('#subDirName').value.trim() });
      dlg.close();
      dirPath = r.path;
      await refresh(true);
      say('已创建子目录：' + r.path);
    },
  };
}

async function transcriptView(index, raw, cursor) {
  const m = C().media[index];
  const d = await api('transcript', { path: m.path, raw, cursor });
  const nav = (txt, pos, mode = raw) => btn('transcript', txt, '', 'white', `data-id="${index}" data-n="${pos}" data-v="${mode ? 'raw' : 'clean'}"`);
  const body = raw
    ? (d.segments || []).map(s => s.source === 'frame'
      ? `<section class="panel gap"><div class="between"><b>画面 · ${s.start_ms / 1000} 秒</b>${btn('videoFrame', '查看关键帧', 'image', 'white', `data-id="${index}" data-n="${s.start_ms}"`)}</div><p class="sub">${esc(s.reason)} ${esc(s.flag)}</p><div class="doc">${esc(s.text)}</div></section>`
      : `<p class="sub">${s.start_ms / 1000} – ${s.end_ms / 1000} 秒 · ${s.source === 'asr' ? '语音' : '字幕'} ${esc(s.flag)}</p><div class="doc">${esc(s.text || '（无文本）')}${s.attempts.length ? '<br>重试结果 ' + esc(s.attempts.join(' ')) : ''}${s.words?.length ? '<details><summary>字词时间 · 本地估计</summary>' + s.words.map(([word, a, b]) => `${esc(word)}　${a / 1000}–${b / 1000} 秒`).join('<br>') + '</details>' : ''}</div>`).join('')
    : `<div class="doc" style="white-space:pre-wrap">${esc(d.text || '本段无文字')}</div>`;
  return modal(
    m.path,
    `<p class="sub">${esc(d.origin || '')} ${esc(d.warning || '')}</p>`
      + (d.av_candidates ? `<details class="panel gap"><summary>音画关联候选 · 语音起点 → 画面时间</summary><div style="white-space:pre-wrap">${esc(d.av_candidates.split('；').join('\n'))}</div><small>结合内容和时间匹配，不代表逐词对齐。</small></details>` : '')
      + body,
    nav(raw ? '精简文本' : '原始记录', cursor, !raw) + (cursor ? nav('上一页', Math.max(0, cursor - 60)) : '') + (d.next != null ? nav('下一页', d.next) : ''),
    true
  );
}

function videoLink(text) {
  const links = /https?:\/\/[^\s<>"“”‘’【】，。！？、；：（）《》]+/gi;
  for (const [match] of text.matchAll(links)) {
    let link = match.replace(/[.,;!?'…]+$/u, '');
    for (const [left,right] of ['()', '[]', '{}']) {
      while (link.endsWith(right) && link.split(right).length > link.split(left).length)
        link = link.slice(0,-1);
    }
    if (URL.canParse(link)) return link;
  }
  return '';
}
function openFetchModal(target = '', url = '') {
  clearInterval(fetchTimer);
  const ls = [...shelves(), [inbox, '00_自动归类（投递箱）']];
  const [shelf,...parts] = target.split('/');
  const defShelf = shelf || current || ls[0]?.[0] || inbox;
  if (shelf && !ls.some(([key])=>key===shelf)) return say('目标知识库已变化，请刷新后重试');
  const t = modal('视频下载', `
    <p class="sub">可直接粘贴整段分享文字，自动提取第一个有效网址。请确认链接和保存位置后再下载。</p>
    <label for="fUrl">视频网址</label>
    <div class="line"><input id="fUrl" style="flex:1;min-width:220px" placeholder="粘贴视频网址或带链接的分享文字">${btn('probeUrlBtn', '先解析', 'search', 'white')}</div>
    <div id="fPreview" class="sub gap"></div>
    <label for="fShelf">目标知识库</label>
    <select id="fShelf">${opts(ls, defShelf)}</select>
    <label for="fSub">子文件夹（可选，留空直接放知识库根目录）</label>
    <input id="fSub" placeholder="例如：第一章 或 补充视频">
    <label for="fQual">清晰度</label>
    <select id="fQual">${opts([['720p', '720p（推荐，清晰且省空间）'], ['1080p', '1080p 高清'], ['audio', '仅音频（m4a）']], '720p')}</select>
    <label style="display:flex;align-items:center;gap:8px;margin-top:12px;cursor:pointer"><input id="fSubs" type="checkbox" checked style="width:auto">同时下载可用字幕（本地免转写、速度更快）</label>
    <div id="fProg" class="gap"></div>`, btn('close', '关闭') + btn('startFetchBtn', '解析并下载', 'download', 'green'));

  const input = $('#fUrl');
  input.value = url;
  input.focus();
  function selectedLink() {
    const link = videoLink(input.value);
    if (!link) throw Error('未识别到视频网址，请粘贴包含 http:// 或 https:// 的链接');
    input.value = link;
    return link;
  }
  input.onpaste = e => {
    // Read before a single-line input strips newlines between the URL and caption.
    const link = videoLink(e.clipboardData?.getData('text/plain') || '');
    if (!link) return;
    e.preventDefault();
    input.value = link;
    input.dispatchEvent(new Event('input'));
  };
  input.oninput = e => {
    if (!e.isComposing && e.inputType !== 'deleteContentBackward' && (e.data?.length !== 1 || !e.inputType)) {
      const link = videoLink(input.value);
      if (link) input.value = link;
    }
    $('#fPreview').textContent = '';
    $('#err').textContent = '';
  };
  $('#fSub').value = parts.join('/');
  $('#fShelf').onchange = () => { $('#fSub').value = ''; };
  const active = () => t === modalRev && dlg.open;
  const pollFetch = async () => {
    if (!active()) return;
    try {
      const st = await api('fetchStatus');
      if (!active()) return;
      const box = $('#fProg');
      if (!box) return;
      $('[data-do=startFetchBtn]').disabled = st.running;
      if (st.running) {
        fetchTimer = setTimeout(pollFetch, 800);
        const stageText = st.stage === 'probing' ? '正在解析视频信息…' : st.stage === 'merging' ? '正在合并音视频与字幕…' : `正在下载 · ${st.percent || 0}%${st.total ? `（${bytes(st.downloaded)} / ${bytes(st.total)}）` : ''}${st.speed ? ` · ${bytes(st.speed)}/s` : ''}`;
        box.innerHTML = `<div class="progHead"><div class="between"><span>${esc(stageText)}</span><b>${st.percent || 0}%</b></div><span class="track"><i style="width:${st.percent || 0}%"></i></span></div>`;
      } else if (st.stage === 'done' && st.result) {
        clearInterval(fetchTimer);
        const subInfo = st.result.subtitles?.length ? `（含 ${st.result.subtitles.length} 份字幕）` : '';
        box.innerHTML = `<div class="progHead"><div class="between"><span>下载完成并已登记入库${subInfo}</span><b>100%</b></div><span class="track"><i style="width:100%"></i></span><small class="sub">${esc(st.result.path)} · ${bytes(st.result.size)}</small></div>`;
        say('视频已下载到 ' + st.result.path);
        await refresh(true);
      } else if (st.stage === 'error') {
        clearInterval(fetchTimer);
        box.innerHTML = '';
        if ($('#err')) $('#err').textContent = st.error || '下载失败';
      }
    } catch (_) {
      if(active()) $('#err').textContent = '无法获取下载进度，请重新打开视频下载查看';
    }
  };

  dlg.task = {
    probeUrlBtn: async () => {
      if ($('#err')) $('#err').textContent = '';
      const url = selectedLink();
      $('#fPreview').textContent = '正在解析链接…';
      const info = await api('probeUrl', { url });
      if (!active() || input.value !== url) return;
      $('#fPreview').innerHTML = `<div class="progHead"><b>${esc(info.title)}</b><small class="sub">${esc(info.site)}${info.uploader ? ' · ' + esc(info.uploader) : ''} · ${fmtDur(info.duration)}${info.subtitles?.length ? ' · 可用字幕：' + esc(info.subtitles.join(', ')) : ' · 未检测到外挂字幕'}</small></div>`;
    },
    startFetchBtn: async () => {
      if ($('#err')) $('#err').textContent = '';
      await api('fetchUrl', { url: selectedLink(), shelf: $('#fShelf').value, subfolder: $('#fSub').value, quality: $('#fQual').value, subtitles: $('#fSubs').checked });
      if (active()) { clearTimeout(fetchTimer); await pollFetch(); }
    },
  };
  api('fetchStatus').then(st => { if (active() && st.running) pollFetch(); }).catch(() => {});
}

async function welcome() {
  const c = await api('modelCatalog');
  modal('欢迎使用 AnchorRAG · 1 / 3', `
    <div class="hwBanner"><b>${c.existing ? '发现已有索引，可继续使用' : '先用 CPU 建立本地检索'}</b>
    <p class="sub">基础模型约 1.09 GiB。视觉和转写可按需添加，无需先接入 AI 客户端。</p></div>
    <label>资料根目录</label><p>${esc(c.data)}</p>
    <label>模型目录 · 可用 ${bytes(c.free)}</label><p>${esc(c.models)}</p>
    <p class="sub">需要改位置？安装版重新运行安装器，便携版按 README 设置路径后重新启动。</p>`,
    btn('skipWelcome','稍后设置') + btn('chooseComponents','选择组件','download','green'));
  dlg.task = {
    skipWelcome: async () => { await api('dismissSetup'); dlg.close(); },
    chooseComponents: () => openModelWizard(true),
  };
}

async function verifySetup() {
  const rev = modal('验证本地检索 · 3 / 3', '<p id="probeResult">正在临时库中索引两份示例，验证向量和重排…</p>',
    btn('modelWizard','返回组件') + btn('diagnose','诊断') + btn('mcpSetup','接入 AI 工具','plug-zap','green'));
  const result = await api('setupProbe');
  if (modalRev !== rev) return;
  $('#probeResult').textContent = '检索通过 · ' + result.message + '。现在可以导入自己的资料。';
  await api('dismissSetup');
}

async function openModelWizard(isFirstRun = false) {
  clearInterval(dlTimer);
  const data = await api('modelCatalog');
  const p = data.profile || {};
  const dl = data.download || {};
  const recLabel = { '9B': 'Qwen3.5-9B（10 GB+ 显存推荐）', '4B': 'Qwen3.5-4B（6–8 GB 显存推荐）', off: '仅本地检索 + 云端看图（核显/无独显推荐）' }[p.recommended] || p.recommended;
  const gpuText = p.gpu_name ? `${p.gpu_name} · ${p.vram_gb} GB 显存` : '未检测到独立显卡';
  const rows = data.items.map(it => {
    const checked = !it.installed && (dl.ids?.length && ['cancelled','error'].includes(dl.stage) ? dl.ids.includes(it.id) : it.required) ? 'checked' : '';
    const dis = '';
    const badge = it.installed ? chip('已检测到') : it.recommended ? chip('推荐') : chip(it.tier, 'neutral');
    const sz = it.size_mb >= 1024 ? (it.size_mb / 1024).toFixed(1) + ' GB' : it.size_mb + ' MB';
    return `<label class="modelRow ${it.installed ? 'done' : ''}"><input type="checkbox" class="dlPick" value="${esc(it.id)}" ${checked} ${dis}><div class="grow"><div class="between"><b>${esc(it.name)}</b>${badge}</div><small>${esc(it.desc)} · 约 ${sz}</small></div></label>`;
  }).join('');
  const title = isFirstRun ? '选择组件 · 2 / 3' : '模型管理与下载';
  const footHtml = isFirstRun
    ? `<label class="dlMirror"><input id="dlMirror" type="checkbox" checked>国内镜像加速</label><div class="line">${btn('skipSetup', '稍后再说', '', 'white')}${btn('dlRunBtn', '校验并补齐', 'download', 'green')}</div>`
    : `<label class="dlMirror"><input id="dlMirror" type="checkbox" checked>国内镜像加速</label><div class="line">${btn('close', '放到后台', '', 'white')}${btn('dlRunBtn', '校验并补齐', 'download', 'green')}</div>`;
  const t = modal(title, `
    <div class="hwBanner">
      <div class="between"><b>本机硬件推荐：${esc(recLabel)}</b><span class="tag">${esc(p.tier || 'L0')}</span></div>
      <small class="sub">${esc(gpuText)} · 内存 ${p.ram_gb || 0} GB — ${esc(p.reason || '')}</small>
    </div>
    <div class="between gap"><small class="sub">模型盘可用 ${bytes(data.free)}</small>${btn('verifySetup','运行示例检索 →','','light')}</div>
    <div id="dlLive"  class="gap"></div>
    <div class="modelList gap">${rows}</div>
    <p class="sub gap">勾选已有模型会校验并替换不匹配的文件，自定义模型请先备份。取消镜像勾选可仅用官方源。暂停后再次勾选即可续传。</p>`, footHtml);

  const gpuPick = document.querySelector('.dlPick[value="asr_gpu"]');
  const cpuPick = document.querySelector('.dlPick[value="asr"]');
  const gpuInfo = data.items.find(it => it.id === 'asr_gpu');
  if (gpuPick && cpuPick && gpuInfo?.recommended && !gpuInfo.installed) {
    const hasAsr = data.items.some(it => it.id === 'asr' && it.installed);
    if (!['cancelled','error','running'].includes(dl.stage)) gpuPick.checked = hasAsr || cpuPick.checked;
    cpuPick.addEventListener('change', () => { gpuPick.checked = cpuPick.checked; });
  }
  const renderDl = st => {
    D.download = st;
    window.syncDlBar?.();
    const box = $('#dlLive');
    if (!box) return;
    if (st.running) {
      const spd = st.speed ? bytes(st.speed) + '/s' : '连接中…';
      const prog = st.total ? `${bytes(st.downloaded)} / ${bytes(st.total)}` : `${st.done_count}/${st.total_count} 文件`;
      box.innerHTML = `<div class="progHead"><div class="between"><span>正在下载：${esc(st.current || '准备中…')}</span><b>${st.percent || 0}%</b></div><span class="track"><i style="width:${st.percent || 0}%"></i></span><div class="between" style="margin-top:8px"><small class="sub">${prog} · ${spd}</small><div class="line">${btn('dlCancelBtn', '暂停下载', 'x', 'white')}${btn('close', '放到后台', '', 'light')}</div></div></div>`;
    } else if (st.stage === 'done') {
      clearInterval(dlTimer);
      box.innerHTML = `<div class="progHead">${esc(st.message || '已完成')} ${btn('mcpSetup','接入 AI 工具','plug-zap','green')}</div>`;
    } else if (st.stage === 'error') {
      clearInterval(dlTimer);
      box.innerHTML = `<div class="notice warn">下载中断：${esc(st.error || '网络错误')}（再次点击下载可断点续传）</div>`;
    } else if (st.stage === 'cancelled') {
      clearInterval(dlTimer);
      box.innerHTML = '<div class="notice">已暂停下载（已下载部分已保留，可随时续传）</div>';
    } else {
      box.innerHTML = '';
    }
  };

  const pollDl = async () => {
    if (t !== modalRev || !dlg.open) { clearInterval(dlTimer); return; }
    try {
      const cur = await api('modelCatalog');
      renderDl(cur.download || {});
      if (!cur.download?.running && cur.download?.stage === 'done') await refresh(false);
    } catch (_) {
      clearInterval(dlTimer);
    }
  };
  renderDl(dl);
  if (dl.running) dlTimer = setInterval(pollDl, 1000);
  dlg.task = {
    verifySetup: () => D.download?.running ? say('请等待组件准备完成') : verifySetup(),
    dlRunBtn: async () => {
      const ids = [...document.querySelectorAll('.dlPick:checked')].map(x => x.value);
      if (!ids.length) return say('请勾选需要校验或下载的组件');
      const st = await api('startDownload', { ids, mirror: $('#dlMirror')?.checked ?? true });
      renderDl(st);
      clearInterval(dlTimer);
      dlTimer = setInterval(pollDl, 1000);
      say('已开始下载，可随时放到后台继续使用');
    },
    dlCancelBtn: async () => {
      renderDl(await api('cancelDownload'));
      say('已请求暂停，保留已下载部分');
    },
    skipSetup: async () => {
      await api('dismissSetup');
      D.need_setup = false;
      dlg.close();
    },
  };
}

/* ==================== Global Action Dispatcher ==================== */
function backupDialog(b) {
  const rows = b.entries.map(x => `<div class="between row"><span>${esc(new Date(x.time * 1000).toLocaleString())}
    <small class="sub">${x.id.startsWith('weekly-') ? '自动' : '手动'} · ${bytes(x.size)}</small></span>
    ${btn('restoreCopy', '校验并恢复副本', '', 'white', 'data-id="' + esc(x.id) + '"')}</div>`).join('');
  modal('备份与恢复', `<div class="hwBanner"><b>已保存 ${b.entries.length} 份 · 可用空间 ${bytes(b.free)}</b>
    <small class="sub">包含索引、记忆、经验和常用设置。原始资料、模型和报告需另行备份。个人记录依赖当前 Windows 账户。</small></div>
    <div class="between gap"><span>每周自动备份</span>${btn('backupMode', b.weekly ? '已开启 · 关闭' : '开启', '', b.weekly ? 'green' : 'white', 'data-v="' + (b.weekly ? 'off' : 'on') + '"')}</div>
    <p class="sub gap">管理中心运行时，距上次备份满 7 天后在空闲时备份。自动备份满 3 份暂停，请移走旧备份。</p>
    ${b.full && b.weekly ? chip('已满 3 份，请整理备份目录', 'amber') : ''}
    ${b.error ? `<p class="error">${esc(b.error)}</p>` : ''}
    <p class="sub gap">恢复副本会写入独立的 restored 目录，不覆盖或切换当前数据库。</p>
    ${rows || '<p class="sub gap">还没有备份</p>'}`,
    btn('folder', '打开目录', 'folder-open', 'white', 'data-folder="backups"') +
    btn('backupNow', b.running ? '备份中…' : b.available ? '立即备份' : '尚未建库', 'download', 'green', b.running || !b.available ? 'disabled' : ''));
}

function diagnosticDialog(r) {
  const row = (label, value, ok) => `<div class="between row"><span>${esc(label)}</span>${chip(value, ok ? '' : 'amber')}</div>`;
  const failed = r.pages.failed + r.review_failed;
  modal('运行诊断', `<div class="hwBanner"><b>AnchorRAG v${esc(r.version)} · ${esc(r.system)} · Python ${esc(r.python)}</b>
    <small class="sub">磁盘可用 ${bytes(r.free)} · ${r.pages.done} / ${r.pages.total} 页已提取</small></div>
    ${r.free < 2 ** 30 ? chip('可用空间不足 1 GB，请及时清理', 'amber') : ''}
    <h3 class="gap">数据库快速检查</h3>
    ${Object.entries(r.databases).map(([name, state]) => row(name, state, state === '正常')).join('')}
    ${row('提取失败 / 复核失败', r.pages.failed + ' / ' + r.review_failed, !failed)}
    <h3 class="gap">模型文件</h3>${Object.entries(r.models).map(([name, ok]) => row(name, ok ? '已安装' : name.startsWith('BGE') ? '必选 · 缺失' : '可选 · 未安装', ok)).join('')}
    <p class="sub gap">导出到本地 Reports，只记录以上环境与统计信息，不包含文档内容、资料路径或日志。</p>`,
    btn('modelWizard', '管理模型') + btn('feedback', '反馈问题') + btn('exportDiagnostics', '导出诊断', 'download', 'green'));
}

function updateDialog() {
  const u = D.update;
  const active = ['checking', 'downloading', 'installing', 'waiting'].includes(u.stage);
  const status = u.message || (u.error ? '更新失败' : u.has_update ? '发现新版本 v' + u.latest :
    u.checked_at ? '已是最新版本' : '尚未检查');
  const modes = [['auto', '自动安装'], ['notify', '仅提醒'], ['off', '关闭自动检查']];
  const controls = modes.filter(([key]) => !u.development || key !== 'auto')
    .map(([key, label]) => btn('updateMode', label, key === u.mode ? 'check' : '',
      key === u.mode ? 'green' : 'white', 'data-v="' + key + '" aria-pressed="' + (key === u.mode) + '"')).join('');
  const checked = u.checked_at ? ' · 上次检查 ' + new Date(u.checked_at * 1000).toLocaleString() : '';
  const hint = u.development ? '开发目录请用 Git 更新。' :
    '自动安装会在任务空闲时备份并替换程序文件，保留资料、模型和设置。重启管理中心和 MCP 客户端后生效。';
  const canInstall = u.has_update && !active && !u.development && !u.error;
  return modal('软件更新',
    `<div class="hwBanner" id="updateDetails"><b>${esc(status)}</b><small class="sub">当前运行 v${esc(u.current)}${esc(checked)}</small></div>
    ${u.error ? `<p class="error">${esc(u.error)}</p>` : ''}
    <div class="line gap">${controls}</div>
    <p class="sub gap">管理中心启动时及运行期间每 6 小时检查 GitHub 正式版。关闭后仍可手动检查。</p>
    <p class="sub gap">${hint}</p>
    ${u.notes ? `<pre class="promptPreview gap">${esc(u.notes)}</pre>` : ''}`,
    btn('openRelease', '发布页') +
    (!active && u.stage !== 'installed' ? btn('checkUpdate', '立即检查', 'refresh-cw') : '') +
    (canInstall ? btn('installUpdate', '立即更新', 'download', 'green') : btn('close', '关闭')));
}

function showUpdate(u) {
  if (!u || !D) return;
  const changed = JSON.stringify(u) !== JSON.stringify(D.update);
  D.update = u;
  if (changed && dlg.open && $('#updateDetails')) updateDialog();
  window.syncUpdateBar?.();
}

async function act(el) {
  const { do: a, v, k, id, n, h, folder } = el.dataset;
  if (a === 'close') return dlg.close();
  if (!D && !['diagnose', 'exportDiagnostics', 'folder', 'backups', 'restoreCopy', 'feedback', 'backupMode', 'backupNow', 'modelWizard'].includes(a)) return refresh(true);
  if (dlg.open && Object.hasOwn(dlg.task || {}, a)) return dlg.task[a]();

  switch (a) {
    case 'progress': return detailProgress();
    case 'guideModal': return openGuideModal();
    case 'dismissGuide': {
      try { localStorage.setItem('anchorrag_guide_dismissed', '1'); } catch (_) {}
      $('#guideCard')?.remove();
      return say('已收起初次使用提醒，随时可点右上角「使用指引」重新查看');
    }
    case 'go': if (dlg.open) dlg.close(); return v==='docs' ? selectCourse('') : go(v);
    case 'refresh': return refresh(true);
    case 'index': return modal('立即处理', '<p>手动处理会立即归档投递箱资料、建立索引、转写音视频、识别关键帧、提取结构、独立复查并补标文字颜色，可能长时间占用 GPU。此次不等待接电、空闲和低负载。可随时暂停。</p>', btn('close', '取消') + btn('manual', '立即处理', 'play', 'green'));
    case 'manual': manual = await api('index'); dlg.close(); go('home'); return;
    case 'folder': return api('folder', { folder });
    case 'shelfFolder': return api('openShelf', { shelf: k });
    case 'memoryWindow': return api(a);
    case 'importHub': return importHubModal();
    case 'fetchModal': return openFetchModal(k);
    case 'purgeRemoved': return modal('清理已移除文件的缓存', '<p>仅清理已经从资料夹移走或删除的文件所残留的索引、转写、关键帧图片与向量缓存。</p><p class="sub gap">不会删除当前库内任何原始资料、现有索引或历史分析报告。</p>', btn('close', '取消') + btn('purgeNow', '确认清理', 'trash', 'green'));
    case 'purgeNow': {
      const r = await api('purgeRemoved');
      dlg.close();
      await refresh(true);
      const total = r.doc_rows + r.media_rows + r.disk_files;
      return say(total ? `已清理：文档残留 ${r.doc_rows} 条 · 音视频残留 ${r.media_rows} 条 · 缓存文件 ${r.disk_files} 个（释放 ${bytes(r.freed_bytes)}）` : '当前没有已移除文件的残留缓存');
    }
    case 'welcome': return welcome();
    case 'modelWizard': return openModelWizard(false);
    case 'backups':
    case 'backupMode':
    case 'backupNow': {
      if (a === 'backupNow') say('正在备份并校验数据库…');
      const before = modalRev;
      const b = await api(a, { weekly: v === 'on' });
      if (before === modalRev) backupDialog(b);
      if (a === 'backupNow') say('备份完成');
      return;
    }
    case 'restoreCopy': {
      say('正在校验并恢复到独立目录…');
      const r = await api(a, { id });
      return modal('副本恢复完成', `<p>已恢复至备份目录下的 ${esc(r.folder)}。当前数据库未切换。</p><p class="sub gap">切换前请关闭管理中心、后台监视器和 MCP，按 OPERATIONS.md 的说明操作。</p>`,
        btn('backups', '返回') + btn('folder', '打开目录', 'folder-open', 'green', 'data-folder="backups"'));
    }
    case 'diagnose': return diagnosticDialog(await api(a));
    case 'exportDiagnostics': {
      const r = await api(a);
      return modal('诊断已导出', '<p>' + esc(r.file) + '</p>', btn('folder', '打开报告目录', 'folder-open', 'green', 'data-folder="reports"'));
    }
    case 'about': return modal('关于 AnchorRAG',
      `<div class="hwBanner"><b>AnchorRAG v${esc(D.version)} · MIT License</b><small class="sub">个人多模态知识库与 MCP 服务</small></div>
      <p class="gap">索引和资料保存在本机。接入云端 AI 时，客户端请求的片段、原图和记录可能进入云端上下文。更新检查会连接 GitHub。</p>
      <p class="sub gap">反馈前请检查截图和附件，避免包含私人资料。</p>`,
      btn('feedback', '反馈问题') + btn('guideModal', '使用指引') + btn('updateInfo', '软件更新', 'refresh-cw', 'green'));
    case 'feedback': return api(a);
    case 'resetAsk': return modal('恢复后台默认设置', '<p>仅重置空闲时间、CPU 和 GPU 使用率上限、最低可用显存。资料、模型和更新偏好不会改变。</p>', btn('close', '取消') + btn('resetSettings', '恢复默认', '', 'green'));
    case 'resetSettings':
      D.monitor.settings = await api(a);
      dlg.close();
      go(view);
      return say('后台设置已恢复默认');
    case 'retryIndex':
      manual = await api('index', { retry: true });
      dlg.close();
      go('home');
      return say('已启动索引同步和失败页重试');
    case 'updateInfo': return updateDialog();
    case 'updateMode': return showUpdate(await api(a, { mode: v }));
    case 'installUpdate':
    case 'checkUpdate': return showUpdate(await api(a));
    case 'openRelease': return api('openRelease', { url: D.update?.url || '' });
    case 'model': {
      const res = await api('model', { model: $('#model').value });
      D.model = res.model;
      D.model_active = res.model_active;
      const lbl = { '9B': 'Qwen3.5-9B', '4B': 'Qwen3.5-4B', off: '仅本地检索 + 云端看图' }[res.model_active] || res.model_active;
      return say('已应用，下轮实际使用：' + lbl);
    }
    case 'videoFrame': {
      const block = el.closest('section');
      if (block.querySelector('img')) {
        block.querySelector('img').remove();
        el.textContent = '查看关键帧';
        return;
      }
      const img = document.createElement('img');
      img.style.cssText = 'display:block;width:100%;height:auto;margin-top:12px';
      const blob = await api('videoFrame', { path: C().media[Number(id)].path, time: Number(n) });
      block.append(img);
      setImage(img, blob);
      el.textContent = '收起画面';
      return;
    }
    case 'transcript': return transcriptView(Number(id), v === 'raw', Number(n));
    case 'mediaList': return modal('音视频 · ' + C().media.length, '<p class="sub">优先使用字幕，空缺时段本机转写。视频同时提取关键帧，原始记录可展开查看画面。</p>' + (C().media.filter((m, i) => !id || id === 'media' + i).map(m => {
      const vTrack = m.video?.[0];
      const aTrack = m.audio?.[0];
      const fields = [m.kind, fmtDur(Math.round(m.seconds || 0)), bytes(m.size), vTrack && `${vTrack.width} × ${vTrack.height}`, aTrack ? `${aTrack.codec_name} · ${aTrack.sample_rate} Hz` : '无音轨', m.subtitles?.length ? `内嵌字幕 ${m.subtitles.length} 轨` : '未检测到内嵌字幕', m.copies > 1 ? `相同内容 ${m.copies} 份` : ''];
      return `<section class="panel gap"><b style="overflow-wrap:anywhere">${esc(m.path)}</b><p class="sub">${esc(m.error || fields.filter(Boolean).join(' · '))}</p><p>${esc(speechState(m))} · ${esc(m.speech?.origin || '')} ${esc(m.speech?.detail || '')}</p>${m.visual ? `<p class="sub">画面${esc(frameState(m))} · ${m.visual.read} / ${m.visual.frames} 帧　${esc(m.visual.issue || '')}</p>` : ''}<div class="line gap">${(m.visual?.frames || (m.speech?.parts && !['failed', 'error', 'pending'].includes(m.state))) ? btn('transcript', m.visual ? '音画时间轴' : '查看转录', 'file-text', 'white', `data-id="${C().media.indexOf(m)}" data-n="0"`) : ''}${btn('moveFileModal', '移动 / 重命名', 'folder-input', 'white', `data-k="${esc(m.path)}"`)}${btn('deleteFileModal', '删除', 'trash', 'white', `data-k="${esc(m.path)}"`)}</div></section>`;
    }).join('') || '<p>从投递箱或指定课程导入音视频后，在这里查看。</p>'), '', true);
    case 'history': return modal('最近归档', C().log.map(logRow).join('') || '暂无记录', '', true);
    case 'undo': {
      const x = C().log.find(y => y.seq === Number(n));
      modal('撤销归档', `<p>${esc(x.dst)}</p><p>移回 ${esc(x.src)}</p><p class="sub gap">发生重名或原件变更时会停止。移回投递箱的文件将等待手动指定。</p>`, btn('close', '取消') + btn('undoNow', '确认撤销', '', 'green'));
      dlg.task = { undoNow: () => mutation('undo', { seq: x.seq }) };
      return;
    }
    case 'collection': return selectCourse(k);
    case 'cd': return selectCourse(k || '');
    case 'docView': docView = k; docs(); return;
    case 'resetStyle': Studio.reset(); return say('已恢复默认设置，记得点击保存');
    case 'saveStyle': D.style = await api('saveStyle', styleDraft); styleDraft = structuredClone(D.style); return say('默认归纳设置已保存，使用 summary_plan 的助手将沿用此设置');
    case 'styleFor': styleCourse = k || ''; return go('style');
    case 'new': modal('新建知识库', '<label for="name">一级实体文件夹名称</label><input id="name" maxlength="90" placeholder="例如 高等数学">', btn('close', '取消') + btn('create', '创建', 'plus', 'green')); $('#name').focus(); return;
    case 'create': return mutation('create', { shelf: $('#name').value.trim() });
    case 'manualImport': return importBox($('#shelf').value);
    case 'import': return view==='docs' && !dlg.open ? chooseFiles(k) : importBox(k);
    case 'inbox': return pendingBox();
    case 'assign': {
      if (!shelves().length) return say('请先创建知识库');
      const x = C().inbox[n];
      modal('指定归属', `<p>${esc(x.src)}</p><label for="dest">移动到知识库</label><select id="dest">${opts(shelves(), current)}</select>`, btn('close', '取消') + btn('place', '确认归档', '', 'green'));
      dlg.task = { place: () => mutation('assign', { src: x.src, stamp: x.stamp, shelf: $('#dest').value }) };
      return;
    }
    case 'sections': return modal(display(current) + ' · 章节目录', C().sections.filter(x => x.course === current).map(x => `<details class="summary"><summary>${esc(x.chapter)} · ${x.outline.count} 页 · ${x.links.length} 组候选衔接</summary>${x.outline.summary.map(y => `<p class="gap">${esc(y.heading)} <small>${esc(y.file.split('/').at(-1))} / ${y.page}</small></p>`).join('')}</details>`).join('') || '等待本地完成章节整理。', '', true);
    case 'health': {
      const q = await api('quality');
      const groups = q.live_groups || [];
      const total = q.live_total || 0;
      const failed = q.live_failed || 0;
      const err = D.monitor.info.error || '';
      const conflicts = q.possible_conflicts?.length || 0;
      const head = `<div class="progHead"><div class="between"><span>待回查原图</span><b>${total} 页</b></div><small class="sub">机器提示 ${q.machine_total} 页 · 已严格复核排除 ${q.covered_total} 页 · 归纳疑点 ${q.card_doubts} 页（重合只计一次） · 异常 ${failed} 页${conflicts ? ` · 跨页冲突 ${conflicts} 组` : ''} · 实时更新 ${esc(q.live_at || '')}</small></div>`;
      const errBox = err ? `<div class="doc gap" style="border-color:#e8c5c5;background:#fff7f7;color:#992b2b">后台报错：${esc(err)}</div>` : '';
      const byCourse = new Map();
      for (const g of groups) {
        const parts = g.file.split('/');
        const shelf = parts.length > 1 ? parts[0] : '';
        const sub = parts.length > 1 ? parts.slice(1).join('/') : g.file;
        let c = byCourse.get(shelf);
        if (!c) { c = { shelf, name: display(shelf), failed: 0, risk: 0, files: [] }; byCourse.set(shelf, c); }
        c.failed += g.failed;
        c.risk += g.risk;
        c.files.push({ ...g, sub });
      }
      const courses = [...byCourse.values()].sort((a, b) => (b.failed + b.risk) - (a.failed + a.risk));
      const list = courses.length ? courses.map(c => {
        const cBadges = (!c.failed && !c.risk ? chip('已复核') : '') + (c.failed ? chip('超长/异常 ' + c.failed, 'amber') : '') + (c.risk ? chip('疑点 ' + c.risk, '') : '');
        const inner = c.files.map(g => {
          const fBadges = (g.failed ? chip('超长 ' + g.failed, 'amber') : '') + (g.risk ? chip('疑点 ' + g.risk, '') : '');
          const pageButton = p => `<button type="button" class="pageChip ${['risk','doubt'].includes(p.kind)?'':'warn'}" data-do="open" data-id="${esc(g.id)}" data-n="${p.page}" title="${esc(p.reason)}">第 ${p.page} 页</button>`;
          const notes = g.pages.filter(p=>p.kind==='doubt').map(p=>`<div class="line gap">${pageButton(p)}<span style="flex:1;overflow-wrap:anywhere;color:var(--ink-2);font-size:14px;line-height:1.6">${esc(p.reason)}</span></div>`).join('');
          const chips = g.pages.filter(p=>p.kind!=='doubt').map(pageButton).join('');
          const done = g.covered?.length ? `<details class="gap"><summary>已严格复核的机器提示 · ${g.covered.length} 页</summary><div class="pageChips">${g.covered.map(pageButton).join('')}</div></details>` : '';
          return `<details class="healthSub"><summary><span class="clip">${esc(g.sub)}</span><span class="line">${fBadges || chip('已复核')}${link('open', '打开文件', `data-id="${esc(g.id)}" data-n="${g.pages[0]?.page || g.covered?.[0]?.page || 1}"`)}</span></summary>${notes}${chips?`<div class="pageChips">${chips}</div>`:''}${done}</details>`;
        }).join('');
        return `<details class="healthGroup"><summary><span class="line">${I('folder')}<b>${esc(c.name)}</b><small class="sub">${c.files.length} 个文件</small></span><span class="line">${cBadges}${I('chevron-down')}</span></summary><div class="healthBody">${inner}</div></details>`;
      }).join('') : '<p class="sub gap">当前没有需要回查原图的疑点或异常页面。</p>';
      return modal('按需回查原图清单', head + errBox + list + '<p class="sub gap">先按主文件夹分类，展开后点击任意文件或页码即可打开「原图 + 结构」双栏核对。</p>', '', true);
    }
    case 'moveFileModal':
      if(view==='docs'){
        dlg.close();
        const row=$$('.dmPick').find(b=>b.value===k)?.closest('.dmRow');
        if(row) return docMenu(row.querySelector('[data-do=docMenu]'),{path:k,dir:false});
        return operate('move',[k]);
      }
      return;
    case 'deleteFileModal':
      if(view==='docs') return operate('delete',[k]);
      return;
    case 'editFile': return fileEditor(files.get(id), h);
    case 'docMenu': return docMenu(el,shown[Number(el.closest('.dmRow').dataset.index)]);
    case 'materialNote': return editMaterialNote(k);
    case 'docMore': return docMenu(el);
    case 'dmMove': return operate('move');
    case 'dmCopy': return operate('copy');
    case 'dmDelete': return operate('delete');
    case 'dmCancel': picked.clear(); return syncSelection();
    case 'clearDocs': return clearDocs();
    case 'newSubdir': return openNewSubdirModal();
    case 'mcpSetup': return openMcpSetupModal();
    case 'pageBack': case 'pageNext': return (view==='docs'?window.fullPreview:openDoc)(id,Number(n)||1);
    case 'open':
      if(view==='docs' && !n && el.closest('.dmRow')) return window.openDoc(id,0);
      return openDoc(id,Number(n)||1);
    case 'extract': return openDoc(id,Number(n)||1,true);
    case 'pause': case 'resume': await api('monitor', { pause: a === 'pause' }); await refresh(true); return say(a === 'pause' ? '已请求暂停' : '已恢复自动模式');
    case 'saveConfig': {
      const data = {};
      for (const [ck] of controls) {
        const elInput = $('#' + ck);
        if (!elInput.reportValidity() || !elInput.value) throw Error('请检查数值');
        data[ck] = Number(elInput.value);
      }
      D.monitor.settings = await api('settings', data);
      return say('已保存，下轮处理生效');
    }
  }
}

/* ==================== Events, Polling & Bootstrap ==================== */
document.addEventListener('click', async e => {
  const el = e.target.closest('[data-do]');
  if (!el || el.dataset.busy) return;
  el.dataset.busy = '1';
  try {
    await act(el);
  } catch (err) {
    fail(err);
  } finally {
    delete el.dataset.busy;
  }
});

function paintWork() {
  if ($('#workMini')) $('#workMini').innerHTML = compactWork();
  if ($('.hero')) $('.hero').innerHTML = hero();
  if ($('#liveProgress')) detailProgress(true);
  if ($('#state')) $('#state').innerHTML = stateBox();
}

async function poll(brief = false) {
  if (polling || !D) return;
  polling = true;
  try {
    const wasActive = Boolean(currentWork());
    let p = await api('pulse', {brief});
    if (brief && wasActive && !p.manual.running && !p.monitor.busy) {
      p = await api('pulse');
    }
    if (!p.signature) {
      manual = p.manual;
      Object.assign(D.monitor, p.monitor);
      paintWork();
      return;
    }
    showUpdate(p.update);
    const done = manual.running && !p.manual.running;
    const dlDone = D.download?.running && !p.download?.running && p.download?.stage === 'done';
    manual = p.manual;
    D.monitor = p.monitor;
    D.visual = p.visual;
    D.download = p.download || D.download;
    foot();
    window.syncDlBar?.();
    if (done) say(manual.message);
    if (dlDone) say('后台模型下载完成');
    const sig = p.signature.join();
    const finished = wasActive && !currentWork();
    if ($('#liveProgress') && !busy && (finished || done || lastSig !== sig)) {
      await refresh();
    } else if (!dlg.open && !document.hidden && !busy && !$('#dmPopup, #dmName') && !(view==='docs' && ($('.drawer.open') || dragged)) && !document.activeElement?.matches('select,#wbQ') && (finished || done || lastSig !== sig || p.files !== files.size || p.chunks !== D.chunks)) {
      const old = C().log[0]?.seq;
      await refresh();
      if (C().log[0] && old !== C().log[0].seq) say('已归档到 ' + C().log[0].dst);
      if(view==='home') go(view);
      if(view==='docs'){
        if(dlg.open || $('#dmName,#dmPopup,.drawer.open') || dragged || document.activeElement.matches('#wbQ,select')) return;
        go('docs',capturePosition());
      }
      lastSig = sig;
    }
    paintWork();
  } catch (e) {
    fail(e);
  } finally {
    polling = false;
  }
}

$('#refresh').innerHTML = I('refresh-cw');

async function connect() {
  if (location.hash) {
    key = (await api('session')).key;
    sessionStorage.s = key;
    history.replaceState({}, '', '/');
  }
  api('theme', { dark: document.documentElement.dataset.theme === 'dark' }).catch(() => {});
  await refresh(true);
  await poll();
  window.syncUpdateBar?.();
  if (D.need_setup && !dlg.open) welcome().catch(fail);
}

connect().catch(e => { panel.innerHTML = empty('circle-alert', '无法读取本机数据', e.message, btn('diagnose', '运行诊断') + btn('backups', '备份与恢复')); });
setInterval(() => {
  if (!D || document.hidden) return;
  tick2++;
  const active = Boolean(currentWork() || $('#liveProgress'));
  const period = $('#updateDetails') || D.download?.running ? 3 : active ? 6 : 12;
  if (tick2 % period === 0) poll();
  else if (active || tick2 % 3 === 0) poll(true);
}, 1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
document.addEventListener('keydown', e => {
  if (e.key === '/' && !dlg.open && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName || '')) {
    e.preventDefault();
    if (view !== 'docs') selectCourse('');
    setTimeout(() => $('#wbQ')?.focus(), 20);
  }
});
