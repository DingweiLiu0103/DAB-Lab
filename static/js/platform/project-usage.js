function projectUsage(t,report,filter){
  const {totals:u,entries,training}=report;
  const unknown=t('未知','Unknown');
  const amount=n=>n==null?unknown:'$'+n.toFixed(8);
  const seconds=n=>n==null?unknown:fmt(n)+' s';
  const item=(label,value)=>`<dt>${label}</dt><dd>${value}</dd>`;
  const hasCpu=entries.some(r=>r.kind==='cpu');
  const names={cpu:['CPU 节点','CPU node'],diagnosis:['辅助诊断','Diagnosis'],training:['训练','Training'],dataset:['训练数据','Training data'],file:['项目表','Project table'],
    derived:['派生表','Derived table'],model:['保留模型','Retained model'],reservation:['未核对的预留调用','Unreconciled reservations'],
    evaluation:['评测','Evaluation'],dialogue:['多轮对话','Dialogue'],judge:['裁判','Judge'],benchmark:['压测','Benchmark'],probe:['端点探测','Probe'],rollout:['私有端点发布','Private rollout']};
  const usage=r=>r.unknown_cost_calls||r.incomplete?unknown+' · '+t('已知部分','Known portion')+' '+amount(r.known_cost||0):amount(r.known_cost||0);
  const calls=r=>fmt(r.calls||0)+(r.incomplete?' + ?':'');
  return `<form id="usage-filter" class="project-line">
    <label>${t('成员','Member')}<select name="member"><option value="">${projectText('全部','All')}</option>
      ${report.members.map(m=>`<option value="${esc(m)}" ${m===filter.get('member')?'selected':''}>${esc(m)}</option>`).join('')}</select></label>
    <label>${t('起始日','Start')}<input type="date" name="start" value="${esc(filter.get('start')||'')}"></label>
    <label>${t('截止日','End')}<input type="date" name="end" value="${esc(filter.get('end')||'')}"></label>
    <button class="btn small" type="submit">${t('筛选','Filter')}</button></form>
    <p class="helper">${t('按创建日（UTC）筛选现存记录。存储为当前业务文件和训练数据字节数。调用费用按记录单价估算，不含未知部分。','Filter retained records by creation day (UTC). Storage counts current file and training payloads. Costs use recorded prices and exclude unknown amounts.')}</p>
    ${training?'':'<p>'+t('训练库未接入，仅统计工作台数据。','Training storage unavailable. Workspace data only.')+'</p>'}
    <dl id="usage-summary">
      ${item(hasCpu?t('计算尝试','Compute attempts'):t('训练尝试','Training attempts'),training||hasCpu?fmt(u.attempts):unknown)}
      ${['cpu','gpu'].map(k=>item(k.toUpperCase(),training||hasCpu?seconds(u[k+'_seconds'])+(u[k+'_seconds']==null?' · '+t('已上报','Reported')+' '+seconds(u['known_'+k]):''):unknown)).join('')}
      ${item(t('存储字节数','Stored bytes'),fmt(u.bytes))}
      ${item(t('模型调用及预留','Calls and reservations'),calls(u))}
      ${item(t('估算费用','Estimated cost'),usage(u))}
      ${item(t('费用未知的调用','Unpriced calls'),fmt(u.unknown_cost_calls)+(u.incomplete?' + ?':''))}
    </dl>
    <h3>${t('明细','Details')} · ${fmt(entries.length)}</h3>
    <div id="usage-detail">${entries.map((r,i)=>`<details data-kind="${r.kind}" ${i>=40?'hidden':''}>
      <summary>${t(...names[r.kind])} · ${esc(r.member)} · ${esc(r.created.slice(0,10))} · ${esc(r.status)}</summary>
      <dl>${item('ID',esc(r.id))}${r.batch?item(t('批次','Batch'),esc(r.batch)):''}
        ${r.bytes!=null?item(t('字节数','Bytes'),fmt(r.bytes)):''}
        ${r.attempts?item('CPU',seconds(r.cpu_seconds))+item('GPU',seconds(r.gpu_seconds)):''}
        ${r.calls||r.incomplete?item(t('模型调用及预留','Calls and reservations'),calls(r))+item(t('估算费用','Estimated cost'),usage(r)):''}</dl>
      </details>`).join('')||t('所选范围没有记录。','No records in this range.')}</div>
    ${entries.length>40?`<button id="usage-more" class="btn small">${t('显示更多','Show more')}</button>`:''}`;
}

function bindUsageFilter(root,load){
  const form=root.querySelector('#usage-filter');
  form.onsubmit=e=>{
    e.preventDefault();
    load(new URLSearchParams(new FormData(form)).toString());
  };
  const more=root.querySelector('#usage-more');
  if(more)more.onclick=()=>{
    const remaining=[...root.querySelectorAll('#usage-detail details[hidden]')];
    for(const row of remaining.slice(0,40))row.hidden=false;
    more.hidden=remaining.length<=40;
  };
}
