const batchDatasets={enabled:false,selected:new Set()};
function selectBank(row){
  if(!batchDatasets.enabled)return '';
  return `<input type="checkbox" data-bank-check="${esc(row.id)}" id="select-bank-${esc(row.id)}" aria-label="选择 ${esc(row.data.name)}" ${batchDatasets.selected.has(row.id)?'checked':''}>`;
}
function selectionWarning(rows){
  if(!rows.length)return '仅选择当前筛选结果。可批量发起实验或导出清单。';
  if(rows.some(r=>!r.ready))return '包含未就绪的数据集，请先检查连接或完成安装。';
  if(new Set(rows.map(r=>r.noHints?'plain':r.source)).size>1)return '请选择同一分类和提示版本的数据集进行评测。';
  if(rows.length>1&&rows[0].source==='invoice')return '票据题集需要分别评测，请只选一个。';
  return '';
}
function versionPair(rows){
  return rows.length===2&&['text','table'].includes(rows[0].source)&&rows[0].source===rows[1].source;
}
function selectionTools(visible){
  const batch=batchDatasets;
  if(!batch.enabled)return '';
  const selected=visible.filter(row=>batch.selected.has(row.id));
  const all=selected.length===visible.length&&visible.length>0;
  const reason=selectionWarning(selected);
  return `<div class="ds-batch">
    <label><input type="checkbox" id="ds-select-visible" ${all?'checked':''} ${visible.length?'':'disabled'}> 全选当前结果</label>
    <span role="status">已选 ${fmt(selected.length)} 组 · ${fmt(selected.reduce((n,r)=>n+r.count,0))} 题</span>
    <button class="btn small" type="button" data-action="bank-run" ${reason?'disabled':''} aria-describedby="batch-tip">用所选发起实验</button>
    <button class="btn small" type="button" data-action="bank-export" ${selected.length?'':'disabled'} aria-describedby="batch-tip">导出清单</button>
    ${versionPair(selected)?action('对比版本','bank-diff','','btn small'):''}
    <small id="batch-tip">${esc(reason||'运行前可再选题。清单只含名称、编号、类型、版本和题量。')}${!versionPair(selected)?' 选择两份文本题集或两份表格题集可对比版本。':''}</small>
  </div>`;
}
function batchChange(input){
  const rows=datasetRows().filter(datasetVisible);
  for(const row of rows){
    if(input.id==='ds-select-visible'||input.dataset.bankCheck===row.id){
      if(input.checked)batchDatasets.selected.add(row.id);
      else batchDatasets.selected.delete(row.id);
    }
  }
  render();
}
function copyTools(d,style='text-btn'){
  if(!['scenario-text','scenario-table'].includes(d.source))return '';
  return action('复制为草稿','bank-copy',d.id,style)+
    (state.datasets.some(other=>d.id!==other.id&&d.source===other.source)?action('对比版本','bank-diff',d.id,style):'');
}
async function bankAction(name,id,button){
  const visible=datasetRows().filter(datasetVisible);
  const rows=visible.filter(r=>batchDatasets.selected.has(r.id));
  if(name==='bank-toggle'){
    batchDatasets.enabled=!batchDatasets.enabled;
    batchDatasets.selected.clear();
    render();
    return;
  }
  if(name==='bank-run'){
    const reason=selectionWarning(rows);
    if(reason)return toast(reason);
    return newExperiment(null,[],rows[0].id,null,{banks:rows.map(r=>r.id)});
  }
  if(name==='bank-export'&&rows.length){
    const items=rows.map(({id,data,source,saved,count,noHints})=>({
      id,name:data.name,source:noHints?'plain':source,revision:saved?.revision||(source==='official'?state.official_dab?.commit:null),count
    }));
    downloadLocalFile('DAB-datasets.json',new Blob([json(items)],{type:'application/json'}));
    return;
  }
  if(name==='bank-diff'){
    if(!id&&!versionPair(rows))return toast('请选择同一类的两份场景题集。');
    return compareDatasets(id||rows[0].id,id?null:rows[1].id);
  }
  if(name!=='bank-copy'&&name!=='bank-copy-draft')return;
  const draft=name==='bank-copy-draft';
  const source=draft?state.drafts.find(d=>d.id===$('#ds-draft').value):state.datasets.find(d=>d.id===id);
  if(!source)throw Error('请刷新后重新选择复制来源。');
  const payload=draft?scenarioKey(source):{dataset_id:id,revision:source.revision};
  const prior=route;
  button.disabled=true;
  const clone=await scenarioApi('copy',payload);
  if(prior===route&&button.isConnected)scenarioEditor(clone);
  else toast('副本已保存，可在数据集的草稿列表继续编辑');
  refresh();
}

function draftFilter(){
  const input=$('#ds-draft-filter'),select=$('#ds-draft');
  if(!select||!input)return;
  const words=input.value.trim().toLowerCase().split(/\s+/);
  const options=[...select.options];
  for(const option of options)option.hidden=!words.every(w=>option.textContent.toLowerCase().includes(w));
  const first=options.find(o=>!o.hidden);
  if(first&&!options.some(o=>!o.hidden&&o.selected))select.value=first.value;
  if(!first)select.selectedIndex=-1;
  selectedScenarioDraft=select.value;
  $('#ds-draft-count').textContent=first?fmt(options.filter(o=>!o.hidden).length):'没有匹配的草稿';
  select.disabled=!first;
  for(const b of $$('.ds-draft-shelf button'))b.disabled=!first;
}
