// Keep names, form values and sample cells outside the general UI translator.
function projectText(zh,en){return uiLocale()==='en'?en:zh;}
function projectOption(value,zh,en,selected=false){
  return `<option value="${esc(value)}" data-project-zh="${esc(zh)}" data-project-en="${esc(en)}" ${selected?'selected':''}>${esc(projectText(zh,en))}</option>`;
}
function projectLabel(zh,en){
  return `<span translate="no" data-project-zh="${esc(zh)}" data-project-en="${esc(en)}">${esc(projectText(zh,en))}</span>`;
}
if(typeof customElements!=='undefined'){
  document.addEventListener('dab-language',()=>{
    for(const node of $$('[data-project-zh]'))node.textContent=projectText(node.dataset.projectZh,node.dataset.projectEn);
  });
  // Settings and Home share this entry. A training-only origin has no project routes.
  customElements.define('dab-project-entry',class extends HTMLElement{
    async connectedCallback(){
      const user=state.username;
      try{
        if(!state.can_evaluate&&(await api('/api/auth/status')).training_only)return;
        if(!this.isConnected)return;
        const {enabled,admin,username}=await api('/api/projects');
        if(!this.isConnected||username!==user||user!==state.username||(!admin&&!enabled))return;
        const t=projectLabel;
        if(this.hasAttribute('shortcut')){
          if(!enabled)return;
          this.innerHTML=`<button class="text-btn" type="button" data-open="upload">${icon('plus')}${t('上传订单或表格','Upload orders or a table')}${icon('right')}</button>`;
          this.hidden=false;
          this.onclick=()=>{if(state.username===user)openProjectPanel('upload');};
          return;
        }
        const open=enabled?`<button type="button" class="btn" data-open="items">${t('打开项目','Open projects')}</button>`:'';
        const audit=admin?`<button type="button" class="btn" data-open="workspace">${t('审计与告警','Audit & alerts')}</button>`:'';
        const note=enabled?t('个人资源按需共享，团队成员按授权访问。','Share individual items with a team. Access depends on each member’s permissions.'):
          t('请在停写的副本上运行 python -m dataforge.platform.migrate upgrade，详见开发指南。','Stop writes on a workspace copy, then run python -m dataforge.platform.migrate upgrade. See the development guide.');
        this.innerHTML=studioSection(t('项目空间','Projects'),`<div class="studio-item">${icon('stack')}<div>${note}</div>${open}${audit}</div>`);
        this.hidden=false;
        this.onclick=event=>{
          const view=event.target.closest('[data-open]')?.dataset.open;
          if(view&&state.username===user)openProjectPanel(view);
        };
      }catch{ /* Legacy and restricted origins remain usable without project access. */ }
    }
  });
}

