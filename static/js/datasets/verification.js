// Each click checks saved questions in fresh contexts. Never write model output into a draft.
function bindVerification(doc,reviewed,update){
  const root=$('#answer-check');
  if(!root)return;
  root.replaceChildren();
  if(doc.kind!=='text'||!doc.tasks.length)return;
  const author=m=>doc.authors?.some(a=>a.id===m.id||a.model===m.model);
  const models=state.models.filter(m=>m.has_key).sort((a,b)=>Number(!!author(a))-Number(!!author(b)));
  if(!models.length)return;
  root.innerHTML=`<details><summary>独立验题 · 可选</summary>
    <p class="helper">逐题重新作答，只发送题面和输出要求。不会发送参考答案、历史对话或自动改题。结果仍需人工核对。</p>
    <div class="verify-bar"><select aria-label="验题模型">${models.map(m=>`<option value="${esc(m.id)}">${esc(modelLabel(m))}</option>`).join('')}</select>
    <button type="button" class="btn small" data-verify>开始验题</button>
    <button type="button" class="text-btn" data-restart hidden>从头验题</button></div>
    <p class="helper" data-check-info></p>
    </details><div role="status"></div><div data-conflicts></div>`;
  const select=root.querySelector('select'),start=root.querySelector('[data-verify]');
  const restart=root.querySelector('[data-restart]'),slot='verification.'+doc.id;
  const summary=root.querySelector('[role=status]'),issues=root.querySelector('[data-conflicts]');
  const info=root.querySelector('[data-check-info]'),total=doc.tasks.length;
  const active=()=>root.isConnected&&root.contains(start)&&$('#dialog').open;
  const selected=()=>models[select.selectedIndex];
  let running=false,stop=false,stale=false,states=[];
  function save(){
    const model=selected();
    // Store only a prefix of statuses. No text, model answer or human approval.
    rememberWork(slot,states.length?{version:doc.version,model:model.id,snapshot:model.snapshot_id,states:states.slice()}:null);
  }
  function sync(){
    reviewed.disabled=running||!!issues.querySelector('input:not(:checked)');
    reviewed.checked=false;
    update?.();
  }
  function describe(message=''){
    const m=selected(),remaining=total-states.length;
    const matches=states.filter(s=>s==='match').length,unknown=states.filter(s=>s==='unknown').length;
    const conflicts=states.length-matches-unknown;
    info.textContent=(author(m)?'该模型参与过出题，可能重复相同错误。':'')+
      m.base_url+' · 最多 '+(remaining||total)+' 次调用，每次上限 8,192 Token，可能计费。';
    start.textContent=!states.length?'开始验题':remaining?'继续验题 · 剩余 '+remaining+' 题':'重新验题';
    restart.hidden=!remaining||!states.length;
    summary.textContent=(states.length?'一致 '+matches+' 题 · 待复核 '+conflicts+' 题 · 结果未知 '+unknown+' 题 · 未验 '+remaining+' 题':'')+
      (message?(states.length?' · ':'')+message:'');
    sync();
  }
  function addIssue(index,result){
    const task=doc.tasks[index],status=states[index];
    if(status==='match')return;
    const label=document.createElement('label'),check=document.createElement('input');
    label.className='sc-checkbox';
    check.type='checkbox';
    let reason;
    if(status==='unknown')reason='结果未知，请先确认调用记录。继续验题会跳过此题。';
    else if(status==='conflict')reason='参考答案 '+scenarioAnswer(task.expected,task.validator)+
      (result?'，验题答案 '+scenarioAnswer(result.answer,task.validator):'，与验题结果有分歧。重新打开后仅保留状态。');
    else reason=result?.note||'未收到完整有效答案，请人工复核。';
    label.append(check,document.createTextNode('已人工复核第 '+(index+1)+' 题 · '+reason));
    issues.append(label);
  }
  function reset(){
    states=[];
    issues.replaceChildren();
    save();
  }
  const prior=recallWork(slot);
  const saved=models.find(m=>m.id===prior?.model&&m.snapshot_id&&m.snapshot_id===prior.snapshot);
  if(saved&&prior.version===doc.version&&Array.isArray(prior.states)&&prior.states.length<=total&&
    prior.states.every(s=>['match','conflict','incomplete','unknown'].includes(s))){
    select.value=saved.id;
    states=prior.states.slice();
    states.forEach((_,index)=>addIssue(index));
    describe('已恢复本标签页进度，人工核对需重新勾选');
  }else{
    if(prior)reset();
    describe(prior?'草稿或模型连接有变化，请重新验题。':'');
  }
  select.onchange=()=>{reset();describe('已切换验题连接。');};
  issues.onchange=sync;
  async function run(fromStart){
    if(stale||!active())return;
    if(running){
      stop=true;
      start.disabled=true;
      start.textContent='本题结束后停止';
      return;
    }
    const m=selected();
    if(fromStart||states.length===total){
      if(!uiConfirm('将清空本轮验题结果，重新检查全部 '+total+' 题，最多发起 '+total+' 次可能计费的调用。继续吗？'))return;
      reset();
    }
    running=select.disabled=restart.disabled=true;
    stop=false;
    start.textContent='停止验题';
    sync();
    let message='';
    try{
      while(states.length<total&&!stop&&active()){
        const index=states.length,task=doc.tasks[index];
        summary.textContent='正在验题 '+(index+1)+' / '+total;
        // An interrupted response is ambiguous. Reserve its position before sending.
        states.push('unknown');
        save();
        const result=await scenarioApi('verify',{...scenarioKey(doc),task_id:task.id,
          model_id:m.id,model:m.model,base_url:m.base_url,snapshot_id:m.snapshot_id});
        if(!active())return;
        if(!['match','conflict','incomplete'].includes(result.status))throw Error('验题响应无效。');
        states[index]=result.status;
        save();
        addIssue(index,result);
      }
    }catch(e){
      if(!active())return;
      if(e.stale){
        stale=true;
        reset();
      }else addIssue(states.length-1);
      message=e.message;
    }finally{
      if(active()){
        running=false;
        select.disabled=start.disabled=restart.disabled=stale;
        describe(message);
      }
    }
  }
  start.onclick=()=>run(false);
  restart.onclick=()=>run(true);
}
