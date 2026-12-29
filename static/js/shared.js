'use strict';

const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const uiLocale = () => typeof document === 'undefined' ? 'zh-CN' : document.documentElement?.lang || 'zh-CN';
// Native browser prompts and validation do not pass through the document.
const uiText = text => typeof dabLocale === 'undefined' || typeof text!=='string' ? text : dabLocale.translate(text);
const uiConfirm = text => confirm(uiText(text));
// The preconfigured example is product copy. User-entered connection names are data.
const modelNameAttr = m => m.id==='default'&&m.name==='Qwen4 本地示例'?'':' translate="no"';
const fmt = n => Number(n || 0).toLocaleString(uiLocale());
const pct = n => n == null ? '—' : (n * 100).toFixed(1) + '%';
const secondsValue = n => Number(n).toFixed(Math.abs(n)>0 && Math.abs(n)<1 ? 3 : 1);
const secondsText = n => n==null ? '—' : secondsValue(n)+' s';
const date = v => v ? new Date(v).toLocaleString(uiLocale(), {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'}) : '—';
const json = value => JSON.stringify(value, null, 2);
const names = {
  operations:'服务器运维', etl:'ETL 工作流与批次',
  workbench:'表格处理', automl:'自动选模',
  home:'工作台首页', 'training-data':'训练数据集', algorithms:'算法库', designer:'网络结构设计', training:'手动训练', jobs:'训练任务',
  registry:'已训练模型', validation:'模型验证报告', experiments:'实验记录', assistant:'评测助手',
  report:'实验报告', datasets:'评测题集', models:'模型连接', reports:'报告中心', protocol:'评测说明',
  compute:'算力监控', scheduler:'队列与配额', users:'用户管理', settings:'系统设置'
};
const thinkingNames={default:'接口默认',off:'关闭思考',on:'开启思考',compare:'开关对比'};
const thinkingLabel=c=>c.thinking_mode==='level'?'思考等级 '+(c.thinking_level||'—'):thinkingNames[c.thinking_mode]||thinkingNames.default;
const environmentTags=new Set(['多库查询','异构数据','异构查询','文档查询','official-dab']);
function questionTags(tags,name){
  return (tags||[]).filter(t=>!environmentTags.has(t) && t!==name);
}
const thinkingSuffix=c=>['off','on','level'].includes(c.thinking_mode)?' · '+thinkingLabel(c):'';
const arch = {single:'Single-Pass SQL', react:'ReAct', plan:'Plan-and-Execute', vision:'Direct LLM', text:'文本直答'};
const archHelp = {text:'每题一次调用，只发送题目和输出格式，按指定规则自动评分。',vision:'直接识别整份票据，一次模型请求返回选定字段，不使用工具。', single:'单轮 SQL，提供表结构后生成并执行一次查询，不进行修复。', react:'交替推理与行动，通过工具查询数据，根据结果继续推理。', plan:'先规划后执行，生成计划后进入 ReAct 工具循环。'};
const statusNames = {queued:'排队中', running:'运行中', completed:'已完成', failed:'失败', cancelled:'已取消', interrupted:'已中断'};
const liveStatus = status => ['queued','running'].includes(status);
let state = {models:[], datasets:[], experiments:[]};
let route = {page:'home', id:null};
let detail = null, comparison = null, refreshing = false, toastTimer, lastView = '', refreshPending = false;
let modalBusy = false, dialogTrigger = null, traceData = null;
const ui = {modelSearch:'',search:'', filter:'all', resultSearch:'', resultFilter:'all', detailTab:'results', selectedLog:'', connections:{}};

async function api(url, body) {
  let response;
  try{response = await fetch(url, body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json','X-DAB-Client':'web'}, body:JSON.stringify(body)
  });}
  catch{throw Object.assign(Error(body===undefined?'无法连接工作台，请检查网络或服务后重试。':'与工作台的连接中断，提交结果未知。请先检查记录，再决定是否重试。'),{unknown:true});}
  if(response.status===401){
    lockView();
    throw Error('会话已结束，请重新登录。');
  }
  const data = await response.json();
  if (!response.ok) throw Object.assign(Error(data.error || '请求失败'),{retryAfter:data.retry_after,unknown:response.status>=500,stale:data.stale===true});
  return data;
}
// An interrupted write is never replayed. Keep only its public token on the live form.
const pendingLocalWrites=new WeakMap();
async function submitLocalOnce(form,url,purpose,body){
  let token=pendingLocalWrites.get(form);
  if(!token){
    token=crypto.randomUUID().replaceAll('-','');
    try{return await api(url,{...body,submission_id:token});}
    catch(error){
      if(!error.unknown&&!(error instanceof SyntaxError||error instanceof TypeError))throw error;
      pendingLocalWrites.set(form,token);
    }
  }
  try{
    const catalog=await api('/api/projects');
    const personal=catalog.projects.find(p=>p.personal);
    if(personal&&catalog.username===state.username){
      const result=await api('/api/projects/'+personal.id+'/commands/'+purpose+'/'+token);
      if(result.state==='accepted'&&result.ids.length){
        const id=result.ids[0];
        return ['draft','questions'].includes(purpose)?await api('/api/scenarios/'+encodeURIComponent(id)):{id};
      }
    }
  }catch{ /* No second POST, including on legacy workspaces. */ }
  throw Error(uiLocale()==='en'?'Check the original dataset or draft before starting another submission.':
    '提交结果尚未核实，请先检查原数据集或草稿。此窗口不会重复提交。');
}
// Keep file handles in this dialog. Only the authenticated local import endpoint receives bytes.
function readFileBase64(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.split(',')[1]);
    reader.onerror=()=>reject(Error('无法读取 '+file.name));
    reader.readAsDataURL(file);
  });
}
function downloadLocalFile(name,blob){
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

function toast(text) {
  $('#toast').textContent = text;
  $('#toast').classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').classList.remove('show'), 3500);
}
function badge(status) { return `<span class="badge ${esc(status)}">${esc(statusNames[status] || status)}</span>`; }
function action(label, name, id = '', classes = 'btn') {
  return `<button type="button" class="${classes}" data-action="${name}"${id ? ` data-id="${esc(id)}"` : ''}>${label}</button>`;
}
function heading(title, controls = '') {
  return `<div class="heading"><div><h1>${esc(title)}</h1></div>${controls ? `<div class="heading-actions">${controls}</div>` : ''}</div>`;
}
function empty(title, description, controls = '') {
  return `<div class="empty"><h3>${esc(title)}</h3><p>${esc(description)}</p>${controls}</div>`;
}
function keyval(label, value) { return `<div class="keyval"><span>${esc(label)}</span><b>${value}</b></div>`; }
function metric(label, value, note = '') {
  return `<div class="metric"><div class="metric-label">${label}</div><div class="metric-value">${value}</div>${note ? `<div class="metric-note">${note}</div>` : ''}</div>`;
}
function filterButtons(items, current, actionName) {
  return `<div class="filter-group" role="group" aria-label="筛选">${items.map(([id,label]) => `<button type="button" class="filter-button ${current === id ? 'active' : ''}" aria-pressed="${current === id}" data-action="${actionName}" data-id="${id}">${label}</button>`).join('')}</div>`;
}
function resultLabel(r) {
  if (r.budget_stop) return '<span class="badge">'+(r.budget_stop==='unknown_usage'?'用量未知':'预算停止')+' · 未评分</span>';
  if (r.validation_error) return '<span class="badge failed">判分异常</span>';
  if (r.status === 'cancelled') return badge('cancelled');
  if (r.failure_reason) return '<span class="badge failed">'+esc(r.failure_reason)+'</span>';
  if (r.status === 'failed') return '<span class="badge failed">运行失败</span>';
  if (r.passed === null || r.passed === undefined) return '<span class="badge">待评分</span>';
  return `<span class="badge ${r.passed ? 'completed' : 'failed'}">${r.passed ? '通过' : '未通过'}</span>`;
}
function readRoute() {
  const [path,query]=location.hash.slice(1).split('?');
  const [page,id,comparisonIds,baseline]=path.split('/');
  if(page==='datasets' && id==='invoice') Object.assign(datasetView,initialDatasetView,{source:'invoice'});
  const reportKey = page==='report' && id ? [id,comparisonIds,baseline,query].join('/') : '';
  const jobId=['jobs','validation'].includes(page)&&/^[a-f0-9]{32}$/.test(id)?id:'';
  const opsJob=page==='operations'?new URLSearchParams(query).get('job'):'';
  const target=page==='report'&&!reportKey?'reports':Object.hasOwn(names,page)?page:'home';
  const modelPair=page==='registry'&&id==='compare'&&[comparisonIds,baseline].every(k=>/^[a-f0-9]{32}$/.test(k))?
    [comparisonIds,baseline]:null;
  return {page:target, id:page === 'experiments' && id ? id : null,
          labOptions:['workbench','automl'].includes(page)?new URLSearchParams(query):null,
          modelPair,opsJob:/^[a-f0-9]{32}$/.test(opsJob)?opsJob:'',
          jobId, trainingOptions:['training','designer'].includes(page)?new URLSearchParams(query):null,
          sftRun:reportKey&&id==='sft'&&/^[0-9a-f]{64}$/.test(comparisonIds)?comparisonIds:'',
          reportKey,history:reportKey&&id!=='sft'?historyOptions(query):null,batchId:page==='report' && !['compare','sft'].includes(id) ? id : '', ids:id==='compare' ? (comparisonIds||'').split(',') : [], baseline};
}

const paths={
  guide:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Zm-5-4-2.5 5.5L8 16l2.5-5.5Z',
  edit:'M15 5l4 4M4 20l4-1 13-13a1.4 1.4 0 0 0 0-2l-1-1a1.4 1.4 0 0 0-2 0L5 16l-1 4Z',
  assistant:'M10 4l2.4 6.6L19 13l-6.6 2.4L10 22l-2.4-6.6L1 13l6.6-2.4ZM19 2l.9 2.1L22 5l-2.1.9L19 8l-.9-2.1L16 5l2.1-.9Z',
  attach:'m8 12 7-7a3.5 3.5 0 0 1 5 5L10 20a5.5 5.5 0 0 1-8-8L12 2M6 15l9-9',
  send:'M12 20V4M5 11l7-7 7 7', stop:'M6 6h12v12H6Z', check:'m4 12 5 5L20 6',
  plus:'M12 5v14M5 12h14', compare:'M4 7h15m-4-4 4 4-4 4M20 17H5l4 4m-4-4 4-4',
  search:'M20 20l-4.6-4.6M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0Z',
  stack:'M12 3 2.5 8 12 13l9.5-5L12 3Zm-9.5 9L12 17l9.5-5m-19 4 9.5 5 9.5-5',
  arrow:'M4 12h16m-6-6 6 6-6 6', replay:'M3 5v6h6m-6 0a9 9 0 1 1 2 7',
  right:'m9 6 6 6-6 6', swap:'M6 3v18m0-14-3 3M6 7l3 3m9 11V3m0 14-3-3m3 3 3-3',
  model:'m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10',
  book:'M12 6C8 3 6 3 2 4v15c4-1 6-1 10 2 4-3 6-3 10-2V4c-4-1-6-1-10 2v15',
  history:'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v5l3 2', run:'M6 4v16l14-8Z',
  plan:'M3 4h5v5H3zm13 11h5v5h-5zM8 6.5h6a4 4 0 0 1 0 8h-4a3 3 0 0 0 0 6H12',
  react:'M4 11a8 8 0 0 1 14-5l2 3m0-5v5h-5M20 13A8 8 0 0 1 6 18l-2-3m0 5v-5h5',
  text:'M4 5h16M4 10h16M4 15h9M4 20h6',
  vision:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5M6 12h12',
  single:'m8 6-6 6 6 6m8-12 6 6-6 6M14 4l-4 16',
  report:'M4 3v17h17M9 15V9m5 6V4m5 11v-4',
  link:'M8 16 16 8M8 8h8v8', close:'M6 6l12 12M18 6 6 18'
};
function icon(name) {
  return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
}

function modal(title,body) {
  const dialog=$('#dialog');
  if(!dialog.open)dialogTrigger=document.activeElement;
  $('#dialog-title').textContent=title;
  $('#dialog-body').innerHTML=body;
  setGuideHelp();
  dialog.showModal();
  dialog.scrollTop=0;
  $('#close-dialog').focus({preventScroll:true});
}
function mayCloseDialog(){
  return !modalBusy&&(!$('#sc-editor[data-dirty=true],.agent-revision[data-dirty=true],.ocr-relabel[data-dirty=true]')||uiConfirm('还有未保存的题目或修改。确定放弃本次修改并关闭吗？'));
}
function closeModal() { if(mayCloseDialog()&&!returnFromModel())$('#dialog').close(); }
function formActions(label,extra='') {
  return `<div class="inline-error" id="form-error" role="alert"></div><div class="form-actions">${extra}<button type="button" class="btn ghost" data-action="close">取消</button><button type="submit" class="btn primary">${label}</button></div>`;
}
function bindForm(fn,canSubmit) {
  $('#modal-form').addEventListener('invalid',event=>{const section=event.target.closest('details');if(section)section.open=true;},true);
  $('#modal-form').addEventListener('submit',async event => {
    event.preventDefault();if(modalBusy)return;
    const b=event.target.querySelector('[type=submit]');
    const label=typeof dabLocale==='undefined'?b.textContent:dabLocale.sourceLabel(b);
    if(b.disabled||canSubmit&&!canSubmit())return;
    let retryAfter;
    const cancel=event.target.querySelector('[data-action="close"]');
    if(cancel)cancel.disabled=true;
    modalBusy=true;b.disabled=true;b.textContent='提交中…';$('#close-dialog').disabled=true;$('#form-error').textContent='';
    try {
      const result=await fn(new FormData(event.target));
      modalBusy=false;
      if(!returnFromModel(result))$('#dialog').close();
      await refresh();
    }
    catch(e){retryAfter=e.retryAfter;$('#form-error').textContent=e.message;$('#form-error').scrollIntoView({block:'nearest'});}
    finally {
      if(cancel)cancel.disabled=false;
      modalBusy=false;b.disabled=false;b.textContent=label;$('#close-dialog').disabled=false;
      if(retryAfter){
        b.disabled=true;
        try{(await import('/retry.js')).waitToRetry(b,retryAfter);}
        catch{b.disabled=false;}
      }
    }
  });
}
