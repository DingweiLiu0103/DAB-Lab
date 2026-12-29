// Workspace identity. Only normalized PNG pixels and plain text are persisted.
const BRAND_DEFAULT = Object.freeze({name:'DataForge', logo:''});
const BRAND_KEY = 'dab-lab.identity.v1';
const DEFAULT_SYMBOL = '<img src="/logo.png" alt="">';
let identity=BRAND_DEFAULT;
function savedIdentity() {
  try {
    const raw=JSON.parse(localStorage.getItem(BRAND_KEY));
    if(typeof raw?.name==='string' && raw.name.trim() && raw.name.length<=32) {
      return {name:raw.name.trim(),logo:typeof raw.logo==='string' && raw.logo.length<250000 &&
        /^data:image\/png;base64,[A-Za-z0-9+/]+={0,2}$/.test(raw.logo)?raw.logo:''};
    }
  } catch { /* Allow private windows and blocked storage to use the built-in name. */ }
  return BRAND_DEFAULT;
}
function brandArt(logo) {return logo?`<img alt="" src="${esc(logo)}">`:DEFAULT_SYMBOL;}
function updateTitle() {
  document.title=identity.name+' · '+(route.id && detail?detail.name:names[route.page]);
}
function applyIdentity(next) {
  identity=next;
  $('.brand-name').textContent=identity.name.replace(/\s+benchmark$/i,'');
  const latin=/^[\x20-\x7e]+$/.test(identity.name);
  $('.brand-name').classList.toggle('latin-title',latin);
  $('.brand-name').classList.toggle('long-title',identity.name.length>(latin?13:8));
  $('.brand').title=identity.name;
  $('.brand').setAttribute('aria-label',identity.name);
  $('.brand-symbol').innerHTML=brandArt(identity.logo);
  const favicon=$('#brand-icon');
  favicon.type='image/png';
  favicon.href=identity.logo || '/logo.png';
  updateTitle();
  if(route.page==='settings' && state.username)render();
}
async function readLogo(file) {
  if(!['image/png','image/jpeg','image/webp'].includes(file.type)) throw Error('请选择 PNG、JPG 或 WebP 图片。');
  if(!file.size || file.size>2*1024*1024) throw Error('图片需要小于或等于 2 MB，且内容不能为空。');
  const bitmap=await createImageBitmap(file).catch(()=>{throw Error('无法读取这张图片，请更换文件。');});
  try {
    if(!bitmap.width || !bitmap.height || bitmap.width*bitmap.height>24000000) throw Error('图片尺寸不合适，请使用 2400 万像素以内的图片。');
    const canvas=document.createElement('canvas');
    const scale=160/Math.max(bitmap.width,bitmap.height);
    canvas.height=canvas.width=160;
    const ctx=canvas.getContext('2d');
    ctx.imageSmoothingQuality='high';
    const w=bitmap.width*scale, h=bitmap.height*scale;
    ctx.drawImage(bitmap,(160-w)/2,(160-h)/2,w,h);
    return canvas.toDataURL('image/png');
  } finally {bitmap.close();}
}
function changePassword() {
  modal('修改密码',`<form id="modal-form" class="password-form">
    <input name="username" hidden autocomplete="username" value="${esc(state.username)}">
    <label class="field">当前密码<input type="password" name="password" autocomplete="current-password" maxlength="128" required></label>
    <label class="field">新密码<input type="password" name="new_password" autocomplete="new-password" minlength="8" maxlength="128" required></label>
    <label class="field">确认新密码<input type="password" name="confirm" autocomplete="new-password" maxlength="128" required></label>
    <p class="helper">密码需为 8–128 个字符。修改后其他登录会话将失效。</p>
    ${formActions('保存新密码')}</form>`);
  bindForm(async f=>{
    if(f.get('new_password')!==f.get('confirm'))throw Error('两次输入的新密码不一致。');
    await api('/api/auth/password',{password:f.get('password'),new_password:f.get('new_password')});
    toast('密码已修改');
  });
}
function settingsForm() {
  modal('系统设置',`<form id="modal-form" class="identity-form">
    <div class="preview-title">导航栏预览</div>
    <div class="brand-preview"><span class="brand-symbol"></span><span class="brand-wordmark"><strong></strong></span></div>
    <label class="field"><span>系统名称</span><input name="brand_name" required maxlength="32" autocomplete="off" placeholder="输入系统名称" value="${esc(identity.name)}"></label>
    <div class="form-section">系统 Logo</div>
    <div class="logo-drop">
      <input id="logo-file" type="file" accept="image/png,image/jpeg,image/webp" hidden>
      <div id="logo-sample" aria-hidden="true"></div><div class="upload-copy">
      <button class="text-btn" id="logo-select" type="button">选择图片</button><span> 或拖放到这里</span>
      <small>PNG、JPG 或 WebP，最大 2 MB，建议用正方形图片</small></div>
      <button id="logo-clear" class="text-btn" type="button">移除</button>
    </div>
    <div class="helper">名称和图标保存在当前浏览器，应用于本站导航和浏览器标签页。</div>
    ${formActions('保存设置','<button type="button" id="brand-reset" class="text-btn">恢复默认</button>')}
  </form>`);
  const form=$('#modal-form'), input=form.elements.brand_name, drop=$('.logo-drop'), file=$('#logo-file');
  const err=$('#form-error'), save=form.querySelector('[type=submit]');
  let draft=identity.logo, generation=0, loading=false;
  const preview=()=>{
    $('.brand-preview strong').textContent=(input.value.trim()||BRAND_DEFAULT.name).replace(/\s+benchmark$/i,'');
    $('.brand-preview .brand-symbol').innerHTML=brandArt(draft);
    $('#logo-sample').innerHTML=brandArt(draft);
    $('#logo-clear').hidden=!draft;
    $('#logo-select').textContent=loading?'读取中…':draft?'更换图片':'选择图片';
    save.disabled=loading || !input.value.trim();
  };
  const read=async candidate=>{
    if(!candidate) return;
    const ticket=++generation;
    loading=true;err.textContent='';preview();
    try {
      const logo=await readLogo(candidate);
      if(ticket===generation) draft=logo;
    } catch(e) {if(ticket===generation) err.textContent=e.message;}
    finally {
      if(ticket===generation && form.isConnected){loading=false;file.value='';preview();}
    }
  };
  input.addEventListener('input',preview);
  $('#logo-select').onclick=()=>file.click();
  file.onchange=()=>read(file.files[0]);
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('dragging');};
  drop.ondragleave=()=>drop.classList.remove('dragging');
  drop.ondrop=e=>{e.preventDefault();drop.classList.remove('dragging');read(e.dataTransfer.files[0]);};
  const clear=()=>{generation++;loading=false;draft='';file.value='';err.textContent='';preview();};
  $('#logo-clear').onclick=clear;
  $('#brand-reset').onclick=()=>{input.value=BRAND_DEFAULT.name;clear();};
  form.addEventListener('submit',event=>{
    event.preventDefault();
    if(loading || !input.value.trim())return;
    const next={name:input.value.trim(),logo:draft};
    try { localStorage.setItem(BRAND_KEY,JSON.stringify(next)); }
    catch {err.textContent='浏览器无法保存设置，请检查本站存储空间或权限。';return;}
    applyIdentity(next);closeModal();toast('系统设置已保存');
  });
  preview();
}

