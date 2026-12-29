function overviewStat(href,value,label){
  return `<a href="#${href}" class="overview-stat"><span>${label}</span><b>${fmt(value)}</b></a>`;
}
function recentWork(groups,training){
  const runs=groups.map(g=>{
    const live=g.rows.find(r=>liveStatus(r.status));
    return {time:Date.parse(g.first.created_at),name:g.title,category:'评测',
      info:`${g.rows.length} 组配置 · ${fmt(g.done)} / ${fmt(g.total)} 次试验`,
      label:badge(g.status),href:live?'#experiments/'+encodeURIComponent(live.id):reportHref(g.first)};
  });
  const jobs=training.jobs.map(j=>({time:j.created*1000,name:j.config.name,category:'训练',info:algorithmName(j),
    label:trainingBadge(j),href:'#jobs/'+j.id}));
  const recent=[...runs,...jobs].sort((a,b)=>b.time-a.time).slice(0,6);
  if(!recent.length)return `<div class="recent-empty">
    ${icon('jobs')}<b>暂无任务记录</b>
    <p>新建${!state.can_evaluate?'训练':training.enabled?'训练或实验':'实验'}后，可在这里查看进度和结果。</p>
    <div>${training.enabled?action('查看训练步骤','guide-topic','training','text-btn'):''}
      ${state.can_evaluate?'<a href="/demo" class="text-btn">查看示例报告</a>':''}</div>
  </div>`;
  return `<div class="recent-head"><span>任务名称</span><span>类型</span><span>创建时间</span><span>状态</span></div>`+
    recent.map(item=>`<a class="recent-row" href="${esc(item.href)}">
      <div><b title="${esc(item.name)}">${esc(item.name)}</b><small>${esc(item.info)}</small></div>
      <span>${item.category}</span><span>${date(item.time)}</span>${item.label}</a>`).join('');
}
function overviewPage(){
  const t=state.training,groups=groupRuns(state.experiments);
  const active=activeTrainingJobs().length;
  const completed=t.jobs.filter(j=>j.status==='done').length;
  const evaluating=groups.filter(g=>liveStatus(g.status)).length;
  const developed=overviewStat('jobs',active,'进行中训练')+overviewStat('registry',completed,'已训练模型');
  const assessed=state.can_evaluate?
    overviewStat('experiments',groups.length,'评测实验')+
    overviewStat('models',state.models.filter(m=>m.has_key).length,'已配置连接'):
    overviewStat('training-data',t.datasets.length,'已存数据集')+overviewStat('jobs',t.jobs.length,'训练任务');
  const controls=(t.enabled?trainingLink():studioLink('training','新建训练','','btn'))+
    (state.can_evaluate?action(icon('plus')+'新建实验','new','',t.enabled?'btn':'btn primary'):'');
  const shortcuts=['algorithms','automl',...(state.can_evaluate?['reports']:[])];
  return heading(names.home,controls)+`<div class="studio overview">
    <div class="overview-stats">${developed}${assessed}</div>
    ${t.unavailable?trainingAlert():''}
    <div class="overview-body">
      <section>
        <div class="studio-section-head"><h2>最近任务</h2>${studioLink('jobs','训练任务','')}
          ${state.can_evaluate?studioLink('experiments','实验记录',''):''}</div>
        ${recentWork(groups,t)}
      </section>
      <aside>
        <section>
          <div class="studio-section-head"><h2>算力概览</h2>${studioLink('compute','详情','right')}</div>
          ${hardwareSummary()}
          <div class="device-footer">排队训练 <b>${fmt(t.waiting)}</b>
            ${state.can_evaluate?`<span>进行中评测 <b>${evaluating}</b></span>`:''}</div>
        </section>
        <div class="overview-tools"><h2>常用工具</h2>
          <dab-project-entry shortcut hidden translate="no"></dab-project-entry>
          ${shortcuts.map(page=>`<a href="#${page}">${icon(navGlyphs[page]||page)}${names[page]}${icon('right')}</a>`).join('')}
          ${action(icon('guide')+'使用引导'+icon('right'),'guide-center','','text-btn')}
        </div>
      </aside>
    </div>
  </div>`;
}
function reportIndexPage(){
  const key=platformFilters.status,extra=state.reportIndex,t=projectLabel;
  const retests=new Set(extra?.retests);
  const types={evaluation:'评测实验',validation:'训练验证',assessment:t('独立测试','Independent tests'),
    retest:t('补题复测','Retests'),benchmark:t('并发压测','Load tests')};
  const experiments=groupRuns(state.experiments).filter(g=>g.done>0||!liveStatus(g.status))
    .map(g=>({time:Date.parse(g.first.created_at),kind:g.first.grading_kind==='benchmark'?'benchmark':
      g.rows.some(e=>retests.has(e.id))?'retest':'evaluation',name:g.title,href:reportHref(g.first),
      asset:'experiment',id:g.rows.find(e=>!liveStatus(e.status))?.id,
      info:g.first.grading_kind==='benchmark'?'并发性能测试':`${g.rows.length} 组配置 · ${fmt(g.done)} 次试验`,
      label:badge(g.status)}));
  const trained=state.training.jobs.filter(j=>j.status==='done').map(j=>({
    time:(j.finished||j.created)*1000,kind:'validation',name:j.config.name,href:'#validation/'+j.id,
    asset:'weights',id:j.id,owner:j.owner,
    info:algorithmName(j)+' · '+modelScore(j),label:trainingBadge(j)
  }));
  const tests=(extra?.assessments||[]).map(r=>({
    time:r.created*1000,kind:'assessment',name:r.name,asset:'assessment',id:r.id,owner:r.owner,
    info:fmt(r.samples)+' · '+(r.data_sha256?.slice(0,12)||'—'),label:badge('completed')
  }));
  const offline=(extra?.sft||[]).map(r=>({
    time:Date.parse(r.changed),kind:'sft',name:'LoRA · '+r.id.slice(0,12),href:'#report/sft/'+r.id,
    info:t('基座','Base')+' '+r.base+'/'+r.count+' · '+t('适配器','Adapter')+' '+r.adapted+'/'+r.count+' · '+r.adapter.slice(0,12),
    label:badge('completed')
  }));
  if(offline.length)types.sft=t('LoRA 微调','LoRA');
  const rows=[...experiments,...trained,...tests,...offline].filter(r=>(key==='all'||key===r.kind)&&matchesText(r.name,r.info))
    .sort((a,b)=>b.time-a.time);
  const filters=platformFilter([['all','全部'],...Object.entries(types)],'搜索报告');
  const demo='<a class="btn" href="/demo">查看示例报告</a>';
  function line(r){
    const text=`${icon(r.kind==='validation'?'training':'report')}<div><b>${esc(r.name)}</b>
      <small>${types[r.kind]} · ${esc(r.info)} · ${date(r.time)}</small></div>${r.label}${icon('right')}`;
    const open=r.href?`<a class="activity-line" href="${esc(r.href)}">${text}</a>`:
      action(text,'studio-assessments',r.id,'activity-line');
    const trace=extra?.enabled&&!r.owner&&r.id?`<button class="text-btn" data-action="studio-trace" data-kind="${r.asset}" data-id="${esc(r.id)}">${t('查来源','Sources')}</button>`:'';
    return `<div class="report-entry">${open}${trace}</div>`;
  }
  return heading(names.reports,demo)+`<div class="studio">${filters}
    ${extra===null?`<p class="note warn">${t('独立测试与来源读取失败，请刷新。','Could not load test reports and sources. Reload to try again.')}</p>`:''}
    ${rows.length?`<div class="studio-section compact">${rows.map(line).join('')}</div>`:studioBlank('没有匹配的报告','调整筛选条件，或先完成一次训练或评测。','','report')}
  </div>`;
}

