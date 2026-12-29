// Scenario authoring always starts locally. Generating and running are separate actions.
const scenarioTypes={
  text:{name:'文本任务',icon:'text',note:'分类、信息提取、规则计算',
    title:'售后工单分流',brief:'测试客服能否将一条工单分到退款、换货、物流、其他中的一类。每题要给出完整工单、候选标签和判定规则，包含口语表达和容易混淆的情况。每题只返回一个标签。'},
  table:{name:'表格分析',icon:'single',note:'上传表格或用 AI 合成，按查询结果评分',
    title:'门店经营分析',brief:'为门店主管出题，覆盖订单量、销售额和门店排行。问题中写清是否只统计已支付订单。金额以元为单位，保留两位小数。'}
};
const scenarioCSV='门店,日期,金额,状态\n东区,2026-04-01,120.00,已支付\n西区,2026-04-02,78.00,已支付\n东区,2026-04-03,19.50,已退款\n西区,2026-04-03,60.00,已支付\n';
const scenarioKey=d=>({id:d.id,version:d.version});
const scenarioApi=(name,body)=>api('/api/scenarios/'+name,body);
const scenarioSettings=()=>({title:$('#sc-title').value.trim(),brief:$('#sc-brief').value.trim(),
  quantity:Number($('#sc-count').value),append:!!$('#sc-append')?.checked,share_examples:!!$('#sc-share')?.checked});
function scenarioFields(d){
  return `<div class="sc-fields">
    <label class="field">题集名称<input id="sc-title" required maxlength="80" value="${esc(d.title)}" placeholder="例如  客服意图识别"></label>
    <label class="field">本轮题数<input id="sc-count" type="number" min="1" max="20" required value="${d.quantity||6}"></label>
  </div>
  <label class="field">场景说明<textarea id="sc-brief" required maxlength="4000" placeholder="请描述业务目标、输入样例、判断规则和希望覆盖的边界情况。">${esc(d.brief)}</textarea></label>`;
}
function shareRows(checked=false){
  return `<label class="sc-checkbox"><input id="sc-share" type="checkbox" ${checked?'checked':''}>允许出题智能体查看前三行数据</label>`;
}
function scenarioJob(button,job){
  return async event=>{
    event?.preventDefault();
    if(modalBusy||button.disabled)return;
    const form=button.closest('.sc-work'), area=form.querySelector('fieldset'), message=form.querySelector('[role=alert]');
    const prev=button.textContent;
    message.textContent='';
    modalBusy=true;
    $('#close-dialog').disabled=area.disabled=button.disabled=true;
    button.textContent=button.dataset.busy||'处理中…';
    try{await job();}
    catch(e){
      message.textContent=e.message;
      message.scrollIntoView({block:'center'});
    } finally{
      button.textContent=prev;
      modalBusy=false;
      $('#close-dialog').disabled=area.disabled=button.disabled=false;
    }
  };
}

