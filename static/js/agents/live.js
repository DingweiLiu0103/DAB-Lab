// A single authenticated subscriber per open feed. Reconnection replaces the
// in-memory turn from a complete snapshot. It never resubmits a prompt.
let assistantStream=null,assistantView=null,assistantRetryAt=0;

function disconnectAssistant(){
  assistantStream?.close();
  assistantStream=null;
}

function disposeAssistant(){
  disconnectAssistant();
  assistantView?.dispose();
  assistantView=null;
  assistantRetryAt=0;
}

function subscribeAssistant(current){
  const turn=current?.status==='running'?current:null;
  if(assistantStream&&assistantStream.turn===turn?.id)return;
  disconnectAssistant();
  if(!turn||!window.EventSource||Date.now()<assistantRetryAt||route.page!=='assistant')return;
  const source=new EventSource('/api/agents/events/'+encodeURIComponent(turn.id));
  source.turn=turn.id;
  assistantStream=source;
  let received=null;
  function recover(){
    if(assistantStream!==source)return;
    disconnectAssistant();
    assistantRetryAt=Date.now()+3000;
    pollAssistant();
  }
  source.onerror=recover;
  source.onmessage=({data})=>{
    if(assistantStream!==source)return;
    const state=assistantState.data,latest=state?.turns.at(-1);
    if(route.page!=='assistant'||latest?.id!==turn.id){disconnectAssistant();return;}
    try{
      const event=JSON.parse(data);
      if(event.turn)received=event.turn;
      else{
        if(!received||event.base!==received.revision)return recover();
        const {append,...patch}=event.patch;
        const text=append==null?(patch.text??received.text):received.text+append;
        received={...received,...patch,text};
      }
      if(received.id!==turn.id||received.revision<latest.revision)return;
      assistantRetryAt=0;
      const finished=received.status!=='running';
      const action=received.trace.at(-1)?.action_id;
      const newAction=action&&action!==latest.trace.at(-1)?.action_id;
      state.turns[state.turns.length-1]=received;
      state.busy=!finished;
      if(finished)disconnectAssistant();
      if(!$('#dialog').open){
        const row=$('#assistant-feed')?.lastElementChild;
        if(!finished&&event.patch&&!('trace' in event.patch)&&!('stopping' in event.patch)&&row?.dataset.turn===received.id){
          renderAssistantOutput(row,received,true);
        }else updateAssistant();
      }
      if(finished||newAction)pollAssistant();
    }catch{recover();}
  };
}

function assistantQuote(text){
  const input=$('#assistant-message');
  if(!input||input.disabled)return false;
  const next=(input.value.trimEnd()?input.value.trimEnd()+'\n\n':'')+text+'\n\n';
  if(next.length>input.maxLength){toast('引用超出输入上限，请缩短选中内容。');return false;}
  input.value=next;
  input.oninput();
  input.focus({preventScroll:true});
  input.selectionStart=input.selectionEnd=next.length;
  return true;
}

async function mountAssistant(feed){
  try{
    const ui=await import('/dsh-chat.js');
    if(!feed.isConnected||route.page!=='assistant')return;
    assistantView=ui.mount(feed,$('#assistant-jump'),$('#assistant-quote'),assistantQuote,{
      input:$('#assistant-message'),menu:$('#assistant-menu'),candidates:assistantChoices,pick:assistantChoose
    });
    updateAssistant();
    assistantView.follow();
  }catch{
    if(!feed.isConnected)return;
    $('#assistant-sync').textContent='已切换为文本显示，请刷新重试';
    feed.dataset.plain='1';
    $('#assistant-mention').disabled=true;
    $('#assistant-mention').title='文本模式下无法使用引用菜单，请刷新页面重试';
    $('#assistant-message').placeholder='描述评测需求，或用「添加资料」选用草稿';
    if(assistantState.data)renderConversation(assistantState.data);
  }
}

