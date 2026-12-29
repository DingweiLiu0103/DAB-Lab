const deltaText = n => n==null ? '—' : (n>0?'+':'')+(n*100).toFixed(1);
const moneyText = n => n==null ? '—' : '$'+Number(n).toFixed(5);
const amountText = n => n==null ? '—' : fmt(n);

function reportTable(columns,rows,footer='',matrix=false) {
  return `<div class="table-wrap" tabindex="0" role="region" aria-label="${esc(columns.slice(0,2).join(' · '))}"><table class="report-table${matrix?'':' report-stack'}"><thead><tr>${columns.map((col,i)=>`<th scope="col" class="${i?'numeric':''}">${esc(col)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(cells=>`<tr>${cells.map((cell,i)=>`<td class="${i?'numeric':''}" data-label="${esc(columns[i])}">${cell}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${footer?`<div class="table-foot">${esc(footer)}</div>`:''}`;
}
function reportModel(m) {
  const baseline=m.model_id===reportView.result.baseline_id && reportView.result.groups.some(g=>g.models.some(a=>a.model_id!==m.model_id));
  const label=modelLabel(m);
  return `<div class="report-model">${esc(label)}${baseline?' <span class="badge">基线</span>':''}</div>${m.model && m.model!==label?`<div class="subline">${esc(m.model)}</div>`:''}`;
}
function retestSummary(report,runs) {
  if(!report.retest?.length)return '';
  const notices=[],rows=[];
  function score(item){
    return item.questions?`<b>${pct(item.pass1)}</b><div class="subline">${fmt(item.scored)} / ${fmt(item.questions)} 题</div>`:'—';
  }
  for(const row of report.retest){
    if(row.unavailable){
      notices.push(row.dataset+' · 未能核对已发布的题集版本，无法拆分。');
      continue;
    }
    const run=runs.find(e=>e.id===row.experiment_id);
    const model=run?.models.find(m=>m.id===row.model_id);
    const {same,changed,added}=row.groups,p=row.paired;
    const label=`<b>${esc(model?modelLabel(model):row.model_id)}</b>
      <div class="subline">${esc(row.dataset)} · ${esc(arch[run?.config.architecture]||'')}${run?thinkingSuffix(run.config):''}</div>
      <div class="subline">${esc(row.original_revision)} → ${esc(row.revision)}</div>`;
    const paired=p.reason?`<span class="subline">${esc(p.reason)}</span>`:
      `<b>${deltaText(p.delta)} 个百分点</b><div class="subline">${fmt(p.questions)} 题 · ${pct(p.before)} → ${pct(p.after)}</div>
      ${p.budget_changed?'<div class="subline">批次调用上限已调整</div>':''}`;
    rows.push([label,score(same),score(changed),score(added),paired]);
  }
  const note='Pass@1 下方为完整判分题数 / 本次选题数。按题干匹配，其余同编号替换计入改题。分差只计算原实验与本次都完整判分的未变题。';
  return `<section class="panel retest-summary"><div class="panel-head"><h2>补题复测 <small>原题与新题分开看</small></h2></div>
    ${rows.length?reportTable(['模型与题集','未变题','改题','新增题','原题分差'],rows,note):''}
    ${reportWarnings(notices)}</section>`;
}
function reportOverview(group) {
  const strict=group.grading_kind==='official-dab' && group.models.some(m=>m.strict_scored);
  const repeat=group.models.some(m=>m.stability!=null);
  const showCounts=reportView.result.groups.length>1 || group.models.length>1;
  const keys=[...new Set(group.models.flatMap(m=>Object.keys(m.pass_at_k||{})))].filter(k=>k!=='1').sort((a,b)=>+a-+b);
  const rows=group.models.map(m=>[reportModel(m),`<span class="score">${m.pass1==null?'':`<progress aria-hidden="true" value="${m.pass1}" max="1"></progress>`}<b>${pct(m.pass1)}</b></span>${m.ci95?`<div class="subline">95% 区间 ${m.ci95.map(pct).join(' ~ ')}</div>`:''}`,
    ...keys.map(k=>pct(m.pass_at_k?.[k])),...(strict?[m.strict_scored?`${pct(m.strict_pass1)}<div class="subline">${m.strict_passed} / ${m.strict_scored} · 分歧 ${m.strict_disagreements}</div>`:'—']:[]),
    ...(repeat?[pct(m.stability)]:[]),`${m.passed} / ${m.scored}`,...(showCounts?[`${m.completed} / ${m.total}`]:[])]);
  const table=reportTable(['模型','Pass@1',...keys.map(k=>'Pass@'+k),...(strict?['严格复核（辅助）']:[]),...(repeat?['重复一致率']:[]),'通过 / 已评分',...(showCounts?['已运行 / 计划']:[])],rows);
  if (!group.pairs?.length) return table;
  const comparisons=group.pairs.map(p=>[
    `<b>${esc(modelLabel(group.models.find(m=>m.model_id===p.candidate_id)||{name:p.candidate}))} − ${esc(modelLabel(group.models.find(m=>m.model_id===p.baseline_id)||{name:p.baseline}))}</b><div class="subline">${esc(p.reason)}</div>`,deltaText(p.delta),
    p.ci95?p.ci95.map(deltaText).join(' ~ '):'—',`${fmt(p.paired_questions)}<div class="subline">${pairButtons(p,group)}</div>`,esc(decisions[p.decision]||p.decision)
  ]);
  return table+reportTable(['相对基线','差值（百分点）','95% 区间','配对题数','判定'],comparisons);
}
function performanceTable(models){
  const rows=models.filter(m=>m.performance).map(m=>{
    const p=m.performance;
    const ms=value=>value==null?'—':esc(value)+' ms';
    return [esc(modelLabel(m)),esc(p.peak),esc(p.trials_per_second),esc(p.rps),
      fmt(p.success)+' / '+fmt(p.failed),ms(p.mean_ms),
      p.output_tokens==null?'—':fmt(p.input_tokens)+' / '+fmt(p.output_tokens),
      p.output_tps==null?'—':fmt(p.output_tps),esc(p.elapsed)+' s'];
  });
  if(!rows.length)return '';
  return reportTable(['并发性能 · 模型','请求峰值并发','试验/秒','成功请求/秒','成功 / 失败','平均请求延迟','输入 / 输出 Token','输出 Token/秒','运行时长'],
    rows,'按已结束的试验统计。各模型共用实验运行时长，包含工具和判分时间。延迟只统计正常返回的调用，答错仍计为请求成功。');
}
function reportSlice(group,tab) {
  if(tab==='overview'){
    const fields=[...new Set(group.models.flatMap(m=>Object.keys(m.invoice_fields||{})))];
    const overview=reportOverview(group)+performanceTable(group.models);
    if(!fields.length)return overview;
    return overview+reportTable(['字段准确率',...fields],group.models.map(m=>[reportModel(m),...fields.map(k=>{
      const f=m.invoice_fields?.[k];
      return f?.scored ? pct(f.passed/f.scored)+' · '+f.passed+' / '+f.scored : '—';
    })]));
  }
  if(tab==='costs') return reportTable(['模型','平均耗时','平均 token','平均推理 Token','总 token','平均费用','总费用'],
    group.models.map(m=>[reportModel(m),secondsText(m.avg_seconds),amountText(m.avg_tokens),amountText(m.avg_reasoning_tokens),amountText(m.tokens),moneyText(m.avg_cost),moneyText(m.cost)]));
  if(tab==='failures') return reportTable(['模型','工具出错 / 调用','工具错误率','判分异常','失败分类与次数'],
    group.models.map(m=>[reportModel(m),`${fmt(m.tool_errors)} / ${fmt(m.tool_calls)}${m.tools?.length?`<details class="report-tools" data-preserve="tools-${esc(m.experiment_id)}-${esc(m.model_id)}"><summary>各工具</summary>${m.tools.map(t=>`<div class="subline">${esc(t.name)} · ${t.errors} / ${t.calls}</div>`).join('')}</details>`:''}`,pct(m.tool_error_rate),fmt(m.validation_errors),
      Object.entries(m.failures||{}).map(([k,v])=>esc(k)+' × '+fmt(v)).join('<br>')||'—']));
  const datasetTags=new Set((group.scope||[]).map(d=>shortDataset(d.name)));
  const labels=Array.from(new Set(group.models.flatMap(m=>(m[tab]||[]).map(row=>row.name))))
    .filter(t=>tab!=='tags'||group.grading_kind!=='official-dab'||(!environmentTags.has(t)&&!datasetTags.has(t)));
  if(!labels.length) return '<div class="table-foot">暂无可用分类数据。</div>';
  const rows=labels.map(label=>[esc(label),...group.models.map(m=>{
    const item=m[tab]?.find(r=>r.name===label);
    return item?`${pct(item.pass1)}<div class="subline">${item.passed} / ${item.scored}</div>`:'—';
  })]);
  return reportTable([reportTabs[tab],...group.models.map(modelLabel)],rows,'',true);
}
function reportWarnings(items) {
  return items.length?`<ul>${items.map(w=>`<li>${esc(w)}</li>`).join('')}</ul>`:'';
}
// Only display a family when the backend explicitly paired every member with
// every other member. An A–B pair and an A–C pair do not imply B–C compatibility.
function architectureFamilies(report) {
  const key=(id,model)=>JSON.stringify([id,model]);
  const rows=new Map(), neighbors=new Map(), pairs=[];
  for(const group of report.groups) {
    for(const model of group.models) {
      if(model.complete===false || !model.experiment_id) continue;
      rows.set(key(model.experiment_id,model.model_id),{group,model});
    }
  }
  for(const pair of report.architecture_pairs||[]) {
    const a=key(pair.baseline_experiment_id,pair.model_id);
    const b=key(pair.candidate_experiment_id,pair.model_id);
    if(!rows.has(a) || !rows.has(b) || a===b) continue;
    if(!neighbors.has(a)) neighbors.set(a,new Map());
    if(!neighbors.has(b)) neighbors.set(b,new Map());
    neighbors.get(a).set(b,pair);
    neighbors.get(b).set(a,pair);
    pairs.push([a,b,pair]);
  }
  const order=Object.keys(arch);
  const used=new Set(), families=[];
  for(const [a,b,pair] of pairs) {
    if(used.has(pair)) continue;
    const members=[a,b];
    for(const c of neighbors.get(a).keys()) {
      if(members.every(id=>neighbors.get(id).has(c))) members.push(c);
    }
    const links=[];
    members.forEach((id,i)=>members.slice(i+1).forEach(other=>{
      const edge=neighbors.get(id).get(other);
      used.add(edge);
      links.push(edge);
    }));
    const variants=members.map(id=>rows.get(id)).sort((x,y)=>order.indexOf(x.group.architecture)-order.indexOf(y.group.architecture));
    families.push({variants,links});
  }
  return families;
}
function architectureTable(family) {
  const {variants,links}=family, {model,group}=variants[0];
  const python=new Set();
  for(const p of links) {
    if(p.baseline_python_tool) python.add(p.baseline_experiment_id);
    if(p.candidate_python_tool) python.add(p.candidate_experiment_id);
  }
  const rows=variants.map(({model:m,group:g})=>{
    const label=arch[g.architecture]||esc(g.architecture);
    const chart=m.pass1==null?'':`<progress aria-hidden="true" value="${m.pass1}" max="1"></progress>`;
    return `<tr data-arch="${esc(g.architecture)}">
      <th scope="row"><a title="${esc(archHelp[g.architecture])}" href="#experiments/${esc(m.experiment_id)}">${label}${python.has(m.experiment_id)?'<span class="subline"> + Python</span>':''}</a></th>
      <td class="arch-rate" data-title="Pass@1"><span>${chart}<b>${pct(m.pass1)}</b></span></td>
      <td data-title="重复一致率">${pct(m.stability)}</td>
      <td data-title="平均耗时">${secondsText(m.avg_seconds)}</td>
      <td data-title="平均 Token">${amountText(m.avg_tokens)}</td>
      <td data-title="通过 / 已评分">${fmt(m.passed)} <span class="muted">/ ${fmt(m.scored)}</span></td>
    </tr>`;
  });
  const differences=links.map(p=>[
    `<a href="#experiments/${esc(p.candidate_experiment_id)}">${arch[p.candidate_architecture]}</a> − <a href="#experiments/${esc(p.baseline_experiment_id)}">${arch[p.baseline_architecture]}</a>`,
    deltaText(p.delta),fmt(p.paired_questions),pairButtons(p)
  ]);
  const source=group.grading_kind==='official-dab'?'官方 DAB · ':'';
  const familyKey=variants.map(r=>r.model.experiment_id).join('-')+'-'+model.model_id;
  const explanation='只比较模型快照、题目和预算相同的样本。'+(links.some(p=>p.tools_changed)?'部分架构的可用工具也有变化，差异无法单独归因于架构。':'');
  return `<section class="panel arch-panel">
    <div class="panel-head">
      <div><h2>${esc(modelLabel(model))}</h2>${model.model && model.model!==model.model_name?`<div class="subline">${esc(model.model)}</div>`:''}</div>
      <small>${thinkingSuffix(group)?thinkingLabel(group)+' · ':''}${source}${fmt(group.question_count)} 题 · 每题 ${group.repeats} 次</small>
    </div>
    <div class="table-wrap"><table class="arch-metrics" aria-label="同一模型的架构差异">
      <thead><tr><th scope="col">架构</th><th scope="col">通过率 Pass@1</th><th scope="col">重复一致率</th>
      <th scope="col">平均耗时</th><th scope="col">平均 Token</th><th scope="col">通过 / 已评分</th></tr></thead>
      <tbody>${rows.join('')}</tbody></table></div>
    <details class="report-fold differences" data-preserve="arch-pairs-${esc(familyKey)}">
      <summary>同一模型的架构差异 <small>${links.length} 组逐题配对</small></summary>
      ${reportTable(['候选 − 基线','差值（百分点）','配对题数','胜 / 平 / 负'],differences,explanation)}
    </details>
  </section>`;
}
function reportGroup(group,runs,common) {
  const links=route.demo?[]:group.experiment_ids.map(id=>{
    const run=runs.find(e=>e.id===id);
    if (!run) return '';
    const status=run.status==='completed'||runs.length===1?'':` · ${esc(statusNames[run.status]||run.status)}（${fmt(run.stats.completed)}/${fmt(run.total)}）`;
    return `<a href="#experiments/${esc(id)}">${esc(group.experiment_ids.length===1 ? '实验详情' : run.name)}${status}</a>`;
  });
  const sources=(group.scope||[]).map(d=>{
    const name=esc(d.name||d.id),b=d.benchmark;
    if(!b)return name;
    return name+`<div class="subline" data-benchmark>
      ${uiLocale()==='en'?'Public benchmark self-test':'公共基准自测'} · ${esc(b.upstream)} / ${esc(b.task)} · ${esc(b.attribution)}
      <br>${uiLocale()==='en'?'Repository license':'仓库许可'} · ${esc(b.repository_license)} · ${esc(b.protocol)} · ${esc(b.execution)}
      <br>Git <code>${esc(b.commit)}</code><br>SHA256 <code>${esc(b.sha256)}</code></div>`;
  });
  return `<section class="panel report-group" data-arch="${esc(group.architecture)}"><div class="panel-head">
    <h2 title="${esc(archHelp[group.architecture])}">${arch[group.architecture] || esc(group.architecture)}${thinkingSuffix(group)} <small>${fmt(group.question_count)} 题${group.repeats>1?` · 每题 ${group.repeats} 次`:''}</small></h2>
    <div class="report-links"><details class="scope-list" data-preserve="scope-${esc(group.experiment_ids.join('-'))}">
      <summary>${sources.length?sources.length+' 个数据集':'评测范围'}与协议</summary>
      ${group.thinking_mode==='level'?group.models.map(m=>`<div class="subline">${esc(m.model)} · ${esc(m.thinking_param?.path)} = ${esc(JSON.stringify(m.thinking_param?.value))}</div>`).join(''):group.thinking_api?`<div class="subline">思考参数 · ${group.thinking_api==='auto'?'按供应商适配':group.thinking_api==='template'?'chat_template_kwargs.enable_thinking':'enable_thinking'}</div>`:''}
      ${group.question_scope?`<div class="subline">${esc(group.question_scope.label)} · ${esc(group.question_scope.hints)} · 验证器 ${esc(group.benchmark_commit?.slice(0,12))}</div>`:''}
      <div class="subline">并发数 ${group.budget?.concurrency||1} · 协议 <span class="mono">${esc(group.protocol_hash?.slice(0,10))}</span></div>
      ${group.budget?.max_batch_calls?`<div>批次调用上限 ${fmt(group.budget.max_batch_calls)} 次</div>`:''}
      ${group.budget?.max_trial_tokens?`<div>单次试验停止线 ${fmt(group.budget.max_trial_tokens)} Token</div>`:''}
      ${sources.map(name=>`<div>${name}</div>`).join('')}
    </details>${links.join('')}</div></div>
    ${reportSlice(group,reportView.tab)}
    ${reportWarnings((group.warnings||[]).filter(w=>!common.includes(w)))}
    </section>`;
}
