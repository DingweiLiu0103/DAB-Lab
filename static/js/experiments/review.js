// The shortcut only proposes a specific snapshot. The question bank remains
// authoritative for filters, task subsets, architectures and invoice prompts.
function suggestedTasks(group){
  if(group.id==='demo-retail')return ['revenue'];
  return group.source==='invoice'?quickSample(group):group.tasks.map(t=>t.id);
}
function runShortcuts(bank){
  const recent=new Set(state.recent_dataset_ids||[]);
  const available=bank.groups.filter(d=>d.ready&&d.count&&d.id!=='demo-retail');
  const candidates=rankDatasets(available).filter(d=>recent.has(d.id)||['text','table','custom','invoice'].includes(d.source)).slice(0,2);
  const demo=bank.groups.find(d=>d.ready&&d.id==='demo-retail'&&d.tasks.some(t=>t.id==='revenue'));
  if(demo)candidates.push(demo);
  if(!candidates.length)return '';
  const suggestions=candidates.map(d=>{
    const ids=suggestedTasks(d);
    const hint=d===demo?'示例 · 仅自测':recent.has(d.id)?'最近使用':sourceNames[d.source];
    const version=d.source==='plain'?' · 无提示':d.source==='official'?' · 带提示':scenarioRevision(state.datasets.find(item=>item.id===d.id));
    return `<button type="button" data-pick-bank="${esc(d.id)}" aria-pressed="false">
      <strong>${esc(d.name)}</strong><small>${esc(hint+version)} · ${ids.length||d.count} 题</small>
    </button>`;
  });
  return `<div class="run-suggestions"><div class="form-section">选择题集<button class="text-btn" type="button" data-run-fix="[data-bank-source][aria-pressed=true]">全部题集与选题${icon('right')}</button></div>
    <div class="suggestions" role="group" aria-label="快速选题">${suggestions.join('')}</div></div>`;
}
function bindRunShortcuts(form,bank,picker){
  const choices=[...form.querySelectorAll('[data-pick-bank]')].map(button=>{
    const group=bank.groups.find(d=>d.id===button.dataset.pickBank);
    const ids=suggestedTasks(group);
    button.onclick=()=>{
      if(button.getAttribute('aria-pressed')==='true')return;
      const preset=$('#scope-preset');
      if(preset)preset.value='';
      const revision=state.datasets.find(d=>d.id===group.id)?.revision;
      picker.restore(group.source,[{id:group.id,revision,ids}]);
    };
    return {button,group,ids};
  });
  return selected=>{
    for(const {button,group,ids} of choices){
      const matches=selected.length===1&&selected[0].id===group.id&&ids.length===selected[0].ids.length&&ids.every((id,i)=>selected[0].ids[i]===id);
      button.setAttribute('aria-pressed',String(matches));
    }
  };
}

function runReview(form,plan){
  const box=document.createElement('dialog');
  box.className='run-review';
  box.setAttribute('aria-labelledby','review-heading');
  const {models,sets,limit,attempts,count,repeats,baseline,source,shortfall,author}=plan;
  const compare=models.length>1;
  const method=plan.architectures.map(key=>arch[key]||key).join(' / ');
  const settings=[method,plan.parallel>1?'最多 '+fmt(plan.parallel)+' 路并发':'串行',plan.thinking].filter(Boolean).join(' · ');
  const summary=compare?'核对模型对比':plan.compareThinking?'核对思考模式对比':'核对单模型试跑';
  const details=source==='invoice'?'整份票据将发往所选模型接口。':source==='table'?'题目和表结构将发往所选接口。使用智能体时也可能发送查询结果。':
    source==='demo'?'仅用于自测流程，不计入官方成绩。':'所选题目会发送到模型接口，可能产生费用。';
  box.innerHTML=`<div class="dialog-top"><h2 id="review-heading">${summary}</h2></div>
    <div class="review-body"><h3>${esc(form.elements.name.value)}</h3>
      <dl>${models.map(m=>`<div><dt>${compare?(m.id===baseline?'基线':'对比'):'模型'}</dt><dd>${esc(modelLabel(m))}${m.model!==modelLabel(m)?' · '+esc(m.model):''}</dd></div>`).join('')}
      ${sets.map(s=>`<div><dt>题集</dt><dd>${esc(s.name)} · ${s.count} 题</dd></div>`).join('')}</dl>
      <p>${count} 题 · 每题 ${repeats} 次 · ${fmt(attempts)} 次试验</p>
      ${plan.changes?.length?`<p class="helper">与原批次不同 · ${esc(plan.changes.join('、'))}</p>`:''}
      <p class="helper">${esc(plan.thinking||'')} · 每次输出上限 ${fmt(plan.maxTokens)} Token</p><strong>${esc(limit)}</strong>
      <details class="helper"><summary>评测方式与用量</summary><p>${esc(settings)}</p>
        ${plan.output==null?'未设置总输出上限。':'按单次上限计算，最多输出 '+fmt(plan.output)+' Token。'}输入量和实际费用取决于题目、工具和模型计价。</details>
      <p class="helper">${details}${author?' 部分模型参与了出题，请留意独立性。':''}</p>
      ${shortfall?`<p class="error">调用额度不足，至少 ${shortfall} 次试验无法调用模型。请返回调整或确认接受不完整结果。</p>`:''}
    </div><div class="form-actions"><button class="btn ghost" type="button" autofocus>返回修改</button><button class="btn primary" type="button">${shortfall?'仍按原上限运行':'确认运行'}</button></div>`;
  form.after(box);
  box.addEventListener('close',()=>box.remove(),{once:true});
  box.querySelector('.ghost').onclick=()=>box.close();
  box.querySelector('.primary').onclick=()=>{
    if(!box.open||modalBusy)return;
    box.close();
    plan.submit();
  };
  box.showModal();
}
