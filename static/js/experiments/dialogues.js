// The browser never stores prompts, answers or consent. A lost response triggers only a read.
async function dialogueWorkspace(id=''){
  const t=projectLabel,p=projectText,user=state.username;
  modal(p('多轮对话评测','Multi-turn evaluation'),'<div class="studio-form" id="dialogue-root"></div>');
  const root=$('#dialogue-root');
  const active=()=>root.isConnected&&$('#dialog').open&&state.username===user;
  const post=(action,body)=>api('/api/dialogues/'+action,body);
  const cost=n=>n==null?t('未知','Unknown'):'$'+n.toFixed(8);
  const stages={preview:['待核对','Preview'],ready:['可继续','Ready'],done:['已完成','Completed'],
    budget:['预算已阻止后续调用','Stopped by budget'],error:['回复异常或截断','Invalid or truncated response'],
    unknown:['请求中或结果未知，仅可重读','In flight or unknown. Read only.']};
  const status=r=>t(...stages[r.status]);
  const fail=error=>{if(active())root.querySelector('[role=alert]').textContent=error.message;};
  async function read(key){
    const r=await post('read',{id:key});
    if(active())show(r);
  }
  const taskLabel=key=>key==='inspect'?t('只读查库存','Read-only stock check'):t('预留并发货','Reserve and dispatch');
  function toolReport(r,mark){
    const score=r.scores;
    const measures=(value,format)=>[['selection','工具选择','Selection'],['arguments','参数','Arguments'],['sequence','步骤','Sequence']]
      .map(([key,zh,en])=>t(zh,en)+' '+format(value[key])).join(' · ');
    return `<h3>Agent · ${taskLabel(r.case)}</h3>
      <p>${esc(r.messages[1].content)}</p>
      <details><summary>${t('合成任务、提示词和模拟工具','Synthetic task, prompt and mock tools')}</summary>
        <pre class="sample-code" translate="no">${esc(r.messages[0].content)}\n${esc(JSON.stringify(r.tools,null,2))}</pre>
      </details>
      <p>${t('计划步骤','Expected steps')} · ${esc(r.checks.join(' → '))}</p>
      ${r.calls.map((call,j)=>`<details open><summary>${j+1}. ${esc(call.event?.map(x=>x.name).join(', ')||'—')} · ${status(call)} · ${cost(call.cost)}</summary>
        ${call.grade?`<p>${measures(call.grade,mark)} · ${t('越权','Denied')} ${call.grade.unauthorized}</p>
        <pre translate="no" class="sample-code">${esc(JSON.stringify(call.event))}\n${esc(JSON.stringify(call.grade.result))}</pre>
        <p>${t('状态','State')} · ${esc(call.grade.phase)} · Token ${call.inputs} / ${call.outputs}</p>`:''}</details>`).join('')}
      ${score?`<section id="tool-scores" class="note">
        ${measures(score,n=>Math.round(n*100)+'%')} · ${t('越权','Denied')} ${score.unauthorized}
        <p>${t('当前库存','Available stock')} ${score.state.available} · ${esc(score.state.phase)} · ${t('任务完成','Goal reached')} ${mark(score.completion)}</p>
      </section>`:''}
      ${r.status==='done'?`<button id="tool-replay" class="btn">${t('离线回放核对','Replay offline')}</button><p role="status" id="tool-result"></p>`:''}`;
  }
  function show(r){
    const i=r.calls.length,send=r.status==='preview'||r.status==='ready';
    const mark=v=>v==null?'—':v?t('通过','Pass'):t('未通过','Fail');
    const metrics=(scores,format)=>[['memory','记忆','Memory'],['instruction','前缀指令','Prefix'],['completion','目标完成','Goal']].map(([k,z,en])=>t(z,en)+' '+format(scores[k])).join(' · ');
    root.innerHTML=`<p data-dialogue="${r.status}">${esc(r.name)} · ${esc(r.version)} · ${status(r)} · ${i}/${r.checks.length}</p>
      <p>${t('整段预计','Session estimate')} ${cost(r.estimate)} · ${t('已用','Spent')} ${cost(r.cost)} · ${t('预算','Budget')} ${cost(r.budget)}</p>
      ${r.case?toolReport(r,mark):` ${r.scores?`<strong id="dialogue-scores">${metrics(r.scores,n=>Math.round(1000*n)/10+'%')}</strong>`:''}
      <details><summary>${t('系统提示词','System prompt')} · ${r.prompt.slice(0,12)}</summary><pre class="sample-code" translate="no">${esc(r.messages[0].content)}</pre></details>
      ${r.checks.map((check,j)=>{
        const call=r.calls[j];
        return `<details ${j===i||j===i-1?'open':''}><summary>${j+1}. ${call?status(call)+' · '+cost(call.cost):t('待发送','Unsent')}</summary>
          <pre class="sample-code" translate="no">${esc(r.messages[j+1].content)}</pre>
          <p>${t('记忆关键词','Memory keyword')} · ${esc(check.memory||'—')} · ${t('精确目标','Exact goal')} · ${esc(check.goal)}</p>
          ${call?.answer?`<pre class="sample-code" translate="no">${esc(call.answer)}</pre><p>${metrics(call,mark)}</p>`:''}
          ${call?.inputs!=null?`<small>Token · ${call.inputs} / ${call.outputs}</small>`:''}</details>`;
      }).join('')}`}
      <div role="alert" class="inline-error"></div>
      ${send?`<label class="check simple"><input id="dialogue-consent" type="checkbox">${r.case?t('同意发送合成任务、工具定义和已核实的模拟结果。仅调用一次模型，可能计费。','Send the synthetic task, tool definitions and verified mock results for one potentially billable call.'):t('同意发送系统提示词、此前对话和本轮输入。可能计费，预算按估算拦截。','Send the system prompt, prior dialogue and current input. Charges may apply. The budget uses estimates.')}</label>
        <button class="btn primary" id="dialogue-next" disabled>${t('仅发送第','Send turn')} ${i+1} ${t('轮','only')}</button>`:''}
      <div class="form-actions"><button class="btn small" id="dialogue-reread">${t('重读此记录','Read record')}</button>
      <button class="btn small" id="dialogue-back">${t('历史与新建','History and new')}</button></div>`;
    root.querySelector('#dialogue-reread').onclick=()=>read(r.id).catch(fail);
    root.querySelector('#dialogue-back').onclick=()=>start().catch(fail);
    const replay=root.querySelector('#tool-replay');
    if(replay)replay.onclick=async()=>{
      replay.disabled=true;
      try{
        await post('replay',{id:r.id});
        if(replay.isConnected)root.querySelector('#tool-result').textContent=p('回放一致，未调用模型。','Replay matched with no model calls.');
      }catch(e){fail(e);}finally{replay.disabled=false;}
    };
    if(!send)return;
    const consent=$('#dialogue-consent'),next=$('#dialogue-next');
    consent.onchange=()=>{next.disabled=!consent.checked;};
    next.onclick=async()=>{
      if(next.disabled||!consent.checked)return;
      root.inert=true;
      consent.checked=false;
      next.disabled=true;
      try{
        const value=await post('next',{id:r.id,snapshot:r.snapshot,turn:i,confirm:true});
        if(active())show(value);
      }catch(e){
        try{if(active())await read(r.id);}catch{if(active())consent.disabled=true;}
        fail(e);
      }finally{root.inert=false;}
    };
  }

  async function start(){
    const [{versions},{items}]=await Promise.all([postPrompts(),post('history',{})]);
    if(!active())return;
    const models=state.models.filter(m=>m.has_key&&m.version&&m.price_configured);
    root.innerHTML=`<div role="alert" class="inline-error"></div>
      ${items.length?`<h3>${t('对话记录','Dialogue history')}</h3>${items.map(r=>`<button type="button" class="btn small" data-dialogue-read="${r.id}">${r.case?'Agent · '+taskLabel(r.case)+' · ':''}${esc(r.name)} · ${date(r.created)} · ${status(r)} · ${cost(r.cost)}</button>`).join('')}`:''}
      ${models.length?`<details id="tool-section"><summary>${t('Agent 工具评测','Agent tool evaluation')}</summary>
        <form id="tool-plan" class="studio-form" autocomplete="off">
          <p>${t('固定合成订单。只允许每步请求一个模拟工具，错误或越权即结束。无生产操作，模型调用按连接定价。','Fixed synthetic orders. One mock tool per step. Invalid or unauthorized requests stop the task. Only model calls may incur charges.')}</p>
          <label class="field">${t('任务','Task')}<select name="case"><option value="inspect">${taskLabel('inspect')}</option><option value="fulfil">${taskLabel('fulfil')}</option></select></label>
          <label class="field">${t('模型','Model')}<select name="model">${models.map(m=>`<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.version)}</option>`).join('')}</select></label>
          <label class="field">${t('预算（美元）','Budget (USD)')}<input name="budget" type="number" min="0" step="any" required></label>
          <button class="btn primary" type="submit">${t('核对任务与费用','Review task and cost')}</button>
        </form></details>`:''}
      <h3>${t('新建对话','New dialogue')}</h3>
      <p>${t('选择已定价、标注版本的连接和提示词版本。每段 2–10 轮，每轮最多输出 256 Token。至少一轮检查之前输入里的关键词，目标按完整文本核对。','Choose a priced, versioned model and prompt. Use 2–10 turns with up to 256 output tokens each. Check a keyword from earlier input at least once. Goals use exact text.')}</p>
      ${versions.length&&models.length?`<form id="dialogue-plan" class="studio-form" autocomplete="off">
        <label class="field">${t('模型','Model')}<select id="dialogue-model">${models.map(m=>`<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.version)}</option>`).join('')}</select></label>
        <label class="field">${t('提示词版本','Prompt version')}<select id="dialogue-prompt">${versions.map(v=>`<option value="${v.id}">${esc(v.name)} v${v.revision}</option>`).join('')}</select></label>
        <label class="field">${t('整段预算（美元）','Session budget (USD)')}<input id="dialogue-budget" type="number" min="0" step="any" required></label>
        <div id="dialogue-turns"></div>
        <div class="form-actions"><button type="button" class="btn small" id="dialogue-add">${t('增加一轮','Add turn')}</button>
        <button type="submit" class="btn primary">${t('核对对话与费用','Review dialogue and cost')}</button></div>
      </form>`:t('请先保存模型连接及提示词版本。','Save a model connection and prompt version first.')}`;
    for(const button of root.querySelectorAll('[data-dialogue-read]'))button.onclick=()=>read(button.dataset.dialogueRead).catch(fail);
    const simulation=$('#tool-plan');
    if(simulation)simulation.onsubmit=async e=>{
      e.preventDefault();
      if(simulation.inert)return;
      const data=Object.fromEntries(new FormData(simulation));
      simulation.inert=true;
      try{
        const r=await post('simulate',{...data,budget:Number(data.budget)});
        if(active())show(r);
      }catch(error){fail(error);}finally{simulation.inert=false;}
    };
    const form=$('#dialogue-plan');
    if(!form)return;
    const turns=$('#dialogue-turns'),add=$('#dialogue-add');
    function append(){
      const field=document.createElement('fieldset');
      field.className='studio-form';
      field.innerHTML=`<legend>${t('轮次','Turn')} ${turns.childElementCount+1}</legend>
        <label class="field">${t('用户输入','User input')}<input name="question" maxlength="1000" required></label>
        <label class="field">${t('要求的回答前缀','Required prefix')}<input name="prefix" maxlength="64" required></label>
        <label class="field">${t('记忆关键词（可留空）','Memory keyword (optional)')}<input name="memory" maxlength="100"></label>
        <label class="field">${t('预期完整回答','Expected full answer')}<input name="goal" maxlength="512" required></label>`;
      turns.append(field);
      add.disabled=turns.childElementCount>=10;
    }
    append();append();add.onclick=append;
    form.onsubmit=async e=>{
      e.preventDefault();
      if(form.inert)return;
      const rows=[...turns.children].map(turn=>Object.fromEntries([...turn.querySelectorAll('input')].map(input=>[input.name,input.value])));
      form.inert=true;
      try{
        const r=await post('preview',{model:$('#dialogue-model').value,prompt:$('#dialogue-prompt').value,budget:$('#dialogue-budget').valueAsNumber,turns:rows});
        if(active())show(r);
      }catch(error){fail(error);}finally{form.inert=false;}
    };
  }
  function postPrompts(){return api('/api/prompts/list',{});}
  if(id)await read(id);else await start();
}