function protocolPage() {
  return heading('评测说明','<a class="btn" href="/demo">查看示例报告</a>') + `<div class="protocol">
    <details open data-preserve="protocol-scoring"><summary>评分与选型</summary><div class="protocol-content"><ul>
      <li>Pass@1 先计算每题多次运行的成功率，再对数据集内题目平均，最后对数据集等权平均。Pass@k 是无放回抽取 k 次后至少通过一次的估计概率。</li>
      <li>运行失败计错。取消、缺少答案和判分异常不计入分母。未完成实验的结果为临时值。</li>
      <li>重复一致率衡量同一题两次运行的通过判定是否相同。持续答错也会得到高一致率。</li>
      <li>同组实验的架构、参数、题目和协议需一致。配对差值为候选模型减去基线，只比较相同题目和重复编号。</li>
      <li>按数据集分层对配对题目重采样 2,000 次，计算 95% 区间。任一数据集不足两道配对题时不显示区间。各项比较未校正多重比较。</li>
      <li>本地选型建议至少使用 10 道配对题，每题重复至少 5 次。请结合成本、耗时与工具错误率判断。</li>
    </ul></div></details>
    <details data-preserve="protocol-architecture"><summary>架构与工具</summary><div class="protocol-content"><ul>
      <li><b>Single-Pass SQL</b> 预先提供表结构，一次生成、一次执行，不修复。不支持 MongoDB。</li>
      <li><b>ReAct</b> 使用工具查询数据，默认按单题时间限制运行。提交答案后提前结束。还可指定轮数上限，时间或轮数先到即停止。</li>
      <li><b>Plan-and-Execute</b> 先规划一次，再执行 ReAct 循环。规划耗时和 token 计入预算，规划步骤不占执行轮数。</li>
      <li><b>Direct LLM</b> 每份发票一次请求，按顺序发送全部页面，不调用工具。所有评分字段均匹配才算通过。可导入自己的 PDF 或图片，使用 Excel、JSON 或手填答案，按文本、金额、日期判分。请求失败时停止并排除该次评分。</li>
      <li><b>Python 沙箱</b> ${state.capabilities?.python?'可在运行参数中启用，仅用于 ReAct 和 Plan-and-Execute。':'当前不可用。'} ${esc(state.capabilities?.python_runtime)}</li>
    </ul></div></details>
    <details data-preserve="protocol-runtime"><summary>复现与运行限制</summary><div class="protocol-content"><p>实验保留模型配置、提示、工具、参数、题目、评分答案及数据指纹。外部数据库需自行固定快照。温度为 0 也无法保证完全确定。</p><p>查询只读，最多返回 200 行。token 以接口返回值为准，未配置单价时不估算费用。服务重启后，可在中断实验的详情页继续运行。</p></div></details>
    <details data-preserve="protocol-dab"><summary>官方 DAB 对齐范围</summary><div class="protocol-content"><p>官方题库锁定 GitHub 提交 <code>${esc(state.official_dab?.commit || '未知')}</code>。榜单题集为 12 组 54 题，仓库全题集为 17 组 104 题。可从双库 6 题或文件型 17 题试跑。含 Single-Pass SQL 时，榜单和仓库可选范围分别为 43 和 53 题。可用范围请查看<a href="#datasets">${names.datasets}</a>。</p><p>官方题目由固定版本的官方验证器评分，答案和验证器不进入模型提示。部分题目另做严格复核，结果仅供参考。严格复核只接受单值，附加说明、单位或输出对象可能导致分歧。自定义数据按数字容差、文本或集合匹配评分，与官方数据分开运行。</p><p>本工作台使用自定义 Agent 架构。部分题目和单次运行只说明对应样本的表现，不能直接与完整 DAB 榜单比较。Retail 仅用于自测。</p></div></details>
  </div>`;
}

