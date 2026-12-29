// A performance experiment keeps one model and one request count across all load levels.
const benchmarkLevels=[1,2,4,8,16,32,64,128];
function benchmarkRange(levels){
  return levels.length===1?levels[0]+' 路':levels[0]+'–'+levels.at(-1)+' 路 · '+levels.length+' 档';
}
function benchmarkForm(id,host=null,replay=null){
  const ready=state.models.filter(m=>m.has_key);
  const renderForm=html=>{
    if(host)host.innerHTML=html;
    else modal(replay?'复跑并发测试':'新建并发测试',html);
  };
  if(!ready.length){
    renderForm(empty('请先配置模型','保存后会自动回到并发测试。','<button type="button" class="btn primary" data-connect-load>配置模型</button>'));
    if(!host||!$('#run-connect'))$('[data-connect-load]').onclick=()=>configureInPlace(saved=>{
      benchmarkForm(saved.id,host,replay);
      setGuideHelp();
    },state.models[0]?.id);
    return;
  }
  const cfg=replay?.config, levels=cfg?.levels||benchmarkLevels.slice(1);
  const fixed=levels.length===1, mode=cfg?.mode||'short';
  const equal=cfg?.requests_per_level!=null;
  const targets=cfg&&!cfg.characters?cfg.targets:[];
  renderForm(`<form id="benchmark-form" class="run-form">
    <div class="form-grid">
      <label class="field">实验名称<input name="title" maxlength="120" value="${esc(replay?replay.name.slice(0,112)+' · 复跑':'并发测试 · '+date(new Date().toISOString()))}" required></label>
      <label class="field">测试模型<select name="connection" required>
        ${!ready.some(m=>m.id===id)?'<option value="">请选择模型</option>':''}
        ${ready.map(m=>`<option value="${esc(m.id)}" data-snapshot="${esc(m.snapshot_id)}" ${m.id===id?'selected':''}>${esc(modelLabel(m))}${m.name!==m.model?' · '+esc(m.model):''}</option>`).join('')}
      </select></label>
    </div>
    <fieldset class="sweep-settings">
      <legend>并发设置</legend>
      <div class="sweep-choice">
        <label><input type="radio" name="strategy" value="sweep" ${fixed?'':'checked'}>逐档增加</label>
        <label><input type="radio" name="strategy" value="fixed" ${fixed?'checked':''}>固定并发</label>
      </div>
      <div class="sweep-levels" id="sweep-levels">
        ${benchmarkLevels.map(n=>`<label><input type="checkbox" name="level" value="${n}" ${levels.includes(n)?'checked':''}><span>${n} 路</span></label>`).join('')}
      </div>
      <label class="field" hidden>同时发送的请求数<input name="width" type="number" min="1" max="128" value="${fixed?levels[0]:4}" required></label>
      <p class="helper" id="sweep-explain"></p>
    </fieldset>
    <div class="form-grid">
      <label class="field">请求方式<select name="load">
        <option value="batch" ${equal?'':'selected'}>每档一批，请求数等于并发数</option>
        <option value="equal" ${equal?'selected':''}>每档固定请求数</option>
      </select></label>
      <label class="field">每档请求数<input name="total" type="number" required min="1" max="1024" value="${cfg?.requests_per_level||128}"></label>
      <label class="field">每次最多输出 Token<input name="max_tokens" type="number" min="1" max="16384" value="${cfg?.max_tokens||256}" required></label>
      <label class="field">输入长度<select name="context">
        ${[['short','短上下文'],['long','长上下文'],['both','长短对比 · 先短后长']].map(([value,text])=>`<option value="${value}" ${value===mode?'selected':''}>${text}</option>`).join('')}
      </select></label>
      <label class="field">短上下文输入 Token<input name="short_tokens" type="number" min="32" max="131072" value="${mode!=='long'&&targets[0]||256}" required></label>
      <label class="field">长上下文输入 Token<input name="long_tokens" type="number" min="32" max="131072" value="${mode!=='short'&&targets.at(-1)||8192}" required></label>
    </div>
    <p class="helper">要按延迟和成功率推荐并发，请使用每档固定请求数，至少选择两档，每档至少 20 次成功请求。观察 P99 建议每档成功 100 次以上。</p>
    ${cfg?.characters?'<p class="helper">旧实验按字符计量。请确认本次复跑的输入 Token 数。</p>':''}
    <div class="sweep-budget" role="status"></div>
    <div class="inline-error" role="alert"></div>
    <div class="form-actions">
      ${!host&&!replay?'<button type="button" class="text-btn" id="switch-dataset">改用数据集评测</button>':''}
      <button type="button" class="btn ghost" data-action="close">取消</button>
      <button type="submit" class="btn primary">创建并运行</button>
    </div></form>`);
  const form=$('#benchmark-form'), fields=form.elements;
  const submit=form.querySelector('[type=submit]'), error=form.querySelector('.inline-error');
  const dataset=form.querySelector('#switch-dataset');
  const chosen=()=>fields.strategy.value==='fixed'?[fields.width.valueAsNumber]:
    [...form.querySelectorAll('[name=level]:checked')].map(node=>Number(node.value));
  if(dataset)dataset.onclick=()=>{
    const selection={id:fields.connection.value,concurrency:chosen()[0]||1};
    closeModal();
    newExperiment(null,[],null,selection);
  };
  function estimate(){
    const fixed=fields.strategy.value==='fixed', mode=fields.context.value;
    const batch=fields.load.value==='batch';
    $('#sweep-levels').hidden=fixed;
    for(const [input,hide] of [[fields.width,!fixed],[fields.total,batch],[fields.short_tokens,mode==='long'],[fields.long_tokens,mode==='short']]){
      input.parentElement.hidden=input.disabled=hide;
    }
    const levels=chosen(), high=levels.at(-1)||1, count=fields.total.valueAsNumber;
    const inputs=[fields.short_tokens,fields.long_tokens].filter(f=>!f.disabled).map(f=>f.valueAsNumber);
    const perContext=batch?levels.reduce((sum,n)=>sum+n,0):levels.length*count;
    const total=perContext*inputs.length;
    const first=levels[0];
    const plan=batch?levels.join(' + '):levels.length+' 档 × '+fmt(count);
    $('#sweep-explain').textContent=!levels.length?'':batch?
      (levels.length===1?`同时发送 ${first} 次请求，全部结束后完成本档。`:
        `首档 ${first} 路，发 ${first} 次请求。全部结束后进入 ${levels[1]} 路，发 ${levels[1]} 次请求。`):
      `每档都发 ${fmt(count)} 次，适合比较相同工作量的总耗时。`+
      (first===1?`首档 1 路需要串行发送 ${fmt(count)} 次。`:`首档最多同时发 ${first} 次，完成一条再补一条。`);
    const warning=!levels.length?'请至少选择一个并发档位。':
      !batch&&count<high?'每档请求数至少为 '+high+'，才能达到最高并发。':
      mode==='both'&&inputs[0]>=inputs[1]?'长上下文的输入 Token 数必须大于短上下文。':'';
    error.textContent=warning;
    submit.disabled=!!warning;
    form.querySelector('.sweep-budget').innerHTML=`
      <strong>共 ${fmt(total)} 次请求</strong> · ${plan}${inputs.length===2?' 次，长短各一组':' 次'}
      <div>预计输入 ${fmt(inputs.reduce((a,b)=>a+b,0)*perContext)} Token，最多输出 ${fmt(total*fields.max_tokens.valueAsNumber)} Token。</div>
      <div>另有最多 ${inputs.length*4} 次输入校准，每次最多输出 1 Token。所有请求均可能计费。</div>`;
  }
  form.oninput=estimate;
  form.onchange=estimate;
  estimate();
  form.onsubmit=async event=>{
    event.preventDefault();
    if(submit.disabled||modalBusy)return;
    const payload={action:'start',id:fields.connection.value,name:fields.title.value,
      snapshots:{models:{[fields.connection.value]:fields.connection.selectedOptions[0].dataset.snapshot},datasets:{}},
      levels:chosen(),total:fields.total.disabled?null:fields.total.valueAsNumber,mode:fields.context.value,max_tokens:fields.max_tokens.valueAsNumber};
    for(const key of ['short_tokens','long_tokens'])if(!fields[key].disabled)payload[key]=fields[key].valueAsNumber;
    const connection=ready.find(m=>m.id===payload.id);
    if(connection?.private_endpoint){
      const target=[connection.model,connection.version,connection.base_url].join(' · ');
      const price=connection.price_configured?projectText('可能产生费用。','Charges may apply.'):projectText('费用未知。','Cost unknown.');
      if(!uiConfirm([target,form.querySelector('.sweep-budget').innerText,price,
        projectText('确认向此私有端点发起并发测试？','Start this private endpoint benchmark?')].join('\n')))return;
      payload.confirm=true;
    }
    modalBusy=true;
    form.inert=true;
    submit.textContent='正在创建…';
    try{
      const run=await submitRun(form,'/api/models/benchmark',payload);
      $('#dialog').close();
      ui.filter='all';ui.search='';home.architecture='all';
      location.hash='experiments/'+run.id;
      toast('已加入实验记录');
    }catch(e){
      error.textContent=e.message;
    }finally{
      modalBusy=false;
      form.inert=false;
      submit.textContent='创建并运行';
    }
  };
}

