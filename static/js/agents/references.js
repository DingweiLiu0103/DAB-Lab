// Catalog references, distinct from the writable draft selected by "添加资料".
const assistantRefKinds={dataset:'题集',model:'模型',experiment:'实验'};

function assistantChoices(trigger,query){
  const q=query.trim().toLowerCase();
  const matches=item=>[item.kindLabel,item.name,item.hint].join(' ').toLowerCase().includes(q);
  if(trigger==='/')return assistantPrompts.map(([_,name,hint,text])=>({kindLabel:uiText('指令'),name:uiText(name),hint:uiText(hint),text:uiText(text)})).filter(matches);
  const groups=[
    state.datasets.map(d=>({kind:'dataset',id:d.id,name:d.name,hint:fmt(d.task_count)+' 题'})),
    state.models.filter(m=>m.has_key).sort((a,b)=>Number(b.id==='default')-Number(a.id==='default')).map(m=>({kind:'model',id:m.id,name:m.name,hint:m.model})),
    state.experiments.filter(e=>e.grading_kind!=='benchmark').map(e=>({
      kind:'experiment',id:e.id,name:e.name,hint:date(e.created_at)
    }))
  ];
  return groups.flatMap(rows=>rows.map(item=>({...item,kindLabel:assistantRefKinds[item.kind]}))
    .filter(item=>matches(item)&&!assistantState.refs.some(r=>r.kind===item.kind&&r.id===item.id))
    .slice(0,q?12:4));
}

function assistantChoose(item){
  const a=assistantState;
  if(item.text){
    if(item.text.length+$('#assistant-message').value.length>4000){toast('请先缩短输入内容。');return false;}
    return item.text;
  }
  if(a.refs.length>=6){toast('一次最多引用 6 项，请先移除一项。');return false;}
  a.refs.push({kind:item.kind,id:item.id,name:item.name});
  updateAssistant();
  return '';
}

function assistantShowRefs(){
  const input=$('#assistant-message');
  if(!input||input.disabled)return;
  if(!assistantView){toast('正在准备引用菜单，请稍后再试。');return;}
  if(assistantState.refs.length>=6){toast('一次最多引用 6 项。');return;}
  if(!assistantChoices('@','').length){toast('没有其他可引用的已保存内容。');return;}
  const prefix=input.value.slice(0,input.selectionStart);
  const insertion=prefix.endsWith('@')?'':prefix&&!/\s$/u.test(prefix)?' @':'@';
  if(input.value.length+insertion.length>input.maxLength){toast('请先缩短输入内容。');return;}
  assistantView.triggers.openReferences(insertion);
}

function assistantRefChips(items,editable){
  return items.map((r,i)=>{
    const label=assistantRefKinds[r.kind]+' · '+r.name;
    return `<span class="assistant-reference" title="${esc(label)}"><span>${esc(label)}</span>
      ${editable?`<button class="icon-button" data-action="assistant-unref" data-id="${i}" aria-label="移除引用 ${esc(r.name)}">${icon('close')}</button>`:''}</span>`;
  }).join('');
}

function canFillAssistant(){
  const a=assistantState;
  if(a.sending){toast('正在发送消息，请稍后再试。');return false;}
  return !(a.text.trim()||a.draft||a.refs.length)||
    uiConfirm('替换助手输入框里尚未发送的内容和引用吗？当前对话和已保存的资料都会保留。');
}
function assistantContext(text,refs,doc=null,confirmed=false){
  const a=assistantState;
  if(!confirmed&&!canFillAssistant())return false;
  if($('#dialog').open)closeModal();
  a.draft=doc;
  a.refs=refs;
  a.text=text;
  if(route.page!=='assistant'){
    location.hash='assistant';
  }else{
    const input=$('#assistant-message');
    input.value=text;
    input.oninput();
    input.focus();
    updateAssistant();
  }
  return true;
}

function assistantFromDataset(id){
  const item=state.datasets.find(d=>d.id===id);
  if(!item)throw Error('找不到这个题集，请刷新页面。');
  return assistantContext(uiText('请查看引用题集的题目范围，帮我设计一次模型对比。先列出可用模型和预计请求次数，等我选择后再申请启动。'),
    [{kind:'dataset',id:item.id,name:item.name}]);
}

function assistantFromReport(){
  const runs=selectedRuns(state,route);
  if(!runs.length||runs.length>6)throw Error('请在助手中用 @ 选择一到六个实验。');
  return assistantContext(uiText('请分析引用实验的结果，比较通过率、样本量、响应时间和费用，说明哪些差异值得关注。请列出可复查的退步题和提升题，给出补测建议。如果实验条件不同，请分别解释。用量不完整时不要估算费用，不要新建实验。'),
    runs.map(e=>({kind:'experiment',id:e.id,name:e.name})));
}
