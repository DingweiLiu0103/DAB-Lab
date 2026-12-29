const designGroups=[
  ['基础层',['dense','conv','separable']],
  ['池化',['pool','global']],
  ['激活与归一化',['activation','norm','normalize']],
  ['正则化',['dropout','channel']]
];
const designNames={dense:'Linear',conv:'Conv2d',separable:'Separable Conv',pool:'Max / Avg Pool',global:'Global Pool',
  activation:'ReLU / GELU',norm:'LayerNorm',normalize:'Normalize',dropout:'随机丢弃',channel:'Dropout2d'};
const designNotes={
  dense:'将输入映射到指定维度，图像会先自动展平。',conv:'共享卷积核提取局部特征，步幅控制输出尺寸。',
  separable:'先逐通道卷积，再用 1×1 卷积混合通道。',pool:'在每个滑动窗口内取最大值或平均值。',
  global:'每个通道保留一个值，输出高宽均为 1。',activation:'逐元素应用激活函数，保留输入形状。',
  norm:'对每个样本的全部特征归一化，学习逐元素缩放与偏置。',
  normalize:'沿特征维或通道维做 L2 归一化，不增加参数。',
  dropout:'训练时随机丢弃单个元素，推理时全部保留。',channel:'训练时随机丢弃整个特征通道，仅用于图像。',
  merge:'相加需要形状相同，拼接允许通道数或特征数不同。'
};
function acceptsLayer(type,gap){
  // The first dense layer creates the flatten boundary. Earlier layers run on feature maps.
  if(gap.dataset.afterFlat==='true')return type==='dense';
  const spatial=gap.dataset.spatial==='true';
  return type==='dense'?!spatial:!spatialLayer(type)||spatial;
}
function designerShell(){
  const parts=designGroups.map(([title,types])=>`<details open><summary>${title}</summary><div>
    ${types.map(type=>`<button type="button" data-op="${type}" data-kind="${type}" title="${designNotes[type]}">
      <span class="layer-glyph">${icon(layerGlyph[type])}</span>
      <span><b>${layerTitles[type]}</b><small>${designNames[type]}</small></span>${icon('grip')}</button>`).join('')}</div></details>`).join('');
  return `<div class="designer">
    <aside class="design-palette">
      <label class="field">网络类型<select id="design-algorithm">
        <option value="mlp">多层感知机 · MLP</option><option value="cnn">卷积网络 · CNN</option>
      </select></label>
      <small id="design-source"></small>
      <h2>组件库</h2>
      <label class="design-search">${icon('search')}<input type="search" id="design-search" placeholder="搜索组件" aria-label="搜索组件"></label>
      <div class="design-parts">${parts}<small id="design-empty" hidden>未找到组件</small></div>
      <div class="design-presets">
        <button type="button" class="btn small" data-op="example">${icon('designer')} 分支示例</button>
        <button type="button" class="btn small" data-op="reset">${icon('replay')} 恢复默认结构</button>
      </div>
    </aside>
    <section class="design-board" aria-label="网络画布">
      <div class="design-bar">
        <button type="button" class="icon-button" data-panel="palette" aria-expanded="true" title="组件库" aria-label="组件库">${icon('stack')}</button>
        <b id="design-count"></b><span id="design-total"></span>
        <button type="button" class="icon-button" data-op="undo" aria-label="撤销" title="撤销 (Ctrl+Z)">${icon('replay')}</button>
        <button type="button" class="icon-button" data-op="redo" aria-label="重做" title="重做 (Ctrl+Shift+Z)">${icon('replay')}</button>
        <button type="button" class="btn small" id="design-direction" aria-pressed="false">${icon('arrow')}<span>横向布局</span></button>
        <button type="button" class="btn small" id="tensor-toggle" aria-pressed="false" title="突出每层的输出尺寸和元素数量">张量视图</button>
        <button type="button" class="icon-button" data-panel="inspector" aria-expanded="true" title="层属性" aria-label="层属性">${icon('scheduler')}</button>
      </div>
      <div class="design-stage">
        <div class="design-scroll" tabindex="0" aria-label="网络数据流"><div class="design-flow"></div></div>
        <div class="design-zoom">
          <button type="button" class="icon-button" data-scale="out" aria-label="缩小">−</button>
          <button type="button" class="icon-button" data-scale="fit" title="适应画布">适应</button>
          <button type="button" class="icon-button" data-scale="in" aria-label="放大">+</button>
          <button type="button" class="icon-button" data-scale="reset" title="实际大小" aria-label="实际大小">${icon('vision')}</button>
        </div>
        <div class="design-map" hidden></div>
        <div class="design-insert" hidden></div>
      </div>
      <div class="design-status" role="status"></div>
    </section>
    <aside class="design-inspector">
      <h2>层属性</h2>
      <div id="design-selection"></div>
      <div id="design-controls"></div>
      <div id="design-weights"></div>
      <small>修改后自动同步到当前训练配置。请在训练页核对数据和设备后提交。</small>
    </aside>
  </div>`;
}

