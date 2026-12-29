function fileSize(bytes) {
  if (bytes==null) return '—';
  const level=bytes>=1024**3?3:bytes>=1024**2?2:bytes>=1024?1:0;
  return fmt(+(bytes/1024**level).toFixed(level===0?0:1))+' '+['B','KB','MB','GB'][level];
}
const initialDatasetView = {source:'all',scope:'all',filtersOpen:false,status:'',skill:'',engine:'',query:'',open:'',preferPlain:false,preset:''};
const datasetView = {...initialDatasetView};
const dbErrors = new Map();
// Summaries of the pinned public questions for browsing only. They never enter model prompts or grading.
const datasetProfiles = {
  stockindex:{topic:'股票指数',skill:'时间序列分析',note:'比较股指日内波动，计算按月定投收益'},
  stockmarket:{topic:'股票行情',skill:'条件筛选与行情统计',note:'按交易所和证券类型筛选，统计涨跌天数与振幅'},
  music_brainz_20k:{topic:'音乐销售',skill:'跨库匹配与收入汇总',note:'关联曲目和销售记录，按平台和国家比较收入'},
  deps_dev_v1:{topic:'软件依赖',skill:'版本筛选与项目排名',note:'匹配 npm 包与 GitHub 项目，按星标或 Fork 数排名'},
  github_repos:{topic:'代码仓库',skill:'文本匹配与文件分析',note:'按编程语言筛选仓库，查找版权声明和重复文件'},
  civic_unstructured:{topic:'公共项目',skill:'历史状态追溯',note:'从项目报告还原拨款时的状态，分类汇总资金'},
  googlelocal:{topic:'本地商户',skill:'时段筛选与评分排名',note:'按地点和营业时间筛选商户，比较评分与好评数'},
  bookreview:{topic:'图书评论',skill:'分组统计与阈值筛选',note:'关联书目和书评，按出版年代或类别比较平均分'},
  yelp:{topic:'商户评价',skill:'多条件分组统计',note:'结合商户设施或用户注册时间，比较评论量与评分'},
  usaspending:{topic:'政府支出',skill:'跨库关联与去重统计',note:'关联政府合同与承包商，统计机构的大额合同占比'},
  crmarenapro:{topic:'客户关系',skill:'业务规则推理',note:'对照公司制度判断报价是否合规，分析工单处理时长'},
  agnews:{topic:'新闻文章',skill:'文本统计与占比计算',note:'比较新闻摘要长度，按作者或地区统计各类发文量'},
  cve:{topic:'安全公告',skill:'数据清洗与跨库核对',note:'统一厂商别名和版本格式，核对不同来源的漏洞记录'},
  pancancer_atlas:{topic:'肿瘤数据',skill:'分组比较与统计检验',note:'关联临床与基因数据，计算突变率和卡方统计量'},
  krama:{topic:'跨领域数据',skill:'时空匹配与插值',note:'按区域匹配山火记录，用历年人口数据做线性插值'},
  imdb:{topic:'影视作品',skill:'多表关联与复合筛选',note:'关联作品、演职员和别名，按角色与片种筛选排序'},
  patents:{topic:'专利',skill:'趋势分析与引用追踪',note:'计算申请量的指数移动平均，追踪机构间的专利引用'}
};
const retailProfile={skill:'关联键清洗与文本解析',note:'匹配客户和订单编号，从订单备注提取配送天数'};
function localCategory(d){
  if(d.source==='scenario-text')return 'text';
  if(d.source==='scenario-table')return 'table';
  if(d.source==='invoice'||d.source==='demo')return d.source;
  return 'custom';
}
function datasetProfile(d) {
  if(d.source==='invoice')return {skill:'OCR · 票据识别',note:d.ability_note||'提取票据类型、号码、金额和日期'};
  const name=d.source==='dab-official'?d.official?.dataset:!d.source && d.dataset_id?d.name:null;
  if(name && Object.hasOwn(datasetProfiles,name.toLowerCase())) return datasetProfiles[name.toLowerCase()];
  if(d.source==='demo' && d.id==='demo-retail') return retailProfile;
  if(['custom','scenario-text','scenario-table'].includes(d.source) && typeof d.ability==='string' && d.ability.trim()) {
    return {skill:d.ability.trim(),note:typeof d.ability_note==='string'?d.ability_note.trim():''};
  }
  return {};
}
function datasetSkillCell({skill,note}) {
  return `<td class="ds-skill">${skill?`<strong>${esc(skill)}</strong>${note?`<div>${esc(note)}</div>`:''}`:'<span class="muted">未标注</span>'}</td>`;
}
function datasetEngines(d) {
  if(d.source==='invoice')return 'PDF / JPG / PNG';
  const names={text:'文本',sqlite:'SQLite', duckdb:'DuckDB', postgres:'PostgreSQL', mongodb:'MongoDB', image:'PNG 图片'};
  return (d.engines || []).map(k=>Object.hasOwn(names,k)?names[k]:k).join(' / ') || '—';
}
function datasetMatches(d, query) {
  const {topic,skill,note}=datasetProfile(d);
  if(!query.trim())return true;
  const text=[d.id,d.name,d.official?.dataset,topic,skill,note,uiText(topic),uiText(skill),uiText(note),datasetEngines(d),d.revision,...(d.external || []),
    ...(d.questions||[]).flatMap(q=>[q.id,q.question,q.filename,...(q.tags||[])])]
    .join(' ').toLowerCase().replace(/[_-]+/g,' ');
  return query.trim().toLowerCase().split(/[\s_-]+/).every(word=>text.includes(word));
}
// The table and experiment picker use the same readiness checks for each version.
function officialAvailability(spec,local,noHints) {
  const id=spec.dataset_id+(noHints?'-nohint':'');
  const saved=local.get(id);
  const ids=spec.task_ids?.length?spec.task_ids:spec.questions?.length?spec.questions.map(q=>q.id):saved?.task_ids||[];
  const count=spec.tasks??ids.length;
  const exact=count>0 && ids.length===count && new Set(ids).size===count &&
    saved?.task_ids?.length===count && ids.every(t=>saved.task_ids.includes(t));
  const registered=saved?.source==='dab-official' && (noHints||spec.registered);
  const running=spec.install?.status==='running', failed=spec.install?.status==='failed';
  const progress=spec.install?.message?.match(/(\d{1,3})%$/);
  const status=running?(progress?'下载 '+progress[1]+'%':'准备中'):failed?'准备失败':
    spec.missing_env?.length?'需配置':!spec.prepared?'未下载':!registered?'未接入':!exact?'缺少题目':
    dbErrors.has(spec.dataset_id)?'连接异常':'已就绪';
  const ready=status==='已就绪';
  const bucket=running?'running':ready?'ready':failed||saved?'error':'pending';
  return {id,ids,count,status,ready,bucket,saved,noHints};
}
function publishedScenario(item){
  return ['scenario-text','scenario-table'].includes(item.source);
}
function rankDatasets(rows){
  const recent=new Map((state.recent_dataset_ids||[]).map((id,i)=>[id,i]));
  const saved=new Map(state.datasets.map(d=>[d.id,d]));
  function priority(row){
    if(row.ready&&recent.has(row.id))return recent.get(row.id);
    const item=saved.get(row.id);
    if(row.ready&&item&&['scenario-text','scenario-table','custom'].includes(item.source))return recent.size;
    return Infinity;
  }
  return [...rows].sort((a,b)=>{
    const x=priority(a),y=priority(b);
    if(x!==y)return x-y;
    return x===Infinity?0:String(saved.get(b.id)?.created_at||'').localeCompare(String(saved.get(a.id)?.created_at||''));
  });
}
function datasetRows() {
  const local=new Map(state.datasets.map(d=>[d.id,d]));
  const rows=[];
  for(const spec of state.official_dab?.datasets||[]) {
    const versions=[false,true].map(plain=>officialAvailability(spec,local,plain));
    const recent=datasetView.scope==='recent'&&state.recent_dataset_ids?.find(id=>versions.some(v=>v.id===id&&v.ready));
    const preferred=recent?versions.find(v=>v.id===recent):datasetView.preferPlain?versions[1]:versions[0];
    const active=preferred.ready?preferred:versions.find(v=>v.ready)||versions.find(v=>v.saved)||preferred;
    for(const version of versions) local.delete(version.id);
    rows.push({...active,key:spec.dataset_id,source:'official',data:spec,profile:datasetProfile(spec),versions});
  }
  // A custom import can share an official name. Only the pinned IDs belong to the catalog.
  for(const data of local.values()) {
    const orphan=data.source==='dab-official';
    const ready=!orphan && !dbErrors.has(data.id);
    rows.push({id:data.id,key:data.id,source:orphan?'official':localCategory(data),
      data,saved:data,profile:datasetProfile(data),count:data.task_count,ready,bucket:ready?'ready':'error',
      status:orphan?'版本待核对':ready?'已就绪':'连接异常'});
  }
  rows.sort((a,b)=>Object.keys(sourceNames).indexOf(a.source)-Object.keys(sourceNames).indexOf(b.source));
  if(datasetView.scope==='mine')return rows.sort((a,b)=>String(b.data.created_at||'').localeCompare(String(a.data.created_at||'')));
  return datasetView.source==='all'||datasetView.scope==='recent'?rankDatasets(rows):rows;
}
function datasetVisible(row) {
  const {source,status,skill,engine,query,preset,scope}=datasetView;
  if(scope==='mine'&&!publishedScenario(row.data))return false;
  if(scope==='recent'&&!state.recent_dataset_ids?.includes(row.id))return false;
  if(scope==='ready'&&!row.ready)return false;
  if(preset&&!state.official_dab?.presets?.find(p=>p.key===preset)?.datasets.includes(row.data.name))return false;
  if(source!=='all' && source!==row.source || status && row.bucket!==status) return false;
  if(skill && row.profile.skill!==skill) return false;
  if(engine==='local' && row.data.engines?.some(k=>['postgres','mongodb'].includes(k))) return false;
  if(engine==='setup' && !row.data.missing_env?.length) return false;
  if(engine && !['local','setup'].includes(engine) && !row.data.engines?.includes(engine)) return false;
  return datasetMatches(row.data,query) || (row.saved && datasetMatches(row.saved,query));
}
function datasetSelect(key,label,options) {
  const option=([value,text])=>`<option value="${esc(value)}" ${datasetView[key]===value?'selected':''}>${esc(text)}</option>`;
  return `<select id="ds-${key}" data-ds-select="${key}" aria-label="${label}">${option(['','全部'+label])}${options.map(option).join('')}</select>`;
}
const sourceNames={all:'全部',official:'官方 DAB',invoice:'OCR · 发票识别',text:'文本场景',table:'表格场景',demo:'系统自测',custom:'自定义',replay:'原实验组合'};
function categoryStrip(rows,source,picker=false){
  const buttons=Object.entries(sourceNames).map(([key,title])=>{
    if(picker && key==='all')return '';
    const items=rows.filter(r=>key==='all'||r.source===key);
    if(!items.length && key!==source)return '';
    const count=items.reduce((n,r)=>n+r.count,0);
    const attr=picker?`data-bank-source="${key}"`:`id="ds-source-${key}" data-ds-source="${key}"`;
    return `<button type="button" ${attr} aria-pressed="${key===source}">
      <strong>${title}</strong><span>${items.length} 个数据集 · ${count} 题</span></button>`;
  }).join('');
  return `<div class="category-strip" role="group" aria-label="数据集分类">${buttons}</div>`;
}
function datasetControls(rows,visible) {
  const sources=Object.entries(sourceNames).filter(([key])=>key==='all'||key===datasetView.source||rows.some(r=>r.source===key))
    .map(([key,title])=>`<option value="${key}" data-ds-source="${key}" ${datasetView.source===key?'selected':''}>${key==='all'?'全部分类':title}</option>`).join('');
  const skills=[...new Set(rows.filter(r=>datasetView.source==='all'||r.source===datasetView.source).map(r=>r.profile.skill).filter(Boolean))].sort((a,b)=>a.localeCompare(b,uiLocale()));
  const engines=[['sqlite','SQLite'],['duckdb','DuckDB'],['postgres','PostgreSQL'],['mongodb','MongoDB'],['image','PDF / JPG / PNG'],['text','文本'],['local','可本地运行'],['setup','需配置']];
  const statuses=[['ready','已就绪'],['pending','未接入'],['running','准备中'],['error','异常']];
  const extra=[datasetView.status,datasetView.skill,datasetView.engine].filter(Boolean).length;
  const filters=datasetView.preset||extra||datasetView.query;
  const filtered=datasetView.scope!=='all'||filters;
  const scopes=[['all','全部'],['recent','最近使用'],['mine','我发布的'],['ready','已就绪']];
  const total=items=>items.reduce((n,r)=>n+r.count,0);
  const active=rows.filter(r=>datasetView.source==='all'||datasetView.source===r.source);
  const description=datasetView.source==='invoice'?'每份票据 1 题 · 一次识别所有字段':
    datasetView.source==='demo'?'用于检查评测流程，不计入官方 DAB 成绩':
    datasetView.source==='official'?'带提示与无提示共用题目，题数只计一次':'';
  const presets=state.official_dab?.presets||[];
  const scope=datasetView.source==='official'&&presets.length?`<div class="ds-scopes">
    ${datasetSelect('preset','题集',presets.map(p=>[p.key,p.name+' · '+p.questions+' 题']))}
    <span>榜单覆盖 12 组 54 题，仓库另含 5 组 50 题。提示版本共用数据。</span></div>`:'';
  return `<div class="ds-shortcuts" role="group" aria-label="题集范围">
      ${scopes.map(([key,label])=>`<button type="button" data-ds-scope="${key}" id="ds-view-${key}" aria-pressed="${datasetView.scope===key}">${label}</button>`).join('')}
    </div>${scope}<div class="filters ds-tools${datasetView.filtersOpen?' reveal':''}">
      <select id="ds-source" data-ds-select="source" aria-label="数据集分类">${sources}</select>
      <button type="button" id="ds-filters" class="btn" aria-controls="ds-status ds-skill ds-engine" aria-expanded="${datasetView.filtersOpen}">${datasetView.filtersOpen?'收起筛选':'更多筛选'}${extra?' · '+extra:''}</button>
      ${datasetSelect('status','状态',statuses)}
      ${datasetSelect('skill','能力',skills.map(s=>[s,s]))}
      ${datasetSelect('engine','格式',engines)}
      ${filters?'<button type="button" class="text-btn ds-clear" data-ds-reset>清除筛选</button>':''}

      <label class="ds-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.75"></circle><path d="M16 16l4.5 4.5"></path></svg>
        <input class="search" id="ds-search" type="search" placeholder="题集、题干、标签或版本" aria-label="搜索题集、题干、标签或版本" value="${esc(datasetView.query)}"></label>
    </div>
    <div class="catalog-actions"><div class="catalog-context" role="status">${filtered?`筛选结果　${visible.length} 个数据集 · ${total(visible)} 题`:
      `${active.length} 个数据集 · ${total(active)} 题　已就绪 ${total(active.filter(r=>r.ready))} 题${description?'　'+description:''}`}</div><div class="catalog-links">${batchDatasets.enabled?'':'<a class="text-btn" href="#assistant">让助手出题</a>'}
      ${action(batchDatasets.enabled?'退出批量':'批量操作','bank-toggle','','text-btn')}</div></div>${selectionTools(visible)}`;
}
function datasetVersion(rows) {
  const meta=state.official_dab;
  if(!meta?.commit || !['all','official'].includes(datasetView.source) || !rows.some(r=>r.versions))return '';
  const repo=meta.repository||'https://github.com/ucbepic/DataAgentBench';
  return `<footer class="dataset-version"><a href="${esc(repo)}/tree/${esc(meta.commit)}" target="_blank" rel="noopener noreferrer" title="在 GitHub 查看固定版本 ${esc(meta.commit)}">官方 DAB 版本 <span class="mono">${esc(meta.commit.slice(0,12))}</span></a></footer>`;
}
function catalogProgress(d) {
  const message=d.install?.message || '准备中';
  const percent=message.match(/(?:^|\s)(\d{1,3})%$/);
  const value=percent?` value="${Math.min(100,Number(percent[1]))}"`:'';
  return `<div class="ds-progress" role="status"><progress max="100"${value} aria-label="${esc(d.name)} 文件进度"></progress><span>${esc(message)}</span></div>`;
}
function installButton(spec,version) {
  const missing=spec.missing_env?.length, download=missing && !spec.downloaded;
  if(version.bucket==='running' || (missing && spec.downloaded)) return '';
  const label=download?'下载文件':spec.install?.status==='failed'?'重试':version.ready?'重新校验':spec.prepared?'接入':'下载并接入';
  return `<button type="button" class="btn small ds-cta" data-action="install-official" data-id="${esc(spec.name)}" data-hints="${!version.noHints}" data-mode="${download?'download':'install'}">${label}</button>`;
}
function datasetManagement(row) {
  const {data,versions,saved}=row;
  const ask=saved&&row.ready?action('让助手设计评测','assistant-from-dataset',saved.id,'text-btn'):'';
  const run=saved&&row.ready&&publishedScenario(data)?action('新建实验','run-dataset',saved.id,'text-btn'):'';
  const check=run+(saved && row.source!=='text' && !dbErrors.has(row.key)?action('检查连接','check-db',saved.id,'text-btn'):'')+ask;
  const error=dbErrors.has(row.key)?`<p class="ds-error">${esc(dbErrors.get(row.key))}</p>`:'';
  if(!versions) return `<div class="ds-settings"><span>${esc(data.revision||'未指定版本')}</span>${check}
    ${['text','table'].includes(row.source)?action('查看题目和答案','dataset-detail',saved.id,'text-btn')+copyTools(saved):row.source!=='official'?action('评分答案','answers',saved.id,'text-btn'):'<span>未匹配当前官方版本，请检查题库。</span>'}</div>${error}`;
  const missing=data.missing_env||[];
  return `<div class="ds-settings"><b>数据大小</b><span>${fileSize(data.bytes)}</span>${check}</div>${error}
    ${versions.map(v=>`<div class="ds-settings"><b>${v.noHints?'无提示':'带提示'}</b><span>${esc(v.status)}</span>
      ${v.ready && v.id!==row.id?action('发起实验','run-dataset',v.id,'text-btn'):''}
      ${installButton(data,v)}</div>`).join('')}
    ${data.install?.status==='failed'?`<p class="ds-error">${esc(data.install.message)}</p>`:''}
    ${missing.length?`<p class="ds-error">尚未设置 ${esc(missing.join('、'))}</p>`:''}
    ${data.prerequisites?.length?`<details data-preserve="prereq-${esc(row.key)}" ${missing.length?'open':''}><summary>配置要求</summary>
      ${data.prerequisites.map(item=>`<p>${esc(item)}</p>`).join('')}
      <p>数据目录下的 <code>${esc(state.official_dab.commit)}/query_${esc(data.name)}</code> 存放本组文件。可用 <code>DATAFORGE_OFFICIAL_DATA_DIR</code> 指定数据目录。</p></details>`:''}`;
}
function scenarioRevision(ds){
  if(!ds?.revision||!publishedScenario(ds))return '';
  return state.datasets.some(d=>d.id!==ds.id&&d.name===ds.name&&publishedScenario(d))?' · 版本 '+ds.revision.slice(0,6):'';
}
function datasetRow(row) {
  const {data,profile,saved,versions,id,key,ready,count,bucket}=row;
  const open=datasetView.open===key;
  const source=versions?[profile.topic,'DAB '+(row.noHints?'无提示':'带提示'),state.official_dab?.presets?.find(p=>p.key==='leaderboard')?.datasets.includes(data.name)?'榜单题集':'']:
    [row.source==='invoice'?(data.visual?'图文问答':`${count} 份票据`):row.source==='official'?'官方 DAB':row.source==='demo'?'系统自测':['text','table'].includes(row.source)?sourceNames[row.source]+(data.synthetic?' · 合成数据':''):data.source==='dab'?'自定义 · 本地 DAB':'自定义',data.revision];
  if(publishedScenario(data))source[1]='已发布 '+date(data.created_at)+scenarioRevision(data);
  if(state.recent_dataset_ids?.includes(id)&&datasetView.scope!=='recent')source.unshift('最近使用');
  const name=saved?action(esc(data.name),'dataset-detail',saved.id,'text-btn row-title'):
    data.questions?.length?action(esc(data.name),'preview-dataset',key,'text-btn row-title'):`<b>${esc(data.name)}</b>`;
  const style={ready:'ready',pending:'wait',running:'busy',error:'error'}[bucket];
  const primary=ready&&publishedScenario(data)?action('用此题集对比','compare-dataset',id,'btn small ds-cta'):
    ready?action('发起实验','run-dataset',id,'btn small ds-cta'):
    dbErrors.has(key)?action('检查连接','check-db',id,'btn small ds-cta'):versions?installButton(data,row):'';
  const unscored=saved && saved.scored_count<saved.task_count;
  return `<tr class="ds-item${open?' expanded':''}">
    <td class="ds-name">${selectBank(row)}${name}<div class="subline">${esc(source.filter(Boolean).join(' · '))}</div></td>
    ${datasetSkillCell(profile)}
    <td class="ds-count numeric">${fmt(count)}<span class="ds-mobile"> 题</span>${unscored?`<div class="subline">${fmt(saved.scored_count)} 题可评分</div>`:''}</td>
    <td class="ds-engine">${esc(datasetEngines(data))}</td>
    <td class="ds-status"><span class="ds-state ${style}">${esc(row.status)}</span>${bucket==='running'?catalogProgress(data):''}</td>
    <td class="ds-actions"><div class="row-actions">
      ${row.source==='invoice'?action('看样本','dataset-detail',id,'text-btn'):`<button type="button" class="text-btn ds-manage" id="ds-manage-${esc(key)}" data-ds-manage="${esc(key)}" aria-expanded="${open}" aria-label="${open?'收起管理':'管理'} ${esc(data.name)}">${open?'收起':'管理'}</button>`}${primary}
    </div></td>
  </tr>${open?`<tr class="ds-expanded"><td colspan="6"><div class="ds-management">${datasetManagement(row)}</div></td></tr>`:''}`;
}
function bindDatasetControls() {
  const host=$('#main');
  host.addEventListener('click',event=>{
    const scope=event.target.closest('[data-ds-scope]');
    if(scope){
      batchDatasets.selected.clear();
      Object.assign(datasetView,initialDatasetView,{scope:scope.dataset.dsScope,query:datasetView.query});
      history.replaceState(null,'','#datasets');
      render();
      return;
    }
    if(event.target.closest('#ds-filters')){
      datasetView.filtersOpen=!datasetView.filtersOpen;
      render();
      return;
    }
    const button=event.target.closest('[data-ds-manage],[data-ds-reset]');
    if(!button) return;
    const {dsManage}=button.dataset;
    if(dsManage) datasetView.open=datasetView.open===dsManage?'':dsManage;
    else{
      batchDatasets.selected.clear();
      const all=button.dataset.dsReset==='all';
      Object.assign(datasetView,initialDatasetView,{source:all?'all':datasetView.source,scope:all?'all':datasetView.scope});
      if(all)history.replaceState(null,'','#datasets');
    }
    render();
    if(!dsManage) $('#ds-search')?.focus({preventScroll:true});
  });
  host.addEventListener('change',event=>{
    if(event.target.id==='ds-draft')selectedScenarioDraft=event.target.value;
    if(event.target.matches('[data-bank-check],#ds-select-visible'))return batchChange(event.target);
    const key=event.target.dataset.dsSelect;
    if(!key) return;
    batchDatasets.selected.clear();
    if(key==='source'){
      Object.assign(datasetView,initialDatasetView,{source:event.target.value,query:datasetView.query,scope:datasetView.scope==='mine'&&!['text','table','all'].includes(event.target.value)?'all':datasetView.scope});
      history.replaceState(null,'',datasetView.source==='invoice'?'#datasets/invoice':'#datasets');
    }else{
      datasetView[key]=event.target.value;
      if(key==='status'&&datasetView.scope==='ready'&&event.target.value&&event.target.value!=='ready')datasetView.scope='all';
    }
    datasetView.open='';
    render();
  });
  host.addEventListener('input',event=>{
    if(event.isComposing)return;
    if(event.target.id==='ds-draft-filter'){
      draftQuery=event.target.value;
      draftFilter();return;
    }
    if(event.target.id!=='ds-search')return;
    datasetView.query=event.target.value;
    batchDatasets.selected.clear();
    datasetView.open='';
    render();
  });
}
let selectedScenarioDraft='',draftQuery='';
function draftShelf(){
  if(state.drafts===null)return `<div class="note" role="status">草稿暂时无法加载。${action('重新加载','refresh','','text-btn')}</div>`;
  if(!state.drafts?.length)return '';
  const options=state.drafts.map(d=>{
    const title=`${d.title}${d.published?' · 已发布过':''} · ${scenarioTypes[d.kind].name} · ${fmt(d.task_count)} 题 · ${date(d.updated_at)}`;
    return `<option value="${esc(d.id)}" ${d.id===selectedScenarioDraft?'selected':''}>${esc(title)}</option>`;
  });
  const pending=state.drafts.filter(d=>!d.published).length;
  return `<details class="ds-drafts" data-preserve="dataset-drafts" ${pending?'open':''}>
    <summary>场景草稿 <span id="ds-draft-count" role="status">${fmt(options.length)}</span><small>${pending?pending+' 份未发布':'均已发布过，可再次编辑'}</small></summary>
    <section class="panel ds-draft-shelf">
    ${options.length>1?`<input type="search" placeholder="搜索草稿" aria-label="搜索场景草稿" id="ds-draft-filter" value="${esc(draftQuery)}">`:''}
    <select id="ds-draft" aria-label="选择场景草稿">${options.join('')}</select>
    <div>${action('继续编辑','resume-draft','','btn small')}
      ${action('复制','bank-copy-draft','','btn small')}${action(icon('assistant')+'交给助手','discuss-draft','','btn small')}</div>
  </section></details>`;
}
function importMenu(label='导入',style='btn'){
  return `<details class="dropdown import-menu"><summary class="${style}">${label}</summary><div class="dropdown-menu">${action('CSV 或 Excel 表格','import-table','','menu-item')}${action('场景包','import-scenario','','menu-item')}${action('导入票据','import-invoices','','menu-item')}${action(projectLabel('图文问答','Document QA'),'visual-qa','','menu-item')}${action('从本地目录导入','import-dab','','menu-item')}${action('导入 JSON','import-json','','menu-item')}</div></details>`;
}
function datasetsPage() {
  const rows=datasetRows(), visible=rows.filter(datasetVisible);
  const error=state.official_dab?.error;
  const noMatch=datasetView.scope==='recent'&&!state.recent_dataset_ids?.length?'完成一次评测后，这里会显示最近使用的题集。':
    datasetView.scope==='mine'&&!rows.some(r=>publishedScenario(r.data))?'用 AI 构建题集，核对并发布后即可在这里评测。':'请调整筛选条件或搜索词。';
  return heading(names.datasets,action('AI 构建题集','build-scenario')+importMenu()+action(icon('plus')+'新建实验','new','','btn primary'))+
    '<div class="task-links">'+taskLinks()+'</div>'+draftShelf()+`<section class="panel ds-panel">
      ${datasetControls(rows,visible)}
      ${state.invoice_warning?'<div class="note error" role="alert">'+esc(state.invoice_warning)+'</div>':''}
      ${error?`<div class="note error" role="alert">${esc(error)}</div>`:''}
      ${visible.length?`<div class="table-wrap"><table class="ds-table"><thead><tr><th>数据集</th><th>主要考查能力</th><th class="numeric">题数</th><th>数据格式</th><th>状态</th><th class="numeric">操作</th></tr></thead>
        <tbody>${visible.map(datasetRow).join('')}</tbody></table></div>`:
        rows.length?empty('没有匹配的数据集',noMatch,'<button type="button" class="btn small" data-ds-reset="all">显示全部</button>'):empty('暂无数据集','可以导入本地目录或 JSON 文件。')}
    </section>${datasetVersion(rows)}`;
}
