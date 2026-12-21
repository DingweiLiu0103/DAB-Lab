'use strict';

const assert=require('node:assert/strict');

module.exports=async function checkLive({page,shot,click,has,mobile}){
  const input=page.locator('#assistant-message');
  const last=page.locator('.assistant-turn').last();
  const newChat=async()=>{
    await click('[data-action=assistant-reset]');
    await page.locator('.assistant-intro').waitFor();
  };
  const finished=()=>page.waitForFunction(()=>assistantState.data.turns.length&&!assistantState.data.busy);
  const send=async prompt=>{
    await input.fill(prompt);
    await input.press('Enter');
  };

  // Intercept events in this isolated tab only. Never record or print the message bodies.
  await page.evaluate(()=>{
    window.streamChecks={frames:0,patches:0,private:false};
    window.EventSource=class extends EventSource{
      constructor(...args){
        super(...args);
        this.addEventListener('message',e=>{
          streamChecks.frames++;
          if(JSON.parse(e.data).patch?.append)streamChecks.patches++;
          if(/private-thinking|fixture-hidden-reasoning|local-fixture/.test(e.data))streamChecks.private=true;
        });
      }
    };
  });
  await newChat();
  await page.waitForFunction(()=>!!assistantView?.triggers);
  await input.fill('/');
  await has('#assistant-menu','指令');
  await input.press('ArrowDown');
  await input.press('Enter');
  assert.match(await input.inputValue(),/门店/);
  await input.fill('@Reader');
  await has('#assistant-menu','Reader B');
  await has('#assistant-menu [aria-selected=true]','Reader A');
  await input.press('ArrowDown');
  await has('#assistant-menu [aria-selected=true]','Reader B');
  await input.press('Tab');
  await has('#assistant-references','Reader B');
  assert.equal(await input.inputValue(),'');
  await click('#assistant-mention');
  await has('#assistant-menu','题集');
  await page.locator('#toast.show').waitFor({state:'hidden'});
  await shot('assistant-mentions');
  await input.press('Escape');
  await page.locator('#assistant-menu').waitFor({state:'hidden'});
  assert.equal(await input.inputValue(),'');
  assert.ok(await page.locator('#assistant-send').isDisabled());
  await input.fill('请查看以下数据');
  await click('#assistant-mention');
  await has('#assistant-menu','题集');
  await input.press('Escape');
  assert.equal(await input.inputValue(),'请查看以下数据');
  await click('#assistant-mention');
  await click('#assistant-menu [role=option]');
  assert.equal(await input.inputValue(),'请查看以下数据');
  assert.equal(await page.locator('#assistant-references .assistant-reference').count(),2);
  await click('[data-action=assistant-unref]');
  await click('[data-action=assistant-unref]');
  await input.fill('中文输入');
  await input.dispatchEvent('compositionstart',{data:'测'});
  await input.press('Enter');
  await input.dispatchEvent('compositionend',{data:'试'});
  await input.press('Enter');
  await input.press('Shift+Enter');
  assert.equal(await page.locator('.assistant-turn').count(),0);
  assert.match(await input.inputValue(),/\n/);

  await send('请展示对比表，说明差异，并给出按类别汇总的 SQL。');
  await has('.assistant-text h2','工单分流对比');
  assert.ok(await page.evaluate(()=>assistantState.data.busy));
  await page.evaluate(()=>{window.savedHeading=document.querySelector('.assistant-text h2');});
  await has('.assistant-text table','Reader B');
  assert.ok(await page.evaluate(()=>savedHeading===document.querySelector('.assistant-text h2')));
  await finished();
  await has('.assistant-text code .hljs-keyword','SELECT');
  assert.equal(await last.locator('tbody tr').count(),2);
  assert.equal(await last.locator('strong').last().textContent(),'Reader A');
  const checks=await page.evaluate(()=>streamChecks);
  assert.ok(checks.frames>=3&&checks.patches>0&&!checks.private,JSON.stringify(checks));
  await page.setViewportSize({width:1360,height:1060});
  await page.locator('#assistant-feed').evaluate(feed=>feed.scrollTop=0);
  await page.locator('#assistant-jump').waitFor({state:'hidden'});
  await shot('assistant-live');
  await mobile('assistant-live');
  // Exercise DSH's clipboard handler without changing the operator's clipboard.
  await page.evaluate(()=>{
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:{
      async writeText(text){window.copied=text;},async readText(){return window.copied;}
    }});
  });
  await click('[aria-label="复制代码"]');
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),'SELECT category, COUNT(*) AS total\nFROM records\nGROUP BY category;');
  await click('[aria-label="复制回复原文"]');
  assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/## 工单分流对比/);
  await click('.dsh-banner button[aria-pressed]');
  assert.ok(await page.locator('pre.dsh-wrap').count());

  await last.locator('blockquote').evaluate(el=>{
    const selection=document.getSelection();
    selection.removeAllRanges();
    const range=document.createRange();
    range.selectNodeContents(el);
    selection.addRange(range);
  });
  await click('#assistant-quote');
  assert.match(await input.inputValue(),/^> .*1 道题/);
  await input.fill('');
  await click('[data-action=assistant-reuse]');
  assert.match(await input.inputValue(),/^请展示对比表/);
  assert.equal(await page.locator('.assistant-turn').count(),1);
  console.log('PASS incremental DSH Web rendering, private fields, CJK IME, tables, SQL, selection, clipboard, edit');

  await send('安全渲染测试');
  await has('.assistant-text','检查完成');
  await finished();
  assert.equal(await last.locator('.assistant-text img,.assistant-text [data-action],.assistant-text script').count(),0);
  assert.equal(await last.locator('.assistant-text a').count(),1);
  assert.equal(await last.locator('.assistant-text a').getAttribute('rel'),'noopener noreferrer');
  assert.ok(await last.locator('math').count());
  await shot('assistant-safety');

  await send('演示滚动');
  await has('.assistant-text','第 16 组');
  await page.locator('#assistant-feed').evaluate(el=>{el.scrollTop=0;});
  await page.locator('#assistant-jump').waitFor();
  await has('.assistant-text','第 22 组');
  assert.ok(await page.locator('#assistant-feed').evaluate(el=>el.scrollTop<15));
  await click('#assistant-jump');
  await page.waitForFunction(()=>{
    const el=document.querySelector('#assistant-feed');
    return el.scrollHeight-el.clientHeight-el.scrollTop<45;
  });
  await click('[data-nav=models]');
  await page.locator('.model-records').waitFor({state:'visible'});
  assert.ok(await page.evaluate(()=>!assistantStream&&!assistantView));
  await click('[data-nav=assistant]');
  await has('.assistant-text','第 56 组');
  await finished();
  assert.equal(await page.locator('.assistant-turn').count(),3);
  assert.equal(await last.locator('.assistant-text p').count(),56);
  assert.equal(await page.evaluate(()=>streamChecks.private),false);
  assert.ok(!await page.evaluate(()=>JSON.stringify(assistantState.data).includes('private-thinking')));
  await send('停止测试');
  await has('.assistant-text','这是保留的部分回复');
  await input.press('Escape');
  await has('.assistant-reply','本轮已停止');
  assert.ok(!(await last.textContent()).includes('完整响应'));
  await send('断流测试');
  await has('.assistant-error','流式回复意外中断');
  await page.locator('#assistant-stream').uncheck();
  await input.fill('@Retail');
  await has('#assistant-menu','Retail');
  await input.press('Enter');
  await has('#assistant-references','Retail');
  await send('兼容测试');
  await has('.assistant-text','完整响应');
  await finished();
  assert.equal(await page.locator('.assistant-turn').count(),6);
  assert.equal(await page.evaluate(()=>assistantState.data.turns.at(-1).stream),false);
  assert.equal(await page.evaluate(()=>assistantState.data.turns.at(-1).references[0].id),'demo-retail');
  await page.locator('#assistant-references').waitFor({state:'hidden'});
  await has('.assistant-self .assistant-reference','Retail');
  console.log('PASS inert markup, math, scroll pause and resume, route cleanup, stop, interruption, JSON fallback');

  await newChat();
  await page.locator('#assistant-stream').check();
  await send('断线重连');
  await has('.assistant-text','检查序号 5。');
  await page.evaluate(()=>{
    window.dropped=assistantStream;
    dropped.close();
    dropped.dispatchEvent(new Event('error'));
  });
  await page.waitForFunction(()=>assistantStream&&assistantStream!==dropped&&assistantStream.turn===dropped.turn);
  await has('.assistant-text','检查序号 140。');
  await finished();
  assert.equal(await last.locator('.assistant-text p').count(),140);
  await send('拒绝流式参数');
  await has('.assistant-error','关闭「流式回复」后手动重试');
  assert.equal(await page.evaluate(()=>assistantState.data.turns.at(-1).usage.calls),1);
  assert.equal(await page.locator('.assistant-turn').count(),2);
  console.log('PASS browser stream reconnect and rejected provider request without resubmission');

  await newChat();
  await page.locator('.assistant-compose').evaluate(el=>{
    const transfer=new DataTransfer();
    transfer.items.add(new File(['id,price\n1,100'],'local.csv',{type:'text/csv'}));
    el.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer}));
  });
  await page.locator('#assistant-file').waitFor();
  assert.equal(await page.locator('#assistant-file').evaluate(el=>el.files[0].name),'local.csv');
  await click('#close-dialog');
  assert.equal(await page.locator('.assistant-turn').count(),0);
  console.log('PASS drag to local preview without model submission');

  // Keep text and the existing approval controls usable if the optional module cannot load.
  await page.route('**/dsh-chat.js',route=>route.abort());
  await page.addInitScript(()=>{window.EventSource=undefined;});
  await page.reload();
  await page.locator('#assistant-feed[data-plain]').waitFor();
  await page.locator('#assistant-send[data-mode=send]').waitFor();
  await send('安全渲染测试');
  await has('.assistant-output','检查完成');
  await finished();
  assert.equal(await page.locator('.assistant-output :is(button,a,img)').count(),0);
  await page.unroute('**/dsh-chat.js');
  await page.reload();
  await has('.assistant-text h3','输入检查');
  assert.equal(await page.locator('.assistant-turn').count(),1);
  console.log('PASS plain-text and polling fallback, then rehydrate the completed reply');
};
