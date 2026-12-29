// An API token is shown once, only in the issuing dialog. Never store it in the URL or localStorage.
function assistantInfo(){
  const d=assistantState.data;
  if(!d)return;
  modal('助手权限与费用',`<div class="agent-dialog">
    <h3>DeepSeek Harness · ${esc(d.runtime.version)}</h3>
    <p>桌面端按 Enter 发送，Shift + Enter 换行，Esc 停止。手机用发送按钮。选中回复中的文字可引用，拖入 CSV、XLSX 或场景包可添加资料。</p>
    <p>输入 @ 引用题集、模型或实验，输入 / 查找常用任务。引用只发送类别、名称和 ID，工具按需读取可用信息。添加的草稿允许助手修改，引用已发布题集不会修改原题。</p>
    <p>接口不接受流式请求时，关闭「流式回复」后手动重试。已经发送的请求不会自动重发。</p>
    <p>助手使用「模型连接」中选定的模型。请选支持工具调用的对话模型。切换模型需要新对话。</p>
    <p>最近 6 轮对话、指定草稿、模型和数据集目录、工具返回的指标摘要等可能发送给该模型。请先确认可向该服务提供这些信息。上传的原始表格留在本机。运行评测时，被测模型可能看到题目、图片和必要的查询数据。</p>
    <p>每轮最多调用 ${d.runtime.max_calls} 次模型，每次最多输出 8,192 Token。对话、出题和解读均按模型服务规则计费。实验单独确认，费用另计。停止后不再发起新请求，已经发出的请求可能计费。</p>
    <p>对话仅在当前登录会话中保留最近 20 轮。新对话会清除对话和助手的待确认操作。已保存的草稿、题集和实验仍可在平台查看。</p>
    <details><summary>可用工具</summary>${assistantTools(d,true)}</details></div>`);
}

function assistantTools(d,embedded=false){
  return `<dl class="agent-tools">${d.tools.filter(t=>!embedded||(!t.external_only&&(t.scope==='flows'?d.flows:(t.scope==='projects')===!!d.project))).map(t=>`
    <dt>${esc(t.title)} <code>${esc(t.name)}</code></dt><dd>${esc(t.description)}</dd>`).join('')}</dl>`;
}

async function assistantConnections(){
  const d=await fetchAssistant();
  const endpoint=location.origin+'/mcp/lab';
  const projectList=d.projects||[];
  const projectOptions=projectList.map(item=>`<option value="${esc(item.id)}">${esc(item.name)} · v${item.revision}</option>`).join('');
  const binding=id=>{
    const item=projectList.find(p=>p.id===id);
    if(!item)throw Error('请选择已授权的项目。');
    return {project_id:id,revision:item.revision};
  };
  modal('接入智能体',`<div class="agent-dialog">
    <p class="helper">供本机的 MCP 客户端或 HTTP 工具调用。为每个智能体单独授权，发布题集和启动或取消实验都需在本页确认。</p>
    <dl class="agent-endpoints">
      <dt>Streamable HTTP</dt><dd><code>${esc(endpoint)}</code></dd>
      <dt>OpenAPI 3.1</dt><dd><code>${esc(location.origin)}/api/v1/openapi.json</code></dd>
    </dl>
    ${d.connections.length?`<h3>已授权的连接</h3>${d.connections.map(g=>`
      <div class="agent-connection"><div><b>${esc(g.label)}</b><small>${esc(date(g.expires*1000))} 到期 · 调用 ${fmt(g.calls)} 次${g.last_tool?' · '+esc(g.last_tool):''}</small>
      <small>${g.scopes.map(s=>esc(d.scopes[s])).join(' · ')}</small></div><button class="btn small" data-revoke="${esc(g.grant_id)}">撤销</button></div>`).join('')}`:''}
    ${projectList.length?`<section>
      <h3>工作台助手的项目范围</h3>
      <label class="field">新对话<select id="assistant-project"><option value="">常规助手</option>${projectOptions}</select></label>
      <label class="sc-checkbox"><input type="checkbox" id="assistant-flow" disabled>另授权一份新流程草稿，提额、试跑和发布需分别确认</label>
      <p class="helper">选择项目后默认开放该项目的版本、字段统计、任务和报告查询。摘要可能发给助手模型。切换将清空当前对话和待确认操作。</p>
      <button type="button" class="btn" id="assistant-project-start" ${d.busy?'disabled':''}>切换并开始新对话</button>
    </section>`:''}
    <form id="agent-grant">
      <h3>新建连接</h3>
      <div class="assistant-pick"><label class="field">连接名称<input name="label" id="agent-label" value="本机智能体" maxlength="48" required></label>
      <label class="field">有效期<select name="minutes"><option value="15">15 分钟</option><option selected value="30">30 分钟</option><option value="60">60 分钟</option></select></label></div>
      ${projectList.length?`<label class="field">授权范围<select id="agent-project" name="project"><option value="">常规工具</option>${projectOptions}</select></label>
        <label class="sc-checkbox"><input type="checkbox" name="flows" id="agent-flow" disabled>另授权一份新流程草稿，提额、试跑和发布需分别确认</label>
        <p class="helper">选择一个项目时默认仅授予该项目只读查询权限。</p>`:''}
      <div id="agent-general">
      ${Object.entries(d.scopes).filter(([key])=>!['projects','flows'].includes(key)).map(([k,label])=>`<label class="sc-checkbox">
        <input name="scopes" type="checkbox" value="${esc(k)}" ${k==='catalog'?'disabled checked':''}>${esc(label)}</label>`).join('')}
      </div><small>默认只读目录。退出登录、会话过期、修改密码或重启服务会使令牌失效。</small>
      <details><summary>全部 ${fmt(d.tools.length)} 个工具</summary>${assistantTools(d)}</details>
      <div class="inline-error" id="agent-grant-error" role="alert"></div>
      <div class="form-actions"><button type="button" class="btn ghost" data-action="close">取消</button><button id="assistant-issue" class="btn primary">生成临时令牌</button></div>
    </form></div>`);
  for(const button of $$('[data-revoke]'))button.onclick=async()=>{
    button.disabled=true;
    try{
      await assistantApi('revoke',{grant_id:button.dataset.revoke});
      await assistantConnections();
      toast('已撤销连接');
    }catch(e){button.disabled=false;$('#agent-grant-error').textContent=e.message;}
  };
  if(projectList.length){
    const project=$('#assistant-project');
    project.value=d.project?.project_id||'';
    const flows=$('#assistant-flow');
    flows.disabled=!project.value;
    project.onchange=()=>{flows.checked=false;flows.disabled=!project.value;};
    $('#assistant-project-start').onclick=async event=>{
      if(!uiConfirm('将清空当前对话和助手待确认操作，开始新对话。继续吗？'))return;
      const button=event.currentTarget;
      button.disabled=true;
      try{
        await assistantApi('reset',project.value?{...binding(project.value),flows:flows.checked}:{});
        Object.assign(assistantState,{text:'',draft:null,refs:[]});
        assistantView?.triggers.close();
        const input=$('#assistant-message');
        if(input){input.value='';input.oninput();}
        await fetchAssistant();
        closeModal();
        if(input)updateAssistant();
      }catch(error){$('#agent-grant-error').textContent=error.message;}
      finally{button.disabled=false;}
    };
    $('#agent-project').onchange=e=>{$('#agent-general').hidden=!!e.target.value;$('#agent-flow').checked=false;$('#agent-flow').disabled=!e.target.value;};
  }
  $('#agent-grant').onsubmit=async e=>{
    e.preventDefault();
    if(modalBusy)return;
    const form=new FormData(e.target);
    const button=$('#assistant-issue');
    modalBusy=button.disabled=true;
    try{
      const mode=form.get('project')?{scopes:[form.has('flows')?'flows':'projects'],...binding(form.get('project'))}:{scopes:['catalog',...form.getAll('scopes')]};
      const grant=await assistantApi('connections',{label:form.get('label'),minutes:Number(form.get('minutes')),...mode});
      assistantSecret(grant,endpoint);
    }catch(err){$('#agent-grant-error').textContent=err.message;}
    finally{modalBusy=button.disabled=false;}
  };
}

