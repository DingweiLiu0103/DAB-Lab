const trainingAlgorithms={
  logistic:{name:'逻辑回归',category:'机器学习',kind:'csv',lr:0.01,glyph:'activity',
    description:'从数值特征建立线性分类基线，适合先验证表格数据的区分度。',structure:'线性分类层'},
  mlp:{name:'多层感知机',category:'深度学习',kind:'csv',lr:0.005,glyph:'plan',
    description:'学习多个数值特征之间的非线性关系，可与逻辑回归使用同一份表格。',structure:'两层隐藏层 · 64 / 32 · ReLU'},
  cnn:{name:'卷积神经网络',category:'计算机视觉',kind:'zip',lr:0.001,glyph:'vision',
    description:'从图片中学习颜色、纹理和形状，预测每张图片所属的类别。',structure:'两层卷积与池化 · 32 × 32 RGB'}
};
const trainingSamples={
  csv:{name:'数值二分类',info:'600 个样本 · 4 个数值特征 · 2 类',algorithm:'logistic'},
  zip:{name:'条纹方向识别',info:'240 张图片 · 横条和竖条 · 2 类',algorithm:'cnn'}
};
const dataHelp={
  csv:'UTF-8 CSV，首行为列名，末列为分类标签，前面为 1–128 列数值。最多 20,000 行。',
  zip:'ZIP 根目录按类别分文件夹，内放 JPG 或 PNG，最多 2,000 张，每张不超过 4 MiB、400 万像素，解压后共 64 MiB 以内。'
};
function trainingSize(bytes){
  if(!Number.isFinite(bytes))return '—';
  const unit=bytes>=1024**3?'GiB':bytes>=1024**2?'MiB':bytes>=1024?'KiB':'B';
  return (bytes/({GiB:1024**3,MiB:1024**2,KiB:1024,B:1})[unit]).toFixed(unit==='B'?0:1)+' '+unit;
}
function algorithmName(job){return trainingAlgorithms[job.config.algorithm]?.name||'未知算法';}
function algorithmPage(){
  const cards=Object.entries(trainingAlgorithms).map(([id,spec])=>`<section class="studio-section algorithm-card">
    <span class="studio-symbol">${icon(spec.glyph)}</span><small>${spec.category}</small>
    <h2>${spec.name}</h2><p>${spec.description}</p>
    <dl><dt>数据类型</dt><dd>${spec.kind==='csv'?'数值表格 · CSV':'分类图片 · ZIP'}</dd>
    <dt>默认结构</dt><dd>${spec.structure}</dd><dt>默认学习率</dt><dd>${spec.lr}</dd></dl>
    ${studioLink('training?algorithm='+id,'使用此算法','arrow','btn')}</section>`).join('');
  return heading('算法中心','选择适合数据类型的分类算法，进入训练配置。',studioLink('training-data','管理数据集','right','btn'))+
    `<div class="studio"><div class="algorithm-grid">${cards}</div>
      ${studioSection('训练与验证方式',`<p>三种算法均支持 CPU 和可用的 NVIDIA GPU。按类别随机留出约 20% 数据进行验证，固定随机种子为 42。</p>
      <p>表格特征使用训练集的均值和标准差进行标准化。优化器为 Adam，批量大小为 64，损失函数为交叉熵。训练完成后保留最后一轮权重。</p>`)}</div>`;
}
function trainingDataPage(){
  const t=state.training;
  const rows=t.datasets.map(d=>`<div class="studio-item">${icon(d.kind==='zip'?'vision':'data')}
    <div><b>${esc(d.name)}</b><small>${d.kind.toUpperCase()} · ${trainingSize(d.size)} · ${date(d.created*1000)}
    ${d.owner?' · '+esc(d.owner):''} · <span title="${esc(d.sha256)}">SHA-256 ${esc(d.sha256.slice(0,10))}</span></small></div>
    ${studioLink('training?dataset='+d.id,'用于训练','arrow','btn small')}
    ${action('删除','studio-remove-data',d.id,'text-btn')}
  </div>`).join('');
  const samples=Object.entries(trainingSamples).map(([kind,sample])=>`<div class="studio-item">
    ${icon(kind==='zip'?'vision':'data')}<div><b>${sample.name}</b><small>${sample.info}</small></div>
    ${studioLink('training?algorithm='+sample.algorithm,'用于训练','arrow','btn small')}</div>`).join('');
  const add=t.enabled?action(icon('upload')+' 导入数据集','studio-save-data','','btn primary'):'';
  return heading('数据集管理','保存用于模型训练的表格和图片。',add)+`<div class="studio">${trainingAlert()}
    ${studioSection('训练数据集',rows||studioBlank('尚未保存训练数据','导入后可反复用于训练。仅使用一次的文件可以在新建训练时临时上传。','','data'),
      state.can_evaluate?studioLink('datasets','前往评测题集','right'):'')}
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
    <p class="helper">文件最大 16 MiB，2–50 个类别，每类至少 5 个样本。文件保存在工作区，删除前可重复使用，样本在训练时校验。</p>
    ${formActions('保存数据集')}</form>`);
  const file=$('#data-file'),name=$('#modal-form [name=name]');
  file.onchange=()=>{
    if(file.files[0]&&!name.value.trim())name.value=file.files[0].name.replace(/\.(csv|zip)$/i,'').slice(0,60);
  };
  bindForm(async form=>{
    const input=file.files[0],kind=input?.name.split('.').at(-1).toLowerCase();
    if(!['csv','zip'].includes(kind))throw Error('请选择 CSV 或 ZIP 文件。');
    await api('/api/training/datasets',{name:form.get('name'),kind,data:await encodeTrainingFile(input)});
    toast('数据集已保存');
  });
}

