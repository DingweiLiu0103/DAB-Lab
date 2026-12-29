function trainingParameterControls(algorithm,values){
  const spec=trainingAlgorithms[algorithm];
  const fields=spec.params.map(key=>{
    const p=trainingFields[key],value=values?.[key]??p.default;
    const control=p.options?
      `<select data-param="${key}">${Object.entries(p.options).map(([k,label])=>
        `<option value="${esc(k)}" ${k===value?'selected':''}>${esc(label)}</option>`).join('')}</select>`:
      `<input data-param="${key}" type="number" required value="${esc(value)}" min="${p.min}" max="${p.max}" step="${p.integer?1:'any'}">`;
    return `<label class="field">${esc(p.label)}${control}${p.options?'':`<small>${p.min} – ${p.max}</small>`}</label>`;
  });
  return `<div class="studio-section-head"><h2>算法参数</h2><small>${trainingEngines[spec.engine]}</small></div>
    ${fields.length?`<div class="training-pair studio-form params-grid">${fields.join('')}</div>`:'<p>此算法使用固定配置，无需设置额外参数。</p>'}
    ${spec.engine!=='torch'?'<p>在 CPU 上一次拟合，完成后显示留出样本的验证结果。</p>':''}`;
}
function validationControls(){
  return `<details id="train-partition">
    <summary>验证集划分 <span></span></summary>
    <div class="studio-form">
      <label class="field">划分方式<select id="train-split">
        <option value="random">随机划分</option><option value="tail">按行顺序留出末尾样本</option>
      </select></label>
      <div class="training-pair">
        <label class="field">验证比例（%）<input id="train-percent" type="number" required min="10" max="40" value="20"></label>
        <label class="field">划分种子<input id="train-seed" type="number" required min="0" max="2147483647" value="42"></label>
      </div>
      <small></small>
      <label class="field">训练集内交叉验证<select id="train-folds">
        <option value="0">关闭 · 只训练最终模型</option><option value="3">3 折</option><option value="5">5 折</option>
      </select></label>
      <small id="train-folds-note"></small>
    </div>
  </details>`;
}
function validationPolicy(){
  const method=$('#train-split').value,percent=$('#train-percent').valueAsNumber;
  if(method==='tail')return {method,percent};
  const folds=Number($('#train-folds').value);
  return {method,percent,seed:$('#train-seed').valueAsNumber,...(folds?{folds}:{})};
}
function syncValidationPolicy(spec,prior){
  const method=$('#train-split'),seed=$('#train-seed'),percent=$('#train-percent');
  const folds=$('#train-folds');
  if(prior){
    folds.value=prior.folds||0;
    method.value=prior.method;
    percent.value=prior.percent;
    seed.value=prior.seed??42;
  }
  const classification=spec.task==='classification';
  const grouped=state.training.datasets.find(d=>d.id===$('#train-source').value)?.workbench?.plan.group;
  const supportsOrder=!grouped&&spec.kind==='csv'&&spec.sample!=='text'&&(classification||spec.task==='regression');
  if(!supportsOrder)method.value='random';
  method.options[1].disabled=!supportsOrder;
  method.options[0].textContent=grouped?'按组随机划分':classification?'按类别分层随机划分':'随机划分';
  const ordered=method.value==='tail';
  seed.disabled=ordered;
  seed.closest('label').hidden=ordered;
  folds.disabled=ordered||!['classification','regression'].includes(spec.task);
  if(folds.disabled)folds.value='0';
  const count=Number(folds.value);
  $('#train-folds-note').textContent=folds.disabled?'仅适用于随机划分的分类与回归。':
    count?'先在训练集内重复拟合 '+count+' 次，再训练最终模型。共拟合 '+(count+1)+' 次，共用 30 分钟时限。':
    '打开后可查看各折分数和波动。独立留出的验证集只用于最终模型。';
  $('#train-partition summary span').textContent=(ordered?'末尾':grouped?'按组随机':classification?'分层随机':'随机')+' · '+(percent.validity.valid?percent.value+'%':'请调整比例')+(count?' · '+count+' 折':'');
  $('#train-partition small').textContent=grouped?'同一组只会出现在一侧，实际比例可能有偏差。每折同样按组隔离。':ordered?
    '请按时间先后排好行。系统不排序，末尾样本仅用于验证。'+(classification?'两部分都需覆盖全部类别。':''):
    '比例可设为 10%–40%，实际数量会取整。划分种子不影响模型初始化。';
}
function trainingConfig(form){
  const source=$('#train-source').value,algorithm=$('#train-algorithm').value;
  const spec=trainingAlgorithms[algorithm];
  const body={name:$('#train-name').value.trim(),algorithm,device:$('#train-device').value,source};
  Object.assign(body,requestedResources('train',body.device==='cuda'));
  const candidates=selectedCandidates();
  if(candidates.length)body.alternatives=candidates;
  const preprocessing=$('#train-preprocessing');
  if(!preprocessing.disabled&&preprocessing.value==='mixed')body.preprocessing='mixed';
  const split=validationPolicy();
  if(split.method!=='random'||split.percent!==20||split.seed!==42||split.folds)body.split=split;
  if(spec.engine==='torch'){
    body.epochs=$('#train-epochs').valueAsNumber;
    body.lr=$('#train-lr').valueAsNumber;
    const saving=$('#train-saving');
    if(!saving.disabled&&saving.checked)
      body.control={patience:$('#train-patience').valueAsNumber,step:$('#train-step').valueAsNumber};
  }
  if(spec.editable)body.layers=structuredClone(form.network.current());
  if(spec.params.length)body.params=Object.fromEntries($$('#train-network [data-param]').map(el=>
    [el.dataset.param,el.type==='number'?el.valueAsNumber:el.value]));
  if(!['sample','upload'].includes(source))Object.assign(body,{source:'dataset',dataset_id:source});
  return body;
}
function encodingSummary(profile){
  if(!profile.source_features)return '';
  return `<p>原表 ${fmt(profile.source_features)} 个特征，其中 ${fmt(profile.categorical_features)} 个类别列，处理空值 ${fmt(profile.missing_values)} 处。</p>
    ${profile.missing_indicators||profile.clipped_values?`<p>增加 ${fmt(profile.missing_indicators)} 个缺失指示特征，裁剪 ${fmt(profile.clipped_values)} 个离群值。</p>`:''}
    ${profile.selected_sources?`<p>从 ${fmt(profile.encoded_features)} 个编码特征中保留 ${fmt(profile.features)} 个，来源为 ${profile.selected_sources.map(esc).join('、')}。</p>`:''}
    ${profile.resampling?`<p>${profile.resampling.method==='smote'?'SMOTE':'随机过采样'}仅用于训练部分，增加 ${fmt(profile.resampling.added)} 行。各类训练数量从 ${profile.resampling.before.map(fmt).join(' / ')} 变为 ${profile.resampling.after.map(fmt).join(' / ')}。下方为原分布。</p>`:''}
    ${profile.unknown_levels?`<p class="note warn">发现 ${fmt(profile.unknown_levels)} 个训练时未见的类别值，相应列的独热编码全为零。</p>`:''}`;
}
function distribution(profile){
  const total=profile.train+profile.validation;
  const rows=profile.counts?.map((count,i)=>`<div class="sample-count">
    <span>${esc(profile.classes[i])}</span><progress aria-label="${esc(profile.classes[i])} 样本比例" max="${total}" value="${count}"></progress>
    <b>${fmt(count)} · ${pct(count/total)}</b>
    ${profile.validation_counts?`<small>训练 ${fmt(count-profile.validation_counts[i])} · 验证 ${fmt(profile.validation_counts[i])}</small>`:''}</div>`).join('');
  const notes=[];
  if(profile.modality==='text'){
    notes.push('文本长度 '+profile.characters.join('–')+' 字'+(profile.vocabulary_size?'，训练词表 '+fmt(profile.vocabulary_size)+' 项':'')+'。');
    if(profile.truncated)notes.push(fmt(profile.truncated)+' 条文本超过 '+profile.length+' 字，已截断。');
    if(profile.unknown_characters)notes.push('验证集有 '+fmt(profile.unknown_characters)+' 个字符未收录在训练词表中。');
  }
  if(profile.overlap)notes.push('验证集有 '+fmt(profile.overlap)+' 条样本的输入特征与训练集重复，请检查重复采样或数据泄漏。');
  if(profile.constant_features)notes.push('训练集有 '+profile.constant_features+' 个近似常量特征，建议检查。');
  if(profile.counts&&Math.max(...profile.counts)>=5*Math.min(...profile.counts))notes.push('最多类至少是最少类的 5 倍，请同时关注宏平均 F1。');
  return `<div class="sample-profile">
    <b>${fmt(total)} 个样本 · ${profile.modality==='text'?'文本分类':profile.features?profile.features+' 个特征':'RGB 32 × 32'}</b>
    <small>训练 ${fmt(profile.train)} · 验证 ${fmt(profile.validation)} · ${profile.split?.method==='tail'?'按行顺序留出末尾样本':(profile.groups?'分组随机':'随机')+'划分 · 种子 '+profile.seed}</small>
    ${profile.groups?`<small>按「${esc(profile.groups.column)}」分组 · 共 ${fmt(profile.groups.total)} 组，训练 ${fmt(profile.groups.train)} 组，验证 ${fmt(profile.groups.validation)} 组</small>`:''}
    ${encodingSummary(profile)}
    ${profile.alternatives?.length?`<p>同批预检通过 · ${esc(profile.alternatives.join('、'))}</p>`:''}
    ${profile.split?.folds?`<small>另在 ${fmt(profile.train)} 个训练样本内进行 ${profile.split.folds} 折交叉验证</small>`:''}
    ${rows?`<div class="sample-bars">${rows}</div>`:''}
    ${profile.target_range?`<small>目标范围 ${profile.target_range.map(n=>fmt(n)).join(' 至 ')}</small>`:''}
    ${notes.map(t=>`<p class="note warn">${t}</p>`).join('')}
    <small title="${esc(profile.data_sha256)}">数据 ${esc(profile.data_sha256.slice(0,12))} · 划分 ${esc(profile.split_sha256.slice(0,12))}</small>
  </div>`;
}
function resetTrainingCheck(form){
  form.preview=null;
  form.previewFailed=false;
  $('#train-preview').replaceChildren();
}
async function waitForTrainingCheck(id,current,update){
  while(current()){
    const result=await api('/api/training/checks/'+id);
    if(!current())return;
    if(['done','failed'].includes(result.status))return result;
    update(result.status);
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
}
async function checkTrainingData(form){
  if(form.preview||submittingTraining||!form.isConnected)return;
  for(const field of $$('#train-partition input,#train-network input,#train-file')){
    if(!field.checkValidity()){
      if(field.closest('details'))field.closest('details').open=true;
      field.reportValidity();
      return;
    }
  }
  const body=trainingConfig(form),output=$('#train-preview');
  const token=form.preview={};
  const current=()=>form.isConnected&&form.preview===token;
  syncTrainingSubmit();
  output.textContent='正在检查训练数据…';
  try{
    if(body.source==='upload')body.data=await encodeTrainingFile($('#train-file').files[0]);
    if(!current())return;
    const {id}=await api('/api/training/checks',body);
    const result=await waitForTrainingCheck(id,current,status=>{
      output.textContent=status==='queued'?'等待训练服务检查…':'正在读取并校验样本…';
    });
    if(!result||!current())return;
    form.previewFailed=result.status==='failed';
    if(form.previewFailed)throw Error(result.error);
    output.innerHTML=distribution(result.profile);
  }catch(error){
    if(current())output.innerHTML=`<div class="note warn">${esc(error.message)}</div>`;
  }finally{
    if(current()){
      form.preview=null;
      syncTrainingSubmit();
    }
  }
}

function evaluateTrainedModel(job){
  const spec=trainingAlgorithms[job.config.algorithm];
  const datasets=state.training.datasets.filter(d=>d.sha256!==job.validation.data_sha256&&
    (d.kind===spec.kind||d.kind==='test_csv'&&spec.kind==='csv'&&job.config.workbench?.purpose==='train'&&
      d.workbench?.project_id===job.config.workbench.project_id&&JSON.stringify(d.workbench.plan)===JSON.stringify(job.config.workbench.plan)));
  const instructions=job.config.workbench?'可使用处理后列名和顺序，或按原始表头上传新 CSV。原表须包含原位置的目标列（无监督任务除外），分组列可省略。系统只逐行计算特征，不去重或删行。':
    spec.kind==='zip'?'按原有类别目录准备新的图片 ZIP。':
    ['graph','box8','mask8','dual'].includes(spec.sample)?trainingHelp(spec):
    spec.sample==='text'?'第一列为文本，第二列为训练时出现过的类别。':
    ['classification','regression'].includes(spec.task)?'按原列名和顺序放置特征，末列放真实目标。':'只放原始特征，列名与顺序须和训练时相同。';
  modal('独立测试集评估',`<form id="modal-form" class="studio studio-form">
    <p><b>${esc(job.config.name)}</b> · ${esc(spec.name)} · 仅使用 CPU</p>
    ${state.training.threshold?`<p>已锁定 · ${thresholdLabel(state.training.threshold)}，同时保留原始成绩。</p>`:''}
    <label class="field">测试数据<select id="test-source">
      <option value="upload">临时上传 · ${spec.kind.toUpperCase()}</option>
      ${datasets.map(d=>`<option value="${d.id}">${esc(d.name)}${d.owner?' · '+esc(d.owner):''}</option>`).join('')}
    </select></label>
    <input type="file" id="test-file" required accept=".${spec.kind}" aria-label="上传测试数据">
    <p>${instructions} 请使用未参与训练和调参的样本。新模型会核对目标列名和重复输入。整组重复不能评分，部分重叠需确认。</p>
    <p>沿用原模型与预处理，不重新训练。关闭前可保存或导出报告。临时文件在处理后清除。</p>
    <div role="status" id="test-state"></div>${formActions('开始测试')}
  </form>`);
  const form=$('#modal-form'),source=$('#test-source'),file=$('#test-file'),button=form.querySelector('[type=submit]');
  const info=$('#test-state'),error=$('#form-error');
  const current=()=>form.isConnected&&$('#dialog').open;
  let review=null;
  const resetReview=()=>{
    review=null;
    button.textContent='开始测试';
    info.textContent='';
  };
  file.onchange=resetReview;
  source.onchange=()=>{
    resetReview();
    file.value='';
    file.hidden=source.value!=='upload';
    file.required=!file.hidden;
    error.textContent='';
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled)return;
    source.disabled=file.disabled=button.disabled=true;
    error.textContent='';
    info.textContent='正在准备测试数据…';
    try{
      const input=source.value==='upload'?{data:await encodeTrainingFile(file.files[0])}:{dataset_id:source.value};
      if(!current())return;
      if(review)input.confirm_overlap=review;
      resetReview();
      info.textContent='正在检查测试数据…';
      const {id}=await api('/api/training/evaluate',{id:job.id,...input});
      const result=await waitForTrainingCheck(id,current,status=>{
        info.textContent=status==='queued'?'等待检查服务…':'正在使用已训练的模型评估…';
      });
      if(!result||!current())return;
      if(result.status==='failed')throw Error(result.error);
      if(result.warning){
        review=id;
        info.textContent=result.warning.message+'。重复样本可能使成绩失真。请更换文件，或确认后继续评分。';
        button.textContent='已核对重叠，继续评分';
        return;
      }
      const report=result.evaluation;
      if(report.job_id!==job.id)throw Error('测试报告与模型不匹配，请重新选择。');
      temporaryAssessment(job,report,id);
    }catch(exc){
      if(current()){error.textContent=exc.message;info.textContent='';}
    }finally{
      source.disabled=file.disabled=button.disabled=false;
    }
  };
}
