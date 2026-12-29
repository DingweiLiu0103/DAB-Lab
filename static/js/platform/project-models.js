// Only server-grouped scores from the same data, split and metric share a ranking.
function projectModelBoard(t,btn,scope,groups){
  const info=t('同一数据、划分和指标内排序。仅列出通过 CPU 重载检查的分类和回归任务。保留的版本独立于训练记录。','Rankings use the same data, split and metric. Only classification and regression runs verified on CPU appear. Kept versions survive job deletion.');
  const render=(row,i)=>{
    const {id,proof,settings,retained,active,job}=row;
    const action=retained?btn('forget-model',t('取消保留','Forget version'),id):btn('keep-model',t('保留版本','Keep version'),id);
    const link=active?(scope.personal?btn('model-job',t('训练记录','Training record'),job):btn('detail',t('训练记录','Training record'),job)):t('原任务已删除','Job removed');
    const download=retained&&scope.permissions.includes('export')?`<a class="btn small" download href="/api/projects/${scope.id}/models/${id}">${t('下载模型','Download')}</a>`:'';
    const reproduce=row.reproduce?btn('repeat-model',t('复现配置','Reproduce'),id):
      retained&&row.source?btn('team-config',t('复用团队配置','Reuse team settings'),row.source+'-'+settings.algorithm):'';
    const serve=retained&&scope.permissions.includes('export')?btn('serve-model',t('预测与服务','Predictions and serving'),id):'';
    const facts=[
      [t('模型版本','Version'),id],[t('训练记录','Job'),job],
      [t('输入指纹','Input'),proof.data],[t('划分指纹','Split'),proof.split],
      [t('特征模式','Schema'),proof.schema],[t('处理方案','Preprocessing'),proof.processing],
      [t('训练代码','Code'),proof.code],[t('权重指纹','Weights'),proof.artifact],
      [t('训练环境','Runtime'),proof.image+' · '+JSON.stringify(proof.runtime)],
      [t('训练配置','Settings'),JSON.stringify(settings)]
    ];
    return `<details data-model-version="${id}"><summary>${i+1}. <b translate="no">${esc(row.name)}</b> · ${esc(settings.algorithm)}
      · ${modelNumber(row.score)} ${retained?' · '+t('已保留','Kept'):''}</summary>
      <p>${date(row.created*1000)} · ${t('划分种子','Split seed')} ${proof.seed??'—'} · ${proof.width} ${t('个特征','features')}
      · CPU ${t('重载预测行数','readback rows')} ${proof.cpu_rows}</p>
      <div class="project-line">${link}${row.manage?action:''}${download}${serve}${reproduce}</div>
      ${facts.map(([label,value])=>`<p>${label} <code translate="no">${esc(value)}</code></p>`).join('')}
    </details>`;
  };
  return '<p>'+info+'</p>'+groups.map(g=>`<section><h4>${g.metric==='accuracy'?t('准确率 ↓','Accuracy ↓'):'RMSE ↑'}
    · ${t('数据','Data')} ${esc(g.rows[0].proof.data.slice(0,10))} · ${t('划分','Split')} ${esc(g.rows[0].proof.split.slice(0,10))}</h4>
    ${g.rows.map(render).join('')}</section>`).join('');
}
