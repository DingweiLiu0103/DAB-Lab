const scenarioAnswers={
  exact:['文本一致','例如  退款'],numeric:['数值容差','例如  12.5'],
  set:['无序集合','例如  北京、上海，每行一项'],json:['JSON 对象','例如  {"部门":"财务","金额":35}']
};
function scenarioAnswer(value,validator){
  if(validator==='set'&&Array.isArray(value))return value.join('\n');
  if(validator==='json'&&typeof value==='object')return json(value);
  return value??'';
}
function scenarioCard(t,table,index=null){
  const validator=t.validator||'exact';
  return `<article class="sc-card">
    <div class="sc-line"><strong class="sc-index">${index===null?'':'第 '+(index+1)+' 题'}</strong>
      ${index===null?'<button type="button" class="text-btn sc-remove">移除</button>':''}</div>
    <label class="field">题目<textarea class="sc-question" rows="2" maxlength="2000" placeholder="给被测模型的完整题目">${esc(t.question)}</textarea></label>
    ${table?`<label class="field">参考 SQL<textarea class="sc-sql" maxlength="4000" spellcheck="false" placeholder="SELECT COUNT(*) FROM records">${esc(t.sql)}</textarea></label>
        <div class="sc-answer-result">本地答案 <output>${esc(t.expected??'等待校验')}</output></div>`:
      `<div class="sc-score">
        <label class="field">评分方式<select class="sc-validator">${Object.entries(scenarioAnswers).map(([k,v])=>`<option value="${k}" ${k===validator?'selected':''}>${v[0]}</option>`).join('')}</select></label>
        <label class="field">标准答案<textarea class="sc-expected" rows="1" maxlength="4096" placeholder="${esc(scenarioAnswers[validator][1])}">${esc(scenarioAnswer(t.expected,validator))}</textarea></label>
      </div>`}
    <label class="field">能力标签<input class="sc-tags" placeholder="选填，用逗号分隔，最多 5 个" value="${esc((t.tags||[]).join('，'))}"></label>
  </article>`;
}
function readScenarioCards(table){
  return $$('.sc-card').map((el,index)=>{
    const answer=el.querySelector('.sc-expected')?.value.trim();
    const validator=el.querySelector('.sc-validator')?.value;
    const task={question:el.querySelector('.sc-question').value.trim(),
      tags:el.querySelector('.sc-tags').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean)};
    if(table)return {...task,sql:el.querySelector('.sc-sql').value.trim()};
    let expected=answer;
    if(validator==='set')expected=answer.split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
    if(validator==='json'){
      try{expected=JSON.parse(answer);}catch{throw Error('第 '+(index+1)+' 题 · 请填写有效的 JSON 对象。');}
    }
    return {...task,validator,expected};
  });
}
function scenarioTurns(turns){
  return turns.map(t=>{
    const u=t.usage, known=u?.prompt_tokens!=null&&u?.completion_tokens!=null;
    const usage=u?` · ${u.calls} 次调用 · ${known?fmt(u.prompt_tokens+u.completion_tokens)+' Token':'用量未知'}`:'';
    return `<div class="sc-turn">
      ${t.instruction?`<p>${esc(t.instruction)}</p>`:''}
      <small>${esc(t.author.model)}${usage}</small>
      <div>${esc(t.message)}</div></div>`;
  }).join('');
}

