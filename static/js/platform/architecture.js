const layerTitles={dense:'全连接',conv:'卷积',pool:'池化',merge:'合并',flatten:'展平',input:'输入',output:'分类输出',
  separable:'可分离卷积',global:'全局池化',activation:'激活函数',norm:'层归一化',normalize:'L2 归一化',dropout:'Dropout',channel:'通道丢弃'};
const layerActivations={relu:'ReLU',gelu:'GELU',tanh:'Tanh',sigmoid:'Sigmoid',leaky_relu:'Leaky ReLU',elu:'ELU',silu:'SiLU'};
const convolution=type=>type==='conv'||type==='separable';
const spatialLayer=type=>convolution(type)||['pool','global','channel'].includes(type);
const layerDefaults={
  dense:{type:'dense',units:64,activation:'relu',dropout:0},
  conv:{type:'conv',channels:16,kernel:3,stride:1,padding:1,activation:'relu',dropout:0},
  pool:{type:'pool',mode:'max',size:2,stride:2},
  global:{type:'global',mode:'avg'},activation:{type:'activation',activation:'gelu'},
  norm:{type:'norm'},normalize:{type:'normalize'},dropout:{type:'dropout',dropout:20},channel:{type:'channel',dropout:20}
};
layerDefaults.separable={...layerDefaults.conv,type:'separable'};
function initialLayers(algorithm){
  const {dense,conv,pool}=layerDefaults;
  if(algorithm==='mlp')return [{...dense},{...dense,units:32}];
  if(algorithm==='cnn')return [{...conv},{...pool},{...conv,channels:32},{...pool}];
  return [];
}

