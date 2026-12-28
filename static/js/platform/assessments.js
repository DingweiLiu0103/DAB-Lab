function thresholdLabel(point){
  return `正类「${esc(point.positive)}」${point.kind==='probability'?'概率':'决策分数'} ≥ ${esc(point.value)}`;
}
function thresholdDialog(job){
  const {thresholds,classes,ranking}=job.validation;
  const locked=state.training.threshold;
  const describe=p=>`验证集精确率 ${pct(p.precision)} · 召回率 ${pct(p.recall)} · F1 ${pct(p.f1)}`;
  const positive=classes[1],kind=ranking.kind;
  modal('分类阈值',`<div class="studio studio-form">
    <b>${esc(job.config.name)}</b>
    ${locked?`<p>已锁定 · ${thresholdLabel(locked)}</p><p>${describe(locked)}</p>`:
      `<label class="field">正类「${esc(positive)}」的${kind==='probability'?'概率':'决策分数'}下限
      <select id="threshold-choice">${thresholds.map((p,i)=>`<option value="${i}" ${p.value===(kind==='probability'?0.5:0)?'selected':''}>${p.value} · F1 ${pct(p.f1)}</option>`).join('')}</select></label>
      <p id="threshold-preview" role="status"></p>`}
    <p>锁定后，此账号对该模型的后续独立测试都会同时显示原始和阈值成绩。锁定后无法修改，历史成绩保持不变。</p>
    <div class="inline-error" role="alert"></div>
    <div class="form-actions"><button class="btn" data-action="close">关闭</button>
    ${locked?'':'<button class="btn primary" id="lock-threshold">锁定阈值</button>'}</div></div>`);
  if(locked)return;
  const select=$('#threshold-choice'),button=$('#lock-threshold');
  select.onchange=()=>$('#threshold-preview').textContent=describe(thresholds[select.value]);
  select.onchange();
  button.onclick=async()=>{
    select.disabled=button.disabled=true;
    try{
      const point=await api('/api/training/threshold',{id:job.id,index:Number(select.value)});
      if(button.isConnected&&$('#dialog').open){
        state.training.threshold=point;
        closeModal();
        toast('已锁定分类阈值');
      }
      await refresh();
    }catch(error){
      if(button.isConnected)$('#dialog .inline-error').textContent=error.message;
      select.disabled=button.disabled=false;
    }
  };
}

function independentSummary(name,report){
  const locked=report.locked;
  return `<p><b>${esc(name)}</b> · ${esc(trainingAlgorithms[report.algorithm].name)} · ${fmt(report.samples)} 个测试样本</p>
    <small title="${report.data_sha256}">测试数据 ${report.data_sha256.slice(0,12)} · 模型 ${report.model_sha256.slice(0,12)}</small>
    <p>${esc(report.independence?.message||'无法核验逐行重叠')}</p>
    ${encodingSummary(report)}${locked?'<b>原始成绩</b>':''}${modelIndicators(report.metrics,true)}${modelDiagnostic({validation:report},true)}
    ${locked?`<b>锁定阈值 · ${thresholdLabel(locked.threshold)}</b>${modelIndicators(locked.metrics,true)}
      <details><summary>阈值分类表现</summary>${validationScores({...locked,classes:report.classes},true)}</details>`:''}
    ${validationScores(report,true)}`;
}
function bindTestExport(report){
  $('#export-test').onclick=()=>downloadLocalFile('test-'+report.job_id+'.json',new Blob([json(report)],{type:'application/json'}));
}
function temporaryAssessment(job,report,id){
  const save=state.training.worker?.assessment;
  modal('独立测试报告',`<div class="studio" id="test-report">
    ${independentSummary(job.config.name,report)}
    <p>${save?'提交后 10 分钟内可保存。保存内容含逐样本结果和真实标签（如有），管理员可见。':'请更新训练服务以保存报告。'}导出仅含汇总。</p>
    <div id="save-error" class="inline-error" role="alert"></div>
    <div class="form-actions"><button class="btn" data-action="close">关闭</button>
      <button class="btn" id="export-test">导出测试报告</button>
      ${save?'<button class="btn primary" id="save-test">保存到评估中心</button>':''}</div></div>`);
  bindTestExport(report);
  const button=$('#save-test');
  if(button)button.onclick=async()=>{
    button.disabled=true;
    try{
      await api('/api/training/assessments',{id});
      if(!button.isConnected)return;
      button.textContent='已保存 · 查看评估中心';
      button.onclick=()=>assessmentCenter(id);
    }catch(error){
      if(button.isConnected)$('#save-error').textContent=error.message;
    }finally{button.disabled=false;}
  };
}

