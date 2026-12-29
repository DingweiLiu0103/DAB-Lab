// One row per batch. Metrics always belong to their own protocol.

const recordTypes={...arch,benchmark:'并发测试'};
const openGroups=new Set();
const home={architecture:'all',limit:15};
function groupRuns(items) {
  const groups=new Map();
  for(const e of items){
    const id=e.batch_id || e.id;
    if(!groups.has(id))groups.set(id,{id,title:e.batch_name || e.name,rows:[]});
    groups.get(id).rows.push(e);
  }
  for(const g of groups.values()){
    g.rows.sort((a,b)=>Object.keys(arch).indexOf(a.config.architecture)-Object.keys(arch).indexOf(b.config.architecture));
    g.status=['running','queued','interrupted','failed','cancelled','completed'].find(s=>g.rows.some(r=>r.status===s)) || g.rows[0].status;
    g.total=g.rows.reduce((n,e)=>n+e.total,0);
    g.done=g.rows.reduce((n,e)=>n+e.stats.completed,0);
    g.first=g.rows[0];
    g.official=g.first.grading_kind==='official-dab';
  }
  return [...groups.values()];
}
function deleteControl(rows){
  const busy=rows.some(r=>liveStatus(r.status));
  const label=busy?'取消并删除实验记录':rows.length>1?'删除这 '+rows.length+' 条实验记录':'删除实验记录';
  return `<button type="button" class="icon-button remove-run" data-action="delete-run" data-id="${esc(rows.map(r=>r.id).join(','))}" title="${label}" aria-label="${label} · ${esc(rows[0].name)}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/></svg></button>`;
}
function confirmDelete(ids){
  const rows=ids.map(id=>state.experiments.find(e=>e.id===id));
  if(rows.some(e=>!e))return toast('记录已变更，请刷新后重试');
  const active=rows.filter(e=>liveStatus(e.status)).sort((a,b)=>Number(a.status==='running')-Number(b.status==='running'));
  const label=active.length?'取消并删除':'确认删除';
  modal(active.length?'取消并删除实验':'删除实验记录',`<form id="modal-form" class="delete-form">
    <p>${active.length?'将先取消 '+active.length+' 条排队或运行中的实验，停止后再删除。':''}确认永久删除以下 ${rows.length} 条记录及其评测结果？</p>
    <ul>${rows.map(e=>`<li><strong>${esc(e.name)}</strong><div>${statusNames[e.status]} · ${esc(recordTypes[e.config.architecture])}${thinkingSuffix(e.config)} · ${date(e.created_at)}</div></li>`).join('')}</ul>
    <p>删除后无法恢复，引用这些结果的报告可能无法打开。模型连接和数据集会保留。</p>
    ${formActions(label).replace('>取消</button>','>返回</button>')}</form>`);
  $('#dialog [data-action=close]').focus();
  bindForm(async()=>{
    if(active.length){
      const button=$('.delete-form [type=submit]');
      button.textContent='正在取消…';
      for(const e of active){
        if(!e.cancel_requested)await api('/api/experiments/cancel',{id:e.id});
      }
      button.textContent='等待停止…';
      const until=Date.now()+15000;
      while(true){
        const latest=await api('/api/state');
        const selected=latest.experiments.filter(e=>ids.includes(e.id));
        if(selected.length!==ids.length)throw Error('实验记录已变更，请返回列表核对。');
        if(!selected.some(e=>liveStatus(e.status)))break;
        if(Date.now()>=until)throw Error('已请求取消，实验仍在停止中。尚未删除记录，请在实验停止后再删除。');
        await new Promise(resolve=>setTimeout(resolve,1000));
      }
      button.textContent='正在删除…';
    }
    const result=await api('/api/experiments/delete',{ids});
    toast('已删除 '+result.count+' 条实验记录');
  });
}
function replayControl(g) {
  const disabled=g.rows.some(e=>liveStatus(e.status));
  if(disabled)return '';
  return `<button class="row-replay icon-button" type="button" data-action="${g.first.batch_id?'replay-batch':'replay-single'}" data-id="${esc(g.id)}" aria-label="复跑 ${esc(g.title)}" title="复跑">${icon('replay')}</button>`;
}
function spotlight(g) {
  const first=g.first, models=first.models;
  if(first.grading_kind==='benchmark'){
    return `<section class="live-overview"><div class="live-title"><strong>${statusNames[first.status]}</strong>
      <span>${esc(g.title)}</span><a href="${reportHref(first)}">查看报告 ${icon('link')}</a></div>
      ${benchmarkProgress(first)}</section>`;
  }
  const singleModel=models.length===1;
  const modelNames=models.map(m=>[m.model||m.name,m.version].filter(Boolean).join(' · '));
  const info=singleModel ? esc(modelNames[0]) : models.length+' 个模型';
  const current=g.rows.find(e=>e.status==='running')||g.rows.find(e=>liveStatus(e.status))||first;
  const title=current.waiting_for?.length?'等待数据':current.status==='queued'?'等待运行':'当前运行';
  const source=g.official?'官方 DAB':first.grading_kind==='invoice'?'OCR · 发票识别':Object.hasOwn(first.stats.by_dataset||{},'demo-retail')?'管线自测':'自定义';
  const scale='<div class="trial-scale" aria-hidden="true"><i>0</i><i>25</i><i>50</i><i>75</i><i>100</i></div>';
  const points=g.rows.map(e=>{
    const {completed,passed,scored,seconds,pass1}=e.stats;
    const fraction=e.total?pct(completed/e.total):'—';
    const counts=fmt(completed)+' / '+fmt(e.total);
    const judged=scored?fmt(passed)+' / '+fmt(scored):'待评分';
    const avg=secondsText(completed && Number.isFinite(seconds)?seconds/completed:null);
    const status=e.waiting_for?.length?'等待数据':e.cancel_requested&&liveStatus(e.status)?'取消中':statusNames[e.status];
    return `<a class="bench-line" data-arch="${esc(e.config.architecture)}" href="#experiments/${esc(e.id)}">
      <div class="live-method"><strong>${recordTypes[e.config.architecture]}</strong><small>${esc(thinkingLabel(e.config))}</small></div>
      <div class="live-state" data-state="${esc(e.status)}">${status}</div>
      <div class="live-track">
        <div class="trial-plot">${scale}<progress aria-label="${recordTypes[e.config.architecture]} 运行进度" aria-valuetext="${counts} 次，${fraction}" value="${completed}" max="${e.total}"></progress></div>
        <div class="trial-value"><strong>${fraction}</strong><small>${counts}</small></div>
      </div>
      <div class="live-score" data-label="${singleModel?'Pass@1':'通过 / 已评分'}">${singleModel?`<strong>${scored?pct(pass1):'—'}</strong><small>${judged}</small>`:`<strong>${judged}</strong>`}</div>
      <div class="live-time">${avg}</div>${icon('right')}
    </a>`;
  }).join('');
  return `<section class="live-overview" aria-label="当前实验">
    <div class="live-title"><strong>${title}</strong><span>${esc(g.title)}</span><a href="${reportHref(first)}">查看报告 ${icon('link')}</a></div>
    <div class="live-info">${source} · 已运行 ${fmt(g.done)} / ${fmt(g.total)} 次 · 当前并发 ${fmt(current.active_count)} / ${current.config.concurrency||1}</div>
    <div class="live-columns" aria-hidden="true"><span>评测模型</span><span>架构 / 思考模式</span><span>状态</span>
      <div class="live-track"><div class="trial-axis">运行进度 (%)${scale}</div><div class="trial-value">完成率<small>已运行 / 计划</small></div></div>
      <span>${singleModel?'Pass@1 · 暂计<small>通过 / 已评分</small>':'通过 / 已评分'}</span><span>平均耗时</span></div>
    <div class="live-tree" role="group" aria-label="模型与评测架构">
      <div class="live-origin" title="${esc(modelNames.join(' / '))}">${icon('model')}<strong>${info}</strong></div>
      <div class="live-branches">${points}</div>
    </div>
  </section>`;
}
function rowsForGroup(g) {
  const e=g.first, batch=g.rows.length>1, open=openGroups.has(g.id);
  const modelNames=e.models.map(m=>modelLabel(m)).join(' / ');
  const report=reportHref(e);
  const tag=`<span class="source-tag ${g.official?'official':''}">${g.official?'DAB':e.grading_kind==='benchmark'?'并发测试':e.grading_kind==='invoice'?'OCR · 发票识别':Object.hasOwn(e.stats.by_dataset||{},'demo-retail')?'自测':'自定义'}</span>`;
  function result(r) {
    if(r.grading_kind==='benchmark'){
      const failed=r.stats.failed;
      return failed?`<span class="bench-warning">失败 ${fmt(failed)} 次</span>`:
        r.stats.completed?'成功 '+fmt(r.stats.success)+' 次':'—';
    }
    if(r.grading_kind==='invoice' && r.models.length===1){
      const fields=ocrListScores.get(r.id);
      return `<a href="#experiments/${esc(r.id)}" class="ocr-index">${fields?.scored?`<b>字段 ${pct(fields.rate)}</b>`:''}<span>整票 ${pct(r.stats.pass1)}</span></a>`;
    }
    if(r.models.length>1)return '<span class="muted">多模型</span>';
    const rate=r.stats.pass1;
    return `<strong class="pass-value">${pct(rate)}</strong>`+
      (Number.isFinite(rate)?`<meter aria-hidden="true" min="0" max="1" value="${rate}"></meter>`:'');
  }
  function expand(label,cls) {
    return `<button type="button" class="text-btn ${cls}" aria-expanded="${open}" data-action="expand-group" data-id="${esc(g.id)}">${label}</button>`;
  }
  const title = batch?expand(`${icon('right')}<span>${esc(g.title)}</span>`,'row-title fold-title'):`<a class="row-title" href="#experiments/${esc(e.id)}">${esc(g.title)}</a>`;
  const archCount=new Set(g.rows.map(r=>r.config.architecture)).size;
  const modes=new Set(g.rows.map(r=>r.config.thinking_mode||'default'));
  const label=e.grading_kind==='benchmark'?benchmarkRange(e.config.levels):(archCount>1?`${archCount} 种架构`:recordTypes[e.config.architecture])+
    (modes.size>1?' · 思考对比':thinkingSuffix(e.config));
  const mark=batch?expand(open?'收起成绩':'展开成绩','fold-score'):result(e);
  return `<tr class="group-line ${open?'expanded':''}">
    <td class="experiment-name">${title}<div class="subline">${e.diagnostic?'<span class="source-tag">诊断</span>':tag}${esc(modelNames)}</div></td>
    <td class="arch-cell" title="${archCount===1?esc(archHelp[e.config.architecture]):''}"${batch?'':` data-arch="${esc(e.config.architecture)}"`}>${icon(batch?'stack':e.grading_kind==='benchmark'?'report':e.config.architecture)}${label}</td>
    <td class="status-cell">${badge(g.status)}</td>
    <td class="progress-cell">${fmt(g.done)} <em>/</em> ${fmt(g.total)}${liveStatus(g.status)?`<progress max="${g.total}" value="${g.done}" aria-label="实验进度"></progress>`:''}</td>
    <td class="score-cell numeric">${mark}</td>
    <td class="created-cell">${date(e.created_at)}</td>
    <td class="op-cell"><div class="row-actions"><a href="${report}">报告${icon('link')}</a>${replayControl(g)}${deleteControl(g.rows)}</div></td>
    </tr>${batch && open?g.rows.map(r=>`<tr class="child-line" data-arch="${esc(r.config.architecture)}"><td class="child-name" title="${esc(archHelp[r.config.architecture])}"><a href="#experiments/${esc(r.id)}">${icon(r.config.architecture)}${arch[r.config.architecture]}${thinkingSuffix(r.config)}</a></td><td class="arch-cell">每题 ${r.config.repeats} 次</td><td class="status-cell">${badge(r.status)}</td><td class="progress-cell">${r.stats.completed} <em>/</em> ${r.total}</td><td class="numeric score-cell">${result(r)}</td><td class="created-cell">${Number.isFinite(r.stats.seconds)?'累计 '+secondsText(r.stats.seconds):'—'}</td><td class="op-cell numeric"><a href="#experiments/${esc(r.id)}">查看详情</a>${deleteControl([r])}</td></tr>`).join(''):''}`;
}
function experimentStarter(){
  const ready=state.models.filter(m=>m.has_key).length;
  const retail=state.datasets.some(d=>d.id==='demo-retail');
  const intro=!ready?'先连接一个模型。你也可以先用示例了解出题和评分流程。':
    retail?'用一道订单求和题熟悉评测流程。确认运行后才会调用模型，可能产生费用。':
      '选择题集和被测模型，在运行前核对预计调用量。';
  const start=!ready?action(icon('plus')+'配置第一个模型','add-model','','btn primary'):
    retail?action(icon('run')+'试跑一道示例题','quick-retail','','btn primary'):'';
  const cards=[
    ['models','model',ready?`已配置 ${fmt(ready)} 个模型，可检查连接`:'配置接口、密钥和计费单价'],
    ['datasets','book','导入表格、场景包或选用官方题库'],
    ['assistant','assistant','描述业务场景，生成可评分的题目']
  ];
  return `<section class="panel starter">
    <header><section><h2>开始第一次评测</h2><p>${intro}</p></section>${start}</header>
    <div>${cards.map(([id,symbol,desc])=>`<a href="#${id}">${icon(symbol)}<strong>${names[id]}</strong><span>${desc}</span></a>`).join('')}</div>
    <footer><span>无需密钥</span><a href="/demo" class="demo-link">查看示例报告 ${icon('arrow')}</a>
      ${action('创建示例草稿'+icon('arrow'),'sample-draft','','text-btn')}</footer>
  </section>`;
}

