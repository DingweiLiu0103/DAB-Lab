function bindKnowledge(root,t,project,options,verify,build){
  const host=root.querySelector('#project-knowledge');
  const {sources,indexes,embedding}=options;
  const base={project_id:project.id,revision:project.revision};
  const sourceLabel=s=>esc(s.name)+' v'+s.revision;
  if(!sources.length){
    host.innerHTML='<p>'+t('请先上传允许处理、下载且未脱敏的文档列。','Upload an unmasked column allowed for processing and download.')+'</p>';
    return;
  }
  host.innerHTML=`<h3>${t('建立知识库版本','Build a knowledge index')}</h3>
    <p class="helper">${t('每行一篇短文档。增删内容后上传新版本并重新建库。只在本机计算。','Use one short document per row. After changes, upload a new version and rebuild. All processing is local.')} · ${esc(embedding)}</p>
    <form id="kb-build">
      <div class="project-line">
        <label>${t('表版本','Table version')}<select id="kb-source">${sources.map(s=>`<option value="${s.id}">${sourceLabel(s)}</option>`).join('')}</select></label>
        <label>${t('文档列','Document field')}<select id="kb-column"></select></label>
      </div><div class="project-line">
        <label>${t('切片字符数','Characters per chunk')}<input type="number" id="kb-chunk" min="16" max="512" required value="128"></label>
        <label>${t('返回条数','Results')}<input type="number" id="kb-limit" min="1" max="10" required value="3"></label>
      </div>
      <div class="project-line">
        <label class="check simple"><input id="kb-rerank" type="checkbox" checked>${t('重排时优先完整短语','Prefer exact phrases when reranking')}</label>
        <button class="btn primary" type="submit">${t('建立索引','Build index')}</button>
      </div></form>
    ${indexes.length?`<h3>${t('检索证据','Find evidence')}</h3>
      <form id="kb-search">
        <div class="project-line"><label>${t('索引版本','Index version')}<select id="kb-index">
          ${indexes.map(i=>`<option value="${i.id}">${sourceLabel(sources.find(s=>s.id===i.source))} · ${esc(i.config.column)} · ${i.id.slice(0,12)}</option>`).join('')}
        </select></label></div>
        <p id="kb-config" class="helper"></p>
        <div class="project-line"><label>${t('查询','Query')}<input id="kb-query" maxlength="256" required autocomplete="off"></label>
          <button type="submit" class="btn">${t('本地检索','Search locally')}</button></div>
      </form><div id="kb-results" role="status"></div>`:''}`;
  const source=host.querySelector('#kb-source'),column=host.querySelector('#kb-column');
  source.onchange=()=>{
    column.innerHTML=sources.find(s=>s.id===source.value).columns.map(c=>`<option value="${esc(c)}">${esc(c)}</option>`).join('');
  };
  source.onchange();
  host.querySelector('#kb-build').onsubmit=event=>{
    event.preventDefault();
    build({...base,source:source.value,column:column.value,embedding,chunk:$('#kb-chunk').valueAsNumber,
      limit:$('#kb-limit').valueAsNumber,rerank:$('#kb-rerank').checked});
  };
  if(!indexes.length)return;
  const form=host.querySelector('#kb-search'),select=host.querySelector('#kb-index');
  const results=host.querySelector('#kb-results'),button=form.querySelector('button');
  let ticket=0;
  form.oninput=()=>{ticket++;results.replaceChildren();};
  select.onchange=()=>{
    const {chunks,config:c}=indexes.find(i=>i.id===select.value);
    host.querySelector('#kb-config').innerHTML=`${chunks} × ${c.chunk} ${t('字符上限','chars max')} · ${esc(c.embedding)} · ${esc(c.retrieval)} · ${esc(c.reranker)} · Top ${c.limit}`;
  };
  select.onchange();
  form.onsubmit=async event=>{
    event.preventDefault();
    if(button.disabled)return;
    const current=++ticket;
    button.disabled=true;
    results.textContent=projectText('检索中…','Searching…');
    try{
      const result=await api('/api/projects/knowledge/search',{...base,index:select.value,query:$('#kb-query').value.trim()});
      if(!await verify()||!host.isConnected||ticket!==current)return;
      results.innerHTML=result.hits.length?
        '<p>'+t('位置为数据行号和字符起止位置。字符从 0 起，结束位置不计入。','Locations use data row numbers and zero-based character offsets, excluding the end.')+'</p>'+
        result.hits.map(h=>`<details open><summary>${esc(h.ref)} · ${t('相似度','Similarity')} ${h.score.toFixed(3)}</summary><blockquote>${esc(h.text)}</blockquote></details>`).join(''):
        t('没有匹配证据。','No matching evidence.');
    }catch(error){if(current===ticket)results.textContent=error.message;}
    finally{button.disabled=false;}
  };
}
