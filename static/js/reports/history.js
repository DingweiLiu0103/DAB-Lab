// A history link only carries IDs. Scores are derived from frozen runs on the server.
function historyOptions(query) {
  if(!query) return null;
  const params=new URLSearchParams(query);
  const items=params.getAll('add');
  if(!items.length) return null;
  return {group_index:Number(params.get('group')),dataset_id:params.get('ds')||'',
    ...(params.has('prompt')?{prompt_model_id:params.get('prompt')}:{}),
    selections:items.map(item=>{
      const [experiment_id,model_id]=item.split(':');
      return {experiment_id,model_id};
    })};
}
function historyHref({group_index,dataset_id,selections,prompt_model_id}) {
  const base=location.hash.split('?')[0];
  if(!selections.length)return base;
  const query=new URLSearchParams({group:group_index});
  if(dataset_id)query.set('ds',dataset_id);
  if(prompt_model_id)query.set('prompt',prompt_model_id);
  for(const row of selections)query.append('add',row.experiment_id+':'+row.model_id);
  return base+'?'+query;
}
function historyCount(rows) {
  if(!rows.length)return 0;
  const [first,...rest]=rows.map(row=>new Set(row.task_keys.map(key=>JSON.stringify(key))));
  return [...first].filter(key=>rest.every(set=>set.has(key))).length;
}
function historyRow(c,i,chosen,promptMode=false) {
  const title=[c.model,c.version].filter(Boolean).join(' · ');
  const subtitle=[c.experiment_name,date(c.created_at)].filter(Boolean).join(' · ');
  const params=[arch[c.architecture]||c.architecture,thinkingLabel(c),c.repeats+' 次/题'].join(' · ');
  return `<label class="history-choice" data-candidate="${i}">
    <input type="${promptMode?'radio':'checkbox'}" name="add" value="${i}" ${chosen?'checked':''}>
    <span><strong>${esc(title)}</strong><small>${esc(subtitle)}</small></span>
    <span title="${esc(archHelp[c.architecture])}">${esc(params)}<small class="${c.matched?'consistent':'different'}">${c.matched?'条件一致':(promptMode?'差异 · ':'仅供参考 · ')+esc(c.differences.join('、'))}</small></span>
    <span>${fmt(c.question_count)} 题</span></label>`;
}
function historyDatabases(data){
  const rows=data.external_versions||[];
  if(!rows.length)return '';
  const missing=rows.some(r=>!r.instance);
  const explanation=missing?'部分外部库未记录实例版本，请核对实际数据。':'实例版本由部署方声明，请核对实际数据。';
  return `<details class="report-method" data-preserve="history-db" ${missing?'open':''}>
    <summary>外部数据库版本 · ${explanation}</summary>
    ${rows.map(r=>`<p>${esc(r.dataset)} · ${esc(r.engine)} · 实例版本 ${esc(r.instance||'未声明')}
       · ${r.official?'题库提交号':'数据集版本'} ${esc(r.revision||'未记录')}</p>`).join('')}
    <p>题库提交号和数据集版本无法证明实际恢复的实例内容。只有题目快照和版本依据相同的题目才会配对。</p>
  </details>`;
}
function chooseHistory(promptMode=false){
  const {groups,baseline_id}=reportView.result;
  const initial=Boolean(route.history?.prompt_model_id)===promptMode?route.history:null;
  const experiment_ids=selectedRuns(state,route).map(e=>e.id);
  const activePanel=benchmarkPanels(reportView.result,architectureFamilies(reportView.result))[reportView.chartIndex];
  const activeIndex=groups.findIndex(g=>g.models.includes(activePanel?.series[0]?.model));
  const start=groups[initial?.group_index]?initial.group_index:Math.max(activeIndex,0);
  modal(promptMode?'对比 OCR 提示词':'引入历史成绩',`<form id="modal-form" class="history-form">
    <div class="history-scope">
      <label class="field">当前评测组<select id="anchor-group" ${groups.length===1?'disabled':''}>
        ${groups.map((g,i)=>`<option value="${i}" ${i===start?'selected':''}>${esc([arch[g.architecture],thinkingLabel(g),g.models.map(m=>m.model).join(' / '),g.question_count+' 题'].join(' · '))}</option>`).join('')}
      </select></label>
      <label class="field">数据集<select id="anchor-data"></select></label>
    </div>
    ${promptMode?`<label class="field">对照模型<select id="anchor-model"></select></label>
    <p class="helper">选择同一模型、版本和参数下的历史提示词 A，与当前提示词 B 对照。仅比较图片和答案一致、两边都完整判分的票据。</p>`:''}
    <div class="history-tools" hidden><input type="search" id="candidate-search" placeholder="搜索型号、版本或实验名称" aria-label="搜索型号、版本或实验名称">
      <label ${promptMode?'hidden':''}><input type="checkbox" id="matched-only"> 仅条件一致</label></div>
    <div id="candidate-list"></div>
    ${formActions(promptMode?'对比提示词':'加入报告','<div class="run-estimate" id="common-count" role="status"></div>')}
  </form>`);
  const form=$('#modal-form'), list=$('#candidate-list'), scope=$('#anchor-data'), group=$('#anchor-group');
  const submit=form.querySelector('[type=submit]'), summary=$('#common-count');
  const search=$('#candidate-search'), strict=$('#matched-only'), tools=form.querySelector('.history-tools');
  const promptModel=$('#anchor-model');
  let revision=0,candidates=[];
  const selection=()=>[...form.querySelectorAll('[name=add]:checked')].map(el=>candidates[Number(el.value)]);
  function update(){
    const rows=selection(), n=historyCount(rows);
    const warning=!promptMode && rows.some(r=>!r.matched);
    summary.textContent=rows.length?`已选 ${rows.length} 项 · ${n?'共同 '+fmt(n)+' 题':'没有共同题目'}${warning?' · 含参考成绩':''}`:promptMode?'选择一个历史版本':'最多选择 6 项';
    submit.disabled=!rows.length || !n || rows.length>6;
    for(const el of form.querySelectorAll('[name=add]'))el.disabled=!el.checked && rows.length>=6;
  }
  function filter(){
    const query=search.value.trim().toLowerCase();
    let count=0;
    for(const el of list.querySelectorAll('[data-candidate]')){
      const c=candidates[el.dataset.candidate];
      const match=(!strict.checked||c.matched) && [c.experiment_name,c.model_name,c.model,c.version].join(' ').toLowerCase().includes(query);
      el.hidden=!match;
      if(match)count++;
    }
    const empty=list.querySelector('.list-placeholder');
    if(empty)empty.hidden=!!count;
    const invisible=list.querySelectorAll('[hidden] input:checked').length;
    if(invisible)summary.textContent+='（筛选外 '+invisible+' 项）';
  }
  async function fetchList(reset){
    const group_index=Number(group.value), anchor=groups[group_index], ticket=++revision;
    if(reset){
      scope.innerHTML=(anchor.scope.length>1?'<option value="">全部数据集</option>':'')+anchor.scope.map(d=>`<option value="${esc(d.id)}">${esc(shortDataset(d.name))} · ${d.task_ids.length} 题</option>`).join('');
      if(group_index===initial?.group_index && anchor.scope.some(d=>d.id===initial.dataset_id))scope.value=initial.dataset_id;
      scope.disabled=anchor.scope.length===1;
      if(promptMode){
        promptModel.innerHTML=anchor.models.map(m=>`<option value="${esc(m.model_id)}" ${m.model_id===initial?.prompt_model_id?'selected':''}>${esc(modelLabel(m))}</option>`).join('');
      }
    }
    const dataset_id=scope.value;
    tools.hidden=true;
    search.value='';strict.checked=false;
    submit.disabled=true;summary.textContent='';
    list.innerHTML='<p class="helper">正在匹配历史实验…</p>';
    try{
      const data=await api('/api/reports/history',{experiment_ids,baseline_id,group_index,dataset_id,
        ...(promptMode?{prompt_model_id:promptModel.value}:{})});
      if(ticket!==revision || !form.isConnected)return;
      candidates=data.candidates;
      if(promptMode&&!candidates.length){
        const run=anchor.models.find(m=>m.model_id===promptModel.value);
        list.innerHTML=empty('暂无可对照的历史提示词','可以复用当前模型与题目，只修改识别要求或系统提示词，完成后在新报告中对比。',
          action('复用配置，编辑提示词','prompt-replay',run.experiment_id,'btn small'));
        return;
      }
      if(!candidates.length){
        list.innerHTML=historyDatabases(data)+empty(data.available_count?'没有其他型号的可用成绩':'当前范围还没有完整判分的题目',
          data.available_count?'只列出已完成、有同版共同题的其他型号或版本。可以换个数据集，或用同一配置测另一个模型。':'请在判分完成后再试。',
          data.available_count?action('按当前配置新建实验','history-replay',anchor.experiment_ids[0],'btn small'):'');
        return;
      }
      const prior=group_index===initial?.group_index?initial.selections:[];
      const selected=c=>prior.some(p=>p.model_id===c.model_id && p.experiment_id===c.experiment_id);
      tools.hidden=false;
      list.innerHTML=historyDatabases(data)+`<div class="history-labels"><span>模型 / 实验</span><span>评测条件</span><span>重合题数</span></div>
        <div class="history-options">${candidates.map((c,i)=>historyRow(c,i,selected(c),promptMode)).join('')}
        <div class="list-placeholder" hidden>没有符合筛选条件的记录</div></div>
        <p class="helper">当前已判分 ${data.available_count} / ${data.anchor_count} 题。只比较所有选项的共同题目，原报告保留。</p>`;
      update();
    }catch(e){
      if(ticket!==revision||!form.isConnected)return;
      list.innerHTML=empty('无法读取历史成绩',e.message,'<button type="button" class="btn small">重试</button>');
      list.querySelector('button').onclick=()=>fetchList(false);
    }
  }
  if(promptMode)promptModel.onchange=()=>fetchList(false);
  group.onchange=()=>fetchList(true);
  scope.onchange=()=>fetchList(false);
  search.oninput=strict.onchange=list.onchange=()=>{update();filter();};
  fetchList(true);
  bindForm(async()=>{
    const selections=selection().map(({experiment_id,model_id})=>({experiment_id,model_id}));
    const href=historyHref({group_index:Number(group.value),dataset_id:scope.value,selections,prompt_model_id:promptModel?.value});
    if(href===location.hash){reportView.tab='history';reportView.signature='';}
    else location.hash=href;
  });
}
function historyTable(data) {
  const group=data.group, base=group.models[0], series=plotModels(group);
  const ocr=isOcrReport({groups:[group]});
  const rows=series.map(({model:m,label})=>{
    const source=state.experiments.find(e=>e.id===m.experiment_id);
    const params=[arch[m.architecture],thinkingLabel(m),m.repeats+' 次/题'].join(' · ');
    const rest=route.history.selections.filter(r=>r.experiment_id!==m.experiment_id || r.model_id!==m.model_id);
    return [`<a class="history-name" href="#experiments/${esc(m.experiment_id)}">${esc(label)}</a>
      <div class="subline">${m.history?'历史':'本次'} · ${esc(source?.batch_name||source?.name||m.experiment_name)} · ${date(source?.created_at)}</div>`,
      esc(params)+(m.differences?.length?`<div class="subline different">仅供参考 · ${esc(m.differences.join('、'))}</div>`:''),
      ...(ocr?[ocrRate(ocrCounts(m).passed,ocrCounts(m).scored)]:[]),
      `<b>${pct(m.pass1)}</b>`,m===base?'基准':deltaText(m.pass1-base.pass1),secondsText(m.avg_seconds),amountText(m.avg_tokens),moneyText(m.avg_cost),
      m.history?`${m.questions?.length&&base.questions?.length?action('逐题对比','q-linked',JSON.stringify([base.experiment_id,m.experiment_id,m.model_id,'history']),'text-btn'):''}
        <a href="${esc(historyHref({...route.history,selections:rest}))}" aria-label="移除 ${esc(label)}">移除</a>`:''];
  });
  return reportTable(['模型 / 来源','评测条件',...(ocr?['字段准确率','整票全对率','整票差值（百分点）']:['Pass@1','差值（百分点）']),'平均耗时','平均 Token','平均费用','操作'],rows,
    '差值以首行模型为基准，仅描述共同题上的表现。');
}
function historyPanel(){
  const data=reportView.result.history;
  const clear=`<a href="${esc(location.hash.split('?')[0])}">移除全部</a>`;
  if(!data?.group)return empty('暂时无法对比',reportView.historyError||'没有共同的已评分题目。',clear);
  if(data.prompt_model_id)return promptPanel(data,clear);
  const scope=data.group.scope.map(d=>shortDataset(d.name));
  return `<div class="history-context">
    <span><strong>${esc(scope.length===1?scope[0]:scope.length+' 个数据集')}</strong> · 共同 ${data.common_count} / ${data.anchor_count} 题</span>
    ${!data.matched?'<span class="different">评测条件有差异，成绩仅供参考</span>':''}
    ${clear}</div>
    ${historyDatabases(data)}

    ${isOcrReport({groups:[data.group]})?ocrChart({groups:[data.group],historical:true,matched:data.matched}):benchmarkChart({groups:[data.group],historical:true,matched:data.matched},[])}
    ${historyTable(data)}
    <details class="report-method"><summary>共同题目与评测说明</summary>
    ${reportWarnings(data.warnings||[])}
    ${data.group.scope.map(d=>`<p>${esc(d.name)} · ${esc(d.task_ids.join('、'))}</p>`).join('')}</details>`;
}
