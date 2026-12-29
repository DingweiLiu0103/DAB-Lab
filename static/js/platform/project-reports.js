// Use the same project-filtered snapshot for both directions of navigation.
function projectReportLinks(t,btn,assets){
  const byVersion=new Map(assets.map(a=>[a.version_id,a])),related=new Map();
  const titles={
    dialogue:['多轮对话','Multi-turn dialogue'],rag:['RAG 评测','RAG evaluation'],validation:['模型验证','Validation'],assessment:['独立测试','Independent test'],
    evaluation:['模型评测','Evaluation'],benchmark:['并发压测','Load test'],
    retest:['补题复测','Retest'],shared:['共享摘要','Shared summary']
  };
  const basis={
    dialogue:['核对提示词、轮次与检查目标。','Check prompt, turns and targets.'],
    rag:['仅比较相同索引、题目、参考位置及检索结果。','Compare only identical indexes, cases, references and retrieved evidence.'],
    validation:['比较前核对训练数据、划分和任务口径。','Compare only after checking training data, split and task.'],
    assessment:['在评估中心核对测试集、行序、目标和样本重叠。','Check the test set, row order, target and overlap in the assessment center.'],
    evaluation:['按同一题目快照、协议和判分规则核对。','Check the question snapshot, protocol and grading rules.'],
    benchmark:['按并发设置核对吞吐量和延迟。','Check throughput and latency at the same concurrency.'],
    retest:['原报告仅对条件一致的未变题计算差值。','The report compares unchanged questions under matching conditions.'],
    shared:['按当前授权显示共享摘要。','Only the authorized summary is available.']
  };
  for(const a of assets){
    if(!a.report)continue;
    const visited=new Set([a.version_id]),todo=[...a.parents];
    while(todo.length){
      const id=todo.pop(),parent=byVersion.get(id);
      if(!parent||visited.has(id))continue;
      visited.add(id);
      if(!related.has(id))related.set(id,[]);
      related.get(id).push(a);
      todo.push(...parent.parents);
    }
  }
  const digest=value=>value?esc(value):t('未知','Unknown');
  function facts(a){
    const r=a.report;
    if(!r)return '';
    const title=t(...titles[r.kind]);
    const source=(label,values)=>values?.length?`<dt>${label}</dt><dd>${values.map(v=>esc(v.name)+' · '+esc(v.version.slice(0,12))).join('<br>')}</dd>`:'';
    let open;
    if(r.kind==='dialogue')open=btn('open-dialogue',title,a.native_id);
    else if(r.kind==='rag')open=btn('rag',title,a.native_id);
    else if(r.kind==='shared')open=btn('detail',title,a.native_id);
    else if(r.kind==='assessment')open=btn('open-assessment',title,a.native_id);
    else {
      const href=r.kind==='validation'?'#validation/'+encodeURIComponent(a.native_id):
        reportHref({id:a.native_id,batch_id:r.batch_id,grading_kind:r.kind});
      open=`<a class="btn small" data-project-report href="${esc(href)}">${title} ${icon('right')}</a>`;
    }
    return `<dl>${source(t('评测输入','Evaluation inputs'),r.inputs)}${source(t('模型连接','Model connections'),r.models)}
      ${'input' in r?`<dt>${t('输入摘要','Input digest')}</dt><dd>${digest(r.input)}</dd>`:''}
      ${'model' in r?`<dt>${t('模型摘要','Model digest')}</dt><dd>${digest(r.model)}</dd>`:''}
      <dt>${t('可比依据','Comparison criteria')}</dt><dd>${t(...basis[r.kind])}</dd></dl>${open}`;
  }
  return a=>{
    const matches=related.get(a.version_id);
    const links=matches?.map(r=>btn('related',t(...titles[r.report.kind])+' · '+esc(r.name)+' · '+r.version_id.slice(0,8),r.version_id));
    return facts(a)+(links?`<div class="project-row">${t('关联报告','Related reports')}${links.join(' ')}</div>`:'');
  };
}
