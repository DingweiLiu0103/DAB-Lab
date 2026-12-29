function bindProjectServing(root,t,project,id,initial,admin,verify){
  const box=root.querySelector('#project-serving');
  const request=(action,args={})=>api('/api/projects/serving',{action,project_id:project.id,revision:project.revision,...args});
  const button=(op,caption)=>`<button type="button" class="btn small" data-serving="${op}">${caption}</button>`;
  const show=state=>{
    const manager=project.personal||admin;
    const online=state.active===id;
    const release=state.release;
    const canSwitch=!state.controlled||(!state.active&&!state.previous);
    const canShadow=project.personal&&!release&&state.active&&!online;
    const staged=release?'<section class="note"><b>'+t('工作台受控发布','Workspace rollout')+' · '+
      (release.stage==='review'?t('待审批','Review'):t('灰度 1/20','Canary 1/20'))+'</b>'+
      '<p>'+t('候选版本','Candidate')+' <code>'+esc(release.candidate)+'</code></p>'+
      '<p>'+t('特征契约','Feature contract')+' <code>'+esc(release.binding.contract)+'</code></p>'+
      '<p>'+t('独立评估','Independent assessments')+' · '+esc(release.binding.metric)+' · '+release.binding.scores.map(modelNumber).join(' → ')+'<br>'+release.binding.reports.map(esc).join(' → ')+'</p>'+
      '<p>'+t('影子验证行数','Shadow rows')+' '+release.shadow.samples+' · '+t('预测不同','Differences')+' '+release.shadow.different+' · '+release.shadow.latency_ms.join(' → ')+' ms</p>'+
      '<p>'+t('总请求 / 灰度完成 / 灰度错误 / 最长耗时','Requests / canary completed / errors / max latency')+' · '+[release.requests,release.completed,release.errors,release.max_ms].join(' / ')+' ms</p>'+
      (release.stage==='review'?button('approve',t('批准灰度','Approve canary')):button('promote',t('确认全量切换','Promote')))+
      button('abort',t('撤销发布，保留原版','Abort and keep baseline'))+'</section>':'';
    box.innerHTML=`<h3>${t('项目预测服务','Project prediction service')}</h3>
      <p>${t('所选版本','Selected version')} <code>${esc(id)}</code></p>
      <p>${t('当前版本','Active version')} · #${state.generation} · <code>${esc(state.active||t('已停止','Stopped'))}</code></p>
      <div class="project-line">
        ${manager&&!online&&canSwitch?button('activate',t('切换到此版本','Activate this version')):''}
        ${manager&&!release&&state.previous?button('rollback',t('回滚至上一版','Roll back')):''}
        ${manager&&state.active?button('stop',t('停止服务','Stop serving')):''}
        ${button('status',t('刷新状态','Refresh status'))}</div>
      ${staged}
      <p class="helper">${t('仅在当前工作台内提供预测。按处理后的特征顺序填写 JSON 数组，每行一个数组，最多 500 行。','Workspace only. Supply a JSON array of up to 500 rows in prepared feature order.')}</p>
      ${button('schema',t('读取列名与示例格式','Show columns and example'))}
      <p id="prediction-columns"></p>
      ${button('features',t('选择时点特征表','Choose feature snapshot'))}
      <div data-feature-source></div>
      <label class="field">${t('预测行','Prediction rows')}<textarea rows="4" autocomplete="off" placeholder="[[1, 2], [3, 4]]"></textarea></label>
      <div class="project-line">${button('batch',t('按所选版本预测','Predict with selected version'))}
      ${canShadow?button('shadow',t('影子验证并申请发布（至少 10 行）','Shadow and request review (10+ rows)')):''}
      ${online?button('predict',t('调用当前服务','Call active service')):''}
      ${button('onnx',t('导出 ONNX','Export ONNX'))}</div>
      <pre id="prediction-result" role="status"></pre>
      <details id="serving-monitor">
        <summary>${t('所选版本的在线监测','Online monitoring for selected version')}</summary>
        <p>${t('每 20 次请求检查漂移和错误，每 10 个标签检查质量。无标签无法判断准确性。','Check drift and errors every 20 requests and quality every 10 labels. Accuracy requires labels.')}</p>
        ${button('monitor',t('查看监测','View metrics'))}
        <pre data-metrics role="status"></pre>
        ${project.personal?`
          <p>${t('仅跟踪单行。加密保留预测和输入摘要 7 天，回填一次后作废。请按实际响应版本回填。','Track one row. Encrypted prediction and input digest expire after 7 days or one label. Use the responding version.')}</p>
          ${online?button('track',t('调用服务并生成回执','Predict and issue receipt')):''}
          <label class="field">${t('预测回执','Receipt')}<input autocomplete="off" data-receipt maxlength="32"></label>
          <label class="field">${t('实际标签','Actual label')}<input autocomplete="off" data-label maxlength="128"></label>
          ${button('feedback',t('确认回填','Submit label'))}
          <h4>${t('异常复核','Anomaly review')}</h4>
          <p>${t('如需保留错例，请先读取原列名，在上方填入同一行，再选择下方授权入集。回填与入集共用一次回执。','To retain a failure, load the columns and re-enter the original row above. Collection also submits the label and consumes the receipt.')}</p>
          ${button('collect',t('回填并授权保留错例','Label and retain failure'))}
          ${button('cases',t('读取复核集','Load review set'))}
          <div data-review-set></div>
          <pre data-review-result role="status"></pre>`:''}
      </details>`;
    const output=box.querySelector('pre'),input=box.querySelector('textarea');
    let columns,draft;
    const reviewOutput=box.querySelector('[data-review-result]');
    input.oninput=()=>output.replaceChildren();
    box.onclick=async event=>{
      const b=event.target.closest('[data-serving]');
      if(!b||b.disabled)return;
      const op=b.dataset.serving;
      const change=['activate','stop','rollback','approve','promote','abort'].includes(op);
      if(change&&!confirm(t('确认更改项目服务？目标版本','Change the project service? Target version')+' · '+
          (op==='stop'?t('停止','Stop'):op==='rollback'?state.previous:op==='abort'?state.active:release?.candidate||id)))return;
      if(['track','feedback'].includes(op)&&!confirm(op==='track'?t('确认加密保留单行预测，供 7 天内回填？','Retain one encrypted prediction for feedback for up to 7 days?'):t('确认回填？回执只能使用一次。','Submit label? The receipt is single use.')))return;
      const prompts={
        collect:t('确认有权加密保留该行和标签至删除模型版本，并启用受控发布？','Authorized to store this row and labels until model removal and enable controlled releases?'),
        correct:t('确认保存修订记录并使旧复测失效？','Save this revision and invalidate the old retest?'),
        retest:t('确认用复核集离线复测两个版本？不会训练或切换服务。','Retest both versions offline? This will neither train nor switch the service.')
      };
      if(prompts[op]&&!confirm(prompts[op]))return;
      const controls=[...box.querySelectorAll('button,textarea,input,select')];
      controls.forEach(c=>c.disabled=true);
      output.textContent=t('正在核对…','Checking…');
      try{
        let args={id};
        if(op==='status'||op==='features')args={};
        if(op==='feature_batch'){
          if(!columns)throw Error(t('请先读取模型列名。','Read the model columns first.'));
          args={id,columns,source:box.querySelector('[data-feature-source] select').value};
        }
        if(change)args={confirmed:true,generation:state.generation,...(op==='activate'?{id}:{})};
        if(op==='feedback')args={id,receipt:box.querySelector('[data-receipt]').value.trim(),label:box.querySelector('[data-label]').value,confirmed:true};
        if(op==='correct'){
          const item=draft.cases[box.querySelector('[data-case]').value];
          args={id,case:item.id,expected:item.revision,label:box.querySelector('[data-revision-label]').value,confirmed:true};
        }
        if(op==='retest')args={id,generation:state.generation,snapshot:draft.snapshot,candidate:box.querySelector('[data-candidate]').value.trim(),confirmed:true};
        if(['batch','predict','track','shadow','collect'].includes(op)){
          if(!columns)throw Error(t('请先读取列名并核对顺序。','Read the columns and check their order first.'));
          let rows;
          try{rows=JSON.parse(input.value);}catch{throw Error(t('请检查 JSON 格式。','Invalid JSON.'));}
          args={columns,rows,...(op==='predict'?{generation:state.generation}:{id})};
          if(op==='collect')args={id,columns,rows,confirmed:true,receipt:box.querySelector('[data-receipt]').value.trim(),label:box.querySelector('[data-label]').value};
          if(op==='track')args={columns,rows,generation:state.generation,confirmed:true};
          if(op==='shadow')args.generation=state.generation;
        }
        const data=await request(op,args);
        if(!output.isConnected||!await verify()||!output.isConnected)return;
        if(op==='status'||change||op==='shadow'){show(data);return;}
        if(['collect','cases','correct','retest'].includes(op)){
          if(op==='collect'){
            box.querySelector('[data-receipt]').value='';
            box.querySelector('[data-label]').value='';
            box.querySelector('[data-serving=activate]')?.remove();
          }
          draft=op==='cases'?data:await request('cases',{id});
          if(!output.isConnected||!await verify()||!output.isConnected)return;
          const area=box.querySelector('[data-review-set]');
          area.innerHTML=draft.cases.length?`
            <label class="field">${t('复核样本','Case')}<select data-case>${draft.cases.map((x,i)=>'<option value="'+i+'">#'+(i+1)+' · v'+x.revision+' · '+esc(new Date(x.created*1000).toLocaleString())+'</option>').join('')}</select></label>
            <pre data-sample></pre>
            <label class="field">${t('修订标签','Revised label')}<input data-revision-label maxlength="128" autocomplete="off"></label>
            ${button('correct',t('保存修订','Save revision'))}
            ${online&&!release?`<label class="field">${t('候选模型版本编号','Candidate version ID')}<input data-candidate autocomplete="off" maxlength="64"></label>
            ${button('retest',t('申请并执行离线复测','Request offline retest'))}`:''}`:t('尚无复核样本','No review cases');
          const select=area.querySelector('[data-case]');
          if(select){
            select.onchange=()=>{
              const x=draft.cases[select.value];
              area.querySelector('[data-sample]').textContent=JSON.stringify({columns:x.columns,row:x.row,prediction:x.prediction,history:x.history},null,2);
              area.querySelector('[data-revision-label]').value='';
            };
            select.onchange();
          }
          const p=draft.plan;
          reviewOutput.textContent=p?[
            draft.stale?t('复核集或独立报告已变化，原结果失效，请重新核对后复测','Review set or independent evidence changed. Verify the reports and retest.'):t('最近复测','Last retest'),
            p.candidate,p.count+' · '+p.metric+' · '+p.errors.map(modelNumber).join(' → '),
            t('独立报告','Independent reports')+' · '+p.reports.join(' → ')
          ].join('\n'):'';
          output.replaceChildren();
        }else if(op==='monitor'||op==='feedback'){
          const x=data.total,w=data.last||data.current;
          const names={drift:t('分布漂移','Drift'),quality:t('质量下降','Quality'),missing:t('缺失率','Missing'),errors:t('错误率','Errors')};
          const fmt=v=>v==null?'—':modelNumber(v);
          box.querySelector('[data-metrics]').textContent=[
            t('累计请求 / 错误','Requests / errors')+' · '+x.requests+' / '+x.errors,
            t('平均 / 最长延迟','Mean / max latency')+' · '+fmt(x.average_ms)+' / '+x.max_ms+' ms',
            t('吞吐','Rate')+' · '+fmt(x.requests_per_second)+' req/s',
            'CPU · '+fmt(x.cpu_seconds)+' s · '+t('未计量','Unmetered')+' '+x.unmetered+' · '+t('金额未知','Cost unknown'),
            t('已回填','Labels')+' '+data.labels+' · '+(data.labels?'MAE '+fmt(data.mae)+' · '+t('准确率','Accuracy')+' '+fmt(data.accuracy):t('尚无标签','No labels')),
            (data.last?t('最近完整窗口','Last full window'):t('采集中','Collecting'))+' · '+w.requests+'/20',
            t('缺失率 / 最大分布距离','Missing rate / max distance')+' · '+fmt(w.missing_rate)+' / '+fmt(w.distance),
            ...(w.drift_columns?.length?[t('漂移列号（从 1 开始）','Drifting columns (1-based)')+' · '+w.drift_columns.join(', ')]:[]),
            ...(w.coarse_columns?.length?[t('仅统计文本占比的列号','Columns with text share only')+' · '+w.coarse_columns.join(', ')]:[]),
            t('当前告警','Active alerts')+' · '+(data.alerts.map(a=>names[a]).join('、')||t('无','None')),
            ...data.events.slice(-5).map(e=>new Date(e.at*1000).toLocaleString()+' '+names[e.code]+' '+(e.state==='open'?t('触发','Opened'):t('恢复','Recovered')))
          ].join('\n');
          if(op==='feedback'){
            box.querySelector('[data-receipt]').value='';
            box.querySelector('[data-label]').value='';
          }
          output.replaceChildren();
        }else if(op==='track'){
          output.textContent=JSON.stringify(data,null,2);
          box.querySelector('[data-receipt]').value=data.version===id&&data.receipt?data.receipt:'';
        }else if(op==='features'){
          box.querySelector('[data-feature-source]').innerHTML=data.sources.length?
            '<select aria-label="'+t('时点特征表','Feature snapshot')+'">'+data.sources.map(s=>'<option value="'+esc(s.id)+'">'+esc(s.name)+' · v'+s.revision+'</option>').join('')+'</select>'+
            button('feature_batch',t('按模型列名预测','Predict by column name')):t('请先发布允许测试和导出的时点特征表。','Publish a feature snapshot with test and export permissions.');
          output.replaceChildren();
        }else if(op==='onnx'){
          downloadLocalFile(id+'.onnx',new Blob([Uint8Array.from(atob(data.onnx),x=>x.charCodeAt(0))]));
          output.textContent='SHA256 · '+data.sha256;
        }else if(op==='schema'){
          columns=data.columns;
          box.querySelector('#prediction-columns').textContent=JSON.stringify(columns);
          input.placeholder=JSON.stringify([columns.map(()=>0)]);
          output.replaceChildren();
        }else output.textContent=JSON.stringify({version:data.version,rows:data.rows},null,2);
      }catch(e){output.textContent=e.message;}
      finally{controls.forEach(c=>c.disabled=false);}
    };
  };
  show(initial);
}
