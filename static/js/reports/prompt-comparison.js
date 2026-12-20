function promptFieldCounts(group){
  const [a,b]=group.models;
  const rows=reviewRows({a,b,g:group,history:true,prompts:true},false);
  return Object.keys(a.invoice_fields).map(field=>{
    let fixed=0,broken=0;
    for(const row of rows){
      const before=fieldMistakes(row.a,field),after=fieldMistakes(row.b,field);
      fixed+=before.filter(i=>!after.includes(i)).length;
      broken+=after.filter(i=>!before.includes(i)).length;
    }
    return {field,fixed,broken,a:a.invoice_fields[field],b:b.invoice_fields[field]};
  });
}
function reviewPromptChanges(field,filter='all'){
  const index=questionPanels(reportView.result).findIndex(p=>p.prompts);
  if(index<0)return;
  reviewSelect(index,filter);
  reportView.review.field=field;
  reportView.tab='questions';
  render();
  $('#report-tab-questions')?.scrollIntoView({block:'nearest'});
}
function promptPanel(data,clear){
  const [a,b]=data.group.models;
  const fields=promptFieldCounts(data.group);
  const rows=reviewRows({a,b,g:data.group,history:true,prompts:true},false);
  const turns=[['broken','新增错票'],['fixed','整票改对']].map(([key,label])=>{
    const count=rows.filter(row=>row[key]).length;
    const text=label+' '+count+' 份';
    return count?action(text,'prompt-turn',key,'text-btn'):`<span>${text}</span>`;
  }).join('');
  const detail=fields.map(row=>{
    const rate=f=>ocrRate(f.passed,f.scored);
    return [
      esc(row.field),rate(row.a),rate(row.b),deltaText(row.b.passed/row.b.scored-row.a.passed/row.a.scored),
      fmt(row.fixed),fmt(row.broken),
      row.fixed||row.broken?action('看变化','prompt-questions',row.field,'text-btn'):'—'
    ];
  });
  const cards=[a,b].map((m,i)=>{
    const f=ocrCounts(m);
    return `<section><h3>${i?'B · 当前提示词':'A · 历史提示词'}</h3>
      <a href="#experiments/${esc(m.experiment_id)}">${esc(m.experiment_name)}</a> · ${date(m.created_at)}
      <dl><div><dt>字段准确率</dt><dd>${ocrRate(f.passed,f.scored)}</dd></div>
        <div><dt>整票全对率</dt><dd>${ocrRate(m.passed,m.scored)}</dd></div>
        <div><dt>平均耗时</dt><dd>${secondsText(m.avg_seconds)}</dd></div>
        <div><dt>平均 Token</dt><dd>${amountText(m.avg_tokens)}</dd></div></dl>
      ${showOcrPrompt(m.ocr_prompt,'查看完整提示词','prompt-'+i)}</section>`;
  }).join('');
  return `<div class="history-context"><span><strong>${esc(modelLabel(b))}</strong> · 共同 ${data.common_count} / ${data.anchor_count} 份 · 每份 ${b.repeats} 次</span>
    <span>变化项 · ${esc(a.differences.join('、'))}</span>${clear}</div>
    <div class="prompt-turns">${turns}<small>按同票同次对照，任一次发生变化就计入。同一份票据可能同时出现在两项中。</small></div>
    <div class="prompt-pair">${cards}</div>
    <section class="panel"><div class="panel-head"><h2>字段变化</h2>${action('逐票对照','prompt-questions','','btn small')}</div>
    ${reportTable(['字段','A · 历史','B · 当前','差值（百分点）','错转对','对转错',''],detail,
      '差值为 B 减 A。按同一份票据、同一重复序号统计字段变化次数。')}
    ${reportWarnings(data.warnings||[])}</section>`;
}
