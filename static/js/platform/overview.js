function overviewArt(training){
  // Isometric data layers and grouped bars distinguish workflows without simulated metrics.
  const plane=(y,tone)=>`<g transform="translate(0 ${y})" opacity="${tone}">
    <path d="m17 41 62-31 62 31v7L79 79 17 48z" fill="var(--side)"/>
    <path d="m17 41 62-31 62 31-62 31z" fill="var(--face)"/>
    <path d="m79 72 62-31v7L79 79z" fill="currentColor"/></g>`;
  const bars=[22,38,55].map((h,i)=>{
    const x=39+i*24,y=50-i*12;
    return `<g transform="translate(${x} ${y})">
      <path d="M0 0v-${h}l11 5.5v${h}z" fill="var(--side)"/>
      <path d="M11 5.5v-${h}l11-5.5v${h}z" fill="currentColor"/>
      <path d="M0 -${h}l11-5.5 11 5.5-11 5.5z" fill="var(--face)"/></g>`;
  }).join('');
  return `<svg class="overview-art" viewBox="0 0 170 130" aria-hidden="true">
    <path d="M4 78 80 40l81 40-76 38zM42 97l76-38m-76 0 81 40" stroke="currentColor" opacity=".2" stroke-dasharray="3 4"/>
    ${training?plane(41,.42)+plane(23,.68)+plane(5,1)+`<g transform="translate(0 5)" fill="var(--side)">
      <path d="m49 41 30-15 30 15-30 15z" fill="currentColor"/>
      <path d="m64 41 15-7.5L94 41l-15 7.5z" fill="var(--face)"/>
      <path d="m34 41 8-4 8 4-8 4zm74 0 8-4 8 4-8 4z"/></g>`:
      plane(32,.42)+`<g transform="translate(0 37)">${bars}</g>`}
  </svg>`;
}
function overviewStat(href,glyph,value,label){
  return `<a href="#${href}" class="overview-stat"><span>${icon(glyph)}${label}</span><b>${value}</b>${icon('right')}</a>`;
}
function recentWork(groups,training){
  const runs=groups.map(g=>{
    const live=g.rows.find(r=>liveStatus(r.status));
    return {time:Date.parse(g.first.created_at),name:g.title,category:'模型评测',
      label:badge(g.status),href:live?'#experiments/'+encodeURIComponent(live.id):reportHref(g.first)};
  });
  const jobs=training.jobs.map(j=>({time:j.created*1000,name:j.config.name,category:'模型训练',
    label:trainingBadge(j),href:'#jobs/'+j.id}));
  const recent=[...runs,...jobs].sort((a,b)=>b.time-a.time).slice(0,6);
  if(!recent.length)return studioBlank('还没有任务','选择内置样例试训，或从示例了解评测结果。',
    (training.enabled?action('试用训练向导','guide-topic','training','text-btn'):'')+
    (state.can_evaluate?'<a href="/demo" class="text-btn">查看示例报告</a>':''),'history');
  return recent.map(item=>`<a class="activity-line" href="${esc(item.href)}">
    ${icon(item.category==='模型训练'?'training':'experiments')}<div><b>${esc(item.name)}</b>
    <small>${item.category} · ${date(item.time)}</small></div>${item.label}${icon('right')}</a>`).join('');
}
function overviewPage(){
  const t=state.training,groups=groupRuns(state.experiments);
  const active=activeTrainingJobs().length;
  const completed=t.jobs.filter(j=>j.status==='done').length;
  const evaluating=groups.filter(g=>liveStatus(g.status)).length;
  const developed=overviewStat('jobs','training',active,'进行中训练')+overviewStat('registry','model',completed,'已训练模型');
  const assessed=state.can_evaluate?
    overviewStat('experiments','experiments',groups.length,'评测实验')+
    overviewStat('models','models',state.models.filter(m=>m.has_key).length,'已配置连接'):
    overviewStat('training-data','data',t.datasets.length,'已存数据集')+overviewStat('jobs','jobs',t.jobs.length,'训练任务');
  const training=`<section class="overview-path develop">
    ${overviewArt(true)}
    <h2>模型开发</h2><p>准备数据，训练表格、文本、序列和图像模型，查看验证结果。</p>
    <div>${trainingLink()}${studioLink('automl','AutoML')}${studioLink('algorithms','算法中心')}</div>
  </section>`;
  const evaluation=`<section class="overview-path assess">
    ${overviewArt(false)}
    <h2>模型评测</h2><p>选择同一组题目，对比大模型的准确率、耗时与费用。</p>
    <div>${action(icon('plus')+'新建实验','new','','btn primary')}${studioLink('reports','评测报告')}</div>
  </section>`;
  const controls=action(icon('guide')+' 使用引导','guide-center','','btn');
  return heading(names.home,'',controls)+`<div class="studio overview">
    <div class="overview-stats">${developed}${assessed}</div>
    <div class="overview-paths ${state.can_evaluate?'':'solo'}">${training}${state.can_evaluate?evaluation:''}</div>
    <div class="overview-body">
      ${studioSection('最近任务',recentWork(groups,t),studioLink('jobs','训练任务','right')+
        (state.can_evaluate?studioLink('experiments','实验记录','right'):''),'activity-panel')}
      ${studioSection('算力概览',hardwareSummary()+`<div class="device-footer">排队训练 <b>${fmt(t.waiting)}</b> ${
        state.can_evaluate?`<span>进行中评测 <b>${evaluating}</b></span>`:''}</div>`,studioLink('compute','详情','right'))}
    </div>
    ${t.unavailable?trainingAlert():''}
  </div>`;
}
function reportIndexPage(){
  const key=platformFilters.status;
  const experiments=groupRuns(state.experiments).filter(g=>g.done>0||!liveStatus(g.status))
    .map(g=>({time:Date.parse(g.first.created_at),kind:'evaluation',name:g.title,href:reportHref(g.first),
      info:g.first.grading_kind==='benchmark'?'并发性能测试':`${g.rows.length} 组配置 · ${fmt(g.done)} 次试验`,
      label:badge(g.status)}));
  const trained=state.training.jobs.filter(j=>j.status==='done').map(j=>({
    time:j.finished*1000,kind:'validation',name:j.config.name,href:'#validation/'+j.id,
    info:algorithmName(j)+' · '+modelScore(j),label:trainingBadge(j)
  }));
  const rows=[...experiments,...trained].filter(r=>(key==='all'||key===r.kind)&&matchesText(r.name,r.info))
    .sort((a,b)=>b.time-a.time);
  const filters=platformFilter([['all','全部'],['evaluation','评测实验'],['validation','训练验证']],'搜索报告');
  const demo='<a class="btn" href="/demo">查看示例报告</a>';
  return heading('评测报告','评测实验沿用题集评分，训练验证按留出样本统计。',demo)+`<div class="studio">${filters}
    ${rows.length?`<div class="studio-section compact">${rows.map(r=>`<a class="activity-line" href="${esc(r.href)}">
      ${icon(r.kind==='validation'?'training':'report')}<div><b>${esc(r.name)}</b>
      <small>${r.kind==='validation'?'训练验证':'评测实验'} · ${esc(r.info)} · ${date(r.time)}</small></div>
      ${r.label}${icon('right')}</a>`).join('')}</div>`:studioBlank('没有匹配的报告','调整筛选条件，或先完成一次训练或评测。','','report')}
  </div>`;
}

