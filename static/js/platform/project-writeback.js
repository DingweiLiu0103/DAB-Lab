function bindProjectWriteback(root,t,project,{info,sources},current,save){
  const box=root.querySelector('#project-writeback');
  const status={pending:t('待审批','Pending'),rejected:t('已拒绝','Rejected'),started:t('已批准，待核对','Approved, verify receipt'),
    completed:t('已写入','Completed'),unknown:t('结果未知，请核对','Unknown, check receipt'),absent:t('未写入','Not applied'),changed:t('目标已变化，请人工核对','Changed, manual review required')};
  const action=(op,text)=>`<button class="btn" type="button" data-sink="${op}">${text}</button>`;
  const summary=p=>`<p>${esc(p.name)} · ${t('来源版本','Source version')} ${esc(p.version.slice(0,12))}</p>
    <p>${p.columns.map(esc).join(' / ')} · ${t('唯一键','Key')} ${esc(p.key)}</p>
    <p>${t('行数','Rows')} ${p.rows} · ${t('冲突','Conflicts')} ${p.conflicts} · ${p.policy==='skip'?t('跳过已有键','Skip existing keys'):t('遇冲突整批拒绝','Reject on conflict')}</p>`;
  box.innerHTML=`<h3>${t('外部写回','External writes')}</h3>
    <p class="helper">${t('常规发布只创建项目版本。仅管理员批准后才向登记的交付库追加新键，已有记录保持不变。结果不明时只核对回执。','Normal publication creates project versions. Only administrator approval appends new keys to a registered destination. Check the receipt when the outcome is unknown.')}</p>
    ${info.targets.length&&sources.length?`<form autocomplete="off">
      <label class="field">${t('交付库','Destination')}<select name="target">${info.targets.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
      <label class="field">${t('项目表','Project table')}<select name="version">${sources.map(s=>`<option value="${s.version_id}">${esc(s.name)} · v${s.revision} · ${s.version_id.slice(0,8)}</option>`).join('')}</select></label>
      <label class="field">${t('冲突处理','Conflict policy')}<select name="policy"><option value="reject">${t('遇冲突整批拒绝','Reject on conflict')}</option>
        <option value="skip">${t('仅追加新键','Append new keys only')}</option></select></label>
      <button type="submit" class="btn">${t('预演写回','Preview write')}</button>
      <div data-sink-preview aria-live="polite"></div></form>`:''}
    ${!info.manager&&!info.targets.length?`<p>${t('没有授权给当前账号的交付库。','No destination is assigned to your account.')}</p>`:''}
    <h3>${t('写回申请','Requests')}</h3>
    ${info.items.map((p,i)=>`<section class="project-row" data-intent="${i}"><div>
      <strong>${status[p.state]} · ${esc(p.actor)}</strong> · ${esc(p.created)}
      ${summary(p)}
      ${info.manager&&p.state==='pending'?action('approve',t('批准并写入','Approve and write'))+action('reject',t('拒绝','Reject')):''}
      ${info.manager&&['started','unknown'].includes(p.state)?action('reconcile',t('核对回执','Check receipt')):''}</div></section>`).join('')||'—'}`;
  box.onclick=event=>{
    const button=event.target.closest('[data-sink]');
    if(!button)return;
    const p=info.items[Number(button.closest('[data-intent]').dataset.intent)],op=button.dataset.sink;
    if(op==='approve'&&!confirm(project.name+' · '+p.name+' · '+p.version+'\n'+t('确认向外部交付库写入 ','Write ')+(p.rows-p.conflicts)+t(' 条新记录？',' new rows to the external destination?')))return;
    save({action:op,id:p.id,proof:p.proof});
  };
  const form=box.querySelector('form');
  if(!form)return;
  const preview=form.querySelector('[data-sink-preview]');
  let generation=0;
  form.oninput=()=>{generation++;preview.replaceChildren();};
  form.onsubmit=async event=>{
    event.preventDefault();event.stopPropagation();
    const seq=++generation,body=Object.fromEntries(new FormData(form));
    preview.textContent=t('正在核对目标…','Checking destination…');
    try{
      const result=await api('/api/projects/writeback',{...body,action:'preview',project_id:project.id,revision:project.revision});
      if(!form.isConnected||!await current()||seq!==generation)return;
      preview.innerHTML=summary(result);
      if(!result.conflicts||body.policy==='skip'){
        preview.insertAdjacentHTML('beforeend',`<button type="button" class="btn primary" data-request-write>${t('提交审批','Request approval')}</button>`);
        preview.querySelector('button').onclick=()=>save({...body,action:'request',proof:result.proof});
      }
    }catch(error){
      if(seq===generation&&form.isConnected)preview.textContent=t(error.message,'Check fields, unique keys and destination permissions.');
    }
  };
}
