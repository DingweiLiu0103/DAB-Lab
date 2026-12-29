'use strict';

// Local fixture only. Verify live translation, account boundaries and offline reports.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const assert=require('node:assert/strict');

async function run(){
  const child=spawn(process.env.PYTHON||'python',['-m','tests.browser_fixture'],{
    stdio:['pipe','pipe','inherit'],windowsHide:true
  });
  const output=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  let browser;
  try{
    const {port,code,preview}=JSON.parse((await output.next()).value);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL||'chrome'});
    const context=await browser.newContext({viewport:{width:1360,height:900}});
    const errors=[],writes=[];
    context.on('weberror',e=>errors.push(e.error().message));
    await context.route('**/*',r=>{
      const req=r.request();
      if(!req.url().startsWith(base+'/'))return r.abort();
      if(req.method()==='POST'&&!req.url().endsWith('/api/auth/touch'))writes.push(req.url());
      return r.continue();
    });
    const page=await context.newPage();
    page.setDefaultTimeout(10000);
    const check=async(selector,expected)=>assert.equal((await page.locator(selector).innerText()).trim(),expected);
    const flip=async(scope='')=>page.locator(scope+' .language-switch').click();
    const visit=async name=>{
      await require('./rail.cjs').clickIn(page)('[data-nav="'+name+'"]');
      await page.waitForSelector('[data-nav="'+name+'"].active',{state:'attached'});
    };
    await page.goto(base);
    await page.locator('#login-submit').waitFor();
    await check('.entry-mark b','DataForge');
    assert.match(await page.title(),/ · DataForge$/);
    await check('h1','设置管理员');
    await page.fill('#username','模型连接');
    await flip();
    await check('h1','Set up administrator');
    assert.equal(await page.inputValue('#username'),'模型连接');
    await page.fill('#code',code);
    await page.fill('#password','Local-language-test-41!');
    await page.fill('#confirm','mismatch');
    await page.click('#login-submit');
    await check('#login-error','Passwords do not match.');
    assert.equal(writes.length,0);
    await page.fill('#confirm','Local-language-test-41!');
    await page.route('**/api/auth/setup',r=>r.fulfill({
      status:429,json:{retry_after:1,error:'请稍后再试。'}
    }),{times:1});
    await page.click('#login-submit');
    await page.getByText('Retry in 1 second',{exact:true}).waitFor();
    await flip();
    await page.waitForSelector('#login-submit:enabled');
    await check('#login-submit','创建账号并登录');
    await flip();
    await check('#login-submit','Create account and sign in');
    await page.click('#login-submit');
    await page.waitForSelector('#guide-welcome');
    await check('#dialog-title','Welcome to DataForge');
    await flip('#dialog');
    await check('#dialog-title','欢迎使用 DataForge');
    await flip('#dialog');
    await page.click('#close-dialog');
    const checkToolbar=async(vertical=false)=>{
      const tools=page.locator('#rail .rail-links');
      const buttons=tools.locator('.icon-button');
      const controls=await buttons.evaluateAll(list=>list.map(b=>{
        const icon=b.querySelector('svg').getBoundingClientRect();
        const box=b.getBoundingClientRect();
        return {x:icon.x,y:icon.y,size:icon.width,w:box.width,h:box.height,label:b.ariaLabel,short:b.dataset.short};
      }));
      assert.deepEqual(controls.map(c=>c.short),['引导','语言','账号','GitHub']);
      await page.mouse.move(310,110);
      for(const button of await buttons.all()){
        const content=()=>button.evaluate(el=>getComputedStyle(el,'::before').content);
        assert.equal(await content(),'none');
        await button.hover();
        const key=await page.getAttribute('html','lang')==='en'?'data-en':'data-short';
        assert.equal(await content(),JSON.stringify(await button.getAttribute(key)));
        await page.mouse.move(310,110);
      }
      const axis=vertical?'y':'x',cross=vertical?'x':'y',first=controls[0];
      const step=controls[1][axis]-first[axis];
      if(vertical){
        const gap=await page.locator('#workspace-nav > a').evaluateAll(([a,b])=>{
          const label=getComputedStyle(a,'::before');
          const offset=label.display==='none'?0:parseFloat(label.lineHeight)+parseFloat(getComputedStyle(a).gap);
          return b.getBoundingClientRect().top-a.getBoundingClientRect().top-offset;
        });
        assert.ok(Math.abs(step-gap)<1);
      }
      assert.ok(step>=(vertical?36:44)&&controls.every((c,i)=>c.label&&c.size===20&&
        Math.abs(c.w-first.w)<1&&Math.abs(c.h-first.h)<1&&Math.abs(c[cross]-first[cross])<1&&
        Math.abs(c[axis]-first[axis]-step*i)<1));
      assert.match(await tools.locator('.project-link').getAttribute('href'),/^https:\/\/github\.com\//);
      await tools.locator('summary').click();
      await check('#account-name','模型连接');
      await page.keyboard.press('Escape');
      await page.locator('.account-menu[open]').waitFor({state:'detached'});
    };
    assert.equal(await page.getAttribute('#rail-toggle','aria-expanded'),'false');
    await checkToolbar(true);
    await page.click('#rail-toggle');
    await checkToolbar();
    await page.click('#rail-toggle');
    await flip('#rail');
    await check('#main h1','工作台首页');
    await flip('#rail');
    await page.click('#rail-toggle');
    await check('#main h1','Home');
    assert.equal(await page.getAttribute('html','lang'),'en');
    const before=writes.length;
    await page.click('#guide-entry');
    await page.click('[data-action=guide-topic][data-id=data]');
    for(const title of ['Receive workflow data','Prepare training data','Prepare a table',
      'Choose an algorithm for your task','Enable training','Configure a training run','Compare candidates with AutoML',
      'Track training','Validate a trained model']){
      await check('#guide-title',title);
      assert.doesNotMatch(await page.locator('#guide-instruction').innerText(),/\p{Script=Han}/u);
      await page.click('[data-tour=next]');
    }
    await page.locator('#guide-layer').waitFor({state:'detached'});
    // Check the actual localized DOM, including inactive options and tooltips.
    // Deliberately use a Chinese account name and preserve its original value.
    const routes=await page.locator('#workspace-nav [data-nav]').evaluateAll(links=>links.map(a=>a.dataset.nav));
    for(const route of routes){
      await visit(route);
      await page.waitForSelector('#main h1');
      assert.equal(await page.locator('#main > .heading p').count(),0,route);
      const untranslated=await page.locator('#main').evaluate(root=>{
        const labels=[root.innerText,...Array.from(root.querySelectorAll('option,optgroup,[placeholder],[title],[aria-label],[data-title],[data-label]'))
          .flatMap(n=>[n.localName==='option'?n.textContent:'',n.label,n.placeholder,n.title,n.ariaLabel,n.dataset.title,n.dataset.label])];
        return labels.filter(Boolean).join('\n').split('\n').filter(line=>
          /\p{Script=Han}/u.test(line.replaceAll('模型连接','').replaceAll('切换到中文','').replaceAll('中文','')));
      });
      assert.deepEqual(untranslated,[],route+' contains untranslated labels: '+untranslated.slice(0,4).join(' | '));
    }
    const dynamic=await page.evaluate(()=>[
      '工作区还可提交 7 个任务',
      '训练 480 · 验证 120 · 4 个特征',
      '验证集有 3 条样本的输入特征与训练集重复，请检查重复采样或数据泄漏。',
      '对比模型结果 · 2 项待确认',
      '输入量和实际费用取决于题目、工具和模型计价。',
      '上限不足，至少 2 次试验无法调用模型。',
      '海豚将执行「sales」v2，业务日期为 2026-03-05。同版本、同日期已有批次时会打开原记录。',
      '未结束任务（每人最多 8）',
      '已占用 2 / 6 次 · 本实验在途 1 次',
      '3 折 · 宏平均 F1 · 600 秒搜索预算。 最多拟合 16 次，含最终重训。',
      '1 个数据集 · 3 题 已就绪 3 题 每份票据 1 题 · 一次识别所有字段',
      '终端 2',
      '终端 2 · 已结束',
      '移除引用 业务数据甲'
    ].map(uiText));
    assert.equal(dynamic.pop(),'Remove reference 业务数据甲');
    for(const value of dynamic)assert.doesNotMatch(value,/\p{Script=Han}/u);
    assert.match(dynamic[6],/sales.*v2.*2026-03-05/);
    await visit('automl');
    await page.waitForSelector('#auto-name');
    assert.doesNotMatch(await page.inputValue('#auto-name'),/\p{Script=Han}/u);
    await page.fill('#auto-name','我的任务');
    await flip('#rail');
    await flip('#rail');
    assert.equal(await page.inputValue('#auto-name'),'我的任务');
    console.log('PASS English navigation, options and dynamic copy across '+routes.length+' pages');
    await visit('models');
    await page.click('[data-action=add-model]');
    const input='#dialog input[name=name]';
    await page.fill(input,'工作台首页');
    const opts=()=>page.locator('#dialog select').evaluateAll(nodes=>nodes.map(n=>n.value));
    const original=await opts();
    await flip('#dialog');
    await check('#dialog-title','添加模型');
    await flip('#dialog');
    await check('#dialog-title','Add model');
    assert.deepEqual(await opts(),original);
    assert.equal(await page.inputValue(input),'工作台首页');
    await page.click('#close-dialog');
    await visit('algorithms');
    await page.fill('#studio-search','logistic regression');
    await page.getByText('Logistic regression',{exact:true}).first().waitFor();
    await visit('assistant');
    await page.waitForSelector('#assistant-message:enabled');
    await page.fill('#assistant-message','实验记录');
    await flip('#rail');
    assert.equal(await page.inputValue('#assistant-message'),'实验记录');
    await flip('#rail');
    assert.equal(writes.length,before);
    await page.reload();
    await page.waitForSelector('#assistant-message');
    await check('#main h1','Evaluation assistant');
    console.log('PASS setup, validation, persistence, navigation, search, modal and unsent input');
    await visit('experiments');
    await page.click('[data-action=quick-retail]');
    await page.getByText(/Up to 1 model call/).first().waitFor();
    await page.click('#compare-next');
    await page.click('#modal-form [type=submit]');
    await page.waitForSelector('.detail-meta .completed',{timeout:20000});
    await page.locator('.model-comparison [data-label="Graded / run"]').first().waitFor();
    await flip('#rail');
    await page.locator('.model-comparison [data-label="已评分 / 已运行"]').first().waitFor();
    await flip('#rail');
    await page.locator('a[href^="#report/"]').first().click();
    await page.click('.report-menu summary');
    const download=page.waitForEvent('download');
    await page.click('[data-action=share-report]');
    const markup=require('node:fs').readFileSync(await (await download).path(),'utf8');
    assert.match(markup,/<html lang="en">/);
    assert.match(markup,/Evaluation summary/);
    assert.doesNotMatch(markup,/Reader [AB]|<script|\p{Script=Han}/u);
    console.log('PASS local comparison, budget and anonymized English HTML summary');
    const demo=await context.newPage();
    demo.setDefaultTimeout(10000);
    await demo.goto(base+'/demo');
    await demo.click('#report-tab-questions');
    await demo.locator('#q-query').fill('orders');
    await demo.locator('.report-path .language-switch').click();
    await page.waitForSelector('html[lang="zh-CN"]');
    assert.equal(await demo.inputValue('#q-query'),'orders');
    assert.equal(await demo.getAttribute('#report-tab-questions','aria-selected'),'true');
    await demo.close();
    await page.setViewportSize({width:360,height:800});
    await page.emulateMedia({colorScheme:'dark'});
    await page.click('#rail-open');
    await checkToolbar();
    await page.click('#guide-entry');
    await page.click('[data-action=guide-topic][data-id=workspace]');
    for(let i=0;i<6;i++)await page.click('[data-tour=next]');
    await check('#guide-title','侧栏底部的快捷入口');
    await page.click('[data-tour=next]');
    await page.click('#rail-open');
    await flip('#rail');
    await check('[data-nav=reports] span','Reports');
    await visit('settings');
    await check('#main h1','System settings');
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await flip('#main');
    await check('#main h1','系统设置');
    console.log('PASS report filters, tab synchronization and dark mobile settings');
    const offline=await browser.newContext({offline:true});
    const example=await offline.newPage();
    example.setDefaultTimeout(10000);
    await example.addInitScript(()=>Object.defineProperty(window,'localStorage',{get(){throw Error('blocked');}}));
    await example.goto(preview);
    await example.locator('.report-path .language-switch').click();
    await example.getByText('Review 3 regressions',{exact:true}).click();
    assert.equal(await example.locator('.q-table tbody tr').count(),3);
    assert.deepEqual(errors,[]);
    console.log('PASS offline sample with browser storage disabled');
  }finally{
    await browser?.close();
    child.stdin.end('\n');
  }
}
run().catch(error=>{console.error(error);process.exitCode=1;});
