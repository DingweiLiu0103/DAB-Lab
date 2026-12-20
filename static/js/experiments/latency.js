// These limits are a local report view. Editing them never changes the sweep or sends a request.
const latencyDefaults={first:'3',full:'30',success:'99'};
const latencyChoices=new Map();
function levelDecision(r,cfg,limits){
  if(!r.status||r.status!=='completed'||r.success+r.failed!==r.total)return '未完成';
  if(cfg.requests_per_level==null)return '单批观察';
  if(r.total!==cfg.requests_per_level||r.width!==r.concurrency)return '条件不一致';
  if(r.success<20)return '成功样本不足';
  if(!Number.isFinite(r.peak)||r.peak<r.width)return '未达到目标并发';
  if(![r.p95_ms,r.p95_ttft_ms,r.success_rate].every(Number.isFinite))return '缺少样本';
  if(!limits)return '请检查阈值';
  const failures=[];
  if(r.success_rate*100<Number(limits.success))failures.push('成功率低');
  if(r.p95_ttft_ms>Number(limits.first)*1000)failures.push('首 Token 慢');
  if(r.p95_ms>Number(limits.full)*1000)failures.push('总耗时长');
  return failures.join('、')||'达标';
}
function recommendedLevel(e,series,limits){
  if(!limits||e.status!=='completed'||e.config.levels.length<2||e.config.requests_per_level==null||
    series.rows.some(r=>r.status!=='completed'||r.target!==series.target||r.total!==e.config.requests_per_level||
      r.success+r.failed!==r.total||r.width!==r.concurrency))return null;
  return series.rows.filter(r=>levelDecision(r,e.config,limits)==='达标').at(-1)||null;
}
function latencySummary(e,series,limits){
  if(!limits)return '<span class="bench-warning">两个延迟上限应为正数，成功率应在 0–100% 之间。</span>';
  if(e.status!=='completed')return '仅展示已测数据，完整结束后再评估并发档位。';
  if(e.config.requests_per_level==null)return '单批测试按档位改变请求数，仅观察延迟。复跑可选择「每档固定请求数」并至少测试两档。';
  if(e.config.levels.length<2)return '固定并发只展示该档的结果。需要比较至少两档才能给出建议。';
  return series.map(s=>{
    const best=recommendedLevel(e,s,limits);
    return `<div>${esc(s.label)}　<strong>${best?'建议 '+best.width+' 路':'暂无可推荐档位'}</strong>
      ${best?` · P95 首 Token ${benchNumber(best.p95_ttft_ms/1000,3)} 秒 · P95 总耗时 ${benchNumber(best.p95_ms/1000,3)} 秒 · 成功率 ${pct(best.success_rate)}`:' · 请检查样本量和表中各档结果'}</div>`;
  }).join('');
}
function latencyResults(e,series,limits){
  const headers=['并发数','成功 / 已返回','成功率','耗时 P50','耗时 P95','耗时 P99','首 Token P50','首 Token P95','首 Token P99','评估'];
  const table=series.map(s=>{
    const best=recommendedLevel(e,s,limits);
    return `<tbody><tr class="sweep-section"><th colspan="${headers.length}" scope="rowgroup">${esc(s.label)}</th></tr>
      ${s.rows.filter(r=>r.status).map(r=>{
        const cell=key=>'<td>'+benchNumber(Number.isFinite(r[key])?r[key]/1000:null,3)+'</td>';
        const decision=levelDecision(r,e.config,limits);
        return `<tr ${r===best?'class="sweep-active"':''}><th scope="row">${r.width}</th><td>${fmt(r.success)} / ${fmt(r.success+r.failed)}</td>
          <td>${pct(r.success_rate)}</td>${['p50_ms','p95_ms','p99_ms','p50_ttft_ms','p95_ttft_ms','p99_ttft_ms'].map(cell).join('')}
          <td>${r===best?'建议档位':decision}</td></tr>`;
      }).join('')}</tbody>`;
  }).join('');
  return `<div class="latency-summary" role="status">${latencySummary(e,series,limits)}</div>
    <div class="sweep-table" tabindex="0" role="region" aria-label="延迟分位数与成功率"><table>
    <caption><b>表 2</b>　成功请求的延迟分位数（秒）</caption>
    <thead><tr>${headers.map(k=>'<th scope="col">'+k+'</th>').join('')}</tr></thead>${table}</table></div>`;
}
function checkedLimits(values){
  const [a,b,c]=[values.first,values.full,values.success].map(Number);
  return a>0&&b>0&&values.success!==''&&c>=0&&c<=100&&[a,b,c].every(Number.isFinite)?values:null;
}
function latencyPanel(e,series){
  if(!e.results.some(r=>Number.isFinite(r.p50_ms))){
    return '<p class="helper">暂无完整的成功请求明细，无法统计延迟分位数和推荐并发数。</p>';
  }
  const limits=latencyChoices.get(e.id)||latencyDefaults;
  return `<section class="latency-panel">
    <h2>延迟与建议并发</h2>
    <div class="latency-controls">
      <label>P95 首 Token ≤ <input id="latency-first" type="number" min="0.001" step="any" value="${esc(limits.first)}"> 秒</label>
      <label>P95 总耗时 ≤ <input id="latency-full" type="number" min="0.001" step="any" value="${esc(limits.full)}"> 秒</label>
      <label>成功率 ≥ <input id="latency-success" type="number" min="0" max="100" step="any" value="${esc(limits.success)}"> %</label>
    </div>
    <div id="latency-results">${latencyResults(e,series,checkedLimits(limits))}</div>
    <div class="sweep-notes">
      <p>按上下文分别选出满足阈值的最高实测档位。要求每档固定请求数，推荐档实际达到目标并发且至少成功 20 次。修改阈值仅在本页重算。</p>
      <p>成功率按成功与失败的请求总数计算。分位数取成功耗时排序后的对应位置，向上取整。成功不足 100 次时 P99 为最大值，建议增加样本复测。</p>
    </div>
  </section>`;
}
function updateLatency(){
  if(detail?.grading_kind!=='benchmark')return;
  const limits=Object.fromEntries(['first','full','success'].map(k=>[k,$('#latency-'+k).value]));
  latencyChoices.set(detail.id,limits);
  $('#latency-results').innerHTML=latencyResults(detail,benchmarkSeries(detail),checkedLimits(limits));
}
