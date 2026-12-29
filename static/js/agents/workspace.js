// Keep the composer outside the refreshed transcript. No prompts or tokens in browser storage.
const assistantState={data:null,serial:0,polling:false,sending:false,stream:true,model:'',limit:6,text:'',draft:null,refs:[]};
const assistantApi=(path='',body)=>api('/api/agents'+(path?'/'+path:''),body);
const assistantPrompts=[
  ['text','设计文本题集','客服分流、信息抽取与规则判断','设计一套售后工单分流题集。请出 5 道题，覆盖退款、换货、物流和多重诉求，给出明确的分类规则与标准答案，核验后申请发布。'],
  ['stack','分析业务表格','上传 CSV、Excel 或生成模拟数据','请用虚构的门店订单生成一张表，设计 3 道可自动评分的经营分析题，覆盖订单总量、销售额和门店排行。'],
  ['compare','对比模型','选定同一批题，比较质量与速度','帮我查看已连接的模型，选一份合适的题集，设计一次两个模型的对比实验。先让我确认被测模型和题量。'],
  ['report','解读评测结果','看通过率、耗时和成本差异','请查看最近一次完成的模型对比实验，结合通过率、配对样本量、响应耗时与费用，说明哪些差异值得关注。']
];

async function fetchAssistant(){
  const version=++assistantState.serial;
  const data=await assistantApi();
  if(version===assistantState.serial){
    const local=assistantState.data?.turns.at(-1),remote=data.turns.at(-1);
    if(local&&local.id===remote?.id&&local.revision>remote.revision){
      data.turns[data.turns.length-1]=local;
      data.busy=local.status==='running';
    }
    assistantState.data=data;
  }
  return data;
}

async function pollAssistant(){
  if(assistantState.polling||assistantState.sending||route.page!=='assistant')return;
  assistantState.polling=true;
  try{
    await fetchAssistant();
    if(route.page==='assistant'&&!$('#dialog').open)updateAssistant();
  }catch(e){
    if($('#assistant-sync'))$('#assistant-sync').textContent='暂时无法更新，将自动重试';
  }finally{assistantState.polling=false;}
}

function assistantPage(){
  return heading('评测助手',action(icon('single')+' 接入智能体','assistant-connect')+action(icon('plus')+' 新对话','assistant-reset'))+`
    <section class="panel assistant-panel" aria-label="DeepSeek Harness 评测助手">
      <header class="assistant-bar">
        <div><i id="assistant-dot"></i><strong>DeepSeek Harness</strong><span id="assistant-sync" role="status"></span></div>
        <div class="assistant-mode">
          <label title="接口不支持分段返回时可以关闭"><input type="checkbox" id="assistant-stream" checked>流式回复</label>
          <button class="text-btn" data-action="assistant-inbox" id="assistant-inbox" hidden></button>
        </div>
      </header>
      <div id="assistant-notice" hidden></div>
      <div class="assistant-viewport">
        <div id="assistant-feed" role="log" aria-live="polite" aria-label="对话记录" tabindex="0"></div>
        <div class="assistant-float">
          <button id="assistant-quote" class="btn small" hidden>引用选中文本</button>
          <button id="assistant-jump" class="btn small" hidden aria-label="回到最新回复">↓ 回到最新</button>
        </div>
      </div>
      <div id="assistant-progress" role="region" aria-label="当前任务" hidden></div>
      <div class="assistant-bottom">
        <div class="assistant-compose">
          <div id="assistant-menu" role="listbox" hidden></div>
          <div id="assistant-references" class="assistant-ref-list" hidden></div>
          <div id="assistant-attachment" hidden></div>
          <textarea id="assistant-message" maxlength="4000" rows="2" aria-label="发送给助手的消息" aria-keyshortcuts="Enter Control+Enter Meta+Enter" aria-autocomplete="list" aria-controls="assistant-menu" placeholder="描述评测需求，输入 @ 引用资料，/ 选择常用任务"></textarea>
          <div class="assistant-options">
            <button class="btn small" data-action="assistant-attach" aria-label="添加资料" title="选用草稿，或拖入 CSV、XLSX 和场景包">${icon('attach')}<span>添加资料</span></button>
            <button type="button" class="btn small" id="assistant-mention" data-action="assistant-mention" aria-label="引用题集、模型或实验" title="输入 @ 引用题集、模型或实验">@</button>
            <select id="assistant-model" aria-label="助手模型" title="助手模型 · 用于对话和工具选择"></select>
            <select id="assistant-limit" title="每轮最多请求助手模型的次数" aria-label="本轮调用上限">
              ${[2,4,6,8].map(n=>`<option value="${n}">最多 ${n} 次</option>`).join('')}
            </select>
            <button class="btn primary" data-action="assistant-send" id="assistant-send" title="Enter 发送，Shift + Enter 换行" aria-label="发送">${icon('send')}</button>
          </div>
        </div>
        <div class="assistant-advice"><span>模型会收到对话和工具结果。发布、启动或取消实验前需确认。</span>
          <button class="text-btn" data-action="assistant-info">权限与费用</button></div>
      </div>
    </section>`;
}

