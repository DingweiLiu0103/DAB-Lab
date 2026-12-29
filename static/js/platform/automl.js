// AutoML uses the same bounded trainer, account and submission receipt as a manual job.
function autoMLPage(){
  const data=`<div class="studio-form">
    <label class="field">任务名称<input type="text" maxlength="60" id="auto-name" required placeholder="例如，客户流失预测"></label>
    <label class="field">训练数据<select id="auto-source" required></select></label>
    <label class="field" id="auto-upload" hidden>临时上传 CSV<input id="auto-file" type="file" accept=".csv"></label>
    <small id="auto-input-hint"></small>
    <div class="training-pair">
      <label class="field">任务类型<select id="auto-task"><option value="classification">分类</option><option value="regression">回归</option></select></label>
      <label class="field">优化指标<select id="auto-metric"></select></label>
    </div>
    <small id="auto-goal"></small></div>`;
  const split=`<div class="studio-form">
    <div class="training-pair">
      <label class="field">交叉验证<select id="auto-folds"><option value="3">3 折</option><option value="5">5 折</option></select></label>
      <label class="field">最终留出比例（%）<input type="number" id="auto-percent" min="10" max="40" value="20" required></label></div>
    <label class="field">划分与搜索种子<input type="number" min="0" max="2147483647" value="42" id="auto-seed" required></label>
    <small id="auto-split-hint"></small>
    <label class="field">搜索策略<select id="auto-strategy"><option value="grid">网格搜索 · 轮流覆盖各算法</option><option value="random">随机搜索 · 按种子打乱各算法的组合</option>
      <option value="bayes">贝叶斯搜索 · 根据已完成的分折得分选下一组</option></select></label>
    <label><input type="checkbox" id="auto-interactions"> 尝试二阶特征交互</label>
    <small>额外候选使用编码后不同特征的两两乘积。每折限 2–24 个特征。</small>
    <label><input type="checkbox" id="auto-blend"> 保留一组预算做折外融合</label>
    <small>在支持的不同算法中取前两名，平均各折的类别概率或回归值。时间不足时跳过。</small>
    <div class="training-pair">
      <label class="field">配置上限（2–${autoMLCatalog.max_trials}）<input type="number" id="auto-budget" value="8" min="2" max="${autoMLCatalog.max_trials}" required></label>
      <label class="field">搜索预算（秒）<input type="number" id="auto-seconds" value="600" min="30" max="1200" required></label></div>
    <small>每项配置结束后检查时间，到限即停止搜索并重训最佳模型。整个任务最长 30 分钟，含最后一次训练。</small>
    <div class="training-pair" id="auto-neural" hidden>
      <label class="field">PyTorch 设备<select id="auto-device"><option value="cpu">CPU</option><option value="cuda">GPU</option></select></label>
      <label class="field">每次训练轮数<input type="number" id="auto-epochs" value="8" min="1" max="30" required></label>
    </div>${allocationFields('auto')}</div>`;
  const methods=`<div class="studio-actions auto-presets">${[['start','推荐组合'],['trees','提升树'],['torch','PyTorch'],['all','全选'],['none','清空']].map(([k,name])=>
    `<button type="button" class="text-btn" data-auto-pick="${k}">${name}</button>`).join('')}</div>
    <div id="auto-methods"></div>
    <details class="lab-details" id="auto-spaces"><summary>调整参数范围<span id="auto-range-count"></span></summary>
      <div class="lab-row studio-form">
        <label class="field">选择要调整的算法<select id="auto-space-method"></select></label>
        <button class="btn small" type="button" id="auto-space-reset">恢复默认范围</button>
      </div>
      <small>勾选参与搜索的候选值。每个参数至少保留一个，组合数受配置上限与时间预算限制。</small>
      <div id="auto-ranges"></div>
    </details>`;
  const budget=`<div class="auto-count" id="auto-count" aria-live="polite"></div>
      <p>每组参数使用相同的训练集内分折。按各折均值排名，分数相同时优先选择波动较小的配置，再按试验顺序决定。仅对最佳配置做最终留出评估。</p>
      <small>搜索只占一个队列名额，只保存最佳模型。scikit-learn 和提升树使用 CPU，PyTorch 模型可选择 GPU。</small>`;
  return heading(names.automl,studioLink('workbench',names.workbench,'workbench','btn'))+
    `<form class="studio lab-tools" id="automl-form">
      <div id="auto-notice"></div>
      <div id="auto-settings" class="auto-layout">
        <div class="studio">${studioSection('数据与目标',data)}${studioSection('验证与预算',split)}${studioSection('预计工作量',budget)}</div>
        <div class="studio">${studioSection('候选算法',methods,'<small id="auto-selected"></small>')}</div>
      </div>
      <section class="studio-section">
        <div id="auto-pending" class="note warn" hidden>有一笔训练提交未收到确认。请先查询，避免重复提交。
          <div class="studio-actions"><button type="button" class="text-btn" id="auto-lookup">查询原任务</button>
          <button type="button" class="text-btn" id="auto-dismiss">已核对，忽略回执</button></div></div>
        <div id="auto-error" role="alert" class="inline-error"></div>
        <div id="auto-output" role="status" aria-live="polite"></div>
        <div class="studio-submit"><small id="auto-state">先预检数据并查看搜索计划，此步不会训练模型。</small>
          <div class="studio-actions">
            <button type="button" id="auto-preview" class="btn">${icon('data')} 预览搜索计划</button>
            <button type="submit" id="auto-submit" class="btn primary" disabled>${icon('run')} 开始自动选模</button>
          </div>
        </div>
      </section>
    </form>`;
}
function autoMetric(key){
  return key==='accuracy'?'准确率':modelMetrics[key];
}
function autoMethodList(task,picked){
  const methods=autoMLCatalog.methods[task];
  const feature=id=>trainingAlgorithms[id].category;
  const groups=[
    ['线性模型、判别与概率模型',methods.filter(id=>['线性模型','判别分析','概率模型','贝叶斯方法','稳健回归'].includes(feature(id)))],
    ['近邻与核方法',methods.filter(id=>['支持向量机','近邻方法','邻近方法','核方法'].includes(feature(id)))],
    ['树模型与集成学习',methods.filter(id=>['树模型','集成学习'].includes(feature(id)))],
    ['梯度提升',methods.filter(id=>feature(id)==='梯度提升')],
    ['深度学习',methods.filter(id=>feature(id).includes('深度学习'))]
  ];
  return groups.map(([title,ids])=>`<fieldset class="auto-group"><legend>${title}</legend>
    <div>${ids.map(id=>`<label class="lab-check" title="${esc(trainingAlgorithms[id].description)}">
      <input type="checkbox" value="${id}" data-auto-algorithm ${picked.includes(id)?'checked':''}><span>${esc(trainingAlgorithms[id].name)}</span>
    </label>`).join('')}</div></fieldset>`).join('');
}
function autoParameters(settings){
  const parts=Object.entries(settings.params||{}).map(([k,v])=>{
    const field=trainingFields[k];
    return (field?.label||k)+' '+(field?.options?.[v]??v);
  });
  if(settings.interactions)parts.push('二阶特征交互');
  if(settings.blend)parts.push('折外等权融合',...(settings.members||[]).map(m=>trainingAlgorithms[m.algorithm].name+(m.interactions?'（交互）':'')));
  if(settings.epochs)parts.push('学习率 '+modelNumber(settings.lr),settings.epochs+' 轮',settings.device.toUpperCase());
  return parts.join(' · ')||'默认配置';
}
function autoRanges(id,ranges){
  if(!id)return '<p>请选择至少一个候选算法。</p>';
  const fields=Object.entries(autoMLCatalog.spaces[id]);
  if(!fields.length)return '<p>这个算法使用固定参数，只有一组配置。</p>';
  return fields.map(([key,values])=>{
    const field=trainingFields[key];
    const text=key==='lr'?'学习率':field.label;
    return `<fieldset class="auto-group" data-axis="${key}"><legend>${esc(text)}</legend>
      <div>${values.map((v,i)=>`<label class="lab-check">
        <input type="checkbox" value="${i}" ${(ranges[id]?.[key]||values).includes(v)?'checked':''} ${values.length===1?'disabled':''}>
        ${esc(field?.options?.[v]??modelNumber(v))}</label>`).join('')}</div></fieldset>`;
  }).join('');
}
function autoSize(id,ranges){
  return Object.entries(autoMLCatalog.spaces[id]).reduce((size,[key,values])=>
    size*(ranges[id]?.[key]||values).length,1);
}
function setupAutoRanges(update,invalidate){
  const select=$('#auto-space-method'),axes=$('#auto-ranges');
  let ranges={};
  function paint(){
    axes.innerHTML=autoRanges(select.value,ranges);
  }
  select.onchange=paint;
  $('#auto-space-reset').onclick=()=>{
    delete ranges[select.value];paint();invalidate();update();
  };
  axes.oninput=event=>{
    const group=event.target.closest('[data-axis]');
    if(!group)return;
    const id=select.value,key=group.dataset.axis;
    const choices=autoMLCatalog.spaces[id][key];
    const values=[...group.querySelectorAll('input:checked')].map(el=>choices[Number(el.value)]);
    if(!values.length){
      event.target.checked=true;
      toast('每个参数至少保留一个候选值');
      return;
    }
    ranges[id]||={};
    if(values.length===choices.length)delete ranges[id][key];
    else ranges[id][key]=values;
    if(!Object.keys(ranges[id]).length)delete ranges[id];
  };
  return {
    reset(previous){
      ranges=structuredClone(previous||{});
      delete select.dataset.list;
    },
    read(ids){return Object.fromEntries(ids.filter(id=>ranges[id]).map(id=>[id,ranges[id]]));},
    sync(ids){
      const key=ids.join();
      const changed=select.dataset.list!==key;
      if(changed){
        const prev=select.value;
        select.dataset.list=key;
        select.replaceChildren(...ids.map(id=>new Option(trainingAlgorithms[id].name,id)));
        if(ids.includes(prev))select.value=prev;
        select.disabled=$('#auto-space-reset').disabled=!ids.length;
        paint();
      }
      const narrowed=ids.filter(id=>ranges[id]).length;
      for(const opt of select.options){
        const id=opt.value;
        const title=trainingAlgorithms[id].name+' · '+autoSize(id,ranges)+' 组'+(ranges[id]?' · 已调整':'');
        if(opt.textContent!==title)opt.textContent=title;
      }
      $('#auto-range-count').textContent=narrowed?' · 已调整 '+narrowed+' 种算法':'';
    }
  };
}
function autoPreview(result,settings,folds){
  const rows=result.planned.map(({settings:s,error},i)=>`<tr><td>${i+1}</td>
    <th scope="row">${esc(trainingAlgorithms[s.algorithm].name)}</th><td>${esc(autoParameters(s))}</td>
    <td>${error?`<span class="studio-danger">${esc(error)}</span>`:'可训练'}</td></tr>`).join('');
  const actual=result.planned.length;
  return `<div class="auto-review">
    <h2>搜索计划 · ${actual} 组配置</h2>
    ${settings.strategy==='bayes'?'<p>下表为初始候选示例。每种算法先试一组，再根据已完成的分折得分动态选取，实际参数见排行榜。</p>':''}
    <p>${folds} 折 · ${autoMetric(settings.metric)} · ${settings.seconds} 秒搜索预算。
      最多拟合 ${actual*folds+1} 次，含最终重训。${actual<settings.budget?'参数组合已全部列出，实际配置少于上限。':''}</p>
    <div class="table-wrap" tabindex="0"><table aria-label="AutoML 搜索计划">
      <thead><tr><th>#</th><th>算法</th><th>参数</th><th>预检</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${distribution(result.profile)}</div>`;
}

