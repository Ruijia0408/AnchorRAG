'use strict';

const { picked, docParent, docName, docs, hideMenu, bindDrop, selectCourse } = (() => {
/* ==================== Documents Browser ==================== */
const picked = new Set();
const docParent = path => path.split('/').slice(0,-1).join('/');
const docName = path => path.split('/').pop();
let shown = [], lastPick = -1, pickScope = '';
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


// Commands for this view.

registerAction('history', async el => {
  return modal('最近归档', C().log.map(logRow).join('') || '暂无记录', '', true);
});

registerAction('undo', async el => {
  const { n } = el.dataset;
  const x = C().log.find(y => y.seq === Number(n));
  modal('撤销归档', `<p>${esc(x.dst)}</p><p>移回 ${esc(x.src)}</p><p class="sub gap">发生重名或原件变更时会停止。移回投递箱的文件将等待手动指定。</p>`, btn('close', '取消') + btn('undoNow', '确认撤销', '', 'green'));
  dlg.task = { undoNow: () => mutation('undo', { seq: x.seq }) };
  return;
});

registerAction('collection', async el => {
  const { k } = el.dataset;
  return selectCourse(k);
});

registerAction('cd', async el => {
  const { k } = el.dataset;
  return selectCourse(k || '');
});

registerAction('docView', async el => {
  const { k } = el.dataset;
  docView = k; docs(); return;
});

registerAction('new', async el => {
  modal('新建知识库', '<label for="name">一级实体文件夹名称</label><input id="name" maxlength="90" placeholder="例如 高等数学">', btn('close', '取消') + btn('create', '创建', 'plus', 'green')); $('#name').focus(); return;
});

registerAction('create', async el => {
  return mutation('create', { shelf: $('#name').value.trim() });
});

registerAction('sections', async el => {
  return modal(display(current) + ' · 章节目录', C().sections.filter(x => x.course === current).map(x => `<details class="summary"><summary>${esc(x.chapter)} · ${x.outline.count} 页 · ${x.links.length} 组候选衔接</summary>${x.outline.summary.map(y => `<p class="gap">${esc(y.heading)} <small>${esc(y.file.split('/').at(-1))} / ${y.page}</small></p>`).join('')}</details>`).join('') || '等待本地完成章节整理。', '', true);
});

registerAction('health', async el => {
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
});

registerAction('moveFileModal', async el => {
  const { k } = el.dataset;
  if(view==='docs'){
    dlg.close();
    const row=$$('.dmPick').find(b=>b.value===k)?.closest('.dmRow');
    if(row) return docMenu(row.querySelector('[data-do=docMenu]'),{path:k,dir:false});
    return operate('move',[k]);
  }
  return;
});

registerAction('deleteFileModal', async el => {
  const { k } = el.dataset;
  if(view==='docs') return operate('delete',[k]);
  return;
});

registerAction('editFile', async el => {
  const { id, h } = el.dataset;
  return fileEditor(files.get(id), h);
});

registerAction('docMenu', async el => {
  return docMenu(el,shown[Number(el.closest('.dmRow').dataset.index)]);
});

registerAction('docMore', async el => {
  return docMenu(el);
});

registerAction('dmMove', async el => {
  return operate('move');
});

registerAction('dmCopy', async el => {
  return operate('copy');
});

registerAction('dmDelete', async el => {
  return operate('delete');
});

registerAction('dmCancel', async el => {
  picked.clear(); return syncSelection();
});

registerAction('clearDocs', async el => {
  return clearDocs();
});

return { picked, docParent, docName, docs, hideMenu, bindDrop, selectCourse };
})();
