function bindProjectForecast(root,t,project,source,{columns},verify){
  const box=root.querySelector('#project-forecast');
  const options=columns.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('');
  const field=(key,label)=>`<label class="field">${label}<select name="${key}" required>
    <option value="">${t('请选择','Select a column')}</option>${options}</select></label>`;
  const count=(key,label,n,min,max)=>`<label class="field">${label}
    <input type="number" name="${key}" value="${n}" min="${min}" max="${max}" required></label>`;
  box.innerHTML=`<h3>${t('按日预测与滚动回测','Daily forecasts and rolling backtests')}</h3>
    <p class="helper">${t('每个实体每天一条记录，日期格式 YYYY-MM-DD。假设当天结束时数值已知。迟报或修订数据请先按当时可用版本处理。','One row per entity per day, dated YYYY-MM-DD. Values must be available at day end. Resolve late arrivals and revisions first.')}</p>
    <form id="forecast-form" autocomplete="off">
      <div class="project-line">${field('entity',t('实体','Entity'))}${field('day',t('日期','Date'))}${field('target',t('目标值','Target'))}</div>
      <div class="project-line">${count('lookback',t('回看天数','Lookback days'),7,2,90)}
        ${count('horizon',t('预测天数','Horizon days'),3,1,14)}${count('folds',t('回测次数','Backtests'),3,2,10)}</div>
      <p class="helper">${t('按实体和预测步分别拟合趋势与未来增量的关系，仅使用截止日已知的标签。','For each entity and lead, fit change against trend using only labels known at the cutoff.')}</p>
      <button type="submit" class="btn primary">${t('回测并预测','Backtest and forecast')}</button>
    </form><div id="forecast-result" role="status"></div>`;
  const form=box.querySelector('form'),result=box.querySelector('#forecast-result'),submit=form.querySelector('button');
  let revision=0;
  form.oninput=()=>{revision++;result.replaceChildren();};
  form.onsubmit=async event=>{
    event.preventDefault();event.stopPropagation();
    if(submit.disabled)return;
    const stamp=++revision;
    const body={...Object.fromEntries(new FormData(form)),project_id:project.id,revision:project.revision,source};
    for(const k of ['lookback','horizon','folds'])body[k]=Number(body[k]);
    result.textContent=t('正在逐窗回测…','Backtesting each window…');
    submit.disabled=true;
    try{
      const data=await api('/api/projects/forecast',body);
      if(!form.isConnected||stamp!==revision||!await verify()||stamp!==revision||!form.isConnected)return;
      const number=x=>x==null?'—':Number(x.toPrecision(6)).toString();
      const scores=data.scores.map(s=>`<div class="project-row">T + ${s.lead} · n = ${s.n} · MAE ${number(s.mae)} · RMSE ${number(s.rmse)}</div>`).join('');
      result.innerHTML=`<h3>${t('各步回测误差','Errors by lead')}</h3>${scores}
        <label class="field">${t('核对实体和窗口','Inspect entity and window')}
          <select id="forecast-window">${data.windows.map((w,i)=>`<option value="${i}">${esc(w.entity)} · ${w.origin} · ${w.future?t('未来预测','Forecast'):t('回测','Backtest')}</option>`).join('')}</select>
        </label><div id="forecast-detail"></div>`;
      const picker=result.querySelector('select');
      picker.value=String(body.folds);
      picker.onchange=()=>{
        const w=data.windows[Number(picker.value)];
        result.querySelector('#forecast-detail').innerHTML=`<p>${t('输入区间','Input')} ${w.input_start} → ${w.origin}</p>
          <p class="helper">${t('训练窗口数','Training windows')} ${w.samples} · ${t('最后训练时点','Last training origin')} ${w.last_train_origin} · ${t('标签截止','Labels through')} ${w.train_end} · ${t('跳过时点数','Purged origins')} ${w.gap}</p>
          ${w.steps.map(s=>`<div class="project-row"><b>${s.date}</b><span>${t('预测','Prediction')} ${number(s.prediction)}</span><span>${t('实际','Actual')} ${number(s.actual)}</span><span>${t('误差','Error')} ${number(s.error)}</span></div>`).join('')}`;
      };
      picker.onchange();
    }catch(e){if(stamp===revision)result.textContent=e.message;}
    finally{submit.disabled=false;}
  };
}
