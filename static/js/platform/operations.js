// One in-memory lease per visit. Never cache credentials, terminal buffers or file contents.
function operationsPage(){
  const jobId=route.opsJob;
  const job=state.training.jobs.find(j=>j.id===jobId&&j.status==='failed');
  const back=job?studioLink('jobs/'+job.id,'返回训练任务','right','btn'):'';
  const intro=heading('服务器运维',back);
  if(!state.ops_enabled)return intro+studioSection('运维服务未启用',`<p>请在部署时添加 <code>compose.ops.yaml</code>，指定 SSH 主机、专用账号、密钥目录和工作目录。配置步骤见仓库 <code>docs/operations.md</code>。</p>
    <p>也可使用独立的 <code>compose.ops-demo.yaml</code> 体验隔离环境。当前工作区不会发起 SSH 连接。</p>`);
  return intro+`<div id="ops" class="studio">
    ${job?`<section class="note warn">${esc(job.config.name)} · ${esc(job.message)}<br>请核对下方主机与训练环境。此处不会自动进入训练容器或重试任务。</section>`:''}
    <section class="studio-section" id="ops-gate">
      <h2>连接预设主机</h2>
      <p>使用当前管理员的工作台密码再次验证。SSH 密钥由独立运维服务保管。</p>
      <form id="ops-login" class="ops-row">
        <label class="field" id="ops-choice" hidden>${projectLabel('服务器分组与目标','Server group and target')}<select id="ops-destination"></select></label>
        <label class="field">管理员账号<input readonly autocomplete="username" value="${esc(state.username)}"></label>
        <label class="field">工作台密码<input type="password" required maxlength="128" autocomplete="current-password" id="ops-password"></label>
        <button class="btn primary">验证并连接</button>
      </form>
      <p id="ops-identity" class="helper" translate="no"></p>
      <small>离开页面将关闭连接。10 分钟无操作或连接满 1 小时自动断开，命令不会重放。</small>
    </section>
    <div id="ops-error" role="alert" class="inline-error"></div>
    <div id="ops-live" hidden class="studio">
      <section class="studio-section ops-host"><div><strong id="ops-host"></strong><small id="ops-system"></small></div>
      <button class="btn small" id="ops-off">断开连接</button></section>
      <details id="ops-events"><summary>${projectLabel('本次运维操作记录','Current session events')}</summary>
        <button class="btn small" id="ops-events-refresh">${projectLabel('读取记录','Read events')}</button>
        <div id="ops-event-list" role="status"></div></details>
      <div class="ops-layout">
        <div class="ops-work">
          <nav aria-label="运维工具" class="ops-tabs">${[['health','环境诊断'],['shell','SSH 终端'],['files','文件管理'],['monitor','资源监控']].map(([k,t])=>`<button data-ops-tab="${k}">${t}</button>`).join('')}</nav>
          <section id="ops-health" class="studio-section">
            <div class="ops-bar"><h2>环境检查</h2><button class="btn primary small" id="ops-check">开始检查</button></div>
            <small id="ops-python"></small><div id="ops-results" role="status"></div>
          </section>
          <section id="ops-shell" class="studio-section" hidden>
            <div class="ops-bar"><b id="ops-target"></b><div class="ops-row">
              <button class="btn small" id="ops-open">新建终端</button>
              <button class="btn small" id="ops-split" aria-pressed="false">分屏</button>
              <button class="btn small" id="ops-full">全屏</button>
            </div></div>
            <small>终端使用 SSH 账号的系统权限，操作范围可能超过文件管理目录。选中后用 Ctrl+Shift+C 复制，Ctrl+Shift+V 粘贴。断线后请核对命令状态。</small>
            <div id="ops-term-tabs" class="ops-row"></div><div id="ops-panes"></div>
          </section>
          <section id="ops-files" class="studio-section" hidden>
            <div class="ops-bar"><b id="ops-path"></b><div class="ops-row">
              <button class="btn small" id="ops-up">上一级</button><button class="btn small" id="ops-refresh">刷新</button>
              <button class="btn small" id="ops-mkdir">新建目录</button><button class="btn primary small" id="ops-upload">上传文件</button>
              <input hidden type="file" id="ops-pick">
            </div></div>
            <small>可拖入单个文件，最大 2 MiB。编辑支持 UTF-8 文本，ZIP 解压到同名的 .unpacked 目录。</small>
            <div id="ops-list"></div>
            <div id="ops-editor" hidden><b id="ops-edit-title"></b><textarea spellcheck="false" aria-label="文本内容"></textarea>
              <div class="ops-row"><button class="btn small" id="ops-cancel">取消</button><button class="btn primary small" id="ops-save">保存修改</button></div></div>
          </section>
        </div>
        <aside id="ops-monitor" class="studio-section ops-stats"><h2>实时资源</h2><small id="ops-clock" role="status">正在采样…</small><div id="ops-stats"></div>
        <small>CPU 和内存来自目标可见的 /proc，容器内可能显示宿主机总量。磁盘按工作目录所在卷统计。</small></aside>
      </div>
    </div>
  </div>`;
}

