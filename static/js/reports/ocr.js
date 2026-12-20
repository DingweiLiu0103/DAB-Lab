function isOcrReport(report){
  return !!report?.groups?.length && report.groups.every(g=>g.grading_kind==='invoice' && g.protocol!=='invoice-zh-v1');
}
// The exported report stays aggregate-only. Sample records live on the current page.
async function ocrTrialsFor(runs){
  const snapshots=await Promise.all(runs.map(e=>api('/api/experiments/'+encodeURIComponent(e.id))));
  return snapshots.flatMap(e=>{
    const ocrPrompt=savedOcrPrompt(e.manifest);
    return e.results.map(r=>({...r,ocrPrompt,ocrLabel:r.model_name+thinkingSuffix(e.config)+(runs.length>1?' · '+(e.batch_name||e.name):'')}));
  });
}
function ocrChart(report){
  const panels=benchmarkPanels(report,[]);
  const panel=panels[reportView.chartIndex]||panels[0];
  if(!panel)return '';
  const series=panel.series;
  const keys=[...new Set(series.flatMap(s=>Object.keys(s.model.invoice_fields||{})))];
  if(!keys.length)return '';
  const options=panels.map((p,i)=>`<option value="${i}" ${p===panel?'selected':''}>${i+1}. ${esc(p.title)}</option>`).join('');
  const legend=series.map(s=>s.label).join(' / ');
  const pad=Math.min(230,Math.max(0,...keys.map(k=>(Array.from(k).length-4)*17)));
  const w=920+pad,left=(series.length>1?154:116)+pad,span=718+pad-left,line=series.length>1?31:43;
  const top=32,step=series.length*line+12,base=top+step*keys.length,h=base+40;
  const ticks=[0,25,50,75,100].map(n=>{
    const x=left+span*n/100;
    return `<path d="M${x} ${top}V${base}" stroke="#d9d9d9"/><text x="${x}" y="${base+24}" text-anchor="middle" fill="#555">${n}%</text>`;
  }).join('');
  const bars=keys.map((key,j)=>{
    const y=top+j*step+6;
    return `<text x="${left-(series.length>1?39:16)}" y="${y+series.length*line/2+5}" text-anchor="end"><title>${esc(key)}</title>${esc(Array.from(key).length>17?Array.from(key).slice(0,16).join('')+'…':key)}</text>`+series.map(({model,label},i)=>{
      const f=model.invoice_fields?.[key],rate=f?.scored?f.passed/f.scored:null;
      const cy=y+i*line+line/2;
      const name=series.length>1?String(i+1):'';
      const score=rate==null?'—':pct(rate);
      const count=f?.scored?f.passed+' / '+f.scored:'未评分';
      const tip=[label,key,score,count].join(' · ');
      return `<g role="img" aria-label="${esc(tip)}"><title>${esc(tip)}</title>
        ${series.length>1?`<text x="${left-5}" y="${cy+5}" font-size="13" text-anchor="end">${name}</text>`:''}
        <rect x="${left}" y="${cy-9}" width="${span}" height="18" fill="#eee"/>
        <rect x="${left}" y="${cy-9}" width="${span*(rate||0)}" height="18" fill="${['#30343a','#777','#999','#505050'][i%4]}"/>
        <text x="812" y="${cy+6}" text-anchor="end" font-weight="bold">${score}</text>
        <text x="908" y="${cy+6}" text-anchor="end">${count}</text></g>`;
    }).join('');
  }).join('');
  const names=series.length>1?series.map((s,i)=>(i+1)+' '+s.label).join('　'):legend;
  const compact=keys.map(key=>series.map(({model,label})=>{
    const f=model.invoice_fields?.[key];
    return `<div><span>${esc(key)}${series.length>1?' · '+esc(label):''}</span><span>${f?.scored?ocrRate(f.passed,f.scored):'未评分'}</span>
      ${f?.scored?`<progress aria-label="${esc(key)}" max="${f.scored}" value="${f.passed}"></progress>`:''}</div>`;
  }).join('')).join('');
  return `<section class="benchmark ocr-chart" aria-label="OCR 字段准确率">
    <div class="figure-tools"><h2>各字段识别准确率</h2>
      ${panels.length>1?`<select aria-label="选择对比组" id="chart-panel">${options}</select>`:''}
      <div class="figure-export"><span>导出</span><button data-action="figure-svg">SVG</button><button data-action="figure-png">PNG · 600 dpi</button><button data-action="figure-print">打印 / PDF</button></div>
    </div>
    <figure class="journal-figure"><div class="figure-sheet" tabindex="0" role="region" aria-label="各字段正确数和已评分数">
    <svg class="paper-plot" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="group" aria-label="OCR 字段准确率" font-family="${paperFonts}" font-size="17" fill="#222">
    <rect width="${w}" height="${h}" fill="white"/><text x="812" y="21" text-anchor="end" font-size="15">准确率</text>
    <text x="908" y="21" text-anchor="end" font-size="15">正确 / 评分</text>${ticks}${bars}</svg><div class="ocr-compact">${compact}</div></div>
    <figcaption><div>${esc(panel.pair?panel.title+' · '+names:names+thinkingSuffix(series[0].model))} · OCR 字段准确率${report.historical?' · 共同 '+report.groups[0].question_count+' 题'+(report.matched?'':'（条件有差异）'):''}${panel.partial?'（部分结果）':''}</div></figcaption></figure></section>`;
}