function openProjectPanel(initial,trace=null){
  const t=projectLabel;
  modal('',`<section id="projects" translate="no" tabindex="-1"></section>`);
  const root=$('#projects'),dialog=$('#dialog'),user=state.username;
  $('#dialog-title').innerHTML=initial==='workspace'?t('审计与告警','Audit & alerts'):t('项目空间','Projects');
  const kinds={
    data:['数据','Data'],train:['训练','Training'],model:['模型','Models'],evaluate:['评测','Evaluation'],
    export:['导出','Export'],audit:['审计','Audit'],source_view:['查看数据源','View sources'],
    etl_design:['核对流程设计','Review workflow designs'],etl_publish:['发布流程','Publish workflows'],
    etl_run:['运行流程','Run workflows'],etl_read:['读取批次（需数据权限）','Read batches (requires data access)'],
    source_use:['使用数据源','Use sources'],source_rotate:['轮换凭据','Rotate credentials']
  };
  const label=(map,key)=>Object.hasOwn(map,key)?t(...map[key]):esc(key);
  const grants=list=>list.map(key=>label(kinds,key)).join(' · ')||'—';
  const btn=(op,caption,id='',cls='')=>`<button type="button" class="btn small ${cls}" data-project="${op}" data-id="${esc(id)}">${caption}</button>`;
  const submit=caption=>`<button class="btn primary" type="submit">${caption}</button>`;
  const hint=body=>`<p class="helper">${body}</p>`;
  const option=projectOption;
  const options=(rows,selected)=>rows.map(p=>p.personal?option(p.id,'个人项目','Personal project',p.id===selected):
    `<option value="${esc(p.id)}" ${p.id===selected?'selected':''}>${esc(p.name)}</option>`).join('');
  const url=pid=>'/api/projects/'+encodeURIComponent(pid);
  const itemURL=(pid,id)=>url(pid)+'/items/'+encodeURIComponent(id);
  const can=(p,key)=>p.permissions.includes(key);
  let catalog,project,view=initial,item,people,retention,sourceList,etlCatalog,busy=false,checking=false;
  const active=()=>root.isConnected&&dialog.open&&!document.body.hidden&&state.username===user;
  function clear(message){
    catalog=project=item=people=null;
    root.innerHTML=`<div role="alert" class="note error">${message}</div>${btn('reset',t('重新读取','Reload'))}`;
  }
  function changed(){
    clear(t('项目或访问权限已变化，请重新读取。','Projects or access changed. Reload to see your current permissions.'));
  }
  async function listing(){
    const next=await api('/api/projects');
    if(next.username!==user){lockView();throw Error();}
    return next;
  }
  // A late response must still belong to the open dialog and the same grants.
  async function verify(snapshot){
    const next=await listing();
    if(!active()||catalog!==snapshot)return false;
    if(JSON.stringify(next)!==JSON.stringify(snapshot)){changed();return false;}
    return true;
  }
  async function check(){
    if(!active()||busy||checking||!catalog||document.hidden)return;
    checking=true;
    const prior=catalog;
    try{
      if(!await verify(prior))return;
      if(view==='nodes'&&project&&!busy){
        const pid=project.id,inventory=await api(url(pid)+'/nodes');
        if(active()&&prior===catalog&&view==='nodes'&&inventory.revision===project.revision){
          const panel=root.querySelector('#project-nodes');
          if(panel)panel.outerHTML=projectNodes(t,inventory,pid);
        }
      }
      if(view==='sources'&&project&&!busy){
        const items=(await api(url(project.id)+'/sources')).sources;
        if(active()&&prior===catalog&&JSON.stringify(items)!==JSON.stringify(sourceList))changed();
      }
    }
    catch{if(active()&&prior===catalog)changed();}
    finally{checking=false;}
  }
  const timer=setInterval(check,5000);
  document.addEventListener('visibilitychange',check);
  dialog.addEventListener('close',()=>{
    clearInterval(timer);
    document.removeEventListener('visibilitychange',check);
    catalog=project=item=people=null;
  },{once:true});

  function toolbar(){
    const refresh=btn('refresh',icon('replay')+t('刷新','Refresh'));
    if(view==='workspace')return `<div class="project-line"><strong>${t('整个工作区','Entire workspace')}</strong>${refresh}</div>`;
    const tabs=[['items',t('资源','Items')],['assets',t('版本目录','Versions')],['tasks',t('任务记录','Task history')]];
    if(catalog.admin&&project.personal&&state.training?.enabled)tabs.push(['pipelines',t('订单流程','Order pipelines')]);
    if(project.permissions.some(p=>p.startsWith('etl_')))tabs.push(['etl',t('海豚流程','Dolphin workflows')]);
    if(['data','train','model'].every(p=>can(project,p))&&state.training?.enabled)tabs.push(['models',t('模型版本','Model versions')]);
    if(!project.personal&&can(project,'evaluate'))tabs.push(['blind',t('多人盲评','Blind reviews')]);
    if(can(project,'source_view'))tabs.push(['sources',t('数据源','Sources')]);
    if(['data','source_view','source_use'].every(p=>can(project,p)))tabs.push(['sql',t('只读 SQL','Read-only SQL')]);
    if(can(project,'data'))tabs.push(['upload',t('上传文件','Upload file')],['recipes',t('处理方案','Recipes')],['graphs',t('流程编辑','Flow editor')]);
    if(!project.personal&&can(project,'data')&&can(project,'export'))tabs.push(['annotations',t('标注与复核','Annotations')],['writeback',t('写回审批','Write approvals')]);
    if(can(project,'data')&&can(project,'export'))tabs.push(['knowledge',t('知识库','Knowledge')]);
    if(catalog.admin||project.personal)tabs.push(['usage',t('资源与费用','Usage and cost')]);
    if(catalog.admin&&can(project,'train'))tabs.push(['nodes',t('计算节点','Compute nodes')],['logs',t('日志中心','Logs')]);
    if(catalog.admin&&!project.personal)tabs.push(['members',t('成员权限','Member access')]);
    if(can(project,'audit'))tabs.push(['audit',t('项目审计','Project audit')]);
    return `<div class="project-line">
      <label>${t('当前项目','Project')}<select id="project-select">${options(catalog.projects,project.id)}</select></label>
      ${refresh}${catalog.admin?btn('create',icon('plus')+t('新建团队项目','New team project')):''}</div>
      <div class="filter-group">${tabs.map(([key,name])=>{
        const current=view===key||view==='detail'&&key==='items';
        return `<button type="button" data-project="${key}" class="filter-button ${current?'active':''}" aria-pressed="${current}">${name}</button>`;
      }).join('')}</div>`;
  }
  function items(rows){
    const note=project.personal?t('仅列出可共享的个人资源。打开详情后可选择团队项目。','Open an item to share it with a team. Only shareable personal items appear here.'):
      t('我的权限','My permissions')+' · '+grants(project.permissions);
    return hint(note)+(rows.length?rows.map(r=>`<div class="project-row">
      <span class="badge">${label(kinds,r.kind)}</span><strong>${esc(r.name)}</strong>
      ${btn('detail',t('查看详情','View details'),r.id)}</div>`).join(''):
      hint(project.personal?t('暂无可共享资源。请先在训练数据集页面导入 CSV。','No items yet. Import a CSV in Training datasets.'):
        t('暂无可见资源。可从个人项目共享资源。','No visible items. You can share items from your personal project.')));
  }
  function versions({assets,counts}){
    const types={dialogue:['多轮对话','Multi-turn dialogue'],rag:['RAG 评测','RAG evaluation'],test_data:['独立测试集','External test data'],derived:['派生表','Derived table'],table:['项目表','Project table'],training_data:['训练数据','Training data'],weights:['权重','Weights'],assessment:['独立测试','Independent test'],
      question_set:['题集','Question set'],connection:['模型连接','Model connection'],experiment:['实验报告','Experiment report']};
    const evidence={native_id:['来源编号','Source ID'],revision:['来源版本','Source revision'],version_id:['版本编号','Version ID'],
      original:['原件摘要','Original digest'],content:['内容摘要','Content digest'],recipe:['处理方案','Recipe'],
      split:['划分摘要','Split digest'],protocol:['协议摘要','Protocol digest']};
    const cleanup=(project.personal||catalog.admin)&&project.expired?btn('cleanup',t('回收到期版本','Remove expired versions')+' · '+project.expired):'';
    if(!assets.length)return cleanup+hint(t('暂无可见的资产版本。','No visible asset versions.'));
    const reports=projectReportLinks(t,btn,assets);
    const lookup=new Map(assets.map(a=>[a.version_id,a]));
    const filters=Object.entries(counts).map(([key,n])=>option(key,...types[key].map(name=>name+' · '+n))).join('');
    const header=`<div class="project-line"><label>${t('资产类型','Asset type')}<select id="asset-kind">
      ${option('', '全部 · '+assets.length,'All · '+assets.length)}${filters}</select></label></div>`;
    const source=id=>lookup.has(id)?btn('parent',esc(lookup.get(id).name)+' · '+id.slice(0,12),id):
      `<small>${t('仅保留快照编号','Snapshot only')} · ${esc(id)}</small>`;
    return cleanup+header+hint(t('按当前权限只读核对。证据缺失或不适用时显示未知，来源只关联已核实的版本。',
      'Read-only. Unknown means missing or inapplicable evidence. Links require verified source versions.'))+
      assets.map(a=>`<details data-kind="${a.kind}" id="version-${a.version_id}">
      <summary>${label(types,a.kind)} · <b>${esc(a.name)}${['table','derived'].includes(a.kind)?' · v'+a.revision:''}</b><small>${a.version_id.slice(0,12)}</small></summary>
      <dl>${Object.entries(evidence).map(([key,pair])=>`<dt>${t(...pair)}</dt><dd>${a[key]?esc(a[key]):t('未知','Unknown')}</dd>`).join('')}
      <dt>${t('父版本','Parent versions')}</dt><dd>${a.parents.map(source).join(' ')||t('无可核对的来源','No verified sources')}</dd></dl>
      ${a.delivery?projectDelivery(t,a.delivery):''}
      ${reports(a)}
      ${['table','derived'].includes(a.kind)&&!a.restricted_download&&can(project,'export')?`<a class="btn small" download href="${url(project.id)}/files/${a.version_id}/csv">${t('下载规范化 CSV','Download normalized CSV')}</a>`:''}
      ${['table','derived'].includes(a.kind)?btn('quality',t('质量与字典','Quality & dictionary'),a.version_id):''}
      ${(project.personal||catalog.admin)&&['table','derived'].includes(a.kind)?btn('controls',t('用途与回收','Usage & removal'),a.version_id):''}
      ${project.personal&&catalog.admin&&!a.expires&&['table','derived'].includes(a.kind)?btn('questions',t('构建业务题集','Build a question set'),a.version_id):''}
      ${can(project,'train')&&can(project,'export')&&!a.expires&&!a.restricted_download&&['table','derived'].includes(a.kind)?btn('forecast',t('时序预测','Forecast'),a.version_id):''}
      ${project.personal&&state.training_enabled&&!a.expires&&['table','derived'].includes(a.kind)?btn('dataset',t('构建训练或测试集','Build a training or test dataset'),a.version_id):''}
      ${a.kind==='derived'?btn('verify',t('复算核对','Verify output'),a.version_id):''}
      </details>`).join('');
  }
  function members(){
    const form=`<form data-write="grant" autocomplete="off">
      <label class="field">${t('工作区成员','Workspace member')}
        <select name="username" required>${option('','选择账号','Choose an account')}
        ${catalog.accounts.map(a=>`<option value="${esc(a)}">${esc(a)}</option>`).join('')}</select></label>
      <div class="project-grants">${Object.keys(kinds).map(key=>`<label>
        <input type="checkbox" name="permissions" value="${key}">${label(kinds,key)}</label>`).join('')}</div>
      ${hint(t('保存会替换该成员的项目权限。导出还需对应的数据或模型权限。','Saving replaces this member’s project permissions. Export also requires access to data or models.'))}
      ${submit(t('保存权限','Save permissions'))}</form>`;
    return (catalog.accounts.length?form:hint(t('请先在用户管理中添加或启用成员。','Add or enable a member in User management first.')))+
      people.map(m=>`<div class="project-row"><div><strong>${esc(m.username)}</strong>${hint(grants(m.permissions))}</div>
        ${catalog.accounts.includes(m.username)?btn('edit',t('编辑','Edit'),m.username):''}
        ${btn('revoke',t('移除成员','Remove member'),m.username,'danger')}</div>`).join('');
  }
  function selectMember(name){
    const form=root.querySelector('[data-write=grant]');
    form.elements.username.value=name;
    const selected=people.find(m=>m.username===name)?.permissions||[];
    for(const box of form.querySelectorAll('[name=permissions]')){
      box.checked=selected.includes(box.value);
      box.setCustomValidity('');
    }
    form.elements.username.focus();
  }
  function details(){
    const fields={name:['名称','Name'],algorithm:['算法','Algorithm'],status:['状态','Status'],samples:['样本数','Samples'],
      task:['任务','Task'],bytes:['字节','Bytes'],created:['创建时间','Created'],accuracy:['准确率','Accuracy'],
      rmse:['均方根误差','RMSE'],mae:['平均绝对误差','MAE']};
    const statuses={queued:['排队中','Queued'],running:['运行中','Running'],done:['已完成','Completed'],
      failed:['失败','Failed'],cancelled:['已取消','Cancelled']};
    const table=item.columns?.length?`<div class="table-wrap" tabindex="0"><table>
      <caption>${t('样本预览','Sample preview')}</caption><thead><tr>${item.columns.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${item.rows.map(row=>`<tr>${row.map(cell=>`<td>${esc(cell)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:'';
    const download=['data','model'].includes(item.kind)&&can(project,item.kind)&&can(project,'export')?
      `<a class="btn small" download href="${esc(itemURL(project.id,item.id))}/download">${icon('download')}${t('下载','Download')}</a>`:'';
    let controls='';
    if(project.personal){
      const targets=catalog.projects.filter(p=>!p.personal&&can(p,item.kind));
      controls=targets.length?`<form data-write="share" class="project-line">
        <label>${t('共享到团队项目','Share with team')}<select required name="project_id"><option value=""></option>${options(targets)}</select></label>
        ${submit(t('共享资源','Share item'))}</form>`:hint(t('暂无可共享的团队项目。','No eligible team projects.'));
    }else{
      if(item.kind==='data'&&can(project,'data')&&can(project,'train'))controls=`<form data-write="train">
        <label class="field">${t('分类算法','Classification algorithm')}<select name="algorithm">
          ${option('ridge_classifier','岭分类器','Ridge classifier')}
          ${option('random_forest','随机森林','Random forest')}</select></label>
        ${allocationFields('team')}
        ${hint(t('使用最后一列作为分类标签，任务提交到当前团队项目。','The last column is the class label. The job runs in this team project.'))}
        ${submit(t('提交训练','Submit training'))}</form>`;
      if(item.can_cancel)controls+=btn('cancel',t('取消训练','Cancel training'),'','danger');
      if(catalog.admin&&item.removable)controls+=btn('remove',item.team_run?t('删除项目任务','Delete team job'):
        t('移出项目','Remove from project'),'','danger');
    }
    return `<div class="project-row"><span class="badge">${label(kinds,item.kind)}</span><strong>${esc(item.name)}</strong>${download}</div>
      ${item.fields.map(f=>`<div class="keyval"><span>${label(fields,f.label)}</span><b>${f.label==='status'?label(statuses,f.value):esc(f.value)}</b></div>`).join('')}
      ${item.resources?`<div class="keyval"><span>${t('资源配额','Resource allocation')}</span><b>${esc(allocationSummary(item.resources))}</b></div>`:''}
      ${table}${controls}`;
  }

  function audit({events,alerts,retention_days,next_before}){
    const actions={
      'project.create':'创建项目','project.grant':'设置权限','project.revoke':'撤销权限','project.share':'共享资源',
      'project.remove':'移出项目','project.train':'提交训练','project.cancel':'取消训练','pipeline.change':'订单流程变更',
      'sft.train':'批准 LoRA 训练','sft.compare':'批准 LoRA 独立对比','sft.cancel':'取消 LoRA 作业',
      'sft.archive':'归档 LoRA 适配器','sft.restore':'恢复 LoRA 适配器',
      'sft.serve':'批准本机试用','sft.promote':'切换至 LoRA','sft.rollback':'回退至基座','sft.stop':'停止本机试用',
      'member.create':'添加成员','member.enable':'启用成员','member.disable':'停用成员',
      'model.egress':'模型外发','model.update':'更新模型','experiment.run':'发起实验','experiment.cancel':'取消实验',
      'experiment.delete':'删除实验','data.export':'导出数据','model.export':'导出模型','report.export':'导出报告',
      'writeback.request':'申请写回','writeback.approve':'批准写回','writeback.reject':'拒绝写回','writeback.reconcile':'核对写回','writeback.result':'写回结果',
      'annotation.create':'分派标注','annotation.label':'提交标注','annotation.review':'复核标注',
      'source.query':'保存查询','source.preview':'预览来源','source.probe':'只读检查','source.rotate':'轮换凭据','data.transform':'发布处理方案','data.import':'保存项目表','data.delete':'删除数据','model.delete':'删除模型','report.delete':'删除报告','agent.approve':'批准申请',
      'agent.reject':'拒绝申请','deployment.change':'变更部署','alert.open':'触发告警','alert.recover':'告警恢复'
    };
    const results={success:'成功',denied:'无权操作',failed:'失败',pending:'待处理',approved:'已批准',rejected:'已拒绝',unknown:'未知'};
    const codes={training_offline:['训练服务离线','Training service offline'],low_disk:['磁盘空间不足','Low disk space'],
      etl_failures:['同一海豚流程连续失败','Repeated workflow failures'],etl_overdue:['海豚批次超过一小时未交付','Workflow delivery overdue by an hour'],
      etl_backlog:['待交付批次积压','Workflow backlog'],repeated_failures:['训练连续失败','Repeated training failures']};
    const eventName=(map,key)=>Object.hasOwn(map,key)?t(map[key],key.replace('.',' ')):esc(key);
    const time=at=>esc(new Date(at).toLocaleString(uiLocale()));
    const activeAlerts=view==='workspace'?`<h3>${t('当前告警','Active alerts')}</h3>`+(alerts.map(a=>
      `<div class="note warn">${label(codes,a.code)} · ${t('开始于','Since')} ${time(a.since)}</div>`).join('')||
      hint(t('当前没有告警。','No active alerts.'))):'';
    const log=events.map(e=>`<details><summary>
      <span>${eventName(actions,e.action)} · ${e.action.startsWith('alert.')?label(codes,e.target):eventName(results,e.result)}</span>
      <small>${time(e.at)} · ${esc(e.actor)}</small></summary>
      <div>${t('主体编号','Subject ID')} · ${esc(e.subject_id||'—')}</div>
      <div>${t('项目编号','Project ID')} · ${esc(e.project||'—')}</div>
      <div>${t('目标','Target')} · ${label(codes,e.target||'—')}</div>
      <div>${t('版本','Version')} · ${esc(e.version||'—')}</div>
      ${e.before.length||e.after.length?`<div>${t('变更','Change')} · ${grants(e.before)} → ${grants(e.after)}</div>`:''}</details>`).join('');
    return `${activeAlerts}<h3>${t('操作记录','Activity log')}</h3>
      ${hint(t('保留天数','Retention in days')+' · '+fmt(retention_days))}
      ${log||hint(t('暂无记录。','No events.'))}
      ${next_before?btn('older',t('更早的记录','Older events'),next_before):''}`;
  }

  // All navigations replace the old content before reading, including failures.
  async function load(next=initial,pid='',id='',write=null){
    if(busy||!active())return;
    busy=true;
    catalog=project=item=people=null;
    root.innerHTML=`<p role="status">${write?t('正在提交…','Submitting…'):t('正在读取…','Loading…')}</p>`;
    let saved=false,probe,preview;
    try{
      if(write){
        const endpoint='/api/projects/'+write.action;
        const result=write.form?await submitLocalOnce(write.form,endpoint,write.action,write.body):await api(endpoint,write.body);
        if(write.action==='annotations'){
          id=result.version_id||result.id;
          saved=true;
        }else if(write.action==='knowledge/rag'){
          id=result.id;
          saved=true;
        }else if(write.action==='graphs/publish'){
          id=Object.values(result.outputs)[0];
          saved=true;
        }else if(['sources/snapshot','sql/publish'].includes(write.action)){
          id=result.version_id;
          saved=true;
        }else if(write.action==='sources/probe'){
          probe={id:write.body.source,version:write.body.version,metadata:result.metadata};
        }else if(write.action==='etl'){
          if(write.body.action==='preview')preview=result;
          if(write.body.action==='register'){next='assets';id=result.version_id;saved=true;}
        }else saved=true;
        if(write.action==='questions'){
          if(active())scenarioEditor(result);
          return;
        }
        pid=result.project_id||pid;
      }
      if(!active())return;
      const snapshot=await listing();
      if(!active())return;
      catalog=snapshot;
      view=next;
      let content,recipeOptions,focusVersion,sqlOptions;
      if(view!=='workspace'){
        project=pid?catalog.projects.find(p=>p.id===pid):catalog.projects.find(p=>p.personal);
        if(!project)return changed();
        pid=project.id;
      }
      if(view==='workspace'||view==='audit'){
        const params=new URLSearchParams();
        if(view==='audit')params.set('project',pid);
        if(id)params.set('before',id);
        const log=await api('/api/audit'+(params.size?'?'+params:''));
        content=audit(log);
      }else if(view==='blind'){
        const result=await api('/api/projects/blind',{action:'list',project_id:pid,revision:project.revision});
        content=blindBallots(t,btn,catalog.admin,result.items);
      }else if(view==='pipelines'){
        recipeOptions=await api('/api/projects/pipelines',{project_id:pid,revision:project.revision,action:'list'});
        content='<div id="project-pipelines"></div>';
      }else if(view==='serve-model'){
        recipeOptions=await api('/api/projects/serving',{project_id:pid,revision:project.revision,action:'status'});
        content=btn('models',t('返回模型版本','Back to models'))+'<div id="project-serving"></div>';
      }else if(view==='models'){
        const {groups}=await api(url(pid)+'/models');
        content=projectModelBoard(t,btn,project,groups);
      }else if(view==='usage'){
        const report=await api(url(pid)+'/usage'+(id?'?'+id:''));
        if(report.revision!==project.revision)return changed();
        content=projectUsage(t,report,new URLSearchParams(id));
      }else if(view==='logs'){
        recipeOptions=await api(url(pid)+'/nodes');
        if(recipeOptions.revision!==project.revision)return changed();
        content='<div id="project-logs"></div>';
      }else if(view==='nodes'){
        const inventory=await api(url(pid)+'/nodes');
        if(inventory.revision!==project.revision)return changed();
        content=projectNodes(t,inventory,pid);
      }else if(view==='tasks'){
        const history=await api(url(pid)+'/tasks');
        if(history.revision!==project.revision)return changed();
        content=projectTasks(t,btn,history);
      }else if(view==='etl'){
        etlCatalog=await api(url(pid)+'/etl');
        if(etlCatalog.revision!==project.revision)return changed();
        content=projectWorkflows(t,btn,project,etlCatalog,preview);
      }else if(view==='sql'){
        sqlOptions=await api(url(pid)+'/sql');
        if(sqlOptions.revision!==project.revision)return changed();
        sourceList=(await api(url(pid)+'/sources')).sources.filter(s=>s.connector==='postgres');
        content=sourceList.length?'<div id="project-sql"></div>':hint(t('暂无可用的 PostgreSQL 连接。','No PostgreSQL connections available.'));
      }else if(view==='sources'){
        sourceList=(await api(url(pid)+'/sources')).sources;
        content=projectSources(t,btn,project,sourceList,probe);
      }else if(view==='controls'){
        retention=await api(url(pid)+'/files/'+id+'/controls');
        content=projectRetention(t,btn,retention);
      }else if(view==='forecast'){
        recipeOptions=await api(url(pid)+'/files/'+id+'/columns');
        content=btn('assets',t('返回版本目录','Back to versions'))+'<div id="project-forecast"></div>';
      }else if(view==='quality'){
        const q=await api(url(pid)+'/files/'+id+'/quality');
        content=btn('assets',t('返回版本目录','Back to versions'))+'<p>'+t('版本编号','Version ID')+' · '+esc(q.version_id)+'</p>'+projectQuality(t,q);
      }else if(view==='questions'){
        content=projectQuestionForm(t,id,await api(url(pid)+'/files/'+id+'/columns'));
      }else if(view==='dataset'){
        content=projectDatasetForm(t,option,id,await api(url(pid)+'/files/'+id+'/columns'));
      }else if(view==='rag'){
        recipeOptions=await api(url(pid)+'/rag/'+id);
        content='<div id="project-rag"></div>';
      }else if(view==='writeback'){
        const info=await api('/api/projects/writeback',{action:'list',project_id:pid,revision:project.revision});
        const sources=info.targets.length?(await api(url(pid)+'/assets')).assets.filter(x=>['table','derived'].includes(x.kind)&&!x.expires&&!x.restricted_download):[];
        recipeOptions={info,sources};
        content='<div id="project-writeback"></div>';
      }else if(view==='annotations'){
        const info=await api('/api/projects/annotations',{project_id:pid,revision:project.revision,action:id?'read':'list',id});
        const sources=!id&&info.manager?(await api(url(pid)+'/recipes')).sources:[];
        recipeOptions={info,sources};
        content='<div id="project-annotations"></div>';
      }else if(view==='knowledge'){
        recipeOptions=await api(url(pid)+'/knowledge');
        if(recipeOptions.revision!==project.revision)return changed();
        content='<div id="project-knowledge"></div>';
      }else if(view==='graphs'){
        recipeOptions=await api(url(pid)+'/graphs');
        if(recipeOptions.revision!==project.revision)return changed();
        content='<div id="project-graphs"></div>';
      }else if(view==='recipes'){
        recipeOptions=await api(url(pid)+'/recipes');
        content='<div id="project-recipes"></div>';
      }else if(view==='upload'){
        content=projectUploadForm(t,project);
      }else if(view==='assets'){
        const index=await api(url(pid)+'/assets');
        content=versions(index);
        if(id&&index.assets.some(a=>a.version_id===id))focusVersion=id;
        if(trace){
          const target=index.assets.find(a=>a.kind===trace.kind&&a.native_id===trace.id);
          trace=null;
          if(target)focusVersion=target.version_id;
          else content=hint(t('此报告不在当前项目中或已删除。','This report is outside this project or was removed.'))+content;
        }
      }else if(view==='create'){
        content=`<form data-write="create" autocomplete="off"><label class="field">${t('团队项目名称','Team project name')}
          <input required name="name" maxlength="60"></label>${submit(t('创建项目','Create project'))}</form>`;
      }else if(view==='detail'){
        item=await api(itemURL(pid,id));
        content=details();
      }else{
        const data=await api(url(pid));
        people=data.members;
        content=view==='members'?members():items(data.items);
      }
      if(!active()||!await verify(snapshot))return;
      root.innerHTML=toolbar()+(saved?`<p class="project-saved" role="status">${t('操作已完成','Changes saved')}</p>`:'')+content;
      if(root.querySelector('#team-resources'))syncAllocation('team',false,null,item.resource_limits);
      if(view==='sources'&&sourceList.length&&can(project,'source_use')&&can(project,'data')){
        bindSourceSelection(root,t,project,sourceList,async()=>active()&&await verify(snapshot),
          body=>load('etl',pid,'',{action:'etl',body}),
          body=>load('assets',pid,'',{action:'sources/snapshot',body}));
      }
      if(view==='sql'&&sourceList.length)bindProjectSQL(root,t,project,sourceList,sqlOptions.queries,
        async()=>active()&&await verify(snapshot),body=>load('assets',pid,'',{action:'sql/publish',body}));
      if(view==='logs')bindNodeLogs(root,t,pid,recipeOptions,()=>active()&&catalog===snapshot);
      if(view==='usage')bindUsageFilter(root,params=>load('usage',pid,params));
      if(view==='tasks')bindTaskSearch(root);
      if(view==='pipelines')bindProjectPipelines(root,t,project,recipeOptions,async()=>active()&&await verify(snapshot),()=>load('pipelines',pid));
      if(view==='serve-model')bindProjectServing(root,t,project,id,recipeOptions,catalog.admin,async()=>active()&&await verify(snapshot));
      if(view==='forecast')bindProjectForecast(root,t,project,id,recipeOptions,async()=>active()&&await verify(snapshot));
      const evaluateRag=body=>load('rag',pid,'',{action:'knowledge/rag',body:{project_id:pid,revision:project.revision,...body}});
      if(view==='rag')bindRagReport(root,t,btn,recipeOptions,evaluateRag);
      if(view==='knowledge'){
        bindKnowledge(root,t,project,recipeOptions,
          async()=>active()&&await verify(snapshot),body=>load('knowledge',pid,'',{action:'knowledge/build',body}));
        if(can(project,'evaluate')&&recipeOptions.indexes.length)bindRagCases(root,t,evaluateRag);
      }
      if(view==='writeback')bindProjectWriteback(root,t,project,recipeOptions,async()=>active()&&await verify(snapshot),body=>
        load('writeback',pid,'',{action:'writeback',body:{...body,project_id:pid,revision:project.revision}}));
      if(view==='annotations')bindProjectAnnotations(root,t,recipeOptions,body=>
        load(body.action==='publish'?'assets':'annotations',pid,'',{action:'annotations',body:{...body,project_id:pid,revision:project.revision}}));
      if(view==='graphs')bindProjectGraphs(root,t,project,recipeOptions,
        async()=>active()&&await verify(snapshot),body=>load('assets',pid,'',{action:'graphs/publish',body}));
      if(view==='recipes')bindProjectRecipes(root,t,project,recipeOptions,
        async()=>active()&&await verify(snapshot),body=>load('assets',project.id,'',{action:'recipes/publish',body}));
      if(view==='upload')bindProjectUpload(root,t,project,async()=>active()&&await verify(snapshot),
        body=>load('assets',project.id,'',{action:'files/save',body}));
      dialog.scrollTop=0;
      (root.querySelector('[name=name]')||root).focus({preventScroll:true});
      if(focusVersion)focusAsset(focusVersion);
      if(view==='etl'&&id)root.querySelector('[data-run="'+CSS.escape(id)+'"]')?.focus();
    }catch(error){
      if(!active())return;
      if(saved)clear(t('已提交，读取最新记录失败，请刷新。','Saved. Reload to see the latest records.'));
      else if(write&&error.unknown)clear(t('提交结果未知。重新读取并核对记录后再决定是否重试。','Submission status unknown. Check the records before trying again.'));
      else{
        const messages={
          '只读检查失败，请核对连接、凭据、表字段和只读权限。':'Read-only check failed. Check the connection, credential, columns and read-only permissions.',
          '连接或允许范围已变化，请重新核对。':'Connection or scope changed. Review the current version.',
          '会话已变更，请重新登录。':'Your session changed. Sign in again.',
          '账号正在更新，请核对版本后重试。':'Account update in progress. Check the current version before retrying.',
          '所选字段不允许此用途。':'Field policies do not permit this use.',
          '下游依赖已变化或仍占用版本，请重新核对。':'Dependencies changed or are still active. Check again.',
          '训练与独立测试之间存在相同实体或样本，请重新划分。':'Training and test sets overlap. Choose a different partition.',
          '所选分区没有样本。':'No rows match this partition.',
          '项目名称已存在。':'This project name is already in use.',
          '同名表已更新，请刷新并核对版本。':'This table changed. Refresh and check the latest version.',
          '项目文件版本或字节配额不足。':'This project has reached the file count or storage limit.',
          '文件或保存目标已变化，请重新预览。':'The file or project changed. Preview it again.',
          '请输入 1–60 个字符的项目名称。':'Enter a project name with 1–60 characters.',
          '请先启动支持项目任务的训练服务':'Start a training service that supports team jobs first.',
          '项目已更新，请重新读取。':'The project has changed. Reload to continue.',
          '项目不可用或权限已变更，请重新读取。':'This project is unavailable or access has changed. Reload to continue.'
        };
        const fallback=error.message.includes('派生')?'Check the selected columns and row limit. Publish a derived table first.':'Check permissions and input, then reload.';
        clear(t(error.message,Object.hasOwn(messages,error.message)?messages[error.message]:fallback));
      }
    }finally{busy=false;}
  }

  function save(action,fields={},target=project){
    const body=action==='create'?fields:{project_id:target.id,revision:target.revision,...fields};
    load(['grant','revoke'].includes(action)?'members':'items','','',{action,body});
  }
  const revokeWarning=()=>projectText('撤销权限可能移除相关共享资源并停止训练。','Revoking access may remove shared items and stop training.');
  function focusAsset(id){
    const target=root.querySelector('#version-'+CSS.escape(id));
    if(!target)return;
    root.querySelector('#asset-kind').value='';
    for(const row of root.querySelectorAll('details[data-kind]'))row.hidden=false;
    target.open=true;
    target.querySelector('summary').focus();
    target.scrollIntoView({block:'nearest'});
  }
  root.onclick=async event=>{
    if(event.target.closest('[data-project-report]')){
      if(!event.ctrlKey&&!event.metaKey&&!event.shiftKey)closeModal();
      return;
    }
    const button=event.target.closest('[data-project]');
    if(!button||busy||!active())return;
    const {project:op,id}=button.dataset;
    if(op==='stop-compute'){
      if(confirm(projectText('取消这次本地计算并丢弃未保存的结果？','Cancel this computation and discard unsaved results?'))){
        load('tasks',project.id,'',{action:'tasks/cancel',body:{project_id:project.id,id}});
      }
      return;
    }
    if(op.startsWith('flow-')){
      const body=projectWorkflowAction(button,project,etlCatalog);
      if(body)load('etl',project.id,'',{action:'etl',body});
      return;
    }
    if(op==='probe'||op==='rotate'){
      const source=sourceList.find(s=>s.id===id);
      if(!source)return;
      if(op==='rotate'&&!confirm(projectSourceName(source,sourceList)+'\n'+projectText('验证并启用下一版已批准的凭据？旧连接版本将失效。','Check and activate the next approved credential? The old connection version will expire.')))return;
      const body={project_id:project.id,revision:project.revision,source:id,version:source.version};
      return load('sources',project.id,'',{action:'sources/'+op,body});
    }
    if(op==='cleanup'||op==='retire'){
      const one=op==='retire';
      if(one&&retention?.version!==id)return;
      const note=one?projectText('永久清除此版本和所列关联数据？','Permanently remove this version and the listed dependent data?'):
        projectText('永久清除此项目全部已到期版本？','Permanently remove all expired versions in this project?');
      if(confirm(note)){
        const body={project_id:project.id,revision:project.revision,confirmed:true};
        if(one)Object.assign(body,{version:id,proof:retention.proof});
        load('assets',project.id,'',{action:op,body});
      }
      return;
    }
    if(op==='verify'){
      button.disabled=true;
      api(url(project.id)+'/recipes/'+id+'/verify').then(()=>{
        button.innerHTML=t('复算一致','Output verified');
      }).catch(()=>{
        button.innerHTML=t('无法核实，请刷新','Unable to verify. Reload.');
      });
      return;
    }
    if(op==='parent'||op==='related')return focusAsset(id);
    if(op.startsWith('vote-')||op==='blind-reveal'||op==='blind-remove'){
      const voting=op.startsWith('vote-');
      const note=voting?projectText('确认本次选择？提交后不可修改。','Confirm your choice? It cannot be changed.'):
        op==='blind-reveal'?projectText('结束盲评并公开模型身份和统计？','Close the review and reveal identities and totals?'):
        projectText('永久删除本轮盲评和所有选票？','Permanently delete this review and all votes?');
      if(confirm(note)){
        const body={project_id:project.id,revision:project.revision,id,action:voting?'vote':op.slice(6)};
        if(voting)body.choice=op.slice(5);
        return load('blind',project.id,'',{action:'blind',body});
      }
      return;
    }
    if(op==='open-dialogue'){dialog.close();await dialogueWorkspace(id);return;}
    if(op==='model-job'){dialog.close();location.hash='jobs/'+id;return;}
    if(op==='repeat-model'){
      dialog.close();
      studioConfirm(projectText('复现配置','Reproduce settings'),
        projectText('用原始数据版本和选定的模型参数重新训练一次。自动选模只复现获胜配置。','Train once with the original dataset and fitted settings. AutoML uses the winning configuration.'),
        projectText('提交训练','Submit training'),()=>submitTrainingReference({reproduce:id}));
      return;
    }
    if(op==='team-config'){
      const [key,algorithm]=id.split('-');
      await load('detail',project.id,key);
      const choice=root.querySelector('[data-write=train] [name=algorithm]');
      if(choice)choice.value=algorithm;
      return;
    }
    if(op==='keep-model'||op==='forget-model'){
      const keep=op==='keep-model';
      if(!keep&&!confirm(projectText('永久移除单独保留的副本？已删除的训练任务无法恢复。','Remove the independent copy permanently? Deleted jobs cannot be restored.')))return;
      const body={action:keep?'keep':'forget',project_id:project.id,revision:project.revision,id};
      return load('models',project.id,'',{action:'models',body});
    }
    if(op==='open-assessment')return assessmentCenter(id);
    if(op==='reset')return load();
    if(op==='refresh')return load(['dataset','questions','quality','controls','forecast'].includes(view)?'assets':view,project?.id,item?.id);
    if(op==='older')return load(view,project?.id,id);
    if(op==='edit')return selectMember(id);
    if(op==='revoke'){
      if(confirm(projectText(`从「${project.name}」移除成员「${id}」？`,`Remove ${id} from ${project.name}? `)+revokeWarning()))save(op,{username:id});
    }else if(op==='remove'){
      const note=item.team_run?projectText(`永久删除项目任务「${item.name}」和相关模型？`,`Permanently delete team job “${item.name}” and its model?`):
        projectText(`将「${item.name}」移出项目？保留个人原件，相关训练将停止。`,`Remove “${item.name}” from this project? The personal copy stays. Related training will stop.`);
      if(confirm(note+(item.retained?projectText('已保留的模型版本仍可使用。','The kept version remains available.') :'')))save(op,{item_id:item.id});
    }else if(op==='cancel'){
      if(confirm(projectText(`取消训练「${item.name}」？`,`Cancel training “${item.name}”?`)))save(op,{item_id:item.id});
    }else load(op,project.id,id);
  };
  root.onchange=event=>{
    const el=event.target;
    if(el.id==='asset-kind'){
      for(const row of root.querySelectorAll('details[data-kind]'))row.hidden=!!el.value&&row.dataset.kind!==el.value;
    }
    if(el.id==='project-select'){
      const selected=catalog.projects.find(p=>p.id===el.value);
      load(view==='upload'&&selected&&can(selected,'data')?'upload':'items',el.value);
    }
    if(el.name==='columns'){
      const keys=el.form.querySelectorAll('[name=columns]:checked');
      el.form.querySelector('[type=submit]').disabled=!keys.length||keys.length>40;
    }
    if(el.name==='username')selectMember(el.value);
    if(el.name==='permissions')root.querySelector('[name=permissions]').setCustomValidity('');
  };
  root.onsubmit=event=>{
    event.preventDefault();
    if(busy||!active())return;
    const form=event.target,action=form.dataset.write,data=new FormData(form);
    if(action==='questions'){
      const body={project_id:project.id,revision:project.revision,source:data.get('source'),
        title:data.get('name').trim(),brief:data.get('brief').trim(),quantity:6,columns:data.getAll('columns')};
      load('assets',project.id,'',{action,body,form});
    }
    if(action==='dataset'){
      const {binColumn,binCount,...values}=Object.fromEntries(data);
      const body={...values,features:data.getAll('features'),project_id:project.id,revision:project.revision};
      if(binColumn)body.bins={[binColumn]:Number(binCount)};
      load('assets',project.id,'',{action,body,form});
    }
    if(action==='create')save(action,{name:data.get('name').trim()});
    if(action==='grant'){
      const username=data.get('username'),permissions=data.getAll('permissions');
      if(!permissions.length){
        form.querySelector('[name=permissions]').setCustomValidity(projectText('请至少选择一个权限。','Select at least one permission.'));
        form.reportValidity();
        return;
      }
      const old=people.find(m=>m.username===username);
      if(old?.permissions.some(p=>!permissions.includes(p))&&!confirm(revokeWarning()))return;
      save(action,{username,permissions});
    }
    if(action==='share'){
      const target=catalog.projects.find(p=>p.id===data.get('project_id'));
      if(target&&confirm(projectText(`将「${item.name}」共享给「${target.name}」中有权限的成员？`,`Share “${item.name}” with authorized members of “${target.name}”?`)))save(action,{item_id:item.id},target);
    }
    if(action==='train'){
      const algorithm=data.get('algorithm'),name=form.elements.algorithm.selectedOptions[0].text;
      if(confirm(projectText(`在「${project.name}」提交${name}训练？将使用「${item.name}」的最后一列作为标签。`,`Submit ${name} training in “${project.name}” using the last column of “${item.name}” as labels?`))){
        save(action,{item_id:item.id,algorithm,...requestedResources('team',false),submission_id:crypto.randomUUID().replaceAll('-','')});
      }
    }
  };
  load();
}