async function openScenarios(initialKind='text',existingDrafts){
  const drafts=existingDrafts??await api('/api/scenarios');
  modal('AI 构建题集',`<form class="sc-work sc-start" id="sc-start"><fieldset>
    ${drafts.length?`<div class="sc-library">
      <label for="sc-drafts">继续草稿</label>
      <select id="sc-drafts">${drafts.map(d=>`<option value="${esc(d.id)}">${esc(d.title)} · ${scenarioTypes[d.kind].name} · ${d.task_count} 题 · ${esc(date(d.updated_at))}</option>`).join('')}</select>
      <button type="button" id="sc-resume" class="btn small">打开</button>
    </div>`:''}
    <div class="sc-line"><h3>定义评测场景</h3><button type="button" class="text-btn" id="sc-import">导入场景包</button><button class="text-btn" id="sc-example" type="button">填入示例</button></div>
    <div class="sc-types">${Object.entries(scenarioTypes).map(([key,t])=>`<label class="sc-type">
      <input type="radio" name="kind" value="${key}" ${key===initialKind?'checked':''}>
      <span>${icon(t.icon)}<strong>${t.name}</strong></span><small>${t.note}</small>
    </label>`).join('')}</div>
    <div class="draft-hint" id="sc-recovery" hidden><span role="status"></span><button type="button" class="text-btn" id="sc-forget">清空暂存</button></div>
    ${scenarioFields({})}
    <div id="sc-table" hidden>
      <label class="sc-checkbox"><input id="sc-synthetic" type="checkbox">没有现成表格，让 AI 合成虚构数据</label>
      <div id="sc-upload"><input id="sc-file" type="file" hidden accept=".csv,.xlsx">
      <button type="button" id="sc-drop"><strong>拖放表格，或点击选择</strong><small>UTF-8 CSV / XLSX 首张表 · 最大 4 MB、5,000 行、40 列</small></button>
      ${shareRows()}
      <p class="helper">表格保存在当前工作区。默认仅提供列名、类型和行数。请先去掉敏感信息。</p></div>
      <p class="helper" hidden id="sc-synthetic-note">首次出题时一起生成 5–40 行虚构数据。请在场景说明中写明列名和计算口径，并在发布前检查整张表。</p>
    </div>
    <p class="helper">先保存到本地，再选择出题模型或手动编题。创建草稿不会调用 AI。</p>
    <button type="button" class="text-btn" id="sc-demo">试用完整样例 · 无需密钥</button>
  </fieldset><div role="alert" class="inline-error"></div>
  <div class="form-actions"><button type="button" data-action="close" class="btn ghost">取消</button>
    <button type="submit" class="btn primary" id="sc-create">创建草稿</button></div></form>`);
  const form=$('#sc-start'),drop=$('#sc-drop'),input=$('#sc-file'),kind=()=>form.elements.kind.value;
  let file;
  function choose(value){
    file=value;
    drop.querySelector('strong').textContent=file?file.name+' · 点击替换':'拖放表格，或点击选择';
  }
  form.onchange=()=>{
    $('#sc-table').hidden=kind()!=='table';
    $('#sc-title').placeholder='例如  '+scenarioTypes[kind()].title;
    const synth=$('#sc-synthetic').checked;
    $('#sc-synthetic-note').hidden=!synth;
    $('#sc-upload').hidden=synth;
  };
  bindScenarioDraft(form,initialKind);
  form.onchange();
  $('#sc-import').onclick=()=>restoreScenario();
  $('#sc-demo').onclick=scenarioJob($('#sc-demo'),async()=>{
    scenarioEditor(await scenarioApi('example',{kind:kind()}));
  });
  $('#sc-example').onclick=()=>{
    const example=scenarioTypes[kind()];
    const {title,brief,quantity}=scenarioSettings();
    const changed=title&&title!==example.title||brief&&brief!==example.brief||![4,Number($('#sc-count').defaultValue)].includes(quantity);
    if(changed&&!uiConfirm('填入示例将替换当前的题集名称、题数和场景说明。继续吗？'))return;
    $('#sc-title').value=example.title;
    $('#sc-brief').value=example.brief;
    $('#sc-count').value=4;
    if(kind()==='table'&&!file&&!$('#sc-synthetic').checked)choose(new File([scenarioCSV],'门店示例.csv',{type:'text/csv'}));
  };
  if(drafts.length)$('#sc-resume').onclick=scenarioJob($('#sc-resume'),async()=>{
    scenarioEditor(await scenarioApi($('#sc-drafts').value));
  });
  drop.onclick=()=>input.click();
  input.onchange=()=>{if(input.files[0])choose(input.files[0]);};
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('over');};
  drop.ondragleave=()=>drop.classList.remove('over');
  drop.ondrop=e=>{e.preventDefault();drop.ondragleave();if(e.dataTransfer.files[0])choose(e.dataTransfer.files[0]);};
  form.onsubmit=scenarioJob($('#sc-create'),async()=>{
    const payload={kind:kind(),...scenarioSettings()};
    if(kind()==='table'&&$('#sc-synthetic').checked){
      payload.synthesize=true;
      payload.share_examples=false;
    }else if(kind()==='table'){
      if(!file)throw Error('请选择一个 CSV 或 Excel 文件，或点击「填入示例」。');
      if(file.size>4*1024*1024)throw Error('文件超过 4 MB，请缩小范围后重试。');
      payload.file={name:file.name,content:await readFileBase64(file)};
    }
    const draft=await submitLocalOnce(form,'/api/scenarios/create','draft',payload);
    rememberWork('scenario.'+payload.kind,null);
    scenarioEditor(draft);
  });
}