// Only Lab renders action buttons. Text and code authored by the model are
// never interpreted as commands or inserted as HTML into these slots.
function assistantTurnActions(turn,data,progress){
  const drafts=new Map(),actions=new Set(),reports=new Set();
  for(const step of turn.trace){
    if(step.draft_id)drafts.set(step.draft_id,step);
    if(step.action_id)actions.add(step.action_id);
    if(step.experiment_id)reports.add(step.experiment_id);
  }
  const receipts=data.actions.filter(a=>{
    const id=a.origin||a.action_id;
    return a.status!=='replaced'&&actions.has(id)&&data.turns.findLast(t=>t.trace.some(s=>s.action_id===id))===turn;
  });
  const current=receipts.find(a=>a.action_id===progress?.active?.action_id);
  for(const a of receipts)if(a.kind==='publish')drafts.delete(a.preview.draft_id);
  const pending=current?.status==='pending';
  const preview=!pending?'':current.kind==='publish'?
    `<div class="assistant-preview" data-review-id="${esc(current.action_id)}"><strong>${esc(current.preview.title)}</strong><small>草稿 v${current.preview.version} · 共 ${fmt(current.preview.task_count)} 题</small><div>正在读取题目…</div></div>`:
    current.kind==='run'?`<div class="assistant-preview"><strong>${esc(current.preview.dataset.name)}</strong><p>${esc(current.preview.models.map(m=>m.name).join(' / '))} · 最多 ${fmt(current.preview.max_batch_calls)} 次请求</p></div>`:'';
  return `${preview}<div class="assistant-links">
    ${[...drafts].map(([id,t])=>action(icon('edit')+' '+esc(t.title)+' · '+fmt(t.task_count)+' 题','assistant-draft',id,'btn small')).join('')}
    ${[...reports].map(id=>`<a class="btn small" href="#experiments/${encodeURIComponent(id)}">查看实验</a>`).join('')}
    </div>${receipts.filter(a=>a!==current&&a.status!=='pending').map(a=>
      `<small class="assistant-receipt">${assistantKinds[a.kind]} · ${esc(a.preview.title||a.preview.name)} · ${assistantStatuses[a.status]}</small>`).join('')}`;
}

// The authenticated page alone reads the preview. It never becomes part of
// the prompt or transcript, and the full review reloads the version on submit.
async function loadReviewPreview(node,request){
  const body=node.querySelector('div'),p=request.preview;
  try{
    const doc=await scenarioApi(encodeURIComponent(p.draft_id));
    if(!node.isConnected)return;
    const feed=$('#assistant-feed'),nearEnd=feed.scrollHeight-feed.scrollTop-feed.clientHeight<30;
    if(doc.version!==p.version){body.textContent='草稿已变化，请在操作记录中处理旧申请。';return;}
    const count=supplementSource(assistantState.data,p.draft_id)?.attachment.task_count;
    const start=count&&doc.tasks.length>count?count:0;
    body.innerHTML=(start?`<small>从第 ${start+1} 题开始预览新增题目</small>`:'')+
      assistantQuestionList(doc.tasks.slice(start,start+2),start)+(doc.tasks.length>2?
      `<small>请在发布前核对全部 ${doc.tasks.length} 题。</small>`:'');
    if(nearEnd)feed.scrollTop=feed.scrollHeight;
  }catch{
    body.textContent='预览暂时无法加载，请点「核对并发布」重新读取题目。';
  }
}

function renderAssistantOutput(row,turn,latest){
  const slot=row.querySelector('.assistant-output');
  if(assistantView)assistantView.render(slot,turn,latest);
  else slot.textContent=turn.error||turn.text||'正在处理…';
}

function renderConversation(data,progress=assistantProgress(data)){
  const feed=$('#assistant-feed'),turns=data.turns;
  const ids=new Set(turns.map(turn=>turn.id));
  const rows=new Map();
  for(const el of feed.querySelectorAll('.assistant-turn')){
    if(ids.has(el.dataset.turn))rows.set(el.dataset.turn,el);
    else{assistantView?.drop(el.querySelector('.assistant-output'));el.remove();}
  }
  const intro=feed.querySelector('.assistant-intro');
  if(!turns.length){
    if(!intro)feed.innerHTML=assistantIntro();
    $('#assistant-jump').hidden=$('#assistant-quote').hidden=true;
    return;
  }
  intro?.remove();
  for(const turn of turns){
    let row=rows.get(turn.id);
    if(!row){
      row=document.createElement('article');
      row.className='assistant-turn';
      row.dataset.turn=turn.id;
      row.innerHTML=`<div class="assistant-self" data-text-interaction-source>${turn.references?.length?`<div class="assistant-ref-list" data-text-interaction-exclude>${assistantRefChips(turn.references,false)}</div>`:''}${turn.attachment.title?`<small data-text-interaction-exclude>${icon('attach')} ${esc(turn.attachment.title)}</small>`:''}${esc(turn.prompt)}</div>
        <div class="assistant-reply">
          <div class="assistant-author">${icon('assistant')} <strong>评测助手</strong><span>${esc(turn.model_name)}</span></div>
          <div class="assistant-output" aria-live="off"></div>
          <div class="assistant-tools"></div>
        </div>`;
      feed.append(row);
    }
    renderAssistantOutput(row,turn,turn===turns.at(-1));
    const tools=row.querySelector('.assistant-tools'),markup=assistantTurnActions(turn,data,progress);
    if(tools._html!==markup){
      tools.innerHTML=markup;
      tools._html=markup;
      const preview=tools.querySelector('[data-review-id]');
      if(preview)loadReviewPreview(preview,progress.pending);
    }
  }
  if(!rows.size||assistantState.followNew){
    assistantState.followNew=false;
    assistantView?.follow();
  }
}
