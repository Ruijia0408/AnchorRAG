'use strict';

const { setImage, thumbnails, startReading, readPage, rememberReading, fullPreview } = (() => {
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
let preloadTimer;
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

async function fullPreview(id, page = 1, extract = false) {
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


// Commands for this view.

registerAction('videoFrame', async el => {
  const { id, n } = el.dataset;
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
});

registerAction('transcript', async el => {
  const { v, id, n } = el.dataset;
  return transcriptView(Number(id), v === 'raw', Number(n));
});

registerAction('mediaList', async el => {
  const { id } = el.dataset;
  return modal('音视频 · ' + C().media.length, '<p class="sub">优先使用字幕，空缺时段本机转写。视频同时提取关键帧，原始记录可展开查看画面。</p>' + (C().media.filter((m, i) => !id || id === 'media' + i).map(m => {
       const vTrack = m.video?.[0];
       const aTrack = m.audio?.[0];
       const fields = [m.kind, fmtDur(Math.round(m.seconds || 0)), bytes(m.size), vTrack && `${vTrack.width} × ${vTrack.height}`, aTrack ? `${aTrack.codec_name} · ${aTrack.sample_rate} Hz` : '无音轨', m.subtitles?.length ? `内嵌字幕 ${m.subtitles.length} 轨` : '未检测到内嵌字幕', m.copies > 1 ? `相同内容 ${m.copies} 份` : ''];
       return `<section class="panel gap"><b style="overflow-wrap:anywhere">${esc(m.path)}</b><p class="sub">${esc(m.error || fields.filter(Boolean).join(' · '))}</p><p>${esc(speechState(m))} · ${esc(m.speech?.origin || '')} ${esc(m.speech?.detail || '')}</p>${m.visual ? `<p class="sub">画面${esc(frameState(m))} · ${m.visual.read} / ${m.visual.frames} 帧　${esc(m.visual.issue || '')}</p>` : ''}<div class="line gap">${(m.visual?.frames || (m.speech?.parts && !['failed', 'error', 'pending'].includes(m.state))) ? btn('transcript', m.visual ? '音画时间轴' : '查看转录', 'file-text', 'white', `data-id="${C().media.indexOf(m)}" data-n="0"`) : ''}${btn('moveFileModal', '移动 / 重命名', 'folder-input', 'white', `data-k="${esc(m.path)}"`)}${btn('deleteFileModal', '删除', 'trash', 'white', `data-k="${esc(m.path)}"`)}</div></section>`;
     }).join('') || '<p>从投递箱或指定课程导入音视频后，在这里查看。</p>'), '', true);
});

registerAction('pageBack pageNext', async el => {
  const { id, n } = el.dataset;
  return (view==='docs'?window.fullPreview:openDoc)(id,Number(n)||1);
});

registerAction('open', async el => {
  const { id, n } = el.dataset;
  if(view==='docs' && !n && el.closest('.dmRow')) return window.openDoc(id,0);
  return openDoc(id,Number(n)||1);
});

registerAction('extract', async el => {
  const { id, n } = el.dataset;
  return openDoc(id,Number(n)||1,true);
});

return { setImage, thumbnails, startReading, readPage, rememberReading, fullPreview };
})();