function restoreScenario(onReady=scenarioEditor,back=openScenarios){
  modal('导入场景包',`<form id="sc-restore" class="sc-work">
    <fieldset>
      <label class="field">场景包<input type="file" required id="sc-package" accept=".json">
        <small>选择同事导出的 .scenario.json，将在本地创建可编辑草稿。导入不会调用模型或启动评测。</small></label>
      <p class="helper" id="sc-import-summary"></p>
      <div id="sc-match" hidden><label class="field">原始表格<input type="file" id="sc-original" accept=".xlsx,.csv">
        <small>场景包不含原始业务表格。请提供相同文件，工作台将检查表格内容并重新计算答案。</small></label></div>
    </fieldset>
    <div class="inline-error" role="alert"></div>
    <div class="form-actions"><button type="button" id="sc-back" class="btn ghost">返回</button>
      <button class="btn primary" id="sc-load-package" disabled>导入为新草稿</button></div>
  </form>`);
  const input=$('#sc-package'),load=$('#sc-load-package'),original=$('#sc-original');
  const error=$('#sc-restore [role=alert]'),summary=$('#sc-import-summary');
  let pack;
  $('#sc-back').onclick=scenarioJob($('#sc-back'),back);
  input.onchange=async()=>{
    const file=input.files[0];
    load.disabled=true;
    summary.textContent=error.textContent='';
    $('#sc-match').hidden=true;
    original.value='';
    if(!file)return;
    try{
      if(file.size>4*1024*1024)throw Error();
      const data=JSON.parse(await file.text());
      if(input.files[0]!==file)return;
      if(data.format!=='dab-scenario-v1'||!Array.isArray(data.tasks)||!Object.hasOwn(scenarioTypes,data.kind))throw Error();
      pack=data;
      summary.textContent=pack.title+' · '+scenarioTypes[pack.kind].name+' · '+pack.tasks.length+' 题';
      $('#sc-match').hidden=pack.kind!=='table'||!!pack.synthetic;
      load.disabled=false;
    }catch{error.textContent='请选择 DataForge 导出的场景包（上限 4 MB）。';}
  };
  $('#sc-restore').onsubmit=scenarioJob(load,async()=>{
    const payload={package:pack};
    if(!$('#sc-match').hidden){
      const source=original.files[0];
      if(!source||source.size>4*1024*1024)throw Error('请选择原版表格（上限 4 MB）。');
      payload.file={name:source.name,content:await readFileBase64(source)};
    }
    onReady(await scenarioApi('restore',payload));
  });
}

function scenarioTableInfo(table){
  const head=table.columns.map(col=>`<th>${esc(col.name)}<small>${esc(col.type)}</small></th>`).join('');
  const rows=(table.synthetic?.rows||table.sample).map(row=>`<tr>${row.map(v=>`<td>${esc(v??'空')}</td>`).join('')}</tr>`).join('');
  return `<details class="sc-table-preview"><summary>查看${table.synthetic?'合成数据':'本地表格'} · ${fmt(table.rows)} 行 × ${table.columns.length} 列</summary>
    <div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>
    <p class="helper">表名 records · ${table.synthetic?'以上为全部虚构数据。出题后表格固定。':'仅显示前三行。'}发布时会核对文件指纹。</p></details>`;
}
function scenarioGrant(token){
  return `- id: mcp-dataforge
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: dataforge
    transport: streamable-http
    url: http://127.0.0.1:${location.port}/mcp/scenario
    headers:
      Authorization: 'Bearer ${token}'`;
}
function scenarioBridge(){
  return `<details class="sc-bridge"><summary>连接 DeepSeek Harness</summary>
    <p class="helper">可选。仅授权外部智能体读取本轮出题材料、提交一次草稿。有效期 20 分钟，提交、保存修改或退出登录后失效。</p>
    <div class="sc-line"><button type="button" class="btn small" id="sc-link">生成临时配置</button>
      <button type="button" class="text-btn" id="sc-unlink">撤销授权</button></div>
    <div id="sc-grant" hidden><label class="field">MCP 插件配置<textarea readonly spellcheck="false" id="sc-yaml"></textarea></label>
    <button type="button" class="text-btn" id="sc-copy">复制配置</button>
    <p class="helper">请只放进本机插件配置，不要发给模型或同事。让智能体先调用 get_scenario，再用 propose_questions 提交完整题集。提交失败也需要重新授权。</p></div>
    <button type="button" class="text-btn" id="sc-reload">读取智能体提交的草稿</button>
  </details>`;
}
