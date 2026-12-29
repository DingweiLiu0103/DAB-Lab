function projectSyncInfo(t,s){
  return `<div data-sync-info><p>${s.mode==='rebuild'?t('全量重建','Full rebuild'):t('增量同步','Incremental sync')} · ${t('水位','Watermark')} ${esc(s.watermark)} · UTC</p>
    <p>${t('读取','Read')} ${s.scanned} · ${t('新增','Inserted')} ${s.inserted} · ${t('更新','Updated')} ${s.updated} · ${t('删除','Removed')} ${s.removed}</p>
    <p>${t('去重键','Key')} ${esc(s.key)} · ${esc(s.stamp)} · ${t('回看小时数','Lookback hours')} ${s.hours}</p></div>`;
}
function projectObjectList(t,items){
  return `<details data-objects><summary>${t('分片清单','Object manifest')} · ${items.length}</summary>
    <dl>${items.map(i=>`<dt>${esc(i.partition)} · #${i.index} · ${esc(i.format)}</dt>
      <dd>v${esc(i.generation)} · ${i.rows} ${t('行','rows')} · ${fmt(i.size)} B<br>SHA-256 · ${esc(i.sha256)}</dd>`).join('')}</dl></details>`;
}
function projectDelivery(t,d){
  const rows=d.inputs.map(s=>{
    const period=s.period?` · ${esc(s.period.column)} ${esc(s.period.start)} – ${esc(s.period.end)}`:'';
    const join=s.join?` · ${esc(s.join.left)} = ${esc(s.join.right)}`:'';
    return `<dt>${esc(s.source)}</dt><dd>${esc(s.table)} · ${s.rows} · ${esc(s.read_at)}${period}${join}
      <br>${t('连接版本','Source version')} · ${esc(s.version)}
      <br>SHA-256 · ${esc(s.sha256)}</dd>`;
  }).join('');
  const fields=d.output.map((o,i)=>`${esc(d.inputs[o.index].source)}.${esc(o.column)} → ${esc(o.name)} · ${esc(d.types[i])}`).join('<br>');
  if(d.kind==='gcs'){
    return `<div data-delivery><h3>${t('对象存储快照','Object storage snapshot')}</h3>${projectObjectList(t,d.database.objects)}
      <dl>${rows}<dt>${t('字段来源','Field mapping')}</dt><dd>${fields}</dd>
      <dt>${t('接收时间','Received')}</dt><dd>${esc(d.received_at)}</dd></dl></div>`;
  }
  if(d.kind==='http'){
    return `<div data-delivery><h3>${t('HTTP 快照','HTTP snapshot')}</h3><dl>
      <dt>${t('页数','Pages')}</dt><dd>${d.database.pages}</dd>
      <dt>${t('唯一键','Unique key')}</dt><dd>${esc(d.database.key)}</dd>
      ${rows}<dt>${t('字段来源','Field mapping')}</dt><dd>${fields}</dd>
      <dt>${t('接收时间','Received')}</dt><dd>${esc(d.received_at)}</dd></dl></div>`;
  }
  if(d.kind==='postgres'){
    const db=d.database;
    return `<div data-delivery><h3>${t('单库快照','Database snapshot')}</h3>${db.sync?projectSyncInfo(t,db.sync):''}<dl>
      <dt>PostgreSQL</dt><dd>${esc(db.server_version)} · ${esc(db.isolation)} · ${esc(db.timezone)}</dd>
      ${rows}<dt>${t('字段来源','Field mapping')}</dt><dd>${fields}</dd>
      <dt>${t('排序列','Sort column')}</dt><dd>${esc(d.order)}</dd>
      <dt>${t('接收时间','Received')}</dt><dd>${esc(d.received_at)}</dd></dl></div>`;
  }
  return `<div data-delivery><h3>${t('海豚交付记录','Dolphin delivery')}</h3><dl>
    <dt>${t('流程与批次','Workflow and batch')}</dt><dd>${esc(d.workflow)} · v${d.workflow_version} · ${esc(d.date)} · ${esc(d.run_id)}</dd>
    <dt>${t('流程实例','Workflow instance')}</dt><dd>${esc(d.workflow_code)} · #${d.instance}</dd>
    <dt>${t('节点与实例','Task and instance')}</dt><dd>${esc(d.task)} · v${d.task_version} · #${d.task_instance}</dd>
    ${rows}<dt>${t('字段来源','Field mapping')}</dt><dd>${fields}</dd>
    <dt>${t('关联检查','Join checks')}</dt><dd>${t('重复键','Duplicate keys')} · ${d.duplicates}　${t('未匹配行','Unmatched')} · ${d.unmatched}</dd>
    <dt>${t('接收时间','Received')}</dt><dd>${esc(d.received_at)}</dd></dl></div>`;
}

