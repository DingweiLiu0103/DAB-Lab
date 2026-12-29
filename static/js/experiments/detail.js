function modelComparison(e,c) {
  if (e.models.length < 2) return '';
  return `<section class="panel"><div class="panel-head"><h2>模型对比</h2><small>基线：${esc(e.models[0].name)}</small></div><div class="table-wrap"><table class="model-comparison"><thead><tr><th>模型</th><th class="numeric">Pass@1</th><th class="numeric">已评分 / 已运行</th><th class="numeric">Token</th><th class="numeric">耗时</th></tr></thead><tbody>${c.models.map(m => `<tr><td>${esc(m.model_name)}</td><td class="numeric" data-label="Pass@1">${pct(m.pass1)}</td><td class="numeric" data-label="已评分 / 已运行">${m.scored} / ${m.completed}</td><td class="numeric" data-label="Token">${m.usage_known===false?'未知':fmt(m.tokens)}</td><td class="numeric" data-label="耗时">${secondsText(m.seconds)}</td></tr>`).join('')}</tbody></table></div>${c.pairs.map(p => `<div class="paired-result"><b>${esc(p.candidate)} − ${esc(p.baseline)}</b><p>${p.delta == null ? '暂无配对结果' : `${(p.delta*100).toFixed(1)} 个百分点`}<span class="muted"> · ${p.paired_questions} 道配对题 · 95% 区间：${p.ci95 ? p.ci95.map(n => (n*100).toFixed(1)).join(' ~ ') + ' 个百分点' : '样本不足'}</span></p></div>`).join('')}</section>`;
}
function resultsPanel(e) {
  const results = e.results.filter(r => `${r.task_id} ${r.grading?.filename||''} ${r.question} ${r.model_name}`.toLowerCase().includes(ui.resultSearch.trim().toLowerCase()) &&
    (ui.resultFilter === 'all' || (ui.resultFilter === 'differs' ? differsFromOfficial(r) : ui.resultFilter === 'failed' ? r.passed === false || r.status === 'failed' : r.passed == null)));
  const differences=e.results.filter(differsFromOfficial).length;
  const countFailed = e.results.filter(r => r.passed === false || r.status === 'failed').length;
  return `<section class="panel trial-list"><div class="filters">${filterButtons([['all',`全部 ${e.results.length}`],['failed',`未通过 ${countFailed}`],['unscored','未评分'],...(differences?[['differs',`复核分歧 ${differences}`]]:[])],ui.resultFilter,'result-filter')}
    <input id="result-search" class="search" type="search" placeholder="搜索题目或模型" aria-label="搜索题目或模型" value="${esc(ui.resultSearch)}"></div>
    ${results.length ? `<div class="table-wrap"><table><thead><tr><th>题目</th>${e.models.length > 1 ? '<th>模型</th>' : ''}<th>结果</th><th>答案</th><th class="numeric">耗时</th><th></th></tr></thead><tbody>${results.slice().reverse().map(r => `<tr><td><button class="text-btn row-title" data-action="trace" data-id="${r.id}">${esc(r.grading?.filename||r.task_id)}${e.config.repeats > 1 ? ` · #${r.repeat+1}` : ''}</button><div class="subline">${esc(r.dataset_name)}</div></td>${e.models.length > 1 ? `<td class="trial-model">${esc([r.model_name,r.model_version].filter(Boolean).join(' · '))}</td>` : ''}<td class="trial-state">${resultLabel(r)}${r.grading?.fields&&r.passed!=null?`<div class="subline">${Object.values(r.grading.fields).filter(f=>f.passed).length} / ${Object.keys(r.grading.fields).length} 项正确</div>`:''}${differsFromOfficial(r)?'<div class="subline">复核分歧</div>':''}</td><td class="answer-cell"><span class="answer-preview" title="${esc(r.error || json(r.answer))}">${esc(r.error || (r.answer == null ? '—' : typeof r.answer === 'string' ? r.answer : JSON.stringify(r.answer)))}</span></td><td class="numeric">${secondsText(r.seconds)}</td><td>${action('详情','trace',r.id,'text-btn')}</td></tr>`).join('')}</tbody></table></div>` : empty(e.results.length ? '没有匹配的结果' : '暂无运行结果',e.results.length ? '调整搜索条件或切换筛选。' : liveStatus(e.status) ? '每道题完成后会自动显示。' : '实验没有完成的试验。')}
    <div class="table-foot">${results.length} 条结果${liveStatus(e.status) ? ' · 自动更新' : ''}</div></section>`;
}
function logEvents(events, prefix) {
  if (!events?.length) return empty('暂无日志','模型响应和工具调用会显示在这里。');
  return events.map((event,i) => {
    const title = event.event === 'model' ? '模型响应' : event.event === 'tool' ? event.name : event.event === 'schema' ? '读取表结构' : '运行错误';
    let content = '';
    if (event.event === 'model') {
      content = event.content ? `<pre class="sample-code">${esc(event.content)}</pre>` : '';
      if (event.tool_calls?.length) content += `<div class="log-label">工具请求</div><pre class="sample-code">${esc(json(event.tool_calls.map(c => ({name:c.function.name,arguments:c.function.arguments}))))}</pre>`;
      if (event.usage) content += `<div class="log-label">用量</div><pre class="sample-code">${esc(json(event.usage))}</pre>`;
    } else if (event.event === 'tool') {
      content = `<div class="log-label">参数</div><pre class="sample-code">${esc(json(event.arguments))}</pre><div class="log-label">结果</div><pre class="sample-code">${esc(json(event.result))}</pre>`;
    } else content = `<pre class="sample-code">${esc(event.message || json(event.result))}</pre>`;
    return `<details class="log-event ${event.event === 'error' ? 'error' : ''}" data-preserve="${esc(prefix)}-${i}"><summary>${i+1}. ${esc(title)}<span class="log-time">${event.time ? new Date(event.time).toLocaleTimeString(uiLocale()) : ''}</span></summary><div class="log-content">${content || '<span class="muted">无文本输出</span>'}</div></details>`;
  }).join('');
}
// Keep only the selected historical trace in this tab. A late response must
// never replace the user's newer choice or open a modal in another experiment.
let selectedTrace=null;
function traceFor(e,row){
  if(row.trace!==undefined)return {record:row};
  if(selectedTrace?.row===row)return selectedTrace;
  const entry=selectedTrace={row};
  const {dataset_id,task_id,model_id,repeat}=row;
  entry.loading=api('/api/reports/trial',{experiment_id:e.id,dataset_id,task_id,model_id,repeat}).then(data=>{
    if(data.missing||data.id!==row.id)throw Error('运行记录与所选试验不符。');
    entry.record={...row,trace:data.trace||[]};
  }).catch(error=>{entry.error=error.message;}).finally(()=>{
    if(selectedTrace===entry&&detail?.id===e.id&&ui.detailTab==='logs'&&ui.selectedLog===row.id&&!$('#dialog').open)render();
  });
  return entry;
}
function historyLog(e,row){
  const entry=traceFor(e,row);
  if(entry.error)return `<div class="note warn">${esc(entry.error)} ${action('重试','retry-log',row.id,'text-btn')}</div>`;
  if(!entry.record)return '<p class="helper" role="status">正在读取本次运行日志…</p>';
  return logEvents(entry.record.trace,row.id);
}
function selectLog(id){
  ui.selectedLog=id;
  render();
  if(!detail.results.some(row=>row.id===id)&&liveStatus(detail.status))refresh();
}
function logsPanel(e) {
  if (!liveStatus(e.status) && e.results.length && !e.results.some(r=>r.id===ui.selectedLog)) ui.selectedLog = e.results[e.results.length-1].id;
  const options = e.results.map(r => `<option value="${r.id}" ${ui.selectedLog === r.id ? 'selected' : ''}>${esc(r.dataset_name)} · ${esc(r.task_id)} · ${esc(r.model_name)} · 第 ${r.repeat+1} 次</option>`).join('');
  const selected = e.results.find(r => r.id === ui.selectedLog);
  const live = !selected;
  const running=e.live_trials||[];
  const current=running.find(t=>t.id===ui.selectedLog)||running[0]||e.current;
  const streams=running.map(t=>`<option value="${esc(t.id)}" ${live&&current===t?'selected':''}>${esc(t.dataset)} · ${esc(t.task)} · ${esc(t.model)} · 第 ${t.repeat} 次（运行中）</option>`).join('');
  return `<section class="panel"><div class="panel-head"><h2>${live ? '当前运行' : '执行日志'}</h2><select id="log-selection" class="search" aria-label="选择运行日志">${streams||(liveStatus(e.status) || !e.results.length ? '<option value="">当前运行</option>' : '')}${options}</select></div><div class="panel-body">
    ${live && current ? `<p class="helper">${esc(current.model)} · ${esc(current.task)} · 第 ${current.repeat} 次</p>` : ''}
    ${live?logEvents(current?.trace||e.live_trace,current?.id||'live'):historyLog(e,selected)}</div></section>`;
}
function configPanel(e) {
  return `${showOcrPrompt(savedOcrPrompt(e.manifest))}<div class="config-grid"><section class="panel"><div class="panel-head"><h2>运行参数</h2></div><div class="panel-body">${keyval('架构',arch[e.config.architecture])}${keyval('思考模式',thinkingLabel(e.config)+(e.config.thinking_api==='auto'?' · 按供应商适配':e.config.thinking_api==='direct'?' · enable_thinking':e.config.thinking_api==='template'?' · chat_template_kwargs':''))}${e.config.thinking_params?e.models.map(m=>keyval(esc(m.model)+' 等级参数',esc(json(e.config.thinking_params[m.id])))).join(''):''}${keyval('重复次数',e.config.repeats)}${keyval('并发数',e.config.concurrency||1)}${keyval('Python 沙箱',e.config.python_tool?'已启用':'未启用')}${keyval('Temperature',e.config.temperature)}${keyval('最大响应 token',fmt(e.config.max_tokens))}${['react','plan'].includes(e.config.architecture)?keyval('循环轮数上限',e.config.max_steps==null?'不限轮数':fmt(e.config.max_steps)+' 轮'):''}${keyval('单题超时',e.config.trial_timeout+' s')}${e.config.max_batch_calls?keyval('批次调用次数上限',fmt(e.config.max_batch_calls)):''}${e.config.max_trial_tokens?keyval('单次试验 Token 停止线',fmt(e.config.max_trial_tokens)):''}${keyval('累计费用',e.stats.cost == null ? '未知（缺少单价或用量）' : '$'+e.stats.cost.toFixed(5))}</div></section>
    <section class="panel"><div class="panel-head"><h2>数据与协议</h2>${action('完整快照','manifest','','text-btn')}</div><div class="panel-body">${e.manifest.datasets.map(d => keyval(d.name,`<span class="mono">${esc(d.revision || '未指定')}</span><div class="subline">${d.tasks.length} 题${d.source === 'demo' ? ' · 自测' : d.source === 'dab-official' ? ' · 官方题目' : ''}</div>`)).join('')}${keyval('评分',e.grading_kind==='official-dab'?'固定版本官方验证器':e.grading_kind==='invoice'?'发票字段规范化匹配':'自定义评分')}${keyval('协议',esc(e.manifest.protocol))}${keyval('配置指纹',`<span class="mono">${e.protocol_hash.slice(0,16)}</span>`)}</div></section></div>`;
}
function officialScope(e) {
  const scope=e.question_scope;
  return scope?esc(scope.label+' · '+scope.questions+' 题 · '+scope.hints):'DAB 选题';
}
function detailPage(e,c) {
  if(e.grading_kind==='benchmark')return benchmarkPage(e);
  const ocr=e.grading_kind==='invoice'&&e.manifest.protocol!=='invoice-zh-v1';
  const live = liveStatus(e.status), single = e.models.length === 1;
  const controls = `<a class="btn ghost" href="#experiments">返回</a><a class="btn" href="${reportHref(e)}">查看报告</a>${e.status==='interrupted'?action('继续运行','resume',e.id,'btn primary'):''}${live ? `<button class="btn danger" data-action="cancel" data-id="${e.id}" ${e.cancel_requested ? 'disabled' : ''}>${e.cancel_requested ? '正在取消…' : '取消运行'}</button>` : action('复跑','clone')}${e.prompt_version?action(projectLabel('提示词对照','Prompt comparison'),'prompt-comparison'):''}
    <details class="dropdown" data-preserve="export-menu"><summary class="btn">导出</summary><div class="dropdown-menu"><a href="/api/experiments/${e.id}/export">完整 JSON</a><a href="/api/experiments/${e.id}/csv">结果 CSV</a></div></details>`;
  const origin=e.diagnostic?`<div class="failure-replay"><span>诊断复跑 · 来源</span>${e.diagnostic.experiment_ids.map(id=>{
    const prior=state.experiments.find(x=>x.id===id);
    return prior?`<a href="#experiments/${encodeURIComponent(id)}">${esc(prior.name)}</a>`:'<small>原实验已移除</small>';
  }).join('')}</div>`:'';
  return heading(e.name,controls) + origin + `<div class="detail-meta">${badge(e.status)}<span class="arch-label" title="${esc(archHelp[e.config.architecture])}" data-arch="${esc(e.config.architecture)}">${arch[e.config.architecture]}${thinkingSuffix(e.config)}</span><span>${single?esc(modelLabel(e.models[0])):e.models.length+' 个模型'} · 每题 ${e.config.repeats} 次 · ${live?'当前并发 '+fmt(e.active_count)+' / ':'并发数 '}${e.config.concurrency||1}</span><span>${date(e.created_at)}</span>${e.grading_kind==='official-dab'?`<span class="badge plain">${officialScope(e)} · 官方判分</span>`:e.manifest.datasets.some(d => d.source === 'demo') ? '<span class="badge demo">自测数据</span>' : ''}</div>
    ${live && e.waiting_for?.length?`<div class="note">已保存当前成绩，等待 ${e.waiting_for.length} 组数据就绪后继续。 <a href="#datasets">查看${names.datasets}</a></div>`:''}
    ${e.config.max_batch_calls?`<div class="failure-replay"><span>批次调用额度</span>已占用 ${e.batch_calls==null?'未知':fmt(e.batch_calls)} / ${fmt(e.config.max_batch_calls)} 次${live?' · 本实验在途 '+fmt((e.live_trials||[]).filter(t=>t.request_active).length)+' 次':''}</div>`:''}
    ${e.error ? `<div class="note error">${esc(e.error)}</div>` : ''}
    ${ocr?ocrSummary(ocrModels(e),e.results):`<div class="metrics">${metric('已完成',`${fmt(e.stats.completed)}<small>/ ${e.total}</small>`,e.current ? `${esc(e.current.dataset?.replace(/^DAB · /,'').split('（')[0]||e.current.model)} · ${esc(e.current.task)}` : `${e.stats.scored} 次已评分`)}${metric(single ? 'Pass@1' : '参与模型',single ? pct(e.stats.pass1) : e.models.length,live ? '运行中，分数为临时结果' : e.manifest.datasets.some(d => d.source === 'demo') ? '非正式 DAB 成绩' : '按数据集等权平均')}${metric('Token',e.stats.usage_known===false?'未知':fmt(e.stats.tokens))}${metric('累计耗时',secondsValue(e.stats.seconds)+'<small>s</small>')}</div>`}
    ${e.performance && Object.keys(e.performance).length ? `<section class="panel">${performanceTable(e.models.map(m=>({...m,performance:e.performance[m.id]})))}</section>`:''}
    <div class="tabs" aria-label="实验详情">${[['results','结果'],['logs','日志'],['config','配置']].map(([id,label]) => `<button class="tab ${ui.detailTab === id ? 'active' : ''}" id="detail-tab-${id}" data-action="detail-tab" data-id="${id}" aria-pressed="${ui.detailTab === id}">${label}</button>`).join('')}</div>
    ${ui.detailTab==='results'?failureReplay(e):''}
    ${ui.detailTab === 'results' ? ocr?ocrReview(e.results):modelComparison(e,c)+resultsPanel(e) : ui.detailTab === 'logs' ? logsPanel(e) : configPanel(e)}`;
}

function differsFromOfficial(r) {
  return typeof r.strict_passed==='boolean' && typeof r.official_passed==='boolean' && r.strict_passed!==r.official_passed;
}
function officialGrading(r) {
  if (r.grading?.kind!=='official-dab' && typeof r.official_passed!=='boolean') return '';
  const graded=b=>b==null?'未评分':b?'通过':'未通过';
  return `<details class="log-event" open><summary>官方判分</summary><div class="log-content">
    ${keyval('官方验证器 · 主指标',graded(r.official_passed))}
    ${typeof r.strict_passed==='boolean'?keyval('严格复核 · 辅助',graded(r.strict_passed)):''}
    ${differsFromOfficial(r)?'<p class="note warn">两种判定不一致。通过率按官方验证器计算。严格复核只接受单值，附加说明、单位或输出对象可能导致分歧。</p>':''}
    ${r.grading?.reason?`<p>${esc(r.grading.reason)}</p>`:''}
    ${r.grading?.validator_path?`<div class="subline">${esc(r.grading.validator_path)} · ${esc(r.grading.commit?.slice(0,12))}</div>`:''}
  </div></details>`;
}
async function showTrace(id) {
  const requested=route;
  let r=detail?.results.find(x=>x.id===id)||reportView.ocrTrials?.find(x=>x.id===id);if(!r)return;
  if(detail&&r.trace===undefined){
    if(selectedTrace?.error)selectedTrace=null;
    const entry=traceFor(detail,r);
    await entry.loading;
    if(requested!==route||selectedTrace!==entry||locking)return;
    if(entry.error)throw Error(entry.error);
    r=entry.record;
  }
  traceData=r;
  modal(r.task_id+' · '+[r.model_name,r.model_version].filter(Boolean).join(' · '),`<div class="trace-meta">${resultLabel(r)}<span>${secondsText(r.seconds)}</span><span>${r.usage_known===false?'用量未知':fmt(r.tokens)+' token'}</span>${r.thinking_mode?`<span>${thinkingLabel(r)} · 推理 Token ${r.reasoning_tokens==null?'—':fmt(r.reasoning_tokens)}</span>`:''}${r.tags?.length?`<span>${esc((r.tags.includes('official-dab')?questionTags(r.tags,shortDataset(r.dataset_name)):r.tags).join(' · '))}</span>`:''}${action('复制 JSON','copy-trace','','text-btn')}${reviewableAnswers(detail,r).length?action(projectLabel('裁判评分','Model judge'),'judge',r.id)+action(projectLabel('多人盲评','Blind review'),'blind',r.id):''}</div>${r.grading_kind==='invoice'?showOcrPrompt(r.ocrPrompt||savedOcrPrompt(detail?.manifest)):`<p class="trace-intro">${esc(r.question)}</p>`}${r.error?`<div class="note error">${esc(r.error)}</div>`:''}
    ${r.grading_kind==='invoice'?invoiceResult(r):''}
    ${r.validation_error?`<div class="note error">判分异常：${esc(r.validation_error)}</div>`:''}${officialGrading(r)}<details class="log-event" open><summary>最终答案</summary><div class="log-content"><pre class="sample-code">${esc(json(r.answer))}</pre></div></details>${logEvents(r.trace,r.id)}`);
}
