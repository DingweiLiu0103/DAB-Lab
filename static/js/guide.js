// Keep only guide preferences on this device. Form values, drafts and credentials stay out.
const guideKey='dab.guide.v1';
const guideTopics={
  workspace:['guide','认识工作台','熟悉主要功能的位置'],
  training:['training','训练一个模型','选择算法和数据，查看训练任务与验证报告'],
  report:['report','读懂示例报告','总分相同，怎样找出模型各自答错的题？'],
  model:['model','连接模型','填写接口、密钥和模型 ID'],
  scenario:['book','用 AI 构建题集','用示例定义场景，准备本地草稿'],
  assistant:['assistant','让助手帮忙','描述需求、引用资料、控制调用次数'],
  run:['run','数据集评测','选择模型，确认题目和调用预算'],
  benchmark:['run','并发性能测试','设置并发和请求预算'],
  review:['check','复核与发布','核对出题内容和评分规则']
};
let guideMemory={},welcomeChecked=false;
function readGuides(){
  for(const storage of ['localStorage','sessionStorage']){
    try{
      const saved=JSON.parse(window[storage].getItem(guideKey));
      if(saved&&typeof saved==='object')return {...guideMemory,...saved};
    }catch{ /* Some browsers block persistent storage. */ }
  }
  return guideMemory;
}
function markGuide(topic){
  const previous=readGuides();
  // Reading the public demo before signing in should leave the workspace welcome available.
  const next={seen:!route.demo||previous.seen===true};
  for(const id of Object.keys(guideTopics))if(previous[id]===true||id===topic)next[id]=true;
  guideMemory=next;
  for(const storage of ['localStorage','sessionStorage']){
    try{window[storage].setItem(guideKey,JSON.stringify(next));break;}catch{ /* Fall back to this tab. */ }
  }
  syncGuideEntry();
}
function syncGuideEntry(){
  const status=readGuides();
  $('#guide-entry')?.classList.toggle('unread',!status.seen);
  for(const el of $$('[data-guide-done]'))el.hidden=status[el.dataset.guideDone]!==true;
}
function guideCheck(id){
  return `<small class="guide-read" data-guide-done="${id}" hidden>${icon('check')}看过</small>`;
}
// The workspace can already contain other colleagues' experiments on a first visit.
function welcomeNewUser(){
  if(welcomeChecked||!state.username||document.hidden)return;
  welcomeChecked=true;
  if(readGuides().seen||activeGuide||$('#dialog').open)return;
  if(state.training_enabled){
    // The unified dashboard offers both starting points inline without covering the workspace.
    syncGuideEntry();
    return;
  }
  guideCenter(true);
}
function guideCenter(welcome=false){
  if(!state.can_evaluate){
    modal('使用引导',`<section class="guide-menu"><h3>从数据到模型</h3>
      <p>在「${names['training-data']}」保存表格或图片，也可以直接试用内置样例。</p>
      <p>到「${names.training}」选择算法和设备。提交后在「${names.jobs}」查看进度，完成后到「${names.registry}」查看验证报告和下载权重。</p>
      ${action('查看训练步骤','guide-topic','training','btn primary')}</section>`);
    markGuide();
    return;
  }
  modal(welcome?'欢迎使用 '+identity.name:'使用引导',`<section class="guide-menu" ${welcome?'id="guide-welcome"':''}>
    ${welcome?'<p class="guide-intro">先跟着示例体验，或直接选择任务。随时可从侧栏「使用引导」重新打开。</p>':''}
    <section class="guide-demo"><div>${icon('report')}<span>无需密钥 · 约 1 分钟</span>${guideCheck('report')}</div>
      <h3>两款模型都得了 50%，该怎么选？</h3>
      <p>用 12 道订单和库存题，跟着示例从总分找到具体的 SQL 差异。</p>
      <a class="btn primary" href="/demo#guide" target="_blank" rel="noopener" aria-label="跟着示例体验，在新标签页中打开">跟着示例体验 ${icon('link')}</a>
    </section>
    <div class="guide-heading"><h3>在工作台动手试试</h3>${action('认识工作台'+icon('arrow'),'guide-topic','workspace','text-btn')}</div>
    ${[...(state.training_enabled?['training']:[]),'model','scenario','assistant','run'].map(topic=>{
      const [glyph,title,description]=guideTopics[topic];
      const quickRun=topic==='run'&&state.datasets.some(d=>d.id==='demo-retail');
      return `<button class="guide-option" type="button" data-action="guide-topic" data-id="${topic}">
        <span class="guide-symbol">${icon(glyph)}</span><span><strong>${quickRun?'试跑一道题':title}</strong>
        <small>${description}</small></span>${guideCheck(topic)}${icon('arrow')}</button>`;
    }).join('')}
    <p class="guide-safety">引导不会自动发送消息、调用模型或启动实验。</p>
  </section>`);
  if(welcome){
    dialogTrigger=$('#main');
    $('.guide-demo a').focus({preventScroll:true});
  }
  markGuide();
}