function syncOperations(){
  const root=$('#ops');
  if(!root||root.dispose)return;
  const gate=$('#ops-gate'),live=$('#ops-live'),error=$('#ops-error'),form=$('#ops-login');
  let session='',timer,release,disposed=false;
  const message=e=>{error.textContent=e?.message||'';};
  const current=()=>!disposed&&root.isConnected;
  const choice=$('#ops-choice'),destination=$('#ops-destination'),identity=$('#ops-identity');
  let inventory=[],loading=0;
  async function destinations(){
    const ticket=++loading;
    form.inert=true;
    inventory=[];
    choice.hidden=true;
    destination.replaceChildren();
    identity.textContent='';
    try{
      let {targets}=await api('/api/operations',{action:'targets'});
      const job=route.opsJob;
      if(job&&targets.length){
        const details=await api('/api/diagnosis/detail',{job});
        targets=targets.filter(x=>x.id===details.target&&!x.sftp_only);
        if(!targets.length)throw Error(projectText('此任务未核实管理目标，请先检查计算节点。','No verified target for this job. Check compute nodes first.'));
      }
      if(!current()||ticket!==loading)return;
      inventory=targets;
      choice.hidden=!targets.length;
      destination.required=!!targets.length;
      const groups=[...new Set(targets.map(item=>item.group))];
      destination.innerHTML='<option value="">'+projectText('选择主机','Choose a host')+'</option>'+groups.map(group=>
        `<optgroup label="${esc(group)}">${targets.filter(row=>row.group===group).map(row=>`<option value="${esc(row.id)}">${esc(row.label)} · ${row.sftp_only?'SFTP':'SSH'}</option>`).join('')}</optgroup>`).join('');
      destination.onchange=()=>{
        const item=inventory.find(x=>x.id===destination.value);
        identity.textContent=item?[item.user+'@'+item.host+':'+item.port,item.scope,item.root,item.fingerprint].join(' · '):'';
        form.querySelector('#ops-password').value='';
      };
      destination.onchange();
      form.inert=false;
    }catch(e){if(current()&&ticket===loading)message(e);}
  }
  destinations();
  function disconnect(notify=true){
    const old=session;
    session='';clearTimeout(timer);
    release?.();release=null;
    if(document.fullscreenElement===root.querySelector('#ops-shell'))document.exitFullscreen().catch(()=>{});
    live.hidden=true;gate.hidden=false;
    gate.querySelector('#ops-password').value='';
    if(old&&notify)api('/api/operations',{action:'disconnect',session:old}).catch(()=>{});
    if(current()&&old)destinations();
  }
  function dispose(event){
    if(disposed)return;
    disposed=true;disconnect();
    window.removeEventListener('pagehide',dispose);
    if(!event?.persisted)window.removeEventListener('pageshow',restore);
  }
  function restore(e){if(e.persisted&&disposed&&root.isConnected){window.removeEventListener('pageshow',restore);root.dispose=null;syncOperations();}}
  root.dispose=dispose;
  window.addEventListener('pagehide',dispose);
  window.addEventListener('pageshow',restore);
  $('#ops-off').onclick=()=>{disconnect();message();};
  form.onsubmit=async event=>{
    event.preventDefault();
    if(form.inert||session)return;
    form.inert=true;message();
    const input=$('#ops-password'),button=form.querySelector('button');
    button.textContent='连接中…';
    try{
      const selected=inventory.find(x=>x.id===destination.value);
      const binding=selected?{target:selected.id,revision:selected.revision}:{};
      const pending=api('/api/operations',{action:'connect',password:input.value,...binding});
      input.value='';
      const host=await pending;
      const key=host.session;
      if(!current()){api('/api/operations',{action:'disconnect',session:key}).catch(()=>{});return;}
      session=key;gate.hidden=true;live.hidden=false;
      const valid=()=>current()&&session===key;
      async function call(action,data={}){
        if(!valid())throw Error('连接已关闭');
        try{
          const result=await api('/api/operations',{action,...data,session:key});
          if(!valid())throw Error('连接已关闭');
          return result;
        }catch(e){
          if(valid()&&e.stale){disconnect(false);message(e);}
          throw e;
        }
      }
      const target={host:'主机',sandbox:'隔离演示容器',container:'容器'}[host.scope]+' · '+host.user+'@'+host.host+':'+host.port;
      $('#ops-host').textContent=$('#ops-target').textContent=host.label?host.group+' / '+host.label+' · '+target:target;
      $('#ops-events-refresh').onclick=async()=>{
        try{
          const {items}=await call('events');
          if(valid())$('#ops-event-list').innerHTML=items.map(r=>`<p>${date(r.at*1000)} · ${esc(r.target)} · ${esc(r.action)} · ${r.success?projectLabel('成功','Success'):projectLabel('失败','Failed')}</p>`).join('');
        }catch(e){if(valid())message(e);}
      };
      $('#ops-python').textContent='解释器 '+host.python+' · 只读检查，按需执行';
      $('#ops-results').textContent='检查 Python、依赖、CUDA、PyTorch、Docker 和工作目录。';
      $('#ops-check').onclick=async e=>{
        message();const button=e.currentTarget;button.disabled=true;
        $('#ops-results').textContent='正在检查目标环境…';
        try{
          const {checks}=await call('diagnose');
          $('#ops-results').innerHTML=checks.map(c=>`<div class="ops-check"><strong>${esc(c.label)}</strong>
            <span class="${c.ok?'ops-ok':'ops-warn'}">${c.ok?'正常':'需检查'}</span>
            <div>${esc(c.detail)}${c.advice?`<small>${esc(c.advice)}</small>`:''}</div></div>`).join('');
        }catch(err){if(valid())$('#ops-results').textContent=err.message;}
        finally{if(valid())button.disabled=false;}
      };
      $('#ops-check').disabled=false;
      const warn=e=>{if(valid())message(e);};
      const files=opsFiles(host.root,call,warn,valid);
      const shell=opsTerminals(call,warn,valid);
      release=()=>{
        files.dispose();shell.dispose();
        $('#ops-events-refresh').onclick=null;
        $('#ops-events').open=false;
        $('#ops-event-list').replaceChildren();
        for(const id of ['stats','results','target','host','system','python','clock'])$('#ops-'+id).replaceChildren();
        for(const tab of tabs)tab.onclick=null;
        $('#ops-check').onclick=null;
      };
      const tabs=$$('[data-ops-tab]');
      for(const tab of tabs)tab.onclick=()=>{
        message();
        for(const t of tabs){
          t.setAttribute('aria-pressed',String(t===tab));
          if(t.dataset.opsTab!=='monitor')$('#ops-'+t.dataset.opsTab).hidden=t!==tab;
        }
        root.classList.toggle('ops-expanded',tab.dataset.opsTab==='monitor'||!!host.sftp_only);
        if(tab.dataset.opsTab==='files')files.start();
        if(tab.dataset.opsTab==='shell')shell.fit();
      };
      for(const tab of tabs)tab.hidden=!!host.sftp_only&&tab.dataset.opsTab!=='files';
      $('#ops-monitor').hidden=!!host.sftp_only;
      if(host.sftp_only){
        $('#ops-system').textContent='仅 SFTP 文件管理';
        Array.from(tabs).find(t=>t.dataset.opsTab==='files').click();
        async function heartbeat(){
          try{await call('keepalive');}
          catch(e){warn(e);}
          if(valid())timer=setTimeout(heartbeat,20000);
        }
        timer=setTimeout(heartbeat,20000);
        return;
      }
      tabs[0].click();
      const metrics=opsMetrics();
      async function sample(){
        try{metrics(await call('sample'));}
        catch(e){if(valid()){metrics(null);warn(e);}}
        if(valid())timer=setTimeout(sample,4000);
      }
      sample();
    }catch(e){if(current()){disconnect();message(e);}}
    finally{button.textContent='验证并连接';form.inert=false;}
  };
}

