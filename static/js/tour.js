// Spotlight existing controls without cloning the form or submitting its values.
let activeGuide=null;
function endGuide(completed=false,restore=true){
  const tour=activeGuide;
  if(!tour)return;
  activeGuide=null;
  tour.abort.abort();
  tour.observer.disconnect();
  cancelAnimationFrame(tour.frame);
  tour.layer.remove();
  if(tour.restoreRail)setRail(false);
  if(completed)markGuide(tour.id);
  const focus=tour.restoreRail&&smallScreen.matches?$('#rail-open'):tour.anchor?.closest('button,input,textarea,select,summary,a')||tour.trigger;
  if(restore){
    const fallback=$('#dialog').open?$('#close-dialog'):$('#main');
    (focus?.isConnected&&focus.getClientRects().length?focus:fallback).focus({preventScroll:true});
  }
}
function queueGuidePosition(){
  const tour=activeGuide;
  if(!tour||tour.frame)return;
  tour.frame=requestAnimationFrame(()=>{
    tour.frame=0;
    if(tour===activeGuide)placeGuide(tour);
  });
}
function placeGuide(tour){
  const {anchor,layer,card}=tour;
  if(!anchor?.isConnected||!anchor.getClientRects().length)return endGuide(false,false);
  const viewport=window.visualViewport;
  const w=viewport?.width||innerWidth,h=viewport?.height||innerHeight;
  const left=viewport?.offsetLeft||0,top=viewport?.offsetTop||0;
  const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
  let r=anchor.getBoundingClientRect();
  // Keep both SQL snippets visible when the demo lays them out side by side.
  if(tour.id==='report'&&anchor.classList.contains('q-first')){
    const a=$('#q-contents .q-columns .q-first')?.getBoundingClientRect();
    if(a&&a.right<=r.left)r={left:a.left,right:r.right,top:Math.min(a.top,r.top),bottom:Math.max(a.bottom,r.bottom)};
  }
  const pad=6,edge=12,gap=14;
  const bounds=anchor.closest('dialog')?.getBoundingClientRect();
  const x=clamp(r.left-left-pad,3,w-4),right=clamp(r.right-left+pad,x+1,w-3);
  const y=clamp(Math.max(r.top-pad,bounds?.top??0)-top,3,h-4);
  const bottom=clamp(Math.min(r.bottom+pad,bounds?.bottom??Infinity)-top,y+1,h-3);
  // A scrolled-away spotlight should never block the rest of the screen.
  if(r.bottom<=top||r.top>=top+h||r.right<=left||r.left>=left+w)return endGuide(false,false);
  const set=(key,n)=>layer.style.setProperty('--guide-'+key,n+'px');
  set('x',x+left);set('y',y+top);set('w',right-x);set('h',bottom-y);
  const cx=(x+right)/2,cy=(y+bottom)/2;
  const space={right:w-right-gap-edge,left:x-gap-edge,below:h-bottom-gap-edge,above:y-gap-edge};
  const flank=Math.max(space.left,space.right);
  const compact=h<=620&&w>=500&&flank<280;
  card.classList.toggle('guide-compact',compact);
  const width=compact?700:h<=520&&flank>=280?Math.min(348,flank):348;
  card.style.width=Math.min(width,w-2*edge)+'px';
  card.style.maxHeight=Math.max(80,h-2*edge)+'px';
  const cw=card.offsetWidth,ch=card.offsetHeight;
  let side;
  if(space.right>=cw)side='right';
  else if(space.left>=cw)side='left';
  else if(space.below>=ch||space.below>=space.above)side='below';
  else side='above';
  const vertical=side==='below'||side==='above';
  if(vertical&&space[side]<ch)card.style.maxHeight=Math.max(70,space[side])+'px';
  const dx=vertical?cx-cw/2:side==='right'?right+gap:x-gap-cw;
  const dy=!vertical?cy-ch/2:side==='below'?bottom+gap:y-gap-card.offsetHeight;
  card.style.left=left+clamp(dx,edge,w-cw-edge)+'px';
  card.style.top=top+clamp(dy,edge,h-card.offsetHeight-edge)+'px';
}
function showGuideStep(tour,index){
  if(tour!==activeGuide)return;
  const {steps}=tour;
  const [selector,title,description,actionLabel]=steps[index];
  const anchor=$(selector);
  if(anchor?.matches('[data-nav]'))showNavGroup(anchor.closest('.nav-group'));
  if(!anchor||!anchor.getClientRects().length){
    endGuide(false,false);
    toast('当前页面没有这个步骤，可以从使用引导重新开始。');
    return;
  }
  const {layer}=tour;
  tour.index=index;
  tour.anchor=anchor;
  tour.observer.disconnect();
  const host=anchor.closest('dialog')||document.body;
  if(layer.parentNode!==host){
    layer.remove();
    host.append(layer);
    if(layer.showPopover)layer.showPopover();
  }
  const last=index===steps.length-1;
  layer.innerHTML=`<div class="guide-cover"></div><div class="guide-cover"></div>
    <div class="guide-highlight"></div>
    <div class="guide-cover"></div><div class="guide-cover"></div>
    <section class="guide-card" role="dialog" aria-labelledby="guide-title" aria-describedby="guide-instruction">
      <header><span>${guideTopics[tour.id][1]}</span><span class="guide-step">${index+1} / ${steps.length}</span></header>
      <h3 id="guide-title">${title}</h3><p id="guide-instruction">${description}</p>
      ${selector==='#assistant-message'&&!anchor.value?'<button type="button" class="text-btn guide-fill" data-tour="fill">试填示例，不发送</button>':''}
      <footer><button type="button" class="text-btn" data-tour="skip">跳过</button>
        ${index?'<button type="button" class="btn small" data-tour="back">上一步</button>':''}
        <button type="button" class="btn primary small" data-tour="next">${actionLabel||(last?'完成引导':'下一步')}</button>
      </footer>
    </section>`;
  tour.card=layer.querySelector('.guide-card');
  const chart=anchor.classList.contains('figure-sheet');
  layer.classList.toggle('guide-chart',chart);
  anchor.scrollIntoView({block:chart&&innerHeight<780?'start':'center',inline:'nearest',behavior:'instant'});
  placeGuide(tour);
  if(activeGuide!==tour)return;
  tour.observer.observe(anchor);
  tour.observer.observe(tour.card);
  layer.querySelector('[data-tour="next"]').focus({preventScroll:true});
}
function moveGuide(tour,delta){
  if(tour!==activeGuide)return;
  const next=tour.index+delta,{steps}=tour;
  if(next<0)return;
  if(next===steps.length)return endGuide(true);
  if(tour.id==='report'){
    // Only these two read-only actions in the synthetic demo can be activated by Next.
    if(delta>0&&steps[tour.index][3])return tour.anchor.click();
    if(delta<0&&$('#dialog').open)closeModal();
    if(delta<0&&next===1){
      reportView.tab='overview';
      render();
    }
  }
  showGuideStep(tour,next);
}
function startGuide(id){
  if(!Object.hasOwn(guideTopics,id)||((id==='report')!==!!route.demo))return;
  endGuide(false,false);
  if(id==='report'){
    Object.assign(reportView,{tab:'overview',dimension:'datasets'});
    render(true);
  }
  markGuide();
  const layer=document.createElement('div');
  layer.id='guide-layer';
  if(layer.showPopover)layer.popover='manual';
  const abort=new AbortController(),observer=new ResizeObserver(queueGuidePosition);
  const restoreRail=isSidebarGuide(id)&&document.body.classList.contains('rail-closed');
  if(restoreRail)setRail(true);
  const tour=activeGuide={id,steps:guideSteps(id),layer,abort,observer,restoreRail,frame:0,trigger:document.activeElement};
  const options={signal:abort.signal};
  const navigate=event=>{
    if(event.isComposing||event.keyCode===229||event.defaultPrevented)return;
    if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){
      event.preventDefault();
      return;
    }
    if(event.key==='Enter'&&(event.target.matches('form input')||(!event.shiftKey&&event.target.matches('#assistant-message')))){
      // Enter must not send a paid prompt or submit a partially completed form during practice.
      event.preventDefault();
      event.stopPropagation();
      layer.querySelector('[data-tour="next"]').focus({preventScroll:true});
      return;
    }
    if(event.key==='Escape'){
      event.preventDefault();
      event.stopPropagation();
      endGuide();
    }else if(event.key==='Tab'){
      const targets=[...layer.querySelectorAll('button:not([hidden])')];
      if(tour.anchor.matches('button:enabled,input:enabled,textarea:enabled,select:enabled,summary,a[href]'))targets.push(tour.anchor);
      else targets.push(...tour.anchor.querySelectorAll('input:enabled,select:enabled,button:enabled,summary,a[href]'));
      const i=targets.indexOf(document.activeElement);
      event.preventDefault();
      targets[(i+(event.shiftKey?-1:1)+targets.length)%targets.length].focus({preventScroll:true});
    }else if(layer.contains(event.target)&&['ArrowLeft','ArrowRight'].includes(event.key)){
      event.preventDefault();
      event.stopPropagation();
      moveGuide(tour,event.key==='ArrowLeft'?-1:1);
    }
  };
  document.addEventListener('keydown',navigate,{...options,capture:true});
  document.addEventListener('click',e=>{
    if(tour.anchor?.contains(e.target)){
      if(tour.anchor.matches('.rail-links'))tour.restoreRail=false;
      if(isSidebarGuide(id)||tour.anchor.matches('#sc-create,#sc-save,#sc-reviewed,#assistant-mention')){
        // Hand off to the real control, including normal form validation.
        endGuide(isSidebarGuide(id)||tour.index===tour.steps.length-1,false);
        return;
      }
      if(id==='training'&&tour.anchor.id==='train-submit'){
        e.preventDefault();
        endGuide(true);
        return;
      }
      if(id==='report'&&tour.steps[tour.index][3]){
        const index=tour.index;
        // The report renders the next target during its normal click handler.
        requestAnimationFrame(()=>showGuideStep(tour,index+1));
      }
      return;
    }
    if(!layer.contains(e.target))endGuide(false,false);
  },{...options,capture:true});
  layer.addEventListener('click',e=>{
    const op=e.target.closest('[data-tour]')?.dataset.tour;
    if(op==='fill'&&tour.anchor.id==='assistant-message'){
      if(!tour.anchor.value)assistantPrompt(uiText('请为售后工单分流设计 6 道题，覆盖退款、换货和模糊表达。先给出评分规则，等我确认。'));
      e.target.hidden=true;
    }
    if(op==='skip'||e.target.classList.contains('guide-cover'))endGuide();
    if(op==='next'||op==='back')moveGuide(tour,op==='next'?1:-1);
  },options);
  window.addEventListener('resize',queueGuidePosition,options);
  window.addEventListener('scroll',queueGuidePosition,{...options,capture:true});
  window.visualViewport?.addEventListener('resize',queueGuidePosition,options);
  window.visualViewport?.addEventListener('scroll',queueGuidePosition,options);
  window.addEventListener('hashchange',()=>endGuide(false,false),options);
  $('#dialog').addEventListener('close',()=>{
    if(layer.parentNode===$('#dialog')&&!$('#dialog').open)endGuide(false,false);
  },options);
  if(isSidebarGuide(id))smallScreen.addEventListener('change',()=>{
    tour.restoreRail=false;
    endGuide(false,false);
  },options);
  showGuideStep(tour,0);
}
function bindGuideControls(){
  syncGuideEntry();
  window.addEventListener('storage',e=>{
    if(e.key===guideKey||e.key===null)syncGuideEntry();
  });
}
