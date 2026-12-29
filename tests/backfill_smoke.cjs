'use strict';

// An actual browser against an isolated, synthetic, native DolphinScheduler fixture.
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {randomUUID}=require('node:crypto');
const assert=require('node:assert/strict');
const {chromium}=require('playwright');

const fixture=`
import os,sys,tempfile,threading
for name in tuple(os.environ):
    if name.startswith(('DATAFORGE_', 'DAB_')):
        del os.environ[name]
with tempfile.TemporaryDirectory() as folder:
    os.environ['DATAFORGE_DATA_DIR']=folder
    from tests.test_backfill import Backfill
    from dataforge import storage
    from dataforge.web.auth import Accounts
    from dataforge.web.server import Server,Handler
    from dataforge.etl import worker
    from tests.test_etl_parts import Parts
    sharded = sys.argv[1]=='parts'
    case=Parts() if sharded else Backfill()
    try:
        case.setUp()
        if sharded:
            case.refresh()
        else:
            case.marker.touch()
        storage.seed()
        Accounts(storage.DATA,8771).reset('admin',sys.stdin.readline().strip())
        if not sharded:
            worker.reconcile(case.bridge,lambda actor: actor=='admin')
        with Server(('127.0.0.1',0),Handler) as app:
            app.etl=case.bridge
            thread=threading.Thread(target=app.serve_forever,daemon=True)
            thread.start()
            print(app.server_port,flush=True)
            for command in sys.stdin:
                print(sum(m=='POST' for m,_,_ in case.mock.calls),flush=True)
            app.shutdown()
            thread.join()
    finally:
        case.doCleanups()
`;

async function main(mode){
  const child=spawn(process.env.PYTHON||'python',['-X','utf8','-c',fixture,mode],{
    stdio:['pipe','pipe','inherit'],windowsHide:true
  });
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const posts=async()=>{child.stdin.write('count\n');return Number((await lines.next()).value);};
  let browser;
  try{
    const password=randomUUID();
    child.stdin.write(password+'\n');
    const port=Number((await lines.next()).value);
    assert.ok(port>0);
    const base='http://127.0.0.1:'+port;
    browser=await chromium.launch({channel:process.env.DATAFORGE_CHROME_CHANNEL});
    const page=await browser.newPage({viewport:{width:1320,height:860}});
    page.setDefaultTimeout(10000);
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    await page.goto(base);
    await page.fill('#username','admin');
    await page.fill('#password',password);
    await page.click('#login-submit');
    await page.waitForSelector('.overview');
    await page.goto(base+'/#etl');
    if(mode==='parts'){
      await page.waitForSelector('#etl-slice');
      assert.equal(await page.locator('#etl-training').count(),0);
      await page.click('#etl-preview');
      await page.waitForSelector('.etl-sample');
      assert.match(await page.innerText('.etl-sample'),/001/);
      await page.click('#close-dialog');
      await page.click('#etl-slice');
      await page.fill('#modal-form [name=count]','1');
      await page.uncheck('#modal-form [name=column][value="1"]');
      await page.click('#modal-form [type=submit]');
      await page.waitForSelector('#etl-training');
      assert.match(await page.innerText('#etl-detail'),/快照派生/);
      await page.click('#etl-preview');
      await page.waitForSelector('.etl-sample');
      assert.equal(await page.locator('.etl-sample tbody tr').count(),1);
      assert.equal(await page.locator('.etl-sample thead th').count(),2);
      assert.deepEqual(errors,[]);
      assert.equal(await posts(),1);
      console.log('PASS sealed CSV batch, preview, explicit row and column selection without a second remote start');
      return;
    }
    await page.click('#etl-new');
    await page.fill('#etl-date','2026-02-01');
    await page.fill('#etl-last','2026-02-04');
    await page.click('#etl-start');
    const dialog=page.locator('#modal-form');
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/Asia\/Shanghai/);
    assert.match(await dialog.innerText(),/已交付/);
    assert.equal(await posts(),0);
    await page.click('#close-dialog');
    await page.setViewportSize({width:370,height:790});
    await page.emulateMedia({colorScheme:'dark'});
    await page.click('#etl-start');
    await dialog.waitFor();
    assert.equal(await dialog.locator('tbody tr').count(),4);
    // The sticky action bar deliberately extends through both dialog padding gutters.
    assert.ok(await page.locator('#dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.getBoundingClientRect().right<=innerWidth));
    assert.ok(await dialog.locator('[type=submit]').evaluate(el=>el.getBoundingClientRect().right<=innerWidth));
    await dialog.locator('[type=submit]').click();
    await dialog.waitFor({state:'hidden'});
    await page.waitForSelector('#etl-list [data-run]');
    assert.equal(await posts(),2);
    await page.reload();
    await page.click('#etl-new');
    await page.fill('#etl-date','2026-02-01');
    await page.fill('#etl-last','2026-02-04');
    await page.click('#etl-start');
    await dialog.waitFor();
    assert.match(await dialog.innerText(),/没有可补/);
    assert.equal(await posts(),2);
    assert.deepEqual(errors,[]);
    console.log('PASS native daily delivery, explicit gap review, two missing days, reload, dark narrow viewport');
  }finally{
    child.stdin.end();
    if(browser)await browser.close();
  }
}
main('parts').then(()=>main('daily')).catch(e=>{console.error(e);process.exitCode=1;});
