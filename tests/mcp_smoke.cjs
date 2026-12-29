'use strict';

// Uses the official MCP client, a single local draft and no model or provider credentials.
const {Client}=require('@modelcontextprotocol/sdk/client/index.js');
const {StreamableHTTPClientTransport}=require('@modelcontextprotocol/sdk/client/streamableHttp.js');
const {spawn}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const {createInterface}=require('node:readline');
const assert=require('node:assert/strict');

async function harness(origin,token,lab=false){
  // Use the official DSH plugin in a real Cordis context, including its native tool dispatcher.
  const ds=name=>require('@deepseek-ai/'+name);
  const {Context}=ds('cordis');
  class Memory extends ds('dsh-session-data').SessionDataService {}
  const ctx=new Context();
  const config={serverName:'dataforge',transport:'streamable-http',url:origin+(lab?'/mcp/lab':'/mcp/scenario'),
    headers:{Authorization:'Bearer '+token},toolCallTimeoutMs:5000,failOnStartupError:true};
  async function call(tool,args={}){
    const calls=[{id:randomUUID(),type:'tool-call',name:'mcp__dataforge__'+tool,arguments:JSON.stringify(args)}];
    const {results}=await ctx.tools.execute({calls,signal:AbortSignal.timeout(8000)});
    const result=results[0].result;
    assert.equal(result.isError,false,String(result.content[0]?.text).slice(0,100));
    return JSON.parse(result.content[0].text);
  }
  try{
    for(const plugin of [Memory,ds('dsh-session-projection').default,ds('dsh-system-prompt').default,
      ds('dsh-tools').default,ds('dsh-tool-registry-native')])await ctx.plugin(plugin,{});
    const client=await ctx.plugin(ds('dsh-mcp-client'),config);
    const names=ctx.tools.getAll().map(t=>t.name);
    if(lab){
      assert.ok(names.includes('mcp__dataforge__request_experiment')&&!names.includes('mcp__dataforge__list_experiments'));
      assert.equal((await call('lab_catalog')).models.length,2);
      const doc=await call('create_draft',{title:'DSH 试验草稿',kind:'text',brief:'识别退款和物流'});
      const result=await call('write_questions',{draft_id:doc.draft_id,version:1,mode:'replace',
        tasks:[{question:'催快递。选择物流或退款。',validator:'exact',expected:'物流'}]});
      assert.equal(result.task_count,1);
    }else{
      assert.deepEqual(names.sort(),['mcp__dataforge__get_scenario','mcp__dataforge__propose_questions']);
      assert.equal((await call('get_scenario')).request.quantity,1);
      const result=await call('propose_questions',{
        tasks:[{question:'申请退款。分类为开票或退款。',validator:'exact',expected:'退款'}]});
      assert.equal(result.saved,1);
    }
    await client.dispose();
    assert.equal(ctx.tools.getAll().length,0);
  }finally{
    await ctx.fiber.dispose();
  }
}

