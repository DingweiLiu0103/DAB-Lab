// Fetched once per tab. The web service and trainer validate the same catalog.
let trainingAlgorithms={},trainingFields={},trainingTasks={},autoMLCatalog=null;
async function loadTrainingCatalog(){
  if(Object.keys(trainingAlgorithms).length)return;
  const catalog=await api('/api/training/catalog');
  trainingAlgorithms=catalog.algorithms;
  trainingFields=catalog.parameters;
  trainingTasks=catalog.tasks;
  autoMLCatalog=catalog.automl;
}
const trainingSamples={
  classification:{name:'数值二分类',info:'600 行 · 4 个数值特征 · 2 类',algorithm:'logistic'},
  text:{name:'中文工单分流',info:'360 条短文本 · 物流、付款、售后 · 3 类',algorithm:'tfidf_svm'},
  box8:{name:'单目标定位',info:'240 张 8×8 灰度图 · 至多一个框',algorithm:'box_net'},
  mask8:{name:'二值前景分割',info:'240 张 8×8 灰度图 · 64 位掩码',algorithm:'mask_net'},
  dual:{name:'订单双任务',info:'240 份合成订单 · 退款和延迟',algorithm:'dual_net'},
  graph:{name:'图结构分类',info:'240 张无向图 · 8 个节点 · 路径和星形',algorithm:'graph_conv'},
  image:{name:'条纹方向识别',info:'240 张图片 · 横条和竖条 · 2 类',algorithm:'cnn'},
  sequence:{name:'序列趋势识别',info:'600 个独立窗口 · 24 步 · 2 类',algorithm:'gru'},
  regression:{name:'连续值预测',info:'600 行 · 4 个数值特征 · 连续目标',algorithm:'ridge'},
  sequence_reg:{name:'序列数值预测',info:'600 个独立窗口 · 24 步 · 连续目标',algorithm:'lstm_reg'},
  clustering:{name:'三组样本聚类',info:'600 行 · 4 个特征 · 无标签',algorithm:'kmeans'},
  reduction:{name:'相关特征降维',info:'600 行 · 4 个特征 · 无标签',algorithm:'pca'},
  anomaly:{name:'异常样本筛查',info:'600 行 · 4 个特征 · 无标签',algorithm:'isolation_forest'}
};
const dataHelp={
  csv:'UTF-8 CSV，唯一列名，最多 20,000 行、128 个数值特征。分类和回归另需末列目标，无监督任务只放特征。文本分类使用文本、类别两列。',
  zip:'ZIP 根目录按类别分文件夹，内放 JPG 或 PNG，最多 2,000 张，每张不超过 4 MiB、400 万像素，解压后共 64 MiB 以内。'
};
const trainingEngines={torch:'PyTorch',sklearn:'scikit-learn',xgboost:'XGBoost',lightgbm:'LightGBM',catboost:'CatBoost'};
const trainingKinds={gray:'灰度像素表',graph:'无向图',table:'数值表格',image:'分类图片',sequence:'有序窗口',text:'文本'};
function trainingKind(spec){
  if(spec.sample.startsWith('sequence'))return 'sequence';
  if(['box8','mask8'].includes(spec.sample))return 'gray';
  return ['image','text','graph'].includes(spec.sample)?spec.sample:'table';
}
function trainingInput(spec){
  return trainingKinds[trainingKind(spec)]+' · '+spec.kind.toUpperCase();
}
function trainingHelp(spec){
  if(['box8','mask8'].includes(spec.sample))return 'UTF-8 CSV，10–4096 行，按行排列 8×8 灰度值 p00、p01 … p77，像素值为 0–255 的整数。'+
    (spec.sample==='box8'?'末五列 present,left,top,right,bottom。有目标填 1 和 0–8 的整数边界，右下边界不包含在框内。无目标填五个 0。':'末列 mask，按行拼接 64 个 0 或 1。');
  if(spec.sample==='dual')return 'UTF-8 CSV，10–4096 行。依次为 days,units,price,discount,refund,late。前四列非负，折扣为 0–100，后两列填 0 或 1。';
  if(spec.sample==='graph')return 'UTF-8 CSV，每行一张无向图。依次填写 v1 至 v8 的节点数值，再按 e1_2、e1_3 … e1_8、e2_3 … e7_8 的顺序填写 28 条边（0 或 1），末列为类别，每类至少 5 行。';
  if(spec.sample==='text')return 'UTF-8 CSV，首行是列名，第一列为 1–512 字的文本，第二列为类别。每类至少 5 行，最多 20,000 行、共 100 万字。';
  if(spec.kind==='zip')return dataHelp.zip+' 每类至少 5 张。';
  const target=spec.task==='classification'?'末列为分类标签，每类至少 5 行。':
    spec.task==='regression'?'末列为数值目标，至少 10 行。':'全部列作为数值特征，请移除标签和编号，至少 10 行。';
  return 'UTF-8 CSV，首行为列名，最多 20,000 行。'+target+
    (spec.sample.startsWith('sequence')?'每行是独立窗口，按时间顺序放置 2–128 步单变量观测。请勿混用重叠窗口。':'');
}
function trainingSize(bytes){
  if(!Number.isFinite(bytes))return '—';
  const unit=bytes>=1024**3?'GiB':bytes>=1024**2?'MiB':bytes>=1024?'KiB':'B';
  return (bytes/({GiB:1024**3,MiB:1024**2,KiB:1024,B:1})[unit]).toFixed(unit==='B'?0:1)+' '+unit;
}
function algorithmName(job){
  const name=trainingAlgorithms[job.config.algorithm]?.name||'未知算法';
  if(job.config.automl)return 'AutoML · '+(job.config.best_trial?name:trainingTasks[job.config.automl.task]);
  return name;
}
function taskFilter(placeholder){
  return platformFilter([['all','全部'],...Object.entries(trainingTasks)],placeholder);
}
function availableTrainingAlgorithm(id){
  return !['graph_conv','mask_net','box_net','dual_net'].includes(id)||!!state.training?.worker?.algorithms?.includes(id);
}
function algorithmPage(){
  const filters=taskFilter('搜索算法、任务或数据类型');
  const select=(key,label,items)=>`<select data-catalog="${key}" aria-label="${label}">
    ${Object.entries({all:label,...items}).map(([id,title])=>`<option value="${id}" ${id===platformFilters[key]?'selected':''}>${title}</option>`).join('')}
  </select>`;
  const items=Object.entries(trainingAlgorithms).filter(([id,s])=>
    availableTrainingAlgorithm(id)&&(platformFilters.status==='all'||s.task===platformFilters.status)&&
    (platformFilters.kind==='all'||trainingKind(s)===platformFilters.kind)&&
    (platformFilters.engine==='all'||s.engine===platformFilters.engine)&&
    matchesText(id,s.name,s.category,trainingTasks[s.task],trainingInput(s),s.engine,trainingEngines[s.engine]));
  const rows=items.map(([id,s])=>`<tr class="algorithm-card">
    <td><b>${esc(s.name)}</b><small>${esc(s.description)}</small></td>
    <td>${esc(trainingTasks[s.task])}<small>${esc(s.category)}</small></td>
    <td>${trainingInput(s)}</td>
    <td>${trainingEngines[s.engine]}<small>${s.engine==='torch'?'CPU / GPU':'CPU'}</small></td>
    <td>${studioLink('training?algorithm='+id,'使用此算法','arrow')}</td></tr>`).join('');
  return heading(names.algorithms,studioLink('training-data',names['training-data'],'right','btn'))+
    `<div class="studio">${filters}
      <div class="algorithm-summary"><b>${items.length} 种算法配置</b><div class="catalog-selects">
        ${select('kind','全部数据类型',trainingKinds)}${select('engine','全部框架',trainingEngines)}
        ${action('清空筛选','studio-reset-catalog','','text-btn')}</div></div>
      ${rows?`<table class="algorithm-list" aria-label="算法配置">
        <thead><tr><th>算法</th><th>任务</th><th>输入</th><th>运行环境</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody></table>`:studioBlank('没有匹配的算法','试试其他任务或关键词。')}
    </div>`;
}
function trainingDataPage(){
  const t=state.training;
  const rows=t.datasets.map(d=>`<div class="studio-item">${icon(d.kind==='zip'?'vision':'data')}
    <div><b>${esc(d.name)}</b><small>${d.kind==='test_csv'?'CSV':d.kind.toUpperCase()} · ${trainingSize(d.size)} · ${date(d.created*1000)}
    ${d.owner?' · '+esc(d.owner):''} · <span title="${esc(d.sha256)}">SHA-256 ${esc(d.sha256.slice(0,10))}</span></small>${d.workbench?wbLineage(d):''}</div>
    ${d.kind==='csv'?studioLink('workbench?dataset='+d.id,names.workbench,'workbench','text-btn'):''}
    ${d.kind==='csv'&&d.workbench?.plan.task!=='unsupervised'?studioLink('automl?dataset='+d.id,names.automl,'automl','text-btn'):''}
    ${d.kind==='test_csv'?projectLabel('仅限独立测试','External testing only'):studioLink('training?dataset='+d.id,names.training,'arrow','btn small')}
    ${action('删除','studio-remove-data',d.id,'text-btn')}
  </div>`).join('');
  const samples=Object.entries(trainingSamples).filter(([,s])=>availableTrainingAlgorithm(s.algorithm)).map(([kind,sample])=>`<div class="studio-item">
    ${icon(kind==='image'?'vision':'data')}<div><b>${sample.name}</b><small>${sample.info}</small></div>
    ${studioLink('training?algorithm='+sample.algorithm,names.training,'arrow','btn small')}</div>`).join('');
  const add=t.enabled?action(icon('upload')+' 导入数据集','studio-save-data','','btn primary'):'';
  return heading(names['training-data'],studioLink('workbench',names.workbench,'workbench','btn')+add)+`<div class="studio">${trainingAlert()}
    ${studioSection('训练数据集',rows||studioBlank('尚未保存训练数据','导入后可反复用于训练。仅使用一次的文件可以在新建训练时临时上传。','','data'),
      state.can_evaluate?studioLink('datasets','前往'+names.datasets,'right'):'')}
    ${studioSection('内置样例',samples)}
  </div>`;
}
async function encodeTrainingFile(file){
  if(!file?.size||file.size>16*1024*1024)throw Error('请选择非空文件，最大 16 MiB。');
  return readFileBase64(file);
}
function uploadTrainingData(){
  modal('导入训练数据集',`<form id="modal-form" class="studio-form">
    <label class="field">数据集名称<input name="name" required maxlength="60" placeholder="例如：产品外观分类"></label>
    <label class="field">文件<input id="data-file" type="file" required accept=".csv,.zip"></label>
    <p class="helper">${dataHelp.csv}</p><p class="helper">${dataHelp.zip}</p>
    <p class="helper">文件最大 16 MiB。分类任务需 2–50 个类别，每类至少 5 个样本。保存后请在训练配置中按任务检查数据。</p>
    ${formActions('保存数据集')}</form>`);
  const file=$('#data-file'),name=$('#modal-form [name=name]');
  file.onchange=()=>{
    if(file.files[0]&&!name.value.trim())name.value=file.files[0].name.replace(/\.(csv|zip)$/i,'').slice(0,60);
  };
  bindForm(async form=>{
    const input=file.files[0],kind=input?.name.split('.').at(-1).toLowerCase();
    if(!['csv','zip'].includes(kind))throw Error('请选择 CSV 或 ZIP 文件。');
    await submitLocalOnce($('#modal-form'),'/api/training/datasets','import',
      {name:form.get('name'),kind,data:await encodeTrainingFile(input)});
    toast('数据集已保存');
  });
}

