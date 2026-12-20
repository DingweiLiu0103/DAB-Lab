// Keep the composer outside the refreshed transcript. No prompts or tokens in browser storage.
const assistantState={data:null,serial:0,polling:false,sending:false,model:'',limit:6,text:'',draft:null};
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
  if(version===assistantState.serial)assistantState.data=data;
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
  return heading('评测助手','',action(icon('single')+' 接入智能体','assistant-connect')+action(icon('plus')+' 新对话','assistant-reset'))+`
    <section class="panel assistant-panel" aria-label="DeepSeek Harness 评测助手">
      <header class="assistant-bar">
        <div><i id="assistant-dot"></i><strong>DeepSeek Harness</strong><span id="assistant-sync"></span></div>
        <button class="text-btn" data-action="assistant-inbox" id="assistant-inbox" hidden></button>
      </header>
      <div id="assistant-notice" hidden></div>
      <div id="assistant-feed" role="log" aria-live="polite" aria-label="对话记录" tabindex="0"></div>
      <div class="assistant-bottom">
        <div class="assistant-compose">
          <div id="assistant-attachment" hidden></div>
          <textarea id="assistant-message" maxlength="4000" rows="3" aria-label="发送给助手的消息" placeholder="描述一个业务场景，或告诉我想比较哪些模型…"></textarea>
          <div class="assistant-options">
            <button class="btn small" data-action="assistant-attach">${icon('attach')} 添加资料</button>
            <select id="assistant-model" aria-label="助手模型" title="助手模型 · 用于对话和工具选择"></select>
            <select id="assistant-limit" title="每轮最多请求助手模型的次数" aria-label="本轮调用上限">
              ${[2,4,6,8].map(n=>`<option value="${n}">最多 ${n} 次</option>`).join('')}
            </select>
            <button class="btn primary" data-action="assistant-send" id="assistant-send" title="发送 · Ctrl + Enter" aria-label="发送">${icon('send')}</button>
          </div>
        </div>
        <div class="assistant-advice"><span>对话和工具结果会发送给所选模型。发布题集、启动或取消实验前需确认。</span>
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

function assistantTurn(turn,data){
  const running=turn.status==='running',u=turn.usage;
  const drafts=new Map(),actions=new Set(),reports=new Set();
  for(const step of turn.trace){
    if(step.draft_id)drafts.set(step.draft_id,step);
    if(step.action_id)actions.add(step.action_id);
    if(step.experiment_id)reports.add(step.experiment_id);
  }
  const trace=turn.trace.map(t=>`<span class="assistant-step${t.ok?'':' failed'}">${icon(t.ok?'check':'close')}${esc(t.label)}
    ${t.error?` · ${esc(t.error)}`:''}</span>`).join('');
  return `<article class="assistant-turn">
    <div class="assistant-self">${turn.attachment.title?`<small>${icon('attach')} ${esc(turn.attachment.title)}</small>`:''}${esc(turn.prompt)}</div>
    <div class="assistant-reply">
      <div class="assistant-author">${icon('assistant')} <strong>评测助手</strong><span>${esc(turn.model_name)}</span></div>
      ${trace?`<div class="assistant-steps">${trace}</div>`:''}
      ${turn.text?`<div class="assistant-text">${esc(turn.text)}</div>`:''}
      ${turn.error?`<div class="assistant-error">${esc(turn.error)}</div>`:''}
      ${turn.status==='stopped'?'<div class="helper">本轮已停止，已写入的草稿会保留。</div>':''}
      ${running?`<div class="assistant-pulse">${turn.stopping?'正在停止，等待当前请求结束…':'正在处理…'}</div>`:''}
      <div class="assistant-links">
        ${[...drafts].map(([id,t])=>action(icon('edit')+' '+esc(t.title)+' · '+fmt(t.task_count)+' 题','assistant-draft',id,'btn small')).join('')}
        ${[...reports].map(id=>`<a class="btn small" href="#experiments/${encodeURIComponent(id)}">${icon('report')} 实验详情</a>`).join('')}
      </div>
      ${data.actions.filter(a=>actions.has(a.action_id)).map(assistantCard).join('')}
      <div class="assistant-meta">模型调用 ${u.calls} / ${u.limit} 次${u.input==null||u.output==null?'':` · 输入 ${fmt(u.input)} / 输出 ${fmt(u.output)} Token`}</div>
    </div>
  </article>`;
}

function assistantPrompt(text){
  const input=$('#assistant-message');
  if(!input){assistantState.text=text;return;}
  if(input.value.trim()&&input.value!==text&&!confirm('用这条消息替换当前输入吗？'))return;
  assistantState.text=input.value=text;
  input.focus();
}

function updateAssistantBadge(count){
  const badge=$('#agent-pending');
  if(!badge)return;
  badge.hidden=!count;
  badge.textContent=count?String(count):'';
  const label='评测助手'+(count?` · ${count} 项待确认`:'');
  badge.parentElement.title=label;
  badge.parentElement.setAttribute('aria-label',label);
}

function updateAssistant(){
  const panel=$('.assistant-panel'), a=assistantState,d=a.data;
  if(!panel)return;
  const input=$('#assistant-message'),model=$('#assistant-model'),limit=$('#assistant-limit'),send=$('#assistant-send');
  if(!panel.dataset.ready){
    const feed=$('#assistant-feed');
    let follow=true;
    if(typeof ResizeObserver!=='undefined'){
      const observer=new ResizeObserver(()=>{
        if(!feed.isConnected){observer.disconnect();return;}
        if(follow)feed.scrollTop=feed.scrollHeight;
      });
      observer.observe(feed);
      feed.onscroll=()=>{follow=feed.scrollHeight-feed.clientHeight-feed.scrollTop<60;};
    }
    panel.dataset.ready='1';
    input.value=a.text;
    input.oninput=()=>{a.text=input.value;};
    input.onkeydown=e=>{
      if(!e.isComposing&&e.key==='Enter'&&(e.ctrlKey||e.metaKey)){
        e.preventDefault();
        if(!assistantState.data?.busy)send.click();
      }
    };
    model.onchange=()=>{a.model=model.value;};
    limit.value=a.limit;
    limit.onchange=()=>{a.limit=Number(limit.value);};
  }
  if(!d){send.disabled=true;$('#assistant-sync').textContent='正在连接…';return;}
  const locked=d.turns[0]?.model_id;
  const models=state.models.filter(m=>m.has_key).sort((a,b)=>Number(b.id==='default')-Number(a.id==='default'));
  const options=models.map(m=>`<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('');
  if(model.dataset.options!==options){
    model.innerHTML=options||'<option value="">请先连接模型</option>';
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
  notice.innerHTML=!d.runtime.ready?esc(d.runtime.message):!a.model?`请先在 <a href="#models">模型连接</a> 中配置支持工具调用的模型。${locked?'更换模型请点击「新对话」。':''}`:'';
  $('#assistant-dot').classList.toggle('ready',!unavailable);
  $('#assistant-sync').textContent=unavailable?'待配置':d.busy?'处理中':'已就绪';
  const inbox=$('#assistant-inbox'),pending=d.actions.filter(x=>x.status==='pending').length;
  updateAssistantBadge(pending);
  inbox.hidden=!d.actions.length;
  inbox.textContent=pending?`${pending} 项待确认`:'操作记录';
  inbox.classList.toggle('pending',pending>0);
  const feed=$('#assistant-feed'),stream=d.turns.length?d.turns.map(t=>assistantTurn(t,d)).join(''):assistantIntro();
  if(feed._rendered!==stream){
    const follow=!feed._rendered||feed.scrollHeight-feed.clientHeight-feed.scrollTop<96||a.sending;
    feed.innerHTML=stream;
    feed._rendered=stream;
    if(follow)feed.scrollTop=feed.scrollHeight;
  }
  const file=$('#assistant-attachment');
  file.hidden=!a.draft;
  file.innerHTML=a.draft?`<span>${icon('stack')} ${esc(a.draft.title)} · ${fmt(a.draft.task_count)} 题</span>
    <button data-action="assistant-detach" class="icon-button" aria-label="移除资料">${icon('close')}</button>`:'';
  input.disabled=a.sending;
  limit.disabled=d.busy||a.sending;
  send.disabled=a.sending||(d.busy?current?.stopping:unavailable);
  send.innerHTML=icon(d.busy?'stop':'send');
  send.setAttribute('aria-label',d.busy?'停止':'发送');
  send.title=d.busy?'请求停止，当前调用仍可能计费':'发送 · Ctrl + Enter';
  panel.querySelector('[data-action="assistant-attach"]').disabled=a.sending||d.busy;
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
      const payload={model_id:a.model,max_calls:a.limit,prompt};
      if(a.draft)Object.assign(payload,{draft_id:a.draft.id,version:a.draft.version});
      await assistantApi('chat',payload);
      input.value=a.text='';
      a.draft=null;
    }
    await fetchAssistant();
    updateAssistant();
  }finally{
    a.sending=false;
    updateAssistant();
    if(input.isConnected)input.focus({preventScroll:true});
  }
}

