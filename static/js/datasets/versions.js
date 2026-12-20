// Published task IDs are ordinal. Match the question first, then show any
// remaining same-number edits as possible replacements, never a proven lineage.
function normalizedAnswer(task){
  function ordered(value){
    if(Array.isArray(value))return value.map(ordered);
    if(value&&typeof value==='object')return Object.fromEntries(Object.keys(value).sort().map(key=>[key,ordered(value[key])]));
    return value;
  }
  const value=task.expected;
  return task.validator==='set'&&Array.isArray(value)?value.slice().sort():ordered(value);
}
function versionChanges(before,after){
  const a=new Map(before.tasks.map(t=>[t.id,t]));
  const b=new Map(after.tasks.map(t=>[t.id,t]));
  const pairs=[];
  const byText=new Map(after.tasks.map(t=>[t.question,t]));
  function pair(old,next){
    a.delete(old.id);b.delete(next.id);
    const changed=[];
    if(old.question!==next.question)changed.push('题干');
    if(old.validator!==next.validator)changed.push('评分方式');
    if(old.sql!==next.sql)changed.push('参考 SQL');
    if(JSON.stringify(normalizedAnswer(old))!==JSON.stringify(normalizedAnswer(next)))changed.push('答案');
    if(JSON.stringify([...(old.tags||[])].sort())!==JSON.stringify([...(next.tags||[])].sort()))changed.push('标签');
    pairs.push({old,next,changed,kind:changed.length?'changed':'same'});
  }
  for(const old of a.values()){
    const next=byText.get(old.question);
    if(next&&b.has(next.id))pair(old,next);
  }
  for(const old of a.values())if(b.has(old.id))pair(old,b.get(old.id));
  for(const old of a.values())pairs.push({old,kind:'removed'});
  for(const next of b.values())pairs.push({next,kind:'added'});
  return pairs;
}
function compareDatasets(rightId,leftId){
  const right=state.datasets.find(d=>d.id===rightId);
  if(!right||!['scenario-text','scenario-table'].includes(right.source))throw Error('请选择场景题集。');
  const options=state.datasets.filter(d=>d.source===right.source)
    .sort((a,b)=>String(b.created_at).localeCompare(String(a.created_at)));
  const other=options.find(d=>d.id!==rightId&&d.name===right.name)||options.find(d=>d.id!==rightId);
  if(!other)throw Error('没有其他已发布的同类题集。');
  const select=(key,name,initial)=>`<label class="field">${name}<select id="${key}">${options.map(d=>
    `<option value="${esc(d.id)}" ${initial===d.id?'selected':''}>${esc(d.name)} · ${esc(d.revision)} · ${date(d.created_at)}</option>`).join('')}</select></label>`;
  modal('对比版本',`<div class="ds-versions">
    <div class="version-choose">${select('v-left','原版',leftId||other.id)}
      <button type="button" class="text-btn" aria-label="交换两个版本" id="v-swap">${icon('swap')} 交换</button>
      ${select('v-right','对照版',rightId)}</div>
    <div class="helper">优先匹配相同题干。剩余同编号题目按可能替换列出，题号顺移不会单独算作改题。</div>
    <div id="v-result"></div></div>`);
  const left=$('#v-left'),next=$('#v-right'),result=$('#v-result');
  let request=0;
  async function load(){
    const seq=++request;
    if(left.value===next.value){result.textContent='请选择两个不同的版本。';return;}
    result.textContent='正在读取题目…';
    try{
      const [a,b]=await Promise.all([left,next].map(el=>api('/api/datasets/'+encodeURIComponent(el.value))));
      if(request!==seq||!result.isConnected)return;
      const diffs=versionChanges(a,b);
      const kinds={added:'新增',removed:'移除',changed:'修改',same:'相同'};
      const summary=Object.entries(kinds).map(([k,label])=>label+' '+fmt(diffs.filter(d=>d.kind===k).length)).join(' · ');
      const renderTask=(task,label)=>task?`<div><strong>${label} · ${esc(task.id)}</strong>
        <p>${esc(task.question)}</p><small>${esc(task.validator)} · ${esc((task.tags||[]).join('、')||'无标签')}</small>
        ${task.sql?`<pre>${esc(task.sql)}</pre>`:''}<pre>${esc(json(task.expected))}</pre></div>`:'';
      const rows=diffs.filter(d=>d.kind!=='same').map(d=>`<details>
        <summary>${kinds[d.kind]} · ${d.old&&d.next&&d.old.id!==d.next.id?esc(d.old.id)+' → ':''}${esc((d.next||d.old).id)}${d.changed?' · '+d.changed.join('、'):''}${d.changed?.includes('题干')?'（按题号配对）':''}</summary>
        <div class="version-tasks">${renderTask(d.old,'原版')}${renderTask(d.next,'对照版')}</div></details>`);
      result.innerHTML=`<p role="status">${summary}${a.table_sha256!==b.table_sha256?' · 原始表格不同':''}</p>
        ${rows.join('')||'<p>题目和评分内容相同。</p>'}
        <div class="ds-handoff">${action('复制对照版为草稿','bank-copy',b.id,'btn small')}${action('评测对照版','run-dataset',b.id,'btn primary small')}</div>`;
    }catch(error){
      if(request===seq)operationError(result,error,{label:'重新加载',go:load});
    }
  }
  left.onchange=next.onchange=load;
  $('#v-swap').onclick=()=>{[left.value,next.value]=[next.value,left.value];load();};
  load();
}