function benchmarkProgress(e){
  const c=e.current, done=e.stats.completed, {levels,targets}=e.config;
  const count=levels.length*targets.length;
  const running=c?.status==='running'&&!e.cancel_requested;
  const stateText=e.cancel_requested?'正在停止，等待已发送的请求结束':e.status==='queued'?'等待运行':
    c?`第 ${c.stage} / ${count} 档 · ${fmt(c.target)} Token · ${c.concurrency} 路并发 · ${c.status==='calibrating'?'正在校准输入长度':'已完成 '+(c.success+c.failed)+' / '+c.total+' 次'}`:'准备测试';
  let hint='';
  if(running){
    const left=c.total-c.success-c.failed;
    const next=c.stage<count?`下一档 ${levels[c.stage%levels.length]} 路（${fmt(targets[Math.floor(c.stage/levels.length)])} Token）`:'最后一档';
    hint=`本档已用 ${fmt(Math.floor(c.seconds))} 秒，还剩 ${fmt(left)} 次请求。${next}`;
  }
  return `<div class="sweep-progress" role="status"><div><strong>${stateText}</strong><span>总进度 ${fmt(done)} / ${fmt(e.total)} 次</span></div>
    <progress aria-label="并发测试进度" value="${done}" max="${e.total}"></progress>${hint?`<div class="sweep-hint">${hint}</div>`:''}</div>`;
}

