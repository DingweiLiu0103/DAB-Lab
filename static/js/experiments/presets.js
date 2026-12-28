// Show the exact target before changing a selection. Never silently drop unready datasets.
function scopePicker(){
  if(!state.official_dab?.presets?.length)return '';
  return `<div id="bank-scope" hidden>
    <select id="scope-preset" aria-label="选择固定题集">
      <option value="">题集预设</option>
      ${state.official_dab.presets.map(p=>`<option value="${esc(p.key)}">${esc(p.name)} · ${p.questions} 题</option>`).join('')}
    </select>
    <span id="scope-note" role="status">榜单题集 54 题 · 仓库全题集 104 题</span>
    <button type="button" class="btn small" id="scope-use" hidden>选用</button>
    <button type="button" class="text-btn" id="scope-manage" data-action="manage-bank" hidden>管理${names.datasets}</button>
  </div>`;
}
function scopeSize(n){
  return n>=1e9?(n/1e9).toFixed(2)+' GB':(n/1e6).toFixed(2)+' MB';
}
function bindScopePicker(rows,apply){
  if(!state.official_dab?.presets?.length)return ()=>{};
  const box=$('#bank-scope'), select=$('#scope-preset'), note=$('#scope-note');
  const button=$('#scope-use'), manage=$('#scope-manage');
  let busy=false, latest;
  function refreshReadiness(next){
    state.datasets=next.datasets;
    state.official_dab=next.official_dab;
    const local=new Map(next.datasets.map(d=>[d.id,d]));
    const catalog=new Map(next.official_dab.datasets.map(d=>[d.name,d]));
    for(const row of rows){
      if(!['official','plain'].includes(row.data.source))continue;
      const spec=catalog.get(row.data.name);
      if(!spec)continue;
      const {ready,status}=officialAvailability(spec,local,row.data.source==='plain');
      Object.assign(row.data,{ready,status});
      row.field.querySelector('.bank-state').classList.toggle('ready',ready);
    }
  }
  async function install(pending,plain){
    busy=true;select.disabled=button.disabled=$('#bank-hints').disabled=true;
    const visible=()=>box.isConnected&&$('#dialog').open&&!box.hidden;
    try{
      for(const row of pending){
        if(!visible())return;
        const dataset=row.data.name;
        let result=await api('/api/datasets/official',{dataset,hints:!plain});
        while(result.status==='running'||(result.status==='completed'&&!row.data.ready)){
          if(!visible())return;
          note.textContent=dataset+' · '+result.message;
          if(result.status==='running')await new Promise(resolve=>setTimeout(resolve,1000));
          if(!visible())return;
          const next=await api('/api/state');
          if(!visible())return;
          refreshReadiness(next);
          result=next.official_dab.datasets.find(d=>d.name===dataset)?.install||{};
          if(result.status!=='running')break;
        }
        if(result.status!=='completed'||!row.data.ready)throw Error(result.status==='failed'?result.message:'请在「'+names.datasets+'」检查接入状态，确认已接入所选提示版本。');
      }
      toast('题集已就绪，点击「选用」确认题目。');
    }catch(error){toast(error.message);}
    finally{
      busy=false;select.disabled=button.disabled=false;
      if(box.isConnected){
        $('#bank-hints').disabled=false;
        apply();
      }
    }
  }
  button.onclick=()=>{
    if(busy||!latest)return;
    if(latest.pending.length)install(latest.pending,latest.plain);
    else{
      select.value='';
      apply(new Set(latest.members));
    }
  };
  return (active,official,single)=>{
    box.hidden=!official;
    if(!official)return false;
    if(busy)return true;
    note.title='';
    const preset=state.official_dab.presets.find(p=>p.key===select.value);
    button.hidden=manage.hidden=true;
    if(!preset){
      note.textContent='榜单题集 54 题 · 仓库全题集 104 题';
      latest=null;return;
    }
    const members=active.filter(r=>preset.datasets.includes(r.data.name)&&!(single&&r.data.engines.includes('mongodb')));
    const pending=members.filter(r=>!r.data.ready);
    const count=members.reduce((n,r)=>n+r.data.count,0);
    const summary='预览 · '+members.length+' 组 · '+count+' 题'+(preset.questions>count?'（排除 MongoDB '+(preset.questions-count)+' 题）':'');
    const specs=state.official_dab.datasets.filter(d=>members.some(r=>r.data.name===d.name));
    const bytes=specs.reduce((n,d)=>n+d.bytes,0);
    const needed=specs.filter(d=>!d.downloaded).reduce((n,d)=>n+d.bytes,0);
    latest={members,pending,plain:active[0]?.data.source==='plain'};
    button.disabled=!members.length;
    if(!pending.length){
      note.textContent=summary+' · '+scopeSize(bytes)+' · 已就绪';
      button.textContent='选用';button.hidden=false;
    }else if(['starter','files'].includes(preset.key)&&!pending.some(r=>dbErrors.has(r.data.id.replace(/-nohint$/,'')))){
      note.textContent=summary+' · '+(needed?'需下载约 '+scopeSize(needed):'数据已下载');
      button.textContent=needed?'下载并接入':'接入题集';button.hidden=false;
    }else{
      const missing=pending.map(r=>r.data.name).join('、');
      note.textContent=summary+' · '+scopeSize(bytes)+' · '+pending.length+' 组未就绪';
      note.title=missing;
      manage.dataset.preset=preset.key;
      manage.hidden=false;
    }
    return true;
  };
}
