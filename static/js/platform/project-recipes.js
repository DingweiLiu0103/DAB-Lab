// A saved review is immutable. Editing or switching its input always creates a new review.
function bindProjectRecipes(root,t,project,{sources,plans},current,publish){
  const host=root.querySelector('#project-recipes');
  if(!sources.length){
    host.innerHTML=t('请先上传项目表。','Upload a project table first.');
    return;
  }
  const opt=(value,caption,selected=false)=>`<option value="${esc(value)}" ${selected?'selected':''}>${esc(caption)}</option>`;
  const context={project_id:project.id,revision:project.revision};
  const select=(name,caption,body)=>`<label class="field">${caption}<select name="${name}">${body}</select></label>`;
  const none=opt('','—');
  function edit(source,saved=null){
    const plan=saved?.plan,cols=source.columns;
    const choices=key=>cols.map(c=>opt(c,c,key===c)).join('');
    const filters=plan?.filters||[],derived=plan?.derived||[];
    const operations={add:'+',subtract:'−',multiply:'×',divide:'÷'};
    const compare={eq:'=',ne:'≠',gt:'>',ge:'≥',lt:'<',le:'≤'};
    const options=(map,value)=>Object.entries(map).map(([k,v])=>opt(k,v,k===value)).join('');
    const filter=filters[0],formula=derived[0];
    const entries=plans.map((p,i)=>opt(i+1,p.name+' · '+p.id.slice(0,8),p===saved)).join('');
    const inputs=sources.map(s=>opt(s.id,s.name+' · v'+s.revision,s.id===source.id)).join('');
    host.innerHTML=`<form autocomplete="off" id="recipe-form">
      <div class="project-line">${select('draft',t('复用我的方案','Reuse my recipe'),none+entries)}
        ${select('source',t('输入版本','Input version'),inputs)}</div>
      <label class="field">${t('派生表名','Output name')}<input name="name" maxlength="80" required value="${esc(saved?.name||source.name+' · '+projectText('处理结果','Output'))}"></label>
      <h3>${t('保留列和输出列名','Columns and output names')}</h3>
      <div class="recipe-columns">${cols.map((c,i)=>`<div><label>
        <input type="checkbox" name="keep" value="${i}" ${!plan||plan.features.includes(c)?'checked':''}> ${esc(c)}</label>
        <input name="col-${i}" aria-label="${esc(c)}" maxlength="80" value="${esc(saved&&Object.hasOwn(saved.mapping,c)?saved.mapping[c]:c)}"></div>`).join('')}</div>
      <h3>${t('按条件保留行','Keep matching rows')}</h3>
      <div class="project-line">${select('column',t('筛选列','Filter column'),none+choices(filter?.column))}
        ${select('comparison',t('比较','Operator'),options(compare,filter?.op))}
        <label class="field">${t('值','Value')}<input name="expected" maxlength="64" value="${esc(filter?.value||'')}"></label></div>
      <div class="project-grants"><label><input type="checkbox" name="deduplicate" ${plan?.deduplicate?'checked':''}>${t('按输出列去重','Remove duplicate output rows')}</label>
        <label><input type="checkbox" name="drop_missing" ${plan?.drop_missing?'checked':''}>${t('删除缺失行','Drop incomplete rows')}</label></div>
      <details ${formula?'open':''}><summary>${t('添加计算列','Add a calculated column')}</summary>
      <div class="project-line">${select('left',t('左列','Left column'),choices(formula?.left))}
        ${select('op',t('运算','Operation'),options(operations,formula?.op))}
        ${select('right',t('右列','Right column'),choices(formula?.right))}</div>
      <label class="field">${t('新列名，留空不添加','New name, leave blank to skip')}<input name="derived" maxlength="80" value="${esc(formula?.name||'')}"></label></details>
      <p class="helper">${t('只保存方案和确定性处理结果。填补、缩放等参数在训练时拟合。','Only deterministic operations run here. Imputation and scaling are fitted during training.')}</p>
      <button type="submit" class="btn primary">${t('保存草稿并预览','Save draft and preview')}</button>
      <div data-plan-preview aria-live="polite"></div></form>`;
    const form=host.querySelector('form'),preview=form.querySelector('[data-plan-preview]');
    const input=name=>form.elements.namedItem(name);
    input('draft').onchange=()=>{
      const row=plans[Number(input('draft').value)-1];
      edit(sources.find(s=>s.id===row?.source)||source,row);
    };
    input('source').onchange=()=>edit(sources.find(s=>s.id===input('source').value),saved);
    let change=0;
    form.oninput=()=>{change++;preview.replaceChildren();};
    form.onsubmit=async event=>{
      event.preventDefault();
      event.stopPropagation();
      const stamp=++change;
      const fields=new FormData(form),value=k=>String(fields.get(k)||'').trim();
      const features=fields.getAll('keep').map(i=>cols[+i]);
      const mapping=Object.fromEntries(fields.getAll('keep').filter(i=>cols[+i]!==value('col-'+i)).map(i=>[cols[+i],value('col-'+i)]));
      const settings={task:'unsupervised',features,deduplicate:fields.has('deduplicate'),drop_missing:fields.has('drop_missing'),
        filters:value('column')?[{column:value('column'),op:value('comparison'),value:value('expected')}]:[],
        derived:value('derived')?[{name:value('derived'),op:value('op'),left:value('left'),right:value('right')}]:[]};
      preview.innerHTML=t('正在核对…','Checking…');
      try{
        const data=await api('/api/projects/recipes/review',{...context,name:value('name'),source:source.id,plan:settings,mapping});
        if(!form.isConnected||!await current()||!form.isConnected||change!==stamp)return;
        const counts=data.removed;
        preview.innerHTML=`<h3>${t('处理前后行数','Rows before and after')} · ${data.original_count} → ${data.count}</h3>
          <p>${t('筛除','Filtered')} ${counts.filtered||0} · ${t('缺失','Missing')} ${counts.missing_features} · ${t('重复','Duplicate')} ${counts.duplicates}</p>
          <p>${t('移除列','Removed')} · ${esc(data.dropped.join(', ')||'—')}</p>
          <p>${t('新增列','Added')} · ${esc(data.added.join(', ')||'—')}</p>
          <p>${t('输出列','Output')} · ${esc(data.columns.join(', '))}</p>
          <p class="helper">${esc(data.processor)} · ${data.content.slice(0,12)}</p>
          ${projectQuality(t,data.quality)}
          <button type="button" class="btn primary" data-publish-plan ${data.quality.blocked?'disabled':''}>${t('确认发布派生表','Confirm and publish table')}</button>`;
        preview.querySelector('button').onclick=()=>{
          if(form.isConnected&&change===stamp)publish({...context,draft_id:data.id,source:source.id,review:data.review,reviewed:true});
        };
      }catch(error){
        if(change===stamp)preview.innerHTML=`<p role="alert">${t(error.message,'Check columns, types, filters and project access.')}</p>`;
      }
    };
  }
  edit(sources[0]);
}
