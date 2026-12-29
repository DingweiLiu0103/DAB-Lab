// Data workbench: preserve local controls across polling. Never persist files or raw rows in browser storage.
const wbKinds={number:'数值',category:'类别',date:'日期',empty:'全空'};
const wbTasks={classification:'分类',regression:'回归',unsupervised:'仅特征 · 无监督'};
const wbScale={standard:'标准化 · 均值与标准差',minmax:'最小最大缩放 · 训练区间 0–1',robust:'稳健缩放 · 中位数与四分位距',none:'不缩放'};
const wbRelations={eq:'文本等于',ne:'文本不等于',contains:'文本包含',gt:'数值大于',ge:'数值大于等于',lt:'数值小于',le:'数值小于等于'};
const wbOps={divide:'相除 A / B',multiply:'相乘 A × B',add:'相加 A + B',subtract:'相减 A − B',square:'平方 A²',log1p:'自然对数 ln(1 + A)',year:'日期 → 年',month:'日期 → 月',weekday:'日期 → 星期几'};
const wbUnary=new Set(['square','log1p','year','month','weekday']);
const wbChoices=(items,value)=>Object.entries(items).map(([id,title])=>
  `<option value="${esc(id)}" ${String(value)===id?'selected':''}>${esc(title)}</option>`).join('');