function setupDesigner(root,choice,drop){
  root.innerHTML=designerShell();
  const host=root.firstElementChild,find=selector=>host.querySelector(selector);
  const canvas=find('.design-scroll'),flow=find('.design-flow'),selector=find('#design-algorithm');
  const status=find('.design-status'),menu=find('.design-insert'),search=find('#design-search');
  const map=find('.design-map'),direction=find('#design-direction');
  let zoom=null,horizontal=false;
  function filter(){
    const query=search.value.trim().toLowerCase();
    for(const group of host.querySelectorAll('.design-parts details')){
      for(const item of group.querySelectorAll('button')){
        const type=item.dataset.kind;
        const keywords=[item.textContent,type,layerTitles[type],designNames[type],type==='activation'?Object.values(layerActivations).join(' '):''];
        item.hidden=(choice.value!=='cnn'&&spatialLayer(type))||!keywords.join(' ').toLowerCase().includes(query);
      }
      group.hidden=!group.querySelector('button:not([hidden])');
      if(query||host.clientWidth<=910)group.open=true;
    }
    find('#design-empty').hidden=!!find('.design-parts details:not([hidden])');
  }
  search.oninput=event=>{event.stopPropagation();filter();};

  // Map the visible scroll rectangle to the SVG, including centering at small scales.
  function viewport(){
    const graph=find('.tensor-graph');
    if(!graph)return;
    map.hidden=canvas.scrollWidth<=canvas.clientWidth+1&&canvas.scrollHeight<=canvas.clientHeight+1;
    if(map.hidden)return;
    const box=graph.getBoundingClientRect(),area=canvas.getBoundingClientRect();
    const scale=graph.viewBox.baseVal.width/box.width;
    const frame=map.querySelector('.map-window');
    for(const [k,v] of Object.entries({x:Math.max(0,area.left-box.left),y:Math.max(0,area.top-box.top),
      width:Math.min(area.width,box.width),height:Math.min(area.height,box.height)}))frame.setAttribute(k,v*scale);
  }
  function overview(graph){
    const cards=Array.from(graph.querySelectorAll('foreignObject'),el=>
      `<rect x="${el.x.baseVal.value}" y="${el.y.baseVal.value}" width="${el.width.baseVal.value}" height="${el.height.baseVal.value}"
        rx="8" class="${el.querySelector('.chosen')?'current':''}"/>`).join('');
    map.innerHTML=`<svg viewBox="${graph.getAttribute('viewBox')}" preserveAspectRatio="xMidYMid meet" aria-hidden="true">
      ${graph.firstElementChild.outerHTML}${cards}<rect class="map-window"/></svg>`;
  }
  map.onpointerdown=event=>{
    const svg=map.querySelector('svg');
    const move=e=>{
      const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
      const scale=find('.tensor-graph').getScreenCTM().a;
      canvas.scrollTo(p.x*scale-canvas.clientWidth/2,p.y*scale-canvas.clientHeight/2);
    };
    map.setPointerCapture(event.pointerId);
    map.onpointermove=move;
    map.onlostpointercapture=()=>{map.onpointermove=null;};
    move(event);
  };
  canvas.onscroll=()=>{menu.hidden=true;viewport();};
  function resize(){
    const graph=find('.tensor-graph');
    if(!graph||!canvas.clientWidth)return;
    const {width,height}=graph.viewBox.baseVal;
    const fit=Math.min(1.25,(canvas.clientWidth-10)/width,(canvas.clientHeight-12)/height);
    const scale=zoom==='fit'?fit:zoom??Math.min(1.08,Math.max(.8,fit));
    graph.style.width=width*scale+'px';
    graph.style.height=height*scale+'px';
    find('[data-scale=fit]').textContent=Math.round(scale*100)+'%';
    viewport();
    return scale;
  }
  const observer=new ResizeObserver(()=>{
    resize();
    if(!horizontal&&zoom===null)canvas.scrollLeft=(canvas.scrollWidth-canvas.clientWidth)/2;
    if(host.clientWidth<=910)for(const group of host.querySelectorAll('.design-parts details'))group.open=true;
  });
  observer.observe(canvas);
  const toggle=find('#tensor-toggle');
  toggle.onclick=()=>toggle.setAttribute('aria-pressed',canvas.classList.toggle('show-tensors'));
  for(const panel of host.querySelectorAll('[data-panel]'))panel.onclick=()=>{
    panel.setAttribute('aria-expanded',!host.classList.toggle('hide-'+panel.dataset.panel));
  };
  function graphView(nodes,selected){
    menu.hidden=true;
    flow.innerHTML=tensorGraph(nodes,selected,false,horizontal);
    overview(find('.tensor-graph'));
    resize();
  }
  direction.onclick=()=>{
    horizontal=!horizontal;
    direction.setAttribute('aria-pressed',horizontal);
    direction.querySelector('span').textContent=horizontal?'纵向布局':'横向布局';
    zoom=null;
    graphView(flow.nodes,flow.selected);
    reveal();
  };
  canvas.onpointerdown=event=>{
    if(event.pointerType!=='mouse'||event.button!==0||event.target.closest('.design-node,.design-gap'))return;
    const {clientX,clientY,pointerId}=event;
    const {scrollLeft,scrollTop}=canvas;
    canvas.setPointerCapture(pointerId);
    canvas.onpointermove=e=>canvas.scrollTo(scrollLeft+clientX-e.clientX,scrollTop+clientY-e.clientY);
    canvas.onlostpointercapture=()=>{canvas.onpointermove=null;};
  };
  function scaleAt(factor,x,y){
    const graph=find('.tensor-graph'),before=graph.getBoundingClientRect();
    const scale=graph.getScreenCTM().a;
    zoom=Math.min(2.5,Math.max(.1,scale*factor));
    resize();
    const after=graph.getBoundingClientRect();
    canvas.scrollBy(after.left-x+(x-before.left)*zoom/scale,after.top-y+(y-before.top)*zoom/scale);
  }
  canvas.addEventListener('wheel',event=>{
    if(!event.ctrlKey&&!event.metaKey)return;
    event.preventDefault();
    scaleAt(event.deltaY<0?1.12:1/1.12,event.clientX,event.clientY);
  },{passive:false});
  for(const b of host.querySelectorAll('[data-scale]'))b.onclick=()=>{
    const op=b.dataset.scale;
    if(op==='out'||op==='in'){
      const area=canvas.getBoundingClientRect();
      scaleAt(op==='in'?1.2:1/1.2,area.left+area.width/2,area.top+area.height/2);
    }else{
      zoom=op==='fit'?'fit':1;
      resize();
      reveal();
    }
  };
  function insertAt(gap){
    if(flow.layers.length>=12)return toast('已达 12 层上限');
    const slot=Number(gap.dataset.slot);
    const types=designGroups.flatMap(([,items])=>items).filter(type=>acceptsLayer(type,gap));
    menu.innerHTML=`<b>插入组件</b>${types.map(type=>`<button type="button" data-insert="${type}" data-kind="${type}">
      <span class="layer-glyph">${icon(layerGlyph[type])}</span>${layerTitles[type]}</button>`).join('')}`;
    menu.hidden=false;
    const box=gap.getBoundingClientRect(),area=canvas.getBoundingClientRect();
    menu.style.left=Math.max(6,Math.min(area.width-menu.offsetWidth-6,box.right-area.left+6))+'px';
    menu.style.top=Math.max(6,Math.min(area.height-menu.offsetHeight-6,box.top-area.top))+'px';
    menu.onclick=event=>{
      const item=event.target.closest('[data-insert]');
      if(item)drop(item.dataset.insert,null,slot);
    };
    menu.querySelector('button').focus({preventScroll:true});
  }
  flow.onclick=event=>{
    const gap=event.target.closest('.design-gap');
    if(gap)insertAt(gap);
  };
  host.addEventListener('pointerdown',event=>{if(!menu.contains(event.target))menu.hidden=true;});

  selector.onchange=()=>{
    choice.value=selector.value;
    choice.onchange();
    canvas.scrollTop=0;
  };
  function reveal(){
    const node=find('.design-node [aria-pressed=true]');
    if(!node)return;
    const area=canvas.getBoundingClientRect(),box=node.getBoundingClientRect();
    if(box.bottom>area.bottom-8)canvas.scrollTop+=box.bottom-area.bottom+12;
    else if(box.top<area.top+8)canvas.scrollTop+=box.top-area.top-12;
    if(box.right>area.right-8)canvas.scrollLeft+=box.right-area.right+12;
    else if(box.left<area.left+8)canvas.scrollLeft+=box.left-area.left-12;
    node.focus({preventScroll:true});
  }
  function render(preview,layers,selected,history,rebuild){
    const {nodes,error,summary,invalidIndex}=preview;
    const active=nodes.find(n=>n.index===selected);
    const vision=choice.value==='cnn';
    if(rebuild){
      const hasData=$('#train-file').files.length||!['','sample','upload'].includes($('#train-source').value);
      selector.value=choice.value;
      for(const option of selector.options)option.disabled=hasData&&option.value!==choice.value;
      $('#design-source').textContent=hasData?'已关联训练数据，切换类型请先在训练页改用样例。':
        vision?'图像分类 · RGB 32 × 32':'表格分类 · 数值特征';
      filter();
      for(const item of host.querySelectorAll('.design-parts button'))item.disabled=layers.length>=12;
      $('#design-controls').innerHTML=layerControls(layers,selected,true);
    }
    const top=canvas.scrollTop,left=canvas.scrollLeft;
    flow.selected=selected;
    graphView(nodes,selected);
    canvas.scrollTo(left,top);
    const weights=nodes.filter(n=>n.cost>0);
    const total=weights.reduce((sum,n)=>sum+n.cost,0);
    $('#design-weights').innerHTML=error||!total?'':`<b>${nodes.some(n=>n.cost==null)?'已知参数分布':'参数分布'}</b>${weights.map(n=>
      `<div><span>${n.type==='output'?'分类层':'#'+n.id+' '+layerTitles[n.type]}</span>
      <progress max="${total}" value="${n.cost}"></progress>${fmt(n.cost)}</div>`).join('')}`;
    find('[data-op=undo]').disabled=!history.undo.length;
    find('[data-op=redo]').disabled=!history.redo.length;
    $('#design-count').textContent=layers.length+' / 12 层';
    $('#design-total').textContent=summary;
    $('#design-selection').innerHTML=`<div data-kind="${active.type}"><span class="layer-glyph">${icon(layerGlyph[active.type])}</span>
      <b>第 ${selected+1} 层 · ${layerTitles[active.type]}</b></div><small>输入 → 输出</small><strong>${esc(active.dimensions)}</strong>
      <small>${designNotes[active.type]}</small>`;
    find('.design-node.invalid')?.classList.remove('invalid');
    if(invalidIndex!=null)find(`[data-layer="${invalidIndex}"]`).parentElement.classList.add('invalid');
    status.classList.toggle('invalid',!!error);
    status.textContent=error||(layers.length===12?'已达 12 层上限，仍可移动或删除。':
      (nodes.some(n=>n.cost==null)?'数据维度待确认':'维度匹配')+' · 点击连线插入，拖动右侧 ＋ 创建跳连');
    flow.nodes=nodes;
    flow.layers=layers;
  }
  host.onkeydown=event=>{
    if(event.isComposing)return;
    if(event.key==='Escape'&&!menu.hidden){menu.hidden=true;canvas.focus();return;}
    if(event.target.matches('.design-gap')&&['Enter',' '].includes(event.key)){
      event.preventDefault();
      insertAt(event.target);
      return;
    }
    if(event.key==='Enter'&&event.target.matches('input'))event.preventDefault();
    if(event.target.closest('.design-scroll')){
      if(event.key==='Delete'){event.preventDefault();find('[data-op=remove]').click();return;}
      if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='d'){
        event.preventDefault();find('[data-op=copy]').click();return;
      }
    }
    if(event.target.matches('input,select')||!(event.ctrlKey||event.metaKey))return;
    const key=event.key.toLowerCase();
    if(key!=='z'&&key!=='y')return;
    event.preventDefault();
    find(key==='y'||event.shiftKey?'[data-op=redo]':'[data-op=undo]').click();
  };
  const stop=bindLayerDrag(host,canvas,drop);
  return {render,reveal,dispose(){observer.disconnect();stop();}};
}

