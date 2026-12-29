// Never persist template text in browser drafts. Submit two immutable ids with one receipt.
async function promptWorkspace(batch=[]){
  const t=projectLabel,p=projectText;
  const owner=state.username;
  modal(p('提示词版本与对照','Prompt versions and comparisons'),'<div id="prompt-workspace" class="studio-form"></div>');
  const root=$('#prompt-workspace');
  const valid=()=>root.isConnected&&$('#dialog').open&&state.username===owner;
  const {versions}=await api('/api/prompts/list',{});
  if(!valid())return;
  const label=v=>v.name+' · v'+v.revision+' · '+v.id.slice(0,10);
  const option=(v,title)=>`<option value="${esc(v.id)}" translate="no">${esc(title)}</option>`;
  const opts=versions.map(v=>option(v,label(v))).join('');
  const datasets=state.datasets.filter(d=>d.source==='scenario-text'&&d.task_count);
  const models=state.models.filter(m=>m.has_key);
  root.innerHTML=`<p>${t('仅供管理员使用。模板会发给选定模型，正文不随实验导出。请勿填写密钥或个人信息。','Administrators only. Templates reach the selected model but are omitted from experiment exports. Avoid secrets and personal data.')}</p>
    <details id="prompt-editor" ${versions.length<2?'open':''}><summary>${t('模板与变更记录','Templates and change history')} · ${versions.length}</summary>
      <form id="prompt-save" class="studio-form" autocomplete="off">
        <label class="field">${t('基于版本','Base version')}<select id="prompt-parent"><option value="">${p('新建模板','New template')}</option>${opts}</select></label>
        <small id="prompt-change" translate="no"></small>
        <label class="field">${t('模板名称','Name')}<input id="prompt-name" maxlength="60" required></label>
        <label class="field">${t('系统提示词','System instruction')}<textarea id="prompt-system" maxlength="2000" required></textarea></label>
        <label class="field">${t('用户模板','User template')}<textarea id="prompt-user" maxlength="2000" required></textarea></label>
        <small>${t('各用一次 {{question}} 题面、{{format}} 输出规范。变量内容只替换一次。','Use {{question}} and {{format}} once each. Values are inserted literally.')}</small>
        <label class="field">${t('变更说明','Change note')}<input id="prompt-note" maxlength="200" required></label>
        <button class="btn" type="submit">${t('保存新版本','Save new version')}</button>
      </form></details>
    <form id="prompt-test" class="studio-form">
      <b>${t('自定义文本对照','Custom text comparison')}</b>
      <div class="training-pair">${['a','b'].map(key=>`<label class="field">${key.toUpperCase()}<select id="prompt-${key}" required><option value="">—</option>${opts}</select></label>`).join('')}</div>
      <label class="field">${t('已发布文本题集','Published text dataset')}<select id="prompt-dataset" required><option value="">—</option>${datasets.map(d=>option(d,d.name+' · '+d.task_count)).join('')}</select></label>
      <label class="field">${t('模型连接','Connection')}<select id="prompt-model" required><option value="">—</option>${models.map(m=>option(m,[m.name,m.model,m.version].filter(Boolean).join(' · '))).join('')}</select></label>
      <label class="field">${t('每次输出 Token 上限','Output token limit per call')}<input type="number" id="prompt-tokens" value="1024" min="128" max="16384" required></label>
      <small>${t('每版每题调用一次，温度为 0。核对第一题消息后再提交整份题集。','One call per version per question at temperature 0. Inspect the first example before submitting the dataset.')}</small>
      <button type="submit" class="btn">${t('核对消息和预算','Review messages and budget')}</button>
    </form>
    <div id="prompt-plan"></div><p role="alert" id="prompt-error"></p>`;
  const parent=$('#prompt-parent'),edit=$('#prompt-save'),test=$('#prompt-test'),output=$('#prompt-plan'),error=$('#prompt-error');
  const pick=id=>versions.find(v=>v.id===id);
  parent.onchange=()=>{
    const v=pick(parent.value);
    $('#prompt-name').value=v?.name||'';
    $('#prompt-name').readOnly=!!v;
    $('#prompt-system').value=v?.system||'';
    $('#prompt-user').value=v?.user||'{{question}}\n\n{{format}}';
    $('#prompt-note').value='';
    $('#prompt-change').textContent=v?[date(v.created),v.renderer,v.change].join(' · '):'';
  };
  parent.value=versions[0]?.id||'';
  parent.onchange();
  for(const run of batch){
    if(run.prompt_side==='A'||run.prompt_side==='B')$('#prompt-'+run.prompt_side.toLowerCase()).value=run.prompt_version;
  }
  if(!batch.length&&versions.length>1){
    $('#prompt-a').value=versions[1].id;
    $('#prompt-b').value=versions[0].id;
  }
  let generation=0,running=false;
  const clear=()=>{generation++;output.innerHTML='';error.textContent='';};
  root.oninput=event=>{if(!output.contains(event.target)&&!running)clear();};
  edit.onsubmit=async event=>{
    event.preventDefault();
    if(running)return;
    running=true;clear();
    try{
      await api('/api/prompts/save',{name:$('#prompt-name').value,parent:parent.value||null,
        system:$('#prompt-system').value,user:$('#prompt-user').value,change:$('#prompt-note').value});
      if(valid())await promptWorkspace();
    }catch(err){error.textContent=err.message;}
    finally{running=false;}
  };
  test.onsubmit=async event=>{
    event.preventDefault();
    if(running)return;
    clear();
    const revision=generation,dataset=$('#prompt-dataset').value;
    const request={versions:[$('#prompt-a').value,$('#prompt-b').value],dataset,model:$('#prompt-model').value,
      max_tokens:$('#prompt-tokens').valueAsNumber,max_batch_calls:datasets.find(d=>d.id===dataset).task_count*2};
    try{
      const review=await api('/api/prompts/preview',request);
      if(!valid()||revision!==generation)return;
      output.innerHTML=`<form class="studio-form" id="prompt-confirm"><p>${t('批次调用上限','Batch call limit')} · ${review.calls}</p>
        ${review.sample.map((msgs,i)=>`<b>${i?'B':'A'}</b><pre class="sample-code" translate="no">${esc(msgs.map(m=>m.content).join('\n\n'))}</pre>`).join('')}
        <label><input type="checkbox" id="prompt-consent" required> ${t('确认外发所选题集、提示词并承担本次调用费用。','Send the selected questions and templates and accept the associated charges.')}</label>
        <button type="submit" class="btn primary">${t('提交两个版本','Run both versions')}</button></form>`;
      output.scrollIntoView({block:'nearest'});
      $('#prompt-confirm').onsubmit=async event=>{
        event.preventDefault();
        if(!valid()||running||revision!==generation)return;
        running=true;
        const button=event.target.querySelector('button');
        button.disabled=true;
        try{
          const batch=await submitRun(test,'/api/prompts/confirm',{...request,snapshot:review.snapshot,confirm:true});
          if(valid()){closeModal();location.hash='experiments/'+batch.experiments[0].id;}
        }catch(err){error.textContent=err.message;}
        finally{running=false;button.disabled=false;}
      };
    }catch(err){if(revision===generation)error.textContent=err.message;}
  };
}
async function promptComparison(e){
  const report=await api('/api/prompts/compare',{id:e.id});
  if(detail?.id!==e.id)return;
  const t=projectLabel;
  const counts=[['gains','B 新答对','Gains'],['losses','B 新答错','Losses'],['both_right','均正确','Both correct'],['both_wrong','均答错','Both incorrect'],['invalid','无法对照','Incomparable']];
  modal(projectText('提示词对照','Prompt comparison'),`<p>${t('同题、同一模型与预算，B 对照 A。','B against A on the same questions, model and budget.')}</p>
    ${report.versions.map((id,i)=>`<p>${i?'B':'A'} · <code>${esc(id.slice(0,16))}</code></p>`).join('')}
    <dl id="prompt-deltas" class="job-facts">${counts.map(([k,zh,en])=>`<div><dt>${t(zh,en)}</dt><dd>${report[k]}</dd></div>`).join('')}</dl>`);
}
