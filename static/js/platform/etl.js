// Keep ETL data in this visit only. Never auto-submit a start, stop or downstream import.
function etlPage(){
  return heading(names.etl)+
    '<div class="studio" id="etl"><div class="helper" role="status">正在读取工作流…</div></div>';
}

function etlTrigger(r){
  if(r.parent)return '快照派生';
  if(r.trigger==='backfill')return '确认补数';
  return r.native?(r.trigger==='schedule'?'海豚定时':'海豚手动'):'工作台发起';
}

function etlBadge(run){
  const [label,tone]=({
    conflict:['日期冲突','interrupted'],unknown:['待核对','interrupted'],pending:['已提交','queued'],running:['运行中','running'],
    paused:['已暂停',''],stopping:['停止中','queued'],cancelled:['已停止',''],
    failed:['运行失败','failed'],discarded:['结果已丢弃','interrupted'],invalid:['校验未通过','failed'],ready:['快照可用','completed']
  })[run.state]||['待核对',''];
  return `<span class="badge ${tone}">${label}</span>`;
}

function etlHasDataset(run){
  return !!run?.dataset_id&&state.training?.datasets.some(d=>d.id===run.dataset_id&&!d.owner&&d.sha256===run.sha256);
}

function etlDetail(r,training,studio,attached){
  const metric=(label,text)=>`<div><dt>${label}</dt><dd>${esc(text)}</dd></div>`;
  const ready=r.state==='ready',retry=attached&&!r.native&&['failed','cancelled','discarded'].includes(r.state);
  const active=['pending','running','paused','stopping','unknown','invalid'].includes(r.state);
  const rows=r.rows,cols=r.columns?.length;
  const chips=items=>items.map(c=>`<code>${esc(c)}</code>`).join('');
  const instance=r.instance?'#'+r.instance:'待核对';
  const blocked=rows>5000||cols>40||r.size>4*1024**2;
  const slice=r.parts?`<div class="etl-actions"><button class="btn primary" id="etl-slice">派生小表</button></div>
      <p>共 ${fmt(r.parts.length)} 个分片。请先选取行和列，再用于训练或出题。</p>
      <details class="etl-more-columns"><summary>分片清单</summary><dl>${r.parts.map(p=>metric(esc(p.name),fmt(p.rows)+' 行 · '+p.sha256)).join('')}</dl></details>`:'';
  const save=etlHasDataset(r)?`<a id="etl-workbench" class="btn primary" href="#workbench?dataset=${esc(r.dataset_id)}">进入表格处理 ${icon('right')}</a>`:
    `<button id="etl-training" class="btn primary" ${training?'':'disabled'}>保存为训练集</button>`;
  const draft=r.scenario_id?'<button id="etl-draft" class="btn">打开题集草稿</button>':
    `<button id="etl-scenario" class="btn" ${blocked?'disabled':''}>创建题集草稿</button>`;
  return `<div class="studio-section-head"><h2 translate="no">${esc(r.name)}</h2>${etlBadge(r)}</div>
    <p class="etl-origin">${etlTrigger(r)} · 第 ${r.attempt} 次${attached?'':' · 历史绑定'}</p>
    <dl class="etl-facts">
      ${metric('业务日期',r.date)}${metric('流程版本','v'+r.version)}
      ${studio?`<div><dt>海豚实例</dt><dd><button class="text-btn" id="etl-view-instance" title="查看工作流实例"
        aria-label="查看工作流实例">${esc(instance)} ${icon('right')}</button></dd></div>`:metric('海豚实例',instance)}
      ${metric('最近核对',r.checked_at?date(r.checked_at):'等待同步')}
    </dl>
    ${ready?`<div class="etl-snapshot"><div><b>${fmt(rows)}</b> 行 <i></i><b>${fmt(cols)}</b> 列</div>
      <button class="text-btn" id="etl-preview">预览前 5 行 ${icon('right')}</button></div>
      <div class="etl-columns">${chips(r.columns.slice(0,6))}</div>
      ${cols>6?`<details class="etl-more-columns"><summary>其余字段</summary>
        <div class="etl-columns">${chips(r.columns.slice(6))}</div></details>`:''}
      ${slice||`<div class="etl-actions">${save}${draft}</div>
      ${training?'':'<p>启用训练服务后可保存训练集。题集草稿可独立使用。</p>'}
      ${blocked?'<p>题集草稿最多支持 5,000 行、40 列和 4 MiB，请先在来源流程精简数据。</p>':''}`}`:
      `<p class="etl-message" role="status">${esc(r.message)}</p>
       ${r.conflict?`<button class="text-btn" id="etl-conflict">查看已有批次</button>`:''}
       ${r.check_error?`<p class="inline-error">${esc(r.check_error)}</p>`:''}
       ${r.suspended?'<p>后台核对已暂停。请核对实例、权限和结果后手动同步。</p>':''}
       <div class="etl-actions">
         ${active?`<button class="btn" id="etl-sync">${icon('react')}${r.state==='invalid'?'重新校验':'同步进度'}</button>`:''}
         ${!r.native&&['running','paused'].includes(r.state)?'<button class="btn studio-danger" id="etl-cancel">停止任务</button>':''}
         ${retry?'<button class="btn" id="etl-retry">重新运行</button>':''}
       </div>
       ${r.state==='unknown'&&!r.instance?`<div class="etl-recover"><label class="field">指定海豚实例编号
         <input type="text" inputmode="numeric" id="etl-instance" maxlength="10" placeholder="仅核对原批次"></label>
         <button id="etl-match" class="btn">核对实例</button></div>`:''}`}
    <details class="etl-receipt"><summary>批次详情${ready?'与指纹':''}</summary>
      <dl>${metric('批次编号',r.id)}${metric('海豚项目',r.project||'—')}${metric('海豚流程',r.code)}
        ${metric(r.native?'接收授权人':'发起人',r.actor)}
        ${metric('海豚状态',r.remote_state||'待同步')}
        ${metric('SeaTunnel 节点',r.task+' · v'+r.task_version)}
        ${(r.receipts||[]).map(n=>metric(esc(n.name),'v'+n.version+' · 实例 #'+n.instance)).join('')}
        ${r.task_instance?metric('任务实例','#'+r.task_instance):''}
        ${metric('提交时间',date(r.created_at)+' · 第 '+r.attempt+' 次')}
        ${r.parent?metric('来源批次',r.parent)+metric('起始行',r.first):''}
        ${ready?metric(r.parts?'清单 SHA-256':r.parent?'来源快照 SHA-256':'原文件 SHA-256',r.source_sha256)+metric('快照 SHA-256',r.sha256):''}
      </dl>
    </details>`;
}

