// Retrieval is frozen server-side. Replays submit only answers and observed timings.
function ragReferences(text){
  return text.trim().split(/[，,\s]+/).filter(Boolean);
}
function bindRagCases(root,t,run){
  const host=root.querySelector('#project-knowledge'),index=host.querySelector('#kb-index');
  host.insertAdjacentHTML('beforeend',`<h3>${t('RAG 专项评测','RAG evaluation')}</h3>
    <p class="helper">${t('按上方索引检索，取首条原文作为基线。每题填写独立核对的参考位置，多个位置用逗号分开。报告保存在当前项目，不请求模型。','Use the selected index and the first retrieved passage as a baseline. Supply independently verified reference positions, separated by commas. Reports stay in this project. No model calls.')}</p>
    <form id="rag-cases"><div id="rag-questions"></div><div class="project-row">
      <button type="button" class="btn small">${t('添加题目','Add question')}</button>
      <button type="submit" class="btn primary">${t('运行并保存基线','Run and save baseline')}</button>
    </div></form>`);
  const form=host.querySelector('#rag-cases'),rows=form.querySelector('#rag-questions'),plus=form.querySelector('button');
  function add(){
    const item=document.createElement('div');
    item.className='project-line';
    item.innerHTML=`<label>${t('问题','Question')}<input name="query" required maxlength="256" autocomplete="off"></label>
      <label>${t('参考位置','Reference positions')}<input name="refs" placeholder="1:0-6" required maxlength="200" autocomplete="off"></label>
      <button type="button" class="btn small">${t('移除','Remove')}</button>`;
    rows.append(item);
    item.querySelector('button').onclick=()=>{
      item.remove();
      plus.disabled=false;
      if(!rows.childElementCount)add();
    };
    plus.disabled=rows.childElementCount>=20;
  }
  plus.onclick=add;
  index.addEventListener('change',()=>{rows.replaceChildren();add();});
  add();
  form.onsubmit=e=>{
    e.preventDefault();
    run({index:index.value,cases:[...rows.children].map(row=>({query:row.querySelector('[name=query]').value.trim(),
      references:ragReferences(row.querySelector('[name=refs]').value)}))});
  };
}

function bindRagReport(root,t,btn,r,run){
  const host=root.querySelector('#project-rag');
  const flags={retrieval:['检索遗漏','Retrieval miss'],rerank:['重排遗漏','Reranking miss'],
    unsupported:['缺少原文依据','Unsupported claim'],citation:['引用错误或缺失','Wrong or missing citation'],empty:['无回答','Empty answer']};
  const pct=n=>Math.round(n*1000)/10+'%';
  const scores=s=>t('检索召回率','Recall')+' '+pct(s.recall)+' · '+t('原文忠实度','Exact support')+' '+pct(s.faithfulness)+' · '+t('引用准确率','Citation accuracy')+' '+pct(s.citation_accuracy);
  const time=n=>n==null?t('未知','Unknown'):esc(n)+' ms';
  const claimInputs=c=>`<div class="project-line">
    <label>${t('回答中的一条陈述','One claim')}<input name="answer" maxlength="512" autocomplete="off" value="${esc(c.text)}"></label>
    <label>${t('引用位置','Citations')}<input name="citations" maxlength="200" autocomplete="off" value="${esc(c.citations.join(', '))}"></label>
    </div>`;
  host.innerHTML=`<div class="project-row"><h3>${r.parent?t('固定证据回放','Frozen replay'):t('首条原文基线','First passage baseline')}</h3>
    ${r.parent?btn('rag',t('原报告','Previous report'),r.parent):''}${btn('assets',t('版本目录','Versions'))}</div>
    <p id="rag-scores">${scores(r.scores)}</p>
    <p class="helper">${t('忠实度按陈述能否逐字匹配检索原文计分，改写可能失分。引用还须命中参考位置。耗时沿用原检索，回放的生成耗时由用户填写。','Support requires a verbatim match. Paraphrases may lose credit. Citations must also match a reference. Retrieval times are original. Replay generation times are user-supplied.')}</p>
    <details><summary>${t('可比依据','Comparison criteria')} · ${r.basis.slice(0,12)}</summary>
      <dl>${Object.entries({protocol:r.protocol,basis:r.basis,index:r.index,source:r.source,...r.config}).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(String(v))}</dd>`).join('')}</dl></details>
    ${r.rows.map((row,i)=>{
      const q=r.cases[i],a=row.retrieval;
      return `<details open><summary>${i+1}. ${esc(q.query)} · ${row.errors.map(k=>t(...flags[k])).join(' / ')||t('通过','Passed')}</summary>
        <p>${scores(row.scores)}</p>
        <p>${t('参考位置','References')} · ${esc(q.references.join(', '))}</p>
        <p>${t('候选','Candidates')} · ${esc(a.candidates.join(', ')||'—')}</p>
        ${a.hits.map(h=>`<blockquote>${esc(h.ref)} · ${esc(h.text)}</blockquote>`).join('')}
        <p>${t('回答','Answer')} · ${row.claims.map(c=>esc(c.text)+' ['+esc(c.citations.join(', '))+']').join(' / ')||'—'}</p>
        <p>${t('检索','Retrieve')} ${time(a.retrieval_ms)} · ${t('重排','Rerank')} ${time(a.rerank_ms)} · ${t('生成','Generate')} ${time(row.generation_ms)}</p></details>`;
    }).join('')}
    <h3>${t('沿用原检索结果评测新回答','Evaluate new answers on frozen evidence')}</h3>
    <form id="rag-replay">${r.rows.map((row,i)=>`<fieldset><legend>${i+1}. ${esc(r.cases[i].query)}</legend>
      <div class="rag-statements">${row.claims.map(claimInputs).join('')||claimInputs({text:'',citations:[]})}</div>
      <div class="project-line"><button type="button" class="btn small">${t('增加陈述','Add claim')}</button>
        <label>${t('生成毫秒数（可留空）','Generation ms (optional)')}<input name="ms" type="number" min="0" max="86400000" step="any"></label></div></fieldset>`).join('')}
      <button type="submit" class="btn primary">${t('保存独立回放报告','Save separate replay')}</button>
    </form>`;
  const form=host.querySelector('#rag-replay');
  for(const field of form.querySelectorAll('fieldset')){
    const list=field.querySelector('.rag-statements'),add=field.querySelector('button');
    add.disabled=list.childElementCount>=10;
    add.onclick=()=>{
      list.insertAdjacentHTML('beforeend',claimInputs({text:'',citations:[]}));
      add.disabled=list.childElementCount>=10;
    };
  }
  form.onsubmit=e=>{
    e.preventDefault();
    const answers=[...form.querySelectorAll('fieldset')].map(field=>{
      const ms=field.querySelector('[name=ms]');
      const claims=[...field.querySelectorAll('.rag-statements>div')].map(item=>({
        text:item.querySelector('[name=answer]').value.trim(),
        citations:ragReferences(item.querySelector('[name=citations]').value)
      })).filter(c=>c.text);
      return {claims,generation_ms:ms.value?ms.valueAsNumber:null};
    });
    run({parent:r.id,answers});
  };
}
