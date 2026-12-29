// Accessible tree editor. Each table output can feed several independent steps.
function bindProjectGraphs(root,t,project,{sources,flows,processor},current,publish){
  const host=root.querySelector('#project-graphs');
  if(!sources.length){host.innerHTML=t('请先保存项目表。','Save a project table first.');return;}
  const ops={input:['输入表','Input'],filter:['筛选','Filter'],select:['选列与改名','Select & rename'],
    aggregate:['分组汇总','Group by'],pivot:['透视','Pivot'],unpivot:['逆透视','Unpivot'],
    convert:['类型转换','Convert'],split:['拆列','Split column'],
    join:['按键关联','Join'],asof:['时点特征','Point-in-time features'],union:['纵向合并','Append'],derive:['派生列','Calculate'],deduplicate:['去重','Deduplicate'],output:['输出表','Output']};
  const methods={square:['平方','Square'],add:['相加','Add'],subtract:['相减','Subtract'],multiply:['相乘','Multiply'],
    divide:['相除','Divide'],year:['年份','Year'],month:['月份','Month']};
  const tests={eq:['等于','Equals'],ne:['不等于','Does not equal'],contains:['包含','Contains'],
    gt:['大于','Greater than'],ge:['大于等于','At least'],lt:['小于','Less than'],le:['小于等于','At most']};
  const binary=k=>['add','subtract','multiply','divide'].includes(k);
  const opt=(v,label,selected)=>'<option value="'+esc(v)+'" '+(selected?'selected':'')+'>'+esc(label)+'</option>';
  const button=(action,label,cls='')=>'<button type="button" class="btn small '+cls+'" data-graph="'+action+'">'+label+'</button>';
  const choose=(key,label,html)=>'<label>'+label+'<select name="'+key+'">'+html+'</select></label>';
  const box=(key,label,value)=>'<label>'+label+'<input name="'+key+'" value="'+esc(value)+'" maxlength="64"></label>';
  const source=n=>sources.find(s=>s.id===n.version);
  const display=s=>s.name+' · v'+s.revision;
  const base=()=>({id:'n1',op:'input',version:sources[0].id});
  let nodes=[base()],selected='n1',proof='',generation=0;
  const find=id=>nodes.find(n=>n.id===id);
  const outputs=()=>nodes.filter(n=>n.op==='output');
  const parent=n=>find(n.edge?.node);
  function columns(n){
    if(n.op==='input')return source(n)?.columns||[];
    if(n.op==='select')return n.columns.map(c=>Object.hasOwn(n.mapping,c)?n.mapping[c]:c);
    const before=columns(parent(n));
    if(n.op==='aggregate')return [...n.groups,n.name];
    if(n.op==='pivot')return [...n.groups,...n.levels.map(v=>n.name+'_'+v)];
    if(n.op==='unpivot')return [...before.filter(c=>!n.columns.includes(c)),n.label,n.name];
    if(n.op==='split')return before.flatMap(c=>c===n.column?n.names:[c]);
    if(n.op==='asof')return before.concat(n.features);
    if(n.op==='join')return before.concat(columns(find(n.other.node)).filter(c=>c!==n.right));
    return n.op==='derive'?[...before,n.name]:before;
  }
  function descendant(node,key){
    const pending=[node],seen=new Set();
    while(pending.length){
      const n=pending.pop();
      if(!n||seen.has(n))continue;
      if(n.id===key)return true;
      seen.add(n);
      pending.push(parent(n),find(n.other?.node));
    }
    return false;
  }
  host.innerHTML=`<div class="project-line"><label>${t('从已发布版本继续编辑','Edit a published version')}
    <select data-graph-history>${opt('','—')+flows.map((f,i)=>opt(i,f.names.join(' / ')+' · '+f.processor)).join('')}</select></label>
    ${button('new',t('新建流程','New flow'))}</div>
    <p class="helper">${t('选择节点后添加下游步骤。可从同一节点建立多条分支，每条分支都要连接输出表。','Select a node to add steps. Branch from any step and finish each branch with an output.')}</p>
    <div class="graph-canvas" tabindex="0"></div><div class="graph-tools" data-add-steps></div>
    <div class="graph-settings"></div><div class="graph-tools">
    ${button('step',t('预览所选节点','Preview node'))}${button('review',t('预览整个流程','Preview flow'),'primary')}</div>
    <div data-graph-result role="status"></div>`;
  const canvas=host.querySelector('.graph-canvas'),settings=host.querySelector('.graph-settings');
  const result=host.querySelector('[data-graph-result]'),history=host.querySelector('[data-graph-history]');
  const reset=()=>{generation++;proof='';result.replaceChildren();};
  const caption=n=>n.other?n.edge.node+' + '+n.other.node:n.op==='input'?display(source(n)):n.name||columns(n).join(', ');
  function branch(n){
    const next=nodes.filter(c=>parent(c)===n);
    return `<div class="graph-branch"><button type="button" class="graph-node" data-node="${esc(n.id)}"
       ${n.op==='output'?'data-output':n.op==='input'?'data-input':''} aria-pressed="${selected===n.id}">
       <b>${esc(n.id)}</b> · ${t(...ops[n.op])}<small>${esc(caption(n))}</small></button>
       ${next.length?'<div class="graph-children">'+next.map(branch).join('')+'</div>':''}</div>`;
  }
  function draw(){
    canvas.innerHTML=nodes.filter(n=>n.op==='input').map(branch).join('');
  }
  function render(focus=false){
    draw();
    const n=find(selected),before=parent(n),fields=before?columns(before):[];
    const field=(key,label)=>choose(key,label,fields.map(c=>opt(c,c,c===n[key])).join(''));
    const list=(key,label,items)=>choose(key,label,Object.entries(items).map(([k,v])=>opt(k,projectText(...v),k===n[key])).join(''));
    const extra=nodes.filter(a=>a!==n&&a.op!=='output');
    host.querySelector('[data-add-steps]').innerHTML=nodes.length<24?Object.keys(ops)
      .filter(k=>(n.op!=='output'||k==='input')&&(!['join','union'].includes(k)||extra.length)&&(k!=='asof'||extra.some(a=>a.op==='input'))).map(k=>button('add-'+k,'+ '+t(...ops[k]))).join(''):'';
    let html=before?choose('parent',t('上游节点','Upstream'),nodes.filter(a=>a.op!=='output'&&a.id!==n.other?.node&&!descendant(a,n.id))
      .map(a=>opt(a.id,a.id+' · '+caption(a),before===a)).join('')):'';
    if(n.other){
      const rhs=columns(find(n.other.node));
      html+=choose('other',t('第二路输入','Second input'),extra.filter(a=>a!==before&&!descendant(a,n.id)&&(n.op!=='asof'||a.op==='input'))
        .map(a=>opt(a.id,a.id+' · '+caption(a),a.id===n.other.node)).join(''));
      if(n.op==='asof'){
        const history=(key,label)=>choose(key,label,rhs.map(c=>opt(c,c,c===n[key])).join(''));
        html+=field('left',t('实体键','Entity'))+field('at',t('查询时点','As of'))+
          history('right',t('历史表实体键','History entity'))+history('event',t('业务时间','Event time'))+
          history('available',t('可用时间','Available at'))+
          list('missing',t('缺失时','Missing'),{empty:['留空','Keep empty'],reject:['报错','Reject']})+
          '<p class="helper">'+t('时间须带时区，如 2026-03-01T00:00:00Z。按勾选顺序追加特征，无拟合。','Use timestamps with zone, e.g. 2026-03-01T00:00:00Z. Check features in output order. No fitting.')+'</p>'+
          rhs.map((c,i)=>[n.right,n.event,n.available].includes(c)?'':'<label><input type="checkbox" data-feature="'+i+'" '+(n.features.includes(c)?'checked':'')+'>'+esc(c)+'</label>').join('');
      }
      if(n.op==='join')html+=field('left',t('左表键','Left key'))+
        choose('right',t('右表键','Right key'),rhs.map(c=>opt(c,c,c===n.right)).join(''))+
        list('cardinality',t('关联关系','Relationship'),{many_to_one:['多对一','Many to one'],one_to_many:['一对多','One to many']});
    }
    if(n.op==='input')html+=choose('version',t('固定输入版本','Pinned version'),sources.map(s=>opt(s.id,display(s),s.id===n.version)).join(''));
    const checks=(fieldName,caption)=>'<fieldset><legend>'+caption+'</legend>'+fields.map((c,i)=>
      '<label><input type="checkbox" data-group="'+fieldName+'" value="'+i+'" '+(n[fieldName].includes(c)?'checked':'')+'>'+esc(c)+'</label>').join('')+'</fieldset>';
    const entries=(key,label)=>'<label>'+label+'<textarea name="'+key+'" rows="3">'+esc(n[key].join('\n'))+'</textarea></label>';
    if(['aggregate','pivot'].includes(n.op)){
      html+=checks('groups',t('分组键','Group by'))+field('column',t('指标列','Measure'))+
        list('method',t('汇总方式','Aggregate'),{sum:['求和','Sum'],count:['非空计数','Nonempty count'],min:['最小值','Min'],max:['最大值','Max']})+
        box('name',t('结果列名或前缀','Result name or prefix'),n.name);
      if(n.op==='pivot')html+=field('category',t('透视列','Category'))+entries('levels',t('类别顺序，每行一个，最多 32 个','Ordered categories, one per line, up to 32'));
    }
    if(n.op==='unpivot')html+=checks('columns',t('转为行的列','Value columns'))+
      box('label',t('原列名存入','Label column'),n.label)+box('name',t('数值存入','Value column'),n.name);
    if(n.op==='convert')html+=field('column',t('转换列','Column'))+list('kind',t('目标格式','Convert to'),
      {integer:['整数','Integer'],decimal:['小数','Decimal'],utc:['UTC 时间','UTC timestamp']});
    if(n.op==='split')html+=field('column',t('拆分列','Column'))+box('separator',t('分隔符','Delimiter'),n.separator)+
      entries('names',t('列名，每行一个，最多 16 个','Names, one per line, up to 16'));
    if(n.op==='filter')html+=field('column',t('筛选列','Column'))+list('test',t('条件','Condition'),tests)+box('value',t('比较值','Value'),n.value);
    if(n.op==='derive')html+=field('left',t('左列','Left column'))+list('method',t('运算','Calculation'),methods)+
      (binary(n.method)?field('right',t('右列','Right column')):'')+box('name',t('派生列名','New column'),n.name);
    if(n.op==='output')html+=box('name',t('输出表名','Output name'),n.name);
    if(n.op==='select')html+='<div class="recipe-columns">'+fields.map((c,i)=>`<div>
      <label><input type="checkbox" data-keep="${i}" ${n.columns.includes(c)?'checked':''}>${esc(c)}</label>
      <input data-alias="${i}" aria-label="${esc(c)}" maxlength="80" value="${esc(n.mapping[c]??c)}"></div>`).join('')+'</div>';
    const leaf=!nodes.some(a=>parent(a)===n||a.other?.node===n.id);
    settings.innerHTML='<strong>'+esc(n.id)+' · '+t(...ops[n.op])+'</strong><div class="graph-tools">'+html+'</div>'+
      (leaf&&nodes.length>1?button('remove',t('移除节点','Remove node')):'');
    if(focus){
      const node=canvas.querySelector('[aria-pressed=true]');
      node.focus({preventScroll:true});
      node.scrollIntoView({block:'nearest',inline:'nearest'});
    }
  }
  settings.oninput=e=>{
    reset();
    const el=e.target,n=find(selected),before=parent(n);
    if(el.dataset.group){
      const fields=columns(before);
      n[el.dataset.group]=Array.from(settings.querySelectorAll('[data-group]:checked'),x=>fields[Number(x.value)]);
    }else if(['levels','names'].includes(el.name)){
      n[el.name]=el.value.split('\n').map(s=>s.trim()).filter(Boolean);
    }else if(el.hasAttribute('data-feature')){
      const c=columns(find(n.other.node))[Number(el.dataset.feature)];
      n.features=el.checked?[...n.features,c]:n.features.filter(x=>x!==c);
    }else if(n.op==='select'&&el.name!=='parent'){
      const fields=columns(before);
      const keep=Array.from(settings.querySelectorAll('[data-keep]:checked'),c=>Number(c.dataset.keep));
      n.columns=keep.map(i=>fields[i]);
      n.mapping=Object.fromEntries(keep.map(i=>[fields[i],settings.querySelector('[data-alias="'+i+'"]').value]));
    }else if(el.name==='other'){
      n.other.node=el.value;
      if(n.op==='join')n.right=columns(find(el.value))[0];
      if(n.op==='asof')historyFields(n,find(el.value));
    }else if(el.name==='parent'){
      n.edge.node=el.value;
      if(n.op==='join'||n.op==='asof')n.left=columns(find(el.value))[0];
      if(n.op==='asof')n.at=columns(find(el.value))[1]||n.left;
    }else if(el.name){
      n[el.name]=el.value;
      if(el.name==='method'&&n.op==='derive'){
        if(binary(n.method))n.right=columns(before)[1]||columns(before)[0]||'';
        else delete n.right;
      }
    }
    draw();
    if(n.op==='asof'&&['right','event','available'].includes(el.name)){
      n.features=n.features.filter(c=>![n.right,n.event,n.available].includes(c));
      render();
    }
    if(['method','version','parent','other'].includes(el.name))render();
  };
  history.onchange=()=>{
    reset();
    const f=flows[history.value];
    nodes=f?structuredClone(f.nodes):[base()];
    selected=nodes.find(n=>n.op==='input').id;
    render();
  };
  function historyFields(n,other){
    const [right,event=right,available=right]=columns(other);
    Object.assign(n,{right,event,available,features:[]});
  }
  function add(op){
    const before=find(selected),fields=columns(before);
    let i=1;
    while(find('n'+i))i++;
    const id='n'+i;
    const n=op==='input'?{...base(),id}:{id,op,edge:{node:selected,output:'table',input:'rows'}};
    if(op==='join'||op==='union'||op==='asof'){
      const other=nodes.find(a=>a!==before&&a.op!=='output'&&(op!=='asof'||a.op==='input'));
      if(op==='asof'){
        Object.assign(n,{calculation:'asof-v1',fit:'none',left:fields[0],at:fields[1]||fields[0],missing:'empty'});
        historyFields(n,other);
      }
      n.other={node:other.id,output:'table',input:'other'};
      if(op==='join')Object.assign(n,{left:fields[0],right:columns(other)[0],cardinality:'many_to_one'});
    }
    if(['aggregate','pivot'].includes(op))Object.assign(n,{groups:fields.slice(0,1),column:fields.at(-1)||'',method:'sum',name:'total'});
    if(op==='pivot')Object.assign(n,{category:fields[1]||'',levels:[]});
    if(op==='unpivot')Object.assign(n,{columns:fields.slice(1),label:'field',name:'value'});
    if(op==='convert')Object.assign(n,{column:fields[0]||'',kind:'decimal'});
    if(op==='split')Object.assign(n,{column:fields[0]||'',separator:'|',names:['part1','part2']});
    if(op==='select')Object.assign(n,{columns:fields,mapping:{}});
    if(op==='filter')Object.assign(n,{column:fields[0]||'',test:'eq',value:''});
    if(op==='derive')Object.assign(n,{method:'square',left:fields[0]||'',name:'value_'+id});
    if(op==='output')n.name=projectText('输出表 ','Output ')+id;
    nodes.push(n);
    selected=id;
    reset();
    render(true);
  }
  const body=()=>({project_id:project.id,revision:project.revision,processor,nodes});
  async function review(one){
    reset();
    const stamp=generation;
    result.innerHTML=t('正在核对…','Checking…');
    try{
      const data=await api('/api/projects/graphs/review',{...body(),...(one?{step:selected}:{})});
      if(!host.isConnected||generation!==stamp||!await current()||generation!==stamp)return;
      result.innerHTML=data.steps.map(s=>'<div class="project-row"><strong>'+esc(s.id)+' · '+t(...ops[find(s.id).op])+'</strong><div>'+
        s.rows+' '+t('行','rows')+' · '+s.columns.length+' '+t('列','columns')+'<br>'+esc(s.columns.join(' · '))+
        (s.metrics?.lineage?'<br>'+s.metrics.input+' → '+s.rows+' · '+t('空值','Missing')+' '+s.metrics.missing+
          '<br>'+Object.entries(s.metrics.lineage).map(([field,parents])=>esc(field+' ← '+parents.join(', '))).join('<br>'):
          s.metrics?'<br>'+s.metrics.left+' + '+s.metrics.right+' → '+s.rows+
          (s.metrics.definition?' · asof-v1 · '+t('无拟合 · 未匹配','No fit · unmatched')+' '+s.metrics.unmatched+' · '+esc(s.metrics.definition):'')+
          ('duplicates' in s.metrics?' · '+t('重复键','Duplicate keys')+' '+s.metrics.duplicates+' · '+t('未匹配','Unmatched')+' '+s.metrics.unmatched:''):'')+
        (s.added.length?'<br>+ '+esc(s.added.join(', ')):'')+(s.dropped.length?'<br>− '+esc(s.dropped.join(', ')):'')+'</div></div>').join('');
      if(data.proof&&!one){
        proof=data.proof;
        result.innerHTML+='<p>'+esc(outputs().map(n=>n.name).join(' / '))+' · '+esc(processor)+'</p>'+
          button('publish',t('发布全部输出','Publish all outputs'),'primary');
      }
      result.scrollIntoView({block:'nearest'});
    }catch(error){
      if(generation!==stamp)return;
      const key=nodes.find(n=>error.message.startsWith(n.id+' ·'));
      result.innerHTML='<p role="alert">'+t(error.message,(key?key.id+' · ':'')+'Check node types, input columns and output connections.')+'</p>';
    }
  }
  host.onclick=event=>{
    const el=event.target.closest('[data-graph],[data-node]');
    if(!el)return;
    if(el.dataset.node){selected=el.dataset.node;render(true);return;}
    const op=el.dataset.graph;
    if(op.startsWith('add-'))return add(op.slice(4));
    if(op==='new'){history.value='';history.onchange();return;}
    if(op==='remove'){
      const previous=parent(find(selected));
      nodes=nodes.filter(n=>n.id!==selected);
      selected=(previous||nodes[0]).id;
      reset();
      render(true);
    }
    if(op==='step'||op==='review')review(op==='step');
    if(op==='publish'&&proof&&confirm(project.name+' · '+outputs().map(n=>n.name).join(' / ')+'\n'+
      projectText('将全部输出保存为项目版本？','Save every output as a project version?'))){
      publish({...body(),proof,confirmed:true});
    }
  };
  render();
}