// A form can also start its own walkthrough without reopening or resetting it.
function setGuideHelp(){
  if(activeGuide?.layer.parentNode===$('#dialog'))endGuide(false,false);
  const button=$('#guide-context');
  if(!button)return; // The public demo has its own minimal dialog header.
  $('#guide-skip').hidden=!$('#guide-welcome');
  let id='';
  if($('.connection-form'))id='model';
  else if($('#sc-start'))id='scenario';
  else if($('#sc-editor'))id='review';
  else if($('#modal-form.run-form:not([hidden])'))id='run';
  else if($('#benchmark-form')&&!$('#performance-panel[hidden]'))id='benchmark';
  button.hidden=!id;
  button.dataset.id=id;
}
async function openGuideTopic(id){
  if(id==='training'){
    closeModal();
    if(route.page!=='training'){
      window.addEventListener('hashchange',()=>{if(route.page==='training')startGuide('training');},{once:true});
      location.hash='training';
      return;
    }
  }else if(id==='workspace'){
    closeModal();
  }else if(id==='model')modelForm();
  else if(id==='scenario'){
    const menu=$('.guide-menu');
    const drafts=await api('/api/scenarios');
    if(!menu?.isConnected||!$('#dialog').open)return;
    await openScenarios('text',drafts);
  }else if(id==='run'){
    if(state.datasets.some(d=>d.id==='demo-retail'))newExperiment(null,[],'demo-retail',{quickRetail:true},{quick:true});
    else newExperiment();
    if(!$('.run-form'))return;
  }else if(id==='assistant'){
    closeModal();
    if(route.page!=='assistant'){
      window.addEventListener('hashchange',()=>{
        if(route.page==='assistant')startGuide('assistant');
      },{once:true});
      location.hash='assistant';
      return;
    }
  }else return;
  startGuide(id);
}