// Layer references are one-based. Zero is the input. Both sides share one automatic flatten boundary.
function networkPreview({algorithm,layers,source},validation){
  const sample=source==='sample',vision=algorithm==='cnn';
  const classes=sample?2:validation?.classes.length;
  const nodes=[],slots=[],consumed=new Set();
  let floor=0,params=0,volume=0,error='',invalidIndex=null;
  const shape=(width,side)=>side?[width??'?',side,side].join(' × '):String(width??'特征数');
  function add(id,type,info,width,side,parents,cost=0,index=null){
    const label=type==='output'?String(width??'类别数'):shape(width,side);
    const inputs=parents.map(p=>p.label).join(' 与 ');
    const dimensions=error?'—':inputs?inputs+' → '+label:label;
    const node={id,type,info,width,side,parents:parents.map(p=>p.id),index,cost,dimensions,label,mode:layers[index]?.mode};
    nodes.push(node);
    params+=cost??0;
    return node;
  }
  slots.push(add(0,'input',vision?'RGB':'数值特征',vision?3:sample?4:validation?.features,vision?32:0,[]));
  function flatten(){
    if(!vision||floor||nodes.some(n=>n.type==='flatten'))return;
    floor=slots.length-1;
    const parent=slots[floor];
    slots[floor]=add('flat','flatten','自动',parent.width*parent.side**2,0,[parent]);
  }
  function fail(index,reason){
    if(error)return;
    invalidIndex=index;
    error=`第 ${index+1} 层${reason}`;
  }
  layers.forEach((layer,index)=>{
    const {type,units,channels,kernel,padding,stride,size,mode,activation,dropout}=layer;
    if(type==='dense')flatten();
    const source=layer.source??index;
    if(source<floor||source>index)fail(index,'输入必须选自同一阶段的上游层');
    const parent=slots[source]??slots[index],parents=[parent];
    consumed.add(source);
    let {width,side}=parent,cost=0,info='';
    const check=(value,label,min,max)=>{
      if(!Number.isInteger(value)||value<min||value>max)fail(index,`的${label}应为 ${min}–${max} 的整数`);
    };
    if(spatialLayer(type)&&!side)fail(index,'卷积和池化应在展平前');
    if(dropout!==undefined)check(dropout,'丢弃率',0,90);
    if(type==='dense'||convolution(type)){
      info=(layerActivations[activation]??'无激活')+(dropout?' · Dropout '+dropout+'%':'');
    }
    if(type==='merge'){
      const other=slots[layer.skip];
      if(layer.skip<floor||layer.skip>=index||!other)fail(index,'需要两个不同的上游输入');
      else{
        consumed.add(layer.skip);
        parents.push(other);
        if(side!==other.side)fail(index,'合并前两路特征图的高和宽必须相同');
        if(mode==='add'){
          if(width!=null&&other.width!=null&&width!==other.width)fail(index,`相加维度不匹配（${width} 与 ${other.width}），请调整宽度或改为拼接`);
          width??=other.width;
        }else width=width==null||other.width==null?null:width+other.width;
      }
      const branch=layer.skip===floor?(floor?'展平输出':'输入'):'第 '+layer.skip+' 层';
      info=mode==='add'?`逐元素相加 · 第 ${index} 层 + ${branch}`:`拼接 · 第 ${index} 层、${branch}`;
    }else if(type==='dense'){
      check(units,'输出维度',1,1024);
      cost=width==null?null:(width+1)*units;
      width=units;
    }else if(type==='norm'){
      cost=width==null?null:2*width*(side||1)**2;
      info='LayerNorm';
    }else if(type==='normalize')info='L2 · dim 1';
    else if(type==='activation')info=layerActivations[activation];
    else if(type==='dropout'||type==='channel')info=(type==='channel'?'Dropout2d':'Dropout')+' · '+dropout+'%';
    else if(type==='global'){
      info=mode==='max'?'Global Max Pool':'Global Avg Pool';
      side=1;
    }else{
      if(convolution(type)){
        check(channels,'输出通道',1,128);
        check(padding,'填充',0,Math.floor(kernel/2));
        if(type==='separable'){
          cost=width*kernel**2+(width+1)*channels;
          volume+=width*(Math.floor((side+2*padding-kernel)/stride)+1)**2;
        }else cost=(width*kernel**2+1)*channels;
        width=channels;
        info=`${kernel}×${kernel} · 步幅 ${stride} · 填充 ${padding} · ${info}`;
      }else info=(mode==='max'?'最大':'平均')+` · ${size}×${size} · 步幅 ${stride}`;
      side=Math.floor((side+2*(padding??0)-(kernel??size))/stride)+1;
      if(side<1)fail(index,'输出尺寸过小，请缩小窗口或减少前面层的步幅');
    }
    if(layer.source!=null)info+=' · 来自 '+(source?'#'+source:'输入');
    volume+=(width??1)*(side||1)**2;
    if(volume>524288)fail(index,'后特征总量过大，请减少通道或增大步幅');
    slots.push(add(index+1,type,info,width,side,parents,cost,index));
  });
  for(let i=1;i<layers.length;i++)if(!consumed.has(i))fail(i-1,'没有连接到输出，请合并分支或删除该层');
  flatten();
  const parent=slots.at(-1);
  const cost=classes&&parent.width!=null?(parent.width+1)*classes:null;
  if(!error&&params+(cost??((parent.width??1)+1)*2)>4000000)error='参数量超过 400 万，请降低输出维度或在展平前增加池化';
  add('out','output','线性分类',classes,0,[parent],cost);
  const known=sample||classes&&(vision||validation.features);
  return {nodes,error,invalidIndex,summary:error?'请检查结构':known?fmt(params)+' 个参数':vision?'类别数由数据确定':'特征数与类别数由数据确定'};
}
// A schematic view. Exact widths appear below the marks, even when a column has thousands of units.
function networkDiagram(nodes,selected){
  if(nodes.some((n,i)=>n.type==='merge'||n.parents.length&&n.parents[0]!==nodes[i-1]?.id)){
    return tensorGraph(nodes,selected,true);
  }
  let links='',previous=[];
  const columns=nodes.map(({type,index,width,side,dimensions},i)=>{
    const x=i*80+40,invalid=dimensions==='—';
    const label=invalid?'—':width==null?(type==='input'?'特征数':'类别数'):
      side?`${width}×${side}×${side}`:String(width);
    let marks='',points=[];
    if(invalid||!width){
      marks=`<text x="0" y="42">${invalid?'—':'?'}</text>`;
    }else if(side){
      const size=10+Math.sqrt(side)*5,depth=Math.min(5,Math.ceil(Math.log2(width+1)));
      for(let j=0;j<depth;j++){
        const offset=(j-(depth-1)/2)*3;
        marks+=`<rect x="${offset-size/2}" y="${38-offset-size/2}" width="${size}" height="${size}" rx="3"/>`;
      }
    }else{
      const count=width<=5?width:Math.min(9,Math.round(Math.log2(width))+2);
      points=Array.from({length:count},(_,j)=>38+(j-(count-1)/2)*7.5);
      marks=points.map(y=>`<circle cx="0" cy="${y}" r="2.7"/>`).join('');
    }
    if(previous.length&&points.length){
      for(const a of previous)for(const b of points)links+=`M${x-80} ${a}L${x} ${b}`;
    }else if(i)links+=`M${x-50} 38h20m-4 -4l4 4-4 4`;
    previous=points;
    const jump=index!=null&&selected!=null?`data-jump="${index}"`:'';
    return `<g transform="translate(${x} 0)" class="map-${type} ${index===selected&&index!=null?'chosen':''}" ${jump}>
      <rect class="map-target" x="-38" y="1" width="76" height="99" rx="8"/>
      ${marks}<text y="92">${esc(label)}</text></g>`;
  });
  return `<svg aria-hidden="true" viewBox="0 0 ${nodes.length*80} 102" width="${nodes.length*80}" height="102">
    <path d="${links}"/>${columns.join('')}</svg>`;
}

