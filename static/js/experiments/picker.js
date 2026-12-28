// The pinned catalog owns the official question list. A local dataset only
// makes that exact version runnable; it never replaces the catalog's scope.
function quickSample(group) {
  const ids=group.tasks.map(t=>t.id), fixed=['bill-01','bill-05','bill-07'];
  return group.id==='invoice-zh-v2'&&fixed.every(id=>ids.includes(id))?fixed:ids.slice(0,3);
}
function experimentBank(clone,datasetId) {
  const local=new Map(state.datasets.map(d=>[d.id,d]));
  const catalog=state.official_dab?.datasets||[];
  const previous=new Map((clone?.manifest.datasets||[]).map(d=>[d.id,d]));
  const groups=[];
  function official(spec,noHints) {
    const {id,ids,count,ready,status,saved}=officialAvailability(spec,local,noHints);
    const metadata=new Map((spec.questions||[]).map(t=>[t.id,t]));
    const tasks=ids.map(taskId=>{
      const q=metadata.get(taskId);
      const tags=questionTags(q?.tags,spec.name);
      return {id:taskId,question:q?.question||'',tags};
    });
    return {id,name:spec.name,skill:datasetProfile(spec).skill,source:noHints?'plain':'official',tasks,count,status,ready,
      engines:spec.engines||saved?.engines||[]};
  }
  groups.push(...catalog.map(d=>official(d,false)));
  for(const d of state.datasets) {
    if(d.source==='dab-official') continue;
    const tasks=['invoice','scenario-text','scenario-table'].includes(d.source)&&d.questions?d.questions:(d.task_ids||[]).map(id=>({id,question:'',tags:[]}));
    groups.push({id:d.id,name:d.name,skill:datasetProfile(d).skill,source:localCategory(d),engines:d.engines||[],tasks,
      count:d.task_count,ready:!dbErrors.has(d.id),status:dbErrors.has(d.id)?'连接异常':d.scored_count<d.task_count?`${d.scored_count} 题可评分`:'已就绪'});
  }
  // Both versions can be installed from the picker, even on a fresh workspace.
  groups.push(...catalog.map(d=>official(d,true)));
  if(clone?.diagnostic){
    for(let i=groups.length-1;i>=0;i--){
      const group=groups[i],subset=previous.get(group.id);
      if(!subset){groups.splice(i,1);continue;}
      const ids=new Set(subset.tasks.map(t=>t.id));
      group.tasks=group.tasks.filter(t=>ids.has(t.id));
      group.count=group.tasks.length;
    }
  }
  const target=clone?.manifest.datasets[0]?.id || datasetId;
  let source=groups.find(d=>d.id===target)?.source || groups[0]?.source;
  // Older runs could combine hinted and unhinted snapshots. Preserve both IDs
  // when replaying without counting either version twice in the official list.
  const originals=groups.filter(g=>previous.has(g.id));
  if(new Set(originals.map(g=>g.source)).size>1) {
    source='replay';
    groups.push(...originals.map(g=>({...g,source,name:g.name+(g.source==='plain'?' · 无提示':g.source==='official'?' · 带提示':'')})));
  }

  for(const group of groups) {
    const original=previous.get(group.id);
    const active=clone?Boolean(original):group.id===datasetId;
    const ids=original?original.tasks.map(t=>t.id):group.tasks.map(t=>t.id);
    const quick=!clone && group.source==='invoice';
    group.initial=group.ready && active;
    group.selected=new Set(group.initial?(quick?quickSample(group):ids):[]);
  }
  const total=clone?.diagnostic?originals.reduce((sum,g)=>sum+g.count,0):
    state.official_dab?.catalog_tasks||catalog.reduce((sum,spec)=>sum+spec.tasks,0);
  return {groups,source,total,diagnostic:!!clone?.diagnostic};
}
function bankSummary(groups,total) {
  const count=groups.reduce((n,g)=>n+g.count,0);
  const available=groups.reduce((n,g)=>n+(g.ready?g.count:0),0);
  const official=['official','plain'].includes(groups[0]?.source);
  const mongo=groups.some(g=>g.engines.includes('mongodb'));
  const complete=official && count>0 && count===total && available===total &&
    new Set(groups.map(g=>g.id)).size===groups.length;
  return {count:official?total:count,available,complete,official,mongo};
}
function datasetChoices(bank) {
  const labels={...sourceNames,plain:'官方 DAB · 无提示'};
  const sources=[...new Set(bank.groups.map(d=>d.source))];
  const invoices=bank.groups.filter(d=>d.source==='invoice');
  const first=invoices.find(d=>d.initial)||invoices[0];
  const active=bank.groups.filter(d=>d.source===bank.source && (d.source!=='invoice'||d===first));

  const initial=active.reduce((n,d)=>n+(d.tasks.length?d.selected.size:d.initial?d.count:0),0);
  const tags=bankTagOptions(active);
  const categories=bank.groups.filter(g=>g.source!=='plain');
  if(!categories.some(g=>g.source==='official')){
    categories.push(...bank.groups.filter(g=>g.source==='plain').map(g=>({...g,source:'official'})));
  }
  return `<div class="form-section bank-heading"><span>数据集分类 <small>仅运行当前分类</small></span>
    <select id="data-source" hidden aria-label="当前题库">${sources.map(key=>`<option value="${key}" ${key===bank.source?'selected':''}>${labels[key]}</option>`).join('')}</select>
    ${action('管理'+names.datasets,'manage-bank','','text-btn')}</div>
    ${categoryStrip(categories,bank.source==='plain'?'official':bank.source,true)}
    <div class="bank-controls">
      ${scopePicker()}
      ${invoices.length>1?`<select id="invoice-bank" aria-label="选择票据题集" hidden>${invoices.map(d=>`<option value="${esc(d.id)}" ${d===first?'selected':''}>${esc(d.name)} · ${d.count} 份 · ${esc(state.datasets.find(s=>s.id===d.id)?.revision)}</option>`).join('')}</select>`:''}
      <div class="bank-summary">
        <span id="bank-progress" aria-live="polite">已选 ${initial} 题</span>
        <select id="bank-hints" aria-label="官方题目提示版本" hidden><option value="official">带提示</option><option value="plain">无提示</option></select>
        <span id="bank-instruction"></span>
      </div>
      <div class="bank-tools">
        <div class="bank-presets" role="group" aria-label="批量选题">
          <button type="button" id="bank-quick" class="btn small" title="选取首个已就绪数据集的前 3 道题">快速选 3 题</button>
          <button type="button" id="bank-ready" class="btn small">全选可用</button>
          <button type="button" id="bank-full" class="btn small" aria-describedby="bank-limit" disabled>全选题目</button>
          <button type="button" id="bank-clear" class="text-btn">清空已选</button>
        </div>
        <div id="bank-filter">
          <select id="bank-tag" aria-label="按能力筛选">${tags}</select>
          <button type="button" id="bank-matches" class="text-btn" hidden>只选匹配题</button>
        </div>
      </div>
      <details id="bank-review" hidden><summary id="bank-summary-title"></summary><div id="bank-picked"></div></details>
      <div id="tag-note" class="bank-limit" hidden>能力标签可重叠，题数按题去重。多库、异构是数据集环境特征，不代表每题都需要跨库。</div>
      <div id="bank-limit" class="bank-limit" role="status"></div>
    </div>
    <div class="dataset-choices" role="region" aria-label="按数据集选题，展开可浏览题干" tabindex="0">
    ${bank.groups.map((d,i)=>{
      const disabled=d.ready?'':'disabled';
      return `<fieldset class="dataset-choice" data-idx="${i}" data-source="${d.source}" ${d.source===bank.source?'':'hidden disabled'}>
        <div class="bank-row">
          <label class="bank-name"><input type="checkbox" name="dataset_ids" value="${esc(d.id)}" ${d.initial?'checked':''} ${disabled}>
          <span>${esc(d.name)}${['text','table'].includes(d.source)?`<small class="bank-skill">${esc(state.datasets.find(s=>s.id===d.id)?.revision)}</small>`:''}${d.skill?`<small class="bank-skill">${esc(d.skill)}</small>`:''}</span></label>
          <span class="bank-state ${d.ready?'ready':''}">${esc(d.status)}</span>
        </div>
        ${d.tasks.length?`<details class="task-list"><summary aria-label="查看 ${esc(d.name)} 的题目">
          <span class="bank-tally">${d.selected.size} / ${d.count}</span> <span>选题</span>
        </summary>
        <div class="task-grid">${d.tasks.map(t=>`<label class="bank-task">
          <input type="checkbox" name="task-${i}" value="${esc(t.id)}" ${d.selected.has(t.id)?'checked':''} ${disabled}>
          <span class="bank-prompt"><b>${esc(t.filename||t.id)}</b>${t.tags.length?`<small>${esc(t.tags.join(' · '))}</small>`:''}${t.question&&!t.filename?`<span>${esc(t.question)}</span>`:''}</span>
        </label>`).join('')}</div></details>`:`<span class="check-meta">${d.count} 题</span>`}
      </fieldset>`;
    }).join('')}</div>`;
}
// The capability filter changes visibility only. Serialize the entire current
// selection, including checked questions outside the filter, in catalog order.
function bankTagOptions(groups) {
  const tags=new Map();
  for(const group of groups) for(const q of group.tasks) {
    for(const tag of new Set(q.tags)) tags.set(tag,(tags.get(tag)||0)+1);
  }
  return '<option value="">全部能力</option>'+Array.from(tags,([tag,n])=>`<option value="${esc(tag)}">${esc(tag)}（${n} 题）</option>`).join('');
}
function bindQuestionBank(bank,onChange) {
  const source=$('#data-source'), tag=$('#bank-tag'), list=$('#modal-form .dataset-choices');
  const rows=$$('#modal-form .dataset-choice').map(field=>{
    const data=bank.groups[Number(field.dataset.idx)];
    const questions=[...field.querySelectorAll('.task-grid input')].map((input,i)=>({
      input, label:input.closest('label'), tags:data.tasks[i].tags
    }));
    return {field,data,questions,main:field.querySelector('[name=dataset_ids]'),
      tally:field.querySelector('.bank-tally'),details:field.querySelector('.task-list')};
  });
  const invoiceRows=rows.filter(r=>r.data.source==='invoice');
  const bankSelect=invoiceRows.length>1?$('#invoice-bank'):null;
  const selectedInvoice=()=>state.datasets.find(d=>d.id===(bankSelect?.value||invoiceRows[0]?.data.id));
  const visibleGroup=data=>data.source===source.value && (data.source!=='invoice'||!bankSelect||data.id===bankSelect.value);
  const current=()=>rows.filter(r=>visibleGroup(r.data));
  const hints=$('#bank-hints');
  const sourceButtons=$$('#modal-form [data-bank-source]');
  const switchSource=value=>{
    if(value===source.value)return;
    source.value=value;
    source.dispatchEvent(new Event('change',{bubbles:true}));
  };
  for(const button of sourceButtons)button.onclick=()=>switchSource(button.dataset.bankSource==='official' ? hints.value : button.dataset.bankSource);
  hints.onchange=()=>switchSource(hints.value);

  const compatible=row=>row.data.ready && !(singleOnly && row.data.engines.includes('mongodb'));
  let singleOnly=false;
  const syncPreset=bindScopePicker(rows,chosen=>{
    if(chosen){
      tag.value='';
      for(const row of current()){
        row.main.checked=chosen.has(row);
        row.questions.forEach(q=>q.input.checked=chosen.has(row));
        if(row.details)row.details.open=false;
      }
      list.scrollTop=0;
    }
    onChange();
  });
  const review=$('#bank-review');
  $('#bank-picked').onclick=event=>{
    const button=event.target.closest('[data-remove-set]');
    if(!button)return;
    const row=rows[Number(button.dataset.removeSet)];
    row.main.checked=false;
    row.questions.forEach(q=>q.input.checked=false);
    onChange();
  };
  const selected=()=>current().filter(r=>r.data.ready).map(r=>{
    const ids=r.questions.filter(q=>q.input.checked).map(q=>q.input.value);
    const count=r.questions.length?ids.length:r.main.checked?r.data.count:0;
    return {id:r.data.id,ids,count,mongo:r.data.engines.includes('mongodb')};
  }).filter(r=>r.count>0);
  function choose(mode) {
    let sampled=false;
    for(const row of current()) {
      const include=compatible(row) && mode!=='clear' && (mode!=='quick'||!sampled);
      row.main.checked=include;
      const sample=mode==='quick'?quickSample(row.data):[];
      row.questions.forEach(({input,tags})=>{
        input.checked=include && (mode!=='quick'||sample.includes(input.value)) && (mode!=='matches'||tags.includes(tag.value));
      });
      if(include) sampled=true;
    }
    if(mode!=='matches') {
      tag.value='';
      for(const row of current()) if(row.details) row.details.open=false;
    }
    list.scrollTop=0;
    onChange();
  }
  for(const mode of ['quick','ready','full','matches','clear']) {
    const button=$('#bank-'+mode);
    button.addEventListener('click',()=>{if(!button.disabled) choose(mode);});
  }
  function update(event,architectures) {
    const changed=event?.target;
    const switched=changed===source || (bankSelect && changed===bankSelect);
    if(bankSelect)bankSelect.hidden=source.value!=='invoice';
    if(switched) tag.value='';
    const active=current(), totals=bankSummary(active.map(r=>r.data),bank.total);
    hints.hidden=!totals.official || !['plain','official'].every(key=>bank.groups.some(g=>g.source===key));
    if(totals.official)hints.value=source.value;
    for(const button of sourceButtons)button.setAttribute('aria-pressed',String(button.dataset.bankSource===(totals.official?'official':source.value)));
    if(switched){
      tag.innerHTML=bankTagOptions(active.map(r=>r.data));
      review.open=false;
    }
    singleOnly=architectures.includes('single');
    const preview=syncPreset(active,totals.official&&!bank.diagnostic,singleOnly);
    const runnable=active.filter(compatible);
    const usable=runnable.reduce((n,r)=>n+r.data.count,0);
    const excludeMongo=singleOnly && totals.mongo;
    const filterable=totals.official||['invoice','text','table'].includes(source.value);
    const filtered=filterable && tag.value;
    if(changed===tag || switched) list.scrollTop=0;
    let matched=0, availableMatches=0, hiddenCount=0;
    for(const {field,data,main,questions,tally,details} of rows) {
      field.disabled=field.hidden=!visibleGroup(data);
      if(field.disabled) continue;
      const blocked=data.ready && singleOnly && data.engines.includes('mongodb');
      const stateLabel=field.querySelector('.bank-state');
      stateLabel.textContent=blocked?'架构不兼容':data.ready?'':data.status;
      stateLabel.classList?.toggle('blocked',blocked);
      main.disabled=!data.ready || (blocked && !main.checked && !main.indeterminate);
      if(!questions.length) {
        field.hidden=Boolean(filtered);
        continue;
      }
      let visible=0, checked=0;
      for(const {input,label,tags} of questions) {
        label.hidden=Boolean(filtered && !tags.includes(filtered));
        if(!label.hidden) {
          visible++;
          if(changed===main && data.ready) input.checked=main.checked && !blocked;
          if(input.checked) checked++;
        }
        input.disabled=!data.ready || (blocked && !input.checked);
        if(input.checked && label.hidden && data.ready)hiddenCount++;
      }
      if(visible===0) field.hidden=true;
      if(changed===tag || switched) details.open=Boolean(filtered && visible);
      main.checked=visible>0 && checked===visible;
      main.indeterminate=checked>0 && checked<visible;
      tally.textContent=checked?`已选 ${checked} / ${visible} 题`:`${visible} 题`;
      matched+=visible;
      main.disabled=!data.ready || (blocked && !checked);
      if(data.ready && !blocked)availableMatches+=visible;
    }
    const selection=selected(), count=selection.reduce((n,d)=>n+d.count,0);
    const full=count===totals.count && totals.complete;
    const limit=[];
    if(filtered && matched!==availableMatches)limit.push(`匹配 ${matched} 题，其中 ${matched-availableMatches} 题不可选`);
    if(hiddenCount)limit.push(`另有 ${hiddenCount} 道已选题不在筛选内，仍会运行`);
    if(excludeMongo && totals.available>usable)limit.push(`Single-Pass SQL 不支持 MongoDB，批量选择将跳过 ${totals.available-usable} 题`);
    if(source.value==='invoice'){
      const maxPages=Math.max(1,...active.flatMap(r=>r.data.tasks.map(t=>t.image_ids?.length||1)));
      limit.push('票据图片将发往所选模型接口，请使用可信的视觉模型。'+(maxPages>1?'本题集单次最多输入 '+maxPages+' 张图片。':''));
    }
    if(selection.some(d=>state.datasets.find(item=>item.id===d.id)?.synthetic))limit.push('选题包含 AI 合成数据，成绩仅反映该样本的表现。');
    if(source.value==='table')limit.push('题目和表结构将发往所选接口。使用智能体时还会发送查询结果，请确认数据可共享。');
    if(source.value==='text')limit.push('待测模型只收到题目和输出格式。标准答案保存在工作区。');
    if(!totals.available)limit.push(totals.official&&!bank.diagnostic&&state.official_dab?.presets?.length?
      '可在「题集预设」选择双库试跑，或到「'+names.datasets+'」接入其他数据。':'当前没有已就绪的数据集，请先在「'+names.datasets+'」中接入。');
    const available=filtered?availableMatches:usable;
    $('#bank-progress').innerHTML=`<span>${filtered?'筛选后可选':available<totals.count?'当前可选':'可选'} ${available} 题</span>${!count?'<b>已选 0 题</b>':''}`;
    $('#bank-instruction').textContent=filtered?'勾选只影响匹配题':source.value==='invoice'?'每份票据 1 题 · 一次识别 '+Object.keys(selectedInvoice()?.fields||{}).length+' 个字段':
      source.value==='demo'?'仅用于验证评测流程':totals.official && hints.hidden?(source.value==='plain'?'无提示':'带提示')+' · 勾选整组或展开选题':'勾选整组或展开选题';
    review.hidden=!count;
    if(!count)review.open=false;
    $('#bank-summary-title').textContent=`已选 ${count} 题 · ${selection.length} 个数据集　${selection.length===1?active.find(r=>r.data.id===selection[0].id).data.name:'查看清单'}`;
    $('#bank-picked').innerHTML=selection.map(item=>{
      const row=active.find(r=>r.data.id===item.id);
      return `<div><span>${esc(row.data.name)} · ${item.count} / ${row.data.count} 题</span>
        <button type="button" class="text-btn" data-remove-set="${row.field.dataset.idx}" aria-label="移除 ${esc(row.data.name)}">移除</button>
        <small>${esc(item.ids.join('、'))}</small></div>`;
    }).join('');
    $('#bank-limit').textContent=limit.join(' · ');
    $('#bank-limit').setAttribute?.('data-hidden',String(hiddenCount>0));
    const sample=runnable[0]?.data;
    const sampleSize=sample?quickSample(sample).length:0;
    $('#bank-quick').textContent=`快速选 ${sampleSize} 题`;
    $('#bank-ready').textContent=`全选可用 ${usable} 题`;
    $('#bank-full').textContent=`全选 ${totals.count} 题`;
    $('#bank-matches').textContent=`只选匹配的 ${availableMatches} 题`;
    $('#bank-filter').hidden=!filterable || tag.options.length<2;
    $('#tag-note').hidden=!totals.official;
    $('#bank-quick').title=sample?.id==='invoice-zh-v2'?'选取电子发票、的士票、收款收据各 1 份':'选取首个已就绪数据集的前 3 道题';
    $('#bank-quick').hidden=!!filtered || !sampleSize || usable<=sampleSize || (!totals.official && source.value!=='invoice');
    if(sample && source.value!=='invoice')$('#bank-quick').title=`替换为 ${sample.name} 的前 ${sampleSize} 题`;
    $('#bank-ready').hidden=!!filtered || (totals.complete && !excludeMongo) || !usable;
    $('#bank-ready').disabled=$('#bank-quick').disabled=!usable;
    $('#bank-clear').disabled=$('#bank-clear').hidden=!count;
    $('#bank-full').hidden=!!filtered || !totals.complete || excludeMongo;
    $('#bank-full').disabled=!totals.complete || excludeMongo;
    $('#bank-full').setAttribute('aria-pressed',String(full && !excludeMongo));
    $('#bank-matches').hidden=!filtered;
    $('#bank-matches').disabled=!availableMatches;
    return {count,preview,mongo:selection.some(d=>d.mongo),small:selection.some(d=>d.count===1)};
  }
  function restore(kind,sets){
    const valid=rows.some(r=>r.data.source===kind);
    const items=new Map(sets.map(s=>[s.id,s]));
    if(valid)source.value=kind;
    if(bankSelect&&kind==='invoice'&&invoiceRows.some(r=>r.data.id===sets[0]?.id))bankSelect.value=sets[0].id;
    let matched=0;
    for(const row of rows){
      const {data,questions,main}=row;
      const saved=items.get(data.id);
      const revision=state.datasets.find(d=>d.id===data.id)?.revision;
      const ids=new Set(saved?.ids||[]);
      main.checked=!!(saved&&data.ready&&visibleGroup(data)&&saved.revision===revision&&
        (!questions.length||ids.size&&questions.filter(q=>ids.has(q.input.value)).length===ids.size));
      if(main.checked)matched++;
      for(const q of questions)q.input.checked=main.checked&&ids.has(q.input.value);
    }
    tag.value='';
    source.dispatchEvent(new Event('change',{bubbles:true}));
    return valid&&matched===sets.length;
  }
  return {update,selected,switchSource,selectedInvoice,restore};
}
