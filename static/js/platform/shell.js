// All modules use the same session, router, modal and background-task list.
const platformPages={
  operations:operationsPage, etl:etlPage,
  workbench:workbenchPage, automl:autoMLPage,
  home:overviewPage, 'training-data':trainingDataPage, algorithms:algorithmPage, designer:trainingPage, training:trainingPage,
  jobs:jobsPage, registry:registryPage, validation:validationPage, reports:reportIndexPage,
  compute:computePage, scheduler:schedulerPage, users:usersPage, settings:platformSettingsPage
};
function workspaceNavHtml(workspace){
  const data=['data','数据准备','数据','Data',['etl','training-data','workbench']];
  const train=['model','小模型训练','训练','Train',['algorithms','designer','training','automl','jobs','registry']];
  const evaluate=['experiments','大模型评测','评测','Eval',['models','datasets','experiments','assistant','protocol']];
  const groups=workspace.training_enabled?[data,train,evaluate]:[evaluate,data,train];
  groups.push(['compute','算力与运维','运维','Ops',['compute','scheduler','operations']],
    ['settings','系统管理','系统','System',['users','settings']]);
  const allowed=page=>canVisit(page,workspace);
  const top=['home','reports'].filter(allowed).map(workspaceLink).join('');
  return top+groups.map(([key,title,short,en,items])=>{
    const visible=items.filter(allowed);
    if(!visible.length)return '';
    const add=visible.includes('experiments')?`<button type="button" data-action="new" title="新建实验" aria-label="新建实验">${icon('plus')}</button>`:'';
    return `<div class="nav-group" role="group" aria-label="${title}">
      <button type="button" class="nav-caption" aria-label="${title}" aria-expanded="false"
        aria-controls="nav-${key}" data-short="${short}" data-en="${en}">
        ${icon(key)}<span>${title}</span><b hidden></b>${icon('right')}
      </button>
      <div class="nav-panel" id="nav-${key}" hidden>
        <div class="nav-panel-heading"><strong>${title}</strong>${add}</div>
        ${visible.map(workspaceLink).join('')}
      </div></div>`;
  }).join('');
}
Object.assign(paths,{
  operations:'M3 4h18v16H3zM7 9l3 3-3 3m6 0h4',
  workbench:'M3 4h18v6H3zM3 10h8v10H3zM15 14h6m-3-3v6m-3 3h6',
  automl:'M3 19h18M5 15l5-5 4 3 6-8m-5 0h5v5M5 5v4M3 7h4',
  home:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  data:'M4 6c0-4 16-4 16 0s-16 4-16 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0',
  algorithms:'M4 3h5v5H4zM15 16h5v5h-5zM4 16h5v5H4zM15 3h5v5h-5zM6.5 8v8m3-10.5H15m2.5 3v7M9 18.5h6',
  designer:'M3 3h7v6H3zM14 15h7v6h-7zM6.5 9v6a3 3 0 0 0 3 3H14M14 5h7m-3.5-3.5v7',
  grip:'M9 5v.3M15 5v.3M9 12v.3M15 12v.3M9 19v.3M15 19v.3',
  training:'M12 3v3M5 7l3 2M19 7l-3 2M5 17l3-2M19 17l-3-2M12 18v3M10 9l5 3-5 3ZM12 6a6 6 0 1 0 .01 0',
  jobs:'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2m-3 8h2m-2 6h2',
  experiments:'M9 3h6M10 3v6l-6.4 10a1.5 1.5 0 0 0 1.3 2h14.2a1.5 1.5 0 0 0 1.3-2L14 9V3M7 14h10',
  models:'M8 14l8-8m-4 0 2-2a4.2 4.2 0 0 1 6 6l-3 3a4.2 4.2 0 0 1-6 0M12 18l-2 2a4.2 4.2 0 0 1-6-6l3-3a4.2 4.2 0 0 1 6 0',
  protocol:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 11v5m0-9v.5',
  compute:'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1ZM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  scheduler:'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zm6 6h4v4h-4zm-6 6h4v4H7z',
  users:'M15 20v-2a5 5 0 0 0-5-5H8a5 5 0 0 0-5 5v2M9 4a3.5 3.5 0 1 0 .01 0M16 4a3.5 3.5 0 0 1 0 7m1.5 2a5 5 0 0 1 4 5v2',
  settings:'M9.4 4l.6-2h4l.6 2 2.3 1.4 2.2-.4 2 3.5-1.5 1.7v3.6l1.5 1.7-2 3.5-2.2-.4-2.3 1.4-.6 2h-4l-.6-2-2.3-1.4-2.2.4-2-3.5 1.5-1.7v-3.6L2.9 8.5l2-3.5 2.2.4zM12 8.8a3.2 3.2 0 1 0 .01 0',
  download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  upload:'M12 15V3m-5 5 5-5 5 5M4 16v4h16v-4',
  activity:'M2 12h5l3-8 4 16 3-8h5'
});
const navGlyphs={etl:'plan','training-data':'data',registry:'model',datasets:'book',reports:'report'};
function canVisit(page,workspace){
  if(page==='operations'||page==='etl')return !!(workspace.admin&&workspace.can_evaluate);
  return workspace.can_evaluate || (Object.hasOwn(platformPages,page) && !['reports','users'].includes(page));
}
function workspaceLink(page){
  const label=names[page],glyph=navGlyphs[page]||page;
  const badge=page==='assistant'?'<span id="agent-pending" hidden></span>':
    page==='jobs'?'<span id="job-pending" hidden></span>':'';
  const short=page==='home'?' data-short="首页" data-en="Home"':page==='reports'?' data-short="报告" data-en="Reports"':'';
  return `<a href="#${page}" data-nav="${page}"${short} title="${label}" aria-label="${label}">${icon(glyph)}<span>${label}</span>${badge}</a>`;
}
function updateNavCount(badge,count){
  const summary=badge.closest('.nav-group').querySelector('.nav-caption b');
  badge.hidden=summary.hidden=!count;
  badge.textContent=count?String(count):'';
  summary.textContent=count>99?'99+':badge.textContent;
}
function syncWorkspaceNav(){
  const nav=$('#workspace-nav');
  if(!nav.children.length)nav.innerHTML=workspaceNavHtml(state);
  $('.rail-history').hidden=!state.can_evaluate||!state.experiments.length;
  const pending=$('#job-pending'),total=activeTrainingJobs().length;
  updateNavCount(pending,total);
  const link=pending.parentElement;
  link.title=total?`训练任务 · ${total} 个未结束`:'训练任务';
  link.setAttribute('aria-label',link.title);
}
function activeTrainingJobs(){
  return state.training?.jobs.filter(j=>liveStatus(j.status))||[];
}