function workbenchPage(){
  return heading(names.workbench,studioLink('training-data',names['training-data'],'right','btn'))+
    `<div class="studio lab-tools" id="workbench">
      <div id="wb-notice"></div>
      <section class="studio-section studio-form wb-source">
        <div class="lab-row">
          <label class="field">数据来源<select id="wb-source"></select></label>
          <label class="field" id="wb-upload" hidden>本地文件<input type="file" id="wb-file" accept=".csv,.xlsx"></label>
          <button type="button" class="btn primary" id="wb-inspect">${icon('data')} 分析数据</button>
        </div>
        <small id="wb-hint"></small>
      </section>
      <div id="wb-status" class="lab-status" role="status"></div>
      <div id="wb-intro" class="lab-intro">
        ${[['data','查看数据质量','识别空值、重复行与异常分布，查看数值列相关性。'],['workbench','准备特征','选择目标、保留列和派生字段。原表不会被更改。'],['automl','选择训练方式',`预览新表后，选择「${names.training}」或「${names.automl}」。`]].map(([glyph,title,body],i)=>
          `<section class="studio-section"><span class="studio-symbol">${icon(glyph)}</span><h2>${i+1}　${title}</h2><p>${body}</p></section>`).join('')}
      </div>
      <div id="wb-steps" hidden class="lab-steps" role="group" aria-label="数据处理步骤">
        ${['分析原表','清洗与特征','预览与保存'].map((t,i)=>`<button type="button" data-step="${i}"><span>${i+1}</span>${t}</button>`).join('')}
      </div>
      <div id="wb-analysis" hidden class="studio"></div>
      <form id="wb-config" hidden class="studio" novalidate></form>
      <section id="wb-result" hidden class="studio"></section>
    </div>`;
}
function wbSummary(table){
  const count=table.columns.length;
  const cells=count*table.rows;
  const items=[
    ['样本行数',fmt(table.rows),fmt(count)+' 列数据'],
    ['数值列',fmt(table.columns.filter(c=>c.kind==='number').length),fmt(table.columns.filter(c=>c.constant).length)+' 列全空或常量'],
    ['缺失单元格',fmt(table.missing),pct(table.missing/cells)+' 的单元格为空'],
    ['重复行',fmt(table.duplicates),'不含首次出现的行']
  ];
  return `<dl class="lab-metrics">${items.map(([label,n,detail])=>`<div><dt>${label}</dt><dd>${n}</dd><small>${detail}</small></div>`).join('')}</dl>`;
}
function wbHead(table){
  const header=table.columns.map(c=>`<th scope="col">${esc(c.name)}</th>`).join('');
  const rows=table.head.map((row,i)=>`<tr><th scope="row">${i+1}</th>${row.map(v=>
    `<td>${v?esc(v):'<span class="wb-null">空</span>'}</td>`).join('')}</tr>`).join('');
  return `<details class="lab-details"><summary>样本预览 · 前 ${table.head.length} 行</summary>
    <div class="table-wrap" tabindex="0"><table aria-label="预览数据行"><thead><tr><th>#</th>${header}</tr></thead><tbody>${rows}</tbody></table></div>
    <small>长单元格最多展示 64 字。预览含本地数据，请注意共享范围。</small></details>`;
}
function wbSpark(column){
  const values=column.bins||column.top?.map(c=>c.count);
  if(!values?.length)return '—';
  const top=Math.max(1,...values);
  const text=column.bins?'从小到大各区间样本数 '+values.join('、'):'高频类别 '+column.top.map(c=>c.value+' '+fmt(c.count)).join('，');
  const step=96/values.length;
  const bars=values.map((v,i)=>{
    const height=v?Math.max(2,Math.round(v*29/top)):0;
    return `<rect x="${i*step}" y="${30-height}" width="${step-2}" height="${height}" rx="1"/>`;
  }).join('');
  return `<svg class="wb-spark ${column.bins?'':'category'}" viewBox="0 0 96 30" role="img" aria-label="${esc(text)}">
    <title>${esc(text)}</title>${bars}</svg>`;
}
function wbFlag(column){
  if(column.constant)return '空列或常量';
  if(column.identifier)return '疑似编号';
  if(column.high_cardinality)return '类别较多';
  if(column.kind==='date')return '可提取年月';
  return column.outliers?fmt(column.outliers)+' 个离群值':'';
}
function wbColumnTable(table){
  const rows=table.columns.map(c=>{
    const note=wbFlag(c);
    const desc=c.bins?modelNumber(c.minimum)+' – '+modelNumber(c.maximum):c.top?.[0]?.value||'—';
    const stat=c.bins?'中位数 '+modelNumber(c.median)+' · 均值 '+modelNumber(c.mean):c.top?.length?'最常见 · '+fmt(c.top[0].count)+' 次':'';
    return `<tr><th scope="row">${esc(c.name)}${note?`<small class="wb-flag ${c.kind==='date'?'date':''}">${note}</small>`:''}</th>
      <td>${wbKinds[c.kind]}</td><td>${fmt(c.distinct)}</td><td>${c.missing?`<span class="wb-null">${fmt(c.missing)} · ${pct(c.missing/table.rows)}</span>`:'0'}</td>
      <td>${wbSpark(c)}</td><td>${esc(desc)}<small>${esc(stat)}</small></td></tr>`;
  }).join('');
  return `<div class="table-wrap wb-fields" tabindex="0"><table aria-label="字段分布">
    <thead><tr><th>字段</th><th>类型</th><th>不同值</th><th>缺失</th><th>分布</th><th>范围或高频值</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <small>类型和分布来自当前表格。数值列按等宽区间计数，离群值按 1.5 倍四分位距标记，类别列展示频次最高的五项。</small>`;
}
function wbCorrelations(table){
  if(!table.correlations.length)return '';
  const names=table.correlation_columns;
  const pairs=new Map();
  for(const c of table.correlations){
    const i=names.indexOf(c.left),j=names.indexOf(c.right);
    pairs.set(i+'-'+j,c); pairs.set(j+'-'+i,c);
  }
  const rows=names.map((name,i)=>`<tr><th scope="row">${esc(name)}</th>${names.map((right,j)=>{
    const pair=pairs.get(i+'-'+j);
    if(!pair)return `<td>${i===j?'1':'—'}</td>`;
    const tip=esc(name+' × '+right+' · '+fmt(pair.count)+' 个非空样本');
    const degree=Math.round(Math.abs(pair.r)*5);
    return `<td title="${tip}" class="wb-r${degree}${pair.r<0?' negative':''}">${pair.r.toFixed(2)}</td>`;
  }).join('')}</tr>`).join('');
  return `<details class="lab-details"><summary>数值列相关性 · ${names.length} 列</summary>
    <div class="table-wrap wb-heat" tabindex="0"><table aria-label="皮尔逊相关系数">
      <thead><tr><th>字段</th>${names.map(name=>`<th scope="col">${esc(name)}</th>`).join('')}</tr></thead>
      <tbody>${rows}</tbody></table></div>
    <small>前 20 个非常量数值列。每对列仅统计共同非空的样本，不足 3 个时留空。蓝色为正相关，红色为负相关。相关性不能证明因果关系。</small>
  </details>`;
}
function wbAnalysis(result){
  const t=result.table;
  return wbSummary(t)+studioSection('字段分析',wbColumnTable(t)+wbCorrelations(t)+wbHead(t),
    `<button class="btn primary small" type="button" data-wb-next>清洗与特征 ${icon('right')}</button>`)+
    `<div class="studio-submit"><small>原表 SHA-256 · ${esc(result.sha256.slice(0,12))}</small><button class="btn" type="button" data-wb-next>配置处理方案 ${icon('right')}</button></div>`;
}
function wbCheckbox(id,label,checked=false){
  return `<label class="lab-check"><input type="checkbox" id="${id}" ${checked?'checked':''}>${label}</label>`;
}
function wbFeatureList(columns){
  return columns.map((c,i)=>`<div class="wb-feature" data-col="${i}">
    <label class="lab-check"><input type="checkbox" data-wb-keep="${i}"><span>${esc(c.name)}</span></label>
    <small>${wbKinds[c.kind]} · ${fmt(c.distinct)} 个值${c.missing?' · 缺失 '+fmt(c.missing):''}</small>
    <span class="wb-flag ${c.kind==='date'?'date':''}">${wbFlag(c)}</span>
    <select data-wb-type="${i}" aria-label="${esc(c.name)} 的编码方式"><option value="auto">自动识别</option><option value="category">固定为类别</option></select>
  </div>`).join('');
}
function wbFields(result,source){
  const columns=result.table.columns;
  const isSample=source.startsWith('sample-');
  const defaultIndex=isSample?2:columns.length-1;
  const task=source==='sample-regression'||(!isSample&&columns[defaultIndex]?.kind==='number'&&columns[defaultIndex].distinct>50)?'regression':'classification';
  const targets=columns.map((c,i)=>`<option value="${i}" ${i===defaultIndex?'selected':''}>${esc(c.name)}</option>`).join('');
  return studioSection('任务与目标',`<div class="studio-form training-pair">
    <label class="field">任务类型<select id="wb-task">${wbChoices(wbTasks,task)}</select></label>
    <label class="field">目标列<select id="wb-target">${targets}</select></label></div>
    <small>请核对任务和目标列。保存时会将目标放在末列，目标不会参与特征计算。</small>
    <div class="studio-form wb-group-field"><label class="field">分组列（可选）<select id="wb-group">
      <option value="">按行划分</option>${columns.map((c,i)=>`<option value="${i}">${esc(c.name)}</option>`).join('')}</select>
      <small>同一客户、设备或门店有多行时，按组划分可避免同组跨训练与验证。首列只保存组号，训练和交叉验证均按组隔离。分组列不能缺失，不参与特征计算，实际留出比例可能有偏差。</small>
    </label></div>`)+
    studioSection('保留的原始特征',`<div class="wb-list">${wbFeatureList(columns)}</div>
      <div class="studio-submit"><small id="wb-count"></small>
      <div class="studio-actions"><button class="text-btn" type="button" id="wb-recommend">恢复建议</button>
      <button class="text-btn" type="button" id="wb-all">全选</button>
      <button class="text-btn" type="button" id="wb-none">清空</button></div></div>
      <small>默认排除疑似编号、日期、常量和高基数类别。编码如邮编时可以指定固定为类别。请移除通过答案计算出的列。</small>`)+
    studioSection('缺失标记与行筛选',`<div class="studio-form">
      <label class="field">额外视为缺失的文本<input id="wb-nulls" type="text" maxlength="779" placeholder="例如 NA, N/A, null, ?"></label>
      <small>以逗号分隔，最多 12 个，区分大小写。整格匹配后置空，对目标列同样生效。留空表示只将空格和空白单元格视为缺失。</small>
      <div id="wb-filters" class="studio-form"></div>
      <small>保留同时满足所有条件的行，最多 6 条。可按未保留的原始列筛选，不能按目标筛选。筛选列缺失的行会被移除。独立测试和预测不执行筛行。</small></div>`,
      `<button type="button" class="btn small" id="wb-filter">${icon('plus')} 添加条件</button>`)+
    studioSection('派生特征',`<div id="wb-formulas" class="studio-form"></div>
      <small>可以引用未保留的原始列，不能引用目标或其他派生列。最多 12 个派生特征。日期用 YYYY-MM-DD，星期一为 1。除数为 0、对数输入 ≤ −1 或来源缺失时结果留空。</small>`,
      `<button type="button" class="btn small" id="wb-add">${icon('plus')} 添加特征</button>`)+
    `<div class="training-pair lab-options">
      ${studioSection('保存前清洗',`<div class="studio-form">
        ${wbCheckbox('wb-dedup','删除同组内特征与目标完全相同的重复行',isSample)}
        ${wbCheckbox('wb-drop-target','删除目标为空的行')}
        ${wbCheckbox('wb-drop-missing','删除任一保留特征为空的行')}
        <small>先去掉单元格两侧空白，识别缺失标记并按条件筛行。再处理空目标、计算派生列、筛除缺失行，最后按结果去重。</small>
        <p>检查身份列和时间顺序</p><small>同一客户出现多次可指定分组列。时间相关样本请按时间另备独立测试集，避免把未来信息用于训练。</small>
      </div>`)}
      ${studioSection('在每次训练时处理',`<div class="studio-form">
        <label class="field">数值缺失<select id="wb-impute">${wbChoices({median:'训练中位数',mean:'训练均值',zero:'固定填 0'})}</select></label>
        ${wbCheckbox('wb-indicators','添加训练中出现过缺失的列的指示特征')}
        <label class="field">数值离群值<select id="wb-outliers">${wbChoices({none:'保留原值',iqr:'按 1.5 倍四分位距裁剪'})}</select></label>
        <label class="field">编码特征缩放<select id="wb-scaling">${wbChoices(wbScale)}</select></label>
        <small>只从训练行计算缩放参数。验证和预测值可能超出训练区间。</small>
        <label class="field">类别平衡<select id="wb-balance">${wbChoices({none:'不调整',random:'随机过采样',smote:'SMOTE · 仅纯数值列'})}</select></label>
        <label class="field">最多保留的编码特征数<input id="wb-select-k" type="number" min="0" max="128" step="1" required value="0"></label>
        <small>0 表示不筛选。分类按类间方差占比、回归按与目标的相关系数平方筛选。填补、裁剪、独热编码和筛选只拟合训练部分。过采样不影响评估样本。</small>
      </div>`)}
    </div>
    <div id="wb-config-error" role="alert" class="inline-error"></div>
    <div class="studio-submit"><button type="button" class="btn" data-wb-back>查看原表</button>
      <button type="submit" class="btn primary" id="wb-preview">生成处理预览 ${icon('right')}</button></div>`;
}
function wbPlan(result){
  const cols=result.table.columns;
  const task=$('#wb-task').value,supervised=task!=='unsupervised';
  const kept=$$('[data-wb-keep]:checked').filter(el=>!el.disabled).map(el=>Number(el.dataset.wbKeep));
  const derived=$$('.wb-formula').map(el=>{
    const op=el.querySelector('[data-op]').value;
    const name=el.querySelector('[data-output]').value.trim();
    const left=cols[el.querySelector('[data-left]').value]?.name;
    const right=cols[el.querySelector('[data-right]').value]?.name;
    return {op,name,left,...(wbUnary.has(op)?{}:{right})};
  });
  const filters=$$('.wb-filter').map(row=>({
    column:cols[row.querySelector('[data-filter-column]').value]?.name,
    op:row.querySelector('[data-filter-op]').value,value:row.querySelector('[data-filter-value]').value.trim()
  }));
  const missing_tokens=$('#wb-nulls').value.split(/[,，]/).map(v=>v.trim()).filter(Boolean);
  const group=supervised&&$('#wb-group').value!==''?cols[$('#wb-group').value].name:null;
  return {task,filters,missing_tokens,group,scaling:$('#wb-scaling').value,target:supervised?cols[$('#wb-target').value]?.name:null,features:kept.map(i=>cols[i].name),
    categorical:kept.filter(i=>$('[data-wb-type="'+i+'"]').value==='category').map(i=>cols[i].name),derived,
    deduplicate:$('#wb-dedup').checked,drop_target:supervised&&$('#wb-drop-target').checked,
    drop_missing:$('#wb-drop-missing').checked,impute:$('#wb-impute').value,indicators:$('#wb-indicators').checked,
    outliers:$('#wb-outliers').value,balance:task==='classification'?$('#wb-balance').value:'none',
    select_k:supervised?$('#wb-select-k').valueAsNumber:0};
}
function wbFormulaOptions(result,el){
  const current=$('#wb-task').value==='unsupervised'?-1:Number($('#wb-target').value);
  const group=current!==-1&&!el.classList.contains('wb-filter')?$('#wb-group').value:'';
  const eligible=result.table.columns.map((c,i)=>[i,c.name]).filter(([i])=>i!==current&&String(i)!==group);
  for(const select of el.querySelectorAll('[data-left],[data-right],[data-filter-column]')){
    const value=select.value;
    select.replaceChildren(new Option('选择列',''),...eligible.map(([i,title])=>new Option(title,String(i))));
    select.value=value;
    if(select.selectedIndex<0)select.selectedIndex=0;
  }
}
function wbAddFilter(result,prior){
  const row=document.createElement('div');
  row.className='wb-filter';
  row.innerHTML=`<label class="field">筛选原始列<select data-filter-column required></select></label>
    <label class="field">比较方式<select data-filter-op>${wbChoices(wbRelations,prior?.op)}</select></label>
    <label class="field">比较值<input type="text" data-filter-value maxlength="64" required></label>
    <button type="button" class="text-btn studio-danger" data-wb-remove>移除</button>`;
  $('#wb-filters').append(row);
  wbFormulaOptions(result,row);
  if(prior){
    row.querySelector('[data-filter-column]').value=String(result.table.columns.findIndex(c=>c.name===prior.column));
    row.querySelector('[data-filter-value]').value=prior.value;
  }
}
function wbAddFormula(result,prior){
  const row=document.createElement('div');
  row.className='wb-formula';
  row.innerHTML=`<label class="field">新列名<input data-output type="text" maxlength="80" placeholder="例如 客单价" required></label>
    <label class="field">计算方法<select data-op>${wbChoices(wbOps,prior?.op)}</select></label>
    <label class="field">来源 A<select data-left required></select></label><label class="field">来源 B<select data-right required></select></label>
    <button type="button" class="text-btn studio-danger" data-wb-delete>移除</button>`;
  $('#wb-formulas').append(row);
  wbFormulaOptions(result,row);
  if(prior){
    row.querySelector('[data-output]').value=prior.name;
    for(const key of ['left','right'])if(prior[key])row.querySelector('[data-'+key+']').value=String(result.table.columns.findIndex(c=>c.name===prior[key]));
  }
  const method=row.querySelector('[data-op]'),right=row.querySelector('[data-right]');
  const sync=()=>{right.disabled=right.closest('label').hidden=wbUnary.has(method.value);};
  method.onchange=sync;
  sync();
}
function wbTrainingInfo(lineage){
  const p=lineage.plan;
  const impute={median:'中位数',mean:'均值',zero:'0'}[p.impute];
  const choices=['数值空缺填'+impute,'类别独热编码'];
  choices.push(wbScale[p.scaling||'standard'].split(' · ')[0]);
  if(p.indicators)choices.push('缺失指示列');
  if(p.outliers==='iqr')choices.push('IQR 裁剪');
  if(p.select_k)choices.push('最多 '+p.select_k+' 个编码特征');
  if(p.balance!=='none')choices.push(p.balance==='random'?'随机过采样':'SMOTE');
  return names.workbench+' · '+wbTasks[p.task]+(p.target?' · 目标「'+p.target+'」':'')+(p.group?' · 按「'+p.group+'」分组':'')+' · '+choices.join('、');
}
function wbPrepared(result,title){
  const {lineage:l,profile,table,target_copies}=result,p=l.plan;
  const stats=[['原始行数',l.original_rows],['保留行数',l.rows],['移除重复行',l.removed.duplicates],['移除缺失行',l.removed.missing_features+l.removed.missing_target]];
  const save=`<div class="studio-form">
      <label class="field">新数据集名称<input id="wb-name" type="text" required maxlength="60" value="${esc(title)}"></label>
      <small>预览保留约 10 分钟。保存占一个数据集名额，不会自动训练。导出的 CSV 保留待训练时处理的空值和类别。</small>
      <div class="studio-submit"><button class="btn" type="button" data-wb-edit>修改方案</button><div class="studio-actions">
        <button class="btn ${p.task==='unsupervised'?'primary':''}" type="button" id="wb-save">保存新版本</button>
        ${p.task!=='unsupervised'?`<button class="btn primary" type="button" id="wb-auto">保存并进入${names.automl} ${icon('arrow')}</button>`:''}
      </div></div><div id="wb-save-error" class="inline-error" role="alert"></div>
    </div>`;
  return `<dl class="lab-metrics">${stats.map(([label,n])=>`<div><dt>${label}</dt><dd>${fmt(n)}</dd></div>`).join('')}</dl>
    ${target_copies.length?`<div class="note warn" role="alert">以下特征与目标逐行相同，可能泄露答案，请重新核对选列。${target_copies.map(esc).join('、')}</div>`:''}
    ${studioSection('保存处理版本',`<p>${esc(wbTrainingInfo(l))}</p>
      ${p.filters?.length?`<p>按 ${p.filters.length} 条条件先移除 ${fmt(l.removed.filtered)} 行，再清洗剩余行。</p>`:''}
      ${p.missing_tokens?.length?`<p>以下文本在原表中视为空值。${p.missing_tokens.map(esc).join('、')}</p>`:''}${wbHead(table)}<div id="wb-save-panel">${save}</div>`,`<small>版本 ${esc(l.version.slice(0,10))}</small>`)}
    ${studioSection('训练预检',`<p>使用默认 20% 留出。正式训练会按实际配置重新拟合特征处理。</p>${distribution(profile)}`)}
    ${studioSection('处理后字段',wbColumnTable(table)+wbCorrelations(table))}
  `;
}