function experimentsPage() {
  const groups=groupRuns(state.experiments);
  const active=groups.find(g=>g.status==='running')||groups.find(g=>g.status==='queued');
  const keyword=ui.search.trim().toLowerCase();
  const candidates=home.architecture==='all'?groups:groupRuns(state.experiments.filter(e=>e.config.architecture===home.architecture));
  const matches=candidates.filter(g=>{
    const text=g.rows.map(e=>[e.name,e.batch_name,e.id,recordTypes[e.config.architecture],archHelp[e.config.architecture],e.config.architecture,...e.models.map(m=>modelLabel(m)+' '+m.model)].join(' ')).join(' ').toLowerCase();
    const byStatus=ui.filter==='all'||(ui.filter==='active'?liveStatus(g.status):ui.filter==='failed'?g.rows.some(e=>['failed','interrupted'].includes(e.status)||e.stats.failed>0||e.stats.scored>e.stats.passed):g.status===ui.filter);
    return text.includes(keyword) && byStatus;
  });
  const filtered=keyword || home.architecture!=='all' || ui.filter!=='all';
  const controls=action(projectLabel('多轮对话','Multi-turn dialogue'),'dialogues')+action(projectLabel('提示词版本','Prompt versions'),'prompt-versions')+(groups.some(g=>g.first.grading_kind!=='benchmark')?action(icon('compare')+'对比已有实验','compare-runs'):'')+action(icon('plus')+'新建实验','new','','btn primary');
  const pending=pendingRunIds().map(id=>`<div class="note warn">提交 ${id.slice(-8)} 尚未确认。
    ${action('查询原提交','lookup-run',id,'btn small')}
    ${action('隐藏提示','dismiss-run',id,'text-btn')}</div>`).join('');
  const headingHtml=heading('实验记录',controls)+pending+homeShortcuts(!groups.length)+'<div class="task-links">'+taskLinks()+'</div>';
  if(!groups.length)return headingHtml+experimentStarter();
  const timeColumn=matches.some(g=>g.rows.length>1 && openGroups.has(g.id))?'创建 / 耗时':'创建时间';
  const labels=[['all','全部 '+groups.length],['active','进行中'],['completed','已完成'],['failed','有失败项']];
  return headingHtml+(active && !filtered?spotlight(active):'')+`<section class="panel records">
    <div class="filters">
      ${filterButtons(labels,ui.filter,'filter')}
      <div class="record-tools">
      <select aria-label="筛选类型" id="arch-filter">${Object.entries({all:'全部类型',...recordTypes}).map(([id,label])=>`<option title="${esc(archHelp[id])}" value="${id}" ${id===home.architecture?'selected':''}>${label}</option>`).join('')}</select>
      <label class="search-box">${icon('search')}<input id="experiment-search" type="search" placeholder="搜索实验或模型" aria-label="搜索实验或模型" value="${esc(ui.search)}"></label>
      </div>
    </div>
    ${filtered && matches.length?`<div class="match-count" role="status">找到 ${matches.length} 组实验${action('清除筛选','clear-filters','','text-btn')}</div>`:''}
    ${matches.length?`<div class="table-wrap"><table class="home-table" aria-label="实验记录"><thead><tr><th>实验名称</th><th>架构 / 并发</th><th>状态</th><th>已运行 / 计划</th><th class="numeric">${matches.some(g=>g.first.grading_kind==='benchmark')?'实验结果':matches.some(g=>g.first.grading_kind==='invoice')?'准确率 / Pass@1':'Pass@1'}</th><th>${timeColumn}</th><th class="numeric">操作</th></tr></thead>
    <tbody>${matches.slice(0,home.limit).map(rowsForGroup).join('')}</tbody></table></div>`:empty('没有匹配的记录','请尝试其他关键词或筛选条件。',action('清除筛选','clear-filters','','btn small'))}
    ${matches.length>home.limit?`<div class="table-foot">已显示 ${home.limit} / ${matches.length} 组${action('加载更多','more-records','','text-btn')}</div>`:''}
  </section>`;
}
