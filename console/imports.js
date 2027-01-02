'use strict';

const { upload, noteButton, chooseFiles, importBox, mutation, logRow, fileEditor, transcriptView, videoLink, openFetchModal } = (() => {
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


// Commands for this view.

registerAction('importHub', async el => {
  return importHubModal();
});

registerAction('fetchModal', async el => {
  const { k } = el.dataset;
  return openFetchModal(k);
});

registerAction('manualImport', async el => {
  return importBox($('#shelf').value);
});

registerAction('import', async el => {
  const { k } = el.dataset;
  return view==='docs' && !dlg.open ? chooseFiles(k) : importBox(k);
});

registerAction('inbox', async el => {
  return pendingBox();
});

registerAction('assign', async el => {
  const { n } = el.dataset;
  if (!shelves().length) return say('请先创建知识库');
  const x = C().inbox[n];
  modal('指定归属', `<p>${esc(x.src)}</p><label for="dest">移动到知识库</label><select id="dest">${opts(shelves(), current)}</select>`, btn('close', '取消') + btn('place', '确认归档', '', 'green'));
  dlg.task = { place: () => mutation('assign', { src: x.src, stamp: x.stamp, shelf: $('#dest').value }) };
  return;
});

registerAction('materialNote', async el => {
  const { k } = el.dataset;
  return editMaterialNote(k);
});

registerAction('newSubdir', async el => {
  return openNewSubdirModal();
});

return { upload, noteButton, chooseFiles, importBox, mutation, logRow, fileEditor, transcriptView, videoLink, openFetchModal };
})();