function etlConfirm(title,text,button,submit){
  modal(title,`<form id="modal-form" class="studio-form"><p>${esc(text)}</p>${formActions(button)}</form>`);
  bindForm(submit);
}

function etlBatches(day){
  return `<div id="etl-batches" class="studio">
    <div class="inline-error" id="etl-error" role="alert"></div>
    <section id="etl-create" class="studio-section etl-start" hidden>
      <div class="studio-section-head"><h2>新建批次</h2>
        <button class="text-btn" id="etl-back">返回记录</button></div>
      <div class="etl-controls">
        <label class="field">已绑定的工作流<select id="etl-flow"></select></label>
        <label class="field"><span id="etl-first-label">业务日期</span><input type="date" id="etl-date" required value="${day}"></label>
        <label class="field" id="etl-range" hidden>结束日期<input type="date" required id="etl-last" value="${day}"></label>
        <button class="btn" id="etl-check">${icon('activity')}检测连接</button>
      </div>
      <div class="etl-contract-info">
        <b>输出规则</b><span id="etl-rules"></span>
        <span id="etl-connection" role="status"></span>
      </div>
      <div class="etl-submit"><p id="etl-hint">同一版本和业务日期已有批次时，将打开原记录。</p>
        <button id="etl-start" class="btn primary">${icon('run')}运行批次</button></div>
    </section>
    <div id="etl-records" class="studio">
      <div class="etl-toolbar">
        <h2>批次记录</h2>
        <button class="btn" id="etl-bind">${icon('link')}绑定工作流</button>
        <button class="btn primary" id="etl-new">${icon('plus')}新建批次</button>
      </div>
      <div class="etl-filterbar">
        <label class="field">工作流<select id="etl-filter" aria-label="按工作流筛选"></select></label>
        <label class="field">业务日期<input id="etl-query-day" type="date" min="0001-01-01" max="9999-12-31"></label>
        <label class="field">批次状态<select id="etl-query-group">
          <option value="">全部状态</option><option value="active">执行中</option>
          <option value="attention">需处理</option><option value="ready">快照可用</option>
          <option value="closed">已停止或丢弃</option>
        </select></label>
        <div class="etl-filter-actions">
          <button class="text-btn" id="etl-all" hidden>全部工作流</button>
          <button class="text-btn" id="etl-clear" hidden>清除筛选</button>
          <button class="text-btn" id="etl-reload">${icon('react')}刷新记录</button>
          <button class="text-btn" id="etl-latest" hidden>查看新批次</button>
        </div>
      </div>
      <p id="etl-live" hidden></p>
      <div class="studio-section" id="etl-empty" hidden></div>
      <div class="etl-history" id="etl-history" hidden>
        <section class="studio-section etl-index">
          <div id="etl-list" aria-label="批次记录"></div>
          <div id="etl-pages" class="etl-actions" hidden>
            <button id="etl-prev" class="btn">上一页</button>
            <span id="etl-page"></span>
            <button id="etl-next" class="btn">下一页</button>
          </div>
        </section>
        <button type="button" class="text-btn" id="etl-to-list">${icon('right')}返回批次列表</button>
        <section class="studio-section" id="etl-detail" tabindex="-1" aria-label="所选批次"></section>
      </div>
      <details id="etl-manage" hidden>
        <summary>管理绑定</summary>
        <div class="etl-actions">
          <select id="etl-managed" aria-label="选择要停用的绑定"></select>
          <button class="btn studio-danger" id="etl-unbind">停用当前绑定</button>
        </div>
        <p>停用后不能提交新批次，历史记录仍可查看。</p>
      </details>
    </div>
  </div>`;
}

