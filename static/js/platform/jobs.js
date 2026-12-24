function trainingBadge(job){
  if(job.status==='done')return badge('completed');
  if(job.status==='running')return '<span class="badge running">训练中</span>';
  return badge(job.status);
}
function trainingSource(job){
  const config=job.config;
  if(config.source==='dataset')return config.dataset_name;
  if(config.source==='sample')return trainingSamples[trainingAlgorithms[config.algorithm].kind].name;
  return '临时上传';
}
function jobButtons(job){
  return `${job.status==='done'?`<a class="btn primary" download href="/api/training/${job.id}/model">${icon('download')} 下载模型</a>`:''}
    ${liveStatus(job.status)?action('取消训练','studio-cancel',job.id):
      studioLink('training?from='+job.id,'复用配置','replay','btn')+action('删除记录','studio-delete',job.id,'text-btn studio-danger')}`;
}
function jobRow(job,registry=false){
  const last=job.metrics.at(-1);
  const value=job.status==='done'?`验证准确率 ${pct(last?.accuracy)}`:job.status==='queued'?`排队第 ${job.position} 位`:
    `${job.metrics.length} / ${job.config.epochs} 轮`;
  return `<div class="studio-item job-row">
    <span class="studio-symbol">${icon(registry?'model':'training')}</span>
    <div><a class="studio-title" href="#jobs/${job.id}">${esc(job.config.name)}</a>
      <small>${algorithmName(job)} · ${esc(trainingSource(job))} · ${esc(job.config.device.toUpperCase())}
        ${job.owner?' · '+esc(job.owner):''} · ${date(job.created*1000)}</small></div>
    <div class="job-score"><b>${value}</b>${registry?`<small>${trainingSize(job.size)} · .pt</small>`:
    `<progress aria-label="训练进度" value="${job.metrics.length}" max="${job.config.epochs}"></progress>`}</div>
    ${registry?`${studioLink('validation/'+job.id,'验证报告','report','btn small')}
      <a href="/api/training/${job.id}/model" class="btn small" download>${icon('download')} 下载</a>`:
      `${trainingBadge(job)}${studioLink('jobs/'+job.id,'详情','right')}`}
  </div>`;
}
function jobMatches(job){
  return matchesText(job.config.name,algorithmName(job),trainingSource(job),job.owner,job.id,job.config.device);
}
function registryPage(){
  const jobs=state.training.jobs.filter(j=>j.status==='done');
  const filters=platformFilter([['all','全部'],['logistic','逻辑回归'],['mlp','MLP'],['cnn','CNN']],'搜索模型或数据集');
  const results=jobs.filter(j=>(platformFilters.status==='all'||j.config.algorithm===platformFilters.status)&&jobMatches(j));
  return heading('模型管理','每次完成训练后保留一份模型权重和验证结果。',trainingLink())+
    `<div class="studio">${trainingAlert()}${filters}${studioSection('已训练模型 · '+results.length,
      results.map(j=>jobRow(j,true)).join('')||studioBlank(jobs.length?'没有匹配的模型':'还没有训练完成的模型',
      jobs.length?'请尝试其他算法或关键词。':'提交训练后，可在这里下载模型和查看验证报告。',studioLink('jobs','查看训练任务'),'model'))}</div>`;
}
function jobsPage(){
  if(route.jobId)return jobDetails(false);
  const filters=platformFilter([['all','全部'],['active','进行中'],['done','已完成'],['failed','失败'],['cancelled','已取消']],'搜索任务或算法');
  const status=platformFilters.status;
  const jobs=state.training.jobs.filter(j=>jobMatches(j)&&(status==='all'||(status==='active'?liveStatus(j.status):j.status===status)));
  return heading('训练任务','',trainingLink())+`<div class="studio">${trainingAlert()}${filters}
    ${studioSection('任务记录 · '+jobs.length,jobs.map(j=>jobRow(j)).join('')||
      studioBlank(state.training.jobs.length?'没有匹配的任务':'暂无训练任务',
      state.training.jobs.length?'可清空搜索或切换状态。':'从内置样例开始，观察训练损失和验证准确率。',studioLink('training','前往训练'),'training'),
      action(icon('replay')+' 刷新','refresh','','text-btn'))}</div>`;
}
function validationPage(){return jobDetails(true);}
function trainingChart(metrics,accuracy){
  const label=accuracy?'验证准确率':'训练损失';
  const values=metrics.map(m=>accuracy?m.accuracy:m.loss);
  const max=accuracy?1:Math.max(.0001,...values);
  const points=values.map((v,i)=>[62+328*i/Math.max(1,values.length-1),153-136*v/max]);
  const grid=[0,.25,.5,.75,1].map(k=>{
    const y=153-136*k;
    return `<line x1="62" x2="390" y1="${y}" y2="${y}"/><text x="54" y="${y+4}" text-anchor="end">${accuracy?k*100+'%':Number((max*k).toPrecision(3))}</text>`;
  }).join('');
  const [x,y]=points.at(-1);
  return `<div class="train-chart ${accuracy?'accuracy':''}"><span>${label}</span><b>${accuracy?pct(values.at(-1)):Number(values.at(-1).toPrecision(5))}</b>
    <svg viewBox="0 0 410 185" role="img" aria-label="${label}随训练轮数变化">
    ${grid}<polygon points="62,153 ${points.join(' ')} ${x},153"/><polyline points="${points.join(' ')}"/>
    <circle cx="${x}" cy="${y}" r="3.5"/><text x="61" y="177">第 1 轮</text>
    ${values.length>1?`<text x="390" y="177" text-anchor="end">第 ${values.length} 轮</text>`:''}</svg></div>`;
}
function validationScores(validation){
  if(!validation)return '';
  const {classes,matrix}=validation;
  const sum=row=>row.reduce((n,x)=>n+x,0);
  const rows=classes.map((name,i)=>{
    const tp=matrix[i][i],actual=sum(matrix[i]),predicted=sum(matrix.map(row=>row[i]));
    return `<tr><td>${esc(name)}</td><td>${fmt(actual)}</td><td>${fmt(predicted)}</td><td>${fmt(tp)}</td>
      <td>${pct(predicted?tp/predicted:null)}</td><td>${pct(tp/actual)}</td><td>${pct(2*tp/(actual+predicted))}</td></tr>`;
  });
  return studioSection('分类表现',`<div class="table-wrap"><table class="validation-table" aria-label="各类别验证指标">
    <thead><tr><th>类别</th><th>实际样本</th><th>预测样本</th><th>正确预测</th><th>精确率</th><th>召回率</th><th>F1</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table></div><p>使用最后一轮权重在留出的验证集上统计。没有预测为该类别的样本时，精确率显示为「—」。</p>`);
}
function jobDetails(validation){
  const job=state.training.jobs.find(j=>j.id===route.jobId);
  const back=validation?'registry':'jobs';
  if(!job)return heading(names[route.page])+studioBlank('找不到该任务','记录可能已删除或当前账号没有权限。',studioLink(back,'返回列表'));
  const {config,metrics,status,id}=job;
  const last=metrics.at(-1),done=status==='done';
  const meta=[['算法',algorithmName(job)],['计算设备',config.device.toUpperCase()],['训练数据',trainingSource(job)],
    ['学习率',config.lr],['提交时间',date(job.created*1000)],['运行耗时',job.started?secondsText((job.finished||Date.now()/1000)-job.started):'—']];
  if(job.owner)meta.push(['提交人',job.owner]);
  if(config.sha256)meta.push(['文件 SHA-256',config.sha256]);
  const info=studioSection('任务配置',`<dl class="job-facts">${meta.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`);
  const label=validation?'模型验证报告':'训练进度';
  const detailLink=validation?studioLink('jobs/'+id,'训练详情','right'):done?studioLink('validation/'+id,'验证报告','right'):'';
  const notes=job.message||(status==='queued'?`当前排队第 ${job.position} 位`:'完成首轮后显示指标，离开页面不会中断训练。');
  const detail=`<div class="job-progress">${trainingBadge(job)}
    <progress aria-label="训练进度" max="${config.epochs}" value="${metrics.length}"></progress>
    <b>${metrics.length} / ${config.epochs} 轮</b></div>
    <p class="${status==='failed'?'studio-danger':''}" role="status">${esc(notes)}</p>
    ${last?`<div class="training-pair">${trainingChart(metrics,false)}${trainingChart(metrics,true)}</div>
      <details class="epoch-log" data-preserve="epochs-${id}"><summary>逐轮指标</summary>
        <div class="table-wrap"><table aria-label="逐轮指标"><thead><tr><th>轮数</th><th>训练损失</th><th>验证准确率</th></tr></thead>
        <tbody>${metrics.map(m=>`<tr><td>${m.epoch}</td><td>${m.loss.toPrecision(5)}</td><td>${pct(m.accuracy)}</td></tr>`).join('')}</tbody></table></div></details>`:''}`;
  return heading(config.name,'',studioLink(back,'返回'+names[back],'','btn'))+
    `<div class="studio">${trainingAlert()}
      ${studioSection(label,detail,detailLink)}
      <div class="studio-actions">${validation&&done?action(icon('download')+' 导出指标','studio-export',id):''}${jobButtons(job)}</div>
      ${validation&&done?validationScores(job.validation):''}${info}${networkReport(config,job.validation)}</div>`;
}
