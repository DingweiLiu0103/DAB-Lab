function blindSample(item){
  return `<div translate="no"><p>${esc(item.question)}</p><div class="training-pair">
    ${item.answers.map((v,i)=>`<section><b>${i?'B':'A'}</b><pre class="sample-code">${esc(v)}</pre></section>`).join('')}
  </div></div>`;
}

async function createBlindRound(e,first){
  const peers=reviewableAnswers(e,first);
  if(!peers.length)return;
  const t=projectLabel,p=projectText;
  modal(p('发起多人盲评','Start a blind review'),'<div id="blind-create" class="studio-form"></div>');
  const root=$('#blind-create');
  const active=()=>root.isConnected&&$('#dialog').open&&e.id===detail?.id;
  const catalog=await api('/api/projects');
  if(!active())return;
  const teams=catalog.projects.filter(item=>!item.personal);
  if(!teams.length){root.textContent=p('请先在项目中建立团队，并为两位以上成员分配评测权限。','Create a team with at least two reviewers who have evaluation access.');return;}
  const option=(label,i)=>`<option value="${i}">${esc(label)}</option>`;
  root.innerHTML=`<form id="blind-config" class="studio-form">
    <p translate="no">A · ${esc(first.model_name)} #${first.repeat+1}</p>
    <label class="field">${t('第二份回答','Second answer')}<select id="blind-peer">${peers.map((r,i)=>option('B · '+r.model_name+' #'+(r.repeat+1),i)).join('')}</select></label>
    <label class="field">${t('团队项目','Team project')}<select id="blind-project">${teams.map((team,i)=>option(team.name,i)).join('')}</select></label>
    <p>${t('选择至少两位有评测权限的成员，排除样本作者与利益相关人员。','Choose at least two reviewers with evaluation access. Exclude authors and anyone with a conflict.')}</p>
    <div id="blind-reviewers"></div>
    <button class="btn" type="submit">${t('检查脱敏样本','Review masked sample')}</button></form>
    <p id="blind-error" role="alert"></p><div id="blind-preview"></div>`;
  const form=$('#blind-config'),selection=$('#blind-project'),members=$('#blind-reviewers'),output=$('#blind-preview'),error=$('#blind-error');
  let version=0;
  const reset=()=>{version++;output.innerHTML='';error.textContent='';};
  form.oninput=reset;
  selection.onchange=async()=>{
    reset();
    const id=teams[selection.selectedIndex].id;
    members.innerHTML='';
    try{
      const team=await api('/api/projects/'+id);
      if(!active()||teams[selection.selectedIndex].id!==id)return;
      members.innerHTML=team.members.filter(m=>m.permissions.includes('evaluate')).map(m=>
        `<label><input type="checkbox" name="reviewers" value="${esc(m.username)}"> <span translate="no">${esc(m.username)}</span></label>`).join(' ')||t('暂无评审人','No eligible reviewers');
    }catch(err){error.textContent=err.message;}
  };
  selection.onchange();
  form.onsubmit=async event=>{
    event.preventDefault();
    reset();
    const token=version,team=teams[selection.selectedIndex];
    const body={experiment:e.id,first:first.id,second:peers[$('#blind-peer').selectedIndex].id,
      project_id:team.id,revision:team.revision,reviewers:new FormData(form).getAll('reviewers')};
    try{
      const sample=await api('/api/projects/blind',{...body,action:'preview'});
      if(!active()||token!==version)return;
      output.innerHTML=blindSample(sample)+`<p>${t('请检查是否仍有个人信息或模型线索。确认后只向所选评审展示样本，每人顺序随机。','Check for personal information or identity clues. Selected reviewers will see the sample in random order.')}</p>
        <button id="blind-publish" class="btn primary">${t('确认并发起盲评','Confirm and open')}</button>`;
      output.scrollIntoView({block:'nearest'});
      $('#blind-publish').onclick=async event=>{
        if(!active()||token!==version)return;
        event.target.closest('button').disabled=true;
        form.hidden=true;
        try{
          await api('/api/projects/blind',{...body,action:'open',snapshot:sample.snapshot});
          if(active())output.innerHTML=t('已发起。请在项目的「多人盲评」中查看进度。','Opened. See Blind reviews in this project for progress.');
        }catch(err){if(active()){reset();form.hidden=false;error.textContent=err.message;}}
      };
    }catch(err){if(active()&&token===version)error.textContent=err.message;}
  };
}

function blindBallots(t,btn,admin,items){
  const labels={a:t('A 更好','Prefer A'),b:t('B 更好','Prefer B'),tie:t('平局','Tie'),unknown:t('无法判断','Unsure'),recuse:t('本人样本或利益冲突，回避','Recuse due to conflict')};
  const intro=admin?t('全员提交或回避后，由管理员揭示身份。至少需要两份独立提交。','Reveal after all reviewers submit or recuse. At least two submissions are required.'):
    t('提交后不能修改。管理员揭示前不会显示模型身份或投票统计。','Votes are final. Identities and totals stay hidden until the administrator reveals them.');
  return '<p>'+intro+'</p>'+(!items.length?t('暂无盲评。','No reviews.') :items.map(item=>{
    const {result,id}=item;
    if(item.recused)return '<p>'+t('已回避','Recused')+'</p>';
    const outcome=result?`<p data-revealed>${result.models.map((m,i)=>`<b translate="no">${i?'B':'A'} · ${esc(m.name)} ${esc(m.version)}</b>`).join(' / ')}</p>
      <p>${Object.entries(result.counts).map(([k,n])=>labels[k]+' '+n).join(' · ')}</p>
      <p>${t('两两一致率（排除无法判断和回避）','Pairwise agreement excluding unsure and recused reviewers')} ${result.agreement==null?'—':pct(result.agreement)}</p>`:'';
    const actions=admin?`<p>${t('提交或回避','Submitted or recused')} ${item.answered} / ${item.assigned}</p>
      ${result?'':btn('blind-reveal',t('结束并揭示身份','Close and reveal'),id)}
      ${btn('blind-remove',t('删除盲评','Delete review'),id)}`:item.locked?t('已锁定','Locked'):
      Object.entries(labels).map(([k,label])=>btn('vote-'+k,label,id)).join(' ');
    return `<details data-ballot><summary>${date(item.created)} · ${result?t('已揭示','Revealed'):t('评审中','In review')}</summary>
      ${blindSample(item)}${outcome}<div class="project-line">${actions}</div></details>`;
  }).join(''));
}
