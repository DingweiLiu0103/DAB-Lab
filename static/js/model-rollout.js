// A separate text entry point. Never replace a model in the experiment or assistant UI.
function openPrivateRollout(proposal=null){
  const t=(zh,en)=>uiLocale()==='en'?en:zh;
  const labels={
    empty:t('尚未发布','No release'),checking:t('核对中','Checking'),failed:t('影子验证失败','Shadow failed'),
    review:t('等待批准','Awaiting approval'),canary:t('灰度中','Canary'),promoted:t('候选已全量启用','Candidate active'),
    rolled_back:t('已切回基线','Back on baseline')
  };
  const actions={
    status:t('刷新状态','Refresh'),shadow:t('影子验证','Run shadow check'),approve:t('批准灰度','Approve canary'),
    promote:t('全部切到候选','Promote candidate'),rollback:t('切回基线','Roll back'),send:t('发送一次','Send once')
  };
  const names={baseline:t('基线','Baseline'),candidate:t('候选','Candidate')};
  const model=m=>esc(m.name+' · '+m.version+' ('+m.id+')');
  const button=(action,primary=false)=>'<button class="btn'+(primary?' primary':'')+'" data-rollout="'+action+'">'+actions[action]+'</button>';
  modal(t('私有端点发布','Private rollout'),'<div id="private-rollout" aria-live="polite"></div>');
  const host=$('#private-rollout');
  let state,waiting=false;
  function describe(role){
    const row=state.stats[role],check=state.shadow[role];
    const health=check?(check.ok?t('正常','OK'):t('失败','Failed'))+' · '+check.ms+' ms':'—';
    const cost=row.cost==null?t('未知','Unknown'):Number(row.cost.toPrecision(5));
    return '<div class="panel"><b>'+names[role]+' · '+model(state.pair[role])+'</b>'+
      '<p>'+t('影子验证','Shadow')+' · '+health+'</p><div class="helper">'+
      t('请求','Requests')+' '+row.completed+' · '+t('错误','Errors')+' '+row.errors+
      ' · '+t('最长耗时','Max latency')+' '+row.max_ms+' ms · Token '+(row.tokens??'—')+
      ' · '+t('费用','Cost')+' '+cost+'</div></div>';
  }
  function render(){
    const s=state.stage,canStart=['empty','failed','rolled_back'].includes(s)&&!state.busy;
    let body='<p class="helper">'+t('此入口只发送你在这里确认的文本，不会更换实验或助手的连接。灰度期间每 20 次请求中的第 20 次发给候选。','Only text confirmed here is routed. Experiments and assistants keep their connections. The candidate receives every twentieth request during canary.')+'</p>'+
      '<h3 data-stage="'+s+'" data-revision="'+state.revision+'">'+labels[s]+'</h3>';
    if(state.pair){
      body+=describe('baseline')+describe('candidate')+
        '<p class="helper">'+t('操作人','Operator')+' · '+esc(state.actor)+' · '+esc(state.changed)+'<br>'+
        t('报告核对摘要','Review digest')+' · '+esc(state.evidence)+'</p>';
    }
    if(state.busy)body+='<p>'+t('原请求尚未返回或结果未知。仅刷新或切回基线，已发出的请求可能计费。','Pending or unknown result. Refresh or roll back. Sent requests may incur charges.')+'</p>';
    else if(canStart&&proposal){
      body+='<h3>'+t('待验证版本','Proposed versions')+'</h3><p>'+model(proposal.pair.baseline)+' → '+model(proposal.pair.candidate)+'</p>'+
        '<p>'+t('两条连接分别接收一次固定文本，最多两次调用，可能计费。','Each connection receives a fixed message. Up to two calls, possibly billable.')+' <code>Reply exactly OK.</code></p>'+button('shadow',true);
    }else if(s==='empty'){
      body+='<p>'+t('从实验对比报告打开回归判定，勾选私有端点核对。单组、单候选通过后可启动影子验证。','Check private endpoints from a comparison report. Start shadow verification after a single pair passes.')+'</p>';
    }
    if(!state.busy&&['canary','promoted','rolled_back'].includes(s)){
      const role=s==='promoted'||(s==='canary'&&(state.requests+1)%state.interval===0)?'candidate':'baseline';
      body+='<label class="field">'+t('本次发送至','Send to')+' '+names[role]+' · '+model(state.pair[role])+
        '<textarea rows="3" maxlength="2000" autocomplete="off"></textarea></label>'+button('send',true);
    }
    if(state.served){
      body+='<p>'+t('实际连接','Served by')+' · '+esc(state.served)+'</p><p style="white-space:pre-wrap">'+
        esc(state.reply||t('请求失败，未重新发送。','Request failed. No retry.'))+'</p>';
    }
    body+='<div class="form-actions">'+button('status');
    if(!state.busy&&s==='review')body+=button('approve',true);
    if(!state.busy&&s==='canary'&&state.stats.candidate.completed&&!state.stats.candidate.errors)body+=button('promote');
    if(s!=='empty'&&(s!=='rolled_back'||state.busy))body+=button('rollback');
    host.innerHTML=body+'</div>';
  }
  async function perform(action){
    if(waiting)return;
    const payload={action};
    if(action!=='status'){
      payload.revision=state.revision;
      if(action==='shadow')Object.assign(payload,{params:proposal.params,evidence:proposal.evidence});
      if(action==='send'){
        const field=host.querySelector('textarea');
        if(!field.value.trim()){field.focus();return;}
        payload.message=field.value;
      }
      const charge=action==='shadow'?t('最多两次调用，可能计费。','Up to two billable calls.'):
        action==='send'?t('本次向所示私有端点发送文本，可能计费。','Send this text to the indicated endpoint. Charges may apply.'):'';
      if(!confirm(actions[action]+'? '+charge))return;
      payload.confirmed=true;
    }
    waiting=true;
    host.querySelectorAll('button,textarea').forEach(b=>b.disabled=true);
    try{
      const next=await api('/api/models/rollout',payload);
      if(!host.isConnected||!$('#dialog').open)return;
      if(action==='shadow')proposal=null;
      state=next;
      render();
    }catch(e){
      if(host.isConnected)host.innerHTML='<p>'+esc(e.message)+'</p>'+button('status');
    }finally{waiting=false;}
  }
  host.onclick=e=>{
    const b=e.target.closest('[data-rollout]');
    if(b)perform(b.dataset.rollout);
  };
  perform('status');
}