function assessmentSamples(report,rows){
  const {task,classes}=report,classification=task==='classification',regression=task==='regression';
  const headers=classification?['真实类别','原始预测',...(rows.adjusted?['阈值预测']:[])]:
    regression?['真实值','预测值','残差（真实 − 预测）']:
    [task==='anomaly'?'异常判定':task==='clustering'?'预测簇':'重构均方误差'];
  const cells=i=>{
    if(classification)return [classes[rows.actual[i]],classes[rows.predicted[i]],...(rows.adjusted?[classes[rows.adjusted[i]]]:[])];
    if(regression)return [rows.actual[i],rows.predicted[i],rows.actual[i]-rows.predicted[i]].map(modelNumber);
    if(task==='anomaly')return [rows.predicted[i]===-1?'异常':'正常'];
    if(task==='reduction')return [modelNumber(rows.mse[i])];
    return [rows.predicted[i]===-1?'噪声':rows.predicted[i]];
  };
  const host=$('#assessment-samples');
  host.innerHTML=`<div class="studio-actions"><b>逐样本结果</b>
    <select aria-label="样本筛选" id="sample-filter"><option value="">全部样本</option>
    ${classification?'<option value="predicted">原始错例</option>':''}
    ${rows.adjusted?'<option value="adjusted">阈值错例</option>':''}
    ${regression?'<option value="residual">按残差绝对值降序</option>':''}</select>
    <span role="status"></span><button class="btn small" id="sample-prev">上一页</button>
    <button class="btn small" id="sample-next">下一页</button></div>
    <div class="table-wrap"><table aria-label="逐样本结果"><thead><tr><th>样本序号</th>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody></tbody></table></div>`;
  let offset=0,indices=[];
  const size=20,prev=$('#sample-prev'),next=$('#sample-next'),filter=$('#sample-filter');
  function renderRows(){
    const visible=indices.slice(offset,offset+size);
    host.querySelector('tbody').innerHTML=visible.map(i=>`<tr><th>${i+1}</th>${cells(i).map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('');
    host.querySelector('[role=status]').textContent=visible.length?`${offset+1}–${offset+visible.length} / ${indices.length}`:'没有错例';
    prev.disabled=!offset;
    next.disabled=offset+size>=indices.length;
  }
  filter.onchange=()=>{
    offset=0;
    indices=Array.from({length:report.samples},(_,i)=>i);
    if(filter.value==='residual'){
      const magnitude=i=>Math.abs(rows.actual[i]-rows.predicted[i]);
      indices.sort((a,b)=>magnitude(b)-magnitude(a));
    }else if(filter.value)indices=indices.filter(i=>rows.actual[i]!==rows[filter.value][i]);
    renderRows();
  };
  prev.onclick=()=>{offset-=size;renderRows();};
  next.onclick=()=>{offset+=size;renderRows();};
  filter.onchange();
}

async function assessmentCenter(selected=''){
  modal('模型评估中心','<div class="studio" id="assessment-center">正在读取已保存报告…</div>');
  const host=$('#assessment-center');
  const current=()=>host.isConnected&&$('#dialog').open;
  let reports;
  try{({reports}=await api('/api/training/assessments'));}
  catch(error){host.textContent=error.message;return;}
  if(!current())return;
  if(!reports.length){
    host.textContent='暂无报告。在模型的验证报告中运行独立测试，再选择「保存到评估中心」。';
    return;
  }
  const groups=new Map();
  for(const r of reports){
    const key=[r.task,r.data_sha256,r.target_sha256,r.samples].join('/');
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key).push(r);
  }
  const sets=[...groups.values()];
  host.innerHTML=`<label class="field">测试集版本 · 仅比较任务、文件和真实目标一致的报告
    <select id="assessment-version">${sets.map(([r,...others],i)=>`<option value="${i}">${trainingTasks[r.task]} · ${r.data_sha256.slice(0,12)} · ${r.samples} 个样本 · ${others.length+1} 份报告 · ${esc(r.name)}</option>`).join('')}</select></label>
    <div id="assessment-table"></div><div role="alert" class="inline-error"></div>`;
  const select=$('#assessment-version');
  select.value=String(Math.max(0,sets.findIndex(group=>group.some(r=>r.id===selected))));
  select.onchange=()=>{
    const group=sets[select.value];
    const keys=[...new Set(group.flatMap(r=>Object.keys(r.metrics)))];
    const cells=metrics=>keys.map(k=>`<td>${formatModelMetric(k,metrics[k])}</td>`).join('');
    $('#assessment-table').innerHTML=`<div class="table-wrap"><table class="validation-table" aria-label="独立测试比较">
      <thead><tr><th>模型与测试时间</th><th>预测规则</th>${keys.map(k=>`<th>${k==='accuracy'?'测试准确率':modelMetrics[k]}</th>`).join('')}</tr></thead>
      <tbody>${group.map((r,i)=>`<tr><td rowspan="${r.locked?2:1}"><b>${esc(r.name)}</b>
        <small>${esc(trainingAlgorithms[r.algorithm].name)} · ${r.model_sha256.slice(0,10)} · ${date(r.created*1000)} · ${esc(r.owner||'管理员')}</small>
        ${r.overlap?'<small class="studio-danger">存在重复输入</small>':''}
        <button class="text-btn" data-open="${i}">查看明细</button>
        <button class="text-btn studio-danger" data-remove="${i}">删除</button></td><td>原始</td>${cells(r.metrics)}</tr>
        ${r.locked?`<tr><td>${thresholdLabel(r.locked.threshold)}</td>${cells(r.locked.metrics)}</tr>`:''}`).join('')}</tbody></table></div>`;
  };
  select.onchange();
  host.onclick=async event=>{
    const button=event.target.closest('button');
    if(!button)return;
    const {open,remove}=button.dataset;
    const r=sets[select.value][open??remove];
    if(remove!==undefined&&!uiConfirm('永久删除「'+r.name+'」的这份测试报告和逐样本结果？'))return;
    if(select.disabled)return;
    button.disabled=select.disabled=true;
    try{
      if(remove!==undefined){
        await api('/api/training/remove-assessment',{id:r.id});
        if(current())await assessmentCenter();
        return;
      }
      const {report,rows}=await api('/api/training/assessments/'+r.id);
      if(!current())return;
      modal('独立测试明细',`<div class="studio" id="test-report">
        <div class="studio-actions"><button class="btn" id="back-assessments">返回比较</button>
        <button class="btn" id="export-test">导出测试报告</button></div>
        <section id="assessment-samples"></section>${independentSummary(r.name,report)}</div>`);
      $('#back-assessments').onclick=()=>assessmentCenter(r.id);
      bindTestExport(report);
      assessmentSamples(report,rows);
    }catch(error){host.querySelector('[role=alert]').textContent=error.message;}
    finally{button.disabled=select.disabled=false;}
  };
}