// Project actions carry only a reviewed version or a project batch identifier.
function projectWorkflows(t,btn,project,{flows,runs},preview){
  const can=name=>project.permissions.includes('etl_'+name);
  const states={
    unreviewed:['待核对','Needs review'],reviewed:['待发布','Reviewed'],published:['已发布','Published'],
    withdrawn:['已停用','Withdrawn'],pending:['已提交','Submitted'],stopping:['停止中','Stopping'],
    unknown:['提交结果未知，请核对原批次','Submission unknown. Check this batch.'],running:['运行中','Running'],
    paused:['已暂停','Paused'],ready:['已接收','Received'],failed:['失败','Failed'],
    invalid:['未通过校验','Invalid output'],cancelled:['已停止','Stopped'],discarded:['已丢弃','Discarded']
  };
  const badge=state=>`<span class="badge">${Object.hasOwn(states,state)?t(...states[state]):esc(state)}</span>`;
  const intro=t('项目仅可使用管理员配置的流程。发布前核对版本，运行后手动同步原批次。','Only configured workflows are available. Review before publishing. Sync the original batch after starting.');
  if(!flows.length&&!runs.length)return `<p class="helper">${t('当前项目暂无可用流程。','No workflows available for this project.')}</p>`;
  const templates=flows.map(f=>{
    const live=f.state==='published';
    const action=(name,zh,en)=>btn('flow-'+name,t(zh,en),f.id);
    return `<div class="project-row"><div><strong>${esc(f.name)} · v${f.version}</strong> ${badge(f.state)}
      ${f.proof?`<p class="helper">${t('版本摘要','Version digest')} · ${esc(f.proof.slice(0,16))}</p>`:''}</div>
      ${!live&&can('design')?action('design','核对模板','Review template'):''}
      ${f.state==='reviewed'&&can('publish')?action('publish','发布到项目','Publish to project'):''}
      ${live&&can('publish')?action('withdraw','停用','Withdraw'):''}
      ${f.selection?`<span class="helper">${t('从数据源预览后运行','Run from the source preview')} · ${esc(f.selection.slice(0,12))}</span>`:''}
      ${live&&!f.selection&&can('run')?`<label>${t('业务日期','Business date')}<input type="date" required></label>`+action('start','运行','Run'):''}</div>`;
  }).join('');
  const batches=runs.map(r=>{
    const open=['unknown','running','pending','stopping','paused','invalid'].includes(r.state);
    return `<div class="project-row" tabindex="-1" data-run="${esc(r.id)}"><div><strong>${esc(r.workflow)} · v${r.version} · ${esc(r.date)}</strong>
      ${badge(r.state)}<p class="helper">${esc(r.id.slice(0,12))}</p></div>
      ${open&&can('run')?btn('flow-refresh',t('同步批次','Sync batch'),r.id):''}
      ${open&&r.state!=='stopping'&&can('run')&&r.can_cancel?btn('flow-cancel',t('停止','Stop'),r.id,'danger'):''}
      ${r.can_retry?btn('flow-retry',t('重新核对并重试','Recheck and retry'),r.id):''}
      ${r.can_register?btn('flow-register',t('登记到版本目录','Register project version'),r.id):''}
      ${r.state==='ready'&&r.sha256&&can('read')&&project.permissions.includes('data')?btn('flow-preview',t('脱敏预览','Masked preview'),r.id):''}</div>
      ${r.id===preview?.id?`<div class="table-wrap" tabindex="0"><table><caption>${t('脱敏预览','Masked preview')} · ${preview.rows}</caption>
        <thead><tr>${preview.columns.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${preview.sample.map(row=>`<tr>${row.map(c=>`<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:''}`;
  }).join('');
  return `<p class="helper">${intro}</p>${templates}${batches?'<h3>'+t('最近批次','Recent batches')+'</h3>'+batches:''}`;
}

function projectWorkflowAction(button,project,catalog){
  const {id}=button.dataset,action=button.dataset.project.slice(5);
  const body={project_id:project.id,revision:project.revision,action};
  let target=id.slice(0,12);
  if(['design','publish','withdraw','start'].includes(action)){
    const flow=catalog.flows.find(f=>f.id===id);
    if(!flow)return;
    target=flow.name+' · v'+flow.version;
    Object.assign(body,{workflow:id,version:flow.version});
    if(action!=='design')body.proof=flow.proof;
    if(action==='start'){
      const date=button.closest('.project-row').querySelector('input');
      if(!date.reportValidity())return;
      body.date=date.value;
      target+=' · '+date.value;
    }
  }else body.id=id;
  if(['start','retry','cancel','publish','withdraw','register'].includes(action)&&
    !confirm(project.name+' · '+target+'\n'+button.textContent+'?'))return;
  return body;
}