function assistantIntro(){
  return `<div class="assistant-intro">
    <div class="assistant-symbol">${icon('assistant')}</div>
    <h2>想评测什么场景？</h2><p>从业务描述到模型对比，可以直接在这里完成。</p>
    <div class="assistant-examples">${assistantPrompts.map(([glyph,name,note],i)=>`
      <button type="button" data-action="assistant-example" data-id="${i}">
        ${icon(glyph)}<span><b>${name}</b><small>${note}</small></span>${icon('right')}
      </button>`).join('')}</div></div>`;
}

function assistantPrompt(text){
  const input=$('#assistant-message');
  if(!input){assistantState.text=text;return;}
  if(input.value.trim()&&input.value!==text&&!uiConfirm('用这条消息替换当前输入吗？'))return;
  assistantState.text=input.value=text;
  input.oninput?.();
  input.focus();
}

function updateAssistantBadge(count){
  const badge=$('#agent-pending');
  if(!badge)return;
  updateNavCount(badge,count);
  const label='评测助手'+(count?` · ${count} 项待确认`:'');
  badge.parentElement.title=label;
  badge.parentElement.setAttribute('aria-label',label);
}

function assistantSendHint(a){
  if(a.sending)return '正在提交，请稍候';
  if(a.data?.busy)return a.data.turns.at(-1)?.stopping?'正在停止':'Esc 停止，当前请求仍可能计费';
  if(!a.data?.runtime.ready)return '请先检查助手运行环境';
  if(!a.model)return '请先配置支持工具调用的模型';
  return a.text.trim()?'Enter 发送，Shift + Enter 换行':'先输入业务场景或评测需求';
}

