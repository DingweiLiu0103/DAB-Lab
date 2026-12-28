// Keep ETL data in this visit only. Never auto-submit a start, stop or downstream import.
function etlPage(){
  return heading(names.etl,'由 DolphinScheduler 调度 SeaTunnel 抽取数据。校验通过后，同一份快照可用于训练和出题。',
    studioLink('workbench',names.workbench,'right','btn'))+
    '<div class="studio" id="etl"><div class="loading">正在读取工作流…</div></div>';
}

function etlBadge(run){
  const [label,tone]=({
    unknown:['待核对','interrupted'],pending:['已提交','queued'],running:['运行中','running'],
    paused:['已暂停',''],stopping:['停止中','queued'],cancelled:['已停止',''],
    failed:['运行失败','failed'],discarded:['结果已丢弃','interrupted'],invalid:['校验未通过','failed'],ready:['快照可用','completed']
  })[run.state]||['待核对',''];
  return `<span class="badge ${tone}">${label}</span>`;
}

function etlHasDataset(run){
  return !!run?.dataset_id&&state.training?.datasets.some(d=>d.id===run.dataset_id&&!d.owner&&d.sha256===run.sha256);
}

function etlDetail(r,training){
  const metric=(label,text)=>`<div><dt>${label}</dt><dd>${esc(text)}</dd></div>`;
  const ready=r.state==='ready',retry=['failed','cancelled','discarded'].includes(r.state);
  const active=['pending','running','paused','stopping','unknown','invalid'].includes(r.state);
  const rows=r.rows,cols=r.columns?.length;
  const blocked=rows>5000||cols>40||r.size>4*1024**2;
  const save=etlHasDataset(r)?`<a id="etl-workbench" class="btn primary" href="#workbench?dataset=${esc(r.dataset_id)}">进入数据处理 ${icon('right')}</a>`:
    `<button id="etl-training" class="btn primary" ${training?'':'disabled'}>保存为训练集</button>`;
  const draft=r.scenario_id?'<button id="etl-draft" class="btn">打开题集草稿</button>':
    `<button id="etl-scenario" class="btn" ${blocked?'disabled':''}>创建题集草稿</button>`;
  return `<div class="studio-section-head"><h2>${esc(r.name)}</h2>${etlBadge(r)}</div>
    <dl class="etl-facts">
      ${metric('业务日期',r.date)}${metric('流程版本','v'+r.version)}
      ${metric('海豚实例',r.instance?'#'+r.instance:'待核对')}${metric('发起人',r.actor)}
    </dl>
    ${ready?`<div class="etl-snapshot"><div><b>${fmt(rows)}</b> 行 <i></i><b>${fmt(cols)}</b> 列</div>
      <button class="text-btn" id="etl-preview">预览前 5 行 ${icon('right')}</button></div>
      <p class="etl-columns">${r.columns.map(c=>`<code>${esc(c)}</code>`).join('')}</p>
      <div class="etl-actions">${save}${draft}</div>
      ${training?'':'<p>启用训练服务后可保存训练集。题集草稿可独立使用。</p>'}
      ${blocked?'<p>题集草稿最多支持 5,000 行、40 列和 4 MiB，请先在来源流程精简数据。</p>':''}`:
      `<p class="etl-message" role="status">${esc(r.message)}</p>
       <div class="etl-actions">
         ${active?`<button class="btn" id="etl-sync">${icon('react')}${r.state==='invalid'?'重新校验':'同步进度'}</button>`:''}
         ${['running','paused'].includes(r.state)?'<button class="btn studio-danger" id="etl-cancel">停止任务</button>':''}
         ${retry?'<button class="btn" id="etl-retry">重新运行</button>':''}
       </div>
       ${r.state==='unknown'?`<div class="etl-recover"><label class="field">指定海豚实例编号
         <input type="text" inputmode="numeric" id="etl-instance" maxlength="10" placeholder="仅核对原批次"></label>
         <button id="etl-match" class="btn">核对实例</button></div>`:''}`}
    <details class="etl-receipt"><summary>批次详情${ready?'与指纹':''}</summary>
      <dl>${metric('批次编号',r.id)}${metric('海豚项目',r.project||'—')}${metric('海豚流程',r.code)}
        ${metric('海豚状态',r.remote_state||'待同步')}
        ${metric('SeaTunnel 节点',r.task+' · v'+r.task_version)}
        ${r.task_instance?metric('任务实例','#'+r.task_instance):''}
        ${metric('提交时间',date(r.created_at)+' · 第 '+r.attempt+' 次')}
        ${ready?metric('原文件 SHA-256',r.source_sha256)+metric('快照 SHA-256',r.sha256):''}
      </dl>
    </details>`;
}

