// Adapt the project pages served by DolphinScheduler 3.4.3 to the DAB shell.
// No account, API credential or session is stored by this adapter.
(()=>{
  const projectPath=location.pathname.match(/^\/dolphinscheduler\/ui\/projects\/([0-9]+)\//);
  if(!projectPath)return;
  const script=document.currentScript;
  const parentOrigin=script.dataset.parentOrigin||location.protocol+'//'+location.hostname+':'+script.dataset.parent;
  const project=projectPath[1],api='/dolphinscheduler/projects/'+project+'/';
  const route=()=>location.pathname.slice(projectPath[0].length);
  const editor=()=>/^workflow\/definitions\/(create|[1-9]\d*)$/.test(route());
  const number=value=>typeof value==='string'?/^[1-9]\d{0,18}$/.test(value):Number.isSafeInteger(value)&&value>0;
  const requested=new URLSearchParams(location.search).get('lang');
  const english=requested?requested==='en':sessionStorage.getItem('dab.language')==='en';
  function setLanguage(en){
    sessionStorage.setItem('dab.language',en?'en':'zh-CN');
    localStorage.setItem('locales',JSON.stringify({locales:en?'en_US':'zh_CN'}));
  }
  document.documentElement.lang=english?'en':'zh-CN';
  setLanguage(english);
  localStorage.setItem('theme',JSON.stringify({darkTheme:matchMedia('(prefers-color-scheme: dark)').matches}));
  if(self===top)return;
  const send=message=>parent.postMessage(message,parentOrigin);
  let dirty=false,revision=0;
  function setDirty(value){
    if(value)revision++;
    if(value===dirty)return;
    dirty=value;
    send({type:'dolphin-dirty',dirty});
  }
  function withParent(dest){
    const url=new URL(dest,location.href);
    if(parentOrigin==='https://'+location.hostname)url.searchParams.set('parent','443');
    return url;
  }
  function leave(dest){
    if(dirty&&!window.confirm(english?'Leave the workflow and discard unsaved changes?':'工作流有未保存的更改，确定离开并放弃更改吗？'))return;
    setDirty(false);
    location.assign(withParent(dest));
  }
  window.open=url=>{
    const dest=new URL(url,location.href);
    if(dest.origin!==location.origin||!dest.pathname.startsWith(projectPath[0]))return null;
    leave(dest);
    return window;
  };
  window.close=()=>leave(projectPath[0]+'workflow-definition');

  // Track editing gestures, never initial graph construction, panning or zoom.
  for(const kind of ['input','change','drop'])document.addEventListener(kind,e=>{
    if(editor()&&e.isTrusted&&!e.target.closest('.dab-palette'))setDirty(true);
  },true);
  let drag=null;
  document.addEventListener('pointerdown',e=>{
    drag=editor()&&e.target.closest('.x6-node,.x6-edge,[class*="task-item-"]')?{x:e.clientX,y:e.clientY}:null;
  },true);
  document.addEventListener('pointermove',e=>{
    if(drag&&e.buttons&&Math.hypot(e.clientX-drag.x,e.clientY-drag.y)>3){
      drag=null;
      setDirty(true);
    }
  },true);
  document.addEventListener('pointerup',()=>{drag=null;},true);
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape')send({type:'dolphin-escape'});
    if(editor()&&!e.target.closest('.dab-palette')&&['Backspace','Delete'].includes(e.key)&&document.querySelector('.x6-node-selected,.x6-edge-selected'))setDirty(true);
  },true);
  document.addEventListener('click',e=>{
    if(editor()&&e.target.closest('.n-switch,.n-checkbox,.n-base-select-option,.x6-cell-tool,.x6-node-tool,.x6-edge-tool'))setDirty(true);
  },true);
  // Axios uses XHR. A cancelled form, HTTP success with a business error, or
  // edits made while a save is in flight must not clear the warning.
  const open=XMLHttpRequest.prototype.open;
  let nodeTypes=[];
  XMLHttpRequest.prototype.open=function(method,url,...options){
    const verb=method.toUpperCase();
    const dest=new URL(url,location.href);
    // The accordion mounts just one category. Reuse its catalogue response,
    // without fetching another copy or retaining any workflow configuration.
    if(verb==='GET'&&dest.origin===location.origin&&dest.pathname==='/dolphinscheduler/favourite/taskTypes'){
      this.addEventListener('load',()=>{
        nodeTypes=[];
        try{
          const {data}=this.responseType==='json'?this.response:JSON.parse(this.responseText);
          if(Array.isArray(data))nodeTypes=data.map(({taskType,taskCategory})=>({
            type:taskType.toLowerCase(),category:taskCategory
          }));
        }catch{ /* Keep the native palette usable without search. */ }
      },{once:true});
    }
    if(dest.origin===location.origin&&editor()&&dest.pathname.startsWith(api)){
      const path=dest.pathname.slice(api.length);
      if((verb==='POST'&&path==='workflow-definition')||
         (verb==='PUT'&&/^workflow-definition\/[1-9]\d*$/.test(path))){
        const before=revision;
        this.addEventListener('load',()=>{
          if(before!==revision||this.status<200||this.status>=300)return;
          try{
            const data=this.responseType==='json'?this.response:JSON.parse(this.responseText);
            if(data.code===0)setDirty(false);
          }catch{ /* An unrecognised response is not a save receipt. */ }
        },{once:true});
      }
    }
    return open.call(this,method,url,...options);
  };

  async function read(path){
    const res=await fetch(api+path);
    if(!res.ok)throw Error();
    const json=await res.json();
    if(json.code!==0)throw Error();
    return json.data;
  }
  let highlight=null;
  async function inspect(target){
    const {project:expected,code,version,instance}=target;
    const report={type:'dolphin-inspected',instance,verified:false};
    const page=route();
    if(!['workflow/instances','task/instances'].includes(page))return;
    highlight=null;
    try{
      if(![expected,code,version,instance].every(number)||String(expected)!==project)throw Error();
      const path='workflow-instances/'+instance;
      const info=await read(path);
      if(String(info.projectCode)!==project||String(info.id)!==String(instance)||
          String(info.workflowDefinitionCode)!==String(code)||String(info.workflowDefinitionVersion)!==String(version))throw Error();
      report.verified=true;
      const tasks=(await read(path+'/tasks')).taskList;
      if(!Array.isArray(tasks)||!tasks.every(t=>number(t.id)&&String(t.workflowInstanceId)===String(instance)&&
          (t.projectCode==null||String(t.projectCode)===project))||new Set(tasks.map(t=>String(t.id))).size!==tasks.length)throw Error();
      const failed=tasks.filter(t=>t.state==='FAILURE');
      if(failed.length===1)report.failure='失败节点 '+failed[0].name+' · 任务实例 #'+failed[0].id;
      else if(failed.length>1)report.failure='多个节点失败，请按实例编号核对任务';
      else if(info.state==='FAILURE')report.failure='未定位失败节点，请按实例编号核对任务';
      if(page!==route())return;
      if(page==='workflow/instances'){
        send(report);
        location.replace(withParent(projectPath[0]+'workflow/instances/'+instance));
        return;
      }
      if(failed.length===1){
        highlight=String(failed[0].id);
        decorate();
      }
    }catch{
      if(report.verified)report.failure='任务信息不完整，请按实例编号手动查询';
    }
    if(page===route())send(report);
  }
  let previous='',editable=false,bindings=new Map(),names=new Map();
  async function catalog(){
    names.clear();
    try{
      const entries=await read('workflow-definition/simple-list');
      if(route()!=='workflow-definition')return;
      const codes=new Map();
      for(const item of entries){
        if(String(item.projectCode)!==project||typeof item.name!=='string'||!number(item.code))continue;
        const name=item.name.trim(),code=String(item.code);
        if(codes.has(code))names.set(codes.get(code),null);
        names.set(name,names.has(name)||codes.has(code)?null:item);
        codes.set(code,name);
      }
      decorate();
    }catch{ /* On ambiguity fall back to manual selection in DAB. */ }
  }
  // Keep Dolphin's draggable items and the X6 viewport in place. Search only
  // opens native category headers and restores them when the query is cleared.
  function nodePalette(side){
    const bar=document.createElement('div');
    bar.className='dab-palette';
    const title=english?'Nodes':'节点库',label=english?'Search nodes':'搜索节点';
    bar.innerHTML='<button type="button"><strong>'+title+'</strong><svg viewBox="0 0 24 24" aria-hidden="true">'+
      '<path d="m11 6-6 6 6 6m7-12-6 6 6 6"/></svg></button>'+
      '<input type="search" autocomplete="off" aria-label="'+label+'" placeholder="'+label+'">'+
      '<small hidden role="status">'+(english?'No matching nodes':'没有匹配的节点')+'</small>';
    side.prepend(bar);
    const toggle=bar.querySelector('button'),search=bar.querySelector('input');
    const collapse=value=>{
      side.classList.toggle('dab-collapsed',value);
      toggle.setAttribute('aria-expanded',String(!value));
      toggle.title=toggle.ariaLabel=value?(english?'Show nodes':'展开节点库'):(english?'Hide nodes':'收起节点库');
    };
    collapse(matchMedia('(max-width: 640px)').matches);
    toggle.onclick=()=>collapse(!side.classList.contains('dab-collapsed'));
    const categories={Universal:'universal',Cloud:'cloud',Logic:'logic',DataIntegration:'di',
      DataQuality:'dq',MachineLearning:'ml',Other:'other'};
    const current=()=>side.querySelector('.n-collapse-item--active');
    let before;
    function filter(select){
      search.disabled=!nodeTypes.length;
      const q=search.value.trim().toLowerCase();
      if(q&&before===undefined)before=current();
      const matches=nodeTypes.filter(n=>n.type.includes(q));
      let first=null;
      for(const group of side.querySelectorAll('.n-collapse-item')){
        const header=group.querySelector('.n-collapse-item__header-main');
        const all=!q||header?.textContent.toLowerCase().includes(q);
        let show=all||matches.some(n=>group.classList.contains('task-cate-'+categories[n.category]));
        for(const item of group.querySelectorAll('[class*="task-item-"]')){
          item.hidden=!all&&!item.textContent.toLowerCase().includes(q);
          if(!item.hidden)show=true;
        }
        group.hidden=!show;
        if(show&&!first)first=group;
      }
      bar.querySelector('small').hidden=!q||!!first;
      if(!select)return;
      const target=q?first:before;
      const active=current();
      const change=target||(!q?active:null);
      if(change&&target!==active)change.querySelector('.n-collapse-item__header-main')?.click();
      if(!q)before=undefined;
    }
    search.onkeydown=e=>e.stopPropagation();
    search.oninput=()=>filter(true);
    new MutationObserver(()=>filter(false)).observe(side,{childList:true,subtree:true});
    filter(false);
  }
  function canvasControls(canvas){
    const side=canvas.parentElement.querySelector('[class*="_sidebar_"]');
    if(side&&!side.querySelector('.dab-palette'))nodePalette(side);
    if(canvas.querySelector('.dab-zoom'))return;
    const viewport=canvas.querySelector('.x6-graph-scroller .x6-graph-svg-viewport');
    if(!viewport)return;
    const bar=document.createElement('div');
    bar.className='dab-zoom';
    bar.innerHTML='<button type="button" aria-label="'+(english?'Zoom out':'缩小')+'">−</button>'+
      '<output></output><button type="button" aria-label="'+(english?'Zoom in':'放大')+'">+</button>';
    canvas.append(bar);
    const reflect=()=>{
      const scale=viewport.getCTM()?.a;
      if(scale)bar.querySelector('output').value=Math.round(scale*100)+'%';
    };
    new MutationObserver(reflect).observe(viewport,{attributes:true,attributeFilter:['transform']});
    reflect();
    // Use the same centre and scale limits as Ctrl + wheel in the native graph.
    bar.onclick=e=>{
      if(!e.target.matches('button'))return;
      const box=canvas.getBoundingClientRect();
      viewport.dispatchEvent(new WheelEvent('wheel',{bubbles:true,cancelable:true,ctrlKey:true,
        clientX:box.x+box.width/2,clientY:box.y+box.height/2,deltaY:e.target===bar.firstChild?100:-100}));
    };
  }
  function decorate(){
    const page=route();
    if(previous!==page){
      // The URL is already set when a failed asset load leaves #app empty.
      if(!document.querySelector('#app .n-layout-content, #app .n-card, #app .n-data-table, #app .x6-graph'))return;
      previous=page;
      send({type:'dolphin-view',route:page});
      if(page==='workflow-definition')catalog();
    }
    for(const row of document.querySelectorAll('tr.dab-failed')){
      if(row.querySelector('td[data-col-key="id"]')?.textContent.trim()!==row.dataset.failedId)row.classList.remove('dab-failed');
    }
    if(page==='task/instances'&&highlight){
      const matches=[...document.querySelectorAll('td[data-col-key="id"]')].filter(td=>td.textContent.trim()===highlight);
      if(matches.length===1){
        const row=matches[0].closest('tr');
        row.dataset.failedId=highlight;
        row.classList.add('dab-failed');
        row.scrollIntoView({block:'center'});
        highlight=null;
      }
    }
    if(editor()){
      const canvas=document.querySelector('.dag-container');
      if(canvas)canvasControls(canvas);
    }
    if(page!=='workflow-definition')return;
    for(const button of document.querySelectorAll('.n-button')){
      if(/^(批量删除|批量复制|batch delete|batch copy)$/i.test(button.textContent.trim()))button.hidden=true;
    }
    const cells=[...document.querySelectorAll('td.workflow-name')];
    for(const cell of cells){
      const row=cell.closest('tr'),ops=row.querySelector('[data-col-key="operation"]');
      if(!ops)continue;
      const name=cell.textContent.trim();
      const item=names.get(name);
      const code=String(item?.code),flow=bindings.get(code);
      const version=row.querySelector('[data-col-key="version"]')?.textContent.trim().replace(/^v/i,'')||item?.version;
      const known=item&&cells.filter(c=>c.textContent.trim()===name).length===1;
      const bind=known&&!flow&&editable;
      const valid=known&&flow&&(version==null||String(flow.version)===String(version));
      const key=valid?[flow.id,flow.version,flow.native].join(':'):bind?'bind:'+code:'';
      let link=ops.querySelector('.dab-batch,.dab-bind');
      if(link?.dataset.key===key)continue;
      link?.remove();
      if(!key)continue;
      link=document.createElement('button');
      link.type='button';
      link.className=bind?'dab-bind':flow.native?'dab-batch dab-native':'dab-batch';
      link.dataset.key=key;
      link.textContent=english?(bind?'Link output':'View batches'):(bind?'绑定输出':'查看批次');
      link.onclick=event=>{
        event.stopPropagation();
        send(bind?{type:'dolphin-bind',code}:{type:'dolphin-batch',id:flow.id});
      };
      ops.append(link);
    }
  }
  window.addEventListener('message',e=>{
    if(e.source!==parent||e.origin!==parentOrigin)return;
    const msg=e.data;
    if(msg?.type==='dab-language'&&['en','zh-CN'].includes(msg.lang)){
      setLanguage(msg.lang==='en');
      if(!dirty&&!editor()&&english!==(msg.lang==='en')){
        const url=new URL(location.href);
        url.searchParams.set('lang',msg.lang);
        location.replace(url);
      }
    }
    if(msg?.type==='dab-bindings'&&Array.isArray(msg.flows)){
      editable=msg.editable===true;
      bindings=new Map(msg.flows.map(f=>[f.code,f]));
      decorate();
    }
    if(msg?.type==='dab-inspect'&&msg.target)inspect(msg.target);
  });
  document.addEventListener('DOMContentLoaded',()=>{
    new MutationObserver(decorate).observe(document.querySelector('#app'),{subtree:true,childList:true,characterData:true});
    decorate();
  });
})();
