function trainingBadge(job){
  if(job.status==='done')return badge('completed');
  if(job.status==='running')return '<span class="badge running">训练中</span>';
  return badge(job.status);
}
function trainingSource(job){
  const config=job.config;
  if(config.source==='dataset')return config.dataset_name;
  if(config.source==='sample')return trainingSamples[trainingAlgorithms[config.algorithm].sample].name;
  return '临时上传';
}
function jobButtons(job){
  const resume=job.checkpoint&&state.training.worker?.epoch_control&&(!job.owner||!state.admin)?
    action(projectLabel('从断点续训','Resume checkpoint'),'studio-continue-job',job.id):'';
  return `${resume}${job.status==='done'?`<a class="btn primary" download href="/api/training/${job.id}/model">${icon('download')} 下载模型</a>`:''}
    ${liveStatus(job.status)?action('取消训练','studio-cancel',job.id):
      (job.config.automl&&job.status!=='done'?'':studioLink('training?from='+job.id,job.config.automl?'复用最佳配置':'复用配置','replay','btn'))+action('删除记录','studio-delete',job.id,'text-btn studio-danger')}`;
}
function jobRow(job,registry=false,base=''){
  const device=job.config.automl&&!job.config.best_trial?(job.config.automl.neural_device==='cuda'?'CPU / GPU':'CPU'):job.config.device.toUpperCase();
  const classic=trainingAlgorithms[job.config.algorithm].engine!=='torch';
  const value=job.status==='done'?modelScore(job):job.status==='queued'?`排队第 ${job.position} 位`:
    jobProgress(job);
  return `<div class="studio-item job-row">
    <span class="studio-symbol">${icon(registry?'model':'training')}</span>
    <div><a class="studio-title" href="#jobs/${job.id}">${esc(job.config.name)}</a>
      <small>${algorithmName(job)} · ${esc(trainingSource(job))} · ${esc(device)}
        ${job.owner?' · '+esc(job.owner):''} · ${date(job.created*1000)}</small></div>
    <div class="job-score"><b>${value}</b>${registry?`<small>${trainingSize(job.size)} · .${classic?'zip':'pt'}</small>`:
    jobProgressBar(job)}</div>
    ${registry?`${comparisonLink(base,job.id)}${studioLink('validation/'+job.id,'验证报告','report','btn small')}
      <a href="/api/training/${job.id}/model" class="btn small" download>${icon('download')} 下载</a>`:
      `${trainingBadge(job)}${studioLink('jobs/'+job.id,'详情','right')}`}
  </div>`;
}
function jobMatches(job){
  return matchesText(job.config.name,algorithmName(job),trainingSource(job),job.owner,job.id,job.config.device);
}
function registryPage(){
  if(route.modelPair)return modelComparisonPage();
  const jobs=state.training.jobs.filter(j=>j.status==='done');
  const baseline=jobs.find(j=>j.id===platformFilters.baseline);
  const filters=taskFilter('搜索模型、算法或数据集');
  const results=jobs.filter(j=>(platformFilters.status==='all'||trainingAlgorithms[j.config.algorithm].task===platformFilters.status)&&jobMatches(j));
  const notice=baseline?`<div class="note">已选基线「${esc(baseline.config.name)}」 · 请选择另一份模型进行比较。
    ${action('取消选择','studio-baseline',baseline.id,'text-btn')}</div>`:'';
  return heading(names.registry,action('模型评估中心','studio-assessments')+trainingLink())+
    `<div class="studio">${trainingAlert()}${filters}${notice}${studioSection('已训练模型 · '+results.length,
      results.map(j=>jobRow(j,true,baseline?.id)).join('')||studioBlank(jobs.length?'没有匹配的模型':'还没有训练完成的模型',
      jobs.length?'请尝试其他算法或关键词。':'提交训练后，可在这里下载模型和查看验证报告。',studioLink('jobs','查看训练任务'),'model'))}</div>`;
}
function jobsPage(){
  if(route.jobId)return jobDetails(false);
  const filters=platformFilter([['all','全部'],['active','进行中'],['done','已完成'],['failed','失败'],['cancelled','已取消']],'搜索任务或算法');
  const status=platformFilters.status;
  const jobs=state.training.jobs.filter(j=>jobMatches(j)&&(status==='all'||(status==='active'?liveStatus(j.status):j.status===status)));
  return heading('训练任务',trainingLink())+`<div class="studio">${trainingAlert()}${filters}
    ${studioSection('任务记录 · '+jobs.length,jobs.map(j=>jobRow(j)).join('')||
      studioBlank(state.training.jobs.length?'没有匹配的任务':'暂无训练任务',
      state.training.jobs.length?'可清空搜索或切换状态。':'从内置样例开始，观察训练损失和验证准确率。',studioLink('training','前往'+names.training),'training'),
      action(icon('replay')+' 刷新','refresh','','text-btn'))}</div>`;
}
function batchResults(job){
  if(!job.config.batch_id)return '';
  const jobs=state.training.jobs.filter(j=>j.config.batch_id===job.config.batch_id)
    .sort((a,b)=>a.config.batch_position-b.config.batch_position);
  const rows=jobs.map(j=>{
    const label=j.config.batch_position?'候选 '+j.config.batch_position:'基线';
    const link=j.id===job.id?'<small>正在查看</small>':job.status==='done'&&j.status==='done'?
      studioLink('registry/compare/'+(j.config.batch_position<job.config.batch_position?j.id+'/'+job.id:job.id+'/'+j.id),'比较结果','right','btn small'):'';
    return `<div class="studio-item job-row">
      <div><a href="#jobs/${j.id}" class="studio-title">${label} · ${esc(algorithmName(j))}</a><small>${esc(j.config.name)}</small></div>
      ${j.status==='done'?'<b>'+modelScore(j)+'</b>':trainingBadge(j)}${link}</div>`;
  });
  return studioSection('同批训练',`<div class="batch-results">${rows.join('')}</div>`);
}
function validationPage(){return jobDetails(true);}
function trainingChart(metrics,key){
  const accuracy=key==='accuracy',label=key==='monitor'?projectText('选轮损失','Selection loss'):modelMetrics[key]||'训练损失';
  const values=metrics.map(m=>m[key]);
  const max=accuracy?1:Math.max(.0001,...values);
  const points=values.map((v,i)=>[62+328*i/Math.max(1,values.length-1),153-136*v/max]);
  const grid=[0,.25,.5,.75,1].map(k=>{
    const y=153-136*k;
    return `<line x1="62" x2="390" y1="${y}" y2="${y}"/><text x="54" y="${y+4}" text-anchor="end">${accuracy?k*100+'%':Number((max*k).toPrecision(3))}</text>`;
  }).join('');
  const [x,y]=points.at(-1);
  return `<div class="train-chart ${key!=='loss'?'accuracy':''}"><span>${label}</span><b>${accuracy?pct(values.at(-1)):Number(values.at(-1).toPrecision(5))}</b>
    <svg viewBox="0 0 410 185" role="img" aria-label="${label}随训练轮数变化">
    ${grid}<polygon points="62,153 ${points.join(' ')} ${x},153"/><polyline points="${points.join(' ')}"/>
    <circle cx="${x}" cy="${y}" r="3.5"/><text x="61" y="177">第 1 轮</text>
    ${values.length>1?`<text x="390" y="177" text-anchor="end">第 ${values.length} 轮</text>`:''}</svg></div>`;
}
function confusionReport(classes,matrix){
  const misses=[];
  matrix.forEach((row,i)=>row.forEach((count,j)=>{if(i!==j&&count)misses.push({i,j,count});}));
  misses.sort((a,b)=>b.count-a.count);
  const top=misses[0];
  const brief=top?`最多误判为「${esc(classes[top.i])}」→「${esc(classes[top.j])}」，共 ${fmt(top.count)} 条。`:'全部样本预测正确。';
  const axis=classes.map(name=>`<th scope="col">${esc(name)}</th>`).join('');
  const cells=matrix.map((row,i)=>`<tr><th scope="row">${esc(classes[i])}</th>${row.map((n,j)=>
    `<td class="${i===j?'cm-correct':n?'cm-miss':''}">${fmt(n)}</td>`).join('')}</tr>`).join('');
  return `<details class="epoch-log confusion-report"><summary>混淆矩阵</summary>
    <p>${brief}行表示真实类别，列表示预测类别。</p>
    <div class="table-wrap" role="region" tabindex="0" aria-label="混淆矩阵">
      <table><thead><tr><th scope="col">真实 / 预测</th>${axis}</tr></thead><tbody>${cells}</tbody></table>
    </div></details>`;
}
function rankingPlot(row,pr){
  const value=pr?row.ap:row.auc;
  const label=pr?'精确率与召回率 · AP':'ROC · AUC',axis=pr?'召回率':'假正率';
  const grid=[0,.25,.5,.75,1].map(n=>{
    const y=153-136*n;
    return `<line x1="52" x2="380" y1="${y}" y2="${y}"/><text x="45" y="${y+4}" text-anchor="end">${n*100}%</text>`;
  }).join('');
  const points=[];
  for(const [fpr,tpr,precision] of row.curve){
    const x=52+328*(pr?tpr:fpr),y=153-136*(pr?precision:tpr);
    if(pr&&points.length)points.push([points.at(-1)[0],y]);
    points.push([x,y]);
  }
  return `<div class="train-chart ranking-plot ${pr?'accuracy':''}"><span>${label}</span><b>${modelNumber(value)}</b>
    <svg viewBox="0 0 410 185" role="img" aria-label="${label}，横轴${axis}，纵轴${pr?'精确率':'真正率'}">
      ${grid}${pr?'':'<line x1="52" y1="153" x2="380" y2="17" stroke-dasharray="4 4"/>'}
      <polyline points="${points.join(' ')}"/>
      <text x="52" y="176">0%</text><text x="216" y="176" text-anchor="middle">${axis}</text>
      <text x="380" y="176" text-anchor="end">100%</text></svg></div>`;
}
function rankingReport(classes,ranking){
  if(!ranking)return '';
  const rows=ranking.classes;
  const focus=classes.findIndex(name=>['正类','positive','1'].includes(name.toLowerCase()));
  const curves=rows.map((r,i)=>r.curve?`<details class="epoch-log" ${i===(focus<0?1:focus)?'open':''}>
    <summary>关注类别「${esc(classes[i])}」</summary><div class="training-pair">${rankingPlot(r,false)}${rankingPlot(r,true)}</div>
    ${r.sampled?'<p>曲线已抽样显示，数值使用全部样本计算。</p>':''}</details>`:'').join('');
  return `<p>平衡准确率是有真实样本的各类召回率的均值。按${ranking.kind==='margin'?'决策分数':'预测概率'}对每一类分别排序，计算 ROC AUC 与平均精度 AP，再取宏平均。缺少正例或负例时不计算该类及对应宏平均。</p>${curves}`;
}
function validationScores(validation,test=false){
  if(!validation?.matrix)return '';
  const {classes,matrix,ranking}=validation;
  const sum=row=>row.reduce((n,x)=>n+x,0);
  const rows=classes.map((name,i)=>{
    const tp=matrix[i][i],actual=sum(matrix[i]),predicted=sum(matrix.map(row=>row[i]));
    const rank=ranking?.classes[i];
    return `<tr><td>${esc(name)}</td><td>${fmt(actual)}</td><td>${fmt(predicted)}</td><td>${fmt(tp)}</td>
      <td>${pct(predicted?tp/predicted:null)}</td><td>${pct(actual?tp/actual:null)}</td><td>${pct(actual+predicted?2*tp/(actual+predicted):null)}</td>
      ${rank?`<td>${modelNumber(rank.auc)}</td><td>${modelNumber(rank.ap)}</td>`:''}</tr>`;
  });
  return studioSection('分类表现',`<div class="table-wrap"><table class="validation-table" aria-label="${test?'各类别测试指标':'各类别验证指标'}">
    <thead><tr><th>类别</th><th>实际样本</th><th>预测样本</th><th>正确预测</th><th>精确率</th><th>召回率</th><th>F1</th>${ranking?'<th>ROC AUC</th><th>AP</th>':''}</tr></thead>
    <tbody>${rows.join('')}</tbody></table></div><p>${test?'测试集与预测都未出现的类别不计入宏平均 F1。':'使用留出验证集统计。'}分母为零的指标显示为「—」。</p>
    ${confusionReport(classes,matrix)}${rankingReport(classes,ranking)}`);
}
function crossValidationReport(cv){
  if(!cv)return '';
  const keys=Object.keys(cv.summary);
  const names=keys.map(key=>`<th>${modelMetrics[key]}</th>`).join('');
  const rows=cv.folds.map((row,i)=>`<tr><th scope="row">第 ${i+1} 折</th><td>${fmt(row.train)} / ${fmt(row.validation)}${row.groups?`<small>${fmt(row.groups.train)} / ${fmt(row.groups.validation)} 组</small>`:''}</td>
    ${keys.map(key=>`<td>${formatModelMetric(key,row.metrics[key])}</td>`).join('')}</tr>`).join('');
  const stat=(field,label)=>`<tr><th scope="row">${label}</th><td>—</td>
    ${keys.map(key=>`<td>${cv.summary[key]?formatModelMetric(key,cv.summary[key][field]):'—'}</td>`).join('')}</tr>`;
  const warnings=cv.folds.map((r,i)=>r.warning||r.overlap?`<p class="note warn">第 ${i+1} 折　${esc(r.warning||'')}${r.overlap?'有 '+fmt(r.overlap)+' 条验证输入也出现在本折训练中。':''}</p>`:'').join('');
  return studioSection('训练集内交叉验证 · '+cv.folds.length+' 折',`
    <div class="table-wrap"><table class="validation-table" aria-label="交叉验证逐折指标">
      <thead><tr><th>折次</th><th>拟合 / 验证</th>${names}</tr></thead><tbody>${rows}</tbody>
      <tfoot>${stat('mean','均值')}${stat('std','标准差')}</tfoot></table></div>
    <p>每折重新拟合预处理和模型。各折等权，标准差描述分数波动。某折无有效指标时该项汇总留空。最终模型的留出验证集未参与交叉验证。</p>
    ${warnings}<small>额外耗时 ${secondsText(cv.seconds)} · 交叉划分 ${esc(cv.split_sha256.slice(0,12))}</small>`);
}
function validationExplanation(validation){
  const t=projectLabel,summary=validation?.explanation;
  const title=t('特征解释','Feature explanations');
  if(!summary)return studioSection(title,'<p>'+t('此报告不支持置换重要性和 SHAP，或训练时未记录解释。','Permutation importance and SHAP are unsupported or were not recorded for this report.')+'</p>');
  const {baseline,samples,repeats,seed,metric,permutation,shap}=summary;
  const classification=metric==='accuracy';
  const terms=new Map(shap?.terms.map(row=>[row.name,row.value]));
  const rows=permutation.map(({name,formula,mean,std})=>{
    const source=formula?'<small>'+esc(formula.op+'('+[formula.left,formula.right].filter(Boolean).join(', ')+')')+'</small>':'';
    return `<tr><th scope="row" translate="no">${esc(name)}${source}</th><td>${modelNumber(mean)}</td><td>${modelNumber(std)}</td>
      ${shap?'<td>'+modelNumber(terms.get(name))+'</td>':''}</tr>`;
  }).join('');
  const local=shap?`<p>${t('验证样本 1 的线性 SHAP','Linear SHAP for validation sample 1')} ·
    ${classification?t('类别分数','Class score')+' '+esc(validation.classes?.[shap.class_index]??shap.class_index):t('回归预测','Regression prediction')}
    · ${t('训练均值基线','Training mean baseline')} ${modelNumber(shap.base)} + Σ SHAP = ${modelNumber(shap.output)}</p>`:
    '<p>'+t('该模型暂不支持单样本 SHAP。','Local SHAP is unavailable for this model.')+'</p>';
  return studioSection(title,`<p>${t('置换重要性','Permutation importance')} · ${samples} ${t('条验证样本','validation rows')} ·
    ${t('基准','Baseline')} ${esc(metric)} ${modelNumber(baseline)} · ${t('重复','Repeats')} ${repeats} · ${t('种子','Seed')} ${seed}</p>
    <p>${classification?t('按打乱后的准确率降幅排序，数值 0.01 表示下降 1 个百分点。','Ranked by accuracy loss after shuffling. A drop of 0.01 is one percentage point.'):
      t('按打乱后的平均绝对误差增幅排序。','Ranked by increase in mean absolute error after shuffling.')}</p>
    ${local}<div class="table-wrap"><table class="validation-table" data-explanation><thead><tr>
    <th>${t('特征与公式','Feature and formula')}</th><th>${t('平均影响','Mean impact')}</th><th>${t('标准差','Std. dev.')}</th>
    ${shap?'<th>SHAP</th>':''}</tr></thead><tbody>${rows}</tbody></table></div>`);
}
function jobDetails(validation){
  const job=state.training.jobs.find(j=>j.id===route.jobId);
  const back=validation?'registry':'jobs';
  if(!job)return heading(names[route.page])+studioBlank('找不到该任务','记录可能已删除或当前账号没有权限。',studioLink(back,'返回列表'));
  const {config,metrics,status,id}=job;
  const last=metrics.at(-1),done=status==='done',spec=trainingAlgorithms[config.algorithm];
  const key=config.automl?.metric||primaryMetrics[spec.task];
  const iterative=spec.engine==='torch';
  const engine=config.automl&&!done?[['候选算法',config.automl.algorithms.map(id=>trainingAlgorithms[id].name).join('、')]]:
    [['训练框架',trainingEngines[spec.engine]],['计算设备',config.device.toUpperCase()]];
  const meta=[['算法',algorithmName(job)],...engine,['训练数据',trainingSource(job)],
    ['任务',trainingTasks[spec.task]],['提交时间',date(job.created*1000)],['运行耗时',job.started?secondsText((job.finished||Date.now()/1000)-job.started):'—']];
  meta.push([projectLabel('Python 环境','Python environment'),trainingEnvironment(config.environment)]);
  if(config.resources)meta.push(['资源配额',allocationSummary(config.resources)]);
  if(config.workbench)meta.push(['特征处理',wbTrainingInfo(config.workbench)],['处理版本',config.workbench.version]);
  else if(config.preprocessing==='mixed')meta.push(['特征处理','训练中位数填补与类别独热编码']);
  if(config.split?.folds)meta.push(['训练集内交叉验证',config.split.folds+' 折']);
  if(iterative)meta.push(['学习率',config.lr],['训练轮数',config.epochs]);
  for(const [k,v] of Object.entries(config.params||{})){
    const field=trainingFields[k];
    if(field)meta.push([field.label,field.options?.[v]??v]);
  }
  if(done&&config.device==='cuda'&&job.validation?.gpu_uuid){
    meta.push([projectLabel('训练设备 UUID','Training GPU UUID'),job.validation.gpu_uuid]);
  }
  if(job.validation?.fit_seconds!=null)meta.push(['训练与验证耗时',secondsText(job.validation.fit_seconds)]);
  if(job.owner)meta.push(['提交人',job.owner]);
  if(config.sha256)meta.push(['文件 SHA-256',config.sha256]);
  const info=studioSection('任务配置',`<dl class="job-facts">${meta.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`);
  const label=validation?'模型验证报告':'训练进度';
  const detailLink=validation?studioLink('jobs/'+id,'训练详情','right'):done?studioLink('validation/'+id,'验证报告','right'):'';
  const notes=job.message||(status==='queued'?`当前排队第 ${job.position} 位`:iterative?'完成首轮后显示指标，离开页面不会中断训练。':'正在拟合模型，结束后将显示验证结果。');
  const chosen=job.validation?.control;
  const selection=chosen?`<p>${projectLabel('选轮样本','Selection rows')} ${chosen.monitor_rows} · ${projectLabel('最佳轮','Best epoch')} ${chosen.best_epoch} / ${chosen.epochs}
    · ${projectLabel('最低损失','Best loss')} ${modelNumber(chosen.best_loss)} ·
    ${chosen.stopped?projectLabel('已早停','Stopped early'):projectLabel('已完成全部轮次','All epochs completed')}</p>`:'';
  const detail=`<div class="job-progress">${trainingBadge(job)}
    ${jobProgressBar(job)}
    <b>${jobProgress(job)}</b></div>
    <p class="${status==='failed'?'studio-danger':''}" role="status">${esc(notes)}</p>
    ${selection}
    ${config.retry_from?'<p>'+projectLabel('复训来源','Retried from')+' '+esc(config.retry_from)+'</p>':''}
    ${config.resume_from?'<p>'+projectLabel('续训来源','Resumed from')+' '+esc(config.resume_from)+'</p>':''}
    ${last?modelIndicators(last)+modelDiagnostic(job):''}
    ${last&&iterative?`<div class="training-pair">${trainingChart(metrics,'loss')}${config.control?trainingChart(metrics,'monitor'):config.automl?'<p>最终留出集只在最后一轮评估。</p>':trainingChart(metrics,key)}</div>
      <details class="epoch-log" data-preserve="epochs-${id}"><summary>逐轮指标</summary>
        <div class="table-wrap"><table aria-label="逐轮指标"><thead><tr><th>轮数</th><th>训练损失</th>${config.control?'<th>'+projectLabel('学习率','Learning rate')+'</th><th>'+projectLabel('选轮损失','Selection loss')+'</th>':'<th>'+modelMetrics[key]+'</th>'}</tr></thead>
        <tbody>${metrics.map(m=>`<tr><td>${m.epoch}</td><td>${m.loss.toPrecision(5)}</td>${config.control?'<td>'+modelNumber(m.lr)+'</td><td>'+modelNumber(m.monitor)+'</td>':'<td>'+formatModelMetric(key,m[key])+'</td>'}</tr>`).join('')}</tbody></table></div></details>`:''}`;
  return heading(config.name,studioLink(back,'返回'+names[back],'','btn'))+
    `<div class="studio">${trainingAlert()}
      ${studioSection(label,detail,detailLink)}
      ${status==='failed'&&state.admin&&state.can_evaluate&&state.ops_enabled?studioLink('operations?job='+job.id,'检查服务器环境','operations','btn'):''}
      <div class="studio-actions">
        ${status==='failed'&&state.admin&&state.can_evaluate&&!job.owner?action(projectLabel('失败诊断与复训','Diagnose and retrain'),'studio-diagnosis',id):''}
        ${validation&&done&&job.validation?.data_sha256&&state.training.worker?.evaluation?action('独立测试集评估','studio-evaluate',id,'btn'):''}
        ${validation&&done&&job.validation?.thresholds?.length?action(state.training.threshold?'查看锁定阈值':'选择分类阈值','studio-threshold',id):''}
        ${validation&&done?action('模型评估中心','studio-assessments'):''}
        ${validation&&done?action(icon('download')+' 导出指标','studio-export',id):''}${jobButtons(job)}</div>
      ${done&&(!iterative||spec.sample==='text'||config.preprocessing==='mixed')?'<small>模型可能保留训练特征、类别值、支持向量或文本词表，请按原数据的权限保管下载文件。</small>':''}
      ${autoMLBoard(job)}${batchResults(job)}
      ${validation&&done?validationScores(job.validation)+validationExplanation(job.validation):''}${crossValidationReport(job.validation?.cross_validation)}
      ${job.validation?.data_sha256?studioSection('数据与划分',distribution(job.validation)):''}
      ${info}${spec.editable?networkReport(config,job.validation):''}</div>`;
}
