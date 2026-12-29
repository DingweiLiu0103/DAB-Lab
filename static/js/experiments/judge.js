function reviewableAnswers(e,row){
  if(!state.admin||route.demo||!e||e.status!=='completed'||['benchmark','vision'].includes(e.config.architecture)||
      row.status!=='completed'||row.answer==null)return [];
  return e.results.filter(r=>r.id!==row.id&&r.dataset_id===row.dataset_id&&r.task_id===row.task_id&&
    r.status==='completed'&&r.answer!=null);
}
function judgeSummary(t,review){
  const labels={done:t('评分完成','Scored'),running:t('已提交，结果待核对','Submitted, check status'),
    budget:t('达到预算停止线','Budget reached'),stopped:t('授权或快照改变','Permission or snapshot changed'),
    error:t('裁判格式异常','Invalid judge response'),unknown:t('调用结果或用量未知','Unknown response or usage')};
  const scores=review.scores?review.answers.map(({model},i)=>`<p><b>${esc(model.name)} · ${review.scores[i]} / 100</b>
    · ${t('人工分','Human')} ${review.human[i]} · ${t('裁判减人工','Judge − human')} ${review.bias[i]}
    · ${t('正序减倒序','Original − reversed')} ${review.order_delta[i]}</p>`).join(''):'';
  const details=review.calls.map(c=>`<h4>${c.reverse?t('互换顺序','Reversed order'):t('原始顺序','Original order')} · ${labels[c.status]}</h4>
    <p>${c.usage?esc(c.usage.prompt_tokens+' + '+c.usage.completion_tokens+' token · '+c.cost):'—'}</p>
    ${(c.details||[]).map((reasons,i)=>`<b>${esc(review.answers[i].model.name)}</b><ul>${reasons.map((r,j)=>
      `<li translate="no">${esc(review.dimensions[j].rule)} (${review.dimensions[j].weight}%) · ${r.score}/5 · ${esc(r.reason)}</li>`).join('')}</ul>`).join('')}`).join('');
  return `<details data-judged="${review.status}"><summary>${labels[review.status]} · ${esc(review.task)} · ${esc(review.judge.name)} · ${esc(review.judge.version)} · ${date(review.created)}</summary>
    ${scores}${details}<details><summary>${t('快照与用量','Snapshots and usage')}</summary><pre class="sample-code" translate="no">${esc(json(review))}</pre></details></details>`;
}
function openJudge(e,first){
  const peers=reviewableAnswers(e,first);
  if(!peers.length)return;
  const t=projectLabel,p=projectText;
  const choices=state.models.filter(m=>m.price_configured&&m.version&&m.has_key);
  const field=(id,zh,en,initial)=>`<label class="field">${t(zh,en)}<input id="judge-${id}" type="number" required min="0" max="100" value="${initial}"></label>`;
  const label=r=>[r.model_name,r.model_version,'#'+(r.repeat+1)].filter(Boolean).join(' · ');
  modal(p('裁判评分','Model judge'),`<div id="judge-panel" class="studio-form">
    <p>${t('裁判结果单独保存，不改变原判分。每次核对会交换两份回答的顺序。','Reviews are separate from the original grade. Each comparison uses both answer orders.')}</p>
    <p translate="no">${esc(first.question)}</p>
    <form id="judge-form" class="studio-form">
      <b translate="no">A · ${esc(label(first))}</b><pre class="sample-code" translate="no">${esc(json(first.answer))}</pre>
      <label class="field">${t('第二份回答','Second answer')}<select id="judge-peer">${peers.map((r,i)=>`<option value="${i}">B · ${esc(label(r))}</option>`).join('')}</select></label>
      <pre id="judge-answer" class="sample-code" translate="no"></pre>
      <div class="training-pair">${field('a','人工评分 A','Human score A','')}${field('b','人工评分 B','Human score B','')}</div>
      <label class="field">${t('裁判连接','Judge connection')}<select id="judge-model" required>
        ${choices.map(m=>`<option value="${esc(m.id)}">${esc(m.name+' · '+m.model+' · '+m.version)}</option>`).join('')}</select></label>
      ${choices.length?'':'<p>'+t('请在模型连接中填写版本、密钥和价格。','Set a version, key and prices for a connection.')+'</p>'}
      ${[0,1].map(i=>`<div class="training-pair"><label class="field">${t('评分标准','Criterion')} ${i+1}
        <input id="judge-rule-${i}" maxlength="160" required value="${i?p('回答清晰、自洽','Clarity and consistency'):p('符合题意且结论正确','Relevance and correctness')}"></label>
        ${field('weight-'+i,'权重 %','Weight %',i?25:75)}</div>`).join('')}
      <button class="btn" type="submit" ${choices.length?'':'disabled'}>${t('预览外发内容与费用','Preview request and cost')}</button>
    </form>
    <div id="judge-preview"></div><p role="alert" id="judge-error"></p>
    <button class="btn small" type="button" id="judge-refresh">${t('只查询已有评分','Refresh saved reviews')}</button>
    <div id="judge-history"></div></div>`);
  const root=$('#judge-panel'),form=$('#judge-form'),peer=$('#judge-peer'),preview=$('#judge-preview');
  const error=$('#judge-error'),history=$('#judge-history'),refresh=$('#judge-refresh');
  const active=()=>root.isConnected&&$('#dialog').open&&e.id===detail?.id;
  let generation=0,running=false;
  function reset(){
    generation++;preview.innerHTML='';error.textContent='';
    $('#judge-answer').textContent=json(peers[peer.selectedIndex].answer);
  }
  form.oninput=reset;
  peer.onchange=()=>{$('#judge-b').value='';reset();};
  reset();
  refresh.onclick=async()=>{
    refresh.disabled=true;
    try{
      const {reviews}=await api('/api/judge/history',{experiment:e.id});
      if(active())history.innerHTML=reviews.map(r=>judgeSummary(t,r)).join('');
    }catch(err){if(active())error.textContent=err.message;}
    finally{refresh.disabled=false;}
  };
  refresh.click();
  form.onsubmit=async event=>{
    event.preventDefault();
    if(running)return;
    reset();
    const revision=generation;
    const body={experiment:e.id,first:first.id,second:peers[peer.selectedIndex].id,judge:$('#judge-model').value,
      human:[$('#judge-a').valueAsNumber,$('#judge-b').valueAsNumber],
      dimensions:[0,1].map(i=>({rule:$('#judge-rule-'+i).value.trim(),weight:$('#judge-weight-'+i).valueAsNumber}))};
    try{
      const plan=await api('/api/judge/preview',body);
      if(!active()||revision!==generation)return;
      preview.innerHTML=`<form class="studio-form" id="judge-submit">
        <p>${t('两次调用预估费用','Estimated cost for two calls')} · <b>${plan.estimate}</b> · ${esc(plan.judge.name+' · '+plan.judge.version)}</p>
        <small>${t('按连接价格估算，实际费用可能更高。首次用量未知或剩余预算不足时停止。','Estimates use connection prices. Charges may exceed the estimate. Unknown usage or insufficient remaining budget stops the second call.')}</small>
        <details><summary>${t('查看两次完整消息','Inspect both message sets')}</summary><pre class="sample-code" translate="no">${esc(json(plan.messages))}</pre></details>
        <label class="field">${t('本次费用停止线','Spending threshold')}<input id="judge-budget" required type="number" min="${plan.estimate}" step="any" value="${plan.estimate}"></label>
        <label><input required type="checkbox" id="judge-consent"> ${t('允许将本题、两份回答和评分标准发送到上述连接。','Send this question, both answers and criteria to this connection.')}</label>
        <button class="btn primary" type="submit">${t('确认并评分','Confirm and score')}</button></form>`;
      preview.scrollIntoView({block:'nearest'});
      $('#judge-submit').onsubmit=async ev=>{
        ev.preventDefault();
        if(running||revision!==generation)return;
        const budget=$('#judge-budget').valueAsNumber;
        running=true;form.hidden=true;preview.textContent=p('评分中…','Scoring…');
        try{
          const result=await api('/api/judge/confirm',{id:plan.id,snapshot:plan.snapshot,budget,confirm:true});
          if(active()){history.innerHTML=judgeSummary(t,result);history.firstElementChild.open=true;}
        }catch(err){
          if(active()){error.textContent=err.message;refresh.click();}
        }finally{
          running=false;form.hidden=false;preview.textContent='';
          if(active())history.scrollIntoView({block:'nearest'});
        }
      };
    }catch(err){if(active()&&revision===generation)error.textContent=err.message;}
  };
}
