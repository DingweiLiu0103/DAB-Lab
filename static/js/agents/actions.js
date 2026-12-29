// Import bytes only over the authenticated local channel. The agent gets a draft ID on send.
function assistantSelect(doc,open=false){
  const draft={id:doc.id,version:doc.version,title:doc.title,task_count:doc.tasks.length};
  const prompt=doc.kind==='text'?'请按这份草稿的场景说明，设计 3 道有唯一答案的文本题，附标准答案和评分规则。':
    doc.table?'请根据选中的表格结构出 3 道有唯一答案的分析题，使用本地参考 SQL 校验，完成后申请发布。':
      '请按草稿要求合成表格并编写 3 道分析题，使用参考 SQL 校验。';
  const message=uiText(doc.tasks.length?'请查看选中的场景草稿，检查题目能否客观评分，指出覆盖不足的地方。':prompt);
  if(open)return assistantContext(message,[],draft);
  assistantState.draft=draft;
  if(!assistantState.text)assistantPrompt(message);
  updateAssistant();
}

function bindAssistantDrop(panel){
  const files=e=>e.dataTransfer?.types.includes('Files');
  panel.ondragover=e=>{
    if(!files(e))return;
    e.preventDefault();
    panel.classList.add('dragging');
  };
  panel.ondragleave=e=>{if(!panel.contains(e.relatedTarget))panel.classList.remove('dragging');};
  panel.ondrop=async e=>{
    panel.classList.remove('dragging');
    if(!files(e))return;
    e.preventDefault();
    const [file,...extra]=e.dataTransfer.files;
    if(assistantState.data?.busy||assistantState.sending)return toast('请等本轮结束后再添加资料。');
    if(!file||extra.length||!/\.(xlsx|csv|json)$/i.test(file.name)||file.size>4*1024*1024)
      return toast('请拖入一份不超过 4 MB 的 CSV、XLSX 或场景包。');
    const transfer=new DataTransfer();
    transfer.items.add(file);
    try{
      const pack=/\.json$/i.test(file.name);
      if(pack)assistantImportPackage();
      else await assistantAttach();
      const input=$(pack?'#sc-package':'#assistant-file');
      if(!input)return;
      input.files=transfer.files;
      input.dispatchEvent(new Event('change',{bubbles:true}));
    }catch(err){toast(err.message);}
  };
}

function assistantImportPackage(){
  restoreScenario(doc=>{assistantSelect(doc);$('#dialog').close();},assistantAttach);
}

async function assistantAttach(){
  const drafts=await api('/api/scenarios');
  modal('添加资料',`<div class="agent-dialog">
    <p class="helper">文件先在本机导入为草稿。发送消息后，助手可读取并修改所选草稿，包括文本题答案和参考 SQL。表格只提供列名、类型和行数。</p>
    ${drafts.length?`<div class="assistant-pick">
      <select id="assistant-drafts" aria-label="选择草稿">${drafts.map(d=>`<option value="${esc(d.id)}">${esc(d.title)} · ${fmt(d.task_count)} 题</option>`).join('')}</select>
      <button class="btn" id="assistant-existing">使用草稿</button></div>`:''}
    <form id="modal-form">
      <label class="field">上传表格<input type="file" accept=".csv,.xlsx" id="assistant-file" required>
        <small>UTF-8 CSV 或 Excel 首张表，最多 4 MB、5,000 行、40 列。</small></label>
      <label class="field">场景名称<input name="title" maxlength="80" required placeholder="例如 门店月度经营分析"></label>
      <label class="field">业务说明<textarea name="brief" maxlength="4000" required rows="2" placeholder="希望考察哪些指标，有哪些计算规则？"></textarea></label>
      ${formActions('导入并选用','<button class="text-btn" type="button" id="assistant-package">导入场景包</button>')}
    </form></div>`);
  $('#assistant-package').onclick=assistantImportPackage;
  if(drafts.length)$('#assistant-existing').onclick=async()=>{
    try{assistantSelect(await scenarioApi($('#assistant-drafts').value));closeModal();}
    catch(e){$('#form-error').textContent=e.message;}
  };
  bindForm(async fields=>{
    const file=$('#assistant-file').files[0];
    if(!file||file.size>4*1024*1024)throw Error('请选择不超过 4 MB 的表格。');
    const doc=await scenarioApi('create',{title:fields.get('title'),brief:fields.get('brief'),kind:'table',quantity:3,
      share_examples:false,file:{name:file.name,content:await readFileBase64(file)}});
    assistantSelect(doc);
  });
}