function updateAssistant(){
  const panel=$('.assistant-panel'), a=assistantState,d=a.data;
  if(!panel)return;
  const input=$('#assistant-message'),model=$('#assistant-model'),limit=$('#assistant-limit'),send=$('#assistant-send');
  if(!panel.dataset.ready){
    const feed=$('#assistant-feed');
    panel.dataset.ready='1';
    mountAssistant(feed);
    input.value=a.text;
    input.oninput=()=>{
      a.text=input.value;
      input.style.height='auto';
      input.style.height=Math.min(input.scrollHeight,170)+'px';
      if(!a.data?.busy){
        send.disabled=a.sending||!a.text.trim()||!a.model||!a.data?.runtime.ready;
        send.title=assistantSendHint(a);
        send.setAttribute('aria-description',send.title);
      }
    };
    input.oninput();
    input.onkeydown=e=>{
      if(assistantView?.guards(e)||e.isComposing||e.keyCode===229)return;
      if(assistantView?.triggers.key(e)||e.repeat)return;
      if(e.key==='Escape'&&a.data?.busy){e.preventDefault();send.click();return;}
      if(e.key==='Enter'&&!e.shiftKey&&!e.altKey&&!a.data?.busy&&
          (e.ctrlKey||e.metaKey||matchMedia('(hover:hover) and (pointer:fine)').matches)){
        e.preventDefault();
        if(input.value.trim())send.click();
      }
    };
    const mode=$('#assistant-stream');
    mode.checked=a.stream;
    mode.onchange=()=>{a.stream=mode.checked;};
    bindAssistantDrop(panel);
    model.onchange=()=>{a.model=model.value;updateAssistant();};
    limit.value=a.limit;
    limit.onchange=()=>{a.limit=Number(limit.value);};
  }
  if(!d){send.disabled=true;$('#assistant-sync').textContent='正在连接…';return;}
  const locked=d.turns[0]?.model_id;
  const models=state.models.filter(m=>m.has_key).sort((a,b)=>Number(b.id==='default')-Number(a.id==='default'));
  const options=models.map(m=>`<option value="${esc(m.id)}"${modelNameAttr(m)}>${esc(m.name)}</option>`).join('');
  if(model.dataset.options!==options){
    model.innerHTML=options||'<option value="">未连接</option>';
    model.dataset.options=options;
  }
  if(locked)model.value=locked;
  else if(models.some(m=>m.id===a.model))model.value=a.model;
  a.model=model.value;
  model.disabled=!!locked||a.sending||!models.length;
  model.title=locked?'开始新对话后可以更换助手模型':'选择助手模型';
  const current=d.turns.at(-1);
  const unavailable=!d.runtime.ready||!a.model;
  const notice=$('#assistant-notice');
  notice.hidden=!unavailable;
  const hint=!d.runtime.ready?esc(d.runtime.message):!a.model?
    (locked?`当前对话的模型已不可用。请在 <a href="#models">模型连接</a> 中恢复，或新建对话后更换模型。`:
      `需要支持工具调用的模型。${action('配置模型','add-model','','text-btn')}`):'';
  if(notice._hint!==hint){notice.innerHTML=hint;notice._hint=hint;}
  $('#assistant-dot').classList.toggle('ready',!unavailable);
  const sync=$('#assistant-sync');
  const status=unavailable?'待配置':$('#assistant-feed').dataset.plain?'文本模式':
    d.busy?(current.stopping?'正在停止':assistantRetryAt>Date.now()?'恢复连接中':'处理中'):'已就绪';
  const project=d.projects?.find(item=>item.id===d.project?.project_id);
  const scopeStatus=project?(d.flows?projectText('流程草稿','Flow draft'):projectText('项目只读','Read only'))+' · '+project.name:status;
  if(sync.textContent!==scopeStatus)sync.textContent=scopeStatus;
  const inbox=$('#assistant-inbox'),pending=d.actions.filter(x=>x.status==='pending').length;
  updateAssistantBadge(pending);
  inbox.hidden=!d.actions.length;
  const progress=assistantProgress(d);
  const remaining=pending-Number(!!progress?.pending);
  inbox.textContent=remaining?`${progress?.pending?'另有 ':''}${remaining} 项待确认`:'操作记录';
  inbox.classList.toggle('pending',remaining>0);
  if(assistantWorking!==!!d.busy||assistantReady){
    assistantWorking=!!d.busy;assistantReady=false;noticeTasks();
  }
  syncAssistantProgress(progress);
  renderConversation(d,progress);
  subscribeAssistant(current);
  const file=$('#assistant-attachment');
  file.hidden=!a.draft;
  const refs=$('#assistant-references'),chips=assistantRefChips(a.refs,true);
  if(refs._html!==chips){refs.innerHTML=chips;refs._html=chips;}
  refs.hidden=!a.refs.length;
  $('#assistant-mention').disabled=a.sending||!!d.project;
  const attachment=a.draft?`<span>${icon('stack')} ${esc(a.draft.title)} · ${fmt(a.draft.task_count)} 题</span>
    <button data-action="assistant-detach" class="icon-button" aria-label="移除资料">${icon('close')}</button>`:'';
  if(file._html!==attachment){file.innerHTML=attachment;file._html=attachment;}
  input.disabled=a.sending;
  $('#assistant-stream').disabled=d.busy||a.sending;
  limit.disabled=d.busy||a.sending;
  send.disabled=a.sending||(d.busy?current?.stopping:(unavailable||!input.value.trim()));
  if(send.dataset.mode!==(d.busy?'stop':'send')){
    send.dataset.mode=d.busy?'stop':'send';
    send.innerHTML=icon(send.dataset.mode);
  }
  send.setAttribute('aria-label',d.busy?'停止':'发送');
  send.title=assistantSendHint(a);
  send.setAttribute('aria-description',send.title);
  panel.querySelector('[data-action="assistant-attach"]').disabled=a.sending||d.busy||!!d.project;
}

async function assistantSend(){
  const a=assistantState;
  if(a.sending||!a.data)return;
  a.sending=true;
  const input=$('#assistant-message');
  try{
    updateAssistant();
    if(a.data.busy){
      await assistantApi('stop',{id:a.data.turns.at(-1).id});
    }else{
      const prompt=input.value.trim();
      if(!prompt)throw Error('请输入业务场景或评测要求。');
      if(!a.model)throw Error('请先选择助手模型。');
      const payload={model_id:a.model,max_calls:a.limit,stream:a.stream,prompt};
      if(a.refs.length)payload.references=a.refs.map(({kind,id})=>({kind,id}));
      if(a.draft)Object.assign(payload,{draft_id:a.draft.id,version:a.draft.version});
      const turn=await assistantApi('chat',payload);
      a.serial++;
      a.followNew=true;
      if(a.data&&!a.data.turns.some(t=>t.id===turn.id)){
        a.data.turns=[...a.data.turns.slice(-19),turn];
        a.data.busy=true;
      }
      input.value=a.text='';
      input.oninput?.();
      a.draft=null;
      a.refs=[];
      assistantView?.triggers.close();
    }
    updateAssistant();
    await fetchAssistant();
    updateAssistant();
  }finally{
    a.sending=false;
    updateAssistant();
    if(input.isConnected)input.focus({preventScroll:true});
  }
}