async function labTools(origin,web){
  const grant=await web('agents/connections',{label:'SDK 互操作验证',scopes:['datasets','experiments'],minutes:15});
  const headers={Authorization:'Bearer '+grant.token};
  const client=new Client({name:'lab-sdk-test',version:'1.0.0'});
  const transport=new StreamableHTTPClientTransport(new URL(origin+'/mcp/lab'),{requestInit:{headers}});
  async function call(name,args={}){
    const result=await client.callTool({name,arguments:args});
    assert.equal(result.isError,false,name+' '+result.content[0].text.slice(0,120));
    assert.deepEqual(result.structuredContent,JSON.parse(result.content[0].text));
    assert.ok(!JSON.stringify(result).includes('local-fixture'));
    return result.structuredContent;
  }
  try{
    await client.connect(transport);
    const tools=(await client.listTools()).tools;
    const spec=await (await fetch(origin+'/api/v1/openapi.json',{headers})).json();
    assert.equal(spec.openapi,'3.1.0');
    assert.deepEqual(tools.map(t=>t.name),Object.values(spec.paths).map(p=>p.post.operationId));
    assert.ok(!tools.some(t=>t.name==='list_experiments'));
    if(process.env.DATAFORGE_TEST_DSH)await harness(origin,grant.token,true);
    const info=await call('lab_catalog');
    assert.deepEqual(info.models.map(m=>m.model_id).sort(),['default','second']);
    assert.ok(!JSON.stringify(info).includes('base_url'));
    const created=await call('create_draft',{kind:'text',title:'SDK 工单分流',brief:'退款或换货'});
    const draft=await call('write_questions',{draft_id:created.draft_id,version:1,mode:'replace',
      tasks:[{question:'申请退款，选退款或换货。',expected:'退款'},{question:'优先换货，选退款或换货。',expected:'换货'}]});
    const publish=await call('request_publish',{draft_id:draft.draft_id,version:draft.version});
    assert.equal(publish.status,'pending');
    const approve=action_id=>web('agents/decide',{action_id,approve:true});
    await approve(publish.action_id);
    const ready=await call('get_action',{action_id:publish.action_id});
    const plan=await call('request_experiment',{name:'SDK 复核',dataset_id:ready.result.dataset_id,
      model_ids:['default','second'],max_batch_calls:4});
    assert.equal(plan.preview.trials,4);
    assert.equal(plan.status,'pending');
    assert.equal((await web('state')).experiments.length,0);
    const confirmed=await approve(plan.action_id);
    const experiment_id=confirmed.result.experiment_ids[0];
    for(let i=0;i<60;++i){
      if((await call('experiment_status',{experiment_id})).status==='completed')break;
      await new Promise(resolve=>setTimeout(resolve,150));
    }
    const result=await call('compare_models',{experiment_id});
    assert.equal(result.status,'completed');
    assert.deepEqual(result.models.map(m=>m.pass1),[1,0.5]);
    assert.equal(result.pairs[0].delta,-0.5);
    const query={experiment_id,model_id:'second'};
    const loss=await call('question_outcomes',{...query,focus:'loss'});
    assert.equal(loss.total,1);
    assert.equal(loss.questions[0].task_id,'case-02');
    assert.equal(loss.questions[0].delta,-1);
    assert.equal(loss.questions[0].paired,1);
    assert.doesNotMatch(JSON.stringify(loss),/退款|换货|private|expected|raw|api_key|trace|base_url/);
    const first=await call('question_outcomes',{...query,limit:1});
    const second=await call('question_outcomes',{...query,limit:1,offset:1});
    assert.equal(first.total,2);
    assert.notEqual(first.questions[0].task_id,second.questions[0].task_id);
    assert.deepEqual(second.questions,loss.questions);
    const swapped=await call('question_outcomes',{experiment_id,model_id:'default',baseline_id:'second'});
    assert.equal(swapped.questions[1].delta,1);
    assert.equal((await call('question_outcomes',{...query,focus:'errors'})).total,0);
    await web('agents/revoke',{grant_id:grant.grant_id});
    await assert.rejects(client.listTools());
    console.log('PASS MCP to lab tools, OpenAPI parity, reviewed publication, approved A/B run and comparison');
  } finally {await client.close();}
}

async function run(){
  const child=spawn(process.env.PYTHON||'python',['-m','tests.browser_fixture'],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const output=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const client=new Client({name:'local-test',version:'1.0.0'});
  try {
    const {port,code}=JSON.parse((await output.next()).value);
    const origin='http://127.0.0.1:'+port;
    let cookie='';
    async function web(path,body) {
      const response=await fetch(origin+'/api/'+path,{method:body?'POST':'GET',
        headers:{'Content-Type':'application/json','X-DAB-Client':'web',Cookie:cookie},body:body?JSON.stringify(body):undefined});
      assert.ok(response.ok,path+' '+response.status);
      if(!cookie)cookie=response.headers.get('Set-Cookie').split(';')[0];
      return response.json();
    }
    await web('auth/setup',{username:'local-tester',password:randomUUID(),code});
    const doc=await web('scenarios/create',{kind:'text',title:'工单',brief:'识别工单分类',quantity:1});
    const {token}=await web('scenarios/link',{id:doc.id,version:doc.version});
    const transport=new StreamableHTTPClientTransport(new URL(origin+'/mcp/scenario'),{
      requestInit:{headers:{Authorization:'Bearer '+token}}
    });
    await client.connect(transport);
    const {tools}=await client.listTools();
    assert.deepEqual(tools.map(t=>t.name),['get_scenario','propose_questions']);
    const data=await client.callTool({name:'get_scenario',arguments:{}});
    assert.equal(JSON.parse(data.content[0].text).request.brief,'识别工单分类');
    assert.ok(!JSON.stringify(data).includes('local-fixture'));
    const task={question:'需要发票。分类为开票或退款。',expected:'开票',validator:'exact'};
    const saved=await client.callTool({name:'propose_questions',arguments:{tasks:[task]}});
    assert.equal(saved.isError,false);
    assert.equal(JSON.parse(saved.content[0].text).saved,1);
    const after=await web('scenarios/'+doc.id);
    assert.equal(after.tasks[0].expected,task.expected);
    assert.equal(after.published,undefined);
    assert.equal(after.version,doc.version+1);
    await assert.rejects(client.listTools());
    if(process.env.DATAFORGE_TEST_DSH){
      const grant=await web('scenarios/link',{id:after.id,version:after.version});
      await harness(origin,grant.token);
      const saved=await web('scenarios/'+after.id);
      assert.equal(saved.tasks[0].expected,'退款');
      assert.equal(saved.published,undefined);
      console.log('PASS DeepSeek Harness MCP client, registration, round trip and disposal');
    }
    await labTools(origin,web);
    console.log('PASS MCP initialize, list, get, propose, draft isolation and grant revocation');
  }finally{
    await client.close();
    child.stdin.end('\n');
    const end=await output.next();
    if(end.value)assert.equal(JSON.parse(end.value).requests,4);
  }
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});