function opsMetrics(){
  const series=new Map();
  const bytes=n=>n<1024?Math.round(n)+' B':n<1048576?(n/1024).toFixed(1)+' KiB':n<1073741824?(n/1048576).toFixed(1)+' MiB':(n/1073741824).toFixed(1)+' GiB';
  let previous;
  $('#ops-system').textContent='';$('#ops-clock').textContent='正在采样…';
  return stats=>{
    $('#ops-clock').textContent=stats?'每 4 秒采样 · '+new Date(stats.time*1000).toLocaleTimeString():'采样失败，数据不可用';
    if(!stats){previous=null;series.clear();$('#ops-stats').replaceChildren();return;}
    $('#ops-system').textContent=stats.system;
    // Counter deltas require a forward clock and counters from the same interval.
    if(previous&&!(stats.time>previous.time)){
      previous=null;
      series.clear();
    }
    const delta=(k,i)=>stats[k][i]-previous[k][i];
    const updated=new Set();
    const total=stats.cpu&&previous?.cpu?delta('cpu',0):0;
    const idle=total>0?delta('cpu',1):null;
    const cpu=total>0&&idle>=0&&idle<=total?100*(1-idle/total):null;
    function chart(label,value,text='',ratio=true){
      if(!Number.isFinite(value)||value<0||(ratio&&value>100)){
        series.delete(label);
        return `<div class="ops-meter">${esc(label)}<small>${previous?'未报告':'等待采样'}</small></div>`;
      }
      updated.add(label);
      const list=series.get(label)||[];
      list.push(value);if(list.length>36)list.shift();series.set(label,list);
      const max=ratio?100:Math.max(1,...list);
      const points=list.map((n,i)=>`${(36-list.length+i)*6},${30-28*Math.min(1,n/max)}`).join(' ');
      return `<div class="ops-meter">${ratio?resourceDial(label,value):''}
        <div class="ops-history"><div class="ops-bar">${esc(label)}${text?`<b>${esc(text)}</b>`:''}</div>
        <svg viewBox="0 0 210 32" preserveAspectRatio="none" aria-hidden="true"><polyline points="${list.length===1?'0,'+(30-28*Math.min(1,value/max))+' ':''}${points}"/></svg></div></div>`;
    }
    const pair=(label,p)=>Number.isFinite(p?.[0])&&Number.isFinite(p[1])&&p[1]>0?
      chart(label,p[0]/p[1]*100,bytes(p[0])+' / '+bytes(p[1])):chart(label,null);
    const net=(label,i)=>{
      const speed=previous?.network&&stats.network?delta('network',i)/(stats.time-previous.time):null;
      return chart(label,speed,bytes(speed)+'/s',false);
    };
    const trainingId=state.training?.worker?.gpu_uuid;
    const gpuCard=g=>{
      const ambiguous=stats.gpus.some(other=>other!==g&&(other.index===g.index||(g.uuid&&other.uuid===g.uuid)));
      if(ambiguous)return '<b>'+esc(g.name)+'</b><small>设备编号或 UUID 重复，无法核对训练设备</small>';
      const match=!trainingId||!g.uuid?'无法核对训练设备':trainingId===g.uuid?'训练容器同一设备':'与训练设备不同';
      const last=previous?.gpus.find(card=>card.index===g.index);
      if(last&&last.uuid!==g.uuid){
        series.delete('GPU '+g.index);
        series.delete('显存 '+g.index);
      }
      return '<b>'+esc(g.name)+'</b><small>'+match+'</small><small>'+esc(g.uuid||'UUID 未报告')+'</small>'+
        chart('GPU '+g.index,g.load)+pair('显存 '+g.index,g.memory);
    };
    $('#ops-stats').innerHTML=chart('CPU',cpu)+pair('内存',stats.memory)+pair('磁盘',stats.disk)+net('接收',0)+net('发送',1)+
      (stats.gpus.length?stats.gpus.map(gpuCard).join(''):'<small>未检测到可用的 NVIDIA 设备</small>');
    for(const label of series.keys())if(!updated.has(label))series.delete(label);
    previous=stats;
  };
}