// Use pointer capture for mouse, pen and touch. Only commit on release over a valid gap.
function bindLayerDrag(host,canvas,drop){
  let drag=null,frame=0,suppressClick=false,pending=null;
  const flow=canvas.querySelector('.design-flow');
  const hint=host.querySelector('.design-status');
  function connection(start,end){
    if(flow.layers.length>=12)return {error:'已达 12 层上限'};
    if(!(end>start))return {error:'请选择下游层作为合并位置'};
    const a=flow.nodes.find(n=>n.id===start),b=flow.nodes.find(n=>n.id===end);
    if(!a||!b)return {error:'请选择画布中的可编辑层'};
    if(a.side!==b.side)return {error:'两路的空间尺寸不同，请先调整池化或步幅'};
    return {mode:a.width===b.width?'add':'concat'};
  }
  function wire(){
    const {x,y,start,source}=drag;
    const svg=flow.querySelector('.tensor-graph');
    const box=source.getBoundingClientRect(),inverse=svg.getScreenCTM().inverse();
    const a=new DOMPoint(box.left+box.width/2,box.top+box.height/2).matrixTransform(inverse);
    const b=new DOMPoint(x,y).matrixTransform(inverse);
    svg.querySelector('.wire-preview').setAttribute('d',`M${a.x} ${a.y} C${a.x+65} ${a.y} ${b.x+65} ${b.y} ${b.x} ${b.y}`);
    const target=document.elementFromPoint(x,y)?.closest('.design-node[data-node]');
    const end=Number(target?.dataset.node);
    const result=connection(start,end);
    drag.nearest?.classList.remove('target','blocked');
    drag.nearest=target;
    target?.classList.add(result.error?'blocked':'target');
    drag.slot=result.error?null:end;
    drag.mode=result.mode;
    hint.textContent=result.error||`松开后在第 ${end} 层之后${result.mode==='add'?'相加':'拼接'}，可在属性中更改`;
    hint.classList.toggle('invalid',!!result.error);
  }
  // A drag can synthesize a click after release, even when cancelled with Escape.
  host.addEventListener('click',event=>{
    if(suppressClick&&event.detail){event.stopImmediatePropagation();event.preventDefault();}
  },true);
  function locate(){
    const {x,y,type,ghost}=drag;
    ghost.style.transform=`translate(${x+12}px,${y+8}px)`;
    if(drag.start!=null)return wire();
    const area=canvas.getBoundingClientRect();
    const inside=x>=area.left&&x<=area.right&&y>=area.top&&y<=area.bottom;
    let nearest=null,distance=Infinity;
    if(inside){
      for(const gap of canvas.querySelectorAll('.design-gap')){
        const box=gap.getBoundingClientRect();
        const d=Math.hypot(y-box.top-box.height/2,x-box.left-box.width/2);
        if(d<distance){distance=d;nearest=gap;}
      }
    }
    const valid=nearest&&acceptsLayer(type,nearest);
    if(nearest===drag.nearest)return;
    drag.nearest?.classList.remove('target','blocked');
    drag.nearest=nearest;
    drag.slot=valid?Number(nearest.dataset.slot):null;
    nearest?.classList.add(valid?'target':'blocked');
    hint.textContent=!nearest?'拖至画布内，松开插入 · Esc 取消':
      valid?`松开放置${layerTitles[type]}层`:type==='dense'?'请放在展平之后':'请放在展平之前';
    hint.classList.toggle('invalid',!!nearest&&!valid);
  }
  function scroll(){
    if(!drag?.ghost||!host.isConnected)return;
    const box=canvas.getBoundingClientRect();
    const {x,y}=drag;
    if(x>=box.left&&x<=box.right&&y>=box.top&&y<=box.bottom){
      const delta=y<box.top+42?-9:y>box.bottom-42?9:0;
      const dx=x<box.left+28?-8:x>box.right-28?8:0;
      if(delta||dx){canvas.scrollBy(dx,delta);locate();}
    }
    frame=requestAnimationFrame(scroll);
  }
  function finish(event){
    if(!drag||event?.pointerId!=null&&event.pointerId!==drag.id)return;
    if(drag.ghost&&event?.type==='pointerup'){
      drag.x=event.clientX;drag.y=event.clientY;
      locate();
    }
    const {source,ghost,nearest,message,invalid,id,type,from,slot,start,mode}=drag;
    drag=null;
    cancelAnimationFrame(frame);
    window.removeEventListener('blur',finish);
    window.removeEventListener('hashchange',finish);
    window.removeEventListener('keydown',escapeDrag);
    if(source.hasPointerCapture(id))source.releasePointerCapture(id);
    if(!ghost)return;
    flow.querySelector('.wire-preview')?.setAttribute('d','');
    source.classList.remove('moving');
    host.classList.remove('dragging');
    nearest?.classList.remove('target','blocked');
    ghost.remove();
    hint.textContent=message;
    hint.classList.toggle('invalid',invalid);
    suppressClick=true;
    if(event?.type==='pointerup'&&slot!=null)drop(type,from,slot,start,mode);
  }
  function escapeDrag(event){
    if(event.key==='Escape'){event.preventDefault();finish();}
  }
  function cancelPending(){
    if(!pending)return;
    pending.port.classList.remove('armed');
    hint.textContent=pending.message;
    pending=null;
  }
  host.addEventListener('click',event=>{
    if(event.defaultPrevented)return;
    const port=event.target.closest('[data-port]');
    if(port){
      const same=pending?.port===port;
      cancelPending();
      if(!same){
        pending={port,start:Number(port.dataset.port),message:hint.textContent};
        port.classList.add('armed');
        hint.textContent='点击要合并的下游层，按 Esc 取消';
      }
    }else if(pending){
      const target=event.target.closest('[data-layer]'),{start}=pending;
      cancelPending();
      if(!target)return;
      event.stopPropagation();
      const end=Number(target.dataset.layer)+1,result=connection(start,end);
      if(result.error)toast(result.error);
      else drop('merge',null,end,start,result.mode);
    }
  },true);
  host.addEventListener('keydown',event=>{if(event.key==='Escape')cancelPending();});
  host.onpointerdown=event=>{
    suppressClick=false;
    const source=event.target.closest('.design-parts button,[data-layer],[data-port]');
    if(!source||source.disabled||drag||event.button!==0||!event.isPrimary)return;
    const from=source.dataset.layer==null?null:Number(source.dataset.layer);
    const start=source.dataset.port==null?null:Number(source.dataset.port);
    const type=start==null?source.closest('[data-kind]').dataset.kind:'merge';
    drag={source,from,type,start,id:event.pointerId,startX:event.clientX,startY:event.clientY,
      message:hint.textContent,invalid:hint.classList.contains('invalid')};
    source.setPointerCapture(drag.id);
    window.addEventListener('blur',finish);
    window.addEventListener('hashchange',finish);
    window.addEventListener('keydown',escapeDrag);
  };
  host.onpointermove=event=>{
    if(!drag||drag.id!==event.pointerId)return;
    drag.x=event.clientX;drag.y=event.clientY;
    if(!drag.ghost){
      if(Math.hypot(drag.x-drag.startX,drag.y-drag.startY)<5)return;
      cancelPending();
      drag.ghost=document.createElement('div');
      drag.ghost.className='design-ghost';
      drag.ghost.textContent=layerTitles[drag.type]+'层';
      host.append(drag.ghost);
      drag.source.classList.add('moving');
      host.classList.add('dragging');
      frame=requestAnimationFrame(scroll);
    }
    locate();
  };
  host.onpointerup=host.onpointercancel=host.onlostpointercapture=finish;
  return ()=>finish();
}