// Preserve the user's focus, expanded rows and scroll positions during a data refresh.
function paint(html, force = false) {
  if (!route.demo && ['8767','8768'].includes(location.port) && state?.datasets && !state.datasets.some(d=>d.source==='invoice')) {
    const page=route.page==='datasets'?'datasets':'experiments';
    html='<div class="note">当前为旧版，保留早期实验记录。<a href="http://127.0.0.1:8770/#'+page+'">打开新版，使用发票识别和官方题库 →</a></div>'+html;
  }
  if (!force && lastView === html) return;
  const main = $('#main'), active = document.activeElement;
  const samePage=!!lastView;
  const focus = samePage && main.contains(active) ? {
    id:active.id, start:active.selectionStart, end:active.selectionEnd,
    action:active.dataset.action, key:active.dataset.id, href:active.getAttribute('href'),
    section:active.matches('summary')?active.parentElement.dataset.preserve:null
  } : null;
  const expanded = new Map($$('#main details[data-preserve]').map(d => [d.dataset.preserve,d.open]));
  const scrollable = '#main .table-wrap, #main .sweep-table, #main pre';
  const scrolls = samePage?$$(scrollable).map(el => [el.scrollLeft,el.scrollTop]):[];
  const y = samePage?window.scrollY:0;
  if(main.querySelector('.assistant-panel'))disposeAssistant();
  main.querySelector('#training-form')?.network?.dispose();
  main.querySelector('#ops')?.dispose?.();
  main.querySelector('#etl')?.dispose?.();
  main.innerHTML = html; lastView = html;
  if(route.page==='datasets')draftFilter();
  const search=main.querySelector('#ds-search')||main.querySelector('input[type=search]');
  if(search){
    search.setAttribute('aria-keyshortcuts','Control+k Meta+k');
    search.title='搜索当前页面（Ctrl + K 或 ⌘ K）';
    if(search.closest('.search-box,.ds-search')){
      const hint=document.createElement('kbd');
      hint.textContent=/Mac|iPhone|iPad/.test(navigator.platform)?'⌘ K':'Ctrl K';
      hint.setAttribute('aria-hidden','true');
      search.after(hint);
    }
  }
  $$('#main details[data-preserve]').forEach(d => {if (expanded.has(d.dataset.preserve)) d.open = expanded.get(d.dataset.preserve);});
  $$(scrollable).forEach((el,i) => {if(scrolls[i]) {el.scrollLeft=scrolls[i][0];el.scrollTop=scrolls[i][1];}});
  if (focus) {
    let el;
    if(focus.id)el=document.getElementById(focus.id);
    else if(focus.action){
      const actions=$$('#main [data-action]').filter(el=>el.dataset.action===focus.action && el.dataset.id===focus.key);
      el=actions.find(el=>el.className===active.className)||actions[0];
    }
    else if(focus.href)el=$$('#main a').find(a=>a.getAttribute('href')===focus.href);
    else if(focus.section)el=$$('#main details[data-preserve]').find(d=>d.dataset.preserve===focus.section)?.querySelector('summary');
    el?.focus({preventScroll:true});
    if (el?.setSelectionRange && focus.start != null) el.setSelectionRange(focus.start,focus.end);
  }
  window.scrollTo({top:y,behavior:'instant'});
}
function render(force = false) {
  if(route.demo)return paint(reportsPage(),force);
  updateTitle();
  renderRail();
  const navPage=route.page==='report'?'reports':route.page==='validation'?(state.can_evaluate?'reports':'registry'):route.page;
  $('#main').classList.toggle('index-page',!route.id && route.page!=='report');
  for(const link of $$('[data-nav]')){
    const selected=link.dataset.nav===navPage;
    if(link.classList.contains('active')===selected)continue;
    link.classList.toggle('active',selected);
    if(selected){
      link.setAttribute('aria-current','page');
      revealNavPage(link);
    }else link.removeAttribute('aria-current');
  }
  if(!state.username)return;
  if(!canVisit(route.page,state)){
    paint(empty('当前账号无权访问此页面','请从侧栏选择可用功能。','<a href="#home">返回工作台</a>'));
    return;
  }
  if(Object.hasOwn(platformPages,route.page)){
    paint(platformPages[route.page](),force);
    if(route.trainingOptions)syncTrainingForm();
    if(route.page==='workbench')syncWorkbench();
    if(route.page==='etl')syncEtl();
    if(route.page==='automl')syncAutoML();
    if(route.page==='operations')syncOperations();
    return;
  }
  if(route.page==='assistant'){
    paint(assistantPage(),force);
    updateAssistant();
    return;
  }
  if (route.id) {if(detail?.id === route.id) paint(detailPage(detail,comparison),force);return;}
  paint(route.page === 'report' ? reportsPage() : route.page === 'models' ? modelsPage() : route.page === 'datasets' ? datasetsPage() : route.page === 'protocol' ? protocolPage() : experimentsPage(),force);
}
async function loadExperimentProgress(id){
  const previous=detail?.id===id?detail:null;
  const query=new URLSearchParams();
  if(previous&&previous.grading_kind!=='benchmark')query.set('seen',previous.results.length);
  if(ui.detailTab==='logs'&&!previous?.results.some(r=>r.id===ui.selectedLog))query.set('logs','1');
  const response=await api('/api/experiments/'+encodeURIComponent(id)+'/progress?'+query);
  const {experiment,offset}=response;
  if(offset==null)return [experiment,response.comparison||null];
  if(offset!==previous?.results.length)throw Error('结果位置已变化，请刷新实验。');
  const {manifest,models,config,question_scope,performance}=previous;
  const results=experiment.results?previous.results.concat(experiment.results):previous.results;
  return [{manifest,models,config,question_scope,performance,...experiment,results},response.comparison??comparison];
}
async function refresh() {
  if (refreshing) { refreshPending=true; return; }
  refreshing=true;
  const requested = route;
  try {
    const next=await loadWorkspace(requested);
    if(requested!==route||locking)return;
    if(!canVisit(requested.page,next)){
      history.replaceState(null,'','#home');
      route=readRoute();
      refreshPending=true;
      return;
    }
    let result = null;
    if (requested.id) result=await loadExperimentProgress(requested.id);
    if (requested.reportKey) await loadReport(next, requested);
    if (requested.page==='assistant'&&!assistantStream) await fetchAssistant();
    if (requested.page==='experiments'&&!requested.id)loadOcrList(next).then(updated=>{
      if(updated&&route.page==='experiments'&&!route.id&&!$('#dialog').open)render();
    }).catch(()=>{});
    if(requested!==route)return;
    state=next;
    const account=$('#account-name');
    account.textContent=state.username||'';
    const userButton=$('.account-menu summary');
    userButton.setAttribute('aria-label',state.username?state.username+' 的账号菜单':'账号菜单');
    syncWorkspaceNav();
    if (result) [detail,comparison]=result;
    $('#sync-state').classList.remove('error');
    trackRuns();
    if (!$('#dialog').open){
      const afterPaint=readBookmark();
      render();
      afterPaint?.();
    }
    welcomeNewUser();
  } catch (e) {
    if (requested!==route) return;
    if(!$('#sync-state').classList.contains('error') && lastView && !lastView.includes('class="loading"')){
      toast('数据更新失败，已保留当前内容。稍后将自动重试。');
    }
    $('#sync-state').textContent='更新失败，正在重试';$('#sync-state').classList.add('error');
    if (!lastView || lastView.includes('class="loading"')) paint(empty('暂时无法加载',e.message,action('重试','refresh')));
  } finally {refreshing=false;if(refreshPending){refreshPending=false;refresh();}}
}
// Return to the same part of a long list after inspecting a run or a report.
let listPosition=null;
function routeChanged(event) {
  if(route.page==='etl'&&!canLeaveEtl()){
    history.replaceState(history.state,'',event?.oldURL||'#etl');
    return;
  }
  restoreReading=false;
  if ($('#dialog').open && !modalBusy) closeModal();
  const next=readRoute();
  const fromList=route.page==='experiments'&&!route.id;
  const toList=next.page==='experiments'&&!next.id;
  if(fromList && (next.id||next.page==='report')){
    const active=document.activeElement;
    listPosition={top:window.scrollY,href:active.closest('.home-table')?active.getAttribute('href'):null};
  }else if(!next.id && next.page!=='report' && !toList)listPosition=null;
  Object.assign(ocrState,{filter:'all',query:'',field:''});
  if(next.id!==route.id){detail=null;comparison=null;selectedTrace=null;ui.detailTab='results';ui.resultFilter='all';ui.resultSearch='';ui.selectedLog='';}
  if (next.reportKey!==route.reportKey) resetReport();
  if(route.page!==next.page)clearPlatformFilters();
  // Both routes use the same live form, including the file input. Never serialize it.
  const switchEditor=route.trainingOptions&&next.trainingOptions&&route.page!==next.page&&
    trainingAlgorithms[$('#train-algorithm')?.value]?.editable&&
    (!next.trainingOptions.size||next.trainingOptions.toString()===$('#training-form')?.dataset.options);
  if(!switchEditor)lastView='';
  route=next;
  if(route.id) paint('<div class="loading">正在加载实验…</div>');
  else if(route.jobId&&!state.training?.jobs.some(j=>j.id===route.jobId))paint('<div class="loading">正在读取任务…</div>');
  else render();
  const previous=toList?listPosition:null;
  if(toList)listPosition=null;
  window.scrollTo({top:previous?.top||0,behavior:'instant'});
  const target=previous?.href && $$('.home-table a').find(a=>a.getAttribute('href')===previous.href);
  (target||$('#main')).focus({preventScroll:true});refresh();
}

