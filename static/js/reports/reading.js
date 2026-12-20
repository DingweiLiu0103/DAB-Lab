// A view bookmark, never a saved report, trace, answer or selection for a paid replay.
let restoreReading=false;
function watchReading(){
  restoreReading=performance.getEntriesByType('navigation')[0]?.type==='reload';
  const save=()=>{
    if(!route.reportKey||route.demo||locking||!reportView.result)return;
    const {tab,dimension,chartIndex,review}=reportView;
    const tables=$$('#report-content .table-wrap').map(n=>[n.scrollLeft,n.scrollTop]);
    const expanded=$$('.selection-report details[data-preserve][open]').map(n=>n.dataset.preserve);
    rememberWork('reading',{key:route.reportKey,tab,dimension,chartIndex,tables,expanded,y:scrollY,
      review:review?{index:review.index,filter:review.filter,query:review.query.slice(0,500),reverse:review.reverse,field:review.field}:null});
  };
  window.addEventListener('pagehide',save);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)save();});
}
function readBookmark(){
  if(!restoreReading||!route.reportKey||!reportView.result)return;
  restoreReading=false;
  const saved=recallWork('reading');
  if(saved?.key!==route.reportKey||!Object.hasOwn(visibleTabs(),saved.tab))return;
  reportView.tab=saved.tab;
  if(['overall','datasets','tags'].includes(saved.dimension))reportView.dimension=saved.dimension;
  if(Number.isInteger(saved.chartIndex)&&saved.chartIndex>=0)reportView.chartIndex=saved.chartIndex;
  const review=saved.review;
  if(Number.isInteger(review?.index)){
    const panel=questionPanels(reportView.result)[review.index];
    if(panel){
      const allowed=Object.hasOwn(questionFilters,review.filter)||panel.prompts&&['broken','fixed'].includes(review.filter);
      reviewSelect(review.index,allowed?review.filter:'all');
      reportView.review.query=typeof review.query==='string'?review.query:'';
      reportView.review.reverse=!!(panel.b&&!panel.prompts&&review.reverse);
      if(panel.prompts&&typeof review.field==='string')reportView.review.field=review.field;
    }
  }
  return ()=>{
    if(saved.key!==route.reportKey)return;
    if(Array.isArray(saved.expanded)){
      for(const el of $$('.selection-report details[data-preserve]'))el.open=saved.expanded.includes(el.dataset.preserve);
    }
    $$('#report-content .table-wrap').forEach((el,i)=>{
      const offset=saved.tables?.[i];
      if(Array.isArray(offset)&&offset.every(Number.isFinite))el.scrollTo(offset[0],offset[1]);
    });
    const selected=$('.selection-report .tab[aria-selected=true]');
    if(selected)selected.parentElement.scrollLeft=Math.max(0,selected.offsetLeft-selected.parentElement.clientWidth/2);
    if(Number.isFinite(saved.y))window.scrollTo({top:saved.y,behavior:'instant'});
  };
}

