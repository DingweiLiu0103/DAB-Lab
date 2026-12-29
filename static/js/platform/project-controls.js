const fieldPolicies={
  mask:['替换为 •••','Mask as •••'],derive:['处理','Transform'],train:['训练','Train'],test:['测试','Test'],
  questions:['建题','Questions'],download:['下载','Download'],egress:['评测外发','Evaluation egress']
};
function projectPolicies(t,columns,policies){
  return `<details data-policies><summary>${t('字段用途与脱敏','Field usage and masking')}</summary>
    <p class="helper">${t('脱敏会在规范化时替换整列，原件仍保留。取消下载后不可复制该列到训练库或场景表。取消外发后不可用该列建题。','Masking replaces the whole normalized column. The original file is retained. Disabling downloads also excludes a column from training and scenario storage. Disabling egress excludes it from questions.')}</p>
    ${columns.map((c,i)=>{
      const rule=Object.hasOwn(policies,c)?policies[c]:{};
      return `<details data-policy="${i}"><summary>${esc(c)}</summary><div class="project-grants">
        ${Object.entries(fieldPolicies).map(([key,label])=>`<label><input type="checkbox" data-flag="${key}" ${(rule[key]??(key!=='mask'))?'checked':''}>${t(...label)}</label>`).join('')}
      </div></details>`;
    }).join('')}</details>`;
}

function readProjectPolicies(form,columns){
  const entries=[];
  for(const node of form.querySelectorAll('[data-policy]')){
    const rules=Array.from(node.querySelectorAll('[data-flag]')).filter(box=>box.checked===(box.dataset.flag==='mask'));
    if(rules.length)entries.push([columns[Number(node.dataset.policy)],Object.fromEntries(rules.map(box=>[box.dataset.flag,box.checked]))]);
  }
  return Object.fromEntries(entries);
}

function projectRetention(t,btn,info){
  const blocked=info.locks.length>0;
  const names={experiments:['实验报告','Experiment report'],datasets:['已发布题集','Published question set'],scenarios:['草稿','Draft'],dataset_plans:['训练或测试集','Training or test data'],
    jobs:['训练任务','Training job'],training_unavailable:['训练库不可用','Training storage unavailable']};
  const rows=Object.entries(info.policies).map(([column,rule])=>{
    const denied=Object.keys(fieldPolicies).filter(key=>rule[key]===false&&key!=='mask');
    return `<li>${esc(column)} · ${rule.mask?t('已脱敏','Masked'):''} ${denied.length?t('已禁用','Disabled')+' '+denied.map(k=>t(...fieldPolicies[k])).join(' · '):''}</li>`;
  }).join('');
  return `<h3>${t('用途与保留期限','Usage and retention')}</h3>
    <p>${esc(info.version.slice(0,12))} · ${info.expires?esc(new Date(info.expires*1000).toLocaleString(uiLocale())):t('未设到期时间','No expiry')}</p>
    ${rows?'<ul>'+rows+'</ul>':t('未添加字段限制','No additional restrictions')}
    <h3>${t('回收影响','Removal impact')}</h3>
    <p>${t('关联派生表','Derived versions')} · ${info.derived.length} · ${t('处理草稿','Recipe drafts')} · ${info.drafts} · ${t('知识库版本','Knowledge indexes')} · ${info.indexes.length} · ${t('RAG 报告','RAG reports')} · ${info.rag.length}</p>
    <ul>${info.derived.map(id=>`<li>${esc(id)}</li>`).join('')}${info.locks.map(([kind,id])=>`<li>${t(...names[kind])} · ${esc(id)}</li>`).join('')}</ul>
    ${blocked?t('仍有依赖，不能回收。','Dependent records prevent removal.'):btn('retire',t('回收此版本及关联派生表','Remove version and derived tables'),info.version,'danger')}
    ${btn('assets',t('返回版本目录','Back to versions'))}`;
}
