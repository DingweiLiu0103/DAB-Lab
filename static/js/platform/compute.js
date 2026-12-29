function trainingEnvironment(info){
  return info?[info.name,info.kind,'Python '+info.python,info.id.slice(0,12)].join(' · '):'内置环境';
}

// All callers supply plain text. Only measured values get meter semantics.
function resourceDial(label,percent){
  const known=Number.isFinite(percent)&&percent>=0;
  const value=known?Math.min(100,percent):0;
  const reading=known?(percent>0&&percent<.1?'<0.1':Number(percent.toFixed(1)))+'%':'—';
  const arc='M15.53 78.93 A45 45 0 1 1 84.47 78.93';
  const attrs=known?`role="meter" aria-label="${esc(label)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}" aria-valuetext="${esc(reading)}"`:'';
  return `<div class="resource-dial" ${attrs}>
    <svg viewBox="0 0 100 85" aria-hidden="true">
      <path d="${arc}" stroke="var(--track)"/>
      ${value?`<path d="${arc}" stroke="currentColor" pathLength="100" stroke-dasharray="${value} 100"/>`:''}
      <path d="M23.19 72.5 A35 35 0 1 1 76.81 72.5" stroke="var(--control-line)" stroke-width="3" stroke-linecap="butt" pathLength="100" stroke-dasharray="0.8 9.12"/>
    </svg><strong>${esc(reading)}</strong>
  </div>`;
}
function resourceGauge(label,percent,detail=''){
  return `<div class="resource-gauge">${resourceDial(label,percent)}
    <b>${esc(label)}</b>${detail?`<small>${esc(detail)}</small>`:''}</div>`;
}
function memoryGauge(label,used,total){
  const available=Number.isFinite(total)&&total>0;
  const valid=available&&Number.isFinite(used)&&used>=0;
  return resourceGauge(label,valid?used/total*100:null,available?`${valid?trainingSize(used):'—'} / ${trainingSize(total)}`:'未报告');
}
function hardwareSummary(){
  const t=state.training,worker=t.worker;
  const status=t.unavailable?'连接异常':!t.enabled?'未启用':!worker?'离线':t.running?'训练中':t.paused?'已暂停':'空闲';
  const head=`<div class="hardware"><span class="studio-symbol">${icon('compute')}</span>
    <div><b>${esc(worker?.gpu||(!worker?'训练服务':'CPU 训练'))}</b>
    <small>${worker?'PyTorch '+esc(worker.torch)+(worker.sklearn?' · scikit-learn '+esc(worker.sklearn):''):!t.enabled?'请启用训练容器':'等待服务连接'}</small></div>
    <span class="device-status ${worker&&!t.paused&&!t.unavailable?'online':''}">${status}</span></div>`;
  if(!worker)return head;
  const quota=worker.cpus?`配额 ${worker.cpus} 核`:'未报告';
  return head+`<div class="resource-gauges">
      ${resourceGauge('CPU 利用率',worker.cpu_percent,quota)}
      ${memoryGauge('容器内存',worker.memory_used,worker.memory)}
    </div>
    <div class="hardware-stat"><span>${projectLabel('新任务环境','New job environment')}</span><b ${worker.environment&&!worker.environment_error?'translate="no"':''}>${worker.environment_error?projectLabel('环境配置异常','Invalid environment'):esc(trainingEnvironment(worker.environment))}</b></div>
    <div class="hardware-stat"><span>GPU</span><b>${worker.gpu?'CUDA 可用':'未检测到'}</b></div>`;
}
function gpuGauges(load,used,total){
  return `<div class="resource-gauges">
    ${resourceGauge('GPU 利用率',load,load==null?'未报告':'')}
    ${memoryGauge('显存',used,total)}
  </div>`;
}
function hostResources(host){
  if(!state.admin||!host?.memory)return '';
  const free=trainingSize(host.memory-host.memory_used);
  return studioSection('服务器总览',`<div class="resource-gauges" id="host-resources">
    ${resourceGauge('整机 CPU',host.cpu_percent,host.cpus?host.cpus+' 个逻辑 CPU':'未报告')}
    ${memoryGauge('物理内存',host.memory_used,host.memory)}
    ${memoryGauge('交换空间',host.swap_used,host.swap)}
    </div><small>${projectLabel('当前可用内存 '+free+'。整机读数包含其他服务，训练节点读数仅统计训练容器。','Available memory '+free+'. Host totals include other services. The training node shows only its container.')}</small>`);
}
function allocationFields(prefix){
  const field=(name,zh,en,min)=>`<label class="field">${projectLabel(zh,en)}
    <input id="${prefix}-${name}" type="number" min="${min}" step="1" required disabled>
    <small></small></label>`;
  return `<div class="studio-form" id="${prefix}-resources" hidden>
    <b>${projectLabel('每个任务的资源配额','Resources per job')}</b>
    <div class="training-pair">
      ${field('cpus','逻辑 CPU 数','Logical CPUs',1)}
      ${field('memory_mib','内存（MiB）','Memory (MiB)',512)}
    </div>
    ${field('vram_mib','PyTorch 显存（MiB）','PyTorch VRAM (MiB)',256)}
    <small>${projectLabel('配额不独占资源。空闲量不足时排队，常驻内存采样超限时停止任务。','Resources are shared. Jobs wait for available memory and stop if sampled RAM use exceeds the budget.')}</small>
  </div>`;
}
function syncAllocation(prefix,gpu,prior,limits=state.training?.worker?.resource_limits){
  const panel=$('#'+prefix+'-resources'),w=state.training?.worker;
  panel.hidden=!limits;
  for(const [key,initial] of Object.entries({cpus:4,memory_mib:4096,vram_mib:2048})){
    const field=$('#'+prefix+'-'+key);
    const hide=!limits||(key==='vram_mib'&&!gpu);
    field.disabled=hide;
    field.parentElement.hidden=hide;
    if(prior?.resources)field.value=prior.resources[key]||'';
    if(hide)continue;
    const max=limits[key];
    field.max=max;
    if(!field.dataset.ready){
      if(!field.value)field.value=Math.min(max,initial);
      field.dataset.ready='1';
    }
    const size=key==='cpus'?'':' · '+trainingSize(max*1048576);
    const hint=field.nextElementSibling;
    let available='';
    if(key==='memory_mib'&&w?.host?.memory)
      available=trainingSize(Math.min(max*1048576,w.host.memory-w.host.memory_used));
    if(key==='vram_mib'&&w?.vram)available=trainingSize(Math.min(max*1048576,w.vram-w.vram_used));
    hint.innerHTML=projectLabel('上限 '+max+size+(available?' · 当前可用 '+available:''),
      'Max '+max+size+(available?' · Available '+available:''));
  }
}
function requestedResources(prefix,gpu){
  if($('#'+prefix+'-resources').hidden)return {};
  const read=key=>$('#'+prefix+'-'+key).valueAsNumber;
  return {resources:{cpus:read('cpus'),memory_mib:read('memory_mib'),vram_mib:gpu?read('vram_mib'):0}};
}
function allocationSummary(r){
  return r?'CPU × '+r.cpus+' · RAM '+trainingSize(r.memory_mib*1048576)+
    (r.vram_mib?' · VRAM '+trainingSize(r.vram_mib*1048576):''):'';
}
function computePage(){
  const t=state.training,worker=t.worker;
  const gpu=worker?.cards?.length?worker.cards.map((card,i)=>`
    <section data-gpu-slot="${i}">
      <div class="hardware-stat"><b>GPU ${i+1} · ${esc(card.uuid.slice(-12))}</b>
      <span>${!card.healthy?'读数异常':card.busy?'使用中':card.free<card.minimum?'显存不足':'空闲'}</span></div>
      <div class="hardware-stat"><span>预计等待 · ${esc(card.waiting)}</span>
      ${card.healthy?'':'<span>暂停分配</span>'}</div>
      ${card.healthy?gpuGauges(card.load,(card.total-card.free)*1048576,card.total*1048576):''}
    </section>`).join('')+`<p>显示整卡占用。每卡同时运行一个训练任务，启动至少需要 ${esc(worker.cards[0].minimum)} MiB 空闲显存。排队数为估计值，派发前重新检查。</p>`:worker?.gpu?`<h3>${esc(worker.gpu)}</h3>
    <small>${esc(worker.gpu_uuid||'设备 UUID 未报告')}</small>
    ${gpuGauges(worker.utilization,worker.vram_used,worker.vram)}
    <p>显示分配给训练容器的 GPU 整卡读数，包含其他进程的占用。</p>`:
    studioBlank(worker?'未检测到可用 GPU':'暂无设备读数',worker?'当前可用 CPU 训练。启用 GPU 需要主机驱动、NVIDIA 容器支持和 GPU 版训练镜像。':'等待训练服务启动后自动检测。','','compute');
  return heading(names.compute,action(icon('replay')+' 刷新','refresh')+studioLink('scheduler',names.scheduler,'right','btn'))+
    `<div class="studio">
    ${t.enabled?trainingAlert():''}
    ${hostResources(worker?.host)}
    <div class="training-pair">
      ${studioSection('训练节点',hardwareSummary())}
      ${studioSection('GPU 与显存',gpu)}
    </div>
    ${!t.enabled?studioSection('启用训练服务',`<p>在服务器仓库目录使用当前项目的端口和项目名，加载训练配置。</p>
      <pre class="sample-code">docker compose -f compose.yaml -f compose.training.yaml up -d --build --wait</pre>`):''}
    ${!worker?.gpu?studioSection('GPU 部署',`<p>管理员可在 Linux 主机上通过 DATAFORGE_GPU_ID 选择一张 NVIDIA 显卡，加载 compose.gpu.yaml。启动时会检查 CUDA 和优化器，配置步骤见仓库 docs/training.md。</p>`):''}
    </div>`;
}
const quotaLabels={active:'未结束任务',jobs:'训练记录',datasets:'数据集'};
function quotaEditor(){
  const {limits,workspace}=state.training.capacity;
  const fields=Object.entries(quotaLabels).map(([key,label])=>`<label class="field">${label}（每人最多 ${workspace[key]}）
    <input name="${key}" type="number" required min="1" max="${workspace[key]}" value="${limits[key]}"></label>`).join('');
  modal('成员配额',`<form id="modal-form" class="studio-form">${fields}
    <p>统一应用于每位训练成员，管理员仅受工作区总量限制。降低配额会限制后续提交，已有任务和文件不受影响。</p>
    ${formActions('保存配额')}</form>`);
  bindForm(form=>api('/api/training/schedule',{action:'limits',limits:Object.fromEntries(
    Object.keys(quotaLabels).map(k=>[k,Number(form.get(k))]))}));
}
function quotaSummary(capacity,manage){
  if(!capacity)return '';
  const {used,limits,workspace}=capacity,scope=state.admin?workspace:limits;
  const items=Object.entries(quotaLabels).map(([key,label])=>
    resourceGauge(label,used[key]/scope[key]*100,`${used[key]} / ${scope[key]} · 可用 ${Math.max(0,scope[key]-used[key])}`)).join('');
  return studioSection(state.admin?'工作区用量':'我的用量',`<div class="resource-gauges">${items}</div>
    <p>${state.admin?`每位成员最多保留 ${limits.active} 个未结束任务、${limits.jobs} 条训练记录、${limits.datasets} 个数据集。`:
    '个人剩余额度同时受工作区总量限制。取消可释放排队名额，删除记录或数据集后释放相应额度。'}</p>`,
    manage?action('设置成员配额','studio-limits','','btn small'):'');
}
function schedulerPage(){
  const t=state.training;
  const jobs=activeTrainingJobs().sort((a,b)=>(a.position||0)-(b.position||0));
  const manage=state.admin&&t.enabled&&!t.unavailable;
  const toggle=manage?action(t.paused?'恢复调度':'暂停调度',t.paused?'studio-resume':'studio-pause'):'';
  const queue=jobs.map(job=>`<div class="studio-item">
    <span class="studio-symbol">${job.position?'#'+job.position:icon('activity')}</span>
    <div><a href="#jobs/${job.id}" class="studio-title">${esc(job.config.name)}</a>
    <small>${algorithmName(job)} · ${job.config.device.toUpperCase()} · ${jobProgress(job)}${job.config.resources?' · '+esc(allocationSummary(job.config.resources)):''}${job.position&&job.message?' · '+esc(job.message):''}</small></div>
    ${trainingBadge(job)}${manage&&job.position>1?action('移至队首','studio-first',job.id,'btn small'):''}</div>`).join('');
  return heading(names.scheduler,toggle+trainingLink())+`<div class="studio">
    ${trainingAlert()}
    ${studioSection('训练队列',`<div class="queue-stats"><span>运行中 <b>${t.running?1:0} / 1</b></span><span>排队中 <b>${fmt(t.waiting)}</b></span>
      <span>任务容量 <b>${fmt((t.running?1:0)+(t.waiting||0))} / 5</b></span></div>
      ${queue||studioBlank(state.admin?'队列为空':'你没有排队或运行中的任务','提交的任务将在这里显示。','','jobs')}`,studioLink('compute',names.compute,'right'))}
    ${quotaSummary(t.capacity,manage)}
    ${studioSection('调度规则',`<p>当前工作区一次运行一个训练任务，每个任务最长 30 分钟。默认按提交时间排队。暂停调度只影响未开始的任务，已运行的任务会继续。</p>
      <p>${state.admin?'可以将等待中的任务移至队首，正在运行的任务不受影响。':'队列容量为全工作区统计，只列出自己的任务。'}</p>`)}
  </div>`;
}
