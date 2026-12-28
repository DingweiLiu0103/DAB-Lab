// A chart compares models within one protocol, or verified architecture pairs for one model.
function plotModels(group) {
  return group.models.map((m,i)=>{
    const peers=group.models.filter(a=>a.model===m.model && a.version===m.version);
    let label=m.model && peers.length===1?[m.model,m.version].filter(Boolean).join(' · '):modelLabel(m);
    if(peers.filter(a=>modelLabel(a)===modelLabel(m)).length>1)label+=' ('+(i+1)+')';
    return {model:m,label};
  });
}
function thinkingComparisons(report) {
  const models=report.groups.flatMap(g=>g.models);
  return (report.thinking_pairs||[]).map(pair=>{
    const find=id=>models.find(m=>m.experiment_id===id && m.model_id===pair.model_id);
    const off=find(pair.baseline_experiment_id), on=find(pair.candidate_experiment_id);
    if(!off || !on)return null;
    const protocol=arch[pair.architecture]||pair.architecture;
    const title=[modelLabel(off),protocol,'思考对比'].join(' · ');
    return {pair,title,protocol,series:[off,on].map(model=>({model,label:thinkingLabel(model)}))};
  }).filter(Boolean);
}
function thinkingTable({pair,series,protocol}) {
  const rows=series.map(({model:m,label})=>[
    `<a href="#experiments/${esc(m.experiment_id)}">${label}</a>`,pct(m.pass1),secondsText(m.avg_seconds),
    amountText(m.avg_tokens),amountText(m.avg_reasoning_tokens),moneyText(m.avg_cost),
    `${m.passed} / ${m.scored}`
  ]);
  const text=`开启后 Pass@1 变化 ${deltaText(pair.delta)} 个百分点 · ${pairButtons(pair)}`;
  const changes=[['平均耗时',pair.avg_seconds_delta,secondsText],['平均 Token',pair.avg_tokens_delta,amountText]]
    .filter(([,value])=>Number.isFinite(value))
    .map(([name,value,format])=>` · ${name} ${value>0?'+':''}${format(value)}`).join('');
  const evidence=pair.signals_consistent?'':' · 按请求分组，接口未提供完整的推理信号';
  return `<section class="panel thinking-comparison"><div class="panel-head">
    <h2>${esc(modelLabel(series[0].model))} · ${esc(protocol)} · 思考模式</h2>
    <small>${pair.paired_questions} 道配对题</small></div>
    ${reportTable(['请求模式','Pass@1','平均耗时','平均 Token','平均推理 Token','平均费用','通过 / 已评分'],rows)}
    <div class="table-foot">${text}${changes}${esc(evidence)}</div>
    </section>`;
}
function benchmarkPanels(report,families) {
  const panels=thinkingComparisons(report);
  const paired=new Set(panels.flatMap(p=>p.series.map(s=>s.model)));
  for(const g of report.groups) {
    if(g.models.length===1 && (paired.has(g.models[0]) || families.some(f=>f.variants.some(v=>v.group===g))))continue;
    const title=[(arch[g.architecture]||g.architecture)+thinkingSuffix(g),g.question_count+' 题'].join(' · ');
    const series=plotModels(g);
    if(!g.complete && series.length>1) {
      for(const s of series) panels.push({title:title+' · '+s.label,series:[s],partial:true});
    } else panels.push({title,series,partial:!g.complete});
  }
  for(const f of families) {
    panels.push({title:modelLabel(f.variants[0].model)+thinkingSuffix(f.variants[0].group)+' · 架构对比',
      series:f.variants.map(v=>({model:v.model,label:arch[v.group.architecture],architecture:v.group.architecture}))});
  }
  return panels;
}
function benchmarkColumns(series,dimension) {
  if(dimension==='overall') return [{label:'总分',scores:series.map(s=>s.model)}];
  const datasets=dimension==='datasets';
  const key=r=>datasets?r.id||r.name:r.name;
  const rows=series.map(s=>new Map((s.model[dimension]||[]).map(r=>[key(r),r])));
  const keys=new Set(rows.flatMap(m=>[...m.keys()]));
  const datasetNames=new Set(series.flatMap(s=>(s.model.datasets||[]).map(d=>shortDataset(d.name))));
  return [...keys].map(id=>{
    const scores=rows.map(m=>m.get(id));
    const name=scores.find(Boolean).name;
    return {label:datasets?shortDataset(name):name,scores};
  }).filter(c=>datasets || (!environmentTags.has(c.label) && !datasetNames.has(c.label)));
}
function shortDataset(name) {
  return String(name).replace(/^DAB · /,'').replace(/（官方 \d+ 题）$/,'');
}
// One self-contained SVG keeps tick labels, axes and grouped bars aligned on export.
const inks=[
  ['#426882','#a7c1d1'],['#487560','#b4cdbd'],['#a3643b','#e7c2a7'],
  ['#776288','#cdbfd9'],['#907334','#e1d2a5'],['#485459','#b0bbbe'],
  ['#954f5a','#dcb1b8'],['#435986','#a5b2d2']
];
const paperFonts="'Times New Roman',Times,SimSun,'Songti SC','Noto Serif CJK SC',serif";
function typeWidth(value,size) {
  return Array.from(String(value),c=>size*(
    /[^\x00-\x7f]/.test(c)?1.03:/[ilI., ']/.test(c)?.30:/[MW@]/.test(c)?.94:/[A-Z]/.test(c)?.72:.53
  )).reduce((a,b)=>a+b,0);
}
function figureLines(value,maxWidth,size) {
  const lines=[];
  let line='';
  for(const c of value) {
    if(line && typeWidth(line+c,size)>maxWidth){lines.push(line);line='';}
    line+=c;
  }
  return [...lines,line];
}
function seriesInk(item,index) {
  return inks[({single:0,react:1,plan:2}[item.architecture]??index)%inks.length];
}
function scrollLegend(series) {
  return `<div class="scroll-legend" aria-hidden="true">${series.map((item,i)=>{
    const [edge,fill]=seriesInk(item,i);
    return `<span><svg width="19" height="12" viewBox="0 0 19 12"><rect x=".5" y=".5" width="18" height="11" fill="${fill}" stroke="${edge}"/></svg>${esc(item.label)}</span>`;
  }).join('')}</div>`;
}
function paperPlot(series,columns,summary,partial,narrow=false) {
  const count=columns.length, n=series.length;
  const compact=narrow||count>8, labels=columns.map(c=>c.label);
  const scale=compact?14:17, left=72, right=24;
  const minGroup=narrow?n*39+11:n*(compact?43:50)+(compact?14:25);
  const graphWidth=Math.max(count*minGroup,narrow?358:count===1?570:count<4?740:count<8?860:1030);
  const step=graphWidth/count, w=graphWidth+left+right;
  const width=Math.min(count===1?69:49,(step*(n===1 ? .55 : narrow ? .91 : .78)-6*(n-1))/n);
  const pitch=width+Math.min(12,width*.22);
  const rotate=!narrow && labels.some(s=>typeWidth(s,scale)>step-12) && count>4;
  const labelLines=labels.map(name=>figureLines(name,rotate?210:step-12,scale));
  const depth=Math.max(...labelLines.map(lines=>rotate?
    Math.max(...lines.map(t=>typeWidth(t,scale)))*.68+lines.length*scale:lines.length*(scale+4)));
  const paint=i=>seriesInk(series[i],i);
  const mark=(x,y,i)=>`<rect x="${x}" y="${y}" width="24" height="13" fill="${paint(i)[1]}" stroke="${paint(i)[0]}" stroke-width="1.2"></rect>`;
  const rows=[{width:0,items:[]}];
  series.forEach((s,i)=>{
    let row=rows.at(-1);
    const size=Math.min(w-36,Math.ceil(typeWidth(s.label,17))+35);
    if(row.items.length && row.width+size+32>w-36){row={width:0,items:[]};rows.push(row);}
    if(row.items.length)row.width+=32;
    row.items.push({i,x:row.width,size});
    row.width+=size;
  });
  const legend=rows.map((r,j)=>r.items.map(({i,x,size})=>{
    const px=(w-r.width)/2+x,y=23+j*25,label=series[i].label;
    const fit=typeWidth(label,17)>size-34?`textLength="${size-34}" lengthAdjust="spacingAndGlyphs"`:'';
    return mark(px,y-12,i)+`<text x="${px+32}" y="${y}" ${fit}>${esc(label)}</text>`;
  }).join('')).join('');
  const top=rows.length*25+36, height=215, base=top+height;
  const h=base+Math.ceil(depth)+24;
  const tickY=v=>base-v*height/100;
  const ticks=[0,20,40,60,80,100].map(v=>{
    const y=tickY(v);
    return `${v?`<path d="M${left} ${y}h${graphWidth}" stroke="#c6cdd0" stroke-width=".9" stroke-dasharray="4 4"></path>`:''}
      <path d="M${left-5} ${y}h5" stroke="#202326"></path>
      <text x="${left-11}" y="${y+5}" text-anchor="end" font-size="16">${v}</text>`;
  }).join('');
  const blocks=columns.map((c,j)=>{
    const mid=left+step*(j+.5), lines=labelLines[j];
    const bars=series.map((s,i)=>{
      const r=c.scores[i], valid=Number.isFinite(r?.pass1) && r.scored>0;
      const value=valid?pct(r.pass1):'—', barHeight=valid?height*Math.min(1,Math.max(0,r.pass1)):0;
      const x=mid+(i-(n-1)/2)*pitch,y=base-barHeight;
      const tip=[c.label,s.label,valid?value+' · 通过 '+r.passed+' / '+r.scored+' · 计划 '+r.total:'未评分'].join(' · ');
      const [edge,fill]=paint(i);
      return `<g class="score-bar" role="img" aria-label="${esc(tip)}"><title>${esc(tip)}</title>
        <rect x="${x-pitch/2}" width="${pitch}" y="${top-24}" height="${height+24}" fill="transparent"></rect>
        ${barHeight?`<rect x="${x-width/2}" y="${y}" width="${width}" height="${barHeight}" stroke="${edge}" fill="${fill}" stroke-width="1.35"></rect>`:''}
        <text x="${x}" y="${y-8}" font-size="${compact?14:16}" text-anchor="middle">${valid?value.slice(0,-1):value}</text></g>`;
    }).join('');
    const label=lines.map((s,k)=>`<text y="${k*(scale+4)}" font-size="${scale}" text-anchor="${rotate?'end':'middle'}">${esc(s)}</text>`).join('');
    return bars+`<path d="M${mid} ${base}v5" stroke="#202326"></path><g transform="translate(${mid} ${base+(rotate?19:25)}) ${rotate?'rotate(-40)':''}">${label}</g>`;
  }).join('');
  const split=summary?`<path d="M${left+step} ${top-18}V${base}" stroke="#8f9da4" stroke-dasharray="6 4"></path>`:'';
  return `<svg class="paper-plot" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="group" aria-label="Pass@1 通过率${partial?'，部分结果':''}" font-family="${paperFonts}" font-size="17" fill="#161d22" stroke="none" stroke-width="1" stroke-linecap="butt" stroke-linejoin="miter">
    <rect width="${w}" height="${h}" fill="white"></rect>
    <g class="plot-legend">${legend}</g>${ticks}${split}${blocks}
    <path d="M${left} ${top-21}V${base}h${graphWidth}" stroke="#192228" stroke-width="1.4" fill="none"></path>
    <text transform="translate(19 ${top+height/2}) rotate(-90)" text-anchor="middle" font-size="18">Pass@1 (%)</text>
    </svg>`;
}
function benchmarkChart(report,families) {
  const panels=benchmarkPanels(report,families);
  const panel=panels[reportView.chartIndex]||panels[0];
  if(!panel?.series.length) return '';
  const {series,partial}=panel;
  const choices={overall:'总分',datasets:'数据集',tags:'能力'};
  const slices=Object.fromEntries(Object.keys(choices).map(key=>[key,benchmarkColumns(series,key)]));
  const suggested=slices.datasets.length>1?'datasets':!report.historical && slices.tags.length>1?'tags':'overall';
  const dim=slices[reportView.dimension]?.length?reportView.dimension:suggested;
  const columns=slices[dim].slice();
  const summary=dim!=='overall' && columns.length>1;
  if(summary)columns.unshift({...slices.overall[0],label:'Overall'});
  const controls=Object.keys(choices).filter(key=>key==='overall'||slices[key].length>0);
  const options=panels.map((p,i)=>`<option value="${i}" ${panel===p?'selected':''}>${i+1}. ${esc(p.title)}</option>`).join('');
  const model=series[0].model, byArch=Boolean(series[0].architecture);
  const byMode=Boolean(panel.pair);
  const name=report.historical?(report.matched?'同条件历史对比':'历史对比（条件有差异，仅供参考）'):byMode?(model.model||modelLabel(model))+' · '+panel.protocol:byArch?(model.model||modelLabel(model))+thinkingSuffix(model):panel.title.split(' · ')[0]+thinkingSuffix(model);
  const caption={overall:'总体通过率',datasets:'各数据集通过率',tags:'各能力标签通过率'}[dim];
  const detail={overall:'Overall Pass@1',datasets:'Pass@1 by dataset',tags:'Pass@1 by capability'}[dim];
  const scope=byMode?'不同思考模式下的':byArch?'不同架构下的':series.length>1?'不同模型的':'';
  const english=report.historical?' on '+report.groups[0].question_count+' shared questions'+(report.matched?'':' (different settings, descriptive only)'):byMode?' for '+(model.model||modelLabel(model))+' by requested thinking mode':byArch?' for '+name+' across agent architectures':series.length>1?' across models':' for '+series[0].label;
  const group=report.groups.find(g=>g.models.includes(model));
  const conflict=series.some(s=>s.model.thinking_conflict);
  const sample=report.historical?'（共同 '+group.question_count+' 题）':group?.question_count && group?.repeats?'（'+group.question_count+' 题，每题 '+group.repeats+' 次）':'';
  const selection=group?.question_scope;
  const label=selection?' · '+selection.label+' · '+selection.hints+' · '+(selection.commit||'').slice(0,12):'';
  const portable=(columns.length<=4 && series.length<=3) || (columns.length===5 && series.length<=2);
  const wide=columns.length*series.length>24;
  const total=model.total, scored=model.scored;
  const coverage=partial && Number.isFinite(total)?` · 已评分 ${scored} / ${total}`:'';
  return `<section class="benchmark" aria-label="基准得分柱状图">
    <div class="figure-tools">
      ${panels.length>1?`<select aria-label="选择对比组" id="chart-panel">${options}</select>`:''}
      <div class="figure-switch" role="group" aria-label="得分维度">${controls.map(k=>`<button type="button" data-action="chart-dimension" data-id="${k}" aria-pressed="${k===dim}">${choices[k]}</button>`).join('')}</div>
      <div class="figure-export" role="group" aria-label="导出基准图"><span>导出</span><button data-action="figure-svg">SVG</button><button data-action="figure-png">PNG · 600 dpi</button><button data-action="figure-print">打印 / PDF</button></div>
    </div>
    <figure class="journal-figure">
      <div class="figure-sheet ${wide?'wide':columns.length>8?'many':''}" tabindex="0" role="region" aria-label="基准图，可横向滚动">
        ${scrollLegend(series)}
        ${paperPlot(series,columns,summary,partial)}
        ${portable?'<div class="figure-narrow">'+paperPlot(series,columns,summary,partial,true)+'</div>':''}
      </div>
      <figcaption><div lang="zh-CN">图 1　${esc(name)} ${scope}${caption}${partial?'（部分结果'+coverage+'）':sample}${esc(label)}${conflict?' · 推理信号与请求不符':byMode&&!panel.pair.signals_consistent?' · 按请求模式统计，开关效果未确认':''}</div>
      <div lang="en">Fig. 1.　${esc(detail+english)}${partial?' — partial results':''}</div></figcaption>
      <button class="figure-zoom icon-button" type="button" data-action="figure-zoom" aria-label="放大图表" title="放大图表" aria-pressed="false">
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="7"></circle><path d="M15 15l6 6M6 10h8"></path><path class="zoom-plus" d="M10 6v8"></path></svg>
      </button>
    </figure>
  </section>`;
}
