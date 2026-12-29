// The browser can submit one selected step only. Refresh never advances pending runs.
function bindProjectPipelines(root,t,project,{runs,sources,datasets,models},verify,reload){
  const host=root.querySelector('#project-pipelines');
  const labels={check:['质量检查','Quality check'],train_set:['创建训练集','Build training set'],
    test_set:['创建独立测试集','Build test set'],train:['CPU 训练','CPU training'],test:['独立测试','Independent test'],
    evaluate:['模型评测','Model evaluation']};
  const states={ready:['待确认','Awaiting confirmation'],pending:['待对账','Pending receipt'],done:['完成','Completed'],
    cancelled:['已取消后续步骤','Remaining steps cancelled'],failed:['失败','Failed'],removed:['结果已移除','Result removed'],halted:['评测已停止','Evaluation stopped'],
    interrupted:['评测中断','Evaluation interrupted']};
  const step=k=>t(...labels[k]);
  const option=(v,s)=>'<option value="'+esc(v)+'">'+esc(s)+'</option>';
  const select=(k,s,html,optional=false)=>'<label class="field">'+s+'<select name="'+k+'" '+(optional?'':'required')+'>'+
    option('','—')+html+'</select></label>';
  const button=(k,s)=>'<button type="button" class="btn small" data-pipeline="'+k+'">'+s+'</button>';
  const tables=sources.map(s=>option(s.id,s.name+' · v'+s.revision+' · '+s.id.slice(0,8))).join('');
  const setup=sources.length>1&&datasets.length&&models.length?
    '<form><div class="project-line">'+select('dataset',t('已发布的项目题集','Published project questions'),datasets.map(d=>option(d.id,d.name+' · '+d.count)).join(''))+
    select('test',t('独立测试表','Independent test table'),tables)+
    select('algorithm',t('训练算法','Training algorithm'),projectOption('ridge_classifier','岭分类','Ridge classifier')+
      projectOption('random_forest','随机森林分类','Random forest classifier')+projectOption('ridge','岭回归','Ridge regression'))+
    select('model',t('评测模型','Evaluation model'),models.map(m=>option(m.id,m.name)).join(''))+
    '<label class="field">'+t('评测调用次数上限','Call limit')+'<input type="number" name="calls" required min="1" max="10000"></label></div>'+
    '<div data-pipeline-fields></div><button type="submit" class="btn">'+t('保存流程，逐步确认','Save for step-by-step review')+'</button></form>':
    '<p>'+t('请先准备两份项目表、从训练源表发布的题集和一个模型连接。','Prepare two tables, a published question set from the training source, and a model connection.')+'</p>';
  host.innerHTML='<h3>'+t('订单流程','Order pipelines')+'</h3><p class="helper">'+
    t('保存时固定版本和调用上限。每次仅提交一步。取消后续步骤会保留已提交的任务。','Saving pins versions and the call limit. Submit one step at a time. Cancelling remaining steps keeps admitted tasks.')+'</p>'+
    setup+'<p role="status"></p>'+runs.map((r,i)=>{
      const p=r.plan,s=r.selection,paid=r.step==='evaluate';
      const reconcile=r.state==='pending'||(paid&&['interrupted','halted'].includes(r.state));
      const controls=r.state==='ready'?button('advance',t('确认执行','Confirm')+' · '+step(r.step)):
        reconcile?button('refresh',t('核对原任务','Check receipt')):r.state==='failed'?button('retry',t('仅重试当前步','Retry current step')):'';
      return '<details data-pipeline-run="'+i+'" '+(i===0?'open':'')+'><summary>'+esc(r.id.slice(0,8))+' · '+step(r.step)+' · '+t(...states[r.state])+'</summary>'+
        '<p>'+esc(p.algorithm+' · '+p.features.join(', ')+' → '+p.target+(p.group?' · '+p.group:''))+'</p>'+
        '<p>'+t('训练和测试版本','Training and test versions')+'<br>'+esc(p.train)+'<br>'+esc(p.test)+'</p>'+
        '<p>'+esc(s.dataset+' · '+s.questions+' → '+s.model+' ('+p.model+')')+' · '+t('调用上限','Call limit')+' '+p.calls+'<br>'+
        t('外发范围','Egress scope')+' · '+esc(s.columns.join(', '))+'</p>'+
        '<ol>'+Object.keys(labels).map(k=>'<li>'+step(k)+' · '+esc(r.results[k]||(k==='check'&&r.step!=='check'?'✓':'—'))+'</li>').join('')+'</ol>'+
        (r.attempts.length?'<details><summary>'+t('提交记录','Attempts')+'</summary>'+r.attempts.map(a=>'<p>'+step(a.step)+' · '+esc(a.at)+' · '+(a.rejected?t('本地校验未通过，未提交','Local validation failed before submission'):esc(a.id||'—'))+'</p>').join('')+'</details>':'')+
        (r.state==='interrupted'?'<p class="helper">'+t('请在实验记录中核对原实验，确认继续后再回来核对原任务。这里不会重启评测。','Review the original run in Experiments. After resuming it there, check its receipt here. This action never restarts an evaluation.')+'</p>':'')+
        (paid&&r.state==='ready'&&r.attempts.at(-1)?.rejected?'<p class="helper">'+
          t('上次评测未提交。请先解决校验问题，再重新确认外发和计费。','The last evaluation was not submitted. Resolve the validation issue and confirm egress and billing again.')+'</p>':'')+
        (paid&&r.state==='ready'?'<label><input type="checkbox" name="egress"> '+t('确认本次题集内容发送至上述模型','Send this question set to the selected model')+'</label>'+
          '<label><input type="checkbox" name="billing"> '+t('确认本次调用可能计费及上述次数上限','Accept possible charges and the stated call limit')+'</label>':'')+
        '<div class="project-line">'+controls+(controls&&!(paid&&reconcile)?button('cancel',t('取消后续步骤','Cancel remaining steps')):'')+'</div></details>';
    }).join('');
  const status=host.querySelector('[role=status]'),form=host.querySelector('form');
  let busy=false,stamp=0;
  async function submit(body,line){
    if(busy)return;
    busy=true;
    status.innerHTML=t('正在核对…','Checking…');
    try{
      if(!await verify()||!host.isConnected)return;
      if(body.action!=='reload')await api('/api/projects/pipelines',{project_id:project.id,revision:project.revision,...body});
      if(host.isConnected)await reload();
    }catch(e){
      status.innerHTML=esc(e.message)+' '+t('刷新后核对提交记录。','Refresh and check existing receipts.');
      // A lost response can leave this row one step behind the saved run.
      if(line)for(const control of line.querySelectorAll('button,input'))control.disabled=true;
      if(line||body.action==='reload')status.insertAdjacentHTML('beforeend',' '+button('reload',t('重新读取流程','Reload pipelines')));
      status.scrollIntoView({block:'nearest'});
    }finally{busy=false;}
  }
  if(form){
    const pick=()=>datasets.find(d=>d.id===form.elements.dataset.value);
    const fields=form.querySelector('[data-pipeline-fields]');
    form.elements.dataset.onchange=async()=>{
      const d=pick(),current=++stamp;
      fields.replaceChildren();
      if(!d)return;
      try{
        const data=await api('/api/projects/'+project.id+'/files/'+d.source+'/columns');
        if(current!==stamp||!host.isConnected)return;
        const choices=data.columns.map(c=>option(c,c)).join('');
        fields.innerHTML='<p>'+t('训练源','Training source')+' · '+esc(sources.find(x=>x.id===d.source).name)+' · '+esc(d.source)+'</p>'+
          '<div class="project-line">'+select('target',t('目标列','Target'),choices)+select('group',t('实体列（可选）','Group (optional)'),choices,true)+'</div>'+
          '<p class="helper">'+t('选择实体列后，两张表的实体编号都须填写，同一实体只能出现在其中一张表。','When grouping, supply every entity ID and keep each entity in only one table.')+'</p>'+
          '<fieldset><legend>'+t('训练特征','Features')+'</legend>'+data.columns.map(c=>'<label><input type="checkbox" name="features" value="'+esc(c)+'"> '+esc(c)+'</label>').join('')+'</fieldset>';
      }catch(e){if(current===stamp)status.textContent=e.message;}
    };
    form.onsubmit=e=>{
      e.preventDefault();
      const data=new FormData(form),d=pick();
      if(!d||!data.get('target'))return;
      submit({action:'create',plan:{...Object.fromEntries(data),features:data.getAll('features'),train:d.source,calls:Number(data.get('calls'))}});
    };
  }
  host.onclick=e=>{
    const b=e.target.closest('[data-pipeline]');
    if(!b||busy)return;
    if(b.dataset.pipeline==='reload')return submit({action:'reload'});
    const line=b.closest('[data-pipeline-run]'),r=runs[Number(line.dataset.pipelineRun)],action=b.dataset.pipeline;
    const body={action,id:r.id,epoch:r.epoch};
    if(action==='advance'&&r.step==='evaluate'){
      for(const k of ['egress','billing']){
        const control=line.querySelector('[name='+k+']');
        if(!control.checked){control.focus();return;}
        body[k]=true;
      }
    }
    if(action!=='refresh'&&!confirm(b.textContent+' · '+r.id.slice(0,8)+'?'))return;
    if(body.billing){
      for(const input of line.querySelectorAll('input[type=checkbox]')){
        input.checked=false;
        input.disabled=true;
      }
      b.disabled=true;
    }
    submit(body,line);
  };
}
