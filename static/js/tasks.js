// Keep the actual generation request alive across page switches. Reopening a
// draft must never resubmit a prompt or dismiss another editor on completion.
const scenarioJobs=new Map();
const watchedRuns=new Map();
let finishedRuns=[],assistantWorking=false,assistantReady=false;
function generatingLabel(job){
  if(job.error)return '出题未确认';
  if(!job.result)return '出题中';
  return job.result.turns.at(-1)?.kind==='clarify'?'等待补充要求':'待核对 '+job.result.tasks.length+' 题';
}
function taskLinks(){
  return [...scenarioJobs.values()].map(job=>
    `<div class="task-line"><span>${esc(job.doc.title)} · ${generatingLabel(job)}</span>${action(job.error?'检查草稿':job.result?'继续编辑':'查看进度','task-open',job.doc.id,'text-btn')}</div>`).join('');
}
function noticeTasks(){
  const html=taskLinks(),rail=$('#sync-state');
  for(const el of $$('.task-links'))if(el.innerHTML!==html)el.innerHTML=html;
  if(!rail||rail.classList.contains('error'))return;
  const running=[...watchedRuns.values()],loading=state.official_dab?.datasets?.some(d=>d.install?.status==='running');
  const labels=[];
  const training=activeTrainingJobs();
  if(training.length)labels.push(training.length+' 个训练任务');
  if(assistantWorking||assistantReady)labels.push(assistantWorking?'助手处理中':'助手已结束本轮');
  if(scenarioJobs.size)labels.push(scenarioJobs.size===1?generatingLabel([...scenarioJobs.values()][0]):scenarioJobs.size+' 个出题任务');
  if(running.length)labels.push(running.length===1?'评测中 '+running[0].done+'/'+running[0].total:running.length+' 组评测中');
  if(finishedRuns.length)labels.push(finishedRuns.length+' 组已结束');
  const info=labels.join(' · ');
  const markup=(info?action(esc(info),'task-list','','text-btn'):'')+(loading?' 正在安装题集':'');
  if(rail.innerHTML!==markup)rail.innerHTML=markup;
  $('#rail-open').toggleAttribute('data-tasks',!!info);
  const list=$('#background-tasks');
  if(list){
    const focus=document.activeElement;
    const updated=taskList();
    if(updated!==list.innerHTML){
      list.innerHTML=updated;
      if(focus?.dataset?.action)Array.from(list.querySelectorAll('button')).find(el=>el.dataset.id===focus.dataset.id&&el.dataset.action===focus.dataset.action)?.focus({preventScroll:true});
    }
  }
}
function trackRuns(){
  if(assistantWorking&&!state.agent_busy&&route.page!=='assistant'){
    assistantReady=true;
    toast(state.agent_pending?'助手有操作需要确认':'助手已结束本轮，可返回查看');
  }
  assistantWorking=!!state.agent_busy;
  if(route.page==='assistant'||assistantWorking)assistantReady=false;
  const groups=groupRuns(state.experiments);
  const prior=new Map(watchedRuns);
  watchedRuns.clear();
  finishedRuns=finishedRuns.filter(g=>groups.some(current=>current.id===g.id&&!liveStatus(current.status)));
  for(const g of groups){
    if(liveStatus(g.status))watchedRuns.set(g.id,g);
    else if(prior.has(g.id)){
      finishedRuns.unshift(g);
      const inView=route.batchId===g.id||g.rows.some(e=>e.id===route.id||route.ids?.includes(e.id))||
        route.page==='assistant'&&assistantState.data?.actions.some(a=>a.embedded&&a.result.batch_id===g.id);
      if(!inView&&!$('#dialog').open)toast('「'+g.title+'」'+statusNames[g.status]+' · 可在侧栏查看结果');
    }
  }
  finishedRuns=finishedRuns.slice(0,5);
  noticeTasks();
}
function taskList(){
  const runs=[...watchedRuns.values(),...finishedRuns].map(g=>{
    const live=g.rows.find(e=>liveStatus(e.status));
    const href=live?'#experiments/'+encodeURIComponent(live.id):reportHref(g.first);
    return `<div class="task-line"><span>${esc(g.title)} · ${esc(statusNames[g.status])} ${fmt(g.done)}/${fmt(g.total)}</span>
      <a href="${esc(href)}" data-action="task-visit">${live?'查看进度':'查看结果'}</a></div>`;
  });
  const agent=assistantWorking||assistantReady?'<div class="task-line"><span>评测助手 · '+(assistantWorking?'处理中':'本轮已结束')+'</span><a href="#assistant" data-action="task-visit">打开对话</a></div>':'';
  const training=activeTrainingJobs().map(j=>`<div class="task-line"><span>${esc(j.config.name)} · ${j.status==='queued'?'训练排队中':'训练中 '+jobProgress(j)}</span><a href="#jobs/${j.id}" data-action="task-visit">查看任务</a></div>`).join('');
  const list=training+taskLinks()+agent+runs.join('');
  return list?list+(finishedRuns.length?action('清除已结束提醒','task-dismiss','','text-btn'):''):'暂无后台任务';
}
async function taskAction(name,id,b){
  if(name==='task-list'){
    if(smallScreen.matches)setRail(false);
    modal('后台任务','<div id="background-tasks">'+taskList()+'</div>');
  }else if(name==='task-dismiss'){
    finishedRuns=[];noticeTasks();
    if(!scenarioJobs.size&&!watchedRuns.size&&!activeTrainingJobs().length&&!assistantReady&&!assistantWorking)closeModal();
  }else if(name==='task-visit')closeModal();
  else if(name==='task-open'){
    const job=scenarioJobs.get(id);
    if(!job)return;
    if(!job.result&&!job.error)return showGeneration(job);
    const source=route,list=b.closest('#background-tasks');
    b.disabled=true;
    // Polling may replace the button while the current draft is being read.
    // Only resume on the same page, with the same job and dialog still in view.
    const latest=await scenarioApi(encodeURIComponent(id));
    if(locking||source!==route||scenarioJobs.get(id)!==job)return;
    if(list?(!list.isConnected||!$('#dialog').open):$('#dialog').open)return;
    scenarioEditor(latest,job.input.model_id);
  }
}