async function loadWorkspace(requested){
  const next=await api('/api/workspace');
  await loadTrainingCatalog();
  if(state.username && (state.username!==next.username || state.can_evaluate!==next.can_evaluate)){
    lockView();
    return next;
  }
  const needDrafts=next.can_evaluate && (requested.page==='datasets'||requested.page==='experiments'&&!requested.id);
  const from=requested.trainingOptions?.get('from');
  const trial=requested.trainingOptions?.has('trial')&&/^[a-f0-9]{32}$/.test(from)?from:'';
  const queryJob=requested.jobId||requested.opsJob||trial;
  const trainingUrl='/api/training'+(queryJob?'/'+queryJob:'');
  const [training,drafts,users,reportIndex]=await Promise.all([
    next.training_enabled?api(trainingUrl).catch(()=>null):undefined,
    needDrafts?api('/api/scenarios').catch(()=>null):undefined,
    next.can_evaluate&&requested.page==='users'?api('/api/users'):undefined,
    next.can_evaluate&&requested.page==='reports'?api('/api/reports/index').catch(()=>null):undefined
  ]);
  if(training && training.username!==next.username){lockView();return next;}
  if(needDrafts)next.drafts=drafts;
  if(reportIndex&&reportIndex.username!==next.username){lockView();return next;}
  next.reportIndex=reportIndex;
  next.users=users;
  next.training=training || {...(training===null?state.training:null),enabled:next.training_enabled,
    worker:null,jobs:training===null?state.training?.jobs||[]:[],datasets:training===null?state.training?.datasets||[]:[],
    unavailable:training===null};
  await loadModelComparison(next,requested);
  return next;
}