function wbLinks(id,lineage){
  const automl=lineage.plan.task!=='unsupervised'?studioLink('automl?dataset='+id,names.automl,'arrow','btn primary small'):'';
  const download=lineage.csv_export?`<a class="text-btn" href="/api/training/datasets/${esc(id)}/csv" download>下载 CSV</a>`:'<small>含疑似公式的内容，已停用 CSV 下载</small>';
  return `<div class="studio-actions">${download}${studioLink('training?dataset='+id,names.training,'arrow','btn small')}${automl}</div>`;
}
function wbLineage(d){
  const l=d.workbench,p=l.plan;
  if(l.asset_version){
    const t=projectLabel,s=l.sampling;
    return `<details class="lab-details wb-lineage" translate="no"><summary>${t('项目表','Project table')} · ${fmt(l.rows)} / ${fmt(l.original_rows)}</summary>
      <p>${t('来源版本','Source version')} · ${esc(l.asset_version.slice(0,12))}</p>
      <p>${s.method==='equals'?esc(s.column)+' = '+esc(s.value):t('全部样本','All rows')}</p>
      <p>${t('特征','Features')} · ${esc(p.features.join(', '))}</p>
      <p>${t('目标','Target')} · ${esc(p.target)} · ${t('实体','Entity')} · ${esc(p.group||'—')}</p></details>`;
  }
  const source=l.source_name||(l.sample?'内置样例':'临时上传');
  const rows=[['原始数据',source+' · '+fmt(l.original_rows)+' 行'],['处理后',fmt(l.rows)+' 行 · '+(p.features.length+p.derived.length)+' 个特征'],
    ['保留原列',p.features.join('、')||'无'],['指定类别',p.categorical.join('、')||'自动识别'],
    ['划分单位',p.group?'按「'+p.group+'」分组，首列保存组号':'按行'],
    ['缺失标记',p.missing_tokens?.join('、')||'仅空白'],
    ...(p.filters||[]).map(f=>['行筛选',f.column+' '+wbRelations[f.op]+' '+f.value]),
    ['清洗规则',[p.drop_target&&'删除缺失目标',p.drop_missing&&'删除缺失特征',p.deduplicate&&'去重'].filter(Boolean).join('、')||'保留所有行'],
    ...p.derived.map(f=>[f.name,wbOps[f.op]+' · '+[f.left,f.right].filter(Boolean).join('、')]),
    ['训练时',wbTrainingInfo(l)],['原表 SHA-256',l.source_sha256],['版本 SHA-256',l.version]];
  return `<details class="lab-details wb-lineage"><summary>处理方案 · ${esc(wbTasks[p.task])}${p.target?' · '+esc(p.target):''} · ${fmt(l.rows)} 行</summary>
      <dl>${rows.map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
      ${l.csv_export?`<a class="text-btn" download href="/api/training/datasets/${esc(d.id)}/csv">下载处理后的 CSV</a>`:'<small>含疑似公式的内容，已停用 CSV 下载</small>'}
    </details>`;
}
function wbReuse(columns,apply){
  const list=state.training.datasets.filter(d=>d.kind==='csv'&&d.workbench&&d.workbench.source_columns.every(k=>columns.some(c=>c.name===k)));
  if(!list.length)return;
  const box=document.createElement('div');
  box.className='lab-row studio-form';
  box.innerHTML=`<label class="field">复用相同列名的处理方案<select id="wb-prior"></select></label>
    <button type="button" class="btn" id="wb-apply">载入方案</button>`;
  $('#wb-config').prepend(box);
  $('#wb-prior').replaceChildren(...list.map((d,i)=>new Option(d.name+' · '+wbTasks[d.workbench.plan.task],String(i))));
  $('#wb-apply').onclick=()=>apply(list[Number($('#wb-prior').value)].workbench.plan);
}
function wbSetupConfig(result,source,invalidate){
  const form=$('#wb-config'),cols=result.table.columns;
  form.innerHTML=wbFields(result,source);
  const task=$('#wb-task'),target=$('#wb-target'),group=$('#wb-group');
  const list=$$('.wb-feature');
  function update(mode,prior){
    const noTarget=task.value==='unsupervised';
    if(group.value===target.value)group.value='';
    for(const option of group.options)option.disabled=option.value===target.value;
    for(const [el,disabled] of [[target,noTarget],[group,noTarget],[$('#wb-drop-target'),noTarget],[$('#wb-select-k'),noTarget],[$('#wb-balance'),task.value!=='classification']]){
      el.disabled=el.closest('label').hidden=disabled;
    }
    let total=0;
    list.forEach((row,i)=>{
      const c=cols[i],keep=row.querySelector('[data-wb-keep]'),type=row.querySelector('[data-wb-type]');
      const isTarget=!noTarget&&i===Number(target.value);
      const isGroup=!noTarget&&String(i)===group.value;
      keep.disabled=isTarget||isGroup;
      const suggested=!c.constant&&!c.identifier&&!c.high_cardinality&&c.kind!=='date';
      if(mode||keep.disabled)keep.checked=!keep.disabled&&(mode==='prior'?prior.features.includes(c.name):mode==='all'||(mode==='suggest'&&suggested));
      type.disabled=!keep.checked;
      if(mode==='prior'||mode==='suggest')type.value=prior?.categorical.includes(c.name)?'category':'auto';
      if(keep.checked)total++;
      row.classList.toggle('is-target',keep.disabled);
      row.querySelector('.wb-flag').textContent=isTarget?'目标列':isGroup?'分组列':wbFlag(c);
    });
    const forms=$$('.wb-formula');
    $('#wb-count').textContent='已选 '+total+' 个原始特征 · '+forms.length+' 个派生特征';
    $('#wb-add').disabled=forms.length>=12;
    $('#wb-filter').disabled=$$('.wb-filter').length>=6;
    $('#wb-config-error').textContent='';
    invalidate();
  }
  wbReuse(cols,p=>{
    task.value=p.task;
    if(p.target)target.value=String(cols.findIndex(c=>c.name===p.target));
    group.value=p.group?String(cols.findIndex(c=>c.name===p.group)):'';
    $('#wb-filters').replaceChildren();
    $('#wb-nulls').value=(p.missing_tokens||[]).join(', ');
    $('#wb-scaling').value=p.scaling||'standard';
    for(const f of p.filters||[])wbAddFilter(result,f);
    $('#wb-formulas').replaceChildren();
    for(const f of p.derived)wbAddFormula(result,f);
    for(const [id,value] of [['dedup',p.deduplicate],['drop-target',p.drop_target],['drop-missing',p.drop_missing],['indicators',p.indicators]])$('#wb-'+id).checked=value;
    for(const [id,value] of [['impute',p.impute],['outliers',p.outliers],['balance',p.balance],['select-k',p.select_k]])$('#wb-'+id).value=value;
    update('prior',p);
    toast('已载入处理方案，请核对后重新预览');
  });
  form.oninput=event=>{
    if(event.target.id==='wb-prior')return;
    invalidate();
    $('#wb-config-error').textContent='';
  };
  form.onchange=event=>{
    if(event.target.id==='wb-prior')return;
    if([target,task,group].includes(event.target))for(const row of $$('.wb-formula,.wb-filter'))wbFormulaOptions(result,row);
    update();
  };
  form.onclick=event=>{
    const btn=event.target.closest('button');
    if(!btn)return;
    if(btn.hasAttribute('data-wb-delete')){btn.closest('.wb-formula').remove();update();}
    if(btn.hasAttribute('data-wb-remove')){btn.closest('.wb-filter').remove();update();}
    if(btn.id==='wb-filter'){
      wbAddFilter(result);update();$('#wb-filters .wb-filter:last-child select').focus();
    }
    if(btn.id==='wb-add'){
      wbAddFormula(result);update();$('#wb-formulas .wb-formula:last-child input').focus();
    }
    for(const [id,mode] of [['all','all'],['none','none'],['recommend','suggest']])if(btn.id==='wb-'+id)update(mode);
  };
  update('suggest');
}
async function wbInput(key,file){
  if(key.startsWith('sample-'))return {source:'sample',sample:key.slice(7)};
  if(key!=='upload')return {source:'dataset',dataset_id:key};
  const format=file?.name.split('.').at(-1).toLowerCase();
  if(!['csv','xlsx'].includes(format))throw Error('请先选择 CSV 或 XLSX 文件。');
  if(format==='xlsx'&&file.size>4*1024*1024)throw Error('Excel 文件不能超过 4 MiB。');
  return {source:'upload',format,data:await encodeTrainingFile(file)};
}

