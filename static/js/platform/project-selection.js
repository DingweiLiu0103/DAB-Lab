// Transient only. Changes to any input invalidate the preview and outstanding responses.
function bindSourceSelection(root,t,project,sources,current,run,snapshot){
  const direct=item=>['http','gcs'].includes(item.source.connector);
  const tables=sources.flatMap(source=>Object.entries(source.tables).map(([table,columns])=>({source,table,columns})));
  const opt=(value,text)=>`<option value="${esc(value)}">${esc(text)}</option>`;
  const select=(name,label,options)=>`<label>${label}<select name="${name}">${options}</select></label>`;
  const options=columns=>columns.map(name=>opt(name,name)).join('');
  const tableLabels=tables.map(({source,table})=>projectSourceName(source,sources)+' · '+table);
  const choices=tableLabels.map((label,i)=>opt(String(i),label)).join('');
  const panel=document.createElement('details');
  panel.id='source-plan';
  panel.innerHTML=`<summary>${t('选择来源与关联字段','Select sources and join columns')}</summary>
    <form autocomplete="off"><p class="helper">${t('先选主表，可按键关联最多三张表。每张关联表的键必须唯一且能匹配全部主表行。','Choose the main table, then up to three lookups. Each lookup needs a unique key matching every main row.')}</p>
    <div data-inputs></div><button type="button" class="btn small" data-add>${t('添加关联表','Add lookup table')}</button>
    <div class="source-picker">${select('order',t('输出排序列','Sort output by'),'')}
      <button type="submit" class="btn primary">${t('只读预览','Read-only preview')}</button></div>
    <div id="source-result" role="status"></div></form>`;
  root.querySelector('.filter-group').after(panel);
  const form=panel.querySelector('form'),host=form.querySelector('[data-inputs]'),add=form.querySelector('[data-add]');
  const result=form.querySelector('#source-result'),sort=form.elements.order;
  const blocks=()=>Array.from(host.children);
  let generation=0;
  function mapping(){
    return blocks().flatMap((part,index)=>{
      const table=tables[part.querySelector('[name=table]').value];
      return Array.from(part.querySelectorAll('.source-column')).flatMap((row,i)=>
        row.querySelector('[name=keep]').checked?[{
          index,column:table.columns[i],name:row.querySelector('[name=alias]').value.trim(),
          position:Number(row.querySelector('[name=position]').value)
        }]:[]);
    }).sort((a,b)=>a.position-b.position).map(({index,column,name})=>({index,column,name}));
  }
  function invalidate(){
    generation++;
    result.replaceChildren();
    const previous=sort.value;
    const fields=mapping().map(o=>o.name);
    sort.innerHTML=options(fields);
    if(fields.includes(previous))sort.value=previous;
    form.querySelector('[type=submit]').disabled=!fields.length;
    const mode=form.elements.syncMode,active=Boolean(mode?.value);
    if(mode){
      mode.closest('[data-sync-options]').hidden=blocks().length>1;
      mode.closest('[data-sync-options]').querySelector('[data-sync-fields]').hidden=!active;
      const period=host.querySelector('[name=period]');
      period.closest('.source-picker').hidden=active;
      if(active){period.value='';for(const input of host.querySelectorAll('[type=date]'))input.disabled=true;}
    }
    const single=active||blocks().some(p=>direct(tables[p.querySelector('[name=table]').value]));
    add.hidden=single||blocks().length>=Math.min(4,tables.filter(x=>!direct(x)).length);
    const selects=Array.from(host.querySelectorAll('[name=table]'));
    const chosen=new Set(selects.map(input=>input.value));
    for(const input of selects){
      for(const option of input.options){
        option.disabled=option.value!==input.value&&
          (chosen.has(option.value)||(selects.length>1&&direct(tables[option.value])));
      }
    }
  }
  function build(part){
    const primary=part===host.firstElementChild;
    const {columns,source}=tables[part.querySelector('[name=table]').value];
    const main=tables[host.querySelector('[name=table]').value].columns;
    const offset=blocks().indexOf(part)*128;
    part.querySelector('[data-fields]').innerHTML=`
      ${primary&&source.connector==='postgres'&&columns.length>=3?`<div data-sync-options>
        ${select('syncMode',t('同步方式','Sync mode'),projectOption('','普通快照','Snapshot')+projectOption('merge','增量同步','Incremental')+projectOption('rebuild','全量重建','Full rebuild'))}
        <div data-sync-fields hidden><p class="helper">${t('每个键对应一条当前记录。输出须含去重键，更新列用带时区的时间戳，删除列用布尔值。窗口外补数或物理删除后请全量重建。','One current row per key. Include the key in output. Use a timestamp with time zone and a Boolean deletion flag. Rebuild after older backfills or physical deletes.')}</p>
        <div class="source-picker">${select('syncKey',t('去重键','Key'),options(columns))}
          ${select('syncStamp',t('更新时间列','Update time'),options(columns))}
          ${select('syncDeleted',t('删除标志','Deleted flag'),options(columns))}
          <label>${t('回看小时数','Lookback hours')}<input type="number" name="syncHours" value="24" min="0" max="720"></label></div></div>
      </div>`:''}
      ${source.connector==='gcs'?'<p class="helper">'+t('对象存储单独保存为快照。保存时重新核对清单和每个分片的版本。','Storage snapshots are saved separately. Each object version and the manifest are checked again on save.')+'</p>':''}
      ${source.connector==='http'?'<p class="helper">'+t('HTTP 接口单独保存为快照。确认保存后，加密断点在 15 分钟内可用。','Save HTTP sources separately. Encrypted checkpoints are valid for 15 minutes after confirming a save.')+'</p>':''}
      ${primary?'':`<div class="source-picker">${select('left',t('主表键','Main key'),options(main))}
        ${select('right',t('关联表键','Lookup key'),options(columns))}</div>`}
      <div class="source-picker">${select('period',t('日期列（可选）','Date column (optional)'),opt('','—')+options(columns))}
        <label>${t('开始日期','From')}<input name="start" type="date" disabled></label>
        <label>${t('结束日期','Through')}<input name="end" type="date" disabled></label></div>
      <p class="helper">${t('勾选输出列，可改名并调整顺序。','Select output columns. Edit names and positions as needed.')}</p>
      ${columns.map((c,i)=>`<div class="source-column"><label><input name="keep" type="checkbox"> ${esc(c)}</label>
        <label>${t('输出列名','Output name')}<input name="alias" maxlength="80" value="${esc(c)}"></label>
        <label>${t('顺序','Order')}<input name="position" type="number" min="1" max="999" value="${offset+i+1}"></label></div>`).join('')}`;
    if(primary)for(const left of host.querySelectorAll('[name=left]'))left.innerHTML=options(columns);
    invalidate();
  }
  function append(){
    const part=document.createElement('section');
    const existing=blocks().map(p=>Number(p.querySelector('[name=table]').value));
    const free=tables.findIndex((v,i)=>!existing.includes(i)&&(!existing.length||!direct(v)));
    if(free<0)return;
    part.innerHTML=`<div class="source-picker">${select('table',existing.length?t('关联表','Lookup table'):t('主表','Main table'),choices)}
      ${existing.length?`<button type="button" class="text-btn" data-remove>${t('移除','Remove')}</button>`:''}</div><div data-fields></div>`;
    host.append(part);
    const table=part.querySelector('[name=table]');
    table.value=String(free);
    table.onchange=()=>build(part);
    if(existing.length)part.querySelector('[data-remove]').onclick=()=>{part.remove();invalidate();};
    build(part);
  }
  add.onclick=append;
  form.oninput=e=>{
    if(result.contains(e.target))return;
    if(e.target.name==='period'){
      for(const date of e.target.closest('section').querySelectorAll('[type=date]')){
        date.disabled=!e.target.value;
        date.required=!date.disabled;
      }
    }
    if(e.target.name!=='table')invalidate();
  };
  function joinChecks(data){
    if(!data.joins?.length)return '';
    const parts=blocks();
    const title=t('逐表核对','Lookup checks');
    const checks=data.joins.map(({index,duplicates,empty,unmatched})=>{
      const label=tableLabels[parts[index].querySelector('[name=table]').value];
      const input=data.inputs[index],bad=duplicates||empty||unmatched;
      const labels=[
        [t('空键行','Blank keys'),empty],
        [t('重复行','Extra rows per key'),duplicates],
        [t('未匹配主表行','Unmatched main rows'),unmatched]
      ];
      const counts=labels.filter(([,n])=>n).map(([label,n])=>label+' '+fmt(n));
      const verdict=bad?counts.join(' · '):t('全部匹配','All matched');
      return `<li data-join-check="${index}">
        <b>${index}. ${esc(label)}</b>
        <div class="helper">${esc(input.join.left)} → ${esc(input.join.right)} · ${fmt(input.rows)} ${t('行','rows')}</div>
        <span>${verdict}</span>
        ${bad?`<button type="button" class="text-btn" data-fix-join="${index}">${t('核对关联键','Review join keys')}</button>`:''}
      </li>`;
    });
    return `<div class="source-checks"><b>${title}</b>
      <ul>${checks.join('')}</ul>
      ${data.valid?'':`<p class="helper">${t('同一主表行在多张表未匹配时，总数只计一次。重复行不含首次出现的键。','A main row missing from multiple lookups counts once overall. Duplicates exclude the first occurrence.')}</p>`}
    </div>`;
  }
  result.addEventListener('click',event=>{
    const fix=event.target.closest('[data-fix-join]');
    if(!fix)return;
    const key=blocks()[Number(fix.dataset.fixJoin)]?.querySelector('[name=right]');
    key?.focus({preventScroll:true});
    key?.scrollIntoView({block:'center'});
  });
  form.onsubmit=async event=>{
    event.preventDefault();
    event.stopPropagation();
    const inputs=blocks().map((part,index)=>{
      const value=key=>part.querySelector('[name='+key+']').value;
      const {source,table}=tables[value('table')];
      const item={source:source.id,version:source.version,table};
      if(index)item.join={left:value('left'),right:value('right')};
      if(value('period'))item.period={column:value('period'),start:value('start'),end:value('end')};
      return item;
    });
    const body={project_id:project.id,revision:project.revision,inputs,output:mapping(),order:sort.value};
    if(form.elements.syncMode?.value){
      const {syncKey,syncStamp,syncDeleted,syncHours,syncMode}=form.elements;
      body.sync={key:syncKey.value,stamp:syncStamp.value,deleted:syncDeleted.value,hours:Number(syncHours.value),mode:syncMode.value};
    }
    const selected=blocks().map(part=>tableLabels[part.querySelector('[name=table]').value]);
    const seq=++generation;
    result.innerHTML=t('正在核对来源…','Checking sources…');
    const submit=form.querySelector('[type=submit]');
    submit.disabled=true;
    try{
      const data=await api('/api/projects/sources/preview',body);
      if(!form.isConnected||seq!==generation||!await current()||seq!==generation)return;
      const counts=`<p>${t('结果行数','Rows')} · ${data.rows}　${t('重复键','Duplicate keys')} · ${data.duplicates}　${t('未匹配行','Unmatched rows')} · ${data.unmatched}</p>`;
      const objects=data.database?.objects,sync=data.database?.sync;
      const table=data.valid?`<div class="table-wrap" tabindex="0"><table><caption>${t('脱敏预览','Masked preview')}</caption>
        <thead><tr>${data.columns.map((name,i)=>`<th>${esc(name)} · ${esc(data.types[i])}</th>`).join('')}</tr></thead>
        <tbody>${data.sample.map(row=>`<tr>${row.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
        ${data.template?`<p data-template="${esc(data.template)}">${t('选源模板','Selection template')} · ${esc(data.template)}</p>`:sync?projectSyncInfo(t,sync):objects?projectObjectList(t,objects):`<p>HTTP · ${data.database.pages} ${t('页','pages')}</p>`}
        <p data-proof>${t('结果摘要','Output digest')} · ${esc(data.sha256)}</p>
        <p class="helper">${t('本次只读核对没有启动海豚或保存数据。','Read-only check. No workflow started or data saved.')}</p>`:
        `<p class="note error">${t('结果为空或关联异常，请调整来源。','No output or invalid join. Review the selected inputs.')}</p>`;
      result.innerHTML=counts+joinChecks(data)+table;
      if(data.seatunnel){
        const download=document.createElement('button');
        download.type='button';
        download.className='btn small';
        download.dataset.downloadSelection='';
        download.innerHTML=t('下载 SeaTunnel 选源配置','Download SeaTunnel configuration');
        download.onclick=()=>{
          if(seq!==generation||!form.isConnected)return;
          downloadLocalFile('selection-'+data.template.slice(0,12)+'.conf',new Blob([data.seatunnel],{type:'text/plain;charset=utf-8'}));
        };
        result.append(download);
      }
      result.scrollIntoView({block:'nearest'});
      if(data.valid&&data.database){
        const save=document.createElement('button');
        save.type='button';
        save.className='btn primary';
        save.dataset.pgSnapshot='';
        save.innerHTML=data.template?t('保存单库快照','Save database snapshot'):sync?t('发布同步版本','Publish sync'):objects?t('保存分区快照','Save partition snapshot'):t('保存 HTTP 快照','Save HTTP snapshot');
        save.onclick=()=>{
          if(seq!==generation||!form.isConnected)return;
          if(confirm(project.name+' · '+selected[0]+' · '+data.rows+'\n'+projectText(
            '重新读取并保存与预览一致的数据到项目版本目录？','Read again and save matching data to project versions?'))){
            snapshot({...body,proof:data.proof});
          }
        };
        result.append(save);
      }
      if(!data.valid||!data.template||!project.permissions.includes('etl_run'))return;
      const flows=await api('/api/projects/'+project.id+'/etl');
      if(seq!==generation||!form.isConnected||flows.revision!==project.revision||!await current()||seq!==generation)return;
      const matches=flows.flows.filter(f=>f.state==='published'&&f.selection===data.template);
      if(!matches.length){
        result.insertAdjacentHTML('beforeend','<p>'+t('暂无匹配的已发布流程。','No matching published workflow.')+'</p>');
        return;
      }
      const review={inputs,output:body.output,order:body.order,proof:data.proof};
      for(const flow of matches){
        const controls=document.createElement('div');
        controls.className='source-picker';
        controls.innerHTML=`<label>${t('业务日期','Business date')}<input type="date" required></label>
          <button data-transfer class="btn primary" type="button">${t('运行海豚流程','Run workflow')} · ${esc(flow.name)} v${flow.version}</button>`;
        result.append(controls);
        controls.querySelector('button').onclick=()=>{
          const date=controls.querySelector('input');
          if(seq!==generation||!form.isConnected||!date.reportValidity())return;
          if(confirm(project.name+' · '+flow.name+' v'+flow.version+' · '+date.value+'\n'+selected.join('\n')+'\n'+
            projectText('确认将已核对的输入交给项目 Worker 并运行？','Send reviewed inputs to the project worker and run?'))){
            run({action:'start',project_id:project.id,revision:project.revision,workflow:flow.id,
              version:flow.version,proof:flow.proof,date:date.value,selection:review});
          }
        };
      }
    }catch(error){
      if(seq===generation){
        const msg=document.createElement('p');
        msg.role='alert';
        msg.textContent=projectText(error.message,'Check access, read-only connections, date range, mapping and join types.');
        if(result.querySelector('[data-proof]'))result.append(msg);
        else result.replaceChildren(msg);
      }
    }finally{if(seq===generation)submit.disabled=false;}
  };
  append();
}