async function assistantClick(name,id,button){
  if(name==='example')assistantPrompt(assistantPrompts[Number(id)][3]);
  else if(name==='send')await assistantSend();
  else if(name==='reset'){
    if((assistantState.data?.turns.length||assistantState.text)&&!confirm('开始新对话会清除当前对话和助手的待确认操作，保留已保存的草稿、数据集和实验。继续吗？'))return;
    await assistantApi('reset',{});
    Object.assign(assistantState,{text:'',draft:null});
    $('#assistant-message').value='';
    await fetchAssistant();
    updateAssistant();
  }
  else if(name==='attach')await assistantAttach();
  else if(name==='detach'){assistantState.draft=null;updateAssistant();}
  else if(name==='draft')scenarioEditor(await scenarioApi(id));
  else if(name==='connect')await assistantConnections();
  else if(name==='info')assistantInfo();
  else if(name==='inbox')await assistantInbox();
  else if(name==='review')await assistantReview(id);
  else if(name==='start')newExperiment(null,[],id);
  else if(name==='compare'||name==='analyze'){
    const recent=assistantState.data.actions.filter(a=>a.embedded&&a.status==='approved').slice(-8);
    if(name==='compare'){
      const latest=recent.filter(x=>x.kind==='publish').at(-1)?.result;
      const target=latest?.dataset_id===id?'「'+latest.title+'」':'（ID '+id+'）';
      assistantPrompt('请用刚发布的题集'+target+'对比两个模型，先查看可用模型并生成评测申请。');
    }else{
      const latest=recent.filter(x=>x.kind==='run').at(-1)?.result;
      const target=latest?.experiment_ids[0]===id?'「'+latest.name+'」':id;
      assistantPrompt('请分析实验'+target+'的模型对比结果，说明样本量、速度和准确率差异。');
    }
  }
}