function usersPage(){
  const rows=(state.users||[]).map(user=>`<div class="studio-item">${icon('users')}
    <div><b>${esc(user.username)}</b><small>${user.admin?'工作区管理员 · 当前账号':'训练成员'}</small></div>
    <span class="badge ${user.active?'completed':'cancelled'}">${user.active?'启用中':'已停用'}</span>
    ${user.admin?action('修改密码','change-password','','btn small'):action(user.active?'停用':'启用',
      user.active?'studio-disable':'studio-enable',user.username,'btn small')}
  </div>`).join('');
  const add=state.training_enabled?action(icon('plus')+' 添加成员','studio-new-user','','btn primary'):'';
  return heading('用户管理','',add)+`<div class="studio">
    ${studioSection('工作区账号',rows||'正在读取账号…')}
    ${studioSection('权限说明',`<p>管理员可以管理全部训练记录、数据集、模型、调度和评测。</p>
      <p>训练成员可以使用共享算力，只能访问自己创建的训练数据和任务。停用账号立即撤销其登录，不会自动停止已提交的任务。</p>
      ${!state.training_enabled?trainingAlert():''}`)}
  </div>`;
}
function createTrainingUser(){
  modal('添加训练成员',`<form id="modal-form" class="studio-form" autocomplete="off">
    <label class="field">成员账号<input name="username" required minlength="2" maxlength="32" autocomplete="off"></label>
    <label class="field">初始密码<input name="password" required type="password" minlength="8" maxlength="128" autocomplete="new-password"></label>
    <label class="field">确认初始密码<input name="confirm" required type="password" autocomplete="new-password"></label>
    <p class="helper">请安全地交给成员，首次登录后可在账号菜单中修改密码。成员只能操作自己的训练资源。</p>
    ${formActions('添加成员')}</form>`);
  bindForm(async form=>{
    if(form.get('password')!==form.get('confirm'))throw Error('两次输入的密码不一致。');
    await api('/api/users/create',{username:form.get('username'),password:form.get('password')});
    toast('训练成员已添加');
  });
}
function platformSettingsPage(){
  return heading('系统设置')+`<div class="studio">
    ${studioSection('账号与安全',`<div class="studio-item">${icon('users')}
      <div><b>${esc(state.username)}</b><small>${state.admin?'工作区管理员':'训练成员'}</small></div>
      ${action('修改密码','change-password','','btn')}</div>`)}
    ${studioSection('外观',`<div class="studio-item"><span class="brand-symbol">${brandArt(identity.logo)}</span>
      <div><b>${esc(identity.name)}</b><small>名称和 Logo 保存在当前浏览器，对所有模块生效。</small></div>
      ${action('编辑外观','settings','','btn')}</div>`)}
    ${studioSection('服务状态',hardwareSummary(),studioLink('compute','查看算力'))}
  </div>`;
}