function usersPage(){
  const rows=(state.users||[]).map(user=>`<div class="studio-item">${icon('users')}
    <div><b translate="no">${esc(user.username)}</b><small>${user.admin?'工作区管理员 · 当前账号':'训练成员'}</small></div>
    <span class="badge ${user.active?'completed':'cancelled'}">${user.active?'启用中':'已停用'}</span>
    ${user.admin?action('修改密码','change-password','','btn small'):action(user.active?'停用':'启用',
      user.active?'studio-disable':'studio-enable',user.username,'btn small')}
  </div>`).join('');
  const add=state.training_enabled?action(icon('plus')+' 添加成员','studio-new-user','','btn primary'):'';
  return heading('用户管理',add)+`<div class="studio">
    ${studioSection('工作区账号',rows||'正在读取账号…')}
    ${studioSection('权限说明',`<p>管理员可以管理全部训练记录、数据集、模型、调度和评测。</p>
      <p>${projectLabel('成员默认访问自己的训练资源。启用项目空间后，可在系统设置中授权团队协作。停用账号会立即退出登录，个人任务仍会继续，团队任务可能停止。','Members start with their own training resources. When projects are enabled, grant team access in Settings. Disabling an account ends its sessions. Personal jobs continue, but team jobs may stop.')}</p>
      ${!state.training_enabled?trainingAlert():''}`)}
  </div>`;
}
function createTrainingUser(){
  modal('添加训练成员',`<form id="modal-form" class="studio-form" autocomplete="off">
    <label class="field">成员账号<input name="username" required minlength="2" maxlength="32" autocomplete="off"></label>
    <label class="field">初始密码<input name="password" required type="password" minlength="8" maxlength="128" autocomplete="new-password"></label>
    <label class="field">确认初始密码<input name="confirm" required type="password" autocomplete="new-password"></label>
    <p class="helper">${projectLabel('请安全地交给成员。成员登录后可在账号菜单中修改密码，团队项目权限需另行授予。','Share the password securely. Members can change it in the account menu after signing in. Grant team access separately.')}</p>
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
      <div><b translate="no">${esc(state.username)}</b><small>${state.admin?'工作区管理员':'训练成员'}</small></div>
      ${action('修改密码','change-password','','btn')}</div>`)}
    <dab-project-entry hidden translate="no"></dab-project-entry>
    ${studioSection('语言 / Language','<button type="button" class="language-switch" translate="no" lang="en" aria-label="Switch to English">English</button>')}
    ${studioSection('外观',`<div class="studio-item"><span class="brand-symbol">${brandArt(identity.logo)}</span>
      <div><b translate="no">${esc(identity.name)}</b><small>名称和 Logo 保存在当前浏览器，对所有模块生效。</small></div>
      ${action('编辑外观','settings','','btn')}</div>`)}
    ${studioSection('服务状态',hardwareSummary(),studioLink('compute','查看算力'))}
  </div>`;
}
