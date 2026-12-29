// Use the original pages for actions. Searching this snapshot never polls a remote service.
function projectTasks(t,btn,{tasks,etl_unavailable}){
  const names={cpu:['CPU 节点','CPU node'],compute:['本地计算','Local computation'],file:['项目表','Project table'],transform:['处理方案','Transformation'],import:['导入','Import'],
    train:['训练','Training'],experiment:['实验','Experiment'],benchmark:['压测','Load test'],
    batch:['批次','Batch'],assessment:['独立测试','Independent test'],etl:['海豚','Dolphin']};
  const states={unknown:['未确认','Unconfirmed'],deleted:['已删除','Deleted'],queued:['排队中','Queued'],
    running:['运行中','Running'],interrupted:['中断','Interrupted'],done:['完成','Done'],completed:['完成','Completed'],
    cancelled:['已停止','Stopped'],failed:['失败','Failed'],mixed:['状态不同','Mixed'],pending:['待接收','Pending'],
    stopping:['停止中','Stopping'],ready:['已接收','Received'],invalid:['校验失败','Invalid output'],
    paused:['已暂停','Paused'],discarded:['已丢弃','Discarded'],conflict:['冲突','Conflict']};
  const reasons={remote_failure:['海豚执行失败，请核对实例','Dolphin failed. Check the instance.'],
    not_submitted:['提交前检查失败','Preflight failed'],late_success:['停止后返回成功，结果已丢弃','Late success after stop. Result discarded.'],
    conflict:['已有同批次记录','Conflicting batch'],unconfirmed:['未确认提交，请同步原批次','Submission unconfirmed. Check the original batch.'],
    validation:['交付内容未通过校验','Delivery failed validation'],node_unverified:['节点回执未核实','Unverified node receipt'],
    columns:['列名或顺序不一致','Unexpected columns or order'],row_count:['行数超限','Row count outside limits'],
    key:['主键为空或重复','Missing or duplicate key'],mismatch:['结果与预览不符','Output differs from preview'],
    missing:['无法读取交付文件','Delivery file unavailable']};
  const label=(map,key)=>Object.hasOwn(map,key)?t(...map[key]):esc(key);
  const status=r=>'<span class="badge">'+label(states,r.status)+'</span>';
  const duration=r=>r.seconds==null?'':' · '+esc(r.seconds)+' s';
  const size=r=>(r.rows==null?'':' · '+esc(r.rows)+' '+t('行','rows'))+(r.bytes==null?'':' · '+esc(r.bytes)+' B');
  function link(r){
    if(r.kind==='compute')return btn('stop-compute',t('取消本次计算','Cancel computation'),r.id,'danger');
    if(r.unlinked||r.kind==='batch')return '';
    const title=t('查看原记录','Open record');
    if(r.team)return btn('detail',title,r.id);
    if(r.kind==='assessment')return btn('open-assessment',title,r.id);
    if(['transform','file'].includes(r.kind))return btn('assets',title,r.id);
    if(r.kind==='etl'&&!r.legacy)return btn('etl',title,r.id);
    const path={etl:'#etl',train:'#jobs/'+encodeURIComponent(r.id),import:'#training-data'}[r.kind]||
      reportHref({id:r.id,batch_id:r.batch,grading_kind:r.kind});
    return '<a class="btn small" data-project-report href="'+esc(path)+'">'+title+'</a>';
  }
  function row(r){
    const etl=r.kind==='etl';
    const detail=etl?'<p>Dolphin · '+esc(r.remote)+'　 DataForge · '+status(r)+'</p><p>'+
      t('业务日期','Business date')+' '+esc(r.date)+' · '+t('实例','Instance')+' #'+esc(r.instance??'—')+
      ' · '+t('尝试','Attempt')+' '+esc(r.attempt)+'</p>'+
      (r.reason?'<p>'+label(reasons,r.reason)+'</p>':'')+
      (r.checks?'<p>'+t('未通过交付校验次数','Failed receipt checks')+' · '+esc(r.checks)+'</p>':''):'';
    const stages=(r.stages||[]).map(s=>'<div class="project-row">'+t('压测阶段','Load stage')+' '+esc(s.stage)+
      ' · '+t('尝试次数','Attempts')+' '+esc(s.attempts??'—')+' '+status(s)+duration(s)+'</div>').join('');
    const children=(r.children||[]).map(c=>'<div class="project-row">'+(etl?
      t('节点','Node')+' '+esc(c.code)+' · v'+esc(c.version??'—')+' · #'+esc(c.instance??'—')+duration(c)+size(c):
      '<strong>'+esc(c.name)+'</strong> '+status(c)+duration(c)+link(c))+'</div>').join('');
    return '<details data-task="'+esc(r.kind)+'"><summary>'+label(names,r.kind)+' · <b>'+esc(r.name||r.id)+'</b> '+
      status(r)+'<small>'+esc(r.date||(r.created?new Date(r.created).toLocaleString(uiLocale()):''))+'</small></summary>'+
      '<div><p>'+esc(r.id)+duration(r)+size(r)+(r.completed==null?'':' · '+esc(r.completed)+' / '+esc(r.total??'—'))+'</p>'+
      (r.stopping?'<p>'+t('已申请停止','Stop requested')+'</p>':'')+detail+stages+children+
      (r.receipt?'<p>'+t('回执编号','Receipt ID')+' · '+esc(r.receipt)+'</p>':'')+link(r)+'</div></details>';
  }
  return (etl_unavailable?'<p class="note warn">'+t('暂时无法核对海豚授权','Dolphin permissions could not be verified')+'</p>':'')+
    '<div class="project-line"><label>'+t('按名称、业务日期、实例或节点筛选','Filter by name, date, instance or node')+
    '<input id="task-search" type="search" autocomplete="off"></label></div>'+
    '<p class="helper">'+t('只读查询。结果未确认时请核对原记录，避免重复提交。','Read only. Check unconfirmed records before submitting again.')+'</p>'+
    tasks.map(row).join('')+'<p id="task-empty" role="status" '+(tasks.length?'hidden':'')+'>'+t('没有匹配的任务','No matching tasks')+'</p>';
}

function bindTaskSearch(root){
  const search=root.querySelector('#task-search');
  search.oninput=()=>{
    const term=search.value.trim().toLowerCase();
    let matched=0;
    for(const row of root.querySelectorAll('[data-task]')){
      row.hidden=!row.textContent.toLowerCase().includes(term);
      if(!row.hidden)matched++;
    }
    root.querySelector('#task-empty').hidden=!!matched;
  };
}
