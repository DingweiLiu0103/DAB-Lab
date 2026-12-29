// Slot numbers in a graph match the training plan, including the shared flatten boundary.
function branchExample(algorithm){
  const {conv,pool,dense}=layerDefaults;
  const join={type:'merge',skip:2,mode:'concat'};
  const residual={type:'merge',skip:1,mode:'add'};
  if(algorithm==='cnn')return [{...conv},{...conv,channels:8},{...conv,source:1,kernel:5,padding:2,channels:8},
    join,residual,{...pool},{...pool}];
  return [{...dense},{...dense,units:32},{...dense,source:1,units:32,activation:'gelu'},join,residual];
}

function tensorGlyph(node){
  const {side,width,type}=node;
  let marks='';
  if(type==='merge'){
    marks=`<path d="M8 9Q8 24 30 24M52 9Q52 24 30 24M30 24V48"/>
      <circle cx="30" cy="26" r="12"/><path d="M24 26H36${node.mode==='add'?'M30 20V32':'M24 22V30M36 22V30'}"/>`;
  }else if(type==='activation'){
    marks='<path d="M4 34H56M27 4V50M5 41C36 41 21 12 54 12" />';
  }else if(type==='dropout'||type==='channel'){
    for(let i=0;i<12;i++)marks+=`<circle cx="${12+12*(i%4)}" cy="${14+13*Math.floor(i/4)}" r="4" ${[1,6,8,11].includes(i)?'stroke-dasharray="2 2"':'class="tensor-patch"'}/>`;
  }else if(type==='norm'||type==='normalize'){
    marks='<path d="M5 44H55M5 43C24 43 19 9 30 9S36 43 55 43M30 9V44"/>';
  }else if(side>0){
    const edge=Math.min(35,10+4.2*Math.sqrt(side));
    const count=Math.min(6,1+Math.ceil(Math.log2(Math.max(1,width))/1.5));
    for(let i=0;i<count;i++){
      const x=30-edge/2+(i-(count-1)/2)*3.6,y=28-edge/2-(i-(count-1)/2)*2;
      marks+=`<g transform="translate(${x} ${y}) skewY(-12)"><rect width="${edge}" height="${edge}" rx="2"/>`;
      if(i===count-1){
        for(let k=1;k<4;k++)marks+=`<path opacity=".3" d="M${edge*k/4} 0v${edge}M0 ${edge*k/4}h${edge}"/>`;
        marks+=`<rect class="tensor-patch" x="${edge/4}" y="${edge/4}" width="${edge/2}" height="${edge/2}"/>`;
      }
      marks+='</g>';
    }
  }else if(type==='flatten'){
    marks=Array.from({length:11},(_,i)=>`<rect x="${5+i*4.6}" y="16" width="3" height="20" rx="1"/>`).join('');
  }else{
    const rows=n=>Array.from({length:n},(_,i)=>27+(i-(n-1)/2)*Math.min(13,43/Math.max(1,n-1)));
    const dots=rows(Math.max(1,Math.min(8,width>5?Math.round(Math.log2(width))+1:width||3)));
    const left=type==='input'?[]:rows(4);
    for(const y of left)for(const end of dots)marks+=`<path opacity=".35" d="M12 ${y}L46 ${end}"/>`;
    for(const y of left)marks+=`<circle cx="12" cy="${y}" r="3"/>`;
    for(const y of dots)marks+=`<circle class="tensor-patch" cx="${left.length?46:30}" cy="${y}" r="2.6"/>`;
  }
  return `<svg class="tensor-glyph" viewBox="0 0 60 54" aria-hidden="true">${marks}</svg>`;
}