const layerGlyph={input:'data',dense:'algorithms',conv:'stack',pool:'compute',merge:'designer',flatten:'jobs',output:'activity',
  separable:'model',global:'vision',activation:'activity',norm:'scheduler',normalize:'swap',dropout:'experiments',channel:'workbench'};
function networkNode(node,active=false,editable=false,canvas=false){
  const {type,index,info,dimensions}=node;
  const label=(index==null?'':String(index+1).padStart(2,'0')+' · ')+layerTitles[type];
  const content=`<span class="layer-glyph">${icon(layerGlyph[type])}</span>
    <span class="layer-name"><b>${label}</b><small>${esc(info)}</small></span>
    <span class="layer-shape">${esc(dimensions)}</span>`;
  if(!editable||index==null)return `<div class="layer-row">${content}</div>`;
  return `<button class="layer-row" type="button" data-layer="${index}" ${canvas?'aria-pressed':'aria-expanded'}="${active}">
    ${content}${icon(canvas?'grip':'edit')}</button>`;
}
function networkReport(config,validation){
  const layers=config.layers??initialLayers(config.algorithm);
  const {nodes,summary}=networkPreview({...config,layers},validation);
  return studioSection('网络结构',`<div class="network-map">${networkDiagram(nodes)}</div><div class="layer-flow">${nodes.map(n=>
    `<div class="layer-node" data-kind="${n.type}">${networkNode(n)}</div>`).join('')}</div>`,
    `<small>${summary}</small>`);
}

