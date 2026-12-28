// Short-lived draft text stays in this tab. Never serialize forms, credentials or file inputs.
const workMemory=new Map();
const workPrefix='dab.work.v1.';
function workKey(name){return workPrefix+encodeURIComponent(state.username||'')+'.'+name;}
function recallWork(name){
  const key=workKey(name);
  if(workMemory.has(key))return workMemory.get(key);
  try{return JSON.parse(sessionStorage.getItem(key));}catch{return null;}
}
function rememberWork(name,value){
  const key=workKey(name);
  workMemory.set(key,value);
  try{
    if(value==null)sessionStorage.removeItem(key);
    else sessionStorage.setItem(key,JSON.stringify(value));
    return true;
  }catch{return false;}
}
function clearTabWork(){
  workMemory.clear();
  try{
    for(const key of Object.keys(sessionStorage))if(key.startsWith(workPrefix))sessionStorage.removeItem(key);
  }catch{ /* Storage may be blocked. */ }
}

// Park the actual form nodes, including validation, local file handles and scroll offsets.
// A model save returns the public record only. No other action can submit the parent form.
let modelParent=null;
function configureInPlace(onSave,modelId){
  const dialog=$('#dialog'),body=$('#dialog-body');
  if(modalBusy||modelParent||!dialog.open)return;
  const nodes=[...body.childNodes],title=$('#dialog-title').textContent;
  const top=dialog.scrollTop,trigger=document.activeElement;
  const scrolls=[...body.querySelectorAll('*')].filter(el=>el.scrollTop||el.scrollLeft)
    .map(el=>[el,el.scrollLeft,el.scrollTop]);
  const origin=location.hash;
  modelParent=connection=>{
    if(location.hash!==origin)return false;
    body.replaceChildren(...nodes);
    $('#dialog-title').textContent=title;
    setGuideHelp();
    if(connection){
      state.models=[connection,...state.models.filter(m=>m.id!==connection.id)];
      onSave(connection);
    }
    for(const [el,x,y] of scrolls)el.scrollTo(x,y);
    dialog.scrollTop=top;
    (trigger?.isConnected&&trigger.getClientRects().length?trigger:$('#close-dialog')).focus({preventScroll:true});
    return true;
  };
  try{
    modelForm(modelId);
    $('.connection-form [data-action=close]').textContent='返回';
    $('.connection-form [type=submit]').textContent='保存并返回';
    $('.connection-form [name='+(modelId?'api_key':'provider')+']').focus({preventScroll:true});
  }catch(e){returnFromModel();throw e;}
}
function returnFromModel(connection){
  if(!modelParent)return false;
  const resume=modelParent;
  modelParent=null;
  return resume(connection);
}

function bindScenarioDraft(form,initialKind){
  const title=$('#sc-title'),brief=$('#sc-brief'),count=$('#sc-count'),synthetic=$('#sc-synthetic');
  const note=$('#sc-recovery'),hint=note.querySelector('span');
  const slot=()=> 'scenario.'+form.elements.kind.value;
  let mode=initialKind;
  const restore=()=>{
    const saved=recallWork(slot());
    title.value=saved?.title||'';
    brief.value=saved?.brief||'';
    count.value=saved?.quantity??count.defaultValue;
    synthetic.checked=!!saved?.synthetic;
    $('#sc-share').checked=false;
    note.hidden=!saved;
    if(saved)hint.textContent='已恢复本页暂存的内容。'+(mode==='table'&&!synthetic.checked?'请核对并重新选择文件。':'');
  };
  const persist=()=>{
    if(!form.isConnected)return;
    const filled=title.value||brief.value||count.value!==count.defaultValue||synthetic.checked;
    const stored=rememberWork(slot(),filled?{at:Date.now(),title:title.value,brief:brief.value,quantity:count.value,synthetic:synthetic.checked}:null);
    note.hidden=!filled;
    hint.textContent=stored?'已在当前标签页暂存文字，文件不暂存。':'仅暂存在当前页面，刷新前请创建草稿。';
  };
  restore();
  form.addEventListener('input',event=>{
    if(event.target.name==='kind'){
      mode=form.elements.kind.value;
      restore();
    }else if([title,brief,count,synthetic].includes(event.target))persist();
  });
  $('#sc-example').addEventListener('click',()=>queueMicrotask(persist));
  $('#sc-forget').onclick=()=>{
    if(!uiConfirm('清空本次暂存的场景名称、说明和题数？已创建的草稿不受影响。'))return;
    rememberWork(slot(),null);
    restore();form.onchange();title.focus();
  };
}

// Meaningful, non-destructive recovery actions for a failed operation.
function operationError(box,error,retry){
  box.textContent=error.message;
  if(!retry||error.retryAfter)return;
  const button=document.createElement('button');
  button.className='text-btn error-retry';
  button.type='button';
  button.textContent=retry.label;
  button.onclick=retry.go;
  box.append(' ',button);
}
