// Human approval only. No files, connection credentials or execution commands cross this boundary.
function openSftJobs(){
  const t=(zh,en)=>uiLocale()==='en'?en:zh;
  const labels={
    ready:t('待核对','Ready'),queued:t('已批准，等待领取','Approved, awaiting pickup'),
    running:t('运行中','Running'),cancelling:t('正在停止','Stopping'),cancelled:t('已取消','Cancelled'),
    failed:t('执行失败','Failed'),trained:t('训练完成，待独立评测','Trained, awaiting comparison'),
    completed:t('对比完成','Compared')
  };
  const actions={
    train:t('批准训练','Approve training'),compare:t('批准独立评测','Approve comparison'),
    serve:t('批准本机试用 15 分钟','Allow a 15-minute local session'),
    promote:t('切换至 LoRA','Switch to LoRA'),rollback:t('回退至基座','Return to base'),
    stop:t('停止本机试用','Stop local session'),
    archive:t('归档适配器','Archive adapter'),restore:t('恢复适配器','Restore adapter'),
    analysis:t('打开完整报告','Open full report'),
    cancel:t('取消作业','Cancel job'),report:t('逐题对比','Question details'),
    refresh:t('刷新状态','Refresh'),previous:t('上一页','Previous'),next:t('下一页','Next')
  };
  const button=(key,primary=false)=>'<button type="button" class="btn small'+(primary?' primary':'')+'" data-sft="'+key+'">'+actions[key]+'</button>';
  const peak=bytes=>bytes==null?'—':(bytes/1048576).toFixed(1)+' MiB';
  const metric=(role,label,n)=>'<p><b>'+label+' '+role.passed+' / '+n+'</b> · '+role.latency_ms.toFixed(1)+' ms · '+t('峰值显存','Peak GPU memory')+' '+peak(role.gpu_bytes)+'</p>';
  const hash=(label,value)=>'<p>'+label+'<br><code>'+esc(value)+'</code></p>';
  modal(t('LoRA 微调作业','LoRA jobs'),'<div id="sft-jobs"></div>');
  const host=$('#sft-jobs');
  let waiting=false,jobs=[],today='';
  function service(job){
    if(!job.comparison||job.archived)return '';
    const live=job.service;
    if(!live)return job.expires<today?'':'<div class="sft-controls">'+button('serve')+
      '<small>'+t('仅本机操作员可试用。默认使用基座，切换需另行确认。','Only the local operator can send requests. Starts on the base model. Switching requires approval.')+'</small></div>';
    const labels={approved:t('等待本机领取','Awaiting pickup'),starting:t('正在加载','Loading'),
      base:t('当前使用基座','Base active'),adapted:t('当前使用 LoRA','LoRA active')};
    const next={base:'promote',adapted:'rollback'}[live.mode];
    return '<div class="sft-controls" data-service="'+live.mode+'"><b>'+labels[live.mode]+'</b>'+
      '<small>'+t('截止','Until')+' '+new Date(live.until*1000).toLocaleString()+'</small>'+
      (next?button(next,true):'')+button('stop')+'</div>';
  }
  function card(job,index){
    const phase=job.phase,p=job.plan,s=job.samples,fit=job.training,report=job.comparison;
    const start=!job.archived&&['ready','trained','failed','cancelled'].includes(job.status);
    const cancel=['running','queued'].includes(job.status);
    const expired=job.expires<today;
    const id=esc(job.run.slice(0,12));
    return '<section class="panel" data-job="'+index+'" data-state="'+job.status+'">'+
      '<b>'+id+' · '+labels[job.status]+'</b>'+
      '<p>'+t('训练 / 验证 / 独立评测','Train / validation / test')+' · '+s.train+' / '+s.validation+' / '+s.test+'</p>'+
      '<p>'+esc(p.target_modules.join(', '))+' · r '+p.r+' · α '+p.lora_alpha+' · '+p.max_steps+' '+t('步','steps')+' · CPU</p>'+
      '<details><summary>'+t('版本、授权与参数','Versions, grant and parameters')+'</summary>'+
        '<p>'+t('授权截止日期','Grant valid through')+' '+esc(job.expires)+' UTC</p>'+
        '<p>'+t('学习率','Learning rate')+' '+p.learning_rate+' · Batch '+p.batch_size+' · Dropout '+p.lora_dropout+' · '+p.max_length+' Token · Seed '+p.seed+'</p>'+
        hash(t('作业','Run'),job.run)+hash(t('输入','Inputs'),job.inputs)+hash(t('镜像','Image'),job.image)+
        hash(t('独立题集','Test data'),job.test_sha256)+(job.adapter?hash(t('适配器','Adapter'),job.adapter):'')+
      '</details>'+
      (fit?'<p>'+t('首末批损失','First / last batch loss')+' '+fit.first_loss.toFixed(4)+' → '+fit.last_loss.toFixed(4)+' · '+
        t('验证损失','Validation loss')+' '+fit.validation_loss.toFixed(4)+' · '+fit.seconds.toFixed(1)+' s</p>':'')+
      (report?metric(report.base,t('基座','Base'),s.test)+metric(report.adapted,t('适配器','Adapter'),s.test)+
        '<p class="helper">'+t('末轮精确匹配 · 每题平均生成耗时 · 费用未知','Exact final turn · Mean generation time per question · Cost unknown')+'</p>':'')+
      (job.archived?'<p>'+t('适配器已归档。历史报告仍可查阅。','Adapter archived. Reports remain available.')+'</p>':'')+
      (expired?'<p>'+t('训练授权已过期','Grant expired')+'</p>':'')+
      '<div class="sft-controls">'+(start&&!expired?button(phase,true):'')+(cancel?button('cancel'):'')+
      (job.adapter&&!job.service&&!cancel&&job.status!=='cancelling'?(job.archived?(expired?'':button('restore')):button('archive')):'')+
      (report?button('report')+button('analysis',true):'')+'</div>'+service(job)+'<div class="sft-trials"></div></section>';
  }
  function render(){
    host.innerHTML='<div class="sft-controls">'+button('refresh')+'<span role="status"></span></div>'+
      '<p class="helper">'+t('管理员逐阶段批准，本机执行器单独领取。刷新只检查进度，不启动训练或切换连接。','Approve each phase for pickup by the local worker. Refresh only checks status. Connections stay unchanged.')+'</p>'+
      (jobs.length?jobs.map(card).join(''):'<p>'+t('暂无作业。请先由本机操作员登记训练授权并提交作业。','No jobs. Ask the local operator to stage an approved input set.')+'</p>');
  }
  function details(line,page){
    const cell=(item,k)=>'<td>'+(item[k]?t('通过','Pass'):t('未通过','Miss'))+' · '+item[k+'_ms'].toFixed(1)+' ms</td>';
    const target=line.querySelector('.sft-trials');
    target.dataset.previous=page.previous_offset??'';
    target.dataset.next=page.next_offset??'';
    target.innerHTML='<table><thead><tr><th>'+t('题号','No.')+'</th><th>'+t('基座','Base')+'</th><th>'+t('适配器','Adapter')+'</th></tr></thead><tbody>'+
      page.trials.map(item=>'<tr><td>'+item.id+'</td>'+cell(item,'base')+cell(item,'adapted')+'</tr>').join('')+
      '</tbody></table><div class="sft-controls">'+(page.previous_offset!=null?button('previous'):'')+
      (page.next_offset!=null?button('next'):'')+'</div>';
  }
  async function perform(key,line){
    if(waiting)return;
    const job=line&&jobs[Number(line.dataset.job)];
    if(key==='analysis'){
      closeModal();
      location.hash='report/sft/'+job.run;
      return;
    }
    const view=['report','previous','next'].includes(key);
    const post=body=>api('/api/models/sft',body);
    if(!view&&key!=='refresh'){
      const note=key==='serve'?t('已确认有权在本机使用此模型与适配器进行推理。仅使用获准的测试输入。','I confirm local inference rights for this model and adapter. Only approved test inputs may be used.'):
        key==='promote'?t('已核对独立评测。仅切换当前本机试用，切换时未返回的结果将丢弃。','I reviewed the holdout results. Only this session will switch. In-flight results will be discarded.'):'';
      if(!confirm([actions[key]+' · '+job.run.slice(0,12)+'?',note].filter(Boolean).join('\n')))return;
    }
    waiting=true;
    host.querySelectorAll('button').forEach(b=>b.disabled=true);
    const status=host.querySelector('[role=status]');
    status.textContent=t('正在核对…','Checking…');
    try{
      if(view){
        const info=line.querySelector('.sft-trials').dataset;
        const offset=key==='report'?0:Number(info[key]);
        const page=await post({action:'report',run:job.run,offset});
        if(line.isConnected)details(line,page);
        status.textContent='';
      }else{
        if(key!=='refresh')await post({action:key,run:job.run,revision:job.revision,confirmed:true});
        const data=await post({action:'list'});
        if(!host.isConnected)return;
        jobs=data.jobs;today=data.today;
        render();
      }
    }catch(e){
      status.textContent=e.message+' '+t('请刷新核对原作业。','Refresh to check the existing job.');
      status.scrollIntoView({block:'nearest'});
    }finally{
      waiting=false;
      host.querySelectorAll('button').forEach(b=>b.disabled=false);
    }
  }
  host.onclick=e=>{
    const b=e.target.closest('[data-sft]');
    if(b)perform(b.dataset.sft,b.closest('[data-job]'));
  };
  render();
  perform('refresh');
}