async function assistantClick(name,id,button){
  if(name==='example')assistantPrompt(uiText(assistantPrompts[Number(id)][3]));
  else if(name==='send')await assistantSend();
  else if(name==='reuse'){
    const turn=assistantState.data.turns.find(t=>t.id===id);
    if(turn){
      if(assistantContext(turn.prompt,[...(turn.references||[])])&&turn.attachment.title)toast('已填入原消息，如需资料请重新选用最新草稿。');
    }
  }
  else if(name==='reset'){
    if((assistantState.data?.turns.length||assistantState.text||assistantState.draft||assistantState.refs.length)&&!uiConfirm('开始新对话会清除当前对话和助手的待确认操作，保留已保存的草稿、数据集和实验。继续吗？'))return;
    await assistantApi('reset',{});
    Object.assign(assistantState,{text:'',draft:null,refs:[]});
    assistantView?.triggers.close();
    const input=$('#assistant-message');
    if(input){input.value='';input.oninput();}
    await fetchAssistant();
    updateAssistant();
  }
  else if(name==='mention')assistantShowRefs();
  else if(name==='unref'){assistantState.refs.splice(Number(id),1);updateAssistant();}
  else if(name==='from-dataset')assistantFromDataset(id);
  else if(name==='from-report')assistantFromReport();
  else if(name==='supplement'){button.disabled=true;await assistantSupplement(id);}
  else if(name==='attach')await assistantAttach();
  else if(name==='detach'){assistantState.draft=null;updateAssistant();}
  else if(name==='draft'||name==='continue'){
    button.disabled=true;
    const doc=await scenarioApi(encodeURIComponent(id));
    if(route.page!=='assistant')return;
    if(name==='draft')scenarioEditor(doc);
    else assistantContext(uiText('请根据这份草稿继续出题，保留已有内容。检查评分规则后，等我核对再申请发布。'),[],
      {id:doc.id,version:doc.version,title:doc.title,task_count:doc.tasks.length});
  }
  else if(name==='connect')await assistantConnections();
  else if(name==='info')assistantInfo();
  else if(name==='inbox')await assistantInbox();
  else if(name==='review'||name==='revise')await assistantReview(id,name==='revise');
  else if(name==='recover'){
    const [draft_id,version]=JSON.parse(id);
    const receipt=await assistantApi('recover',{draft_id,version});
    await assistantReview(receipt.action_id);
  }
  else if(name==='start'){
    const retest=retestPlan(assistantState.data,id);
    const modelIds=retest?.models.map(m=>m.id);
    newExperiment(null,[],id,null,{quick:!retest,compare:true,modelIds,retest});
  }
  else if(name==='compare'||name==='analyze'){
    const recent=assistantState.data.actions.filter(a=>a.embedded&&a.status==='approved').slice(-8);
    if(name==='compare'){
      const latest=recent.filter(x=>x.kind==='publish').at(-1)?.result;
      const target=latest?.dataset_id===id?'「'+latest.title+'」':'（ID '+id+'）';
      const ds=state.datasets.find(d=>d.id===id);
      const plan=retestPlan(assistantState.data,id);
      const models=plan?.models||[];
      const refs=ds?[{kind:'dataset',id,name:ds.name}]:[];
      for(const m of models)refs.push({kind:'model',id:m.id,name:m.name});
      const instruction=plan?retestInstruction(plan):'对比两个模型，先查看可用模型并生成评测申请。';
      const message=uiLocale()==='en'?'Use the newly published dataset '+target+
        (plan?instruction:' to compare two models. Check available models first and prepare a request for my approval.'):
        '请用刚发布的题集'+target+instruction;
      assistantContext(message,refs);
    }else{
      const latest=recent.filter(x=>x.kind==='run').at(-1)?.result;
      const target=latest?.experiment_ids[0]===id?'「'+latest.name+'」':id;
      const run=state.experiments.find(e=>e.id===id);
      const message=uiLocale()==='en'?'Compare the models in experiment '+target+
        '. Explain differences in sample size, speed and accuracy.':
        '请分析实验'+target+'的模型对比结果，说明样本量、速度和准确率差异。';
      assistantContext(message,run?[{kind:'experiment',id,name:run.name}]:[]);
    }
  }
}
