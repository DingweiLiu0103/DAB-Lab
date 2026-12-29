// The server resolves endpoints and credential references. Only logical tables reach this page.
function projectSourceName(source,items){
  return items.some(item=>item.id!==source.id&&item.name===source.name)
    ?source.name+' ['+source.id+']':source.name;
}

function projectSources(t,btn,project,items,probe){
  const types={object:['对象存储','Object storage'],api:['接口','API'],database:['数据库','Database'],warehouse:['数仓','Warehouse'],file:['项目文件','Project file']};
  const connectors={gcs:'GCS',http:'HTTP',postgres:'PostgreSQL',project_csv:'CSV'};
  if(!items.length)return `<p class="helper">${t('暂无获准使用的数据源。请由管理员配置项目编号和允许读取的范围。','No approved sources. Ask the administrator to configure this project and its read scope.')}</p>
    <p>${t('项目编号','Project ID')} · ${esc(project.id)}</p>`;
  return `<h3>${t('只读数据源','Read-only sources')}</h3>
    <p class="helper">${t('检查只返回授权字段信息。HTTP 接口读取首页，对象存储只核对清单。','Checks return approved column metadata only. HTTP checks read the first page. Storage checks read the manifest only.')}</p>`+
    items.map(s=>{
      const result=probe?.id===s.id&&probe.version===s.version?probe.metadata:null;
      const tables=Object.entries(s.tables).map(([table,columns])=>`<div class="project-row">
        <div><strong>${esc(table)}</strong><p class="helper">${(result?result[table].map(c=>c.name+' · '+c.type):columns).map(esc).join(' / ')}</p></div></div>`).join('');
      return `<details data-source="${esc(s.id)}" ${result?'open':''}><summary>${t(...types[s.kind])} · ${esc(projectSourceName(s,items))} · ${connectors[s.connector]}</summary>
        <p class="helper">${t('连接版本','Connection version')} · ${esc(s.version.slice(0,12))}</p>${tables}
        ${result?`<p role="status" data-checked>${t('只读检查通过','Read-only check passed')}</p>`:''}
        ${project.permissions.includes('source_use')?btn('probe',t('检查连接和字段','Check connection and fields'),s.id):''}
        ${s.rotate?btn('rotate',t('切换凭据版本','Rotate credential'),s.id):''}</details>`;
    }).join('');
}
