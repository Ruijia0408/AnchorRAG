'use strict';

/* Three-Pane Desktop Workbench + Dark Mode + Slide-Over Drawer + Smooth Transitions */
(() => {
  let drawerEl = null;
  let drawerDoc = null;

  const SUN_SVG = '<svg class="sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>';
  const MOON_SVG = '<svg class="sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>';

  let theme = localStorage.getItem('localrag_theme')
    || (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');

  function applyTheme(t) {
    theme = t === 'dark' ? 'dark' : 'light';
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('localrag_theme', theme);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#0D1015' : '#F2F6FC');
    const scheme = document.querySelector('meta[name="color-scheme"]');
    if (scheme) scheme.setAttribute('content', theme);
    const btnEl = $('#themeToggleBtn');
    if (btnEl) {
      btnEl.innerHTML = theme === 'dark' ? SUN_SVG : MOON_SVG;
      btnEl.title = theme === 'dark' ? '切换浅色模式' : '切换暗色模式';
    }
    if (typeof key !== 'undefined' && key) api('theme', { dark: theme === 'dark' }).catch(() => {});
  }

  function ensureDrawer() {
    if (!drawerEl) {
      drawerEl = document.createElement('div');
      drawerEl.className = 'drawer';
      drawerEl.id = 'sideDrawer';
      document.body.appendChild(drawerEl);
    }
  }

  function openDrawer(title, bodyHtml, footHtml = '') {
    ensureDrawer();
    drawerEl.innerHTML = `<div class="drawerHead"><h3 title="${esc(title)}">${esc(title)}</h3><button type="button" class="icon" id="closeDrawerBtn" aria-label="关闭">${I('x', 'sm')}</button></div>
      <div class="drawerBody">${bodyHtml}</div>
      ${footHtml ? `<div class="drawerFoot">${footHtml}</div>` : ''}`;
    drawerEl.classList.add('open');
    document.body.classList.add('drawer-open');
    $('#closeDrawerBtn').onclick = closeDrawer;
  }

  function closeDrawer() {
    if (!drawerEl) return;
    drawerEl.classList.remove('open');
    document.body.classList.remove('drawer-open');
    drawerDoc = null;
  }

  function openQuickCmdDrawer(courseKey) {
    if (!styleDraft) styleDraft = Object.assign(STYLE_DEFAULT(), structuredClone(D.style || {}));
    const libs = shelves();
    if (courseKey) styleCourse = courseKey;
    else if (!styleCourse && libs.length) styleCourse = libs[0][0];
    const s = styleDraft;
    openDrawer(
      '快捷生成整理指令',
      `<label style="margin-top:0">目标知识库</label>
       <select id="drCourse" style="width:100%">${libs.length ? opts(libs, styleCourse) : '<option value="">当前资料</option>'}</select>
       <label>总结范围</label>
       <input id="drScope" value="${esc(s.scope || '全部内容')}" placeholder="例如：全部内容 / 第 1-3 章">
       <label>分析模式</label>
       <select id="drMode" style="width:100%">${opts(STYLE_MODE.map(x => [x[0], x[0]]), s.mode || '自动判断')}</select>
       <label>保存格式</label>
       <select id="drFormat" style="width:100%">${opts(STYLE_FORMAT.map(x => [x[0], x[0]]), s.format || 'Markdown 文件 (.md)')}</select>
       <pre class="promptPreview" id="drPreview">${esc(buildPromptText(s, styleCourse))}</pre>`,
      `<button type="button" class="white" id="drFullStyle">更多样式</button><button type="button" class="green" id="drCopy">${I('copy', 'sm')}一键复制指令</button>`
    );
    const sync = () => {
      if ($('#drCourse')) styleCourse = $('#drCourse').value;
      styleDraft.scope = $('#drScope').value;
      styleDraft.mode = $('#drMode').value;
      styleDraft.format = $('#drFormat').value;
      $('#drPreview').textContent = buildPromptText(styleDraft, styleCourse);
    };
    for (const id of ['drCourse', 'drScope', 'drMode', 'drFormat']) {
      const el = $('#' + id);
      if (el) el.oninput = el.onchange = sync;
    }
    $('#drCopy').onclick = async () => {
      await navigator.clipboard.writeText(buildPromptText(styleDraft, styleCourse));
      say('已复制整理指令');
    };
    $('#drFullStyle').onclick = () => { closeDrawer(); go('style'); };
  }

  async function openDocDrawer(id, page = 1) {
    const f = files.get(id);
    if (!f) return baseOpenDoc(id, page, false);
    const request={id,page};
    drawerDoc=request;
    const resume=view==='docs' && !page;
    if(resume)reader=null;
    openDrawer(f.name, `<div class="empty">${I('refresh-cw', 'lg spin')}<p class="gap">正在加载预览…</p></div>`);
    try {
      if(resume) await rememberQueue;
      const d=resume ? await api('info',{id,resume:true}) : await readPage(id,page);
      if(drawerDoc!==request)return;
      if(view==='docs'){
        if(resume || reader?.id!==id || reader.hash!==d.h)startReading(id,d);
        rememberReading(id,d);
      }
      const pg = d.page || page;
      const pages = d.total || 1;
      const imgHtml = d.visual ? '<img class="drawerImg" id="drawerPreviewImg" alt="正在加载原图">' : '';
      const o = d.outline;
      const status = o?.state === 'verified' ? chip('已核对') : o?.audit === 'risk' ? chip('需回查原图', 'neutral') : o?.state === 'candidate' ? chip('已结构化') : '';
      const textBody = o?.body
        ? `<div class="outline gap"><div class="between"><b>本地结构大纲</b>${status}</div><div class="tree">${esc(o.body)}</div></div>`
        : d.text ? `<div class="outline gap"><b>提取正文</b><div class="tree">${esc(d.text)}</div></div>` : '<p class="sub gap">当前页暂无已提取文本</p>';
      const pager = pages > 1
        ? `<div class="line"><button type="button" class="white" id="drPrev" ${pg <= 1 ? 'disabled' : ''}>${I('chevron-left', 'sm')}</button><small class="num">${view==='docs' ? `<input id="drPage" aria-label="跳转页码" type="number" min="1" max="${pages}" value="${pg}">` : pg} / ${pages}</small><button type="button" class="white" id="drNext" ${pg >= pages ? 'disabled' : ''}>${I('chevron-right', 'sm')}</button></div>`
        : `<small class="sub">${bytes(f.size)}</small>`;
      openDrawer(f.name, `<p class="sub" style="margin-bottom:10px">${esc(f.path)}</p>${imgHtml}${textBody}`, `${pager}<div class="line"><button type="button" class="light" id="drModal">完整视图</button></div>`);
      const jump=$('#drPage');
      if(jump) {
        jump.onkeydown=e=>{ if(e.key==='Enter') jump.blur(); };
        jump.onchange=()=>{
          const next=Math.max(1,Math.min(pages,parseInt(jump.value,10)||pg));
          jump.value=next;
          if(next!==pg) openDocDrawer(id,next);
        };
      }
      if ($('#drPrev')) $('#drPrev').onclick = () => openDocDrawer(id, pg - 1);
      if ($('#drNext')) $('#drNext').onclick = () => openDocDrawer(id, pg + 1);
      $('#drModal').onclick = () => { closeDrawer(); baseOpenDoc(id, pg, false); };
      if (d.visual) {
        const imgEl = $('#drawerPreviewImg');
        readPage(id,pg,'image').then(blob=>{
          if (drawerDoc===request && imgEl?.isConnected) setImage(imgEl, blob);
        }).catch(err=>{
          if(view==='docs' && drawerDoc===request && imgEl?.isConnected) imgEl.alt=err.message || '加载失败';
        });
      }
    } catch (err) {
      if(drawerDoc!==request)return;
      openDrawer(f.name, `<p class="error">${esc(err.message || '加载失败')}</p>`, '<button type="button" class="white" id="drFallback">改用完整弹窗打开</button>');
      if ($('#drFallback')) $('#drFallback').onclick = () => { closeDrawer(); baseOpenDoc(id, page||1, false); };
    }
  }

  function renderInto(target, k, position) {
    if (k === 'home') home();
    else if (k === 'docs') docs(position);
    else if (k === 'style') stylePage();
    else if (k === 'settings') { settings(); extras().catch(fail); }
    if(position) return;
    target.classList.remove('viewEnter');
    void target.offsetWidth;
    target.classList.add('viewEnter');
  }

  function renderWorkbench(k, position) {
    const libs = shelves();
    const { pct, badge } = progressInfo();
    const reviewCount = (D.visual.risk || 0) + (D.visual.failed || 0);
    const sideCourses = libs.map(([ck, name]) => {
      const cnt = D.files.filter(x => x.shelf === ck).length + C().media.filter(m => m.path.startsWith(ck + '/')).length;
      const on = k === 'docs' && dirPath.split('/')[0] === ck;
      return `<button type="button" class="wbItem ${on ? 'on' : ''}" data-wb-course="${esc(ck)}" data-drop-course="${esc(ck)}">${I('folder', 'sm')}<span class="clip">${esc(name)}</span><span class="wbCnt">${cnt}</span></button>`;
    }).join('');

    panel.innerHTML = `<div class="wbShell">
      <div class="wbSide">
        <div class="wbBrand">
          <span class="bTitle"><img src="/logo.svg" alt="">AnchorRAG</span>
          <div class="line">
            <button type="button" class="icon" id="themeToggleBtn" title="${theme === 'dark' ? '切换浅色模式' : '切换暗色模式'}" aria-label="切换主题">${theme === 'dark' ? SUN_SVG : MOON_SVG}</button>
            <button type="button" class="icon" data-do="refresh" title="刷新" aria-label="刷新">${I('refresh-cw', 'sm')}</button>
          </div>
        </div>
        <div class="wbSearch">${I('search', 'sm')}<input id="wbQ" placeholder="搜索资料 (/)" value="${esc(docSearch)}"></div>
        <div class="wbNav">
          <button type="button" class="wbItem ${k === 'home' ? 'on' : ''}" data-do="go" data-v="home">${I('layout-dashboard', 'sm')}总览</button>
          <div class="dmNav ${k==='docs' && !dirPath?'active':''}">
            <button id="dmFold" type="button" aria-controls="dmCourses" aria-expanded="true" aria-label="展开或折叠课程">${I('chevron-down','sm')}</button>
            <button type="button" data-wb-course="">资料管理</button>
            <button type="button" data-do="new" aria-label="新建知识库" title="新建知识库">${I('plus','sm')}</button>
          </div>
          <div id="dmCourses" class="wbNav">${sideCourses}</div>
        </div>
        <div class="wbFoot">
          <div id="wbUpdateSlot"></div>
          <div id="wbDlSlot"></div>
          <button type="button" class="wbMiniProg" data-do="progress">
            <div class="between"><span>${esc(badge)}</span><b>${pct}%</b></div>
            <span class="track"><i style="width:${pct}%"></i></span>
          </button>
          <div class="wbNav">
            <button type="button" class="wbItem" data-do="inbox">${I('inbox', 'sm')}投递箱<span class="wbCnt">${C().inbox.length}</span></button>
            <button type="button" class="wbItem" data-do="health">${I('eye', 'sm')}待回查<span class="wbCnt">${reviewCount}</span></button>
            <button type="button" class="wbItem ${k === 'style' ? 'on' : ''}" data-do="go" data-v="style">${I('notebook-pen', 'sm')}输出样式</button>
            <button type="button" class="wbItem ${k === 'settings' ? 'on' : ''}" data-do="go" data-v="settings">${I('settings-2', 'sm')}系统设置</button>
          </div>
        </div>
      </div>
      <div class="wbMain" id="wbMain"></div>
    </div>`;

    $('#themeToggleBtn').onclick = () => applyTheme(theme === 'dark' ? 'light' : 'dark');
    const fold=$('#dmFold');
    function setFold(closed) {
      $('#dmCourses').hidden=closed;
      fold.setAttribute('aria-expanded',String(!closed));
    }
    setFold(localStorage.getItem('dmCollapsed')==='1');
    fold.onclick=()=>{
      setFold(!$('#dmCourses').hidden);
      localStorage.setItem('dmCollapsed',$('#dmCourses').hidden?'1':'0');
    };
    for(const b of panel.querySelectorAll('[data-wb-course]')) {
      b.onclick=()=>selectCourse(b.dataset.wbCourse);
      if(b.dataset.wbCourse) bindDrop(b,b.dataset.wbCourse);
    }
    const wbQ=$('#wbQ');
    if(k==='docs') wbQ.placeholder='搜索全部资料 (/)';
    wbQ.onkeydown=e=>{
      if(e.isComposing) return;
      if(e.key==='Enter'){
        searchDocs(wbQ.value.trim());
      }else if(e.key==='Escape'){
        wbQ.value='';
        if(view==='docs') clearDocs();
      }
    };

    const host = $('#wbMain');
    renderInto(host, k, position);
    window.syncDlBar();
    window.syncUpdateBar();
  }

  const baseOpenDoc = window.openDoc;
  window.go = function (k, position=null) {
    ensureDrawer();
    hideMenu();
    if(view==='docs' && k!=='docs') { reader=null;listObserver?.disconnect();picked.clear(); docSearch=docStatus=''; }
    if(view==='docs' && drawerEl?.classList.contains('open')) closeDrawer();
    view = k;
    rev++;
    if(!position) window.scrollTo(0, 0);
    renderWorkbench(k, position);
  };
  window.fullPreview = baseOpenDoc;
  window.openDoc = function (id, page = 1, forceModal = false) {
    if (forceModal) return baseOpenDoc(id, page, true);
    return openDocDrawer(id, page);
  };

  document.addEventListener('click', e => {
    const btnEl = e.target.closest('[data-do="quickCmdDrawer"]');
    if (btnEl) {
      e.stopImmediatePropagation();
      openQuickCmdDrawer(btnEl.dataset.k || current);
    }
  }, true);

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && drawerEl?.classList.contains('open')) closeDrawer();
  });

  window.syncUpdateBar = function () {
    const slot = $('#wbUpdateSlot');
    if (!slot) return;
    const u = D?.update;
    if (u && (u.has_update || u.stage === 'installed' || (u.error && u.mode === 'auto'))) {
      slot.innerHTML = `<button type="button" class="wbMiniProg wbDlBar" data-do="updateInfo" title="查看软件更新"><div class="between"><span>${u.stage === 'installed' ? '更新已安装' : u.error ? '更新失败' : u.stage === 'waiting' ? '等待空闲' : u.stage === 'installing' ? '正在安装' : u.stage === 'downloading' ? '正在下载' : '发现新版本'}</span><b>v${esc(u.latest)}</b></div><small class="sub">${u.stage === 'installed' ? '请重启管理中心和 MCP 客户端' : '当前 v' + esc(u.current) + ' · 点击查看'}</small></button>`;
    } else {
      slot.innerHTML = '';
    }
  };

  window.syncDlBar = function () {
    const slot = $('#wbDlSlot');
    if (!slot) return;
    const dl = D?.download;
    if (dl && dl.running) {
      const spd = dl.speed ? bytes(dl.speed) + '/s' : '下载中';
      slot.innerHTML = `<button type="button" class="wbMiniProg wbDlBar" data-do="modelWizard" title="点击查看模型下载详情"><div class="between"><span>模型下载 · ${esc(spd)}</span><b>${dl.percent || 0}%</b></div><span class="track"><i style="width:${dl.percent || 0}%"></i></span></button>`;
    } else {
      slot.innerHTML = '';
    }
  };

  applyTheme(theme);
  document.body.classList.add('layout-a');
  ensureDrawer();
})();
