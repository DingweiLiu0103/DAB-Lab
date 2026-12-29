function invoiceImage(id) {
  const src='/api/invoices/'+encodeURIComponent(id);
  return `<a class="invoice-image" href="${src}" target="_blank" rel="noopener" title="打开原图"><img src="${src}" alt="票据页面 ${esc(id)}" loading="lazy"></a>`;
}
function invoicePreview(d) {
  modal(d.name,`<div class="invoice-preview">
    <div class="invoice-controls"><select id="invoice-choice" aria-label="选择发票">${d.tasks.map((t,i)=>`<option value="${i}">${esc(t.filename)} · ${t.image_ids.length} 页</option>`).join('')}</select>
    <span>${d.tasks.length} 份票据 · ${d.tasks.reduce((n,t)=>n+t.image_ids.length,0)} 页</span></div>
    ${d.id.startsWith('invoice-user-')?'<button type="button" id="invoice-relabel" class="btn small">修订标注</button>':''}
    ${d.visual?`<p>${esc(d.visual.question)}</p><p>${d.visual.allow_images?'评测时须确认图片外发':'仅限本地查看'}</p>
      <details><summary>原页裁剪与证据坐标</summary>${d.visual.pages.map(p=>`<p>第 ${p.page} 页 · ${p.width} × ${p.height} · 裁剪 ${p.crop.join(', ')} · 证据 ${p.evidence?.join(', ')||'—'}</p>`).join('')}</details>`:''}
    <div id="invoice-sample"></div>
    <p class="helper">票号保留前导零，金额和日期按规范化后的值判分。所选字段全部正确才算整票通过。</p></div>`);
  const select=$('#invoice-choice');
  function display() {
    const task=d.tasks[Number(select.value)];
    $('#invoice-sample').innerHTML=`<details><summary>参考答案</summary>${Object.entries(task.expected).map(([k,v])=>keyval(k,esc(v))).join('')}</details>`+task.image_ids.map(invoiceImage).join('');
  }
  select.addEventListener('change',display);
  const revise=$('#invoice-relabel');
  if(revise)revise.onclick=()=>reviseInvoices(d,d.tasks[Number(select.value)].id);
  display();
}
// OCR accuracy counts field decisions, not characters. Each repeat is a separate observation.
const ocrState={filter:'all',query:'',field:''};
const ocrListScores=new Map();
function ocrCounts(model) {
  const values=Object.values(model.invoice_fields||{});
  const passed=values.reduce((n,v)=>n+v.passed,0), scored=values.reduce((n,v)=>n+v.scored,0);
  return {passed,scored,rate:scored?passed/scored:null};
}
async function loadOcrList(next){
  const ids=next.experiments.filter(e=>e.grading_kind==='invoice'&&e.models.length===1&&e.status==='completed'&&!ocrListScores.has(e.id)).slice(0,15).map(e=>e.id);
  if(!ids.length)return;
  // Only cache aggregate numbers. Do not put invoice contents in the experiment index.
  const result=await api('/api/reports',{experiment_ids:ids});
  for(const g of result.groups)for(const m of g.models)ocrListScores.set(m.experiment_id,ocrCounts(m));
  return true;
}
function ocrModels(e){
  return e.models.map(model=>{
    const rows=e.results.filter(r=>r.model_id===model.id && typeof r.passed==='boolean');
    const fields=Object.create(null);
    for(const r of rows)for(const [k,f] of Object.entries(r.grading.fields)){
      const s=fields[k]??={scored:0,passed:0};
      s.scored++;
      if(f.passed)s.passed++;
    }
    return {model_name:model.name,version:model.version,passed:rows.filter(r=>r.passed).length,
      scored:rows.length,total:e.total/e.models.length,invoice_fields:fields};
  });
}
function ocrSummary(models,trials=[]){
  if(models.length!==1){
    return reportTable(['模型','字段准确率','整票全对率','错误字段','已评分 / 计划'],models.map(m=>{
      const f=ocrCounts(m);
      return [esc(modelLabel(m)+thinkingSuffix(m)),ocrRate(f.passed,f.scored),ocrRate(m.passed,m.scored),
        f.scored?fmt(f.scored-f.passed):'—',fmt(m.scored)+' / '+fmt(m.total)];
    }));
  }
  const m=models[0], f=ocrCounts(m);
  const count=(a,b)=>fmt(a)+' / '+fmt(b);
  const first=trials.find(r=>r.passed===false && r.grading?.fields);
  const repeated=trials.some(r=>r.repeat>0);
  const issue=first?ocrMistakes(first).map(([key])=>key).join('、'):'';
  return `<div class="metrics ocr-metrics">
    ${metric('OCR 字段准确率',pct(f.rate),count(f.passed,f.scored)+' 个字段正确')}
    ${metric('整票全对率',pct(m.scored?m.passed/m.scored:null),count(m.passed,m.scored)+(repeated?' 次全部正确':' 份票据全对'))}
    ${metric(repeated?'整票错误次数':'错票数',m.scored?fmt(m.scored-m.passed):'—',f.scored?'共 '+fmt(f.scored-f.passed)+' 个字段错误':'暂无评分')}
    ${first&&m.total===m.scored?metric(m.scored-m.passed===1?'错误样本':'首个错误样本',action(esc(first.grading.filename)+' ↗','ocr-review',first.id,'text-btn ocr-first'),esc(issue)):metric('已评分 / 计划',fmt(m.scored)+'<small>/ '+fmt(m.total)+'</small>',m.scored===m.total?'全部完成':'未评分不计入准确率')}
  </div>`;
}
function ocrRate(passed,scored){
  return scored?`<b>${pct(passed/scored)}</b> <small>${passed}/${scored}</small>`:'—';
}
function ocrMistakes(r){
  return r.passed===false?Object.entries(r.grading.fields).filter(([,f])=>!f.passed):[];
}
function ocrReason(r,f){
  if(r.grading.valid_json===false)return 'JSON 格式错误';
  if(f.actual==null||f.actual==='')return '漏识别';
  const norm=v=>String(v).normalize('NFKC').trim();
  return norm(f.expected).includes(norm(f.actual))?'识别不完整':norm(f.actual).includes(norm(f.expected))?'多余内容':'内容不符';
}
function visibleOcrRows(list){
  const order=r=>r.passed===false?0:r.passed==null?1:2;
  return list.filter(r=>{
    if(ocrState.filter==='failed'&&r.passed!==false||ocrState.filter==='unscored'&&r.passed!=null)return false;
    if(ocrState.field&&!ocrMistakes(r).some(([k])=>k===ocrState.field))return false;
    const terms=[r.task_id,r.grading.filename,r.ocrLabel,r.model_name,...Object.values(r.grading.fields).flatMap(f=>[f.expected,f.actual])];
    return terms.join(' ').toLowerCase().includes(ocrState.query.trim().toLowerCase());
  }).sort((a,b)=>order(a)-order(b));
}
function ocrCsv(rows){
  const table=[['模型','票据','题目','重复序号','字段','模型识别','标准答案','结果']];
  for(const r of visibleOcrRows(rows.filter(r=>r.grading?.fields))){
    for(const [key,f] of Object.entries(r.grading.fields)){
      if(ocrState.field&&ocrState.field!==key)continue;
      table.push([r.ocrLabel||r.model_name,r.grading.filename,r.task_id,r.repeat+1,key,
        f.actual,f.expected,r.passed==null?'未评分':f.passed?'正确':ocrReason(r,f)]);
    }
  }
  const cell=value=>{
    const raw=String(value??'');
    const safe=/^\s*[=+@-]|^[\t\r\n]/.test(raw)?"'"+raw:raw;
    return '"'+safe.replace(/"/g,'""')+'"';
  };
  return '\ufeff'+table.map(row=>row.map(cell).join(',')).join('\r\n');
}
function ocrReview(rows){
  const list=rows.filter(r=>r.grading?.fields);
  const errors=list.filter(r=>r.passed===false), missing=list.filter(r=>r.passed==null);
  const fields=[...new Set(list.flatMap(r=>Object.keys(r.grading.fields)))];
  const labels=new Set(list.map(r=>r.ocrLabel||r.model_name)).size>1;
  const repeated=list.some(r=>r.repeat>0);
  const visible=visibleOcrRows(list);
  const body=visible.map(r=>{
    const g=r.grading, wrong=ocrMistakes(r);
    const label=[labels?r.ocrLabel||r.model_name:'',repeated?'第 '+(r.repeat+1)+' 次':''].filter(Boolean).join(' · ');
    const info=`<td>${action(esc(g.filename),'ocr-review',r.id,'text-btn row-title')}${label?`<div class="subline">${esc(label)}</div>`:''}</td>`;
    const cells=wrong.length?wrong.map(([k,f])=>`<div class="ocr-diff">
      <strong>${esc(k)}<small>${ocrReason(r,f)}</small></strong><span>${esc(f.actual||'—')}</span><span>${esc(f.expected)}</span></div>`).join(''):
      `<span class="muted">${r.passed?'全部字段正确':esc(r.error||'未评分')}</span>`;
    return `<tr class="${wrong.length?'ocr-wrong':''}">${info}<td>${r.passed==null?resultLabel(r):`${wrong.length?'×':'✓'} ${Object.keys(g.fields).length-wrong.length} / ${Object.keys(g.fields).length}`}</td>
      <td>${cells}</td><td>${action('对照原图','ocr-review',r.id,'text-btn')}</td></tr>`;
  }).join('');
  return `<section class="ocr-review"><div class="ocr-tools"><h2>样本核对</h2>
    ${filterButtons([['all','全部 '+list.length],['failed','错票 '+errors.length],...(missing.length?[['unscored','未评分 '+missing.length]]:[])],ocrState.filter,'ocr-filter')}
    <select id="ocr-field" aria-label="筛选错误字段"><option value="">按错误字段筛选</option>${fields.map(k=>`<option ${ocrState.field===k?'selected':''} value="${esc(k)}">${esc(k)} · ${errors.filter(r=>r.grading.fields[k]?.passed===false).length}</option>`).join('')}</select>
    <input type="search" id="ocr-search" class="search" aria-label="搜索票据、模型或字段值" placeholder="搜索票据、模型或字段值" value="${esc(ocrState.query)}">
    ${visible.length?action('导出字段 CSV','ocr-csv','','btn small'):''}</div>
    ${body?`<div class="table-wrap"><table class="ocr-list"><thead><tr><th>样本</th><th>正确字段</th><th><div class="ocr-diff"><span>错误字段</span><span>模型识别</span><span>标准答案</span></div></th><th>核对</th></tr></thead><tbody>${body}</tbody></table></div>`:
      `<p class="helper">${list.length?'没有符合条件的样本':'暂无识别结果'}</p>`}</section>`;
}
function invoiceResult(r){
  const g=r.grading;
  if(!g?.fields)return '';
  const rows=Object.entries(g.fields).map(([field,f])=>{
    const wrong=r.passed===false&&!f.passed;
    return `<tr class="${wrong?'ocr-wrong':''}"><th>${esc(field)}</th><td>${esc(f.actual||'—')}</td><td>${esc(f.expected)}</td><td>${r.passed==null?'未评分':wrong?ocrReason(r,f):'正确'}</td></tr>`;
  }).join('');
  return `<table class="invoice-fields"><thead><tr><th>字段</th><th>模型识别</th><th>标准答案</th><th>结果</th></tr></thead><tbody>${rows}</tbody></table>`;
}
function reviewOcr(id){
  const rows=route.page==='report'?reportView.ocrTrials:detail.results;
  const row=rows.find(r=>r.id===id);
  if(!row)return;
  const g=row.grading, pages=g.image_ids;
  traceData=row;
  modal(g.filename+' · 样本核对',`<div class="ocr-compare"><div>
    <div class="ocr-picture-tools"><select aria-label="选择页码" ${pages.length===1?'disabled':''}>${pages.map((_,i)=>`<option value="${i}">第 ${i+1} / ${pages.length} 页</option>`).join('')}</select>
    <button type="button" class="text-btn">放大</button>
    <a target="_blank" rel="noopener">打开原图 ↗</a></div>
    <div class="ocr-sheet"><img alt="${esc(g.filename)}"></div></div>
    <div><div class="ocr-model">${resultLabel(row)} <b>${esc(row.ocrLabel||row.model_name)}</b> · 第 ${row.repeat+1} 次</div>
      ${row.error?`<p class="note error">${esc(row.error)}</p>`:''}
      ${invoiceResult(row)}
      <details ${g.valid_json===false?'open':''}><summary>模型原始输出</summary><pre class="sample-code">${esc(row.answer||'—')}</pre></details>
      ${action('运行记录','ocr-trace',row.id,'text-btn')}
      ${row.dataset_id?.startsWith('invoice-user-')?'<button type="button" id="invoice-relabel" class="btn small">修订标注</button>':''}
      <div id="invoice-relabel-error" class="inline-error" role="alert"></div></div></div>`);
  const revise=$('#invoice-relabel');
  if(revise)revise.onclick=async()=>{
    revise.disabled=true;
    try{
      const bank=await api('/api/datasets/'+encodeURIComponent(row.dataset_id));
      if(!revise.isConnected)return;
      const task=bank.tasks.find(t=>t.id===row.task_id);
      if(!task||JSON.stringify(task.image_ids)!==JSON.stringify(pages))throw Error('原图版本不一致，请重新查看题集。');
      reviseInvoices(bank,task.id);
    }catch(error){
      if(revise.isConnected){revise.disabled=false;$('#invoice-relabel-error').textContent=error.message;}
    }
  };
  const viewer=$('.ocr-sheet'), img=viewer.querySelector('img'), select=$('.ocr-picture-tools select'), zoom=$('.ocr-picture-tools button');
  const magnify=large=>{viewer.classList.toggle('large',large);zoom.textContent=large?'适应窗口':'放大';};
  select.onchange=()=>{
    const url='/api/invoices/'+encodeURIComponent(pages[Number(select.value)]);
    img.src=url;$('.ocr-picture-tools a').href=url;
    magnify(false);viewer.scrollTop=viewer.scrollLeft=0;
  };
  zoom.onclick=()=>magnify(!viewer.classList.contains('large'));
  img.onclick=event=>{
    const bounds=img.getBoundingClientRect(), x=(event.clientX-bounds.left)/bounds.width,y=(event.clientY-bounds.top)/bounds.height;
    zoom.click();
    viewer.scrollLeft=img.width*x-viewer.clientWidth/2;viewer.scrollTop=img.height*y-viewer.clientHeight/2;
  };
  select.onchange();
}

// Keep edits only in this dialog. Never prefill a corrected label from model output.
function reviseInvoices(bank,initial){
  const fields=Object.keys(bank.fields),edits=new Map();
  const kinds={text:'文本，保留前导零',money:'金额，最多两位小数',date:'日期，YYYY-MM-DD'};
  modal('修订标注 · '+bank.name,`<form id="modal-form" class="ocr-relabel" autocomplete="off">
    <p class="helper">从 ${esc(bank.revision)} 另存完整题集。原图、旧标注与已有成绩保留，不会发起模型请求。</p>
    <div class="ocr-compare">
      <div><label class="field">选择票据<select id="revise-invoice">${bank.tasks.map(t=>
        `<option value="${esc(t.id)}" ${t.id===initial?'selected':''}>${esc(t.filename)} · ${fmt(t.image_ids.length)} 页</option>`).join('')}</select></label>
        <div class="ocr-originals"></div>
      </div>
      <div><div class="ocr-labels"></div>
        <div class="ocr-relabel-tools"><span id="revise-count" aria-live="polite"></span>
          <button type="button" class="text-btn" id="revise-reset">还原这份票据</button></div>
        <label class="check"><input type="checkbox" id="revise-reviewed" required> 已对照原图核对所有修改</label>
        ${formActions('另存新版本')}
      </div>
    </div>
  </form>`);
  const form=$('#modal-form'),select=$('#revise-invoice'),reviewed=$('#revise-reviewed');
  const original=form.querySelector('.ocr-originals'),box=form.querySelector('.ocr-labels');
  const current=()=>bank.tasks.find(t=>t.id===select.value);
  const count=()=>{
    const edited=edits.size;
    form.dataset.dirty=String(!!edited);
    $('#revise-count').textContent='已修改 '+fmt(edited)+' / '+fmt(bank.tasks.length)+' 份';
    $('#revise-reset').disabled=!edits.has(select.value);
    form.querySelector('[type=submit]').disabled=!edited||!reviewed.checked;
    for(const option of select.options){
      const t=bank.tasks[option.index];
      option.textContent=(edits.has(t.id)?'已改 · ':'')+t.filename+' · '+fmt(t.image_ids.length)+' 页';
    }
  };
  const display=()=>{
    const t=current(),values=edits.get(t.id)||t.expected;
    original.innerHTML=t.image_ids.map(invoiceImage).join('');
    original.scrollTop=0;
    box.innerHTML=fields.map((name,i)=>`<label class="field">${esc(name)}
      <input type="text" data-label-index="${i}" required maxlength="512">
      <small>${esc(kinds[bank.fields[name]])} · 原值 ${esc(t.expected[name])}</small></label>`).join('');
    for(const input of box.querySelectorAll('input'))input.value=values[fields[input.dataset.labelIndex]];
    count();
  };
  box.oninput=()=>{
    const t=current(),inputs=box.querySelectorAll('input');
    const values=Object.fromEntries(fields.map((name,i)=>[name,inputs[i].value]));
    if(fields.some(k=>values[k]!==t.expected[k]))edits.set(t.id,values);
    else edits.delete(t.id);
    reviewed.checked=false;
    $('#form-error').textContent='';
    count();
  };
  $('#revise-reset').onclick=()=>{
    edits.delete(select.value);
    reviewed.checked=false;
    $('#form-error').textContent='';
    display();
  };
  select.onchange=display;
  reviewed.onchange=count;
  display();
  bindForm(async()=>{
    const result=await api('/api/invoices/revise',{
      dataset_id:bank.id,revision:bank.revision,answers:Object.fromEntries(edits),reviewed:reviewed.checked
    });
    form.dataset.dirty='false';
    toast('已保存 '+result.revision+'，可在数据集中查看或发起评测。');
  },()=>reviewed.checked&&edits.size>0);
}