function opsFiles(base,call,warn,valid){
  const area=$('#ops-files'),list=$('#ops-list'),editor=$('#ops-editor'),input=editor.querySelector('textarea');
  const pick=$('#ops-pick'),up=$('#ops-up');
  let folder='',editing=null,busy=false,loaded=false;
  const full=name=>folder?folder+'/'+name:name;
  const run=async fn=>{
    if(busy||!valid())return;
    busy=true;warn();area.inert=true;
    try{await fn();}catch(e){warn(e);}
    finally{busy=false;if(valid())area.inert=false;}
  };
  function clear(){
    editing=null;editor.hidden=true;input.value='';list.hidden=false;$('#ops-edit-title').textContent='';
  }
  function discard(){
    if(editing&&input.value!==editing.initial&&!uiConfirm('放弃未保存的修改？'))return false;
    clear();return true;
  }
  async function show(path=folder){
    if(!discard())return;
    const {entries}=await call('list',{path});
    folder=path;loaded=true;
    $('#ops-path').textContent=base+'/'+path;
    up.disabled=!path;
    list.innerHTML=entries.map((f,i)=>`<div class="ops-item">
      <button class="text-btn" data-file="${i}" data-op-file="open">${icon(f.directory?'data':'text')}${esc(f.name)}</button>
      <small>${f.directory?'目录':fmt(f.size)+' B'} · ${date(f.modified*1000)}</small>
      <div class="ops-row">${f.directory?'':`<button class="text-btn" data-file="${i}" data-op-file="download">下载</button>`}
      ${!f.directory&&/\.zip$/i.test(f.name)?`<button class="text-btn" data-file="${i}" data-op-file="extract">解压</button>`:''}
      <button class="text-btn" data-file="${i}" data-op-file="rename">重命名</button>
      <button class="text-btn studio-danger" data-file="${i}" data-op-file="delete">删除</button></div></div>`).join('')||'<p>此目录为空</p>';
    list.onclick=e=>{
      const b=e.target.closest('[data-file]');if(!b)return;
      const f=entries[Number(b.dataset.file)],path=full(f.name),op=b.dataset.opFile;
      run(async()=>{
        if(op==='open'&&f.directory)return show(path);
        if(op==='download'||op==='open'){
          const data=await call('read',{path});
          const bytes=Uint8Array.from(atob(data.content),c=>c.charCodeAt(0));
          if(op==='download')return downloadLocalFile(f.name,new Blob([bytes],{type:'application/octet-stream'}));
          let value;
          try{
            if(bytes.includes(0))throw Error();
            value=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);
          }catch{throw Error('仅支持编辑 UTF-8 文本，请下载后查看。');}
          input.value=value;
          editing={path,version:data.version,initial:input.value,crlf:value.includes('\r\n')};
          $('#ops-edit-title').textContent=f.name;
          list.hidden=true;editor.hidden=false;
          requestAnimationFrame(()=>input.focus());
          return;
        }
        if(op==='rename'){
          const name=prompt(uiText('新名称'),f.name);
          if(!name||name===f.name)return;
          await call(op,{path,name});
        }else if(op==='delete'){
          if(!uiConfirm('确认永久删除 '+base+'/'+path+' ？'))return;
          await call(op,{path,confirm:path});
        }else await call('extract',{path});
        await show();
      });
    };
  }
  function upload(file){
    if(!file)return;
    run(async()=>{
      if(file.size>2*1024*1024)throw Error('上传文件不能超过 2 MiB');
      if(!discard())return;
      const path=full(file.name);
      await call('write',{path,content:await readFileBase64(file)});
      await show();
    });
  }
  area.inert=false;clear();list.replaceChildren();$('#ops-path').textContent=base;
  $('#ops-refresh').onclick=()=>run(()=>show());
  up.onclick=()=>run(()=>show(folder.split('/').slice(0,-1).join('/')));
  $('#ops-mkdir').onclick=()=>run(async()=>{
    if(!discard())return;
    const name=prompt(uiText('新目录名称'));
    if(!name)return;
    if(name.includes('/'))throw Error('请输入单个目录名称');
    await call('mkdir',{path:full(name)});await show();
  });
  $('#ops-upload').onclick=()=>pick.click();
  pick.onchange=()=>{upload(pick.files[0]);pick.value='';};
  area.ondragover=e=>{e.preventDefault();};
  area.ondrop=e=>{e.preventDefault();if(e.dataTransfer.files.length===1)upload(e.dataTransfer.files[0]);else warn(Error('请每次拖入一个文件'));};
  $('#ops-cancel').onclick=discard;
  $('#ops-save').onclick=()=>run(async()=>{
    if(!editing||!uiConfirm('确认覆盖 '+base+'/'+editing.path+' ？'))return;
    const blob=new Blob([editing.crlf?input.value.replaceAll('\n','\r\n'):input.value]);
    if(blob.size>2*1024*1024)throw Error('文本超过 2 MiB');
    const {path,version}=editing;
    await call('write',{path,version,confirm:path,content:await readFileBase64(blob)});
    clear();await show();
  });
  return {start(){if(!loaded)run(()=>show());},dispose(){
    clear();list.replaceChildren();list.onclick=null;pick.value='';$('#ops-path').textContent='';
    area.ondrop=area.ondragover=pick.onchange=up.onclick=null;
    for(const id of ['refresh','mkdir','upload','cancel','save'])$('#ops-'+id).onclick=null;
  }};
}