// Keep the live form in the DOM across polling, including file handles and IME composition.
function trainingHeading(designing){
  return designing?heading(names.designer,studioLink('training',names.training,'arrow','btn primary')):
    heading(names.training,action(icon('guide')+' 训练向导','guide-topic','training','btn')+studioLink('jobs','训练任务','right','btn'));
}
function trainingPage(){
  const replay=route.trainingOptions?.has('trial');
  if(replay&&!autoTrialConfig(route.trainingOptions))return trainingHeading(false)+
    studioBlank('这组配置不可用','请从可访问的 AutoML 排行榜选择一组成功的试验。',studioLink('jobs','查看训练任务'));
  return trainingHeading(false)+
    (replay?'<div class="note">已载入候选的参数和划分，提交后会重新训练。多次参考同一留出集调参后，请另用独立样本评估。</div>':'')+
    `<form class="studio training-layout" id="training-form">
      <div class="studio training-settings">
      <section class="studio-section studio-form">
        <h2>新建训练</h2>
        <label class="field">任务名称<input id="train-name" required maxlength="60" placeholder="例如：客户流失预测"></label>
        <label class="field">任务类型<select id="train-task">
          ${Object.entries(trainingTasks).filter(([id])=>Object.entries(trainingAlgorithms).some(([k,s])=>s.task===id&&availableTrainingAlgorithm(k))).map(([id,name])=>`<option value="${id}">${name}</option>`).join('')}
        </select></label>
        <label class="field">训练算法<select id="train-algorithm"></select></label>
        <label class="field">训练数据<select id="train-source" required></select></label>
        <input type="file" id="train-file" hidden aria-label="临时上传训练数据">
        <label class="field" id="train-preprocessing-field" hidden>表格特征处理
          <select id="train-preprocessing">
            <option value="numeric">纯数值 · 不允许空值</option>
            <option value="mixed">混合表格 · 填补空值和编码类别</option>
          </select>
        </label>
        <small id="train-hint"></small>
        ${validationControls()}
        <details id="train-comparison">
          <summary>同批训练其他算法 <span>可选</span></summary>
          <div class="studio-form">
            <small>以上方算法为基线，复用同一份数据、划分和设备。候选使用默认参数，降维维数随基线。神经网络沿用基线的轮数，基线没有轮数时训练 10 轮。</small>
            <label class="field">候选一<select id="train-candidate-1"></select></label>
            <label class="field">候选二<select id="train-candidate-2"></select></label>
            <small id="train-comparison-note" role="status"></small>
          </div>
        </details>
        <div class="studio-actions"><button class="btn small" type="button" id="train-check">${icon('data')} 检查训练数据</button>
          <small>仅使用 CPU</small></div>
        <div id="train-preview" role="status" aria-live="polite"></div>
      </section>
      <section class="studio-section studio-form train-run">
        <label class="field">计算设备<select id="train-device">
          <option value="cpu">CPU</option><option value="cuda" disabled>GPU 不可用</option>
        </select></label>
        ${allocationFields('train')}
        <div class="training-pair" id="train-iterations">
          <label class="field">训练轮数<input type="number" id="train-epochs" min="1" max="100" value="10" required></label>
          <label class="field">学习率<input type="number" id="train-lr" min="0.0001" max="0.1" step="any" value="0.01" required></label>
        </div>
        <div id="train-control" hidden>
          <label><input type="checkbox" id="train-saving"> ${projectLabel('早停与断点续训','Early stopping and checkpoints')}</label>
          <div id="train-control-fields" hidden>
            <div class="training-pair">
              <label class="field">${projectLabel('容忍未改善轮数','Patience (epochs)')}<input type="number" id="train-patience" min="1" max="100" value="3" required></label>
              <label class="field">${projectLabel('学习率减半间隔','Halve learning rate every')}<input type="number" id="train-step" min="1" max="100" value="5" required></label>
            </div>
            <small>${projectLabel('从训练分区留约 20% 选最佳轮。最终留出集只评估一次。每轮保存断点，主动取消会清除。','Reserve about 20% of training rows for epoch selection. Evaluate the holdout once. Each epoch saves a checkpoint. Cancelling clears it.')}</small>
          </div>
        </div>
        <div id="train-warning"></div>
        <div id="layer-error" class="layer-error" role="alert"></div>
        <div id="train-pending" class="note warn" hidden>
          上次提交结果未知。请先查询原任务，避免重复训练。
          <button type="button" class="btn" id="train-lookup">查询原任务</button>
          <button type="button" class="btn" id="train-dismiss">忽略本次记录</button>
        </div>
        <div id="training-error" class="inline-error" role="alert"></div>
        <div class="studio-submit"><small>单次运行上限 30 分钟</small>
          <button class="btn primary" type="submit" id="train-submit" disabled>${icon('run')} 提交训练</button></div>
      </section>
      ${studioSection('训练资源','<div id="train-resource"></div>',studioLink('scheduler',names.scheduler,'right'))}
      </div>
      <div class="studio training-side">
        <section class="studio-section" id="train-network" aria-label="网络结构"></section>
        ${studioSection('算法说明','<div id="train-description"></div>',studioLink('algorithms',names.algorithms,'right'))}
        ${studioSection('验证方式','<div id="train-method"></div>')}
      </div>
    </form>`;
}
function selectedCandidates(){
  return $$('#train-comparison select').map(el=>el.value).filter(Boolean);
}
function syncTrainingBatch(){
  const algorithm=$('#train-algorithm').value,spec=trainingAlgorithms[algorithm];
  const container=$('#train-comparison'),worker=state.training.worker;
  const gpu=$('#train-device').value==='cuda';
  const controls=$$('#train-comparison select');
  const key=algorithm+(gpu?'-gpu':'-cpu');
  if(container.dataset.key!==key){
    const eligible=Object.entries(trainingAlgorithms).filter(([id,item])=>
      id!==algorithm&&spec.task===item.task&&spec.sample===item.sample&&(!gpu||item.engine==='torch'));
    for(const select of controls){
      select.replaceChildren(new Option('不添加',''),...eligible.map(([id,item])=>
        new Option(item.name+' · '+trainingEngines[item.engine],id)));
    }
    container.dataset.key=key;
    container.hidden=!eligible.length;
  }
  const candidates=selectedCandidates();
  for(const select of controls){
    for(const option of select.options)option.disabled=!!option.value&&option.value!==select.value&&candidates.includes(option.value);
  }
  const count=1+candidates.length;
  const note=$('#train-comparison-note');
  const unsupported=!!candidates.length&&worker&&(!worker.batches||candidates.some(id=>!worker.algorithms?.includes(id)));
  container.querySelector('summary span').textContent=count>1?'共 '+count+' 个任务':'可选';
  note.textContent=unsupported?'请升级训练服务后再提交同批任务。':count===1?'最多可添加两个候选算法。':
    count+' 个任务按顺序入队，分别占用配额，训练完成后可从详情直接比较。';
  $('#train-submit').innerHTML=icon('run')+(count===1?' 提交训练':' 提交 '+count+' 个训练任务');
  return unsupported;
}
let submittingTraining=false;
function pendingTraining(){
  const id=recallWork('training-submission');
  return typeof id==='string'&&/^[a-f0-9]{32}$/.test(id)?id:null;
}
function dismissTraining(error,sync){
  if(!uiConfirm('忽略后将无法在此查询原提交，已入队的任务仍会运行。确认已核对训练任务列表？'))return;
  rememberWork('training-submission',null);
  error.textContent='';
  sync();
}
async function lookupTraining(form,output=$('#training-error'),sync=syncTrainingForm){
  const id=pendingTraining();
  if(!id||submittingTraining)return;
  submittingTraining=true;
  output.textContent='';
  sync();
  try{
    const result=await api('/api/training/submissions/'+id);
    if(!form.isConnected||pendingTraining()!==id)return;
    if(!Object.hasOwn(result,'id'))throw Error('暂未查到任务，可能仍在处理。请稍后再查，或核对训练任务列表。');
    rememberWork('training-submission',null);
    if(result.id)location.hash='jobs/'+result.id;
    else output.textContent='原训练任务已删除。';
  }catch(error){
    if(form.isConnected)output.textContent=error.message;
  }finally{
    submittingTraining=false;
    sync();
  }
}
function syncTrainingForm(){
  const form=$('#training-form');
  if(!form)return;
  const t=state.training,choice=$('#train-algorithm'),source=$('#train-source'),file=$('#train-file');
  const device=$('#train-device'),learningRate=$('#train-lr'),task=$('#train-task');
  const listAlgorithms=id=>{
    task.value=trainingAlgorithms[id].task;
    const groups=new Map();
    for(const [key,s] of Object.entries(trainingAlgorithms)){
      if(s.task!==task.value||!availableTrainingAlgorithm(key))continue;
      if(!groups.has(s.category)){
        const group=document.createElement('optgroup');
        group.label=s.category;
        groups.set(s.category,group);
      }
      groups.get(s.category).append(new Option(s.name,key));
    }
    choice.replaceChildren(...groups.values());
    choice.value=id;
  };
  const updateHint=()=>{
    const spec=trainingAlgorithms[choice.value],kind=spec.kind,upload=source.value==='upload';
    file.hidden=!upload;
    file.required=upload;
    file.accept='.'+kind;
    const preprocessing=$('#train-preprocessing');
    const lineage=state.training.datasets.find(d=>d.id===source.value)?.workbench;
    preprocessing.disabled=!!lineage||spec.sample!==spec.task||source.value==='sample'||!source.value;
    $('#train-preprocessing-field').hidden=preprocessing.disabled;
    const mixed=!preprocessing.disabled&&preprocessing.value==='mixed';
    const note=trainingHelp(spec)+(mixed?' 只用训练集识别列类型，数值空缺用中位数填补，非数值列做独热编码。编码后最多 128 列，类别值会存入模型。':'');
    $('#train-hint').textContent=lineage?wbTrainingInfo(lineage):upload?note+' 限 16 MiB，任务结束后清除临时文件。':
      source.value==='sample'?trainingSamples[spec.sample].info+' · 合成数据':
      source.value?note:'请重新选择与当前算法匹配的数据。';
  };
  function updateChoices(preferred){
    const spec=trainingAlgorithms[choice.value],sample=trainingSamples[spec.sample];
    const target=['classification','regression'].includes(spec.task)?spec.task:'unsupervised';
    const datasets=state.training.datasets.filter(d=>d.kind===spec.kind&&
      (!d.workbench||spec.sample===spec.task&&d.workbench.plan.task===target));
    const key=JSON.stringify([choice.value,datasets.map(d=>d.id)]);
    if(source.dataset.options!==key){
      resetTrainingCheck(form);
      source.dataset.options=key;
      const placeholder=new Option('请选择训练数据','');
      placeholder.disabled=true;
      source.replaceChildren(placeholder,new Option('内置样例 · '+sample.name,'sample'),
        new Option('临时上传 · '+spec.kind.toUpperCase(),'upload'),
        ...datasets.map(d=>new Option(d.name+(d.owner?' · '+d.owner:''),d.id)));
      source.value=[...source.options].some(item=>item.value===preferred)?preferred:'';
      updateHint();
      syncValidationPolicy(spec);
      const iterative=spec.engine==='torch';
      $('#train-iterations').hidden=!iterative;
      for(const el of [learningRate,$('#train-epochs')])el.disabled=!iterative;
      if(!iterative)device.value='cpu';
      device.disabled=!iterative;
      $('#train-network').setAttribute('aria-label',spec.editable?'网络结构':'算法参数');
      $('#train-description').innerHTML=`<b>${esc(spec.name)} · ${trainingInput(spec)}</b><p>${esc(spec.description)}</p>`;
      const method={detection:'以 0.5 为置信度和交并比阈值，报告检测 F1、召回率和目标存在准确率。',
        segmentation:'报告逐图平均 Dice 和 IoU，预测与真值均空时记 1。',multitask:'报告退款、延迟两项准确率和同时预测正确的比例。',
        classification:'报告准确率、宏平均 F1、平衡准确率、ROC AUC 与 AP。',regression:'在原目标尺度上计算 MAE、RMSE 和 R²。',
        clustering:'评估簇分布与轮廓系数。',reduction:'计算标准化后特征的重构均方误差。',anomaly:'统计被判为异常的比例。无真值时无法计算准确率。'};
      $('#train-method').innerHTML=`<p>${method[spec.task]}${spec.sample==='text'?'仅用训练集建立词表和统计权重。':spec.kind==='csv'?'仅用训练部分拟合特征处理方案。':''}</p>`+
        (spec.sample.startsWith('sequence')?'<p>每行作为独立的序列窗口。按行留出时请预先排序并避免窗口重叠，连续预测还需单独回测。</p>':'');
    }
  }
  if(!form.dataset.ready){
    form.dataset.ready='1';
    const options=route.trainingOptions;
    form.dataset.options=options.toString();
    const previous=options.has('trial')?autoTrialConfig(options):t.jobs.find(j=>j.id===options.get('from'))?.config;
    const prior=availableTrainingAlgorithm(previous?.algorithm)?previous:null;
    const datasetId=prior?.dataset_id||options.get('dataset');
    const dataset=t.datasets.find(d=>d.id===datasetId);
    const algorithm=prior?.algorithm||options.get('algorithm');
    const example=route.page==='designer'&&!options.size;
    const valid=availableTrainingAlgorithm(algorithm)&&Object.hasOwn(trainingAlgorithms,algorithm)&&(route.page!=='designer'||trainingAlgorithms[algorithm].editable);
    const suggested={regression:'ridge',unsupervised:'kmeans'}[dataset?.workbench?.plan.task]||'logistic';
    listAlgorithms(valid?algorithm:example||dataset?.kind==='zip'?'cnn':suggested);
    learningRate.value=prior?.lr||trainingAlgorithms[choice.value].lr||0.01;
    $('#train-preprocessing').value=prior?.preprocessing||'numeric';
    updateChoices(datasetId||(prior?.source==='upload'?'upload':'sample'));
    setupNetwork(form,example?{algorithm:'cnn',layers:branchExample('cnn')}:prior);
    if(prior){
      $('#train-name').value=prior.name.slice(0,55)+' · '+uiText('复训');
      $('#train-epochs').value=prior.epochs||10;
      device.value=prior.device;
      syncAllocation('train',device.value==='cuda',prior);
      if(prior.control){
        $('#train-saving').checked=true;
        $('#train-patience').value=prior.control.patience;
        $('#train-step').value=prior.control.step;
      }
      syncValidationPolicy(trainingAlgorithms[choice.value],prior.split);
    }
    task.onchange=()=>{
      const next=Object.keys(trainingAlgorithms).find(k=>trainingAlgorithms[k].task===task.value);
      listAlgorithms(next);
      choice.onchange();
    };
    choice.onchange=()=>{
      const value=source.value;
      const spec=trainingAlgorithms[choice.value];
      learningRate.value=spec.lr||0.01;
      const compatible=file.accept==='.'+spec.kind;
      if(!compatible)file.value='';
      updateChoices(compatible||value==='sample'||value==='upload'?value:'');
      form.network.resetSelection();
      syncTrainingForm();
    };
    source.onchange=()=>{
      file.value='';resetTrainingCheck(form);updateHint();
      syncValidationPolicy(trainingAlgorithms[choice.value]);
      form.network.update();syncTrainingForm();
    };
    $('#train-preprocessing').onchange=()=>{resetTrainingCheck(form);updateHint();syncTrainingForm();};
    file.onchange=()=>{resetTrainingCheck(form);syncTrainingSubmit();};
    form.addEventListener('input',event=>{
      if(event.target.closest('#train-partition')){
        syncValidationPolicy(trainingAlgorithms[choice.value]);
        syncTrainingForm();
      }
      if(event.target.closest('#train-network,#train-iterations,#train-partition,#train-control,#train-resources')){
        resetTrainingCheck(form);
        syncTrainingSubmit();
      }
    });
    $('#train-check').onclick=()=>checkTrainingData(form);
    device.onchange=()=>{resetTrainingCheck(form);syncTrainingForm();};
    $('#train-comparison').onchange=()=>{resetTrainingCheck(form);syncTrainingSubmit();};
    $('#train-lookup').onclick=()=>lookupTraining(form);
    $('#train-dismiss').onclick=()=>dismissTraining($('#training-error'),syncTrainingForm);
    form.onsubmit=submitTraining;
  }else updateChoices(source.value);
  const designing=route.page==='designer';
  if(designing!==form.classList.contains('designing')){
    form.classList.toggle('designing',designing);
    $('#main .heading').outerHTML=trainingHeading(designing);
    form.network.changeView(designing);
  }
  const gpu=trainingAlgorithms[choice.value].engine==='torch'&&t.worker?.gpu;
  device.options[1].disabled=!gpu;
  device.options[1].textContent=gpu?'GPU · '+gpu:'GPU 不可用';
  syncAllocation('train',device.value==='cuda');
  const unavailable=device.value==='cuda'&&!gpu;
  syncTrainingSubmit();
  const pending=pendingTraining();
  $('#train-pending').hidden=!pending||submittingTraining;
  $('#train-lookup').disabled=$('#train-dismiss').disabled=submittingTraining;
  $('#train-warning').innerHTML=trainingAlert()+(workerUnsupported() ? '<div class="note warn">请升级训练服务以使用当前算法与划分设置。</div>':'')+(unavailable?'<div class="note warn">GPU 不可用，请重新选择设备。</div>':'');
  const quota=t.capacity,cap=quota&&(state.admin?quota.workspace:quota.limits);
  const available=cap?Math.max(0,Math.min(cap.active-quota.used.active,cap.jobs-quota.used.jobs)):null;
  $('#train-resource').innerHTML=hardwareSummary()+`<small>排队中 ${fmt(t.waiting)} · 同时运行 1 个任务</small>`+
    (cap?`<small>${state.admin?'工作区':'个人'}还可提交 ${available} 个任务</small>`:'');
}
function workerUnsupported(){
  const worker=state.training.worker,algorithm=$('#train-algorithm').value;
  const split=validationPolicy();
  const processed=state.training.datasets.find(d=>d.id===$('#train-source').value)?.workbench;
  return worker&&((processed&&!worker.workbench)||(!trainingAlgorithms[algorithm].editable&&!worker.algorithms?.includes(algorithm))||
    (!worker.custom_split&&(split.method!=='random'||split.percent!==20||split.seed!==42))||
    (split.folds&&!worker.cross_validation)||(!$('#train-preprocessing').disabled&&$('#train-preprocessing').value==='mixed'&&!worker.mixed_tables));
}
function syncTrainingSubmit(){
  const form=$('#training-form');
  if(!form)return;
  const worker=state.training.worker;
  const unsupportedBatch=syncTrainingBatch();
  const spec=trainingAlgorithms[$('#train-algorithm').value],toggle=$('#train-saving');
  const eligible=worker?.epoch_control&&spec?.engine==='torch'&&spec.sample===spec.task&&
    ['classification','regression'].includes(spec.task)&&$('#train-source').value!=='upload'&&
    !validationPolicy().folds&&!selectedCandidates().length;
  $('#train-control').hidden=toggle.disabled=!eligible;
  const inactive=toggle.disabled||!toggle.checked;
  $('#train-control-fields').hidden=inactive;
  $('#train-patience').disabled=$('#train-step').disabled=inactive;
  const blocked=unsupportedBatch||!worker||workerUnsupported()||!!form.preview||submittingTraining||!!form.network.error;
  $('#train-check').disabled=blocked||!worker?.previews||!$('#train-source').value;
  $('#train-submit').disabled=blocked||($('#train-device').value==='cuda'&&!worker.gpu)||
    !!pendingTraining()||form.previewFailed||!$('#train-source').value;
}
async function submitTraining(event){
  event.preventDefault();
  if(route.page!=='training'||submittingTraining||$('#train-submit').disabled||activeGuide?.id==='training')return;
  const form=event.target;
  return submitTrainingRequest(form,trainingConfig(form),$('#train-file'),$('#training-error'),syncTrainingForm);
}
async function submitTrainingRequest(form,body,file,output,sync){
  if(submittingTraining||pendingTraining())return;
  submittingTraining=true;
  output.textContent='';
  sync();
  try{
    if(body.source==='upload')body.data=await encodeTrainingFile(file.files[0]);
    if(!form.isConnected)return;
    const id=crypto.randomUUID().replaceAll('-','');
    rememberWork('training-submission',id);
    let result;
    try{
      result=await api('/api/training',{...body,submission_id:id});
    }catch(error){
      if(error.unknown===false&&pendingTraining()===id)
        rememberWork('training-submission',null);
      throw error;
    }
    if(!/^[a-f0-9]{32}$/.test(result?.id))throw Error('未收到有效的任务编号，请查询原任务。');
    if(pendingTraining()===id)rememberWork('training-submission',null);
    if(form.isConnected)location.hash='jobs/'+result.id;
    else toast('已提交，可在训练任务中查看');
  }catch(error){
    if(form.isConnected)output.textContent=error.message;
    else toast(error.message);
  }finally{
    submittingTraining=false;
    if(form.isConnected)sync();
    else {syncTrainingForm();syncAutoML();}
  }
}