function canRemoveLayer(layers,index){
  return layers.length>1&&(!convolution(layers[index].type)||layers.filter(l=>convolution(l.type)).length>1);
}
function layerControls(layers,index,canvas=false){
  const current=layers[index],type=current.type;
  const numeric=(key,label,min,max)=>`<label class="field">${label}
    <input type="number" data-field="${key}" min="${min}" max="${max}" required value="${current[key]??''}"></label>`;
  const select=(key,label,options)=>`<label class="field">${label}
    <select data-field="${key}">${Object.entries(options).map(([v,name])=>
      `<option value="${v}" ${v===String(current[key]??index)?'selected':''}>${name}</option>`).join('')}</select></label>`;
  const steps={1:1,2:2,3:3,4:4};
  const fields=[];
  if(type==='dense')fields.push(numeric('units','输出维度',1,1024));
  if(convolution(type))fields.push(numeric('channels','输出通道',1,128),
    select('kernel','卷积核',{...steps,5:5,6:6,7:7}),select('stride','步幅',steps),
    select('padding','填充',Object.fromEntries(Array.from({length:1+Math.floor(current.kernel/2)},(_,i)=>[i,i]))));
  if(type==='pool'||type==='global')fields.push(select('mode','池化方式',{max:'最大',avg:'平均'}));
  if(type==='pool')fields.push(select('size','窗口',{2:2,3:3,4:4}),select('stride','步幅',steps));
  if(type==='merge')fields.push(select('mode','合并方式',{add:'逐元素相加',concat:'拼接'}));
  if('activation' in current)fields.push(select('activation','激活函数',type==='activation'?layerActivations:{...layerActivations,none:'无激活'}));
  if('dropout' in current)fields.push(numeric('dropout','丢弃率 (%)',0,90));
  const boundary=layers.some(l=>convolution(l.type))?layers.findIndex(l=>l.type==='dense'):-1;
  const floor=boundary>=0&&index>=boundary?boundary:0;
  const refs={};
  for(let i=floor;i<=index;i++)refs[i]=i===floor?(floor?'展平输出':'输入'):`${i} · ${layerTitles[layers[i-1].type]}`;
  if(type==='merge'){
    delete refs[index];
    fields.push(select('skip','分支来源',refs));
  }else if(index>floor||current.source!=null){
    fields.push(select('source','输入来源',refs));
  }
  const move=i=>layers[i]&&(boundary<0||(i<boundary)===(index<boundary));
  const remove=canRemoveLayer(layers,index);
  const button=(op,label,enabled)=>`<button type="button" class="btn small" data-op="${op}" ${enabled?'':'disabled'}>${label}</button>`;
  const slider=type!=='dense'&&!convolution(type)?'':`<label class="layer-slide">${convolution(type)?'输出通道':'输出维度'}
    <input type="range" class="layer-slider" aria-label="${convolution(type)?'调整输出通道':'调整输出维度'}"
    min="1" max="${convolution(type)?128:1024}" value="${current.units??current.channels??1}"></label>`;
  return `<div class="layer-edit"><div class="layer-fields">${fields.join('')}</div>${slider}
    <div class="layer-tools">${canvas&&type!=='merge'?button('fork','并行分支',layers.length<=10):''}
    ${button('up','↑ 上移',move(index-1))}${button('down','↓ 下移',move(index+1))}
    ${button('copy','复制',layers.length<12)}${button('remove','删除',remove)}</div></div>`;
}

// Keep explicit references attached to the same layers across reordering. The implicit path follows order.
function editTopology(layers,edit){
  const links=layers.flatMap(l=>['source','skip'].filter(key=>l[key]>0).map(key=>[l,key,layers[l[key]-1]]));
  edit();
  for(const [layer,key,parent] of links){
    if(!(key in layer))continue;
    const ref=layers.indexOf(parent)+1;
    if(ref)layer[key]=ref;
    else if(key==='source')delete layer.source;
    else layer.skip=Math.max(0,layers.indexOf(layer)-1);
  }
}

