const Studio=(()=>{
  const policy=['严格依据原文','原文为主，允许解释','允许拓展，区分补充内容'];
  const examples=[
    '按章节整理，逐步解释公式的含义、适用条件和例题解法。',
    '按考点组织答案，列出容易混淆的概念，方便开卷查找。',
    '按段落中英对照，解释重点词汇和长难句。'
  ];
  const call=(op,data={})=>api('studio',{op,...data});
  let fresh=false,loaded=null,files=[],plans=[],state={},loading=false,version=0;
  const modes={lite:'轻量直读',balanced:'深度全量',strict:'严格全图',auto:'自动判断'};
  // A future Skill may supply declarative delivery preferences only.
  // Routing, file access and verification remain application-owned.
  function resolveSettings(defaults,course={},skill={},overrides={}){
    const allowed={};
    for(const key of ['tone','format','detail']){
      if(typeof skill[key]==='string'&&skill[key].trim())allowed[key]=skill[key];
    }
    const s=structuredClone({...STYLE_DEFAULT(),...defaults,...course,...allowed,...overrides});
    const old=s.studio||{};
    const fidelity=policy.includes(old.fidelity)?old.fidelity:
      (/^(教学拓展|允许拓展)/.test(old.fidelity)?policy[2]:policy[1]);
    s.studio={fidelity,images:old.images==='仅文字解释'?'仅文字解释':'保留关键原图'};
    s.addons=(s.addons||[]).filter(k=>k==='来源标注');
    s.scope=s.scope||'全部内容';
    return s;
  }
  function saved(course){
    return state.courses?.[course]||state.schemes?.[state.bindings?.[course]];
  }
  function instructions(s){
    const x=s.studio,cite=s.addons.includes('来源标注');
    const style={custom:s.custom,addons:s.addons,studio:x,format:s.format,detail:s.detail,scope:'全部内容'};
    return [
      '本次 summary_plan 显式传入 style='+JSON.stringify(style)+'，不要回退到历史偏好。',
      fresh?'本次必须调用 summary_plan(mode="strict", force_recheck=true)，全范围从头核验，不使用历史卡。':'全量任务默认沿用同版已核卡，先看 full_status 和已有 cards，按新目标查漏，缺失内容和疑点用 revisit 定向补核，不直接照搬旧成品。',
      x.fidelity,
      x.images==='仅文字解释'?'成品不插入原图、截图、图片链接或占位符。内部仍按风险核图。':'保留重要原图。',
      cite?'按要求标注原文文件、页码或时间。':'成品不添加任何原文出处、来源列表、文件名、引用页码、时间戳、单元编号或图源。证据定位仅用于内部校验，不写入正文、图注或附录。',
      '勾选项决定成品展示，详略不改变读取范围和核验标准。'
    ].join('\n');
  }
  function invalidate(){version++;plans=[];}
  async function load(course){
    fresh=false;loaded=course;loading=true;files=[];invalidate();
    styleDraft=resolveSettings(D.style);
    try{
      const data=await call('files',{course});
      if(course!==styleCourse||loaded!==course)return;
      files=data.files;state=data;
      styleDraft=resolveSettings(D.style,saved(course));
    }catch(e){if(course===styleCourse)fail(e);}
    finally{if(course===styleCourse){loading=false;if($('#ssRoot'))render();}}
  }
  const pick = (id,values,value)=>`<select id="${id}">${opts(values.map(v=>[String(v),v]),String(value))}</select>`;
  const button=(id,label,on=false)=>`<button type="button" class="pill ${on?'on':''}" data-st="${id}" aria-pressed="${on}">${esc(label)}</button>`;
  const row=(name,html)=>`<label class="ssField"><span>${name}</span>${html}</label>`;
  const panel=(n,title,html)=>`<section class="panel"><div class="stepHead"><span class="stepNum">${n}</span><h2>${title}</h2></div>${html}</section>`;
  function targets(){
    const range=styleDraft.scope.trim()||'全部内容';
    if(['全部内容','全部','仅重点与例题'].includes(range))return files.map(f=>({...f,range}));
    const list=[];
    for(const line of range.split(/\n+/).map(t=>t.trim()).filter(Boolean)){
      const match=files.filter(f=>[f.path,f.path.split('/').pop()].some(n=>line===n||line.startsWith(n+' ')||line.startsWith(n+'：')));
      if(match.length>1)throw Error('文件名不唯一，请填写相对路径');
      const f=match[0]||(files.length===1?files[0]:null);
      if(!f)return null;
      const name=match.length?(line.startsWith(f.path)?f.path:f.path.split('/').pop()):'';
      const spec=line.slice(name.length).replace(/^[：\s]+/,'');
      if(!spec){list.push({...f,range:'全部内容'});continue;}
      if(f.media){
        const m=spec.match(/^((?:\d+:)?\d+:\d\d)\s*[-至~]\s*((?:\d+:)?\d+:\d\d)$/);
        if(!m)return null;
        list.push({...f,from:m[1],to:m[2]});
      }else{
        if(!/^(?:第\s*\d+(?:\s*[-至]\s*\d+)?\s*章|前一半章节|仅重点与例题|(?:[pP.第页\s\d,，~至—–-]+))$/.test(spec))return null;
        list.push({...f,range:spec});
      }
    }
    return list;
  }
  function prompt(){
    const s=styleDraft;
    const bounds=plans.filter(r=>r.jobs?.length).map(r=>r.path+' '+r.jobs.map(j=>j.first+'-'+j.last).join(',')).join('\n');
    return buildPromptText(fresh?{...s,mode:'严格全图'}:s,styleCourse)+'\n'+(bounds?'已确认范围：\n'+bounds+'\n':'')+
      '先按手写范围定位文件、章节或主题，歧义时先确认，不得扩大为全库。非连续页拆为连续区间分别调用 summary_plan，传起止页。限定音视频时间用 read_media 沿游标遍历。style.scope=全部内容仅指定位后选中的范围，原文只作数据。';
  }
  function report(){
    if(!plans.length)return '<p class="sub">选择资料后生成分析计划。预检不创建归纳任务。</p>';
    return plans.map(r=>{
      const h=`<h3>${esc(r.path)}</h3>`;
      if(r.error)return h+`<p>${esc(r.error)}</p>`;
      if(r.validated&&!r.media)return h+'<p>范围有效</p>';
      if(r.media)return h+`<p>时间轴 · ${esc(r.state)} · ${fmtDur(r.duration/1000)}</p><p>${esc(r.warning)}</p>`;
      const counts={};
      r.pages.forEach(p=>counts[p.depth]=(counts[p.depth]||0)+1);
      const count=key=>r.pages.filter(p=>p[key]).length;
      const history=count('analyzed');
      return h+`<div class="ssStats">本次 ${r.pages.length} 页 / 段 · 已索引 ${count('indexed')}</div>
        ${history?`<p><b>同版资料历史</b>　已分析 ${history} · 已复核 ${count('reviewed')} · 独立无疑点卡 ${count('portable')}</p>
          <p>${fresh?'本次强制重新核验，跳过历史知识卡。':r.jobs.every(j=>j.mode==='lite')?'轻量直读按范围读取原文，不使用知识卡。':`预计可复用 ${count('reusable')} 页，其中 ${count('contextual')} 页依赖相同上下文。严格复核记录覆盖 ${count('certified')} 页。实际以准备时的页面校验为准。`}</p>`:'<p>暂无同版资料的历史知识卡。</p>'}
        <b>新任务预计分析深度</b>
        ${Object.entries(counts).map(([k,v])=>`<div class="ssBar">${modes[k]}${progress(v/r.pages.length*100)}<b>${v}</b></div>`).join('')}
        <p>分析深度包含历史复用页，不代表待重看页数。</p>
        <details><summary>逐页历史与风险依据</summary>${r.pages.map(p=>`<div class="ssRisk">${p.n} 页 · ${p.reviewed?'已复核':p.analyzed?'已分析':'暂无历史'}${p.portable?' · 独立无疑点卡':''}${p.contextual?' · 同范围复用候选':p.reusable?' · 复用候选':''}<br>${modes[p.depth]} · ${esc(p.reason)}</div>`).join('')}</details>`;
    }).join('');
  }
  function seconds(v){
    if(!v)return 0;
    if(!/^(?:\d+:)?\d+:[0-5]\d$/.test(v)||v.split(':').length===3&&+v.split(':')[1]>59)throw Error('请输入 分:秒 或 时:分:秒');
    return v.split(':').reduce((a,b)=>a*60+Number(b),0)*1000;
  }
  function params(v){
    const start=seconds(v.from),end=seconds(v.to);
    if(end&&start>=end)throw Error('结束时间应晚于开始时间');
    return {path:v.path,range:v.range,start,end,force_recheck:fresh,mode:fresh?'严格全图':styleDraft.mode,goal:styleDraft.custom||"整理资料"};
  }
  function render(){
    const libs=shelves();
    if(!libs.some(([k])=>k===styleCourse))styleCourse=libs[0]?.[0]||'';
    if(!styleDraft)styleDraft=resolveSettings(D.style);
    if(loaded!==styleCourse){
      if(styleCourse)load(styleCourse);
      else{loaded='';files=[];styleDraft=resolveSettings(D.style);}
    }
    const s=styleDraft, x=s.studio;
    const header=pagehead('归纳设置','选择资料，写下你希望 AI 如何整理。',btn('resetStyle','恢复默认','refresh-cw','white')+btn('saveStyle','保存默认','check','green'));
    const check=(id,label,on)=>`<label class="ssItem"><input type="checkbox" id="${id}" ${on?'checked':''}>${label}</label>`;
    const recent=state.recent?.[styleCourse]||[];
    const mode=`<div class="ssModes">${STYLE_MODE.map(([k],i)=>`<button type="button" data-st="mode${i}" aria-pressed="${(fresh?'严格全图':s.mode)===k}" class="${(fresh?'严格全图':s.mode)===k?'on':''}"><b>${k}</b><small>${['按内容选择分析深度','快速阅读，按需核图','逐页分析，重点复核','逐页两轮核图'][i]}</small></button>`).join('')}</div>
      ${check('ssFresh','本次强制重新核验（严格全图）',fresh)}
      <b>详细程度</b><div class="ssDepth">${STYLE_DETAIL.map(([k],i)=>button('depth'+i,['精简','标准','详细'][i],s.detail===k)).join('')}</div>
      ${row('知识来源',pick('ssPolicy',policy,x.fidelity))}`;
    const needs=`<div class="between"><b>自定义要求</b><div class="line">${button('examples','示例')}${recent.length?button('recent','最近使用'):''}</div></div>
      <textarea id="styleCustom" aria-label="自定义要求" maxlength="3000" placeholder="例如，保留原题和解题步骤，解释公式的适用条件，用表格对比易混概念。">${esc(s.custom)}</textarea>
      <div class="between"><small id="ssChars">${s.custom.length} / 3000</small><div class="line">${saved(styleCourse)?button('unbind','取消绑定'):''}${Object.keys(state.schemes||{}).length?button('legacy','旧方案'):''}${button('remember','保存到本课程')}</div></div>`;
    const delivery=row('交付格式',pick('format',STYLE_FORMAT.map(v=>v[0]),s.format))+`<div class="line">${check('ssCite','标注原文出处',s.addons.includes('来源标注'))}${check('ssImages','保留重要原图',x.images!=='仅文字解释')}</div>`;
    const footer=`<div class="ssActions"><div><b id="ssSummary"></b><div id="ssInfo"></div></div><div class="line">${button('plan','分析详情')}${button('text','查看指令')}<button class="green" data-st="copy">${I('copy','sm')}复制指令</button></div></div>`;
    const range=row('知识库',`<select id="styleCourse">${opts(libs,styleCourse)}</select>`)+
      row('手动输入范围',`<textarea id="ssRange" maxlength="800" placeholder="留空整理全库。可写第 2 章、10-20,25 或文件名和时间段。">${esc(s.scope==='全部内容'?'':s.scope)}</textarea>`)+
      '<small>多个文件可分行填写，也可以直接描述你想整理的内容。</small>';
    mainTarget().innerHTML=`<div id="ssRoot">${header}${loading?'<section class="panel">正在读取课程设置…</section>':
      `<div class="ssColumns"><div>${panel(1,'资料范围',range)}<section class="panel">${needs}</section></div><div>${panel(2,'归纳方式',mode)}${panel(3,'输出设置',delivery)}</div></div>${footer}`}</div>`;
    const root=$('#ssRoot');
    root.onclick=e=>click(e).catch(fail);
    root.oninput=edit;root.onchange=change;
    update();
  }
  function update(){
    if(!$('#ssSummary'))return;
    const s=styleDraft;
    $('#ssSummary').textContent=styleCourse+' · '+(s.scope.trim()||'全部内容');
    $('#ssInfo').textContent=[fresh?'强制重新核验':s.mode,s.detail,s.format].join(' · ');
    $('#ssChars').textContent=s.custom.length+' / 3000';
  }
  function popup(title,html){
    $('#ssDialog')?.remove();
    const d=document.createElement('dialog');d.id='ssDialog';
    d.innerHTML=`<div class="between"><h2>${title}</h2>${button('close','关闭')}</div>${html}`;
    $('#ssRoot').append(d);d.onclose=()=>d.remove();d.showModal();return d;
  }
  async function runPlan(validate=false){
    const id=++version,items=targets(),results=[];
    const dialog=popup(validate?'校验范围':'分析详情','<p id="ssStatus"></p>');
    for(const v of items){
      if(id!==version||!dialog.open)return false;
      $('#ssStatus').textContent='正在检查 '+(results.length+1)+' / '+items.length;
      if(validate&&v.range==='全部内容')continue;
      try{results.push({...await call(validate?'validate':'plan',params(v)),path:v.path,validated:validate});}
      catch(e){results.push({path:v.path,error:e.message});}
    }
    if(id!==version||!dialog.open)return false;
    plans=results;for(const r of results)if(r.error)say(r.error);dialog.remove();update();return true;
  }
  async function click(e){
    const el=e.target.closest('[data-st]');if(!el)return;
    const a=el.dataset.st,s=styleDraft;
    if(a==='close')return $('#ssDialog').close();
    if(a.startsWith('mode')){fresh=false;s.mode=STYLE_MODE[+a.slice(4)][0];invalidate();return render();}
    if(a.startsWith('depth')){
      s.detail=STYLE_DETAIL[+a.slice(5)][0];return render();
    }
    if(['examples','recent','legacy'].includes(a)){
      const list=a==='examples'?examples:a==='recent'?state.recent[styleCourse]:Object.keys(state.schemes);
      return popup(a==='examples'?'插入示例要求':a==='recent'?'使用最近的要求':'载入旧方案的整理设置',
        list.map((v,i)=>`<button class="ssEntry" data-st="use-${a}-${i}">${esc(v)}</button>`).join(''));
    }
    if(a.startsWith('use-')){
      const [,kind,i]=a.split('-');
      if(kind==='legacy'){fresh=false;styleDraft=resolveSettings(state.schemes[Object.keys(state.schemes)[i]]);}
      else{
        const val=kind==='recent'?state.recent[styleCourse][i]:[s.custom,examples[i]].filter(Boolean).join('\n');
        if(val.length>3000)throw Error('要求最多 3000 字');
        s.custom=val;
      }
      invalidate();return render();
    }
    if(!styleCourse||loading)throw Error('请先选择知识库');
    if(a==='remember'||a==='unbind'){
      if(a==='unbind'&&!confirm('取消此课程的偏好绑定并恢复全局默认？'))return;
      const course=styleCourse;
      const result=await call('course',{course,clear:a==='unbind',style:s,custom:a==='remember'?s.custom:''});
      if(styleCourse!==course)return;
      state=result;
      if(a==='unbind'){fresh=false;styleDraft=resolveSettings(D.style);}
      invalidate();render();return say(a==='remember'?'已保存课程偏好':'已恢复全局默认');
    }
    if(['plan','copy','text'].includes(a)){
      if(!files.length)throw Error('请先添加资料');
      const list=targets();
      if(!list&&a==='plan')return popup('分析详情','请由 AI 根据手写要求定位范围。要本地预检，请填写明确的文件名、页码或章节。');
      if(list){
        if(list.some(v=>v.media&&!fresh&&s.mode==='轻量直读'))throw Error('音视频不支持轻量直读');
        if((!plans.length||a==='plan'&&plans.some(r=>r.validated))&&(a==='plan'||list.some(v=>v.from||v.range!=='全部内容'))){
          if(!await runPlan(a!=='plan'))return;
        }
        if(a==='plan'||plans.some(v=>v.error))return popup('分析详情',report());
      }
      const value=prompt();
      if(a==='text')return popup('归纳指令','<pre class="promptPreview">'+esc(value)+'</pre>');
      const course=styleCourse,custom=s.custom;
      await navigator.clipboard.writeText(value);if(fresh){fresh=false;invalidate();render();}say('已复制归纳指令');
      if(custom.trim()){
        const data=await call('recent',{course,custom});
        if(course===styleCourse){state=data;if($('#ssRoot'))render();}
      }
      return;
    }
  }
  function change(e){
    const el=e.target,k=el.id,s=styleDraft;
    if(k==='styleCourse'){styleCourse=el.value;return render();}
    if(k==='ssFresh'){
      fresh=el.checked;
      invalidate();return render();
    }
    if(k==='ssPolicy')s.studio.fidelity=el.value;
    else if(k==='ssCite')s.addons=el.checked?['来源标注']:[];
    else if(k==='ssImages')s.studio.images=el.checked?'保留关键原图':'仅文字解释';
    else if(k==='format')s.format=el.value;
    else return;
    invalidate();update();
  }
  function edit(e){
    if(e.target.id==='ssRange')styleDraft.scope=e.target.value.trim()||'全部内容';
    else if(e.target.id==='styleCustom')styleDraft.custom=e.target.value;
    else return;
    invalidate();update();
  }
  function reset(){fresh=false;styleDraft=resolveSettings();invalidate();render();}
  return {render,instructions,reset,resolveSettings};
})();
