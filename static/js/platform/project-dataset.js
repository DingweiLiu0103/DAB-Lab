function projectQuestionForm(t,version,{columns,rows}){
  return `<form data-write="questions" autocomplete="off">
    <input type="hidden" name="source" value="${esc(version)}">
    <p class="helper">${t('来源版本','Source version')} · ${esc(version.slice(0,12))} · ${fmt(rows)} ${t('行','rows')}</p>
    <label class="field">${t('题集名称','Question set name')}<input required maxlength="80" name="name"></label>
    <label class="field">${t('场景说明','Scenario description')}<textarea required maxlength="4000" name="brief"></textarea></label>
    <fieldset><legend>${t('选择用于出题的列','Select columns for questions')}</legend><div class="project-grants">
      ${columns.map(k=>`<label><input name="columns" type="checkbox" value="${esc(k)}">${esc(k)}</label>`).join('')}
    </div></fieldset>
    <p class="helper">${t('仅所选列会进入本地场景表。最多 5,000 行、40 列，超限请先发布派生表。创建草稿不会调用模型。','Only selected columns enter the local table. Above 5,000 rows or 40 columns, publish a derived table first. Creating a draft makes no model calls.')}</p>
    <button class="btn primary" type="submit" disabled>${t('创建本地草稿','Create local draft')}</button>
  </form>`;
}

function projectDatasetForm(t,option,version,{columns,rows}){
  const fields=columns.map(k=>`<option value="${esc(k)}">${esc(k)}</option>`).join('');
  return `<form data-write="dataset" autocomplete="off">
    <input type="hidden" name="source" value="${esc(version)}">
    <p class="helper">${t('来源版本','Source version')} · ${esc(version.slice(0,12))} · ${fmt(rows)} ${t('行','rows')}</p>
    <label class="field">${t('数据集名称','Dataset name')}<input required maxlength="60" name="name"></label>
    <div class="project-line">
      <label>${t('用途','Purpose')}<select name="purpose" required>${option('','请选择','Choose a purpose')}${option('train','训练与选模','Training and model selection')}${option('test','仅限独立测试','External testing only')}</select></label>
      <label>${t('任务','Task')}<select name="task">${option('classification','分类','Classification')}${option('regression','回归','Regression')}</select></label>
    </div>
    <div class="project-line">
      <label>${t('目标列','Target')}<select name="target" required>${option('','请选择','Select a column')}${fields}</select></label>
      <label>${t('实体列','Entity')}<select name="group">${option('','按行划分','Split by row')}${fields}</select></label>
    </div>
    <fieldset><legend>${t('特征','Features')}</legend><div class="project-grants">
      ${columns.map(k=>`<label><input name="features" type="checkbox" value="${esc(k)}">${esc(k)}</label>`).join('')}
    </div></fieldset>
    <div class="project-line">
      <label>${t('数值特征分箱','Numeric feature binning')}<select name="binColumn">${option('','不分箱','No binning')}${fields}</select></label>
      <label>${t('分位数箱数','Quantile bins')}<input name="binCount" type="number" value="4" min="2" max="20"></label>
    </div>
    <p class="helper">${t('仅选择已勾选的数值特征。边界由每折训练行拟合，相同边界合并。独立测试沿用训练模型的边界。','Choose a selected numeric feature. Cut points use only the training fold. Ties merge and tests reuse the fitted cuts.')}</p>
    <div class="project-line">
      <label>${t('分区列','Partition')}<select name="partition">${option('','全部样本','All rows')}${fields}</select></label>
      <label>${t('等于','Equals')}<input name="value" maxlength="512"></label>
    </div>
    <p class="helper">${t('特征、目标、实体与分区分别使用不同列。独立测试集须与训练集的列配置一致，实体与样本互不重叠。','Use separate columns for each role. Match training columns for external tests and keep entities and samples separate.')}</p>
    <button class="btn primary" type="submit">${t('保存数据集','Save dataset')}</button>
  </form>`;
}