function scenarioEditor(doc,preferred='',undo=null){
  const job=scenarioJobs.get(doc.id);
  if(job&&!job.result&&!job.error)return showGeneration(job);
  if(job?.result&&job.result.version>=doc.version){
    doc=job.result;
    if(doc.turns.at(-1)?.kind==='tasks'&&job.doc.tasks.length)undo=job.doc.tasks;
  }
  const models=state.models.filter(m=>m.has_key);
  const table=doc.kind==='table',last=doc.turns.at(-1);
  const pending=table&&!doc.table;
  const model=preferred||last?.author?.id||models[0]?.id;
  const status=doc.published?'已发布过 · 修改后可发布新版本':doc.imported?'由场景包导入 · 请复核题目和评分规则':'草稿仅保存在当前工作区';
  modal('AI 构建题集',`<div id="sc-editor" class="sc-work">
    <fieldset><div class="sc-header"><div>
      <h3>${esc(doc.title)}</h3><small>${scenarioTypes[doc.kind].name} · ${status}</small></div>
      <div class="sc-links"><button type="button" id="sc-assistant" class="text-btn">交给评测助手</button>
        <button type="button" id="sc-export" class="text-btn">导出场景包</button>
        <button type="button" id="sc-library" class="text-btn">全部草稿</button></div></div>
    <div class="sc-jumps"><button class="text-btn" type="button" id="sc-jump-review">前往核对题目</button></div>
    <div class="sc-columns"><div class="sc-author" role="region" aria-label="出题和对话" tabindex="0">
      <details class="sc-info"><summary>场景说明 · 本轮 ${doc.quantity} 题</summary>
        ${scenarioFields(doc)}</details>
      ${pending?'<div class="sc-tip">等待生成虚构数据。首次出题后可在此核对完整表格。</div>':table?scenarioTableInfo(doc.table)+shareRows(doc.share_examples):''}
      <div class="sc-line"><h3>出题智能体</h3>
      <button type="button" id="sc-preview" class="text-btn">预览发送内容</button></div>
      ${models.length?`<select id="sc-model" aria-label="出题模型">${models.map(m=>`<option value="${esc(m.id)}" ${m.id===model?'selected':''}>${esc(modelLabel(m))} · ${esc(m.model)}</option>`).join('')}</select>
      <div class="helper sc-endpoint" id="sc-endpoint"></div>`:
      `<div class="sc-tip" id="sc-model-setup"><button type="button" class="text-btn" id="sc-connect">配置出题模型</button> · 保存后回到此处，也可手动加题。</div>`}
      <div class="helper" id="sc-sharing"></div>
      <pre class="sample-code" id="sc-payload" tabindex="0" hidden></pre>
      ${doc.turns.length>1?`<details class="sc-history"><summary>之前的对话 · ${doc.turns.length-1}</summary>${scenarioTurns(doc.turns.slice(0,-1))}</details>`:''}
      ${last?scenarioTurns([last]):''}
      <label class="field">${last?.kind==='clarify'?'回复智能体':'补充要求（可选）'}
        <textarea id="sc-instruction" maxlength="2000" placeholder="${last?'例如  保留前两题，其余题增加边界情况':'例如  覆盖不同难度，每题标明考查能力'}"></textarea>
      </label>
      <label class="sc-checkbox" id="sc-append-label"><input id="sc-append" type="checkbox" ${doc.append?'checked':''}>保留现有题目，只追加新题（共限 100 题）</label>
      <label class="sc-checkbox"><input id="sc-repair" type="checkbox">校验未通过时允许再调用一次修正</label>
      <button class="btn primary" id="sc-generate" type="button" aria-describedby="sc-cost" data-busy="正在生成并校验…" ${models.length?'':'disabled'}>${pending?'生成表格和题目':doc.tasks.length?'更新题集':'生成题目'}</button>
      <p class="helper" id="sc-cost">本轮最多 1 次调用，每次输出上限 8,192 Token，按所选接口计费。</p>
      ${scenarioBridge()}
    </div><div class="sc-review" role="region" aria-label="核对题目和答案" tabindex="0">
      <div class="sc-line"><h3 id="sc-size">核对题目</h3><button class="text-btn" type="button" id="sc-jump-author">返回出题</button><button id="sc-add" class="text-btn" type="button">＋ 手动加题</button></div>
      <div class="helper">${pending?'AI 将依据场景合成一张表，答案由工作台执行 SQL 算出。':table?'修改 SQL 后请重新校验。逐题确认查询口径和本地答案。':'逐题确认信息完整、答案唯一。集合每行填一项，JSON 按字段和类型匹配。'}</div>
      <div id="answer-check"></div>
      <div id="sc-empty"><b>还没有题目</b><p>${pending?'填写场景后点击「生成表格和题目」，':'用智能体出题或手动添加，'}<br>在这里核对答案和评分方式。</p></div>
      <div id="sc-cards">${doc.tasks.map(t=>scenarioCard(t,table)).join('')}</div>
      ${undo?'<button type="button" id="sc-undo" class="text-btn">恢复上轮题目</button>':''}
      <div class="sc-bottom"><button id="sc-more" type="button" class="text-btn">＋ 继续加题</button></div>
    </div></div>
    </fieldset>
    <div role="alert" class="inline-error"></div>
    <div class="form-actions">
      <div class="sc-approval"><span id="sc-status" role="status"></span>
        <label class="sc-checkbox"><input type="checkbox" id="sc-reviewed">已核对${doc.table?.synthetic?'数据、':'全部'}题目和答案</label></div>
      <button id="sc-save" type="button" class="btn">校验并保存</button>
      <button id="sc-publish" type="button" aria-describedby="sc-status" class="btn primary" disabled>发布并选模型</button>
    </div></div>`);
  const pane=$('#sc-editor'), cards=$('#sc-cards'), verify=$('#sc-reviewed'), publish=$('#sc-publish');
  const current=()=>$('#sc-model')?.value;
  const on=(selector,fn)=>{const button=$(selector);button.onclick=scenarioJob(button,fn);};
  const report=note=>$('#sc-status').textContent=note;
  let dirty=false;
  function rendered(){
    const rows=$$('.sc-card'),n=rows.length;
    rows.forEach((node,i)=>{
      node.querySelector('.sc-index').textContent='第 '+(i+1)+' 题';
      node.querySelector('.sc-remove').setAttribute('aria-label','移除第 '+(i+1)+' 题');
    });
    $('#sc-size').textContent='核对题目 · '+n+' 题';
    pane.dataset.dirty=String(dirty);
    $('#sc-export').hidden=!n;
    $('#sc-add').hidden=pending;
    $('#sc-add').disabled=n>=100;
    $('#sc-more').hidden=!n||n>=100;
    $('#sc-append-label').hidden=!n;
    if(n>20)$('#sc-append').checked=true;
    $('#sc-append').disabled=n>20;
    const ref=!n?'':$('#sc-append').checked?'、旧题摘要和标签':table?'、当前题目与参考 SQL':'、当前题目与答案';
    $('#sc-sharing').textContent='发送场景、补充要求和最近对话'+ref+(doc.table?'，以及列名、类型和行数':'')+'。请先核对敏感信息。';
    if(!pending&&$('#sc-generate').textContent!==$('#sc-generate').dataset.busy)$('#sc-generate').textContent=!n?'生成题目':$('#sc-append').checked?'追加题目':'更新题集';
    $('#sc-empty').hidden=n>0;
    if(dirty)$('#answer-check').replaceChildren();
    verify.disabled=dirty||!n||!!$('#answer-check :is(select:disabled,input:not(:checked))');
    publish.disabled=!verify.checked||verify.disabled;
    publish.title=dirty?'请先校验并保存修改':!n?'请先生成或手动添加题目':!verify.checked?'请核对题目和答案后勾选确认':'';
    $('#sc-generate').title=models.length?'':'请先配置出题模型，也可以手动加题';
    report(dirty?'有修改，请先校验并保存':n?'已保存 '+n+' 题 · '+(verify.checked?'已核对':'请人工核对'):'草稿已保存 · 请先出题');
  }
  function changed(){
    dirty=true;
    verify.checked=false;
    $('#sc-payload').hidden=true;
    $('#sc-grant').hidden=true;
    rendered();
  }
  function endpoint(){
    const m=models.find(m=>m.id===current());
    if(m)$('#sc-endpoint').textContent=m.base_url+(/^http:\/\//i.test(m.base_url)?' · HTTP 明文传输':'');
  }
  if($('#sc-connect'))$('#sc-connect').onclick=()=>configureInPlace(saved=>{
    models.push(saved);
    $('#sc-model-setup').outerHTML=`<select id="sc-model" aria-label="出题模型"><option value="${esc(saved.id)}">${esc(modelLabel(saved))} · ${esc(saved.model)}</option></select>
      <div class="helper sc-endpoint" id="sc-endpoint"></div>`;
    $('#sc-generate').disabled=false;
    endpoint();
    report('连接已保存，可按需生成题目');
  },state.models.find(m=>!m.has_key)?.id);
  $('#sc-model')?.addEventListener('change',endpoint);
  endpoint();
  if(doc.table?.synthetic) $('.sc-table-preview').open=true;
  bindVerification(doc,verify,rendered);
  verify.onchange=rendered;
  pane.oninput=event=>{
    const target=event.target;
    if(target.closest('.sc-card,.sc-info')||target.id==='sc-share'||target.id==='sc-append'){
      if(target.classList.contains('sc-sql'))target.closest('article').querySelector('output').textContent='等待校验';
      changed();
    }
    if(target.id==='sc-instruction')$('#sc-payload').hidden=true;
    if(target.classList.contains('sc-validator')){
      target.closest('article').querySelector('.sc-expected').placeholder=scenarioAnswers[target.value][1];
    }
  };
  $('#sc-repair').onchange=event=>{
    $('#sc-cost').textContent='本轮最多 '+(event.target.checked?2:1)+' 次调用，每次输出上限 8,192 Token，按所选接口计费。';
  };
  $('#sc-more').onclick=$('#sc-add').onclick=()=>{
    if($$('.sc-card').length>=100)return;
    cards.insertAdjacentHTML('beforeend',scenarioCard({},table));
    changed();
    cards.lastElementChild.querySelector('.sc-question').focus();
  };
  cards.onclick=event=>{
    const remove=event.target.closest('.sc-remove');
    if(remove){remove.closest('article').remove();changed();}
  };
  if(undo)$('#sc-undo').onclick=()=>{
    cards.innerHTML=undo.map(t=>scenarioCard(t,table)).join('');
    $('#sc-undo').remove();
    changed();
  };
  function savedOnly(){
    if(dirty)throw Error('请先校验并保存当前修改。');
  }
  async function save(){
    if(!dirty)return;
    doc=await scenarioApi('edit',{...scenarioKey(doc),...scenarioSettings(),tasks:readScenarioCards(table)});
    dirty=false;
    verify.checked=false;
    if(table)$$('.sc-card output').forEach((el,i)=>el.textContent=doc.tasks[i].expected);
    bindVerification(doc,verify,rendered);
    $('.sc-header h3').textContent=doc.title;
    $('.sc-info summary').textContent='场景说明 · 本轮 '+doc.quantity+' 题';
    rendered();
  }
  on('#sc-save',async()=>{
    await save();
    report('已通过校验并保存 · '+doc.tasks.length+' 题');
  });
  on('#sc-library',async()=>{savedOnly();await openScenarios();});
  on('#sc-assistant',async()=>{
    savedOnly();
    if(!assistantSelect(doc,true))return;
    $('#dialog').close();
    toast('草稿已选中，发送消息后助手可查看并修改这份草稿。');
  });
  on('#sc-export',async()=>{
    savedOnly();
    const detail=doc.table?(doc.table.synthetic?'包括合成表格与参考 SQL。':'包括参考 SQL 和表格指纹，原始表格需另行提供。'):'包括文本题的标准答案。';
    if(!uiConfirm('场景包包含题目和标签。'+detail+'请检查题目中是否有敏感信息。确认导出吗？'))return;
    const pack=await scenarioApi('package',scenarioKey(doc));
    downloadLocalFile('DAB-'+doc.id+'.scenario.json',new Blob([JSON.stringify(pack)],{type:'application/json'}));
  });
  on('#sc-preview',async()=>{
    const preview=$('#sc-payload');
    if(!preview.hidden){preview.hidden=true;return;}
    await save();
    preview.textContent=json(await scenarioApi('preview',{...scenarioKey(doc),instruction:$('#sc-instruction').value}));
    preview.hidden=false;
  });
  on('#sc-generate',async()=>{
    await save();
    generateQuestions(doc,{...scenarioKey(doc),model_id:current(),
      instruction:$('#sc-instruction').value,repair:$('#sc-repair').checked});
  });
  on('#sc-publish',async()=>{
    savedOnly();
    const result=await scenarioApi('publish',{...scenarioKey(doc),reviewed:verify.checked});
    doc=result.draft;
    const ds=result.dataset;
    state.datasets=[ds,...state.datasets.filter(d=>d.id!==ds.id)];
    if(route.page==='datasets'){
      Object.assign(datasetView,initialDatasetView,{source:localCategory(ds)});
      render(true);
    }
    newExperiment(null,[],ds.id);
    $('#run-feedback').textContent='已发布 '+ds.task_count+' 题。请选择待测模型，确认后开始运行。';
  });
  on('#sc-link',async()=>{
    if($('#sc-instruction').value.trim())throw Error('外部智能体只读取已保存的材料，请将补充要求放入场景说明后清空输入框。');
    await save();
    const {token}=await scenarioApi('link',scenarioKey(doc));
    $('#sc-yaml').value=scenarioGrant(token);
    $('#sc-grant').hidden=false;
  });
  on('#sc-copy',async()=>{
    await navigator.clipboard.writeText($('#sc-yaml').value);
    report('已复制临时配置，请妥善保管');
  });
  on('#sc-unlink',async()=>{
    await scenarioApi('unlink',scenarioKey(doc));
    $('#sc-yaml').value='';
    $('#sc-grant').hidden=true;
    report('已撤销外部智能体授权');
  });
  on('#sc-reload',async()=>{
    savedOnly();
    const next=await scenarioApi(doc.id);
    if(next.version===doc.version){report('暂未收到新题目');return;}
    scenarioEditor(next,current(),doc.tasks.length?doc.tasks:null);
  });
  rendered();
  function jump(el){
    if(!pane.isConnected)return;
    if(el.hasAttribute('tabindex'))el.focus({preventScroll:true});
    el.scrollIntoView({block:'start',behavior:'instant'});
  }
  $('#sc-jump-review').onclick=()=>jump($('.sc-review'));
  $('#sc-jump-author').onclick=()=>jump($('.sc-author'));
  if(job)resumeGeneration(job,doc);
  if(!job?.error&&matchMedia('(max-width:820px)').matches){
    if(last?.kind==='clarify')requestAnimationFrame(()=>jump([...pane.querySelectorAll('.sc-author>.sc-turn')].at(-1)||pane.querySelector('.sc-author')));
    else if(doc.tasks.length)requestAnimationFrame(()=>jump(pane.querySelector('.sc-review')));
  }
}