function syncWorkbench(){
  const root=$('#workbench'),t=state.training;
  if(!root)return;
  const online=t.worker?.workbench;
  $('#wb-notice').innerHTML=trainingAlert()+(t.worker&&!online?'<div class="note warn">请升级训练服务以启用数据处理。</div>':'');
  if(root.dataset.ready){root.update();return;}
  root.dataset.ready='1';
  const button=$('#wb-inspect'),source=$('#wb-source'),file=$('#wb-file'),status=$('#wb-status');
  const pages=[$('#wb-analysis'),$('#wb-config'),$('#wb-result')],steps=$$('#wb-steps button');
  const [analysis,config,preview]=pages;
  let busy=false,examined=null,prepared=null,requested=route.labOptions?.get('dataset')||'sample-classification';
  const current=()=>root.isConnected;
  function update(){
    const items=state.training.datasets.filter(d=>d.kind==='csv');
    const key=items.map(d=>d.id).join();
    if(!busy&&source.dataset.list!==key){
      const previous=source.value,id=previous||requested;
      source.dataset.list=key;
      source.replaceChildren(new Option('示例 · 客户流失分类','sample-classification'),new Option('示例 · 客户消费回归','sample-regression'),
        new Option('上传本地 CSV / Excel','upload'),...items.map(d=>new Option(d.name+(d.owner?' · '+d.owner:''),d.id)));
      if(![...source.options].some(o=>o.value===id))source.add(new Option('原数据集不可用，请重新选择','',false,true));
      else source.value=id;
      if(previous!==source.value)reset();
    }
    source.disabled=file.disabled=busy;
    button.disabled=busy||!state.training.worker?.workbench||!source.value;
    $('#wb-steps').inert=busy;
    for(const el of pages)el.inert=busy;
    $('#wb-preview')?.toggleAttribute('disabled',busy||!state.training.worker?.workbench);
    $('#wb-save')?.toggleAttribute('disabled',busy);
    $('#wb-auto')?.toggleAttribute('disabled',busy);
    root.setAttribute('aria-busy',String(busy));
  }
  root.update=update;
  function reset(){
    examined=null;
    invalidate();
    requested=source.value||requested;
    status.textContent='';
    analysis.replaceChildren(); config.replaceChildren();
    show(-1);
    const upload=source.value==='upload';
    $('#wb-upload').hidden=!upload;
    $('#wb-hint').textContent=upload?
      '首行是列名。UTF-8 CSV 限 16 MiB、2 万行、129 列。Excel 仅读首张工作表，限 4 MiB、5,000 行、40 列，请先将公式转为值。':
      !source.value?'找不到对应的训练数据集。':source.value.startsWith('sample-')?
      '303 行合成客户数据，含编号、日期、缺失值、重复行和类别列。目标在表格中间。':
      '按已保存的表格重新分析。清洗后另存一份，不继承之前训练时的处理设置。';
  }
  function show(n,focus=false){
    $('#wb-intro').hidden=n!==-1;$('#wb-steps').hidden=n===-1;
    pages.forEach((p,i)=>{
      p.hidden=i!==n;
      steps[i].disabled=i===2&&!prepared;
      if(i===n)steps[i].setAttribute('aria-current','step');else steps[i].removeAttribute('aria-current');
    });
    status.textContent='';
    if(focus){
      steps[n].focus({preventScroll:true});
      $('#wb-steps').scrollIntoView({block:'start'});
    }
  }
  function invalidate(){
    prepared=null;steps[2].disabled=true;preview.replaceChildren();
  }
  source.onchange=()=>{file.value='';reset();update();};
  file.onchange=reset;
  steps.forEach((s,i)=>s.onclick=()=>show(i,true));
  root.addEventListener('click',e=>{
    if(e.target.closest('[data-wb-next],[data-wb-edit]'))show(1,true);
    if(e.target.closest('[data-wb-back]'))show(0,true);
  });
  async function inspect(plan){
    if(busy||!current()||!source.value)return;
    const error=plan?$('#wb-config-error'):status;
    const submit=plan?$('#wb-preview'):null;
    const label=submit?.innerHTML;
    busy=true;
    if(!plan)reset();
    error.textContent='';
    if(submit)submit.textContent='正在生成处理预览…';
    else status.textContent='正在读取表格…';
    update();
    try{
      const body=await wbInput(source.value,file.files[0]);
      if(!current())return;
      if(plan)Object.assign(body,{plan,sha256:examined.sha256});
      const {id}=await api('/api/training/workbench',body);
      const result=await waitForTrainingCheck(id,current,s=>{
        (submit||status).textContent=s==='queued'?'等待训练服务…':plan?'正在检查处理结果…':'正在分析数据分布…';
      });
      if(!current()||!result)return;
      if(result.status==='failed')throw Error(result.error);
      if(!plan){
        examined=result;
        analysis.innerHTML=wbAnalysis(result);
        wbSetupConfig(result,source.value,invalidate);
      }else{
        prepared={id,...result};
        const base=result.lineage.source_name||file.files[0]?.name.replace(/\.[^.]+$/,'')||uiText(source.value==='sample-regression'?'客户消费':'客户流失');
        let name=base.slice(0,48)+' · '+uiText('已处理');
        let index=1;
        while(state.training.datasets.some(d=>d.name===name))name=base.slice(0,48)+' · '+uiText('已处理')+' '+(++index);
        preview.innerHTML=wbPrepared(result,name);
        $('#wb-save').onclick=()=>save(false);
        if($('#wb-auto'))$('#wb-auto').onclick=()=>save(true);
      }
      busy=false;update();
      show(plan?2:0,true);
    }catch(exc){
      if(current()){
        status.textContent='';error.textContent=exc.message;
        error.scrollIntoView({block:'nearest'});
      }
    }finally{
      if(submit)submit.innerHTML=label;
      busy=false;if(current())update();
    }
  }
  async function save(auto){
    if(!prepared||busy||!$('#wb-name').reportValidity())return;
    const name=$('#wb-name').value.trim(),l=prepared.lineage;
    const error=$('#wb-save-error');
    busy=true;update();error.textContent='';
    try{
      const {id}=await api('/api/training/prepared',{name,version:l.version,check_id:prepared.id});
      if(!current())return;
      $('#wb-save-panel').innerHTML=`<div class="lab-saved"><b>已保存「${esc(name)}」</b>${wbLinks(id,l)}</div>`;
      toast('新数据集已保存');
      await refresh();
      if(current()&&auto)location.hash='automl?dataset='+id;
    }catch(exc){
      if(current())error.textContent=exc.message;
    }finally{
      busy=false;if(current())update();
    }
  }
  button.onclick=()=>inspect();
  config.onsubmit=e=>{
    e.preventDefault();
    if(!config.reportValidity())return;
    const plan=wbPlan(examined);
    if(!plan.features.length&&!plan.derived.length){$('#wb-config-error').textContent='请至少保留或派生一个特征。';return;}
    inspect(plan);
  };
  update();reset();
}
