// Render aggregate evidence only. The dictionary contains user-entered rules, never inferred examples.
function projectQuality(t,q){
  const types={text:['文本','Text'],integer:['整数','Integer'],date:['日期','Date'],number:['数值','Number']};
  const codes={missing:['缺失','Missing'],duplicate:['键重复','Duplicate key'],type:['类型不符','Wrong type'],
    enum:['枚举外取值','Outside enum'],future:['未来日期','Future date'],stale:['超过时效','Stale'],removed:['列已移除','Column removed']};
  const rows=Object.entries(q.columns).map(([name,c])=>{
    const r=Object.hasOwn(q.dictionary,name)?q.dictionary[name]:{};
    return `<tr><th>${esc(name)}</th><td>${t(...types[c.type])}</td><td>${fmt(c.missing)} · ${+(100*c.missing_rate).toFixed(3)}%</td>
      <td>${fmt(c.distinct)} ${r.unique?t('唯一键','Unique key'):''}</td><td>${c.age??'—'}</td>
      <td>${esc([r.definition,r.unit,r.owner].filter(Boolean).join(' · ')||'—')}</td>
      <td>${esc(r.enum?.join(', ')||'—')}</td></tr>`;
  }).join('');
  const changes=[['added','新增','Added'],['removed','移除','Removed'],['changed','类型变化','Type changes']]
    .map(([key,zh,en])=>q.changes[key].length?`<p>${t(zh,en)} · ${esc(q.changes[key].join(', '))}</p>`:'').join('');
  const issues=q.issues.map(i=>`<li>${i.level==='block'?t('阻断','Blocked'):t('警告','Warning')} · ${esc(i.column)}
    · ${t(...codes[i.code])} × ${fmt(i.count)} ${i.lines.length?t('行号','Rows')+' '+i.lines.join(', '):''}</li>`).join('');
  const downstream=q.affected?.map(a=>`<li>${esc(a.name)} · ${esc(a.version_id.slice(0,12))}</li>`).join('');
  return `<section data-quality><h3>${t('质量检查','Quality check')} · ${fmt(q.rows)} ${t('行','rows')} · ${esc(q.day)} UTC</h3>
    ${issues?`<ul class="note ${q.blocked?'error':'warn'}">${issues}</ul>`:t('未发现异常','No issues found')}
    ${changes}${downstream?`<h3>${t('上版受影响的下游','Affected downstream versions')}</h3><ul>${downstream}</ul>`:''}
    <div class="table-wrap" tabindex="0"><table><thead><tr><th>${t('字段','Field')}</th><th>${t('类型','Type')}</th>
    <th>${t('缺失','Missing')}</th><th>${t('不同值','Distinct')}</th><th>${t('距今天数','Age in days')}</th>
    <th>${t('定义、单位、责任人','Definition, unit, owner')}</th><th>${t('枚举','Allowed values')}</th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
}

function projectDictionary(t,columns,rules){
  const options=(items,value)=>items.map(([key,zh,en])=>`<option value="${key}" data-project-zh="${zh}" data-project-en="${en}" ${key===value?'selected':''}>${projectText(zh,en)}</option>`).join('');
  const types=[['auto','自动推断','Auto'],['text','文本','Text'],['integer','整数','Integer'],['number','数值','Number'],['date','日期','Date']];
  const field=(name,label,value,attributes='')=>`<label>${label}<input data-key="${name}" value="${esc(value??'')}" ${attributes}></label>`;
  return `<details data-dictionary><summary>${t('设置字段字典与质量规则','Edit dictionary and quality rules')}</summary>
    <p class="helper">${t('修改后请重新预览。日期使用 YYYY-MM-DD，时效按最新日期计算。','Preview again after editing. Use YYYY-MM-DD dates. Age is based on the latest date.')}</p>
    ${columns.map((c,index)=>{
      const r=Object.hasOwn(rules,c)?rules[c]:{};
      return `<details data-rule="${index}"><summary>${esc(c)}</summary><div class="project-line">
        <label>${t('类型','Type')}<select data-key="type">${options(types,r.type||'auto')}</select></label>
        <label>${t('异常处理','On violation')}<select data-key="level">${options([['warn','警告','Warn'],['block','阻断发布','Block publication']],r.level)}</select></label>
        ${field('definition',t('业务定义','Definition'),r.definition,'maxlength="300"')}
        ${field('unit',t('单位','Unit'),r.unit,'maxlength="40"')}
        ${field('owner',t('责任人','Owner'),r.owner,'maxlength="80"')}
        ${field('enum',t('枚举，以逗号分隔','Allowed values, comma-separated'),r.enum?.join(','))}
        ${field('max_missing',t('最大缺失率 %','Maximum missing %'),r.max_missing??100,'type="number" required min="0" max="100" step="any"')}
        ${field('max_age',t('日期时效上限，天','Date age limit in days'),r.max_age,'type="number" min="0" max="36500"')}
        <label><span><input type="checkbox" data-key="unique" ${r.unique?'checked':''}> ${t('非空唯一键','Unique, nonempty key')}</span></label>
      </div></details>`;
    }).join('')}</details>`;
}

function readProjectDictionary(form,columns){
  return Object.fromEntries(Array.from(form.querySelectorAll('[data-rule][data-edited]'),node=>{
    const rule=Object.fromEntries(Array.from(node.querySelectorAll('[data-key]'),el=>[el.dataset.key,
      el.type==='checkbox'?el.checked:el.type==='number'?(el.value===''?null:Number(el.value)):el.value.trim()]));
    rule.enum=rule.enum.split(/[,，]/).map(s=>s.trim()).filter(Boolean);
    return [columns[Number(node.dataset.rule)],rule];
  }));
}