// Keep the live form in the DOM across polling, including file handles and IME composition.
function trainingHeading(designing){
  return designing?heading(names.designer,'',studioLink('training','配置训练','arrow','btn primary')):
    heading('模型训练','',action(icon('guide')+' 训练向导','guide-topic','training','btn')+studioLink('jobs','训练任务','right','btn'));
}
function trainingPage(){
  return trainingHeading(false)+
    `<form class="studio training-layout" id="training-form">
      <div class="studio training-settings">
      <section class="studio-section studio-form">
        <h2>新建训练</h2>
        <label class="field">任务名称<input id="train-name" required maxlength="60" placeholder="例如：客户流失预测"></label>
        <label class="field">训练算法<select id="train-algorithm">
          ${Object.entries(trainingAlgorithms).map(([key,s])=>`<option value="${key}">${s.category} · ${s.name}</option>`).join('')}
        </select></label>
        <label class="field">训练数据<select id="train-source" required></select></label>
        <input type="file" id="train-file" hidden aria-label="临时上传训练数据">
        <small id="train-hint"></small>
      </section>
      <section class="studio-section studio-form train-run">
        <label class="field">计算设备<select id="train-device">
          <option value="cpu">CPU</option><option value="cuda" disabled>GPU 不可用</option>
        </select></label>
        <div class="training-pair">
          <label class="field">训练轮数<input type="number" id="train-epochs" min="1" max="100" value="10" required></label>
          <label class="field">学习率<input type="number" id="train-lr" min="0.0001" max="0.1" step="any" value="0.01" required></label>
        </div>
        <div id="train-warning"></div>
        <div id="layer-error" class="layer-error" role="alert"></div>
        <div id="training-error" class="inline-error" role="alert"></div>
        <div class="studio-submit"><small>最多 100 轮 · 运行上限 30 分钟</small>
          <button class="btn primary" type="submit" id="train-submit" disabled>${icon('run')} 提交训练</button></div>
      </section>
      ${studioSection('训练资源','<div id="train-resource"></div>',studioLink('scheduler','队列','right'))}
      </div>
      <div class="studio training-side">
        <section class="studio-section" id="train-network" aria-label="网络结构"></section>
        ${studioSection('算法说明','<div id="train-description"></div>',studioLink('algorithms','算法中心','right'))}
        ${studioSection('验证方式','<p>每类留出约 20% 的样本用于验证。每轮记录训练损失和验证准确率，完成后生成分类报告，保存最后一轮权重。</p>')}
      </div>
    </form>`;
}
let submittingTraining=false;
function syncTrainingForm(){
  const form=$('#training-form');
  if(!form)return;
  const t=state.training,choice=$('#train-algorithm'),source=$('#train-source'),file=$('#train-file');
  const device=$('#train-device'),learningRate=$('#train-lr');
  const updateHint=()=>{
    const kind=trainingAlgorithms[choice.value].kind,upload=source.value==='upload';
    file.hidden=!upload;
    file.required=upload;
    file.accept='.'+kind;
    $('#train-hint').textContent=upload?dataHelp[kind]+' 限 16 MiB，每类至少 5 个样本，任务结束后清除临时文件。':
      source.value==='sample'?trainingSamples[kind].info+' · 合成数据':
      source.value?'使用已保存的数据集，原件会保留。':'原数据已移除，请重新选择。';
  };
  function updateChoices(preferred){
    const spec=trainingAlgorithms[choice.value],sample=trainingSamples[spec.kind];
    const datasets=state.training.datasets.filter(d=>d.kind===spec.kind);
    const key=JSON.stringify([choice.value,datasets.map(d=>d.id)]);
    if(source.dataset.options!==key){
      source.dataset.options=key;
      source.replaceChildren(new Option('内置样例 · '+sample.name,'sample'),
        new Option('临时上传 · '+spec.kind.toUpperCase(),'upload'),
        ...datasets.map(d=>new Option(d.name+(d.owner?' · '+d.owner:''),d.id)));
      source.value=preferred;
      updateHint();
      $('#train-description').innerHTML=`<b>${spec.name}</b><p>${spec.description}</p>`;
    }
  }
  if(!form.dataset.ready){
    form.dataset.ready='1';
    const options=route.trainingOptions;
    form.dataset.options=options.toString();
    const prior=t.jobs.find(j=>j.id===options.get('from'))?.config;
    const datasetId=prior?.dataset_id||options.get('dataset');
    const dataset=t.datasets.find(d=>d.id===datasetId);
    const algorithm=prior?.algorithm||options.get('algorithm');
    const example=route.page==='designer'&&!options.size;
    choice.value=Object.hasOwn(trainingAlgorithms,algorithm)?algorithm:example||dataset?.kind==='zip'?'cnn':'logistic';
    learningRate.value=prior?.lr||trainingAlgorithms[choice.value].lr;
    updateChoices(datasetId||(prior?.source==='upload'?'upload':'sample'));
    setupNetwork(form,example?{algorithm:'cnn',layers:branchExample('cnn')}:prior);
    if(prior){
      $('#train-name').value=prior.name.slice(0,55)+' · 复训';
      $('#train-epochs').value=prior.epochs;
      device.value=prior.device;
    }
    choice.onchange=()=>{
      const value=source.value;
      const spec=trainingAlgorithms[choice.value];
      learningRate.value=spec.lr;
      const compatible=file.accept==='.'+spec.kind;
      if(!compatible)file.value='';
      updateChoices(compatible?value:value==='upload'?'upload':'sample');
      form.network.resetSelection();
      syncTrainingForm();
    };
    source.onchange=()=>{file.value='';updateHint();form.network.update();syncTrainingForm();};
    device.onchange=syncTrainingForm;
    form.onsubmit=submitTraining;
  }else updateChoices(source.value);
  const designing=route.page==='designer';
  if(designing!==form.classList.contains('designing')){
    form.classList.toggle('designing',designing);
    $('#main .heading').outerHTML=trainingHeading(designing);
    form.network.changeView(designing);
  }
  const gpu=t.worker?.gpu;
  device.options[1].disabled=!gpu;
  device.options[1].textContent=gpu?'GPU · '+gpu:'GPU 不可用';
  const unavailable=device.value==='cuda'&&!gpu;
  syncTrainingSubmit();
  $('#train-warning').innerHTML=trainingAlert()+(unavailable?'<div class="note warn">GPU 不可用，请重新选择设备。</div>':'');
  $('#train-resource').innerHTML=hardwareSummary()+`<small>排队中 ${fmt(t.waiting)} · 同时运行 1 个任务</small>`;
}
function syncTrainingSubmit(){
  const worker=state.training.worker;
  $('#train-submit').disabled=!worker||($('#train-device').value==='cuda'&&!worker.gpu)||
    submittingTraining||!!$('#training-form').network.error;
}
async function submitTraining(event){
  event.preventDefault();
  if(route.page!=='training'||submittingTraining||$('#train-submit').disabled||activeGuide?.id==='training')return;
  const form=event.target,source=$('#train-source').value;
  const body={name:$('#train-name').value.trim(),algorithm:$('#train-algorithm').value,device:$('#train-device').value,
    epochs:$('#train-epochs').valueAsNumber,lr:$('#train-lr').valueAsNumber,source,layers:structuredClone(form.network.current())};
  if(!['sample','upload'].includes(source))Object.assign(body,{source:'dataset',dataset_id:source});
  submittingTraining=true;
  $('#training-error').textContent='';
  $('#train-submit').disabled=true;
  try{
    if(source==='upload')body.data=await encodeTrainingFile($('#train-file').files[0]);
    if(!form.isConnected)return;
    const result=await api('/api/training',body);
    if(form.isConnected)location.hash='jobs/'+result.id;
    else toast('已提交，可在训练任务中查看');
  }catch(error){
    if(form.isConnected)$('#training-error').textContent=error.message;
    else toast(error.message);
  }finally{
    submittingTraining=false;
    syncTrainingForm();
  }
}