let railMarkup='';
function renderRail(){
  updateAssistantBadge(state.agent_pending||0);
  const query=$('#rail-query').value.trim().toLowerCase();
  const groups=groupRuns(state.experiments).filter(g=>!query||g.title.toLowerCase().includes(query));
  const now=new Date();
  const today=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime();
  let last='',html='';
  for(const g of query?groups:groups.slice(0,30)){
    const day=new Date(g.first.created_at).getTime();
    const label=day>=today?'今天':day>=today-86400000?'昨天':'更早之前';
    if(label!==last)html+=`<small>${label}</small>`;
    last=label;
    const live=g.rows.find(e=>liveStatus(e.status));
    const href=live?'#experiments/'+encodeURIComponent(live.id):reportHref(g.first);
    const current=route.batchId===g.id||g.rows.some(e=>e.id===route.id||route.ids?.length===1&&route.ids[0]===e.id);
    html+=`<a href="${esc(href)}" title="${esc(g.title)} · ${date(g.first.created_at)}" ${current?'aria-current="page"':''}>${icon(live?'run':'report')}<span>${esc(g.title)}</span></a>`;
  }
  if(!html)html=query?'<small>没有匹配的实验</small>':'<small>暂无实验</small>';
  if(railMarkup!==html){$('#rail-list').innerHTML=html;railMarkup=html;}
}
function compactNav(){
  return !smallScreen.matches&&document.body.classList.contains('rail-closed');
}
let navTimer,navPinned=false;
function showNavGroup(group,pinned=false){
  clearTimeout(navTimer);
  navPinned=pinned;
  for(const button of $$('#workspace-nav .nav-caption')){
    const open=button.parentElement===group;
    const panel=button.nextElementSibling;
    if(panel.hidden===!open)continue;
    button.setAttribute('aria-expanded',String(open));
    panel.hidden=!open;
    if(open&&compactNav()){
      const top=button.getBoundingClientRect().top;
      panel.style.top=Math.max(8,Math.min(top,innerHeight-panel.offsetHeight-8))+'px';
    }
  }
}
function revealNavPage(link){
  const group=link?.closest('.nav-group');
  showNavGroup(compactNav()?null:group);
  const target=compactNav()&&group?group.querySelector('.nav-caption'):link;
  if(target&&!smallScreen.matches)target.scrollIntoView({block:'nearest',behavior:'instant'});
}
function bindNavGroups(){
  const nav=$('#workspace-nav');
  const close=()=>{if(compactNav())showNavGroup(null);};
  nav.addEventListener('click',event=>{
    const button=event.target.closest('.nav-caption');
    if(!button)return close();
    const collapse=button.ariaExpanded==='true'&&(!compactNav()||navPinned);
    showNavGroup(collapse?null:button.parentElement,!collapse);
    if(!compactNav())button.parentElement.scrollIntoView({block:'nearest',behavior:'instant'});
  });
  nav.addEventListener('pointerover',event=>{
    if(!compactNav()||event.pointerType!=='mouse'||navPinned)return;
    const group=event.target.closest('.nav-group');
    if(!group||group.contains(event.relatedTarget))return;
    clearTimeout(navTimer);
    if(group.querySelector('.nav-panel').hidden)navTimer=setTimeout(()=>showNavGroup(group),120);
  });
  nav.addEventListener('pointerout',event=>{
    const group=event.target.closest('.nav-group');
    if(!compactNav()||navPinned||!group||group.contains(event.relatedTarget))return;
    clearTimeout(navTimer);
    navTimer=setTimeout(close,180);
  });
  nav.addEventListener('keydown',event=>{
    const button=event.target.closest('.nav-caption');
    if(button&&['ArrowDown','ArrowRight'].includes(event.key)){
      event.preventDefault();
      showNavGroup(button.parentElement,true);
      button.nextElementSibling.querySelector('a').focus();
    }
  });
  document.addEventListener('keydown',event=>{
    if(!compactNav()||event.key!=='Escape'||event.isComposing||event.defaultPrevented)return;
    clearTimeout(navTimer);
    const open=nav.querySelector('[aria-expanded=true]');
    if(!open)return;
    event.preventDefault();
    close();
    open.focus({preventScroll:true});
  });
  for(const type of ['pointerdown','focusin']){
    document.addEventListener(type,event=>{
      if(!compactNav())return;
      if(!nav.contains(event.target))close();
      else if(type==='focusin'&&!event.target.closest('.nav-group:has([aria-expanded=true])'))close();
    });
  }
  nav.parentElement.addEventListener('scroll',close);
  $('#rail').addEventListener('scroll',close);
  window.addEventListener('resize',close);
  window.addEventListener('blur',close);
}
function setRail(open){
  document.body.classList.toggle('rail-closed',!open);
  revealNavPage($('#workspace-nav a.active'));
  $('#main').inert=smallScreen.matches && open;
  $('.skip-link').inert=smallScreen.matches && open;
  $('#rail-open').setAttribute('aria-expanded',String(open));
  $('.account-menu').open=false;
  const button=$('#rail-toggle');
  button.setAttribute('aria-expanded',String(open));
  button.title=open?'收起侧栏':'展开侧栏';
  button.setAttribute('aria-label',button.title);
}