function etlConfirm(title,text,button,submit){
  modal(title,`<form id="modal-form" class="studio-form"><p>${esc(text)}</p>${formActions(button)}</form>`);
  bindForm(submit);
}

function syncEtl(){
  const root=$('#etl');
  if(!root)return;
  if(root.dispose){root.updateTraining();return;}
  const el=id=>root.querySelector('#etl-'+id);
  let current=null,config=null,timer,busy=false,disposed=false;
  const alive=()=>!disposed&&root.isConnected&&route.page==='etl'&&!locking;
  root.dispose=()=>{disposed=true;clearTimeout(timer);};
  root.updateTraining=()=>{
    if(current?.dataset_id&&!!el('workbench')!==etlHasDataset(current))show(current);
  };
  const today=new Date();
  const day=new Date(today.getTime()-today.getTimezoneOffset()*60000).toISOString().slice(0,10);
  function flow(){
    return config.workflows.find(f=>f.id===el('flow').value);
  }
  function describe(){
    const f=flow(),connection=el('connection');
    connection.textContent='';
    delete connection.dataset.ok;
    const rows=f.min_rows===f.max_rows?fmt(f.min_rows):fmt(f.min_rows)+'–'+fmt(f.max_rows);
    el('rules').textContent=`v${f.version}　·　CSV　·　${rows} 行　·　${f.columns.length} 列${f.key?'　·　主键 '+f.key:''}`;
  }
  function schedule(){
    clearTimeout(timer);
    if(!alive()||!['pending','running','stopping'].includes(current?.state))return;
    timer=setTimeout(()=>{
      if(document.hidden||$('#dialog').open||busy){schedule();return;}
      request({action:'refresh',id:current.id});
    },3200);
  }
  function show(run){
    const active=document.activeElement,prior=active?.id;
    const panel=el('detail'),same=run&&current?.id===run.id;
    const expanded=same&&panel.querySelector('details')?.open;
    current=run;
    const list=el('list');
    const scrolled=list.scrollTop;
    list.innerHTML=config.runs.map(item=>`<button type="button" class="etl-item" data-run="${esc(item.id)}"
        aria-pressed="${item.id===run?.id}"><span><b>${esc(item.date)}</b>${etlBadge(item)}</span>
        <small>${esc(item.name)} · ${item.instance?'#'+esc(item.instance):'待核对'}</small></button>`).join('');
    list.scrollTop=scrolled;
    el('history').hidden=!config.runs.length;
    el('empty').hidden=!!config.runs.length;
    el('prev').disabled=config.offset===0;
    el('next').disabled=!config.more;
    el('pages').hidden=!config.offset&&!config.more;
    if(run){
      panel.dataset.state=run.state;
      panel.innerHTML=etlDetail(run,config.training);
      if(expanded)panel.querySelector('details').open=true;
      if(!active?.isConnected){
        const focus=active?.dataset?.run?list.querySelector('[aria-pressed=true]'):prior?document.getElementById(prior):null;
        (focus||panel).focus({preventScroll:true});
      }
    }
    schedule();
  }
  function message(text){
    const error=el('error');
    if(error)error.textContent=text;
    else if(text)toast(text);
  }
  function install(){
    if(!config.enabled){
      root.innerHTML=studioSection('接入海豚与 SeaTunnel',`<p>${esc(config.message)}。</p>
        <ol class="etl-steps"><li>在海豚发布单个 SeaTunnel 节点的工作流，传入 <code>dab_date</code> 和 <code>dab_run_id</code>。</li>
        <li>由部署人员配置服务端令牌、流程版本与只读结果目录，重启工作台。</li>
        <li>回到此页检测连接，选择业务日期并确认运行。</li></ol>
        <p>部署说明见仓库 <code>docs/etl.md</code>。可用 <code>compose.etl-demo.yaml</code> 在独立项目试跑合成订单。</p>`);
      return;
    }
    root.innerHTML=`<section class="studio-section etl-start">
       <div class="studio-section-head"><h2>发起抽取</h2><span id="etl-connection" role="status"></span>
         <button class="text-btn" id="etl-check">${icon('activity')}检测连接</button></div>
       <div class="etl-controls"><label class="field">海豚工作流<select id="etl-flow">
       ${config.workflows.map(f=>`<option value="${esc(f.id)}">${esc(f.name)}</option>`).join('')}</select></label>
       <label class="field">业务日期<input type="date" id="etl-date" required value="${day}"></label>
       <button id="etl-start" class="btn primary">${icon('run')}运行批次</button></div>
       <small id="etl-rules"></small>
    </section>
    <div class="inline-error" id="etl-error" role="alert"></div>
    <div class="studio-section" id="etl-empty" hidden>
      ${studioBlank('还没有批次','运行后可在这里跟踪海豚实例、核对 CSV 快照，并选择数据用途。','','history')}
    </div>
    <div class="etl-history" id="etl-history" hidden>
      <section class="studio-section"><div class="studio-section-head"><h2>批次记录</h2>
        <button class="text-btn" id="etl-reload">${icon('react')}刷新记录</button></div>
        <div id="etl-list" aria-label="批次记录"></div>
        <div id="etl-pages" class="etl-actions" hidden><button id="etl-prev" class="btn">上一页</button><button id="etl-next" class="btn">下一页</button></div>
      </section>
      <section class="studio-section" id="etl-detail" tabindex="-1" aria-label="所选批次"></section>
    </div>`;
    el('flow').onchange=describe;
    describe();
  }

  async function load(offset=0,selected=''){
    let data;
    try{data=await api('/api/etl?offset='+offset);}
    catch(error){
      if(alive()){
        if(!config)root.innerHTML=`<div class="note error" role="alert">${esc(error.message)} <button id="etl-reload" class="text-btn">重试</button></div>`;
        else message(error.message);
      }
      return;
    }
    if(!alive())return;
    const first=!config||config.enabled!==data.enabled||JSON.stringify(config.workflows)!==JSON.stringify(data.workflows);
    config=data;
    if(first)install();
    if(!data.enabled)return;
    message('');
    show(data.runs.find(r=>r.id===selected)||data.runs[0]);
  }
  async function request(body,confirmed=false){
    if(busy)throw Error('上次操作尚未完成，请稍候');
    busy=true;
    clearTimeout(timer);
    root.setAttribute('aria-busy','true');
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
        await load(0,result.id);
        if(!alive())return;
        if(!config.runs.some(item=>item.id===result.id)){
          config.runs.unshift(result);
          show(result);
        }
      }else{
        config.runs=config.runs.map(r=>r.id===result.id?result:r);
        show(result);
      }
    }catch(error){
      if(!alive())return;
      clearTimeout(timer);
      message(error.message);
      if(error.unknown&&confirmed)await load();
      if(confirmed)throw error;
    }finally{
      busy=false;
      root.setAttribute('aria-busy','false');
      if(body.action==='check')schedule();
    }
  }
  root.addEventListener('click',async event=>{
    const button=event.target.closest('button');
    if(!button||!alive()||busy)return;
    const id=button.id;
    try{
      if(['etl-reload','etl-prev','etl-next'].includes(id)){
        button.disabled=true;
        try{await load(id==='etl-reload'?0:config.offset+(id==='etl-next'?20:-20));}
        finally{if(button.isConnected&&id==='etl-reload')button.disabled=false;}
        return;
      }
      if(button.dataset.run){
        message('');
        show(config.runs.find(r=>r.id===button.dataset.run));
        if(matchMedia('(max-width:760px)').matches)el('detail').scrollIntoView({block:'nearest'});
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
        const selected=el('date').value;
        etlConfirm('确认运行批次',`海豚将执行「${f.name}」v${f.version}，业务日期为 ${selected}。同版本、同日期已有批次时会打开原记录。`,
          '确认运行',()=>request({action:'start',...base,date:selected},true));
        return;
      }
      const run=current;
      if(!run)return;
      if(id==='etl-sync')return await request({action:'refresh',id:run.id});
      if(id==='etl-match'){
        const number=el('instance').value.trim();
        if(!/^[1-9]\d{0,9}$/.test(number))throw Error('请填写有效的海豚实例编号');
        return await request({action:'refresh',id:run.id,instance:Number(number)});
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
