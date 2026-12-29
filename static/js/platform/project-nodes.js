function projectNodes(t,inventory,pid){
  const states={online:['在线','Online'],offline:['离线','Offline'],revoked:['已撤销','Revoked'],
    expired:['身份过期','Expired'],unverified:['无法核实','Unverified'],conflict:['归属冲突','Ownership conflict']};
  const targets={verified:['SSH 清单指纹一致','SSH inventory fingerprint matches'],
    sftp:['仅 SFTP','SFTP only'],unverified:['管理目标未核实','Management target unverified'],unbound:['未绑定管理目标','No management target']};
  const item=(label,value)=>`<dt>${label}</dt><dd translate="no">${esc(value??'—')}</dd>`;
  const card=node=>{
    const r=node.resources||{};
    const gauges=[
      r.memory>0&&memoryGauge(projectText('容器内存','Container memory'),r.memory_used,r.memory),
      r.utilization!=null&&resourceGauge(projectText('GPU 利用率','GPU utilization'),r.utilization),
      r.vram>0&&memoryGauge(projectText('显存','GPU memory'),r.vram_used,r.vram)
    ].filter(Boolean);
    return `<section data-node="${esc(node.id)}">
      <h3 translate="no">${esc(node.name)} · ${node.id.slice(0,12)}</h3>
      <p>${t(...states[node.status])} · ${t(...targets[node.management])} · ${esc(node.target||'—')}</p>
      ${gauges.length?`<div class="resource-gauges">${gauges.join('')}</div>`:''}
      <dl>${item(t('身份编号','Identity'),node.id)}
        ${item(t('到期时间','Expires'),date(node.expires*1000))}
        ${item(t('最近上报','Last report'),node.seen?date(node.seen*1000):null)}
        ${item(t('容器实例','Container instance'),node.instance)}
        ${item('Python / PyTorch',[node.runtime,r.torch].map(x=>x??'—').join(' / '))}
        ${item('CPU',r.cpus)}${item(t('内存上限（字节）','Memory limit (bytes)'),r.memory)}
        ${item('GPU',r.gpu)}${item('GPU UUID',r.gpu_uuid)}
        ${item(t('显存上限（字节）','GPU memory (bytes)'),r.vram)}
        ${item(t('当前训练进程','Active training worker'),node.worker?projectText('已核实','Verified'):projectText('未核实','Unverified'))}
        ${item(t('本项目运行中任务','Running project jobs'),node.jobs.join(', ')||null)}</dl></section>`;
  };
  return `<div id="project-nodes">
    <p>${t('项目编号','Project ID')} · ${esc(pid)}</p>
    <p class="helper">${t('仅核对短期身份与当前队列。管理目标按预设编号和指纹核对，不建立 SSH 连接。','Read-only checks of short-lived identities and the current queue. Targets use configured IDs and fingerprints. No SSH connections.')}</p>
    ${inventory.nodes.map(card).join('')||t('尚未登记计算节点。','No compute nodes registered.')}</div>`;
}