const assistantKinds={flow_run:'试跑流程',flow_publish:'发布流程结果',flow_increase:'提高行数上限',publish:'发布题集',run:'启动评测',cancel:'取消实验'};
const assistantStatuses={pending:'待确认',approved:'已确认',rejected:'已拒绝',expired:'已过期',failed:'未执行',replaced:'已由新版替代'};
function assistantCard(a){
  const p=a.preview,r=a.result,active=a.status==='pending';
  const note=a.kind.startsWith('flow_')?`${p.project} · 草稿 v${p.version} · ${fmt(p.rows)} 行 · 本地处理`:a.kind==='run'?`${p.models.map(m=>m.name).join(' / ')} · ${p.dataset.name} · ${fmt(p.trials)} 次运行 · 最多 ${fmt(p.max_batch_calls)} 次模型请求`:
    a.kind==='publish'?`${scenarioTypes[p.kind].name} · ${fmt(p.task_count)} 题 · 草稿 v${p.version}`:'确认后将尽快停止当前实验';
  let links='';
  if(active)links=action('查看并确认','assistant-review',a.action_id,'btn primary small');
  if(r.dataset_id){
    links=action('选择模型','assistant-start',r.dataset_id,'btn small');
    if(a.embedded)links+=action('让助手对比','assistant-compare',r.dataset_id,'btn small');
  }
  if(r.batch_id){
    links=`<a class="btn small" href="#experiments/${encodeURIComponent(r.experiment_ids[0])}">查看进度</a>
      <a class="btn small" href="#report/${encodeURIComponent(r.batch_id)}">评测报告</a>`;
    if(a.embedded&&r.experiment_ids.length===1)links+=action('解读结果','assistant-analyze',r.experiment_ids[0],'btn small');
  }
  return `<div class="assistant-card ${active?'pending':''}">
    <div class="assistant-card-title"><strong>${assistantKinds[a.kind]} · ${esc(p.title||p.name)}</strong><span>${assistantStatuses[a.status]}</span></div>
    <p>${esc(note)}</p>${r.error?`<p class="assistant-error">${esc(r.error)}</p>`:''}
    <div class="assistant-card-footer"><small>${esc(a.label)}${active?' · '+esc(date(a.expires*1000))+' 前确认':''}</small>
    <div class="assistant-links">${links}</div></div>
  </div>`;
}

async function assistantInbox(){
  const d=await fetchAssistant();
  const items=d.actions.slice().reverse().sort((a,b)=>Number(b.status==='pending')-Number(a.status==='pending'));
  modal('操作记录',`<div class="agent-dialog">${items.map(assistantCard).join('')||'<p>暂无操作请求。</p>'}</div>`);
}

function assistantRunSummary(p,destinations){
  const names={single:'Single-Pass SQL',react:'ReAct',plan:'Plan-and-Execute',vision:'Direct LLM',text:'文本直答'};
  return `<div class="assistant-facts">
    ${keyval('数据集',esc(p.dataset.name)+' · '+fmt(p.task_count)+' 题')}
    ${keyval('评测架构',p.architectures.map(v=>names[v]).join(' / '))}
    ${keyval('运行参数',`每题 ${p.repeats} 次 · 并发 ${p.concurrency} · 思考${esc(thinkingNames[p.thinking_mode])}${p.thinking_api?' · '+esc(p.thinking_api):''}`)}
    ${keyval('调用上限',`${fmt(p.trials)} 次运行 · 最多 ${fmt(p.max_batch_calls)} 次请求`)}
    ${keyval('输出上限',`每次 ${fmt(p.max_tokens)} Token`)}
    ${p.architectures.some(v=>['react','plan'].includes(v))?keyval('执行步数','每次最多 '+p.max_steps+' 步'):''}
    ${p.models.map((m,i)=>keyval(i?'对比模型':'基准模型',`${esc(m.name)} · ${esc(m.model)}<small>${esc(destinations[i]||'请检查连接')}</small>`)).join('')}
  </div>
  ${p.task_ids.length?`<details><summary>选中的题目</summary>${esc(p.task_ids.join('、'))}</details>`:''}
  ${p.author_overlap?.length?`<p class="assistant-error">${esc(p.author_overlap.join('、'))} 也参与了出题，结果可能偏高。建议另选模型或请同事独立复核题目。</p>`:''}
  ${p.budget_may_stop?'<p class="assistant-error">调用上限可能在全部任务完成前用尽。</p>':''}
  <p class="helper">题目与必要的图片、表结构或查询结果将发送给上述模型，按供应商规则计费。单次运行限时 300 秒，累计 Token 达 32,768 后停止继续请求。</p>`;
}

