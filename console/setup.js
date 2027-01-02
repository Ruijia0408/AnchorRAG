'use strict';

const { welcome } = (() => {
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


// Commands for this view.

registerAction('welcome', async el => {
  return welcome();
});

registerAction('modelWizard', async el => {
  return openModelWizard(false);
});

registerAction('mcpSetup', async el => {
  return openMcpSetupModal();
});

return { welcome };
})();