function opsTerminals(call,warn,valid){
  const area=$('#ops-shell'),tabs=$('#ops-term-tabs'),panes=$('#ops-panes'),open=$('#ops-open'),split=$('#ops-split'),full=$('#ops-full');
  const items=[];
  let selected,serial=0,dual=false,creating=false;
  function fit(){
    for(const item of items){
      if(!item.frame.hidden&&item.frame.clientWidth>80)item.fit?.fit();
    }
  }
  function paintTabs(){
    open.disabled=creating||items.length>=4;
    split.disabled=items.length<2;
    split.setAttribute('aria-pressed',String(dual));
    tabs.innerHTML=items.map((item,i)=>`<span><button class="text-btn" data-console="${i}" aria-pressed="${selected===item}">终端 ${item.id}${item.done?' · 已结束':''}</button><button class="text-btn" data-end="${i}" aria-label="关闭终端 ${item.id}">×</button></span>`).join('')||'<small>点击新建终端，打开交互式 SSH 会话。</small>';
    const second=items.find(item=>item!==selected);
    for(const item of items){
      item.frame.hidden=item!==selected&&!(dual&&item===second);
      item.frame.classList.toggle('ops-selected',item===selected);
    }
    requestAnimationFrame(fit);
  }
  function stop(item){
    clearTimeout(item.timer);item.done=true;
    item.observer?.disconnect();
    item.term?.dispose();item.frame.remove();
    if(item.key&&valid())call('close',{terminal:item.key}).catch(()=>{});
    items.splice(items.indexOf(item),1);
    if(selected===item)selected=items.at(-1);
    if(items.length<2)dual=false;
    paintTabs();
  }
  tabs.onclick=e=>{
    const b=e.target;
    if(b.dataset.end!=null)stop(items[Number(b.dataset.end)]);
    if(b.dataset.console!=null){selected=items[Number(b.dataset.console)];paintTabs();selected.term?.focus();}
  };
  split.onclick=()=>{dual=!dual;paintTabs();};
  full.onclick=async()=>{
    try{if(document.fullscreenElement)await document.exitFullscreen();else await area.requestFullscreen();}
    catch{warn(Error('浏览器不支持全屏')); }
  };
  const onFull=()=>{full.textContent=document.fullscreenElement?'退出全屏':'全屏';fit();};
  document.addEventListener('fullscreenchange',onFull);
  open.onclick=async()=>{
    if(creating||items.length>=4)return;
    creating=true;warn();
    const frame=document.createElement('iframe');
    const item={frame,id:++serial};
    frame.title='终端 '+item.id;frame.src='/ops/terminal.html';
    const alive=()=>valid()&&!item.done;
    selected=item;items.push(item);
    try{
      await new Promise((resolve,reject)=>{
        frame.onload=resolve;frame.onerror=()=>reject(Error('加载终端失败'));panes.append(frame);paintTabs();
      });
      if(!alive())return;
      const w=frame.contentWindow;
      const term=item.term=new w.Terminal({fontSize:14,scrollback:1500,cursorBlink:true,theme:{background:'#101827',foreground:'#e4efff',cursor:'#65c8ff'}});
      item.fit=new w.FitAddon.FitAddon();term.loadAddon(item.fit);
      term.open(frame.contentDocument.body);fit();
      term.attachCustomKeyEventHandler(event=>{
        if(!event.ctrlKey||!event.shiftKey||event.altKey||!['KeyC','KeyV'].includes(event.code))return true;
        if(event.type==='keydown'&&!event.repeat){
          event.preventDefault();
          const clipboard=w.navigator.clipboard;
          if(!clipboard){warn(Error('当前浏览器无法访问剪贴板'));return false;}
          if(event.code==='KeyC'){
            const text=term.getSelection();
            if(text)clipboard.writeText(text).catch(()=>warn(Error('复制失败，请检查剪贴板权限')));
          }else clipboard.readText().then(text=>{
            if(alive()&&frame.contentDocument.hasFocus())term.paste(text);
          }).catch(()=>warn(Error('粘贴失败，请用浏览器粘贴或检查剪贴板权限')));
        }
        return false;
      });
      const size=()=>({cols:Math.min(600,term.cols),rows:Math.min(240,term.rows)});
      const result=await call('open',size());
      if(!alive()){if(valid())await call('close',result);return;}
      item.key=result.terminal;
      let seq=0,queue=[],resize=false,running=false;
      async function exchange(){
        if(!alive()||running)return;
        running=true;
        clearTimeout(item.timer);
        const data={terminal:item.key,n:seq++};
        if(resize){Object.assign(data,size());resize=false;}
        if(queue.length)data.input=btoa(String.fromCharCode(...queue.splice(0,16384)));
        try{
          const reply=await call('exchange',data);
          if(!alive())return;
          if(reply.output)term.write(Uint8Array.from(atob(reply.output),c=>c.charCodeAt(0)));
          if(reply.ended){item.done=true;term.writeln('\r\n[连接已结束]');paintTabs();return;}
          item.timer=setTimeout(exchange,queue.length?0:reply.output?25:frame.hidden?500:150);
        }catch(e){
          if(alive()){
            item.done=true;warn(e);queue=[];
            term.writeln('\r\n[连接中断，未重发输入]');paintTabs();
            call('close',{terminal:item.key}).catch(()=>{});
          }
        }finally{running=false;}
      }
      term.onData(text=>{
        if(!alive())return;
        const bytes=new TextEncoder().encode(text);
        if(queue.length+bytes.length>65536){warn(Error('输入太长，请分段粘贴'));return;}
        for(const byte of bytes)queue.push(byte);
        exchange();
      });
      term.onResize(()=>{resize=true;exchange();});
      item.observer=new ResizeObserver(fit);item.observer.observe(frame);
      term.focus();exchange();
    }catch(e){
      if(alive()){stop(item);warn(e);}
    }finally{creating=false;if(valid())paintTabs();}
  };
  paintTabs();
  return {fit,dispose(){document.removeEventListener('fullscreenchange',onFull);for(const item of [...items])stop(item);tabs.onclick=split.onclick=open.onclick=full.onclick=null;}};
}