function assistantSecret(grant,endpoint){
  const headers={Authorization:'Bearer '+grant.token};
  const options={
    token:grant.token,
    mcp:json({mcpServers:{'dataforge':{type:'http',url:endpoint,headers}}}),
    dsh:scenarioGrant(grant.token).replace('/mcp/scenario','/mcp/lab'),
  };
  modal('连接已创建',`<div class="agent-dialog">
    <p>${esc(grant.label)} · ${esc(date(grant.expires*1000))} 到期</p>
    <p class="helper">仅显示这一次。只在可信客户端中使用，请勿放进对话、代码仓库或共享文档。</p>
    <label class="field">凭据格式<select id="agent-format"><option value="token">Bearer 令牌</option><option value="mcp">MCP 客户端 JSON</option><option value="dsh">DeepSeek Harness YAML</option></select></label>
    <textarea id="agent-secret" aria-label="临时凭据" rows="4" readonly autocomplete="off" spellcheck="false"></textarea>
    <p class="helper">在 HTTP 请求中使用 <code>Authorization: Bearer &lt;令牌&gt;</code>。下载的工具定义不包含令牌。</p>
    <div class="form-actions"><button class="text-btn" id="assistant-spec">下载 OpenAPI</button>
      <button class="btn" id="agent-copy">复制</button><button class="btn primary" data-action="close">完成</button></div>
    <div role="alert" id="agent-note"></div></div>`);
  const area=$('#agent-secret'),note=$('#agent-note');
  $('#agent-format').onchange=e=>{
    area.value=options[e.target.value];
    area.rows=e.target.value==='token'?3:10;
    note.textContent='';
  };
  area.value=grant.token;
  $('#agent-copy').onclick=async()=>{
    try{await navigator.clipboard.writeText(area.value);note.textContent='已复制，请妥善保管';}
    catch{area.focus();area.select();note.textContent='请手动复制选中的凭据';}
  };
  $('#assistant-spec').onclick=async()=>{
    try{
      const response=await fetch('/api/v1/openapi.json',{headers,credentials:'omit',redirect:'error'});
      if(!response.ok)throw Error('连接已失效');
      downloadLocalFile('dataforge.openapi.json',await response.blob());
    }catch(e){note.textContent=e.message;}
  };
}