function setupNetwork(form,prior){
  const root=$('#train-network'),choice=$('#train-algorithm');
  const drafts={},parameterDrafts={};
  if(prior?.params)parameterDrafts[prior.algorithm]={...prior.params};
  if(prior?.layers)drafts[prior.algorithm]=structuredClone(prior.layers);
  let selected=0,designer=null,editing=null;
  const current=()=>drafts[choice.value]??=initialLayers(choice.value);
  const histories={};
  const historyForModel=()=>histories[choice.value]??={undo:[],redo:[]};
  const snapshot=()=>({layers:structuredClone(current()),selected});
  function remember(){
    const {undo,redo}=historyForModel();
    undo.push(snapshot());
    if(undo.length>60)undo.shift();
    redo.length=0;
  }
  function drop(type,from,slot,skip,mode){
    const layers=current();
    if(from==null&&layers.length>=12)return;
    if(from!=null&&(slot===from||slot===from+1))return;
    resetTrainingCheck(form);
    remember();
    editTopology(layers,()=>{
      const layer=from!=null?layers.splice(from,1)[0]:type==='merge'?{type,skip,mode}:{...layerDefaults[type]};
      selected=from!=null&&slot>from?slot-1:slot;
      const next=layers[selected];
      if(from==null&&type!=='merge'&&next?.source!=null){
        layer.source=next.source;
        delete next.source;
      }
      layers.splice(selected,0,layer);
    });
    draw();
    syncTrainingSubmit();
    if(designer)designer.reveal();
    else root.querySelector('[aria-expanded=true]')?.focus();
  }
  function draw(rebuild=true){
    const algorithm=choice.value;
    if(!trainingAlgorithms[algorithm].editable){
      form.network.error='';
      $('#layer-error').textContent='';
      if(rebuild)root.innerHTML=trainingParameterControls(algorithm,parameterDrafts[algorithm]);
      return;
    }
    const layers=current();
    const preview=networkPreview({algorithm,layers,source:$('#train-source').value});
    if(!preview.error&&state.training.worker&&!state.training.worker.extended_layers&&layers.some(l=>
      !['conv','pool','dense','merge'].includes(l.type)||['silu','elu','leaky_relu'].includes(l.activation))){
      preview.error='请先升级训练服务以支持新增网络组件';
    }
    const {nodes,summary,error,invalidIndex}=preview;
    $('#layer-error').textContent=error;
    form.network.error=error;
    if(rebuild)editing=null;
    if(designer){
      designer.render(preview,layers,selected,historyForModel(),rebuild);
      return;
    }
    const scroll=root.querySelector('.network-map')?.scrollLeft||0;
    if(rebuild){
      const toolbar=algorithm==='logistic'?
        '<button type="button" class="btn small" data-op="mlp">切换到多层感知机</button>':
        (algorithm==='cnn'?['conv','pool','dense']:['dense']).map(type=>
          `<button type="button" class="btn small" data-op="${type}" ${layers.length===12?'disabled':''}>
            ${icon('plus')}${layerTitles[type]}</button>`).join('');
      root.innerHTML=`<div class="studio-section-head"><h2>网络结构</h2><span id="layer-total"></span>
        ${studioLink('designer',layers.length?'拖拽编辑':'切换到 MLP 拖拽编辑','designer','btn small')}
        ${layers.length?`<button type="button" class="text-btn" data-op="reset">${icon('replay')} 恢复默认</button>`:''}</div>
        <div class="layer-tools">${toolbar}${layers.length?`<small>${layers.length} / 12 层</small>`:''}</div>
        <small class="layer-tip">${layers.length?'点击图中任一隐藏层编辑，下一层输入自动同步。':'逻辑回归只有一个分类层。切换到多层感知机可编辑隐藏层。'}
        ${algorithm==='cnn'?'图像维度按通道 × 高 × 宽显示。':''}</small>
        <div class="network-map"></div>
        <div class="layer-flow">${nodes.map(node=>{
          const active=selected===node.index;
          return `<div class="layer-node" data-kind="${node.type}">
            ${networkNode(node,active,true)}${active?layerControls(layers,selected):''}</div>`;
        }).join('')}</div>`;
    }else{
      root.querySelectorAll('.layer-row').forEach((row,i)=>{
        row.querySelector('.layer-shape').textContent=nodes[i].dimensions;
        row.querySelector('small').textContent=nodes[i].info;
      });
    }
    const map=root.querySelector('.network-map');
    map.innerHTML=networkDiagram(nodes,selected);
    map.scrollLeft=scroll;
    const active=map.querySelector('.chosen');
    if(active){
      const box=active.getBoundingClientRect(),bounds=map.getBoundingClientRect();
      if(box.right>bounds.right||box.left<bounds.left)map.scrollLeft+=box.left-bounds.left+(box.width-bounds.width)/2;
    }
    $('#layer-total').textContent=summary;
    root.querySelector('.layer-node.invalid')?.classList.remove('invalid');
    root.querySelector('.layer-error')?.remove();
    if(invalidIndex!=null){
      const node=root.querySelector(`[data-layer="${invalidIndex}"]`).parentElement;
      node.classList.add('invalid');
      node.insertAdjacentHTML('beforeend',`<div class="layer-error">${esc(error)}</div>`);
    }
  }
  form.network={current,resetSelection(){selected=0;draw();},update(){draw(false);},
    dispose(){designer?.dispose();},
    changeView(open){
      designer?.dispose();
      root.replaceChildren();
      designer=open?setupDesigner(root,choice,drop):null;
      if(selected<0)selected=0;
      if(open&&choice.value==='logistic'){
        const rate=$('#train-lr'),priorRate=rate.value;
        choice.value='mlp';
        choice.onchange();
        if(Number(priorRate)!==trainingAlgorithms.logistic.lr)rate.value=priorRate;
      }else draw();
      designer?.reveal();
    }
  };
  root.onfocusout=()=>{editing=null;};
  root.oninput=event=>{
    let control=event.target;
    if(control.dataset.param){
      const fields=parameterDrafts[choice.value]??={};
      fields[control.dataset.param]=control.value;
      return;
    }
    if(control.type==='range'){
      const number=root.querySelector('[data-field=units],[data-field=channels]');
      number.value=control.value;
      control=number;
    }
    const key=control.dataset.field;
    if(!key)return;
    if(editing!==event.target){remember();editing=event.target;}
    const layer=current()[selected];
    if(key==='units'||key==='channels')root.querySelector('.layer-slider').value=control.value||1;
    layer[key]=control.type==='number'?control.value===''?null:control.valueAsNumber:
      ['activation','mode'].includes(key)?control.value:Number(control.value);
    if(key==='source'&&layer.source===selected)delete layer.source;
    if(['kernel','source','skip'].includes(key)){
      if(key==='kernel')layer.padding=Math.min(layer.padding,Math.floor(layer.kernel/2));
      draw();
      root.querySelector(`[data-field=${key}]`)?.focus({preventScroll:true});
    }else draw(false);
    syncTrainingSubmit();
  };
  root.onclick=event=>{
    const button=event.target.closest('[data-op],[data-layer],[data-jump]');
    if(!button||button.disabled)return;
    const layers=current(),{op,layer,jump}=button.dataset;
    if(Object.hasOwn(layerDefaults,op)){
      const boundary=layers.findIndex(l=>l.type==='dense');
      drop(op,null,spatialLayer(op)&&boundary>=0?boundary:layers.length);
      return;
    }
    if(op)resetTrainingCheck(form);
    if(op==='undo'||op==='redo'){
      const stacks=historyForModel();
      if(!stacks[op].length)return;
      stacks[op==='undo'?'redo':'undo'].push(snapshot());
      const prior=stacks[op].pop();
      drafts[choice.value]=prior.layers;
      selected=Math.max(0,prior.selected);
    }else if(op&&op!=='mlp')remember();
    if(jump!=null){
      selected=Number(jump);
    }else if(layer!=null){
      selected=!designer&&selected===Number(layer)?-1:Number(layer);
    }else if(op==='mlp'){
      choice.value='mlp';
      choice.onchange();
      return;
    }else if(op==='reset'){
      drafts[choice.value]=initialLayers(choice.value);
      selected=0;
    }else if(op==='fork'){
      const layer=layers[selected];
      editTopology(layers,()=>layers.splice(selected+1,0,{...layer,source:layer.source??selected},
        {type:'merge',mode:'concat',skip:selected+1}));
      selected++;
    }else if(op==='example'){
      drafts[choice.value]=branchExample(choice.value);
      selected=1;
    }else if(op==='copy'){
      editTopology(layers,()=>layers.splice(selected+1,0,{...layers[selected]}));
      selected++;
    }else if(op==='remove'){
      editTopology(layers,()=>layers.splice(selected,1));
      selected=Math.min(selected,layers.length-1);
    }else if(op==='up'||op==='down'){
      const next=selected+(op==='up'?-1:1);
      editTopology(layers,()=>{[layers[selected],layers[next]]=[layers[next],layers[selected]];});
      selected=next;
    }
    draw();
    syncTrainingSubmit();
    if(designer){
      designer.reveal();
      return;
    }
    const target=root.querySelector('[aria-expanded=true]')||root.querySelector(`[data-layer="${layer}"]`);
    target?.focus({preventScroll:true});
    target?.parentElement.scrollIntoView({block:'nearest'});
  };
  draw();
}