function guideSteps(id){
  const ready=state.models.some(m=>m.has_key);
  const steps={
    training:[
      ['#train-algorithm','选择训练算法','先确定分类、回归、聚类、降维或异常检测任务，再选择适合数据的算法。'],
      ['#train-source','准备训练数据','可以选择内置样例，或在「'+names.workbench+'」整理表格。点击「检查训练数据」核对格式、样本分布与划分。'],
      ['#train-network .studio-section-head','配置模型','检查算法参数。多层感知机分类和卷积网络还支持拖拽编辑网络结构。'],
      ['#train-device','选择计算设备','GPU 需要训练服务完成 CUDA 自检。当前不可用时可以选择 CPU。'],
      ['#train-submit','检查后提交','引导不会提交任务。训练完成后，在「'+names.registry+'」查看验证报告、下载权重。']
    ],
    workspace:[
      ['#rail [data-nav=models]','连接被测模型','在模型连接页添加模型、测试接口。点击高亮的入口可直接前往，或用下一步继续参观。'],
      ['#rail [data-nav=datasets]','准备自己的题集','用 AI 构建题集，也可以导入 CSV、Excel、票据或同事分享的场景包。'],
      ['#rail [data-nav=assistant]','让助手帮忙','直接描述业务场景，输入 @ 引用资料。助手在发布题集和启动实验前会请你确认。'],
      ['#rail [data-action=new]','创建一次对比','选两个模型和同一批题目。先检查预计调用量，确认预算后再运行。'],
      ['#rail [data-nav=experiments]','回到实验记录','在这里看进度、打开报告和对照答案。侧栏的使用引导可以随时重看。']
    ],
    model:[
      ['.connection-form [name=provider]','选择供应商','使用内网或自建服务时，选择兼容接口。也可以选平台提供的供应商预设。'],
      ['.connection-form [name=base_url]','核对接口地址','填写服务的基础地址，通常以 /v1 结尾。不要填完整的对话请求路径。'],
      ['.connection-form [name=api_key]','填写 API Key','密钥由服务端保存。编辑已有密钥的连接时，留空即可保留。请勿将密钥粘贴到对话或题目里。'],
      ['#provider-model','使用准确的模型 ID','按服务商的名称填写，也可以主动获取模型列表。保存后，在模型连接页测试连通性。']
    ],
    scenario:[
      ['#sc-start .sc-types','先选评分方式','工单分类、信息提取选文本任务。需要按表格计算金额或排名时选表格分析。'],
      ['#sc-example','用样例起步','新建空白场景时，点这里可填入示例。已有内容可以直接跳到下一步。'],
      ['#sc-brief','写清判分规则','说明要完成的任务、答案格式和边界。例如只统计已付款订单，退款订单不计入销售额。'],
      ['#sc-create','先在本地建草稿','填好名称和说明后自行创建。下一页可手动编题，或预览发送内容后再让 AI 出题。']
    ],
    review:[
      ['#sc-preview','检查将发送的内容','生成题目前，先预览模型会收到哪些场景说明和表格信息。'],
      ['#sc-save','校验题目与答案','核对题意、评分规则和标准答案。表格题会在本地运行参考查询。'],
      ['#sc-reviewed','确认后再发布','核对全部题目后勾选确认，再点击“发布并选模型”。后续修改不会影响原实验。']
    ],
    assistant:[
      ['#assistant-message','从一个具体需求开始','试着描述“请为售后工单分流设计 6 道题，覆盖退款、换货和模糊表达”。'],
      ['#assistant-mention','用 @ 引用工作区内容','可引用草稿、题集、模型或实验。需要分析自己的表格时点旁边的附件按钮。'],
      ['#assistant-limit','控制本轮调用次数',ready?'发送前选择模型和次数上限。发送可能产生费用，发布和启动实验还需要确认。':'先到模型连接页配置支持工具调用的模型，再选择本轮次数上限。']
    ],
    run:[
      ['.run-form .model-choices','选择被测模型',ready?'先选一个模型试跑。选择多个模型可对比相同题目，基线用来衡量提升或退步。':'当前还没有可用密钥。你可以先熟悉表单，之后到模型连接页完成配置。'],
      $('#bank-review:not([hidden])')?
        ['#bank-summary-title','核对已选题目','展开清单检查实际参与评测的题。首次试跑建议只选一道，便于核对答案和用时。']:
        ['#bank-progress','核对题目范围','这里显示当前分类的可选题数。首次运行可先选一道题，所有被测模型会回答同样的问题。'],
      $('.quick-run')?['#quick-plan','确认快速评测方案','每题运行一次。需要调整并发、重复次数、架构或预算时，切换到专业评测。']:
      ['#run-repeats','从每题运行一次开始','重复运行有助于检查稳定性，也会增加调用量。先跑通流程，再扩大样本。'],
      ['#run-estimate','运行前看预算','核对模型、实际题集和调用上限。对比时可先返回修改，确认运行后才提交。完成后可在实验记录里打开报告。']
    ],
    benchmark:[
      ['#benchmark-form [name=connection]','选择一个模型','并发测试会同时发送多条请求。先选好模型，确认接口允许的请求频率。'],
      ['.sweep-choice','从小并发开始','想看响应时间随负载的变化，选逐档增加。只验证一个并发数，选固定并发。'],
      ['#benchmark-form [name=load]','选好每档的工作量','每档一批适合先试通。要比较相同工作量下的耗时，可以让每档发送相同数量的请求。'],
      ['.sweep-budget','核对总请求数','检查请求数、Token 和额外校准次数。点击“创建并运行”才会开始测试，可能产生费用。']
    ],
    report:[
      ['.benchmark .figure-sheet','同分也有不同强项','A 答对 3 道订单题，B 答对 9 道库存题。每个数据集各占一半，所以总分都是 50%。'],
      ['.heading-actions [data-action=q-jump]','找出退步的题','以 A 为基线。点击高亮按钮，看看哪些题 A 答对了，B 却没答对。','查看退步题'],
      ['.q-table tbody tr:first-child .q-title button','打开一道题','现在只看退步的 3 道订单题。点第一道题，对照两个模型的回答和工具调用。','对照答案'],
      ['#q-contents .q-columns section:last-child .q-first','定位第一次分歧','A 用 paid = 1 筛掉未付款订单，B 漏掉了这个条件。总分相同时，也要看哪个模型更适合自己的业务。']
    ]
  };
  return steps[id];
}
