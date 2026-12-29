// Keep parameter values in the open form only. Publishers must match a fresh full-result proof.
function bindProjectSQL(root,t,project,sources,saved,current,publish){
  const host=root.querySelector('#project-sql');
  const option=(id,name)=>'<option value="'+esc(id)+'">'+esc(name)+'</option>';
  host.innerHTML=`<form autocomplete="off">
    <div class="project-line"><label>${t('已保存的查询','Saved queries')}<select name="saved"></select></label>
    <label>${t('数据源','Source')}<select name="source">${sources.map(s=>option(s.id,projectSourceName(s,sources))).join('')}</select></label></div>
    <p data-schema class="helper"></p>
    <label class="field">SQL<textarea spellcheck="false" rows="5" maxlength="4096" name="statement" required></textarea></label>
    <p class="helper">${t('单表 SELECT 支持 AS 别名、AND 连接的命名参数条件和单列排序。请用 :参数名 绑定值，标识符使用英文字母、数字和下划线。','Use SELECT with aliases, AND conditions, named parameters such as :minimum and one sort column. Use ASCII identifiers.')}</p>
    <div class="project-line" data-params></div>
    <div class="project-line"><label>${t('查询名','Query name')}<input name="title" maxlength="60"></label>
    <button class="btn" type="button" data-save-query>${t('仅保存查询','Save query only')}</button>
    <button class="btn primary" type="submit">${t('只读预览','Read-only preview')}</button></div>
    <p class="helper">${t('保存时不记录参数值。可在另一标签页的任务记录中取消正在运行的查询。','Saved queries omit parameter values. To cancel an active query, open Task history in another tab.')}</p>
    <div data-query-result role="status"></div></form>`;
  const form=host.querySelector('form'),field=k=>form.elements.namedItem(k);
  const sql=field('statement'),source=field('source'),templates=field('saved'),title=field('title');
  const params=form.querySelector('[data-params]'),out=form.querySelector('[data-query-result]');
  const save=form.querySelector('[data-save-query]'),preview=form.querySelector('[type=submit]');
  const selected=()=>sources.find(s=>s.id===source.value);
  let seq=0;
  const invalidate=()=>{seq++;out.replaceChildren();};
  function options(){
    templates.innerHTML=option('','—')+saved.map((s,i)=>option(i,s.name)).join('');
  }
  function parameters(){
    const values=new Map(Array.from(params.querySelectorAll('input'),el=>[el.dataset.param,el.value]));
    const keys=new Set(Array.from(sql.value.matchAll(/:([a-z_][a-z0-9_]*)/ig),m=>m[1]));
    params.replaceChildren();
    for(const key of Array.from(keys).slice(0,16)){
      const label=document.createElement('label'),el=document.createElement('input');
      el.dataset.param=key;
      el.maxLength=512;
      el.value=values.get(key)||'';
      label.append(':'+key,el);
      params.append(label);
    }
  }
  function edit(row){
    invalidate();
    if(row)source.value=row.source;
    if(!selected())return;
    const tables=Object.entries(selected().tables);
    form.querySelector('[data-schema]').textContent=tables.map(([name,cols])=>name+' · '+cols.join(', ')).join(' / ');
    title.value=row?.name||'';
    sql.value=row?.sql||'SELECT '+tables[0][1].slice(0,4).join(', ')+' FROM '+tables[0][0];
    params.replaceChildren();
    parameters();
  }
  templates.onchange=()=>edit(saved[templates.value]);
  source.onchange=()=>{templates.value='';edit();};
  form.oninput=e=>{invalidate();if(e.target===sql)parameters();};
  function request(){
    return {project_id:project.id,revision:project.revision,source:source.value,version:selected().version,sql:sql.value};
  }
  async function run(store){
    const name=title.value.trim();
    if(store&&!name){title.focus();out.innerHTML=t('请填写查询名。','Enter a query name.');return;}
    const index=saved.findIndex(q=>q.name===name);
    if(store&&index>=0&&!confirm(projectText('覆盖已有同名查询？','Replace the existing query?')))return;
    const body={...request(),params:store?{}:Object.fromEntries(Array.from(params.querySelectorAll('input'),el=>[el.dataset.param,el.value]))};
    if(store)body.name=name;
    const stamp=++seq;
    save.disabled=preview.disabled=true;
    out.innerHTML=store?t('正在保存…','Saving…'):t('正在核对完整结果…','Checking all rows…');
    try{
      const data=await api('/api/projects/sql/'+(store?'save':'preview'),body);
      if(!form.isConnected||seq!==stamp||!await current()||seq!==stamp)return;
      if(store){
        if(index>=0)saved.splice(index,1);
        saved.unshift({source:body.source,name,sql:body.sql});
        options();
        templates.value='0';
        out.innerHTML=t('已保存查询，未执行。','Saved without running.');
        return;
      }
      if(!data.valid){out.innerHTML=t('没有匹配行。','No matching rows.');return;}
      out.innerHTML=`<p>${t('完整结果','Full result')} · ${data.rows} ${t('行','rows')} · ${data.bytes} B</p>
        <div class="table-wrap" tabindex="0"><table><caption>${t('脱敏样本','Masked sample')}</caption>
        <thead><tr>${data.columns.map(c=>'<th>'+esc(c)+'</th>').join('')}</tr></thead>
        <tbody>${data.sample.map(row=>'<tr>'+row.map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('')}</tbody></table></div>
        <p class="helper">SHA-256 · ${esc(data.sha256)}</p>
        <button class="btn primary" type="button" data-publish-query>${t('发布全量结果','Publish all rows')}</button>`;
      out.querySelector('button').onclick=()=>{
        if(seq===stamp&&form.isConnected&&confirm(project.name+' · '+data.rows+'\n'+projectText(
          '重新读取并发布全部匹配行？','Read again and publish all matching rows?')))publish({...body,proof:data.proof});
      };
    }catch(error){
      if(seq===stamp)out.innerHTML=t(error.message,'Check syntax, bindings, access and result limits.');
    }finally{save.disabled=preview.disabled=false;}
  }
  form.onsubmit=e=>{e.preventDefault();e.stopPropagation();run(false);};
  save.onclick=()=>run(true);
  options();
  edit();
}
