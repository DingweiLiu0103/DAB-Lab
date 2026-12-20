function importInvoices(){
  modal('导入票据',`<form id="modal-form" class="invoice-import">
    <fieldset id="invoice-inputs">
      <label class="field">题集名称<input id="invoice-name" maxlength="80" required placeholder="例如  12 月差旅票据"></label>
      <input hidden multiple id="invoice-files" type="file" accept=".jpg,.jpeg,.png,.pdf">
      <button type="button" id="invoice-drop">
        <strong>拖放文件到这里，或点击选择</strong><span>PDF、JPG、PNG · 最多 50 份，单份 12 MB，总计 32 MB</span>
      </button>
      <div class="invoice-bar"><b id="invoice-count" aria-live="polite"></b>
        <button type="button" class="text-btn" id="invoice-clear">清空文件</button></div>
      <p class="helper">每份文件对应一道题。PDF 每份最多 10 页，所有票据合计最多 100 页。</p>
      <div class="invoice-bar"><h3>评分字段与答案</h3>
        <div>
          <button type="button" class="text-btn" id="invoice-template">下载 Excel 模板</button>
          <button type="button" class="btn small" id="invoice-labels">读取答案表</button>
          <input hidden type="file" id="invoice-sheet" accept=".xlsx,.json">
          <button type="button" class="btn small" id="invoice-add">＋ 添加字段</button>
        </div>
      </div>
      <p class="helper">可直接填表，或导入 .xlsx / .json 替换当前字段和答案。按文件名匹配，票号请用文本保留前导零。</p>
      <details class="invoice-example"><summary>答案表示例</summary><p>Excel 第一列为「文件名」，其余列名是字段名。JSON 按以下结构填写。</p>
        <pre class="sample-code">{"车票.jpg": {"车次": "G001", "金额": "132.50", "日期": "2026-01-02"}}</pre></details>
      <div id="invoice-status" class="helper" role="status"></div>
      <div class="table-wrap" id="invoice-grid"></div>
    </fieldset>
    <p class="helper">导入时仅在本机处理。开始评测后，图片会发送至所选模型接口。标准答案仅用于本地判分。</p>
    ${formActions('导入题集')}
  </form>`);
  const files=new Map(), values=new Map(), grid=$('#invoice-grid'), drop=$('#invoice-drop');
  const notice=$('#invoice-status'),form=$('#modal-form'),controls=$('#invoice-inputs');
  const type=name=>/金额|总额|价税合计|票价|实付/.test(name)?'money':/日期/.test(name)?'date':'text';
  const label=(name,kind)=>({name,kind:kind||type(name)});
  let fields=['发票类型','发票号码','发票金额','发票日期'].map(name=>label(name));
  const names=()=>Array.from(files.keys());
  const extra=()=>Array.from(values.keys()).filter(name=>!files.has(name));
  function update(){
    const total=Array.from(files.values()).reduce((n,file)=>n+file.size,0);
    $('#invoice-count').textContent=files.size?files.size+' 份 · '+(total<1048576?Math.ceil(total/1024)+' KB':(total/1048576).toFixed(2)+' MB'):'尚未选择文件';
    $('#invoice-clear').hidden=!files.size;
    $('#invoice-add').disabled=fields.length>=24;
    const missing=extra();
    notice.textContent=missing.length?'答案表中尚无对应文件的行（请补选文件或重读答案表） · '+missing.join('、'):'';
    const cols=fields.map(({name,kind},col)=>`<th>
      <div class="invoice-col"><input aria-label="第 ${col+1} 个字段名" data-field="${col}" maxlength="40" required value="${esc(name)}" placeholder="字段名">
      <button type="button" data-drop-field="${col}" aria-label="移除第 ${col+1} 个字段" class="text-btn" ${fields.length===1?'disabled':''}>×</button></div>
      <select data-kind="${col}" aria-label="第 ${col+1} 个字段的评分类型">${Object.entries({text:'文本',money:'金额',date:'日期'}).map(([key,val])=>`<option value="${key}" ${kind===key?'selected':''}>${val}</option>`).join('')}</select></th>`).join('');
    const rows=names().map((name,i)=>`<tr>
      <th scope="row">${esc(name)} <button class="text-btn" type="button" data-drop-file="${i}" aria-label="移除 ${esc(name)}">移除</button></th>
      ${fields.map((field,col)=>`<td><input required maxlength="512" data-cell="${col}" data-row="${i}" aria-label="${esc(name)} 第 ${col+1} 列" value="${esc(values.get(name)?.[col]||'')}"></td>`).join('')}</tr>`).join('');
    grid.innerHTML=`<table><thead><tr><th>文件名</th>${cols}</tr></thead><tbody>${rows}</tbody></table>`;
  }
  function error(message=''){
    $('#form-error').textContent=message;
    if(message)$('#form-error').scrollIntoView({block:'nearest'});
  }
  function addFiles(list){
    if(controls.disabled)return;
    error();
    const next=new Map(files), used=new Set(names().map(n=>n.toLowerCase()));
    for(const file of list){
      if(!/\.(png|jpe?g|pdf)$/i.test(file.name))return error('仅支持 PDF、JPG、PNG 文件');
      if(file.size>12*1048576||!file.size)return error(file.name+' 为空或超过 12 MB');
      if(used.has(file.name.toLowerCase()))return error('文件名重复 · '+file.name);
      next.set(file.name,file);used.add(file.name.toLowerCase());
    }
    if(next.size>50||Array.from(next.values()).reduce((n,f)=>n+f.size,0)>32*1048576)return error('最多选择 50 份，总大小不能超过 32 MB');
    for(const [name,f] of next){
      files.set(name,f);
      if(!values.has(name))values.set(name,[]);
    }
    update();
  }
  drop.onclick=()=>$('#invoice-files').click();
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('over');};
  drop.ondragleave=()=>drop.classList.remove('over');
  drop.ondrop=e=>{e.preventDefault();drop.classList.remove('over');addFiles(e.dataTransfer.files);};
  $('#invoice-files').onchange=e=>{addFiles(e.target.files);e.target.value='';};
  $('#invoice-clear').onclick=()=>{files.clear();values.clear();update();error();};
  $('#invoice-add').onclick=()=>{
    fields.push(label(''));update();
    grid.querySelector('[data-field="'+(fields.length-1)+'"]').focus();
  };
  grid.oninput=e=>{
    const {field,kind,row,cell}=e.target.dataset;
    if(field!=null)fields[field].name=e.target.value;
    if(kind!=null)fields[kind].kind=e.target.value;
    if(row!=null)values.get(names()[row])[cell]=e.target.value;
  };
  grid.onclick=e=>{
    const {dropField,dropFile}=e.target.dataset;
    if(dropField!=null){
      fields.splice(Number(dropField),1);
      for(const line of values.values())line.splice(Number(dropField),1);
      update();
    }
    if(dropFile!=null){
      const name=names()[dropFile];files.delete(name);values.delete(name);update();
    }
  };
  async function readSheet(fn){
    const submit=form.querySelector('[type=submit]');
    try{
      error();controls.disabled=submit.disabled=true;
      await fn();
    }catch(e){if(form.isConnected)error(e.message);}
    finally{controls.disabled=submit.disabled=false;}
  }
  $('#invoice-template').onclick=()=>readSheet(async()=>{
    const result=await api('/api/invoices/template',{filenames:names(),fields});
    if(form.isConnected)downloadLocalFile('票据答案.xlsx',new Blob([Uint8Array.from(atob(result.content),c=>c.charCodeAt(0))]));
  });
  $('#invoice-labels').onclick=()=>$('#invoice-sheet').click();
  $('#invoice-sheet').onchange=event=>{
    const file=event.target.files[0];event.target.value='';
    if(!file)return;
    readSheet(async()=>{
      if(file.size>2*1048576)throw Error('答案表大小不能超过 2 MB');
      const data=await api('/api/invoices/labels',{name:file.name,content:await readFileBase64(file)});
      if(!form.isConnected)return;
      const prior=new Map(fields.map(f=>[f.name,f.kind]));
      fields=data.columns.map(key=>label(key,prior.get(key)));
      values.clear();
      for(const [name,entry] of Object.entries(data.answers))values.set(name,fields.map(f=>entry[f.name]));
      for(const name of names())if(!values.has(name))values.set(name,[]);
      update();
      if(!extra().length)notice.textContent='已读入 '+file.name+'。请核对评分类型和答案。';
    });
  };
  update();
  bindForm(async()=>{
    if(!files.size)throw Error('请选择票据文件');
    if(extra().length)throw Error('请先解决文件名不匹配的问题');
    if(new Set(fields.map(f=>f.name.trim())).size!==fields.length)throw Error('字段名不能重复');
    const answers=Object.fromEntries(names().map(name=>[name,Object.fromEntries(fields.map((f,i)=>[f.name,values.get(name)[i]]))]));
    controls.disabled=true;
    try{
      const uploads=[];
      for(const [name,file] of files)uploads.push({name,content:await readFileBase64(file)});
      const ds=await api('/api/invoices/import',{name:$('#invoice-name').value,fields,answers,files:uploads});
      Object.assign(datasetView,initialDatasetView,{source:'invoice'});
      history.replaceState(null,'','#datasets/invoice');
      toast(ds.name+' · '+ds.task_count+' 份票据已就绪');
    } finally{controls.disabled=false;}
  });
}
