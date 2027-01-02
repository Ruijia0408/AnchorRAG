'use strict';

const { foot, currentWork, compactWork, hero, detailProgress, home } = (() => {
/* ==================== Navigation, Progress & Overview ==================== */
function foot() {
  const m = D.monitor;
  $('#foot').innerHTML = `<button type="button" class="statusBtn" data-do="progress" title="查看本地处理进度"><i class="dot ${m.paused || !m.live ? 'wait' : ''}"></i>${m.paused ? '已暂停' : m.live ? '运行中' : '已停止'}</button>`;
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


// Commands for this view.

registerAction('progress', async el => {
  return detailProgress();
});

registerAction('guideModal', async el => {
  return openGuideModal();
});

registerAction('dismissGuide', async el => {
  try { localStorage.setItem('anchorrag_guide_dismissed', '1'); } catch (_) {}
  $('#guideCard')?.remove();
  return say('已收起初次使用提醒，随时可点右上角「使用指引」重新查看');
});

registerAction('go', async el => {
  const { v } = el.dataset;
  if (dlg.open) dlg.close(); return v==='docs' ? selectCourse('') : go(v);
});

registerAction('refresh', async el => {
  return refresh(true);
});

registerAction('index', async el => {
  return modal('立即处理', '<p>手动处理会立即归档投递箱资料、建立索引、转写音视频、识别关键帧、提取结构、独立复查并补标文字颜色，可能长时间占用 GPU。此次不等待接电、空闲和低负载。可随时暂停。</p>', btn('close', '取消') + btn('manual', '立即处理', 'play', 'green'));
});

registerAction('manual', async el => {
  manual = await api('index'); dlg.close(); go('home'); return;
});

registerAction('folder', async el => {
  const { folder } = el.dataset;
  return api('folder', { folder });
});

registerAction('shelfFolder', async el => {
  const { k } = el.dataset;
  return api('openShelf', { shelf: k });
});

registerAction('memoryWindow', async el => {
  const { do: a } = el.dataset;
  return api(a);
});

registerAction('pause resume', async el => {
  const { do: a } = el.dataset;
  await api('monitor', { pause: a === 'pause' }); await refresh(true); return say(a === 'pause' ? '已请求暂停' : '已恢复自动模式');
});

return { foot, currentWork, compactWork, hero, detailProgress, home };
})();
