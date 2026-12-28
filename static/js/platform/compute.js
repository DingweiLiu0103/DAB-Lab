function hardwareSummary(){
  const t=state.training,worker=t.worker;
  const status=t.unavailable?'连接异常':!t.enabled?'未启用':!worker?'离线':t.running?'训练中':t.paused?'已暂停':'空闲';
  return `<div class="hardware"><span class="studio-symbol">${icon('compute')}</span>
    <div><b>${esc(worker?.gpu||(!worker?'训练服务':'CPU 训练'))}</b>
    <small>${worker?'PyTorch '+esc(worker.torch)+(worker.sklearn?' · scikit-learn '+esc(worker.sklearn):''):!t.enabled?'请启用训练容器':'等待服务连接'}</small></div>
    <span class="device-status ${worker&&!t.paused?'online':''}">${status}</span></div>
    ${worker?`<div class="hardware-stat"><span>处理器配额</span><b>${worker.cpus?worker.cpus+' 核':'未报告'}</b></div>
      <div class="hardware-stat"><span>GPU</span><b>${worker.gpu?'CUDA 可用':'未检测到'}</b></div>
      ${worker.memory?resourceMeter('容器内存',worker.memory_used,worker.memory):''}`:''}`;
}
function resourceMeter(label,used,total){
  return `<div class="resource-meter"><div class="hardware-stat"><span>${label}</span>
    <b>${trainingSize(used)} / ${trainingSize(total)}</b></div>
    <progress aria-label="${label}" value="${used}" max="${total}"></progress></div>`;
}
function computePage(){
  const t=state.training,worker=t.worker;
  const gpu=worker?.gpu?`<h3>${esc(worker.gpu)}</h3>
    <small>${esc(worker.gpu_uuid||'设备 UUID 未报告')}</small>
    <div class="hardware-stat"><span>GPU 利用率</span><b>${worker.utilization==null?'未报告':worker.utilization+'%'}</b></div>
    ${worker.utilization!=null?`<progress aria-label="GPU 利用率" max="100" value="${worker.utilization}"></progress>`:''}
    ${worker.vram?resourceMeter('显存',worker.vram_used,worker.vram):'<p>设备未报告显存使用量。</p>'}
    <p>显示分配给训练容器的 GPU 整卡读数，包含其他进程的占用。</p>`:
    studioBlank(worker?'未检测到可用 GPU':'暂无设备读数',worker?'当前可用 CPU 训练。启用 GPU 需要主机驱动、NVIDIA 容器支持和 GPU 版训练镜像。':'等待训练服务启动后自动检测。','','compute');
  return heading(names.compute,'',action(icon('replay')+' 刷新','refresh')+studioLink('scheduler',names.scheduler,'right','btn'))+
    `<div class="studio">
    ${t.enabled?trainingAlert():''}
    <div class="training-pair">
      ${studioSection('训练节点',hardwareSummary())}
      ${studioSection('GPU 与显存',gpu)}
    </div>
    ${!t.enabled?studioSection('启用训练服务',`<p>在服务器仓库目录使用当前项目的端口和项目名，加载训练配置。</p>
      <pre class="sample-code">docker compose -f compose.yaml -f compose.training.yaml up -d --build --wait</pre>`):''}
    ${!worker?.gpu?studioSection('GPU 部署',`<p>管理员可在 Linux 主机上通过 DAB_GPU_ID 选择一张 NVIDIA 显卡，加载 compose.gpu.yaml。启动时会检查 CUDA 和优化器，配置步骤见仓库 docs/training.md。</p>`):''}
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
    `<div><dt>${label}</dt><dd>${used[key]} / ${scope[key]} · 可用 ${Math.max(0,scope[key]-used[key])}</dd>
      <progress aria-label="${label}已使用" value="${used[key]}" max="${scope[key]}"></progress></div>`).join('');
  return studioSection(state.admin?'工作区用量':'我的用量',`<dl class="job-facts">${items}</dl>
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
    <small>${algorithmName(job)} · ${job.config.device.toUpperCase()} · ${jobProgress(job)}</small></div>
    ${trainingBadge(job)}${manage&&job.position>1?action('移至队首','studio-first',job.id,'btn small'):''}</div>`).join('');
  return heading(names.scheduler,'',toggle+trainingLink())+`<div class="studio">
    ${trainingAlert()}
    ${studioSection('训练队列',`<div class="queue-stats"><span>运行中 <b>${t.running?1:0} / 1</b></span><span>排队中 <b>${fmt(t.waiting)}</b></span>
      <span>任务容量 <b>${fmt((t.running?1:0)+(t.waiting||0))} / 5</b></span></div>
      ${queue||studioBlank(state.admin?'队列为空':'你没有排队或运行中的任务','提交的任务将在这里显示。','','jobs')}`,studioLink('compute',names.compute,'right'))}
    ${quotaSummary(t.capacity,manage)}
    ${studioSection('调度规则',`<p>当前工作区一次运行一个训练任务，每个任务最长 30 分钟。默认按提交时间排队。暂停调度只影响未开始的任务，已运行的任务会继续。</p>
      <p>${state.admin?'可以将等待中的任务移至队首，正在运行的任务不受影响。':'队列容量为全工作区统计，只列出自己的任务。'}</p>`)}
  </div>`;
}