function assistantQuestionList(tasks,start=0){
  return `<ol class="assistant-questions" start="${start+1}">${tasks.map(q=>`<li><b>${esc(q.question)}</b>
    <div>${esc(q.sql?'计算结果':scenarioAnswers[q.validator]?.[0]||q.validator)} · ${esc(scenarioAnswer(q.expected,q.validator))}</div>
    ${q.tags?.length?`<small>${esc(q.tags.join(' · '))}</small>`:''}
    ${q.sql?`<code>${esc(q.sql)}</code>`:''}</li>`).join('')}</ol>`;
}
function assistantEditReview(request,doc){
  const table=doc.kind==='table';
  modal('修改题目与答案',`<form id="modal-form" class="agent-dialog agent-revision">
    <h3>${esc(doc.title)} · ${doc.tasks.length} 题</h3>
    <p class="helper">修改只保存在当前工作区。校验通过后会替换旧申请，仍须重新核对才能发布。</p>
    ${table?scenarioTableInfo(doc.table):''}
    ${doc.tasks.map((t,i)=>scenarioCard(t,table,i)).join('')}
    <div class="inline-error" role="alert" id="form-error"></div>
    <div class="form-actions"><button type="button" class="btn ghost" id="review-back">返回核对</button>
      <button type="submit" class="btn primary" disabled>校验并保存</button></div>
    </form>`);
  const form=$('#modal-form'),submit=form.querySelector('[type=submit]'),back=$('#review-back');
  const error=$('#form-error');
  form.oninput=e=>{
    form.dataset.dirty='true';
    submit.disabled=false;
    const el=e.target,card=el.closest('.sc-card');
    if(el.matches('.sc-sql'))card.querySelector('output').textContent='等待校验';
    if(el.matches('.sc-validator'))card.querySelector('.sc-expected').placeholder=scenarioAnswers[el.value][1];
  };
  back.onclick=async()=>{
    if(!mayCloseDialog())return;
    try{await assistantReview(request.action_id);}catch(e){error.textContent=e.message;}
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(modalBusy||submit.disabled)return;
    let saved=false;
    modalBusy=submit.disabled=back.disabled=$('#close-dialog').disabled=true;
    submit.textContent='正在校验…';
    form.querySelectorAll('.sc-card').forEach(card=>card.inert=true);
    try{
      const reply=await assistantApi('revise',{action_id:request.action_id,version:doc.version,tasks:readScenarioCards(table)});
      saved=true;
      form.dataset.dirty='false';
      if(form.isConnected)await assistantReview(reply.action_id);
    }catch(e){
      if(saved){
        $('#dialog').close();
        toast('修改已保存，请从操作记录重新核对新版申请。');
      }else{
        error.textContent=e instanceof TypeError?'连接中断，请关闭后从操作记录核对保存结果。':e.message;
        error.scrollIntoView({block:'center'});
      }
    }finally{
      modalBusy=submit.disabled=back.disabled=$('#close-dialog').disabled=false;
      submit.textContent='校验并保存';
      form.querySelectorAll('.sc-card').forEach(card=>card.inert=false);
    }
  };
}