function syncEtl(){
  const root=$('#etl');
  if(!root)return;
  if(root.dispose){root.updateTraining();return;}
  const el=id=>root.querySelector('#etl-'+id);
  let current=null,config=null,scope=null,timer,busy=false,disposed=false,revision=0;
  let failedRead=null;
  let search={day:'',group:''},listTop=0;
  const filtered=()=>!!(search.day||search.group);
  const alive=()=>!disposed&&root.isConnected&&route.page==='etl'&&!locking;
  root.dispose=()=>{disposed=true;clearTimeout(timer);root.disposeStudio?.();};
  root.updateTraining=()=>{
    if(current?.dataset_id&&!!el('workbench')!==etlHasDataset(current))show(current);
  };
  const today=()=>{
    const now=new Date();
    return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,10);
  };
  const workflow=id=>config.workflows.find(f=>f.id===id);
  const flow=()=>workflow(el('flow').value);
  function describe(){
    const f=flow(),connection=el('connection');
    connection.textContent='';
    delete connection.dataset.ok;
    const planned=config.calendars?.includes(f?.id);
    el('range').hidden=!planned;
    el('first-label').textContent=planned?'开始日期':'业务日期';
    el('start').innerHTML=planned?'预览补数':icon('run')+'运行批次';
    el('hint').textContent=planned?'海豚负责定时。一次最多检查 31 天，确认后仅发起缺失分区。':'同一版本和业务日期已有批次时，将打开原记录。';
    el('start').disabled=el('check').disabled=!f;
    if(!f){el('rules').textContent='请先绑定一个已上线的海豚工作流。';return;}
    const rows=f.min_rows===f.max_rows?fmt(f.min_rows):fmt(f.min_rows)+'–'+fmt(f.max_rows);
    const output=f.definition?.nodes.at(-1);
    el('rules').textContent=`v${f.version} · ${f.format==='parts-v1'?'分片交付':'CSV'} · ${rows} 行 · ${f.columns.length} 列${f.key?' · 主键 '+f.key:''}`+
      (output?' · 输出 '+output.name+' v'+output.version:'')+(f.native?' · 已启用原生接收':'');
  }
  function edit(id){
    el('records').hidden=true;
    el('create').hidden=false;
    el('flow').value=id;
    el('date').value=el('last').value=today();
    describe();
    el('flow').focus();
  }
  function openNew(id,version){
    if(!alive()||busy)return;
    if(!el('create').hidden){
      if(el('flow').value!==id)message('已保留正在填写的批次。请先返回记录，再选择其他工作流。');
      el('flow').focus();
      return;
    }
    if(workflow(id)?.version!==version){
      message('绑定已变化，请刷新后重新选择');
      return;
    }
    edit(id);
  }
  function records(){
    el('create').hidden=true;
    el('records').hidden=false;
  }
  function showPane(detail){
    el('history').dataset.pane=detail?'detail':'list';
    if(!matchMedia('(max-width:760px)').matches)return;
    if(detail){
      el('detail').focus({preventScroll:true});
      el('to-list').scrollIntoView({block:'start'});
    }else{
      const list=el('list');
      list.scrollTop=listTop;
      const target=list.querySelector('[aria-pressed=true]')||list.querySelector('button')||el('filter');
      target.focus({preventScroll:true});
      target.scrollIntoView({block:'nearest'});
    }
  }
  function schedule(){
    clearTimeout(timer);
    if(!alive()||!config?.enabled)return;
    const active=!current?.suspended&&['unknown','pending','running','paused','stopping','invalid'].includes(current?.state);
    if(!active&&!config.workflows.some(f=>f.native))return;
    timer=setTimeout(()=>{
      if(document.hidden||$('#dialog').open||busy||document.activeElement?.id==='etl-instance'||el('batches').hidden||!el('create').hidden){
        schedule();return;
      }
      if(active)readCurrent();
      else load(config.offset,current?.id,true);
    },active?1400:8000);
  }
  function show(run){
    const active=document.activeElement,prior=active?.id;
    const panel=el('detail'),same=run&&current?.id===run.id;
    const expanded=same?[...panel.querySelectorAll('details[open]')].map(d=>d.className):[];
    const input=same&&el('instance');
    const range=input&&[input.selectionStart,input.selectionEnd];
    current=run;
    const list=el('list'),scrolled=list.scrollTop;
    list.innerHTML=config.runs.map(item=>`<button type="button" class="etl-item" data-run="${esc(item.id)}"
        aria-pressed="${item.id===run?.id}"><span><b>${esc(item.date)}</b>${etlBadge(item)}</span>
        <small translate="no">${esc(item.name)} · v${item.version}</small>
        <small>${etlTrigger(item)} · ${item.instance?'#'+esc(item.instance):'待核对'}</small></button>`).join('');
    list.scrollTop=scrolled;
    el('history').hidden=!run;
    el('empty').hidden=!!run;
    el('prev').disabled=config.offset===0;
    el('next').disabled=!config.more;
    el('page').textContent='第 '+(config.offset/20+1)+' 页';
    el('pages').hidden=!config.offset&&!config.more;
    if(run){
      const outside=!config.runs.some(r=>r.id===run.id);
      panel.dataset.state=run.state;
      const moved=search.group&&!outside&&({
        active:!['pending','running','stopping'].includes(run.state),
        attention:!['unknown','paused','invalid','failed','conflict'].includes(run.state),
        ready:run.state!=='ready',closed:!['cancelled','discarded'].includes(run.state)
      })[search.group];
      const hint=outside?(filtered()?'关联批次，不在当前结果中':'当前所选不在本页'):
        moved?'该批次状态已变化，刷新列表可更新结果':'';
      panel.innerHTML=(hint?`<p class="helper" role="status">${hint}</p>`:'')+
        etlDetail(run,config.training,!!config.studio,!run.historical&&workflow(run.workflow)?.version===run.version);
      if(input&&el('instance')){
        el('instance').value=input.value;
        el('instance').setSelectionRange(...range);
      }
      for(const d of panel.querySelectorAll('details'))d.open=expanded.includes(d.className);
    }else{
      panel.replaceChildren();
      delete panel.dataset.state;
      const f=scope&&workflow(scope.id),none=!config.workflows.length;
      el('empty').innerHTML=filtered()?studioBlank('没有符合筛选条件的批次','调整业务日期或状态，或清除筛选查看全部记录。','','history'):
        studioBlank(none?'还没有绑定工作流':(f?'「'+esc(f.name)+'」暂无批次':'还没有批次'),
        none?(config.editable?'绑定已上线的工作流，核对输出节点和字段规则。':'请联系部署人员配置工作流。'):
        f?.native?'正在等待海豚手动或定时运行的结果，无需重复提交。':'新建批次后，在这里查看执行进度和可用快照。','','history');
    }
    if(active&&!active.isConnected){
      const focus=active.dataset?.run?list.querySelector('[aria-pressed=true]'):prior?document.getElementById(prior):null;
      (focus||panel).focus({preventScroll:true});
    }
    schedule();
  }
  function message(text){
    const error=el('error');
    if(error)error.textContent=text;
    else if(text)toast(text);
  }
  function install(){
    root.disposeStudio?.();
    if(!config.enabled){
      root.innerHTML=studioSection('接入海豚与 SeaTunnel',`<p>${esc(config.message)}。</p>
        <ol class="etl-steps"><li>在海豚发布工作流，指定 SeaTunnel 输出节点。</li>
        <li>由部署人员配置服务端令牌、流程版本与只读结果目录，重启工作台。</li>
        <li>在「新建批次」中选择工作流和业务日期，确认后运行。</li></ol>
        <p>部署说明见仓库 <code>docs/etl.md</code>。也可以直接上传 CSV 或 Excel 文件。</p>
        ${studioLink('workbench',names.workbench,'right','btn')}`);
      return;
    }
    root.innerHTML=etlBatches(today());
    if(config.studio)etlStudio(root,config.studio,id=>{clearSearch();return openRecords(id);},openNew);
    el('flow').onchange=describe;
    el('filter').onchange=el('query-day').onchange=el('query-group').onchange=()=>{
      if(busy||!el('query-day').reportValidity()){
        el('filter').value=scope?.id||'';
        el('query-group').value=search.group;
        return;
      }
      search={day:el('query-day').value,group:el('query-group').value};
      openRecords(el('filter').value);
    };
  }
  function clearSearch(){
    search={day:'',group:''};
    el('query-day').value=el('query-group').value='';
    failedRead=null;
  }
  function updateControls(draftId){
    const {workflows,editable}=config;
    const custom=workflows.filter(f=>f.definition);
    const options=items=>items.map(f=>`<option value="${esc(f.id)}">${esc(f.name)} · v${f.version}</option>`).join('');
    el('filter').innerHTML='<option value="">全部工作流</option>'+options(workflows);
    el('flow').innerHTML=options(workflows);
    if(draftId!==undefined)el('flow').value=draftId;
    el('managed').innerHTML=options(custom);
    el('manage').hidden=!editable||!custom.length;
    el('bind').hidden=!editable;
    el('new').disabled=!workflows.length;
    el('filter').disabled=!workflows.length;
    root.bindWorkflow=editable?bind:null;
    root.dataset.editable=String(!!editable);
    describe();
  }
  function updateScope(){
    const id=scope?.id||'';
    el('filter').value=id;
    el('all').hidden=!id;
    el('clear').hidden=!filtered();
    if(workflow(id)?.definition)el('managed').value=id;
    const native=scope?workflow(id)?.native:config.workflows.some(f=>f.native);
    el('live').hidden=!native;
    el('live').textContent=scope?'该流程已启用原生接收。海豚手动或定时运行后，后台会自动核对结果。':
      '已启用原生接收的工作流会在后台核对新实例，关闭页面不影响接收。';
    el('latest').hidden=!native;
    el('latest').textContent='查看最新批次';
  }
  function resetSelection(){
    current=null;
    failedRead=null;
    listTop=0;
    el('history').dataset.pane='list';
    el('list').replaceChildren();
    el('detail').replaceChildren();
    el('history').hidden=el('empty').hidden=true;
    clearTimeout(timer);
  }
  function openRecords(id){
    if(!alive()||busy)return;
    const f=workflow(id);
    scope=f?{id:f.id,version:f.version}:null;
    records();
    resetSelection();
    updateScope();
    if(id&&!f){
      revision++;
      failedRead={offset:0};
      message('绑定已变化，请刷新后重新选择');
      return;
    }
    return load(0);
  }
  const read=id=>api('/api/etl',{action:'read',id});
  async function readCurrent(){
    const seq=revision,id=current.id;
    try{
      const run=await read(id);
      if(!alive()||seq!==revision||id!==current?.id)return;
      config.runs=config.runs.map(r=>r.id===id?run:r);
      show(run);
    }catch(error){
      if(alive()&&seq===revision){message(error.message);schedule();}
    }
  }
  async function load(offset=0,selected='',background=false,linked=false){
    const seq=++revision,params=new URLSearchParams({offset:String(offset)});
    if(scope){params.set('workflow',scope.id);params.set('version',scope.version);}
    for(const [key,value] of Object.entries(search))if(value)params.set(key,value);
    clearTimeout(timer);
    try{
      const data=await api('/api/etl?'+params);
      if(!alive()||seq!==revision)return false;
      const first=!config||config.enabled!==data.enabled||JSON.stringify(config.studio)!==JSON.stringify(data.studio);
      const bindings=items=>JSON.stringify(items,(key,value)=>key==='latest'?undefined:value);
      const changed=first||bindings(config.calendars)!==bindings(data.calendars)||config.editable!==data.editable||bindings(config.workflows)!==bindings(data.workflows);
      if(background&&selected&&!changed){
        const newest=data.runs[0]?.id;
        if(newest&&newest!==config.runs[0]?.id){
          el('latest').hidden=false;
          el('latest').textContent='有新批次，点击查看';
        }
        root.updateStudio?.(data.workflows);
        schedule();
        return true;
      }
      const replaced=scope&&changed&&bindings(workflow(scope.id))!==bindings(data.workflows?.find(f=>f.id===scope.id));
      if(replaced)selected='';
      let run=data.runs?.find(r=>r.id===selected);
      if(data.enabled&&offset>0&&!data.runs.length&&!linked)return load(0);
      if(data.enabled&&selected&&!run&&(linked||!filtered()))run=await read(selected);
      if(!alive()||seq!==revision)return false;
      // A list read can finish after the user has started filling a batch.
      const editing=!first&&changed&&data.enabled&&!el('create').hidden;
      const draft=editing&&flow();
      const validDraft=draft&&bindings(draft)===bindings(data.workflows.find(f=>f.id===draft.id));
      config=data;
      failedRead=null;
      if(first)install();
      if(!data.enabled)return false;
      el('reload').innerHTML=icon('react')+'刷新记录';
      if(changed)updateControls(editing?(validDraft?draft.id:''):undefined);
      updateScope();
      root.updateStudio?.(data.workflows);
      message(replaced||(editing&&!validDraft)?'绑定已变化，请重新核对工作流和批次。':'');
      if(!selected||!run)resetSelection();
      show(run||data.runs[0]);
      return true;
    }catch(error){
      if(!alive()||seq!==revision)return false;
      failedRead={offset,selected,linked};
      if(!config)root.innerHTML=`<div class="note error" role="alert">${esc(error.message)} <button id="etl-reload" class="text-btn">重新读取</button></div>`;
      else{
        message(error.message+(scope?'。可返回全部记录重新选择工作流。':''));
        el('reload').textContent='重新读取';
      }
      return false;
    }
  }
  function setBusy(value){
    busy=value;
    root.setAttribute('aria-busy',String(value));
    el('filter').disabled=busy||!config.workflows.length;
    el('query-day').disabled=el('query-group').disabled=busy;
    if(value){clearTimeout(timer);revision++;}
    else schedule();
  }
  async function bind(code){
    if(!alive()||busy||!config.editable)return;
    try{
      await etlBinding(async result=>{
        if(!alive())return;
        scope=null;
        clearSearch();
        resetSelection();
        if(await load()){
          root.showBatches?.();
          if(workflow(result.workflow)){
            el('managed').value=result.workflow;
            edit(result.workflow);
          }
        }
      },alive,code);
    }catch(error){if(alive()){root.showBatches?.();message(error.message);}}
  }
  async function gaps(f,base){
    if(!el('last').reportValidity())return;
    const range={...base,first:el('date').value,last:el('last').value};
    let plan;
    setBusy(true);
    try{plan=await api('/api/etl',{action:'gaps',...range});}
    finally{if(alive())setBusy(false);}
    if(!alive()||flow()?.id!==f.id||el('create').hidden)return;
    const states={missing:'待补，等待并发名额',waiting:'等待上游交付',conflict:'已有批次或版本冲突',ready:'已交付',expired:'已超出窗口',early:'尚未到期'};
    const checks={unavailable:'连接中断',verified:'已核对',changed:'定义变化'};
    const rows=plan.days.map(d=>`<tr><td>${esc(d.date)}</td><td>${plan.selected.includes(d.date)?'<b>本次补数</b>':states[d.state]}</td></tr>`).join('');
    const history=plan.checks.map(c=>`<p>${esc(c.created)} · ${esc(c.day)} · 第 ${c.attempt} 次 · ${checks[c.result]}</p>`).join('');
    modal('预览补数',`<form id="modal-form" class="studio-form">
      <p>${esc(f.name)} · v${f.version} · ${esc(plan.zone)} 每天 ${esc(plan.due)} 后查漏</p>
      <p>可补日期 ${esc(plan.start)} 至 ${esc(plan.end)} · 已占用 ${plan.active} / ${plan.parallel}</p>
      <p>同日上游交付要求 · ${esc(plan.upstream.join('、')||'无')}</p>
      <div class="table-wrap" tabindex="0"><table><thead><tr><th>业务日期</th><th>处理方式</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${history?'<details><summary>最近的定义检查</summary>'+history+'</details>':''}
      ${plan.selected.length?formActions('确认补数 '+plan.selected.length+' 天'):'<p>当前没有可补的缺失分区。</p><button type="button" class="btn" data-action="close">关闭</button>'}</form>`);
    if(!plan.selected.length)return;
    let submitted=false;
    bindForm(async()=>{
      if(!alive()||submitted)throw Error('请返回批次记录核对，再重新预览。');
      submitted=true;
      try{
        await api('/api/etl',{...range,action:'backfill',proof:plan.proof,confirmed:true});
        if(alive()){clearSearch();await openRecords(f.id);}
      }catch(error){
        throw Error(error.message+' 请核对原批次，再重新预览。');
      }
    });
  }
  async function request(body,confirmed=false){
    if(busy)throw Error('上次操作尚未完成，请稍候');
    const attempted=body.action==='start'?body:body.action==='retry'?current:null;
    setBusy(true);
    message('');
    try{
      const result=await api('/api/etl',body);
      if(!alive())return;
      if(body.action==='check'){
        const status=el('connection');
        status.textContent='已核对流程和节点';
        status.dataset.ok='true';
        return;
      }
      if(body.action==='preview'){
        const row=(cells,tag)=>`<tr>${cells.map(c=>`<${tag}>${esc(c)}</${tag}>`).join('')}</tr>`;
        modal('快照预览',`<p class="helper">仅显示前 5 行，按原列顺序排列。</p>
          <div class="table-wrap etl-sample" tabindex="0"><table><thead>${row(result.columns,'th')}</thead>
          <tbody>${result.sample.map(r=>row(r,'td')).join('')}</tbody></table></div>`);
        return;
      }
      if(['start','retry'].includes(body.action)){
        const f=workflow(result.workflow);
        scope=f&&f.version===result.version?{id:f.id,version:f.version}:null;
        records();
        clearSearch();
        resetSelection();
        updateScope();
        if(await load(0,result.id))showPane(true);
      }else{
        config.runs=config.runs.map(r=>r.id===result.id?result:r);
        show(result);
      }
    }catch(error){
      if(!alive())return;
      if(error.unknown&&confirmed){
        records();
        if(attempted){
          // Close the confirmation and look up the original intent without replaying it.
          scope={id:attempted.workflow,version:attempted.version};
          clearSearch();
          el('query-day').value=search.day=attempted.date;
          resetSelection();
          updateScope();
          await load(0);
          if(alive())message(error.message);
          return;
        }
        await load(config.offset,current?.id);
      }
      message(error.message);
      if(confirmed)throw error;
    }finally{
      if(alive())setBusy(false);
    }
  }
  root.addEventListener('click',async event=>{
    const button=event.target.closest('button');
    if(!button||!alive()||busy)return;
    const id=button.id;
    try{
      if(['etl-all','etl-latest','etl-reload','etl-prev','etl-next'].includes(id)&&
          el('query-day')&&!el('query-day').reportValidity())return;
      if(id==='etl-all')return openRecords('');
      if(id==='etl-clear'){clearSearch();return openRecords('');}
      if(id==='etl-to-list')return showPane(false);
      if(id==='etl-new')return edit(scope?.id||config.workflows[0].id);
      if(id==='etl-back'){records();message('');el('new').focus();return;}
      if(id==='etl-latest')return load(0);
      if(id==='etl-reload')return failedRead?load(failedRead.offset,failedRead.selected,false,failedRead.linked):load(config?.offset||0,current?.id);
      if(id==='etl-prev'||id==='etl-next'){
        button.disabled=true;
        try{await load(config.offset+(id==='etl-next'?20:-20));}
        finally{if(button.isConnected)button.disabled=id==='etl-prev'?!config.offset:!config.more;}
        return;
      }
      if(button.dataset.run){
        listTop=el('list').scrollTop;
        revision++;
        failedRead=null;
        el('reload').innerHTML=icon('react')+'刷新记录';
        message('');
        show(config.runs.find(r=>r.id===button.dataset.run));
        showPane(true);
        return;
      }
      if(id==='etl-bind')return bind();
      if(id==='etl-unbind'){
        const f=workflow(el('managed').value);
        etlConfirm('停用绑定',`停用「${f.name}」后不能提交新批次，历史记录仍保留。`,'确认停用',async()=>{
          await api('/api/etl',{action:'unbind',workflow:f.id});
          if(!alive())return;
          el('manage').open=false;
          await openRecords('');
        });
        return;
      }
      if(id==='etl-check'||id==='etl-start'){
        const f=flow(),base={workflow:f.id,version:f.version};
        if(id==='etl-check'){
          const control=el('flow');
          control.disabled=button.disabled=true;
          el('connection').textContent='正在检测…';
          delete el('connection').dataset.ok;
          try{await request({action:'check',...base});}
          finally{
            control.disabled=button.disabled=false;
            if(alive()&&!el('connection').dataset.ok)el('connection').textContent='';
          }
          return;
        }
        if(!el('date').reportValidity())return;
        if(config.calendars?.includes(f.id))return await gaps(f,base);
        const selected=el('date').value;
        etlConfirm('确认运行批次',`海豚将执行「${f.name}」v${f.version}，业务日期为 ${selected}。同版本、同日期已有批次时会打开原记录。`,
          '确认运行',()=>request({action:'start',...base,date:selected},true));
        return;
      }
      const run=current;
      if(!run)return;
      if(id==='etl-view-instance')return root.openInstance(run);
      if(id==='etl-conflict')return load(config.offset,run.conflict,false,true);
      if(id==='etl-sync')return await request({action:'refresh',id:run.id});
      if(id==='etl-match'){
        const number=el('instance').value.trim();
        if(!/^[1-9]\d{0,9}$/.test(number))throw Error('请填写有效的海豚实例编号');
        return await request({action:'refresh',id:run.id,instance:Number(number)});
      }
      if(id==='etl-slice'&&run.parts){
        modal('从分片快照派生小表',`<form class="studio-form" id="modal-form">
          <p>${esc(run.name)} · ${esc(run.date)} · 共 ${fmt(run.rows)} 行。按清单和片内原顺序取行，第一条数据为第 1 行。</p>
          <div class="etl-limits">
            <label class="field">起始行<input name="first" required type="number" min="1" max="${run.rows}" value="1"></label>
            <label class="field">行数<input name="count" required type="number" min="1" max="${Math.min(20000,run.rows)}" value="${Math.min(5000,run.rows)}"></label>
          </div>
          <fieldset><legend>保留字段</legend>
            ${run.columns.map((c,i)=>`<label class="check"><input type="checkbox" name="column" value="${i}" checked>${esc(c)}</label>`).join('')}
          </fieldset>
          <p class="helper">训练上限为 20,000 行、16 MiB。出题上限为 5,000 行、40 列、4 MiB。仅生成本地快照。</p>
          ${formActions('确认派生')}</form>`);
        bindForm(async form=>{
          const columns=form.getAll('column').map(i=>run.columns[Number(i)]);
          if(!columns.length)throw Error('至少保留一列。');
          const result=await api('/api/etl',{action:'slice',id:run.id,sha256:run.sha256,confirmed:true,
            first:Number(form.get('first')),count:Number(form.get('count')),columns});
          if(alive()){
            clearSearch();resetSelection();updateScope();
            if(await load(0,result.id,false,true))showPane(true);
          }
        });
        return;
      }
      if(id==='etl-preview')return await request({action:'preview',id:run.id});
      if(id==='etl-draft'){
        const doc=await scenarioApi(run.scenario_id);
        if(alive()&&button.isConnected)scenarioEditor(doc);
        return;
      }
      const title=`「${run.name}」· ${run.date}`;
      const note=`${title}，共 ${fmt(run.rows)} 行。快照指纹以 ${run.sha256?.slice(0,12)} 开头。`;
      const actions={
        'etl-cancel':['cancel','停止任务',`向海豚申请停止 ${title} 的实例 #${run.instance}。本批次不再接收数据，请同步核对最终状态。`,'确认停止'],
        'etl-retry':['retry','重新运行',`为 ${title} 发起一次新的抽取，保留之前的记录。`,'确认重跑'],
        'etl-training':['training','保存为训练集',note+'相同内容会复用管理员已有的数据集。保存后可进入「'+names.workbench+'」。','确认保存'],
        'etl-scenario':['scenario','创建题集草稿',note+'全部字段将写入本地表格草稿。默认关闭样例共享，不调用模型。','创建草稿']
      };
      if(!Object.hasOwn(actions,id))return;
      const [actionName,label,text,accept]=actions[id];
      const body={action:actionName,id:run.id};
      if(['training','scenario'].includes(actionName))body.sha256=run.sha256;
      etlConfirm(label,text,accept,()=>request(body,true));
    }catch(error){message(error.message);}
  });
  load();
}