function autoRanked(board){
  return [...board.trials].sort((x,y)=>(x.rank??Infinity)-(y.rank??Infinity)||x.id-y.id);
}
function exportAutoTrials(job){
  const board=job.validation?.automl;
  if(!board)return;
  const keys=autoMLCatalog.metrics[job.config.automl.task];
  const folds=Array.from({length:board.folds},(_,i)=>i+1);
  const values=[['排名','试验编号','状态','算法','设备','候选配置 JSON','优化指标','选中','用时（秒）',
    ...folds.map(i=>'第 '+i+' 折'),...keys.flatMap(k=>[autoMetric(k)+'均值',autoMetric(k)+'标准差']),'提示']];
  for(const row of autoRanked(board)){
    values.push([row.rank,row.id,row.status==='done'?'成功':'失败',trainingAlgorithms[row.settings.algorithm].name,
      row.settings.device,JSON.stringify(row.settings),autoMetric(board.metric),board.winner===row.id?'是':'否',row.seconds,
      ...folds.map(i=>row.fold_scores?.[i-1]),...keys.flatMap(k=>[row.summary?.[k]?.mean,row.summary?.[k]?.std]),row.error||row.warning]);
  }
  const cell=v=>{
    if(v==null)return '';
    if(typeof v==='number')return String(v);
    const prefix=/^\s*[=+@＝＋＠－-]/.test(v)?"'":'';
    return '"'+prefix+v.replaceAll('"','""')+'"';
  };
  const csv=values.map(row=>row.map(cell).join(',')).join('\r\n');
  downloadLocalFile('automl-'+job.id+'.csv',new Blob(['\uFEFF',csv],{type:'text/csv;charset=utf-8'}));
}
function autoTrialConfig(options){
  const job=state.training.jobs.find(j=>j.id===options.get('from'));
  const row=job?.validation?.automl?.trials.find(r=>r.status==='done'&&String(r.id)===options.get('trial'));
  if(!row||!Object.hasOwn(trainingAlgorithms,row.settings.algorithm))return;
  // Keep only the shared input and split. An unrelated winner may have different layers and parameters.
  const {name,source,dataset_id,split,preprocessing}=job.config;
  return {name:name.slice(0,43)+' · 试验 '+row.id,source,dataset_id,split,preprocessing,...row.settings};
}
function autoMLBoard(job){
  const a=job.config.automl;
  if(!a)return '';
  const b=job.validation?.automl;
  const label=autoMetric(a.metric);
  const header=`<p>${label} · ${autoMLCatalog.minimize.includes(a.metric)?'越低越好':'越高越好'} · ${job.config.split.folds} 折均值
    · ${a.strategy==='bayes'?'贝叶斯搜索':a.strategy==='grid'?'网格搜索':'随机搜索'} · 上限 ${a.budget} 组 / ${fmt(a.seconds)} 秒</p>`;
  const replay=studioLink('automl?from='+job.id,'复用搜索方案','replay');
  if(!b)return studioSection('AutoML 排行榜',header+`<small>${esc(a.algorithms.map(k=>trainingAlgorithms[k]?.name||k).join('、'))}</small>
    <p>${liveStatus(job.status)?'完成第一组配置后将在这里显示结果。':'没有已完成的搜索记录。'}</p>`,replay);
  const sorted=autoRanked(b);
  const done=sorted.filter(r=>r.status==='done'),best=done[0],winner=b.winner===best?.id&&!!best;
  const rows=sorted.map(row=>{
    const s=row.settings,valid=row.status==='done',title=trainingAlgorithms[s.algorithm].name;
    const more=valid?`<p>各折${label}　${row.fold_scores.map(v=>formatModelMetric(a.metric,v)).join(' / ')}</p>
      <p>${Object.entries(row.summary).filter(([k,v])=>k!==a.metric&&v).map(([k,v])=>
        autoMetric(k)+' '+formatModelMetric(k,v.mean)).join(' · ')}</p>
      ${s.interactions||s.blend?'请通过复用搜索方案保留特征与融合设置。':studioLink('training?from='+job.id+'&trial='+row.id,'复用这组参数','arrow')}`:'';
    return `<tr class="${winner&&row===best?'auto-best':''}">
      <th scope="row">${row.rank||'—'}</th>
      <td><details data-preserve="trial-${job.id}-${row.id}"><summary>${esc(title)} · #${row.id}</summary>
        <p>${esc(autoParameters(s))}</p>${more}${row.warning?`<p class="studio-danger">${esc(row.warning)}</p>`:''}</details></td>
      ${valid?`<td><b>${formatModelMetric(a.metric,row.mean)}</b></td><td>${formatModelMetric(a.metric,row.std)}</td>`:
        `<td colspan="2" class="studio-danger">${esc(row.error||'候选训练失败')}</td>`}
      <td>${secondsText(row.seconds)}</td></tr>`;
  }).join('');
  const top=best?`<div class="auto-leader"><span class="studio-symbol">${icon('automl')}</span>
    <div><b>${winner?'已选':'当前领先'} · ${esc(trainingAlgorithms[best.settings.algorithm].name)} · #${best.id}</b>
      <small>${esc(autoParameters(best.settings))}</small></div><div><b>${formatModelMetric(a.metric,best.mean)}</b><small>交叉验证均值</small></div>
    ${job.status==='done'?`<div><b>${formatModelMetric(a.metric,job.metrics.at(-1)?.[a.metric])}</b><small>最终留出</small></div>`:''}</div>`:'';
  return studioSection('AutoML 排行榜',header+top+`<div class="table-wrap" tabindex="0">
    <table aria-label="AutoML 排行榜"><thead><tr><th>排名</th><th>算法与试验编号</th><th>${label}</th><th>标准差</th><th>耗时</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    <p>已尝试 ${sorted.length} / ${b.planned} 组 · 成功 ${done.length} 组 · 搜索耗时 ${secondsText(b.elapsed)}。
    ${b.stop==='time'?'到达搜索预算，已停止尝试新配置。':''}</p>
    <small>展开算法查看参数和各折得分。分数相同先比较标准差，再比较试验顺序。留出集未参与排名，仅保留最终模型。</small>`,
    action('导出排行榜 CSV','studio-automl-export',job.id,'text-btn')+replay,'auto-board');
}
function autoSelections(task){
  const selected=new Set($$('[data-auto-algorithm]:checked').map(el=>el.value));
  return autoMLCatalog.methods[task].filter(id=>selected.has(id));
}
function autoRequest(ranges){
  const source=$('#auto-source').value;
  const task=$('#auto-task').value;
  const algorithms=autoSelections(task);
  const neural=algorithms.some(k=>trainingAlgorithms[k].engine==='torch');
  return {
    name:$('#auto-name').value.trim(),
    ...requestedResources('auto',neural&&$('#auto-device').value==='cuda'),
    ...(['upload','sample'].includes(source)?{source}:{source:'dataset',dataset_id:source}),
    split:{folds:Number($('#auto-folds').value),percent:$('#auto-percent').valueAsNumber,seed:$('#auto-seed').valueAsNumber},
    automl:{task,algorithms,ranges:ranges.read(algorithms),metric:$('#auto-metric').value,strategy:$('#auto-strategy').value,
      interactions:$('#auto-interactions').checked,blend:$('#auto-blend').checked,
      budget:$('#auto-budget').valueAsNumber,seconds:$('#auto-seconds').valueAsNumber,
      epochs:neural?$('#auto-epochs').valueAsNumber:8,neural_device:neural?$('#auto-device').value:'cpu',version:autoMLCatalog.version}
  };
}
function syncAutoML(){
  const form=$('#automl-form');
  if(!form)return;
  if(form.dataset.ready){form.sync();return;}
  form.dataset.ready='1';
  const opts=route.labOptions;
  const prior=state.training.jobs.find(j=>j.id===opts?.get('from')&&j.config.automl)?.config;
  const a=prior?.automl;
  const source=$('#auto-source'),file=$('#auto-file'),task=$('#auto-task'),metric=$('#auto-metric');
  const name=$('#auto-name'),budget=$('#auto-budget'),device=$('#auto-device'),epochs=$('#auto-epochs');
  const output=$('#auto-output'),error=$('#auto-error'),button=$('#auto-preview'),submit=$('#auto-submit');
  const settings=$('#auto-settings'),note=$('#auto-state');
  const current=()=>form.isConnected;
  let requested=prior?.dataset_id||opts?.get('dataset')||(prior?.source==='upload'?'upload':opts?.has('from')&&!prior?'':'sample');
  let busy=false,checked=false;
  const ranges=setupAutoRanges(update,invalidate);
  function invalidate(){
    checked=false;error.textContent='';output.replaceChildren();
    note.textContent='先预检数据并查看搜索计划，此步不会训练模型。';
  }
  function setMethods(prev){
    ranges.reset(prev?.ranges);
    const ids=autoMLCatalog.methods[task.value];
    metric.innerHTML=wbChoices(Object.fromEntries(autoMLCatalog.metrics[task.value].map(k=>[k,autoMetric(k)])),prev?.metric);
    $('#auto-methods').innerHTML=autoMethodList(task.value,prev?.algorithms||ids.slice(0,4));
  }
  function chooseSource(prev){
    const saved=state.training.datasets.find(d=>d.id===source.value);
    const plan=saved?.workbench?.plan;
    const upload=source.value==='upload';
    $('#auto-upload').hidden=!upload;
    file.required=upload;
    task.disabled=!!plan;
    $('#auto-split-hint').textContent=plan?.group?
      '按「'+plan.group+'」分组留出，每折同组样本不跨训练与验证。实际比例可能有偏差。':
      '分类按类别分层随机划分，回归随机划分。实体有多条记录时可先在「'+names.workbench+'」设置分组列。时间序列请另备独立测试集。';
    const next=plan?.task||prev?.task||task.value;
    if(next!==task.value||prev||!metric.options.length){task.value=next;setMethods(prev);}
    $('#auto-input-hint').textContent=plan?wbTrainingInfo(saved.workbench):
      !source.value?'原数据或搜索记录不可用，请重新选择。':source.value==='sample'?trainingSamples[task.value].info+' · 合成样例':
      '首行为列名，末列为目标，其余为特征。按训练部分填补数值缺失并编码类别。UTF-8 CSV，最大 16 MiB。目标列不在末尾时，请先到「'+names.workbench+'」指定目标列。';
    invalidate();
  }
  function sources(){
    const items=state.training.datasets.filter(d=>d.kind==='csv'&&d.workbench?.plan.task!=='unsupervised');
    const key=items.map(d=>d.id).join();
    if(source.dataset.list===key)return;
    const first=source.dataset.list==null;
    source.dataset.list=key;
    const previous=source.value,id=previous||requested;
    const placeholder=new Option('请选择训练数据','');
    placeholder.disabled=true;
    source.replaceChildren(placeholder,new Option('内置样例 · 随任务切换','sample'),new Option('临时上传 CSV','upload'),
      ...items.map(d=>new Option(d.name+(d.owner?' · '+d.owner:''),d.id)));
    source.value=[...source.options].some(o=>o.value===id)?id:'';
    if(first||source.value!==previous)chooseSource(first?a:null);
  }
  function update(){
    if(!current())return;
    const t=state.training,w=t.worker;
    if(!busy)sources();
    const body=autoRequest(ranges),options=body.automl,selected=options.algorithms,n=selected.length;
    const neural=selected.some(k=>trainingAlgorithms[k].engine==='torch');
    const unsupported=w&&(w.automl_version!==autoMLCatalog.version||selected.some(k=>!w.algorithms?.includes(k)));
    syncAllocation('auto',neural&&device.value==='cuda');
    const unavailable=neural&&device.value==='cuda'&&!w?.gpu;
    device.options[1].disabled=!w?.gpu;
    device.options[1].textContent=w?.gpu?'GPU · '+w.gpu:'GPU 不可用';
    device.disabled=epochs.disabled=$('#auto-neural').hidden=!neural;
    budget.min=String(Math.max(2,n+Number(options.blend)));
    const supported=selected.filter(id=>autoMLCatalog.blend.includes(id)).length;
    const incompatible=options.blend&&supported<2?'融合至少需要两种兼容算法，如随机森林与直方图梯度提升。':
      options.interactions&&!selected.some(id=>autoMLCatalog.interactions.includes(id))?'请选用支持交互特征的算法，如岭回归或随机森林。':'';
    $('#auto-goal').textContent=autoMetric(metric.value)+(autoMLCatalog.minimize.includes(metric.value)?' 越小越好。':' 越大越好。')+
      (task.value==='classification'?'类别不均衡时建议用宏平均 F1。':'RMSE 对较大的误差更敏感。');
    $('#auto-notice').innerHTML=trainingAlert()+(unsupported?'<div class="note warn">请升级训练容器后再使用 AutoML。</div>':'')+
      (unavailable?'<div class="note warn">GPU 暂不可用，请切换为 CPU。</div>':'');
    $('#auto-selected').textContent='已选 '+n+' / '+autoMLCatalog.methods[task.value].length;
    ranges.sync(selected);
    const maximum=selected.reduce((sum,id)=>sum+autoSize(id,options.ranges)*
      (options.interactions&&autoMLCatalog.interactions.includes(id)?2:1),Number(options.blend));
    const planned=Math.min(options.budget,maximum);
    const msg=incompatible?incompatible:!n?'请至少选择一种算法':!budget.validity.valid?'配置上限应为 '+budget.min+'–'+budget.max+'，需要覆盖所选算法':
      n+' 种算法 · '+planned+' 组配置 × '+body.split.folds+' 折 + 1 次重训';
    $('#auto-count').textContent=msg+(!incompatible&&n&&budget.validity.valid?'，最多 '+(planned*body.split.folds+1)+' 次拟合。':'');
    $('#auto-pending').hidden=!pendingTraining()||submittingTraining;
    const blocked=busy||submittingTraining||!w?.previews||unsupported||unavailable||!source.value||!n||!!incompatible;
    settings.inert=busy;
    button.disabled=blocked;
    submit.disabled=blocked||!checked||!!pendingTraining();
    button.textContent=busy?'处理中…':checked?'重新预检':'预览搜索计划';
  }

  form.sync=update;
  name.value=a?prior.name.slice(0,54)+' · '+uiText('搜索'):uiText('AutoML 自动选模');
  if(!a){
    name.dataset.defaultLabel='AutoML 自动选模';
    name.addEventListener('input',()=>delete name.dataset.defaultLabel,{once:true});
  }
  if(a){
    syncAllocation('auto',a.neural_device==='cuda',prior);
    $('#auto-blend').checked=!!a.blend;
    $('#auto-interactions').checked=!!a.interactions;
    for(const [key,value] of Object.entries({strategy:a.strategy,device:a.neural_device,budget:a.budget,seconds:a.seconds,epochs:a.epochs,
      percent:prior.split.percent,folds:prior.split.folds,seed:prior.split.seed}))$('#auto-'+key).value=value;
  }
  sources();
  source.onchange=()=>{requested=source.value;file.value='';chooseSource();};
  task.onchange=()=>{setMethods();chooseSource();};
  function ensureBudget(){
    const count=autoSelections(task.value).length+Number($('#auto-blend').checked);
    if(budget.valueAsNumber<count)budget.value=count;
  }
  for(const el of $$('[data-auto-pick]'))el.onclick=()=>{
    const preset=el.dataset.autoPick,methods=autoMLCatalog.methods[task.value];
    for(const box of $$('[data-auto-algorithm]')){
      const id=box.value;
      box.checked=preset==='all'||(preset==='start'&&methods.slice(0,4).includes(id))||
        (preset==='torch'&&trainingAlgorithms[id].engine==='torch')||
        (preset==='trees'&&['xgboost','lightgbm','catboost'].includes(trainingAlgorithms[id].engine));
    }
    ensureBudget();invalidate();update();
  };
  settings.addEventListener('input',e=>{
    if(e.target!==name&&e.target.id!=='auto-space-method')invalidate();
    if(e.target.hasAttribute('data-auto-algorithm')||e.target.id==='auto-blend')ensureBudget();
    update();
  });
  settings.addEventListener('change',e=>{
    if(e.target!==name&&e.target.id!=='auto-space-method')invalidate();
    update();
  });
  button.onclick=async()=>{
    if(button.disabled||!form.reportValidity())return;
    const body=autoRequest(ranges);
    invalidate();busy=true;update();
    output.textContent='正在读取表格并检查交叉验证分折…';
    try{
      if(body.source==='upload')body.data=await encodeTrainingFile(file.files[0]);
      if(!current())return;
      const {id}=await api('/api/training/checks',body);
      const result=await waitForTrainingCheck(id,current,s=>{
        output.textContent=s==='queued'?'等待训练服务预检…':'正在校验各组参数…';
      });
      if(!result||!current())return;
      if(result.status==='failed')throw Error(result.error);
      output.innerHTML=autoPreview(result,body.automl,body.split.folds);
      checked=result.planned.some(row=>!row.error);
      if(!checked)error.textContent='没有可训练的配置，请调整算法或划分。';
      note.textContent=result.planned.some(row=>row.error)?'存在预检未通过的配置，训练时会记录失败原因。':'预检通过，请核对搜索计划后提交。';
      output.scrollIntoView({block:'start'});
    }catch(exc){
      if(current()){output.replaceChildren();error.textContent=exc.message;}
    }finally{
      busy=false;update();
    }
  };
  $('#auto-lookup').onclick=()=>lookupTraining(form,error,update);
  $('#auto-dismiss').onclick=()=>dismissTraining(error,update);
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled||submittingTraining||!checked||route.page!=='automl')return;
    busy=true;update();
    try{
      await submitTrainingRequest(form,autoRequest(ranges),file,error,update);
    }finally{busy=false;update();}
  };
  update();
}