const platformFilters={text:'',status:'all',kind:'all',engine:'all',baseline:''};
function clearPlatformFilters(){
  Object.assign(platformFilters,{text:'',status:'all',kind:'all',engine:'all',baseline:''});
}
function platformFilter(labels,placeholder){
  return `<div class="studio-filters">
    ${filterButtons(labels,platformFilters.status,'studio-filter')}
    <label class="search-box">${icon('search')}<input type="search" id="studio-search" aria-label="${placeholder}" placeholder="${placeholder}" value="${esc(platformFilters.text)}"></label>
  </div>`;
}
function matchesText(...items){
  return items.flatMap(item=>[item,uiText(item)]).join(' ').toLowerCase().includes(platformFilters.text.trim().toLowerCase());
}
function studioLink(page,label,glyph='arrow',classes='text-btn'){
  return `<a href="#${esc(page)}" class="${classes}">${esc(label)}${glyph?icon(glyph):''}</a>`;
}
function trainingLink(label='新建训练'){
  return `<a href="#training" class="btn primary">${icon('plus')}${label}</a>`;
}
function studioSection(title,body,extra='',classes=''){
  return `<section class="studio-section ${classes}"><div class="studio-section-head"><h2>${title}</h2>${extra}</div>${body}</section>`;
}
function studioBlank(title,description,controls='',glyph='stack'){
  return `<div class="studio-blank">${icon(glyph)}<div><b>${title}</b><p>${description}</p>${controls}</div></div>`;
}
function trainingAlert(){
  const t=state.training;
  if(t.unavailable)return '<div class="note warn" role="alert">训练状态更新失败，已保留上次记录。请检查连接后刷新。</div>';
  if(!t.enabled)return `<div class="note">此工作区尚未启用训练服务。${studioLink('compute','查看启动方式')}</div>`;
  if(!t.worker)return '<div class="note warn">训练服务离线，已有记录仍可查看。请检查 trainer 容器。</div>';
  if(t.paused)return `<div class="note">调度已暂停，新任务将保留在队列中。${studioLink('scheduler','查看队列')}</div>`;
  return '';
}
function studioConfirm(title,description,submit,callback){
  modal(title,`<form id="modal-form" class="studio-confirm"><p>${description}</p>${formActions(submit)}</form>`);
  $('#modal-form [data-action=close]').focus();
  bindForm(callback);
}
async function submitTrainingReference(reference){
  const t=projectText;
  if(pendingTraining()||submittingTraining)throw Error(t('请先在手动训练中核对上次提交。','Check the pending submission in manual training first.'));
  const token=crypto.randomUUID().replaceAll('-','');
  rememberWork('training-submission',token);
  try{
    const result=await api('/api/training',{...reference,submission_id:token});
    if(!/^[a-f0-9]{32}$/.test(result?.id))throw Error(t('请核对原提交。','Check your previous submission.'));
    rememberWork('training-submission',null);
    location.hash='jobs/'+result.id;
  }catch(error){
    if(error.unknown===false&&pendingTraining()===token)rememberWork('training-submission',null);
    throw error;
  }
}
async function studioAction(name,id,button){
  const training=state.training;
  const job=training.jobs.find(j=>j.id===id);
  if(name==='reset-catalog'){
    clearPlatformFilters();
    render();
  }else if(name==='filter'){
    platformFilters.status=id;render();
  }else if(name==='baseline'){
    platformFilters.baseline=platformFilters.baseline===id?'':id;
    render();
  }else if(name==='export-pair'&&state.modelComparison){
    downloadLocalFile('model-comparison.json',new Blob([json(state.modelComparison)],{type:'application/json'}));
  }else if(name==='limits'&&state.admin)quotaEditor();
  else if(name==='new-user')createTrainingUser();
  else if(name==='disable'||name==='enable'){
    const active=name==='enable',verb=active?'启用':'停用';
    studioConfirm(verb+'成员',`确认${verb}账号「${esc(id)}」？${active?'':'此账号将立即退出登录，原有任务仍会继续。'}`,verb,()=>api('/api/users/active',{username:id,active}));
  }else if(name==='save-data')uploadTrainingData();
  else if(name==='remove-data'){
    const data=training.datasets.find(d=>d.id===id);
    if(!data)return;
    studioConfirm('删除训练数据集',`将永久删除「${esc(data.name)}」的原始文件。已经提交的任务和训练结果会保留。`,'删除数据集',()=>api('/api/training/remove-dataset',{id}));
  }else if(name==='diagnosis'&&job?.status==='failed'){
    await failureDiagnosis(job);
  }else if(name==='continue-job'&&job?.checkpoint){
    const t=projectText;
    studioConfirm(t('从断点续训','Resume checkpoint'),
      t('从已保存轮次恢复模型、优化器和学习率，创建一条新训练记录。','Create a new job using saved weights, optimizer and learning rate.')+
      ' '+esc(job.config.name)+' · '+job.checkpoint,t('继续训练','Continue training'),()=>submitTrainingReference({resume_from:id}));
  }else if(name==='cancel'||name==='delete'){
    if(!job)return;
    const remove=name==='delete';
    studioConfirm(remove?'删除训练记录':'取消训练',`确认${remove?'永久删除':'停止'}「${esc(job.config.name)}」？`+
      (remove&&job.status==='done'?'模型文件和验证报告将一并删除，无法恢复。评估中心已保存的独立测试报告将保留。':'')+
      (remove&&job.retained?projectLabel('已保留的模型版本仍可使用。','The kept model version remains available.') :''),remove?'确认删除':'停止训练',async()=>{
        await api('/api/training/'+name,{id});
        if(remove&&route.jobId===id)location.hash='jobs';
      });
  }else if(['pause','resume','first'].includes(name)){
    button.disabled=true;
    await api('/api/training/schedule',{action:name,id});
    await refresh();
    toast({pause:'已暂停领取新任务，运行中的训练不受影响',resume:'已恢复调度',first:'已移至队首'}[name]);
  }else if(name==='assessments'){
    await assessmentCenter(id);
  }else if(name==='trace'){
    openProjectPanel('assets',{kind:button.dataset.kind,id});
  }else if(name==='threshold'&&job){
    thresholdDialog(job);
  }else if(name==='evaluate'&&job){
    evaluateTrainedModel(job);
  }else if(name==='automl-export'&&job){
    exportAutoTrials(job);
  }else if(name==='export'&&job){
    downloadLocalFile('validation-'+id+'.json',new Blob([json(job)],{type:'application/json'}));
  }
}
