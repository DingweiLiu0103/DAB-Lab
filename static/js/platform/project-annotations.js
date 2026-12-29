function bindProjectAnnotations(root,t,{info,sources},save){
  const box=root.querySelector('#project-annotations');
  const option=name=>`<option value="${esc(name)}">${esc(name)}</option>`;
  if(info.items){
    const canCreate=info.manager&&sources.length&&info.members.length;
    box.innerHTML=`<h3>${t('标注任务','Annotation tasks')}</h3>
      <p class="helper">${t('任务绑定项目权限版本。权限改变后请重新分派。','Reassign tasks after changing project permissions.')}</p>
      ${info.items.map(item=>`<div class="project-row"><div><strong>${esc(item.name)}</strong>
        <p>${esc(item.created)} · ${item.version?t('已发布','Published'):t('处理中','In progress')}</p></div>
        <button class="btn" type="button" data-project="annotations" data-id="${item.id}">${t('打开任务','Open task')}</button></div>`).join('')}
      ${!info.items.length?`<p>${t('暂无分派。','No assignments.')}</p>`:''}
      ${!canCreate&&info.manager?`<p>${t('请先准备项目表，给标注员授予数据和导出权限。','Add a table and grant data and export access to labelers.')}</p>`:''}`;
    if(!canCreate)return;
    box.insertAdjacentHTML('beforeend',`<form id="annotation-create" autocomplete="off">
      <h3>${t('新建任务','Create a task')}</h3>
      <p class="helper">${t('最多 200 行。标注员可见编号和正文，提交后不能自行改票。冲突与抽检样本由管理员裁决。','Up to 200 rows. Labelers see IDs and text. Votes are final. Administrators resolve conflicts and review sampled rows.')}</p>
      <label class="field">${t('任务名称','Task name')}<input name="title" required maxlength="80"></label>
      <label class="field">${t('固定来源版本','Source version')}<select name="source">${sources.map(s=>`<option value="${s.id}">${esc(s.name)} · v${s.revision}</option>`).join('')}</select></label>
      <div class="source-picker"><label>${t('唯一样本编号','Unique sample ID')}<select name="key"></select></label>
        <label>${t('标注正文','Text to label')}<select name="text"></select></label></div>
      <label class="field">${t('标签选项，每行一个，2–12 项','Labels, one per line, 2–12')}<textarea name="choices" required rows="3"></textarea></label>
      <label class="field">${t('抽检百分比','Review percentage')}<input type="number" name="percent" required min="1" max="100" value="20"></label>
      <fieldset><legend>${t('标注员，1–4 人','Assign 1–4 labelers')}</legend>${info.members.map(name=>`<label><input name="assignees" type="checkbox" value="${esc(name)}"> ${esc(name)}</label>`).join('')}</fieldset>
      <button class="btn primary" type="submit">${t('分派任务','Assign task')}</button></form>`);
    const form=box.querySelector('form'),fields=form.elements;
    fields.source.onchange=()=>{
      const {columns}=sources.find(s=>s.id===fields.source.value);
      fields.key.innerHTML=fields.text.innerHTML=columns.map(option).join('');
      fields.text.selectedIndex=columns.length>1?1:0;
    };
    fields.source.onchange();
    form.onsubmit=event=>{
      event.preventDefault();event.stopPropagation();
      save({action:'create',name:fields.title.value,source:fields.source.value,key:fields.key.value,text:fields.text.value,
        choices:fields.choices.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),assignees:new FormData(form).getAll('assignees'),percent:Number(fields.percent.value)});
    };
    return;
  }
  const manager=Boolean(info.proof),closed=Boolean(info.version);
  const status={pending:t('待提交','Pending'),sampled:t('抽检','Sampled'),conflict:t('冲突','Conflict'),reviewed:t('已复核','Reviewed'),accepted:t('一致','Agreed')};
  box.innerHTML=`<button type="button" class="text-btn" data-project="annotations">${t('返回标注任务','Back to tasks')}</button>
    <h3>${esc(info.name)} · ${info.samples.length}</h3>
    ${info.samples.map((item,i)=>{
      const editable=!closed&&(manager?['conflict','sampled'].includes(item.status):!item.choice);
      return `<section class="project-row" data-sample="${i}"><div><strong>${esc(item.key)} · ${t('轮次','Round')} ${item.round}</strong>
        <p>${esc(item.text)}</p>
        <p class="helper">${manager?esc([status[item.status],item.votes.join(' / '),item.decision].filter(Boolean).join(' · ')):esc(item.choice||status.pending)}</p>
        ${editable?`<label class="field">${t('选择标签','Choose label')}<select>${info.choices.map(option).join('')}</select></label>
          <button type="button" class="btn" data-choice>${manager?t('确认裁决','Confirm decision'):t('提交标注','Submit label')}</button>`:''}
        ${manager&&!closed&&item.status!=='pending'?`<button type="button" class="text-btn" data-rework>${t('退回重标','Send back')}</button>`:''}</div></section>`;
    }).join('')}
    ${closed?`<button type="button" data-project="assets" data-id="${info.version}" class="btn">${t('查看已发布版本','View version')}</button>`:
      manager?`<button class="btn primary" type="button" data-publish-labels ${info.ready?'':'disabled'}>${t('发布标注表','Publish labeled table')}</button>`:''}`;
  box.onclick=event=>{
    const button=event.target.closest('[data-choice],[data-rework],[data-publish-labels]');
    if(!button)return;
    if(button.hasAttribute('data-publish-labels')){
      if(confirm(t('发布为独立的项目表版本？','Publish a separate project table version?')))save({action:'publish',id:info.id,proof:info.proof});
      return;
    }
    const section=button.closest('[data-sample]'),item=info.samples[Number(section.dataset.sample)];
    const redo=button.hasAttribute('data-rework');
    if(redo&&!confirm(t('本轮标注失效，所有标注员都需要重新提交。继续？','Discard this round and ask all labelers to submit again?')))return;
    save({action:manager?'review':'label',id:info.id,sample:item.id,round:item.round,choice:redo?null:section.querySelector('select').value});
  };
}