function pairJump(g,p,filter){
  return [g.group_id,p.candidate_id,filter].join(':');
}
function reportPrimary(report,active){
  if(!report?.groups.length||active.length||route.history)return '';
  const panels=questionPanels(report);
  if(!panels.length)return '';
  const [panel]=panels;
  if(panels.length===1){
    const pair=panel.g.pairs?.find(p=>p.candidate_id===panel.b?.model_id);
    if(pair?.losses)return action('查看退步的 '+fmt(pair.losses)+' 题','q-jump',pairJump(panel.g,pair,'loss'),'btn primary');
    if(pair?.wins)return action('查看提升的 '+fmt(pair.wins)+' 题','q-jump',pairJump(panel.g,pair,'win'),'btn primary');
    if(!panel.b){
      const rows=reviewRows(panel,false);
      for(const [key,title] of [['errors','异常'],['wrong','错题'],['missing','未完整判分']]){
        const count=rows.filter(r=>r[key]).length;
        if(count)return action('查看'+title+' · '+fmt(count)+' 题','review-first',key,'btn primary');
      }
    }
  }
  return action(panel.b?'逐题对比':'逐题查看','review-first','all','btn primary');
}
// A raw number of correct answers only describes Pass@1 when a single
// dataset was scored once without missing answers or execution failures.
function directCounts(g){
  return !!g.complete&&g.repeats===1&&g.scope?.length===1&&g.question_count>0&&g.models.length>0&&g.models.every(m=>
    m.scored===g.question_count&&Number.isInteger(m.passed)&&m.questions?.length===g.question_count&&
    m.questions.every(q=>q.scores.length===1&&[0,1].includes(q.scores[0])&&!Object.keys(q.errors||{}).length)&&
    m.passed===m.questions.filter(q=>q.scores[0]===1).length);
}
function simpleScores(g,primary){
  const counts=directCounts(g),baseId=g.pairs?.[0]?.baseline_id;
  const metrics=g.models.map(m=>{
    const speed=m.avg_seconds==null?'耗时未知':'平均 '+secondsValue(m.avg_seconds)+' 秒';
    const price=m.cost==null?'费用未知':'总费用 '+moneyText(m.cost);
    const rate=m.pass1==null?'':`<progress max="1" value="${m.pass1}" aria-label="${esc(modelLabel(m))} 通过率"></progress>`;
    return `<li><div class="brief-line"><strong>${esc(modelLabel(m))}${m.model_id===baseId?'<small>基线</small>':''}</strong>
      <span>${counts?fmt(m.passed)+' / '+fmt(g.question_count)+' 题　':''}Pass@1 ${pct(m.pass1)}</span></div>
      ${rate}<span class="brief-usage">${speed} · ${price}</span></li>`;
  });
  const sample=g.question_count??g.models[0]?.questions?.length;
  const limits=[];
  if(!g.complete)limits.push('判分未完成，以下为临时结果');
  else if(g.scope?.length>1)limits.push('按数据集等权平均');
  if(!g.pairs?.length&&(sample<10||g.repeats<5))limits.push('仅反映本轮表现');
  const details=(g.pairs||[]).map(p=>{
    const candidate=g.models.find(m=>m.model_id===p.candidate_id);
    const baseline=g.models.find(m=>m.model_id===p.baseline_id);
    const delta=p.delta==null?'暂无可比得分':p.delta===0?'持平':
      (p.delta>0?'高':'低')+' '+(Math.abs(p.delta)*100).toFixed(1)+' 个百分点';
    const a=modelLabel(baseline||{name:p.baseline}),b=modelLabel(candidate||{name:p.candidate});
    const diff=counts&&baseline&&candidate?candidate.passed-baseline.passed:null;
    const summary=diff==null?`${b} 相比 ${a}，Pass@1 ${delta}`:diff===0?
      `${a} 和 ${b} 答对的题数相同`:`${b} 比 ${a} ${diff>0?'多':'少'}答对 ${fmt(Math.abs(diff))} 题`;
    const links=candidate?.questions?.length&&baseline?.questions?.length?
      [['win',p.wins,'提升'],['loss',p.losses,'退步']].filter(([key,count])=>count&&pairJump(g,p,key)!==primary).map(([key,n,title])=>
        action(title+' '+fmt(n)+' 题','q-jump',pairJump(g,p,key),'text-btn')).join(' '):'';
    return `<div class="brief-pair"><strong>${esc(summary)}</strong>${links}</div>`;
  });
  if(g.pairs?.length===1&&g.complete){
    const pair=g.pairs[0];
    if(pair.decision==='insufficient')limits.push(pair.small_sample?'样本不足，暂不能判断哪个模型更好':pair.reason||'证据不足');
    else if(pair.decision==='inconclusive')limits.push('差异尚不确定');
  }
  return `${details.join('')}<p class="brief-sample">${[sample==null?'':fmt(sample)+' 题',g.repeats?'每题 '+fmt(g.repeats)+' 次':'',...limits].filter(Boolean).map(esc).join(' · ')}</p>
    <ul class="brief-metrics">${metrics.join('')}</ul>`;
}
function reportBrief(report){
  const groups=report.groups.filter(g=>g.models.length);
  if(!groups.length)return '';
  const multiple=groups.length>1;
  const rows=groups.map((g,i)=>{
    const large=multiple||g.models.length>3;
    const title=`${i+1}. ${esc(arch[g.architecture]||g.architecture)}${esc(thinkingSuffix(g))} · ${fmt(g.models.length)} 个模型`;
    const pair=!multiple&&g.pairs?.length===1&&g.complete?g.pairs[0]:null;
    const block=simpleScores(g,pair&&pairJump(g,pair,pair.losses?'loss':'win'));
    return large?`<details data-preserve="score-${esc(route.reportKey)}-${i}"><summary>${title}</summary>${block}</details>`:block;
  });
  return `<section class="report-brief" aria-label="本次结果">${rows.join('')}</section>`;
}
