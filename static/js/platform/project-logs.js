function bindNodeLogs(root,t,pid,inventory,active){
  const host=root.querySelector('#project-logs');
  const nodes=inventory.nodes.filter(n=>n.worker&&['unbound','verified'].includes(n.management));
  if(!nodes.length){
    host.innerHTML=t('暂无已核实训练进程。请检查计算节点和管理目标。','No verified training worker. Check node and management identity.');
    return;
  }
  host.innerHTML=`<p class="helper">${t('只显示当前训练进程签名的状态与数值指标。最多保留最近 300 条。','Signed training status and numeric metrics only. Shows the latest 300 entries.')}</p>
    <form id="log-filter" autocomplete="off">
      <div class="project-line">
        <label>${t('主机和节点','Host and node')}<select name="node">${nodes.map(n=>`<option value="${n.id}">${esc(n.target||n.name)} · ${n.id.slice(0,12)}</option>`).join('')}</select></label>
        <label>${t('容器实例','Container instance')}<input name="instance" maxlength="128"></label>
        <label>${t('训练任务编号','Training job ID')}<input name="job" maxlength="128"></label>
      </div><div class="project-line">
        <label>${t('起始时间','From')}<input name="start" type="datetime-local"></label>
        <label>${t('截止时间','Until')}<input name="end" type="datetime-local"></label>
        <label>${t('关键词','Keyword')}<input name="keyword" maxlength="128"></label>
        <button class="btn" type="submit">${t('重新筛选','Apply filters')}</button>
      </div>
    </form>
    <div class="project-row"><button class="btn small" id="log-pause"></button>
      <button class="btn small" id="log-export" disabled>${t('导出脱敏 JSONL','Export sanitized JSONL')}</button>
      <span role="status" id="log-status"></span></div>
    <div id="log-lines" translate="no"></div>`;
  const form=host.querySelector('form'),pause=$('#log-pause'),save=$('#log-export'),status=$('#log-status'),lines=$('#log-lines');
  let timer,revision=0,paused=false,cursor='',gap=false,filters={},entries=[];
  const valid=n=>host.isConnected&&active()&&revision===n;
  function render(){
    save.disabled=!entries.length;
    pause.innerHTML=paused?t('继续追踪','Resume'):t('暂停','Pause');
    lines.innerHTML=entries.map(r=>`<p data-event="${esc(r.event)}">${esc(new Date(r.at*1000).toLocaleString(uiLocale()))} · ${esc(r.host)} / ${esc(r.instance)} · ${esc(r.job)} · <strong>${esc(r.event)}</strong> ${esc(JSON.stringify(r.metrics))}</p>`).join('');
    status.innerHTML=(paused?t('已暂停','Paused'):t('正在追踪','Following'))+' · '+entries.length+
      (gap?' · '+t('日志轮转，部分旧记录已不可用。','Rotation removed some older entries.'):'');
  }
  async function poll(n){
    if(!valid(n)||paused)return;
    try{
      const result=await api('/api/projects/logs',{...filters,project_id:pid,cursor});
      if(!valid(n))return;
      gap||=result.gap;
      cursor=result.cursor;
      const byId=new Map(entries.map(r=>[r.id,r]));
      for(const row of result.items)byId.set(row.id,row);
      entries=[...byId.values()].slice(-300);
      render();
      timer=setTimeout(()=>poll(n),result.more?150:3000);
    }catch(e){
      if(!valid(n))return;
      if(e.unknown){
        status.innerHTML=t('连接中断，稍后从上次位置续读。','Disconnected. Will resume from the last cursor.');
        timer=setTimeout(()=>poll(n),4000);
      }else{
        entries=[];paused=true;render();status.textContent=e.message;
      }
    }
  }
  form.onsubmit=e=>{
    e.preventDefault();
    filters=Object.fromEntries(new FormData(form));
    for(const k of ['start','end']){
      if(filters[k])filters[k]=new Date(filters[k]).getTime()/1000;
      else delete filters[k];
    }
    clearTimeout(timer);
    cursor='';entries=[];gap=paused=false;render();poll(++revision);
  };
  pause.onclick=()=>{
    paused=!paused;clearTimeout(timer);revision++;render();
    if(!paused)poll(revision);
  };
  save.onclick=async()=>{
    const n=revision,copy=entries.slice();
    save.disabled=true;
    try{
      await api('/api/projects/logs',{...filters,project_id:pid,cursor});
      if(valid(n))downloadLocalFile('training-events.jsonl',new Blob(copy.map(r=>JSON.stringify(r)+'\n'),{type:'application/x-ndjson'}));
    }catch(e){if(valid(n)){entries=[];render();status.textContent=e.message;}}
    finally{if(valid(n))save.disabled=!entries.length;}
  };
  form.requestSubmit();
}
