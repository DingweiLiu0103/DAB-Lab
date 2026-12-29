async function failureDiagnosis(job){
  const t=projectLabel,p=projectText,user=state.username;
  modal(p('失败诊断与复训','Diagnose and retrain'),'<div class="studio-form" id="diagnosis-root"></div>');
  const root=$('#diagnosis-root');
  const active=()=>root.isConnected&&$('#dialog').open&&state.username===user;
  const post=(action,body={})=>api('/api/diagnosis/'+action,{job:job.id,...body});
  const reasons={
    memory:['检查内存与显存余量。可复用配置并减小模型。','Check RAM and GPU memory. Reuse the settings with a smaller model.'],
    timeout:['检查训练时长与排队情况，减少轮数或样本量。','Check duration and queue pressure. Reduce epochs or sample count.'],
    interrupted:['核对训练进程是否重启。有断点时也可从原任务续训。','Check worker restarts. A checkpoint may allow resumption.'],
    device:['检查驱动、设备编号与容器设备权限。','Check drivers, device identity and container access.'],
    data:['核对数据版本、缺失值与字段类型。','Check data version, missing values and field types.'],
    unknown:['请结合任务记录检查数据和训练环境。','Check the data and training environment against the job history.']
  };
  const models=state.models.filter(m=>m.has_key&&m.price_configured&&m.version);
  const failure=e=>{if(active())root.querySelector('[role=alert]').textContent=e.message;};
  async function reload(){
    root.inert=true;
    try{
      const r=await post('detail');
      if(!active())return;
      root.innerHTML=`<strong translate="no">${esc(job.config.name)}</strong>
        <p>${t(...reasons[r.reason])}</p>
        <p>${r.online?t('训练进程在线','Worker online'):t('训练进程离线','Worker offline')} · ${esc(r.device)}
          · ${esc(r.instance||'—')} · ${r.target?esc(r.target):t('管理目标未核实','No verified management target')}</p>
        <div class="form-actions"><button class="btn small" id="diagnosis-recheck">${t('复查进程与日志','Recheck worker and logs')}</button>
        ${r.target?studioLink('operations?job='+job.id,p('环境检查、资源曲线与终端','Environment, metrics and terminal'),'operations','btn'):''}</div>
        ${r.logs.length?`<details><summary>${t('已核实的训练事件','Verified events')} · ${r.logs.length}</summary>
          ${r.logs.map(e=>`<p>${date(e.at*1000)} · ${esc(e.event)} · ${esc(JSON.stringify(e.metrics))}</p>`).join('')}</details>`:t('没有可核实的关联日志。','No verified logs for this job.')}
        <div id="diagnosis-history">${r.history.map(h=>`<p>${t('建议记录','Advice')} · ${esc(h.status)} · ${h.cost==null?t('费用未知','Cost unknown'):'$'+esc(h.cost)}</p>
          ${h.advice?`<pre class="sample-code" translate="no">${esc(h.advice)}</pre>`:''}`).join('')}</div>
        ${models.length?`<label class="field">${t('可选 AI 建议','Optional AI advice')}<select id="diagnosis-model">${models.map(m=>`<option value="${esc(m.id)}">${esc(m.name)} · ${esc(m.version)}</option>`).join('')}</select></label>
        <button class="btn small" id="diagnosis-preview">${t('核对脱敏片段','Review redacted excerpt')}</button>
        <div id="diagnosis-request" class="studio-form"></div>`:''}
        <div role="alert" class="inline-error"></div>
        ${r.retry?`<button class="btn primary" id="diagnosis-retry" ${r.online?'':'disabled'}>${t('核对重新训练','Review retraining')}</button>`:
          t('临时文件已释放，请复用配置并重新上传。','Temporary upload released. Reuse settings and upload again.')}`;
      $('#diagnosis-recheck').onclick=()=>reload().catch(failure);
      if(r.target)root.querySelector('a').onclick=()=>closeModal();
      if(r.retry)$('#diagnosis-retry').onclick=()=>{
        studioConfirm(p('重新训练','Retrain'),t('使用原始配置从头创建独立任务，保留失败记录及断点。','Create a separate job from scratch. Keep the failure and checkpoint.')+' '+esc(job.config.name),
          p('提交新任务','Submit new job'),()=>submitTrainingReference({retry_from:job.id}));
      };
      if(!models.length)return;
      const select=$('#diagnosis-model'),request=$('#diagnosis-request'),preview=$('#diagnosis-preview');
      select.onchange=()=>request.replaceChildren();
      preview.onclick=async()=>{
        preview.disabled=select.disabled=true;
        request.replaceChildren();
        try{
          const plan=await post('preview',{model:select.value});
          if(!active()||!request.isConnected)return;
          request.innerHTML=`<pre class="sample-code" id="diagnosis-payload" translate="no">${esc(json(plan.messages))}</pre>
            <p>${t('预计费用','Estimated cost')} $${plan.estimate.toFixed(8)} · ${t('只显示建议，不执行命令。','Advice only. No commands are run.')}</p>
            <label class="field">${t('预算（美元）','Budget (USD)')}<input id="diagnosis-budget" type="number" required min="0" step="any"></label>
            <label class="check simple"><input id="diagnosis-consent" type="checkbox">${t('已核对以上内容，同意发送一次付费请求。','I reviewed the excerpt and approve one billable request.')}</label>
            <button class="btn primary" disabled id="diagnosis-confirm">${t('获取建议','Get advice')}</button>`;
          const consent=$('#diagnosis-consent'),confirm=$('#diagnosis-confirm'),budget=$('#diagnosis-budget');
          consent.onchange=()=>{confirm.disabled=!consent.checked;};
          confirm.onclick=async()=>{
            if(!consent.checked||confirm.disabled||!budget.reportValidity())return;
            confirm.disabled=true;root.inert=true;
            let error;
            try{await post('confirm',{id:plan.id,snapshot:plan.snapshot,budget:budget.valueAsNumber,confirm:true});}
            catch(e){error=e;}
            try{if(active())await reload();}catch(e){error=e;}
            if(error)failure(error);
          };
        }catch(e){failure(e);}finally{preview.disabled=select.disabled=false;}
      };
    }finally{root.inert=false;}
  }
  await reload();
}
