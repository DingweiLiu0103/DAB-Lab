const importSample={name:'我的数据集',revision:'snapshot-v1',ability:'基础聚合统计',ability_note:'统计订单表的记录数',description:'数据库说明',databases:{main:{type:'sqlite',path:'C:/data/example.sqlite'}},tasks:[{id:'q1',question:'orders 表有多少条记录？返回数字。',expected:10,validator:'numeric',atol:0,rtol:0}]};
function parseJson(text) {try{return JSON.parse(text);}catch{throw Error('JSON 格式不正确，请检查引号、逗号和括号。');}}
function importJson() {
  modal('导入 JSON',`<form id="modal-form"><label class="field">数据集定义<textarea name="json" required spellcheck="false">${esc(json(importSample))}</textarea><small>数据库路径指向本机文件。支持 SQLite、DuckDB、PostgreSQL 和 MongoDB。</small></label>${formActions('导入')}</form>`);
  bindForm(async f=>{await api('/api/datasets/import',{dataset:parseJson(f.get('json'))});toast('已导入数据集');});
}
function importDab() {
  modal('导入 DAB',`<form id="modal-form"><p class="helper">请先准备数据库；此操作不会自动下载或初始化数据。</p><div class="form-section">本地数据集</div><div class="form-grid">
    <label class="field wide">目录<input name="path" required placeholder="C:/DataAgentBench/query_bookreview"><small>选择包含 db_config.yaml 的单个数据集目录。</small></label>
    <label class="field wide">Commit / 快照版本<input name="revision" required placeholder="固定版本标识"></label></div>
    <label class="check simple"><input type="checkbox" name="hints" checked>使用带 hint 的描述</label>${formActions('导入')}</form>`);
  bindForm(async f=>{await api('/api/datasets/dab',{...Object.fromEntries(f),hints:f.has('hints')});toast('已导入题目，评分答案需单独配置');});
}
async function datasetDetail(id) {
  const d=await api('/api/datasets/'+id);
  showDatasetQuestions(d);
}
function previewDataset(key) {
  const spec=state.official_dab?.datasets.find(d=>d.dataset_id===key);
  if(!spec?.questions?.length) return;
  showDatasetQuestions({name:spec.name,source:'dab-official',official:{dataset:spec.name},revision:state.official_dab.commit,
    tasks:spec.questions.map(q=>({...q,official_ref:true}))});
}

function showDatasetQuestions(d) {
  if(d.source==='dab-official')d={...d,tasks:d.tasks.map(t=>({...t,tags:questionTags(t.tags,d.official?.dataset)}))};
  if(d.source==='invoice') return invoicePreview(d);
  const {skill,note}=datasetProfile(d);
  modal(d.name,`<div class="trace-meta"><span>${d.tasks.length} 道题</span><span>${esc(d.revision||'未指定版本')}</span>${d.synthetic?'<span class="badge demo">合成数据</span>':''}${d.source==='demo'?'<span class="badge demo">管线自测</span>':''}</div>
    ${skill?`<div class="ds-detail-skill"><strong>${esc(skill)}</strong>${note?`<div>${esc(note)}</div>`:''}</div>`:''}
    ${d.source==='dab-official'?'<p class="helper">工作台根据题干归纳主要能力。题目与验证器均来自固定版本的官方 DAB。</p>':''}
    ${state.datasets.some(item=>item.id===d.id)?`<div class="ds-handoff">${action(icon('assistant')+'让助手设计评测','assistant-from-dataset',d.id,'btn small')}${copyTools(d,'btn small')}${action('发起实验','run-dataset',d.id,'btn small primary')}</div>`:''}
    <input id="question-search" type="search" placeholder="搜索题目或标签" aria-label="搜索题目">${d.tasks.map(t=>`<section class="question-item" data-question="${esc([t.id,t.question,...(t.tags||[])].join(' ').toLowerCase())}"><div class="question-heading"><b>${esc(t.id)}</b><span class="badge">${t.official_ref?'官方判分':'expected' in t?'可评分':'待评分'}</span></div><p>${esc(t.question)}</p>${t.tags?.length?`<div class="subline">${esc(t.tags.join(' · '))}</div>`:''}${'expected' in t?`<details><summary>评分答案</summary><pre class="sample-code">${esc(json(t.expected))}</pre>${t.sql?`<div class="helper">参考 SQL</div><pre class="sample-code">${esc(t.sql)}</pre>`:''}</details>`:''}</section>`).join('')}<p id="question-empty" class="helper" hidden>没有匹配的题目。</p>`);
}
async function answersForm(id) {
  const d=await api('/api/datasets/'+id);
  modal('评分答案',`<form id="modal-form"><label class="field">题目 ID → JSON 答案<textarea name="answers" spellcheck="false" required>${esc(json(Object.fromEntries(d.tasks.filter(t=>'expected'in t).map(t=>[t.id,t.expected]))))}</textarea><small>可用 ID：${esc(d.tasks.map(t=>t.id).join(', '))}</small></label><p class="helper">仅影响新建实验，已有实验保留原答案。</p>${formActions('保存')}</form>`);
  bindForm(async f=>{await api('/api/datasets/answers',{id,answers:parseJson(f.get('answers'))});toast('已保存评分答案');});
}
