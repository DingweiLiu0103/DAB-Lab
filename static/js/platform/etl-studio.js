// The iframe owns native editing. Only navigation and public binding metadata cross origins.
function canLeaveEtl(){
  return !document.querySelector('#etl[data-dirty=true]')||locking||
    uiConfirm('工作流有未保存的更改，确定离开并放弃更改吗？');
}

function etlStudio(root,studio,openRecords,openNew){
  const tabs=[
    ['workflow-definition','工作流定义'],['workflow/instances','工作流实例'],
    ['task/instances','任务实例'],['workflow/timings','定时管理'],['workflow/relation','工作流关系']
  ];
  const bar=document.createElement('div');
  bar.className='etl-switch';
  bar.innerHTML=
    '<button type="button" id="etl-workflows" title="工作流" aria-label="工作流">ETL</button>'+
    '<nav class="etl-tools" aria-label="海豚工作区">'+tabs.map(([path,label])=>
    '<button type="button" data-studio="'+path+'">'+label+'</button>').join('')+
    '<button type="button" data-studio="batch">数据批次</button></nav>'+
    '<details class="etl-project"><summary aria-label="项目信息" title="项目信息"><span>DolphinScheduler</span>'+icon('protocol')+'</summary>'+
      '<div><strong>Apache DolphinScheduler</strong><span>项目 '+esc(studio.project)+'</span>'+
      '<span id="etl-project-output"></span>'+
      '<small>新流程保存后请先上线。需要接收快照时，再绑定输出。</small></div></details>'+
    '<button type="button" class="icon-button" id="etl-expand"><svg viewBox="0 0 24 24" aria-hidden="true">'+
    '<path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5"/></svg></button>';
  const panel=document.createElement('section');
  panel.className='etl-console';
  panel.innerHTML='<div class="etl-binding" hidden><select aria-label="已绑定工作流"></select><span role="status"></span>'+
      '<div class="etl-quick"><button type="button" id="etl-quick-records">查看批次</button>'+
        '<button type="button" id="etl-quick-new">新建批次</button></div>'+
      '<button type="button" id="etl-quick-bind" class="btn primary" hidden>绑定工作流</button></div>'+
    '<div class="etl-trace" hidden><span role="status"></span>'+
      '<button type="button" class="text-btn" id="etl-return-batch">返回所选批次</button></div>'+
    '<div class="etl-frame-error" hidden role="alert">工作流页面未就绪，请核对登录状态与海豚服务。'+
      '<button type="button" class="btn" id="etl-reload-frame">重新加载工作流</button>'+
      '<button type="button" class="text-btn">查看数据批次</button></div>'+
    '<div class="etl-viewport"><iframe title="海豚工作流设计与调度" referrerpolicy="no-referrer" '+
      'sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-downloads"></iframe></div>';
  const frame=panel.querySelector('iframe'),tools=bar.querySelector('nav');
  const projectInfo=bar.querySelector('details');
  const expand=bar.querySelector('#etl-expand'),workflows=bar.querySelector('#etl-workflows');
  const batch=bar.querySelector('[data-studio=batch]'),error=panel.querySelector('.etl-frame-error');
  const binding=panel.querySelector('.etl-binding'),picker=binding.querySelector('select');
  const summary=binding.querySelector('[role=status]'),outputInfo=bar.querySelector('#etl-project-output');
  const quick=binding.querySelector('.etl-quick'),quickBind=binding.querySelector('#etl-quick-bind');
  const quickNew=binding.querySelector('#etl-quick-new'),quickRecords=binding.querySelector('#etl-quick-records');
  const trace=panel.querySelector('.etl-trace'),back=trace.querySelector('button');
  const origin=location.protocol+'//'+location.hostname+':'+studio.port;
  const base=origin+'/dolphinscheduler/ui/projects/'+studio.project+'/';
  const post=msg=>frame.contentWindow.postMessage(msg,origin);
  const busy=()=>root.getAttribute('aria-busy')==='true';
  const batches=()=>root.querySelector('#etl-batches');
  root.prepend(bar,panel);
  let selected='',detail=false,timeout,ready=false,flows=[],inspection=null;
  function paint(){
    workflows.setAttribute('aria-pressed',String(!panel.hidden));
    const current=panel.hidden?'batch':selected;
    for(const b of tools.children){
      const active=b.dataset.studio===current;
      if(active&&b.getAttribute('aria-pressed')!=='true'&&tools.scrollWidth>tools.clientWidth){
        tools.scrollLeft+=b.getBoundingClientRect().left-tools.getBoundingClientRect().left-(tools.clientWidth-b.offsetWidth)/2;
      }
      b.setAttribute('aria-pressed',String(active));
    }
    binding.hidden=selected!=='workflow-definition'||detail||(!flows.length&&quickBind.hidden);
    outputInfo.hidden=binding.hidden||!flows.length;
  }
  function showBatches(){
    if(busy())return;
    panel.hidden=true;
    batches().hidden=false;
    paint();
    if(inspection){
      const {top,scroll}=inspection;
      inspection=null;
      trace.hidden=true;
      root.scrollTop=scroll;
      window.scrollTo({top,behavior:'instant'});
      (root.querySelector('#etl-view-instance')||root.querySelector('#etl-detail'))?.focus({preventScroll:true});
    }
  }
  root.showBatches=showBatches;
  function navigate(key){
    if(!canLeaveEtl())return false;
    delete root.dataset.dirty;
    ready=false;
    selected=key;
    detail=false;
    clearTimeout(timeout);
    error.hidden=true;
    timeout=setTimeout(()=>{error.hidden=false;},15000);
    frame.src=base+key+(uiLocale()==='en'?'?lang=en':'?lang=zh-CN')+(location.origin==='https://'+location.hostname?'&parent=443':'');
    return true;
  }
  function showWorkflow(){
    panel.hidden=false;
    batches().hidden=true;
    paint();
  }
  function records(id){
    if(busy()||!flows.some(f=>f.id===id))return;
    picker.value=id;
    describe();
    showBatches();
    openRecords(id);
  }
  function describe(){
    const f=flows.find(item=>item.id===picker.value);
    picker.hidden=quick.hidden=!f;
    quickBind.hidden=!!flows.length||root.dataset.editable!=='true';
    if(!f){
      outputInfo.replaceChildren();
      summary.textContent='还没有绑定工作流';
      return;
    }
    const output=f.definition?.nodes.at(-1);
    const last=f.latest;
    outputInfo.innerHTML=output?'输出 <span translate="no">'+esc(output.name)+'</span>':'单节点输出';
    quickRecords.className=f.native?'btn primary':'text-btn';
    quickNew.className=f.native?'text-btn':'btn primary';
    summary.innerHTML=(f.native?'可接收海豚运行结果':'工作台发起')+
      (last?' · 最近 '+esc(last.date)+' '+etlBadge(last):' · 暂无批次');
  }
  picker.onchange=describe;
  quickRecords.onclick=()=>records(picker.value);
  quickNew.onclick=()=>{
    const f=flows.find(item=>item.id===picker.value);
    if(!f||busy())return;
    showBatches();
    openNew(f.id,f.version);
  };
  quickBind.onclick=()=>{
    if(!busy()&&!flows.length&&root.dataset.editable==='true')root.bindWorkflow?.();
  };
  function sendBindings(){
    if(ready&&selected==='workflow-definition')post({type:'dab-bindings',editable:root.dataset.editable==='true',
      flows:flows.map(({code,id,version,native})=>({code,id,version,native:!!native}))});
  }
  root.updateStudio=items=>{
    const previous=picker.value;
    flows=items;
    const html=flows.map(f=>'<option value="'+esc(f.id)+'">'+esc(f.name)+' · v'+esc(f.version)+'</option>').join('');
    if(picker.innerHTML!==html)picker.innerHTML=html;
    if(flows.some(f=>f.id===previous))picker.value=previous;
    describe();
    paint();
    sendBindings();
  };
  root.openInstance=run=>{
    const top=window.scrollY,scroll=root.scrollTop;
    if(!navigate('workflow/instances'))return;
    const {project,code,version,instance}=run;
    inspection={top,scroll,target:{project,code,version,instance}};
    trace.hidden=false;
    trace.querySelector('span').textContent=(instance?'实例 #'+instance+' · ':'实例编号待核对 · ')+
      (instance&&String(project)===studio.project?'正在核对工作流版本…':'请在下方列表手动核对。');
    showWorkflow();
    back.focus();
  };
  const receive=event=>{
    if(event.source!==frame.contentWindow||event.origin!==origin||!root.isConnected||locking)return;
    const msg=event.data;
    if(msg?.type==='dolphin-escape')resize(false);
    else if(msg?.type==='dolphin-dirty'&&typeof msg.dirty==='boolean'){
      root.dataset.dirty=String(msg.dirty);
    }else if(msg?.type==='dolphin-view'&&typeof msg.route==='string'){
      let key=tabs.find(([path])=>msg.route===path)?.[0];
      if(/^workflow\/instances\/[1-9]\d*(\/gantt)?$/.test(msg.route))key='workflow/instances';
      if(/^workflow\/definitions\/(create|[1-9]\d*)$|^workflow-definition\/(tree|timing)\/[1-9]\d*$/.test(msg.route))key='workflow-definition';
      if(!key)return;
      clearTimeout(timeout);
      error.hidden=true;
      ready=true;
      selected=key;
      detail=msg.route!==key;
      paint();
      sendBindings();
      if(inspection?.target.instance&&!detail&&['workflow/instances','task/instances'].includes(key))
        post({type:'dab-inspect',target:inspection.target});
    }else if(msg?.type==='dolphin-inspected'&&inspection&&msg.instance===inspection.target.instance){
      const label=trace.querySelector('span');
      label.textContent='实例 #'+msg.instance+' · '+(msg.verified?'已核对工作流与版本':'无法核对，请在下方列表手动查询。');
      if(msg.verified&&typeof msg.failure==='string')label.textContent+=' · '+msg.failure.slice(0,160);
    }else if(!panel.hidden&&selected==='workflow-definition'&&!detail&&!busy()){
      if(msg?.type==='dolphin-batch')records(msg.id);
      if(msg?.type==='dolphin-bind'&&root.dataset.editable==='true'&&typeof msg.code==='string'&&
          /^[1-9]\d{0,18}$/.test(msg.code)&&!flows.some(f=>f.code===msg.code))root.bindWorkflow(msg.code);
    }
  };
  // Do not reload the native editor or interrupt work when switching languages.
  function syncLanguage(){
    post({type:'dab-language',lang:uiLocale()});
  }
  document.addEventListener('dab-language',syncLanguage);
  window.addEventListener('message',receive);
  root.disposeStudio=()=>{
    document.removeEventListener('dab-language',syncLanguage);
    clearTimeout(timeout);
    window.removeEventListener('message',receive);
    root.onkeydown=null;
    delete root.updateStudio;
    delete root.showBatches;
    delete root.openInstance;
    delete root.disposeStudio;
    delete root.dataset.dirty;
  };
  function resize(expanded){
    root.classList.toggle('etl-wide',expanded);
    expand.title=expanded?'退出展开':'展开工作区';
    expand.setAttribute('aria-label',expand.title);
    expand.setAttribute('aria-pressed',String(expanded));
  }
  expand.onclick=()=>resize(!root.classList.contains('etl-wide'));
  root.onkeydown=e=>{
    if(e.key!=='Escape')return;
    if(projectInfo.open){projectInfo.open=false;projectInfo.querySelector('summary').focus();}
    else resize(false);
  };
  projectInfo.onfocusout=e=>{if(!projectInfo.contains(e.relatedTarget))projectInfo.open=false;};
  workflows.onclick=()=>{
    showWorkflow();
    tools.querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
  };
  back.onclick=batch.onclick=error.querySelector('.text-btn').onclick=showBatches;
  error.querySelector('#etl-reload-frame').onclick=()=>{if(navigate(selected))paint();};
  tools.onclick=e=>{
    const key=e.target.closest('button')?.dataset.studio;
    if(!key||key==='batch')return;
    if((key!==selected||detail&&!panel.hidden)&&!navigate(key))return;
    showWorkflow();
  };
  resize(false);
  navigate('workflow-definition');
  showWorkflow();
}
