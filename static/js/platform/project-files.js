// Keep the local File inside this mounted form. Saving re-reads it and verifies the preview digest.
function projectUploadForm(t,project){
  return `<form id="project-upload" autocomplete="off">
    <h3>${t('上传订单或其他表格','Upload orders or another table')}</h3>
    <p class="helper">${t('UTF-8 CSV、XLSX 首表或 SQLite，最多 4 MiB。请保留首行列名，公式需转为实际值。',
      'UTF-8 CSV, the first XLSX sheet or SQLite, up to 4 MiB. Include column names and replace formulas with values.')}</p>
    <label class="field">${t('选择文件','Choose file')}<input type="file" accept=".csv,.xlsx,.sqlite,.sqlite3,.db" required name="sheet"></label>
    <div data-sqlite-picker></div>
    <label class="field">${t('项目表名','Table name')}<input required name="name" maxlength="60"></label>
    <p class="helper">${project.personal?t('仅你可见。','Only you can access this table.'):
      t('保存后，本项目中有数据权限的成员可用。','Once saved, members with data access can use this table.')}
    ${t('临时预览不会保存文件。','A temporary preview does not save the file.')}</p>
    <label class="field">${t('保留天数，留空为长期保留','Retention days, blank for no expiry')}<input type="number" min="1" max="3650" name="retention"></label>
    <p class="helper">${t('限期版本到期即停用，不能复制到长期保留的训练库或场景表。','Time-limited versions stop working at expiry and cannot be copied to long-term training or scenario storage.')}</p>
    <div data-rule-editor></div>
    <button class="btn primary" type="submit">${t('临时预览','Preview only')}</button>
    <button type="button" class="btn" data-project="assets">${t('取消','Cancel')}</button>
    <div data-sheet-preview aria-live="polite"></div>
  </form>`;
}

function bindProjectUpload(root,t,project,current,save){
  const form=root.querySelector('#project-upload'),preview=form.querySelector('[data-sheet-preview]');
  const file=form.elements.sheet,table=form.elements.namedItem('name');
  const editor=form.querySelector('[data-rule-editor]'),picker=form.querySelector('[data-sqlite-picker]');
  const sqlite=()=>/\.(sqlite3?|db)$/i.test(file.files[0]?.name||'');
  const caption=()=>form.querySelector('[type=submit]').textContent=sqlite()&&!picker.firstChild?
    t('读取表名','List tables'):t('临时预览','Preview only');
  let columns=[],dictionary={};
  const reset=()=>{columns=[];dictionary={};editor.replaceChildren();preview.replaceChildren();};
  const lock=value=>{
    for(const el of form.querySelectorAll('input,select,[type=submit],[data-store-sheet]'))el.disabled=value;
  };
  form.oninput=event=>{
    if(event.target===file||event.target===table||event.target.name==='sqlite_table')return reset();
    const rule=event.target.closest('[data-rule]');
    if(rule)rule.dataset.edited='true';
    preview.replaceChildren();
  };
  file.onchange=()=>{
    picker.replaceChildren();caption();
    if(!table.value&&file.files[0])table.value=file.files[0].name.replace(/\.[^.]+$/,'').slice(0,60);
    reset();
  };
  const fail=message=>{
    preview.innerHTML=`<p role="alert" class="note error">${message}</p>`;
  };
  async function submit(review){
    const source=file.files[0];
    if(!source||!form.reportValidity())return;
    if(!source.size||source.size>4*1024**2||!(/\.(csv|xlsx|sqlite3?|db)$/i).test(source.name)){
      fail(t('请选择不超过 4 MiB 的非空 CSV、XLSX 或 SQLite 文件。','Select a nonempty CSV, XLSX or SQLite file up to 4 MiB.'));
      return;
    }
    dictionary={...dictionary,...readProjectDictionary(form,columns)};
    const policies=readProjectPolicies(form,columns);
    const retain_days=Number(form.elements.retention.value)||null;
    lock(true);
    preview.innerHTML=t('正在核对文件…','Checking file…');
    try{
      const content=await readFileBase64(source);
      if(!form.isConnected||!await current()||!form.isConnected)return;
      const body={project_id:project.id,revision:project.revision,name:table.value.trim(),
        dictionary,policies,retain_days,format:sqlite()?'sqlite':source.name.split('.').pop().toLowerCase(),content};
      if(sqlite()&&picker.firstChild)body.sqlite_table=form.elements.sqlite_table.value;
      if(review){
        save({...body,review:review.review,base_version:review.base_version,submission_id:crypto.randomUUID().replaceAll('-','')});
        return;
      }
      const info=await api('/api/projects/files/preview',body);
      if(!form.isConnected||!await current()||!form.isConnected)return;
      if(info.sqlite_tables){
        picker.innerHTML=`<label class="field">${t('SQLite 数据表','SQLite table')}<select required name="sqlite_table">
          <option value="">${t('请选择','Select a table')}</option>
          ${info.sqlite_tables.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('')}</select></label>
          <p class="helper">${t('只转换所选表，保存时会保留整个数据库原件。NULL 将转为空单元格。','Only the selected table is converted. Saving retains the entire database. NULL becomes an empty cell.')}</p>`;
        caption();preview.replaceChildren();form.elements.sqlite_table.focus();return;
      }
      columns=info.columns;
      editor.innerHTML=projectDictionary(t,columns,info.quality.dictionary)+projectPolicies(t,columns,policies);
      const note=info.base_version?t('已有同名表。保存为新版本，保留旧版本。','This name exists. Saving adds a version and retains earlier versions.'):
        t('保存将创建项目表。','Saving creates a project table.');
      preview.innerHTML=`<h3>${esc(table.value)} · v${info.revision}</h3>
        <p>${fmt(info.count)} ${t('行','rows')} · ${info.columns.length} ${t('列','columns')} · ${fmt(info.size)} B</p>
        ${info.sqlite?`<p>SQLite · ${esc(info.sqlite.table)} · ${t('排序','Order')} ${esc(info.sqlite.order.join(', '))}</p>
          <details><summary>${t('实际字段类型','Observed column types')}</summary>${Object.entries(info.sqlite.types).map(([k,v])=>`<p>${esc(k)} · ${esc(v.join(' / '))}</p>`).join('')}</details>`:''}
        <div class="table-wrap" tabindex="0"><table><caption>${t('脱敏预览，最多 5 行','Masked preview, up to 5 rows')}</caption>
        <thead><tr>${info.columns.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${info.rows.map(row=>`<tr>${row.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
        <p class="helper">${t('原件','Original')} · ${info.original.slice(0,12)} · ${t('规范化表','Normalized')} · ${info.content.slice(0,12)}</p>
        ${projectQuality(t,info.quality)}
        <p>${note} ${info.sqlite?'':t('原件将完整保留，包括 Excel 的其他工作表。','The original file is kept, including other Excel sheets.')}</p>
        ${info.quality.blocked?'':`<button class="btn primary" type="button" data-store-sheet>${t('保存到项目','Save to project')}</button>`}`;
      if(!info.quality.blocked)preview.querySelector('[data-store-sheet]').onclick=()=>submit(info);
    }catch(error){
      if(form.isConnected)fail(t(error.message,'Preview failed. Check file size, encoding, headings, formulas, empty columns and project access.'));
    }finally{lock(false);}
  }
  form.onsubmit=event=>{
    event.preventDefault();
    event.stopPropagation();
    submit(null);
  };
}
