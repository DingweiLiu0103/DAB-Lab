// Only server-confirmed tool receipts and run counters advance the work shown here.
// A plan in model prose is never evidence that a dataset was published or a run started.
function assistantProgress(data){
  const turn=data.turns.at(-1);
  if(!turn)return null;
  const actions=data.actions.filter(a=>a.embedded);
  const receipts=new Map(actions.map(a=>[a.origin||a.action_id,a]));
  const steps=[];
  let draft,choice,run;
  for(const t of data.turns){
    // A report opened from elsewhere starts a new context. Never offer a
    // previous dataset or experiment as the next step for an unrelated report.
    if(t.references?.some(r=>r.kind==='experiment'&&!run?.experiment_ids?.includes(r.id))){
      draft=null;choice=null;run=null;
    }
    if(t.attachment?.draft_id){draft=t.attachment;choice=null;run=null;}
    for(const step of t.trace){
      if(!step.ok)continue;
      if(step.draft_id){draft=step;choice=null;run=null;}
      const a=receipts.get(step.action_id);
      if(a){
        choice=a;
        if(a.kind==='publish')draft=a.preview;
        if(a.kind==='run'&&a.status==='approved')run=a.result;
      }
    }
  }
  if(draft?.draft_id)steps.push('场景草稿 · '+draft.title+(draft.version?' · v'+draft.version:''));
  if(draft?.task_count)steps.push('已写入 '+fmt(draft.task_count)+' 题');
  if(choice)steps.push(assistantKinds[choice.kind]+' · '+assistantStatuses[choice.status]);
  const pending=actions.filter(a=>a.status==='pending');
  const current=pending.at(-1);
  const buttons=[];
  let title='',pendingAction=null,activeAction=null;
  const button=(text,name,id)=>buttons.push(action(text,'assistant-'+name,id,'text-btn'));
  const useRun=run?.batch_id&&choice?.kind==='run'&&choice.status==='approved';
  if(data.busy){
    const phase=turn.stopping?'正在停止':turn.phase==='answer'?'整理回复':turn.phase==='tool'?'正在调用工具':'等待模型';
    title=phase+' · '+fmt(turn.usage.calls)+' / '+fmt(turn.usage.limit)+' 次调用';
    const last=turn.trace.at(-1);
    if(last)steps.push((last.ok?'已完成':'未完成')+' · '+last.label);
  }else if(current){
    title=current.kind==='publish'?'核对 '+fmt(current.preview.task_count)+' 题 · v'+current.preview.version:
      current.kind==='run'?'确认评测 · '+fmt(current.preview.trials)+' 次试验':'确认取消实验';
    pendingAction=activeAction=current;
    if(current.kind==='publish')button('修改题目','revise',current.action_id);
    buttons.push(action(current.kind==='publish'?'核对并发布':current.kind==='run'?'核对并启动':'查看申请','assistant-review',current.action_id,'btn small primary'));
  }else if(['stopped','error'].includes(turn.status)&&!turn.trace.some(s=>s.action_id)){
    title=turn.status==='stopped'?'本轮已停止':'本轮未完成';
    const saved=turn.trace.findLast(s=>s.ok&&s.draft_id);
    if(saved?.name==='write_questions'&&saved.task_count){
      title+=' · 已保存 '+fmt(saved.task_count)+' 题';
      button('继续核对','recover',JSON.stringify([saved.draft_id,saved.version]));
      button('继续出题','continue',saved.draft_id);
    }else button('重新编辑','reuse',turn.id);
  }else if(useRun){
    const result=groupRuns(state.experiments.filter(e=>e.batch_id===run.batch_id))[0];
    if(!result)return null;
    activeAction=choice;
    const live=result.rows.find(e=>liveStatus(e.status));
    title='评测'+statusNames[result.status]+' · '+fmt(result.done)+' / '+fmt(result.total);
    steps.push(run.name+' · '+title);
    const link=live?'#experiments/'+encodeURIComponent(live.id):reportHref(result.first);
    buttons.push(`<a class="text-btn" href="${esc(link)}">${live?'查看进度':'查看报告'}</a>`);
    if(!live&&result.rows.length===1){
      const read=turn.trace.some(s=>s.ok&&s.name==='compare_models'&&s.experiment_id===result.first.id);
      const dataset=choice.preview.dataset;
      if(!read)button('解读结果','analyze',result.first.id);
      else if(result.status==='completed'&&['scenario-table','scenario-text'].includes(dataset.source)&&dataset.task_count<100){
        button('补题复测','supplement',result.first.id);
      }
    }
  }else if(choice?.kind==='publish'&&choice.status==='approved'&&choice.result.dataset_id){
    activeAction=choice;
    title='已发布 '+fmt(choice.preview.task_count)+' 题';
    const retry=retestModels(data,choice.result.dataset_id).length;
    if(retry){
      buttons.push(action('按原模型复测','assistant-start',choice.result.dataset_id,'btn small primary'));
      button('让助手复测','compare',choice.result.dataset_id);
    }else{
      button('选择模型','start',choice.result.dataset_id);
      buttons.push(action('让助手对比','assistant-compare',choice.result.dataset_id,'btn small primary'));
    }
  }else if(choice&&choice.status!=='approved'){
    title=assistantKinds[choice.kind]+assistantStatuses[choice.status];
    if(draft?.draft_id)button('检查草稿','draft',draft.draft_id);
    button('重新编辑','reuse',turn.id);
  }else if(draft?.draft_id){
    title=draft.task_count?'待核对 · '+fmt(draft.task_count)+' 题':'场景已保存';
    button(draft.task_count?'核对题目':'手动编题','draft',draft.draft_id);
    button('继续出题','continue',draft.draft_id);
  }else return null;
  if(!steps.length)steps.push('本轮模型调用 '+fmt(turn.usage.calls)+' / '+fmt(turn.usage.limit)+' 次');
  return {title,steps,buttons,pending:pendingAction,active:activeAction};
}

function syncAssistantProgress(progress){
  const host=$('#assistant-progress');
  if(!host)return;
  host.hidden=!progress;
  if(!progress){host.replaceChildren();host._markup='';return;}
  const {title,steps,buttons}=progress;
  const markup=`<div class="assistant-stage assistant-links">
    <button type="button" class="text-btn" aria-expanded="false" aria-controls="assistant-track" id="assistant-track-toggle" title="查看进度详情">${icon('right')}<span>${esc(title)}</span></button>
    ${buttons.join('')}</div>
    <ol id="assistant-track" hidden>${steps.map(t=>`<li>${esc(t)}</li>`).join('')}</ol>`;
  if(markup===host._markup)return;
  const previous=host.querySelector('#assistant-track-toggle');
  const open=previous?.getAttribute('aria-expanded')==='true';
  const active=host.contains(document.activeElement)?document.activeElement:null;
  const feed=$('#assistant-feed'),atEnd=feed.scrollHeight-feed.scrollTop-feed.clientHeight<24;
  host.innerHTML=markup;
  host._markup=markup;
  const toggle=$('#assistant-track-toggle');
  function expand(show){
    toggle.setAttribute('aria-expanded',String(show));
    $('#assistant-track').hidden=!show;
  }
  expand(open);
  toggle.onclick=()=>expand($('#assistant-track').hidden);
  if(active){
    const next=[...host.querySelectorAll('button,a')].find(el=>el.dataset.action===active.dataset.action&&el.dataset.id===active.dataset.id);
    (next||toggle).focus({preventScroll:true});
  }
  if(atEnd)feed.scrollTop=feed.scrollHeight;
}
