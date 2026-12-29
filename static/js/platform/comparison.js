const modelMetrics={
  box_f1:'检测 F1（IoU ≥ 0.5）',box_recall:'检测召回率',presence_accuracy:'有无目标准确率',
  dice:'平均 Dice',mask_iou:'平均掩码 IoU',joint_accuracy:'双任务全对率',refund_accuracy:'退款准确率',late_accuracy:'延迟准确率',
  accuracy:'验证准确率',macro_f1:'宏平均 F1',balanced_accuracy:'平衡准确率',macro_auc:'宏平均 ROC AUC',macro_ap:'宏平均 AP',
  mae:'平均绝对误差 MAE',rmse:'均方根误差 RMSE',r2:'决定系数 R²',pinball:'分位数损失',
  silhouette:'轮廓系数',reconstruction_mse:'重构均方误差',outlier_rate:'异常检出比例'
};
const primaryMetrics={detection:'box_f1',segmentation:'dice',multitask:'joint_accuracy',classification:'accuracy',regression:'rmse',clustering:'silhouette',
  reduction:'reconstruction_mse',anomaly:'outlier_rate'};
function modelNumber(value){
  return Number.isFinite(value)?String(Number(value.toPrecision(5))):'—';
}
function formatModelMetric(key,value){
  if(!Number.isFinite(value))return '—';
  return ['accuracy','macro_f1','balanced_accuracy','outlier_rate'].includes(key)?pct(value):modelNumber(value);
}
function modelScore(job){
  const key=job.config.automl?.metric||primaryMetrics[trainingAlgorithms[job.config.algorithm].task];
  return modelMetrics[key]+' '+formatModelMetric(key,job.metrics.at(-1)?.[key]);
}
function modelChange(key,delta){
  if(!Number.isFinite(delta))return '—';
  const sign=delta>0?'+':'';
  return sign+(['accuracy','macro_f1','balanced_accuracy'].includes(key)?(delta*100).toFixed(2)+' 个百分点':modelNumber(delta));
}
function jobProgressBar(job){
  const b=job.validation?.automl;
  if(job.config.automl){
    if(job.status==='done')return '<progress aria-label="训练进度" max="1" value="1"></progress>';
    if(b)return `<progress aria-label="搜索进度" max="${b.planned+1}" value="${b.trials.length}"></progress>`;
    return `<progress aria-label="搜索进度" ${job.status==='running'?'':'value="0"'}></progress>`;
  }
  return `<progress aria-label="训练进度" max="${job.config.epochs||1}" value="${job.metrics.length}"></progress>`;
}
function jobProgress(job){
  if(job.config.automl){
    const b=job.validation?.automl;
    if(job.status==='done')return '选模完成';
    if(job.status==='running')return b?.winner?'重训最佳模型':b?`已比较 ${b.trials.length} / ${b.planned} 组`:'正在搜索';
    return job.status==='queued'?'等待搜索':'搜索中止';
  }
  return job.config.epochs?`${job.metrics.length} / ${job.config.epochs} 轮`:
    job.status==='done'?'拟合完成':job.status==='running'?'拟合中':'单次拟合';
}
function modelIndicators(metrics,test=false){
  return `<dl class="job-facts model-indicators">${Object.entries(metrics).filter(([k])=>Object.hasOwn(modelMetrics,k))
    .map(([k,v])=>`<div><dt>${test&&k==='accuracy'?'测试准确率':modelMetrics[k]}</dt><dd>${formatModelMetric(k,v)}</dd></div>`).join('')}</dl>`;
}
function modelDiagnostic(job,test=false){
  const v=job.validation,scope=test?'测试集':'验证集';
  if(!v)return '';
  const summary=v.task==='anomaly'?`<p>${scope}有 ${v.outliers} 个样本被判为异常。没有真实标签，此比例不代表检测准确率。</p>`:
    v.task==='clustering'?`<p>${scope}各簇样本数　${Object.entries(v.clusters).map(([i,n])=>`簇 ${esc(i)} · ${fmt(n)}`).join('　')||'所有样本均为噪声'}。
      ${v.noise?'有 '+fmt(v.noise)+' 条噪声样本未参与轮廓系数计算。':''}
      轮廓系数越接近 1 表示分群越清晰，簇数不足或每个样本独占一簇时无法计算。</p>`:
    v.task==='regression'?'<p>MAE、RMSE 使用原目标单位，越低越好。目标为常量时不计算 R²。</p>':
    v.task==='reduction'?'<p>计算标准化特征与重构特征之间的均方误差，越低越好。</p>':'';
  return `${summary}${v.warning?`<p class="note warn">${esc(v.warning)}</p>`:''}`;
}
function comparisonLink(base,id){
  if(base&&base!==id)return studioLink('registry/compare/'+base+'/'+id,'与基线比较','right','btn small');
  return action(base?'取消基线':'设为基线','studio-baseline',id,'text-btn');
}
async function loadModelComparison(next,requested){
  const pair=requested.modelPair;
  if(!pair)return;
  if(pair[0]===pair[1]){
    next.modelComparisonError='请选择两个不同的已训练模型。';
    return;
  }
  if(!pair.every(id=>next.training.jobs.some(j=>j.id===id&&j.status==='done'))){
    next.modelComparisonError='所选模型已删除或当前账号无权查看。';
    return;
  }
  const cached=state.modelComparison;
  if(cached?.baseline.id===pair[0]&&cached.candidate.id===pair[1])next.modelComparison=cached;
  else next.modelComparison=await api('/api/training/compare/'+pair.join('/'));
}
function modelComparisonPage(){
  const back=studioLink('registry','返回'+names.registry,'','btn');
  const pair=state.modelComparison;
  if(!pair||pair.baseline.id!==route.modelPair[0]||pair.candidate.id!==route.modelPair[1])
    return heading('模型比较',back)+(state.modelComparisonError?empty('暂时无法比较',state.modelComparisonError):'<div class="loading">正在核对验证集…</div>');
  const {baseline:a,candidate:b,reason,delta,per_class:rows}=pair;
  const identity=(job,role)=>studioSection(role,`<a class="studio-title" href="#validation/${job.id}">${esc(job.name)}</a>
    <p>${esc(trainingAlgorithms[job.algorithm].name)} · ${trainingTasks[job.task]}</p>
    <small>训练 ${job.train??'—'} · 验证 ${job.validation??'—'}</small>
    <small title="${esc(job.data_sha256)}">数据 ${esc(job.data_sha256?.slice(0,12)||'未记录')} · 划分 ${esc(job.split_sha256?.slice(0,12)||'未记录')}</small>`);
  const keys=[...new Set([...Object.keys(a.metrics),...Object.keys(b.metrics)])];
  const scores=keys.map(key=>`<tr><td>${modelMetrics[key]}</td>
    <td>${formatModelMetric(key,a.metrics[key])}</td><td>${formatModelMetric(key,b.metrics[key])}</td>
    <td>${modelChange(key,delta[key])}</td></tr>`).join('');
  const table=(label,body)=>`<div class="table-wrap"><table class="validation-table" aria-label="${label}">
    <thead><tr><th>${label}</th><th>基线</th><th>候选</th><th>候选 − 基线</th></tr></thead><tbody>${body}</tbody></table></div>`;
  const details=rows.length?studioSection('逐类 F1',table('类别与验证样本数',rows.map(r=>`<tr><td>${esc(r.name)} · ${fmt(r.samples)}</td>
    <td>${pct(r.baseline)}</td><td>${pct(r.candidate)}</td><td>${modelChange('macro_f1',r.delta)}</td></tr>`).join(''))):'';
  const cvScore=(row,key)=>{
    const entry=row.cross_validation.summary[key];
    return entry?formatModelMetric(key,entry.mean)+' ± '+formatModelMetric(key,entry.std):'—';
  };
  const cv=pair.cv_delta?studioSection('训练集内交叉验证 · '+a.cross_validation.folds.length+' 折',
    table('指标（均值 ± 标准差）',keys.map(key=>`<tr><td>${modelMetrics[key]}</td>
      <td>${cvScore(a,key)}</td><td>${cvScore(b,key)}</td><td>${modelChange(key,pair.cv_delta[key])}</td></tr>`).join(''))):
    pair.cv_note?`<p class="note">${esc(pair.cv_note)}</p>`:'';
  const timing=(key,name)=>`<tr><td>${name}</td><td>${secondsText(a[key])}</td><td>${secondsText(b[key])}</td><td>—</td></tr>`;
  return heading('模型比较',back+studioLink('registry/compare/'+b.id+'/'+a.id,'互换基线','replay','btn')+
    action('导出比较','studio-export-pair','','btn primary'))+`<div class="studio">
    <div class="training-pair">${identity(a,'基线模型')}${identity(b,'候选模型')}</div>
    <div class="note ${reason?'warn':''}" role="status">${esc(reason||'数据、训练与验证划分已核对。差值使用未四舍五入的指标计算。')}</div>
    ${studioSection('验证结果',table('指标',scores+timing('fit_seconds','训练与验证耗时')+timing('elapsed','运行总耗时'))+
      `<p>${a.task==='classification'?'分类指标越高越好，ROC AUC 与 AP 的差值按 0–1 刻度显示。':a.task==='regression'?'MAE、RMSE 和分位数损失越低越好。':a.task==='reduction'?'重构误差越低越好。':''}运行总耗时包含数据处理、启动和模型保存，受设备和环境影响。</p>`)}${details}${cv}</div>`;
}