function showGeneration(job){
  modal('正在出题',`<div class="generating">
    <h3>${esc(job.doc.title)}</h3><p role="status">等待模型返回并校验题目 <span id="job-time"></span></p>
    <progress aria-label="等待出题结果"></progress>
    <p class="helper">可以在平台内切换页面，完成后会在侧栏提醒。请保留此标签页，刷新后请先在数据集里检查草稿。</p>
    <div class="form-actions">${action('转到后台','close','','btn primary')}</div></div>`);
  const clock=$('#job-time');
  job.clock=clock;
  const tick=()=>{clock.textContent=' · 已等待 '+Math.floor((Date.now()-job.started)/1000)+' 秒';};
  clearInterval(job.timer);
  job.timer=setInterval(()=>clock.isConnected?tick():clearInterval(job.timer),1000);
  tick();
}
async function generateQuestions(doc,input){
  if(scenarioJobs.has(doc.id))return showGeneration(scenarioJobs.get(doc.id));
  const job={doc,input,started:Date.now()};
  scenarioJobs.set(doc.id,job);
  showGeneration(job);
  noticeTasks();
  try{job.result=await scenarioApi('generate',input);}
  catch(error){job.error=error;}
  clearInterval(job.timer);
  if(locking)return;
  const active=job.clock.isConnected&&$('#dialog').open;
  if(active)scenarioEditor(job.result||doc,input.model_id);
  else{
    noticeTasks();
    if(!$('#dialog').open)toast(doc.title+' · '+generatingLabel(job)+'，在侧栏或数据集继续');
  }
  refresh();
}
function resumeGeneration(job,doc){
  scenarioJobs.delete(doc.id);
  noticeTasks();
  if(!job.error||doc.version!==job.doc.version)return;
  $('#sc-instruction').value=job.input.instruction;
  $('#sc-repair').checked=job.input.repair;
  $('#sc-repair').onchange({target:$('#sc-repair')});
  const note=$('#sc-editor .inline-error');
  const failed=new Error(job.error.message+' 已保留补充要求。重新生成可能计费，请先检查最新草稿。');
  operationError(note,failed,{label:'检查最新草稿',go:()=>$('#sc-reload').click()});
  note.scrollIntoView({block:'center'});
}