async function etlBinding(saved,alive,initial){
  const {items}=await api('/api/etl',{action:'catalog'});
  if(!alive())return;
  if(!items.length)throw Error('当前海豚项目没有可新增的流程。请先创建并上线工作流。');
  modal('绑定工作流',`<form class="studio-form" id="modal-form">
    <label class="field">项目内工作流<select id="etl-source" required>
      <option value="">选择流程并检查上线版本</option>
      ${items.map(i=>`<option value="${esc(i.code)}">${esc(i.name)} · ${esc(i.code)}</option>`).join('')}
    </select></label>
    <p id="etl-inspect" class="helper" role="status">检查只读取元数据，不会启动任务。</p>
    <fieldset id="etl-contract" hidden disabled>
      <label class="field">最终输出节点<select required id="etl-output"></select></label>
      <label class="field">CSV 列名（按顺序用逗号分隔）
        <textarea id="etl-fields" required rows="2" placeholder="buyer, region, days, units, price, refund_7d, amount"></textarea></label>
      <label class="field">唯一主键（可选）<input id="etl-key" placeholder="days"></label>
      <div class="etl-limits">
        <label class="field">最少行数<input type="number" id="etl-min" value="1" required min="1" max="20000"></label>
        <label class="field">最多行数<input type="number" id="etl-max" value="20000" required min="1" max="20000"></label>
      </div>
      <label><input type="checkbox" id="etl-header" checked> 首行为列名</label>
      <label id="etl-native-label" hidden><input type="checkbox" id="etl-native"> 接收海豚手动和定时运行结果</label>
      <small id="etl-native-hint" hidden>须已安装交付脚本。只接收绑定后新启动的实例，同一业务日期只入库一次。</small>
    </fieldset>
    <p class="helper">确认绑定不会运行流程或开启定时。</p>
    ${formActions('确认绑定')}
  </form>`);
  const source=$('#etl-source'),note=$('#etl-inspect'),fields=$('#etl-contract');
  const submit=$('#modal-form [type=submit]');
  submit.disabled=true;
  let info=null;
  source.onchange=async()=>{
    const code=source.value;
    fields.disabled=fields.hidden=submit.disabled=true;
    info=null;
    note.textContent=code?'正在核对节点与参数…':'请选择工作流';
    if(!code)return;
    try{
      const data=await api('/api/etl',{action:'definition',code});
      if(!source.isConnected||code!==source.value)return;
      info=data;
      const prior=data.prior;
      const sample=!prior&&data.name==='orders_with_amount'&&data.nodes.at(-1).name==='Calculate amount';
      $('#etl-fields').value=prior?prior.columns.join(', '):sample?'buyer, region, days, units, price, refund_7d, amount':'';
      $('#etl-key').value=prior?(prior.key||''):sample?'days':'';
      $('#etl-header').checked=prior?.header??true;
      $('#etl-min').value=prior?.min_rows??(sample?120:1);
      $('#etl-max').value=prior?.max_rows??(sample?120:20000);
      $('#etl-native').checked=false;
      $('#etl-native-label').hidden=$('#etl-native-hint').hidden=!info.native;
      const target=data.nodes.at(-1);
      note.textContent=(sample?'已填入订单示例规则，请核对。 ':'')+(data.previous?`将替换 v${data.prior_version} 绑定 → `:'')+
        `v${data.version} · ${data.nodes.length} 个节点 · dab_date、dab_run_id 已核对`;
      $('#etl-output').innerHTML=`<option value="${esc(target.code)}">${esc(target.name)} · v${target.version} · ${esc(target.code)}</option>`;
      fields.disabled=fields.hidden=submit.disabled=false;
    }catch(e){if(source.value===code)note.textContent=e.message;}
  };
  if(initial&&items.some(i=>String(i.code)===String(initial))){
    source.value=String(initial);
    source.dispatchEvent(new Event('change'));
  }
  bindForm(async()=>{
    if(!info||!alive())throw Error('请先检查工作流');
    const {previous,version,fingerprint}=info;
    const rules={columns:$('#etl-fields').value.split(/[,，\n]/).map(c=>c.trim()),key:$('#etl-key').value.trim(),
      min_rows:$('#etl-min').valueAsNumber,max_rows:$('#etl-max').valueAsNumber,header:$('#etl-header').checked};
    await saved(await api('/api/etl',{action:'bind',code:source.value,previous,version,fingerprint,
      output:$('#etl-output').value,native:$('#etl-native').checked,rules}));
  });
}
