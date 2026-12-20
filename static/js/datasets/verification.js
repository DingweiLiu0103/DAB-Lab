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
    <button type="button" class="btn small">开始验题</button></div>
    <p class="helper" data-check-info></p>
    </details><div role="status"></div><div data-conflicts></div>`;
  const select=root.querySelector('select'),start=root.querySelector('button');
  const summary=root.querySelector('[role=status]'),issues=root.querySelector('[data-conflicts]');
  const info=root.querySelector('[data-check-info]');
  const active=()=>root.isConnected&&root.contains(start)&&$('#dialog').open;
  let running=false,stop=false;
  function describe(){
    const m=models[select.selectedIndex];
    info.textContent=(author(m)?'该模型参与过出题，可能重复相同错误。':'')+
      m.base_url+' · 最多 '+doc.tasks.length+' 次调用，每次上限 8,192 Token，可能计费。';
  }
  select.onchange=describe;
  describe();
  function sync(){
    reviewed.disabled=running||!!issues.querySelector('input:not(:checked)');
    reviewed.checked=false;
    update?.();
  }
  issues.onchange=sync;
  start.onclick=async()=>{
    if(running){stop=true;start.disabled=true;start.textContent='本题结束后停止';return;}
    const m=models[select.selectedIndex];
    issues.replaceChildren();
    running=select.disabled=true;
    stop=false;
    start.textContent='停止验题';
    sync();
    let count=0,matches=0,message='';
    try{
      for(const task of doc.tasks){
        if(stop||!active())break;
        summary.textContent='正在验题 '+(count+1)+' / '+doc.tasks.length;
        const result=await scenarioApi('verify',{...scenarioKey(doc),task_id:task.id,model_id:m.id,model:m.model,base_url:m.base_url});
        if(!active())return;
        count++;
        if(result.status==='match'){matches++;continue;}
        const label=document.createElement('label');
        label.className='sc-checkbox';
        const check=document.createElement('input');
        check.type='checkbox';
        const reason=result.status==='conflict'?'参考答案 '+scenarioAnswer(task.expected,task.validator)+
          '，验题答案 '+scenarioAnswer(result.answer,task.validator):result.note;
        label.append(check,document.createTextNode('已人工复核第 '+count+' 题 · '+reason));
        issues.append(label);
      }
    }catch(e){message=' · '+e.message;}
    finally{
      if(active()){
        running=select.disabled=start.disabled=false;
        start.textContent='重新验题';
        summary.textContent='一致 '+matches+' 题 · 待复核 '+(count-matches)+' 题 · 未验 '+(doc.tasks.length-count)+' 题'+message;
        sync();
      }
    }
  };
}