function benchNumber(v,places=2){
  if(!Number.isFinite(v))return '—';
  return v>0&&v<10**-places?'&lt;'+(10**-places).toFixed(places):v.toFixed(places);
}
function benchmarkSeries(e){
  const cfg=e.config;
  return cfg.targets.map((target,i)=>{
    const label=(i||cfg.mode==='long'?'长上下文':'短上下文')+(target?' · '+fmt(target)+(cfg.characters?' 字符':' Token'):'');
    const rows=cfg.levels.map((width,k)=>{
      const index=i*cfg.levels.length+k;
      const r=e.results[index]||(e.current?.stage===index+1?e.current:null);
      if(!r)return {width,index,total:cfg.requests_per_level??width};
      return {...r,width,index,avg:r.mean_ms==null?null:r.mean_ms/1000,
        first:r.mean_ttft_ms==null?null:r.mean_ttft_ms/1000};
    });
    return {target,label,rows};
  });
}

// The same x positions are used in all panels. The point and line styles also work in grayscale.
function sweepPlot(series,levels,narrow=false){
  const panels=[
    ['单个请求平均耗时','秒','avg'],['每档总耗时','秒','seconds'],
    ['总输出吞吐量','Token/秒','output_tps'],['单请求平均输出速度','Token/秒','mean_request_tps']
  ];
  const inks=['#1d4969','#b04c21'], cols=narrow?1:2;
  const width=530*cols, top=narrow&&series.length>1?70:44;
  const height=top+Math.ceil(panels.length/cols)*228+34;
  const line=(d,i)=>`<path d="${d}" stroke="${inks[i]}" stroke-width="2.3" fill="none" ${i?'stroke-dasharray="8 5"':''}></path>`;
  function marker(x,y,i){
    return i?`<rect x="${x-4.5}" y="${y-4.5}" width="9" height="9" stroke="${inks[i]}" stroke-width="2.2" fill="white"></rect>`:
      `<circle cx="${x}" cy="${y}" r="5.1" fill="${inks[i]}" stroke="white" stroke-width="1.3"></circle>`;
  }
  const legend=series.map((s,i)=>{
    const x=narrow?144:width/2+(i-series.length/2)*270+12, y=20+(narrow?i*27:0);
    const mark=levels.length===1?
      `<rect x="${x+9}" y="${y-7}" width="22" height="14" stroke="${inks[i]}" fill="${i?'#fff2e8':'#9ab6ca'}"></rect>`:
      line(`M${x} ${y}h40`,i)+marker(x+20,y,i);
    return mark+`<text x="${x+50}" y="${y+6}">${esc(s.label)}</text>`;
  }).join('');
  const body=panels.map(([title,unit,key],p)=>{
    const left=77,w=424,base=189,h=146;
    const values=series.flatMap(s=>s.rows.filter(r=>r.status==='completed').map(r=>r[key])).filter(Number.isFinite);
    const max=Math.max(0,...values)||1;
    const power=10**Math.floor(Math.log10(max/4));
    const step=power*([1,1.5,2,2.5,3,4,5,6,8,10].find(n=>n*power*4>=max)||10);
    const tick=v=>v.toLocaleString('en-US',{maximumSignificantDigits:4});
    const x=k=>left+14+(w-28)*(levels.length===1 ? .5 :
      Math.log2(levels[k]/levels[0])/Math.log2(levels.at(-1)/levels[0]));
    const y=v=>base-h*v/(4*step);
    const grid=Array.from({length:5},(_,j)=>{
      const pos=y(j*step);
      return `<path d="M${left-5} ${pos}h5" stroke="#222"></path>
        <text x="${left-11}" y="${pos+5}" font-size="15" text-anchor="end">${tick(j*step)}</text>
        ${j?`<path d="M${left} ${pos}h${w}" stroke="#c7cdd1" stroke-dasharray="3 4"></path>`:''}`;
    }).join('');
    const axis=levels.map((v,k)=>`<path d="M${x(k)} ${base}v5" stroke="#20252a"></path><text x="${x(k)}" y="${base+22}" text-anchor="middle">${v}</text>`).join('');
    const curves=series.map((s,i)=>{
      let path='',marks='',join=false;
      s.rows.forEach((r,k)=>{
        if(r.status!=='completed'||!Number.isFinite(r[key])){join=false;return;}
        const tip=`${s.label} · ${r.width} 路 · ${title} ${tick(r[key])} ${unit} · 成功 ${r.success} / ${r.total}`;
        const px=x(k),py=y(r[key]);
        if(levels.length===1){
          const center=px+(i-(series.length-1)/2)*119;
          marks+=`<g role="img" aria-label="${esc(tip)}"><title>${esc(tip)}</title>
            <rect x="${center-35}" y="${py}" width="70" height="${base-py}" stroke="${inks[i]}" stroke-width="1.6" fill="${i?'#fff2e8':'#9ab6ca'}"></rect>
            <text x="${center}" y="${py-7}" fill="${inks[i]}" font-weight="bold" text-anchor="middle">${benchNumber(r[key],key==='avg'?3:2)}</text></g>`;
          return;
        }
        path+=(join?'L':'M')+px+' '+py;
        join=true;
        marks+=`<g role="img" aria-label="${esc(tip)}"><title>${esc(tip)}</title>${marker(px,py,i)}<circle cx="${px}" cy="${py}" r="10" fill="transparent"></circle></g>`;
      });
      return path?line(path,i)+marks:marks;
    }).join('');
    return `<g transform="translate(${(p%cols)*530} ${top+Math.floor(p/cols)*228})">
      <text x="${left+w/2}" y="21" text-anchor="middle" font-size="18" font-weight="bold">(${'abcd'[p]}) ${title}（${unit}）</text>
      ${grid}<path d="M${left} ${base-h-5}V${base}h${w}" fill="none" stroke="#222" stroke-width="1.4"></path>${axis}
      ${curves||`<text x="${left+w/2}" y="115" text-anchor="middle" fill="#555">暂无有效数据</text>`}</g>`;
  }).join('');
  return `<svg class="paper-plot" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="group" aria-label="不同并发数下的耗时、吞吐量和输出速度" font-family="${paperFonts}" font-size="17" fill="#191e21" stroke="none" stroke-width="1">
    <rect width="${width}" height="${height}" fill="white"></rect>
    ${legend}${body}<text x="${width/2}" y="${height-7}" font-size="18" text-anchor="middle">并发数（路）</text></svg>`;
}
function sweepTable(e,series){
  const showProgress=e.status!=='completed';
  const columns=[['并发数','路'],['实际峰值','路'],['成功 / 失败','次'],['单请求平均耗时','秒'],['本档总耗时','秒'],['首 Token 等待','平均秒数'],['平均输出','Token'],['单请求速度','Token/秒'],['总吞吐量','Token/秒'],['成功请求','次/秒']];
  if(showProgress)columns.splice(1,0,['本档进度','完成 / 计划']);
  const groups=series.map(s=>{
    const body=s.rows.map(r=>{
      const present=!!r.status;
      const state=r.status==='calibrating'?'校准中':r.status==='running'?'运行中':r.status==='cancelled'?'已停止':
        !present?(liveStatus(e.status)?'待运行':'未运行'):'';
      const active=r.status==='running'||r.status==='calibrating';
      const cell=present&&r.status!=='calibrating'?
        `${fmt(r.success)} / <span class="${r.failed?'bench-warning':''}">${fmt(r.failed)}</span>`:'—';
      const inspect=r.samples?.length? `<button class="text-btn" type="button" data-action="benchmark-stage" data-id="${r.index}" title="查看逐请求数据">${r.width}</button>`:r.width;
      return `<tr class="${active?'sweep-active':!present?'sweep-pending':''}"><th scope="row">${inspect}${state?`<small>${state}</small>`:''}</th>
        ${showProgress?`<td>${fmt((r.success||0)+(r.failed||0))} / ${fmt(r.total)}</td>`:''}
        <td>${r.peak||'—'}</td><td>${cell}</td><td>${benchNumber(r.avg,3)}</td><td>${benchNumber(r.seconds)}</td>
        <td>${benchNumber(r.first,3)}</td><td>${r.success&&r.output_tokens!=null?benchNumber(r.output_tokens/r.success,1):'—'}</td><td>${benchNumber(r.mean_request_tps)}</td>
        <td>${benchNumber(r.output_tps)}</td><td>${benchNumber(r.rps)}</td></tr>`;
    }).join('');
    return `<tbody><tr class="sweep-section"><th colspan="${columns.length}" scope="rowgroup">${esc(s.label)}</th></tr>${body}</tbody>`;
  }).join('');
  return `<div class="sweep-table" tabindex="0" role="region" aria-label="各并发档位测试数据">
    <table><caption><b>表 1</b>　各并发档位的请求耗时与吞吐量</caption>
    <thead><tr>${columns.map(([label,unit])=>`<th scope="col">${label}<small>${unit}</small></th>`).join('')}</tr></thead>
    ${groups}</table></div>`;
}
function benchmarkUsage(e){
  const rows=e.request_usage;
  if(!rows?.length)return '';
  const count=key=>rows.every(r=>r[key]!=null)?fmt(rows.reduce((n,r)=>n+r[key],0))+' 次':'未知';
  const amount=n=>n==null?'未知':fmt(n);
  const fields=['probes','probe_input','probe_output','requests','request_input','request_output'];
  return `<details class="benchmark-usage" data-preserve="request-usage">
    <summary>校准请求 ${count('probes')}　·　正式请求 ${count('requests')}　·　查看用量</summary>
    <div class="table-wrap"><table aria-label="校准和正式请求用量"><thead><tr>
      <th>目标输入</th><th>并发</th><th>校准次数</th><th>校准输入</th><th>校准输出</th>
      <th>正式次数</th><th>正式输入</th><th>正式输出</th>
    </tr></thead><tbody>${rows.map(r=>`<tr><th>${amount(r.target)} ${e.config.characters?'字符':'Token'}</th>
      <td>${amount(r.concurrency)} 路</td>${fields.map(k=>`<td>${amount(r[k])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
    <p>输入、输出以 Token 计。校准按尝试次数记录，不参与延迟、吞吐量和并发建议。正式请求统计已返回的成功与失败请求。未记录或用量不完整时显示未知。</p>
    ${rows.some(r=>r.incomplete)?'<p class="bench-warning">存在中断后没有完整记录的正式请求，总用量请向供应商核对。</p>':''}
  </details>`;
}
function benchmarkPage(e){
  const cfg=e.config, series=benchmarkSeries(e), live=liveStatus(e.status);
  const model=modelLabel(e.models[0]), ready=e.results.length>0;
  const hasGraph=e.results.some(r=>r.status==='completed');
  const tools=`<a class="btn ghost" href="#experiments">实验记录</a>${live?
    `<button class="btn danger" data-action="cancel" data-id="${esc(e.id)}" ${e.cancel_requested?'disabled':''}>${e.cancel_requested?'正在停止…':'停止测试'}</button>`:
    (e.status==='interrupted'?action('继续运行','resume',e.id,'btn primary'):'')+action('复跑','clone','','btn primary')}`;
  const failures=series.flatMap(s=>s.rows.filter(r=>r.failed).map(r=>
    `${esc(s.label)}，${r.width} 路，${Object.entries(r.errors||{}).map(([k,n])=>esc(k)+' × '+fmt(n)).join('，')||fmt(r.failed)+' 次失败'}`));
  const condition=cfg.levels.length===1?cfg.levels[0]+' 路并发':'不同并发数';
  const batch=cfg.requests_per_level==null;
  const plan=batch?'每档一批，请求数等于并发数':`每档 ${fmt(cfg.requests_per_level)} 次`;
  const caption=`${model} 在${condition}下的推理性能（${plan}，输出上限 ${fmt(cfg.max_tokens)} Token）`;
  const graph=hasGraph?`<figure class="journal-figure">
      <div class="figure-sheet">${sweepPlot(series,cfg.levels)}<div class="figure-narrow">${sweepPlot(series,cfg.levels,true)}</div></div>
      <figcaption><div><b>图 1</b>　${esc(caption)}${live?' · 已完成档位':''}</div></figcaption>
    </figure>`:'';
  return heading(e.name,tools)+`<article class="sweep-paper">
    <header><div>${badge(e.status)} <strong>${esc(model)}</strong> · ${date(e.created_at)} · ${benchmarkRange(cfg.levels)} · ${plan} · 输出上限 ${fmt(cfg.max_tokens)} Token</div>
    ${ready||e.request_usage?.length?`<div class="figure-tools"><div class="figure-export">
      <a href="/api/experiments/${esc(e.id)}/csv">表格 CSV</a>${hasGraph?'<button data-action="figure-svg">图 SVG</button><button data-action="figure-png">图 PNG</button>':''}<button data-action="figure-print">打印 / PDF</button>
    </div></div>`:''}</header>
    ${live?benchmarkProgress(e):''}
    ${e.error?`<p class="bench-warning">${esc(e.error)}</p>`:''}
    ${cfg.characters?'<p>此历史测试按字符设置输入长度，未记录首 Token 等待和单请求输出速度。</p>':''}
    ${ready?`<div class="sweep-summary">已完成 ${fmt(e.stats.completed)} 次请求，成功 ${fmt(e.stats.success)} 次，<span class="${e.stats.failed?'bench-warning':''}">失败 ${fmt(e.stats.failed)} 次</span>。各档总用时 ${benchNumber(e.stats.seconds)} 秒（不含校准）。${e.stats.failed?'快速失败会缩短总耗时，请结合成功数比较。':''}</div>`:''}
    ${benchmarkUsage(e)}
    ${live?'':graph}${sweepTable(e,series)}${live?graph:''}
    ${ready?latencyPanel(e,series):''}
    <div class="sweep-notes">${batch&&cfg.levels.length>1?'<p>各档请求数随并发数增加。比较处理能力时，请看总吞吐量和每秒成功请求数。比较相同请求数的总耗时，请选择“每档固定请求数”。</p>':''}
      <p>单请求平均耗时从发出请求算到响应结束，首 Token 等待从发出请求算到收到首段输出。两者只统计成功请求。本档总耗时从开始发送算到全部请求结束。</p>
      <p>单请求输出速度按每次请求的生成阶段计算后取平均。总吞吐量为成功请求的输出 Token 总数除以本档总耗时。缺少用量或有效输出片段时显示“—”。</p>
      ${e.results.some(r=>r.samples?.length)?'<p class="sweep-tip">点击表中带下划线的并发数，查看每次请求的实际用量和速度。</p>':''}
      ${failures.length?`<div class="bench-warning"><b>失败原因</b>${failures.map(f=>`<div>${f}</div>`).join('')}</div>`:''}
    </div>
  </article>`;
}
function showBenchmarkStage(index){
  const row=detail?.results[index];
  if(!row?.samples?.length)return;
  modal(row.concurrency+' 路并发 · 成功请求明细',reportTable(
    ['序号','输入 Token','输出 Token','首 Token 等待（秒）','总耗时（秒）','输出 Token/秒'],
    row.samples.map(x=>[x.index,x.input,x.output??'—',benchNumber(x.ttft,3),benchNumber(x.seconds,3),x.tpot?benchNumber(1/x.tpot):'—'])
  ));
}