function assistantFlowSummary(p,kind){
  const describe=v=>`${esc(v.name)} · ${esc(v.columns.join('、'))}<br>${v.filter_column?esc(v.filter_column)+' = '+esc(v.equals):'无筛选'} · ${v.deduplicate?'去重':'保留重复行'}`;
  return `<div class="assistant-facts">
    ${keyval('项目',esc(p.project)+' · 草稿 v'+p.version)}
    ${keyval('输入版本',esc(p.source_name)+' · '+fmt(p.rows)+' 行<br><code>'+esc(p.source)+'</code>')}
    ${p.before?keyval('修改前',describe(p.before)+'<br><code>'+esc(p.before.source)+'</code>'):''}
    ${keyval('当前方案',describe(p))}
    ${keyval('处理行数上限',fmt(p.limit)+(p.requested?' → '+fmt(p.requested):''))}
    ${keyval('执行环境',esc(p.processor)+' · 本地隔离进程')}
    ${keyval('数据去向',kind==='flow_increase'?'仅修改当前草稿上限，不启动计算':kind==='flow_run'?'本地试跑，仅保留校验结果和行数':'生成项目内派生表 · '+fmt(p.output_rows)+' 行')}
    ${keyval('本次操作费用','0 美元 · 无外部写回或模型请求')}
  </div><p class="helper">对话本身按所选模型计费。修改方案后须重新申请。</p>`;
}

async function assistantReview(id,edit=false){
  const data=await fetchAssistant(),a=data.actions.find(item=>item.action_id===id);
  if(!a||a.status!=='pending'){updateAssistant();throw Error('请求已过期或已处理。');}
  const p=a.preview;
  let content='',valid=true,editable=null,reviewDoc;
  if(a.kind==='publish'){
    const doc=await scenarioApi(p.draft_id);
    valid=doc.version===p.version;
    if(valid)reviewDoc=doc;
    if(valid&&a.embedded&&!data.busy)editable=doc;
    if(edit&&editable)return assistantEditReview(a,doc);
    content=valid?`<p class="helper">${scenarioTypes[doc.kind].name} · ${fmt(doc.tasks.length)} 题 · 版本 ${doc.version}</p>
      ${doc.table?scenarioTableInfo(doc.table):''}
      ${a.origin?'<p class="helper">修改已保存，原申请已失效。请重新核对以下内容。</p>':''}
      ${editable?'<button type="button" class="text-btn" id="review-edit">修改题目与答案</button>':''}
      <div id="answer-check"></div>${assistantQuestionList(doc.tasks)}`:'<p class="assistant-error">草稿已变化，请拒绝旧请求并重新提交。</p>';
  }else if(a.kind.startsWith('flow_'))content=assistantFlowSummary(p,a.kind);
  else if(a.kind==='run')content=assistantRunSummary(p,a.destinations);
  else content='<p>停止后将保留已经完成的结果，正在处理的模型请求仍可能产生费用。</p>';
  const verb=assistantKinds[a.kind];
  modal('确认'+verb,`<form id="modal-form" class="agent-dialog">
    <small>${esc(a.label)} 提交 · ${esc(date(a.expires*1000))} 前有效</small><h3>${esc(p.title||p.name)}</h3>
    ${content}
    ${a.kind==='publish'&&valid?'<label class="sc-checkbox"><input type="checkbox" required id="assistant-reviewed">已核对题目、评分方式和答案</label>':''}
    ${formActions('确认'+verb,'<button type="button" id="assistant-reject" class="text-btn">拒绝请求</button>')}
  </form>`);
  if(reviewDoc)bindVerification(reviewDoc,$('#assistant-reviewed'),()=>{
    $('#modal-form [type="submit"]').disabled=$('#assistant-reviewed').disabled;
  });
  if(editable)$('#review-edit').onclick=()=>assistantEditReview(a,editable);
  if(!valid)$('#modal-form [type="submit"]').disabled=true;
  const reject=$('#assistant-reject');
  reject.onclick=async()=>{
    if(modalBusy)return;
    reject.disabled=true;
    modalBusy=true;
    try{
      await assistantApi('decide',{action_id:id,approve:false});
      $('#dialog').close();toast('已拒绝请求');
      await refresh();
    }catch(e){$('#form-error').textContent=e.message;}
    finally{modalBusy=reject.disabled=false;}
  };
  bindForm(async()=>{
    const reply=await assistantApi('decide',{action_id:id,approve:true});
    if(reply.kind==='run'&&reply.result?.batch_id)watchedRuns.set(reply.result.batch_id,{id:reply.result.batch_id,done:0,total:a.preview.trials});
    if(route.page!=='assistant'||!a.embedded||reply.kind==='cancel'){
      toast(reply.kind.startsWith('flow_')?assistantKinds[reply.kind]+'已完成':reply.kind==='run'?'实验已加入队列':reply.kind==='cancel'?'已申请取消实验':'题集已发布');
    }
  });
}