function tensorGraph(nodes,selected,compact=false,horizontal=false){
  const rows=[],byId=new Map();
  for(const node of nodes){
    const depth=node.parents.length?1+Math.max(...node.parents.map(p=>byId.get(p).depth)):0;
    const item={node,depth};
    (rows[depth]??=[]).push(item);
    byId.set(node.id,item);
  }
  const cols=Math.max(...rows.map(row=>row.length));
  const longEdges=nodes.flatMap(n=>n.parents.filter(p=>byId.get(n.id).depth-byId.get(p).depth>1));
  const margin=longEdges.length?46+Math.min(60,longEdges.length*10):15;
  // Lay out by depth. Transpose paths and card positions for left-to-right flow.
  const step=horizontal?114:286,w=266,total=cols*step+margin*2;
  let height=14;
  for(const row of rows){
    const h=horizontal?w:row.some(r=>r.node.index!=null)?78:52;
    row.forEach((entry,i)=>Object.assign(entry,{x:total/2+(i-(row.length-1)/2)*step,y:height,h}));
    height+=h+(horizontal?56:34);
  }
  height-=horizontal?42:20;
  const width=horizontal?height:total,graphHeight=horizontal?total:height;
  const transpose=horizontal?'matrix(0 1 1 0 0 0)':'';
  let edges='',cards='',lane=0,slot=0,spatial=nodes.some(n=>n.type==='flatten');
  for(const {x,y,h,depth,node} of byId.values()){
    const {id,index,type,parents,cost,dimensions,label,info}=node;
    const active=index!=null&&selected===index;
    let gapX=x;
    parents.forEach((p,i)=>{
      const start=byId.get(p),sy=start.y+start.h;
      const end=x+(parents.length===2?(i? -21:21):0);
      const bypass=depth-start.depth>1;
      if(!i&&!bypass)gapX=(start.x+end)/2;
      const side=total-margin+18+(lane%6)*10;
      const d=bypass?`M${start.x} ${sy} v5 Q${start.x} ${sy+15} ${start.x+12} ${sy+15} H${side-10} Q${side} ${sy+15} ${side} ${sy+25}
        V${y-26} Q${side} ${y-16} ${side-10} ${y-16} H${end+10} Q${end} ${y-16} ${end} ${y-6} V${y}`:
        `M${start.x} ${sy} C${start.x} ${sy+24} ${end} ${y-24} ${end} ${y}`;
      if(bypass)lane++;
      edges+=`<g class="graph-edge ${bypass?'bypass':''} ${active||start.node.index===selected?'linked':''}">
        <path d="${d}"/><path d="M${end-4} ${y-7}l4 5 4-5"/></g>`;
    });
    if(parents.length&&!compact)cards+=`<g class="design-gap" data-slot="${slot}" data-spatial="${spatial}" data-after-flat="${parents[0]==='flat'}"
        tabindex="0" role="button" aria-label="插入组件" transform="${transpose} translate(${gapX} ${y-(horizontal?28:17)})">
      <rect x="-36" y="-12" width="72" height="24" rx="10"/><circle r="10"/><path d="M-4 0h8M0 -4v8"/></g>`;
    if(type==='flatten')spatial=false;
    if(index!=null)slot++;
    const name=type==='merge'?(node.mode==='add'?'相加':'拼接'):layerTitles[type];
    const tag=index!=null&&(!compact||selected!=null)?'button':'div';
    const attrs=tag==='div'?'':compact?`type="button" data-jump="${index}"`:`type="button" data-layer="${index}" aria-pressed="${active}"`;
    const port=!compact&&index!=null&&nodes.some(n=>n.index>index&&n.side===node.side)?
      `<button type="button" class="graph-port" data-port="${id}" title="从这里拖到后续层，创建跳连" aria-label="从第 ${id} 层创建跳连">+</button>`:'';
    const text=type==='merge'?info.split(' · ')[1]:info.split(' · 来自')[0];
    const count=node.width*(node.side||1)**2;
    const cardHeight=horizontal?78:h;
    cards+=`<foreignObject x="${(horizontal?y:x-w/2)-6}" y="${(horizontal?x-cardHeight/2:y)-5}" width="${w+12}" height="${cardHeight+10}">
      <div xmlns="http://www.w3.org/1999/xhtml" class="design-node ${active?'chosen':''}" data-kind="${type}" data-node="${id}">
        <${tag} class="tensor-body" ${attrs} title="${esc(name+' · '+info+' · '+dimensions)}">
          ${tensorGlyph(node)}
          <span class="tensor-text"><span><b>${index==null?'':String(index+1).padStart(2,'0')+' · '}${name}</b>
          <em>${esc(dimensions==='—'?'—':label)}</em></span>
          <span class="tensor-size">${dimensions==='—'||!count?'':fmt(count)+' 个元素'}</span>
          ${index!=null?`<small>${esc(text)}</small><small>${cost==null?'参数待定':fmt(cost)+' 参数'}</small>`:''}
          <span class="layer-shape">${esc(dimensions)}</span></span>
        </${tag}>${port}
      </div></foreignObject>`;
  }
  return `<svg class="tensor-graph" viewBox="0 0 ${width} ${graphHeight}" width="${width}" height="${graphHeight}" aria-label="网络数据流">
    <g transform="${transpose}">${edges}</g>${cards}<path class="wire-preview" d=""/></svg>`;
}
