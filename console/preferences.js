'use strict';

const { STYLE_MODE, STYLE_FORMAT, STYLE_DETAIL, STYLE_DEFAULT, buildPromptText, stylePage, stateBox, settings, extras, showUpdate } = (() => {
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


// Commands for this view.

registerAction('purgeRemoved', async el => {
  return modal('清理已移除文件的缓存', '<p>仅清理已经从资料夹移走或删除的文件所残留的索引、转写、关键帧图片与向量缓存。</p><p class="sub gap">不会删除当前库内任何原始资料、现有索引或历史分析报告。</p>', btn('close', '取消') + btn('purgeNow', '确认清理', 'trash', 'green'));
});

registerAction('purgeNow', async el => {
  const r = await api('purgeRemoved');
  dlg.close();
  await refresh(true);
  const total = r.doc_rows + r.media_rows + r.disk_files;
  return say(total ? `已清理：文档残留 ${r.doc_rows} 条 · 音视频残留 ${r.media_rows} 条 · 缓存文件 ${r.disk_files} 个（释放 ${bytes(r.freed_bytes)}）` : '当前没有已移除文件的残留缓存');
});

registerAction('backups backupMode backupNow', async el => {
  const { do: a, v } = el.dataset;
  if (a === 'backupNow') say('正在备份并校验数据库…');
  const before = modalRev;
  const b = await api(a, { weekly: v === 'on' });
  if (before === modalRev) backupDialog(b);
  if (a === 'backupNow') say('备份完成');
  return;
});

registerAction('restoreCopy', async el => {
  const { do: a, id } = el.dataset;
  say('正在校验并恢复到独立目录…');
  const r = await api(a, { id });
  return modal('副本恢复完成', `<p>已恢复至备份目录下的 ${esc(r.folder)}。当前数据库未切换。</p><p class="sub gap">切换前请关闭管理中心、后台监视器和 MCP，按 OPERATIONS.md 的说明操作。</p>`,
    btn('backups', '返回') + btn('folder', '打开目录', 'folder-open', 'green', 'data-folder="backups"'));
});

registerAction('diagnose', async el => {
  const { do: a } = el.dataset;
  return diagnosticDialog(await api(a));
});

registerAction('exportDiagnostics', async el => {
  const { do: a } = el.dataset;
  const r = await api(a);
  return modal('诊断已导出', '<p>' + esc(r.file) + '</p>', btn('folder', '打开报告目录', 'folder-open', 'green', 'data-folder="reports"'));
});

registerAction('about', async el => {
  return modal('关于 AnchorRAG',
       `<div class="hwBanner"><b>AnchorRAG v${esc(D.version)} · MIT License</b><small class="sub">个人多模态知识库与 MCP 服务</small></div>
       <p class="gap">索引和资料保存在本机。接入云端 AI 时，客户端请求的片段、原图和记录可能进入云端上下文。更新检查会连接 GitHub。</p>
       <p class="sub gap">反馈前请检查截图和附件，避免包含私人资料。</p>`,
       btn('feedback', '反馈问题') + btn('guideModal', '使用指引') + btn('updateInfo', '软件更新', 'refresh-cw', 'green'));
});

registerAction('feedback', async el => {
  const { do: a } = el.dataset;
  return api(a);
});

registerAction('resetAsk', async el => {
  return modal('恢复后台默认设置', '<p>仅重置空闲时间、CPU 和 GPU 使用率上限、最低可用显存。资料、模型和更新偏好不会改变。</p>', btn('close', '取消') + btn('resetSettings', '恢复默认', '', 'green'));
});

registerAction('resetSettings', async el => {
  const { do: a } = el.dataset;
  D.monitor.settings = await api(a);
  dlg.close();
  go(view);
  return say('后台设置已恢复默认');
});

registerAction('retryIndex', async el => {
  manual = await api('index', { retry: true });
  dlg.close();
  go('home');
  return say('已启动索引同步和失败页重试');
});

registerAction('updateInfo', async el => {
  return updateDialog();
});

registerAction('updateMode', async el => {
  const { do: a, v } = el.dataset;
  return showUpdate(await api(a, { mode: v }));
});

registerAction('installUpdate checkUpdate', async el => {
  const { do: a } = el.dataset;
  return showUpdate(await api(a));
});

registerAction('openRelease', async el => {
  return api('openRelease', { url: D.update?.url || '' });
});

registerAction('model', async el => {
  const res = await api('model', { model: $('#model').value });
  D.model = res.model;
  D.model_active = res.model_active;
  const lbl = { '9B': 'Qwen3.5-9B', '4B': 'Qwen3.5-4B', off: '仅本地检索 + 云端看图' }[res.model_active] || res.model_active;
  return say('已应用，下轮实际使用：' + lbl);
});

registerAction('resetStyle', async el => {
  Studio.reset(); return say('已恢复默认设置，记得点击保存');
});

registerAction('saveStyle', async el => {
  D.style = await api('saveStyle', styleDraft); styleDraft = structuredClone(D.style); return say('默认归纳设置已保存，使用 summary_plan 的助手将沿用此设置');
});

registerAction('styleFor', async el => {
  const { k } = el.dataset;
  styleCourse = k || ''; return go('style');
});

registerAction('saveConfig', async el => {
  const data = {};
  for (const [ck] of controls) {
    const elInput = $('#' + ck);
    if (!elInput.reportValidity() || !elInput.value) throw Error('请检查数值');
    data[ck] = Number(elInput.value);
  }
  D.monitor.settings = await api('settings', data);
  return say('已保存，下轮处理生效');
});

return { STYLE_MODE, STYLE_FORMAT, STYLE_DETAIL, STYLE_DEFAULT, buildPromptText, stylePage, stateBox, settings, extras, showUpdate };
})();
