'use strict';

// Only presentation strings change. Never replace markup, form values or API data.
const dabLocale=(()=>{
  const key='dab.language';
  const attributes=['title','aria-label','aria-description','placeholder','alt','label','data-label','data-title'];
  const excluded='[translate="no"],script,style,pre,code,[contenteditable],.dsh-markdown,.dsh-plain,'+
    '.assistant-self,#extra-questions,.q-brief,.trace-intro,.question-item p,.answer-preview,.trial-model,'+
    '.model-comparison tbody td:first-child,#anchor-model option:not([value="default"]),.brand,.entry-mark,.brand-preview,'+
    '#account-name,.recent-row b,.row-title:not([data-id="demo-retail"]),.activity-line b,#rail-list a,.assistant-author span';
  const original=new WeakMap();
  let english=false;

  const han=/\p{Script=Han}/u;
  // Keep literal numbers in the copy (e.g. 95% or 8,192 tokens). Match slots
  // between fixed strings without running arbitrary regular expressions on data.
  const templates=Object.entries(dabEnglish).filter(([key])=>key.includes('{0}')&&han.test(key))
    .map(([key,en])=>({key,en,fields:dabNamedMessages[key],parts:key.split(/\{\d+\}/g)}))
    .sort((a,b)=>b.parts.join('').length-a.parts.join('').length);
  function interpolate(text,depth){
    if(!depth)return text;
    for(const {key,en,parts,fields} of templates){
      const first=parts[0],last=parts.at(-1);
      if(!text.startsWith(first)||!text.endsWith(last)||text.length<key.length-2*(parts.length-1))continue;
      let start=first.length;
      const values=[];
      for(let i=1;i<parts.length;i++){
        const end=i===parts.length-1?text.length-last.length:text.indexOf(parts[i],start);
        if(end<=start)break;
        const value=text.slice(start,end);
        // Free text is allowed only for explicitly marked names, paths and
        // compound descriptions. Other slots are counters or numeric metrics.
        if(!fields&&!/^[-+−]?\d[\d,.]*%?$/.test(value))break;
        if(value.includes('。')&&!fields?.includes(i-1))break;
        if(value.includes(' · ')&&!key.includes(' · ')&&!key.includes('「')&&(!first||!last))break;
        if(value.startsWith('· ')||value.endsWith(' ·'))break;
        values.push(value);
        start=end+parts[i].length;
      }
      if(values.length!==parts.length-1)continue;
      return en.replace(/\{(\d+)\}/g,(_,i)=>{
        const value=values[i];
        return fields?.includes(Number(i))?compose(value,depth-1):value;
      });
    }
    return text;
  }
  function compose(text,depth=3){
    if(!han.test(text))return text;
    if(Object.hasOwn(dabEnglish,text))return dabEnglish[text];
    if(text.startsWith('高频类别 ')){
      return 'Frequent values: '+text.slice(5).split('，').map(v=>compose(v,depth)).join(', ');
    }
    const match=interpolate(text,depth);
    if(match!==text)return match;
    // Split compound descriptions only after trying the complete message.
    // A Chinese custom name must not block the rest of the interface.
    for(const [separator,joiner] of [[/(\s*·\s*| \| )/,''],[/(?<=。)\s*/,' '],[/、/,', ']]){
      const parts=text.split(separator);
      if(parts.length<=1||parts.includes(text))continue;
      const result=parts.map(s=>compose(s,depth));
      if(result.some((s,i)=>s!==parts[i]))return result.join(joiner);
    }
    return text.split(/(\s+)/).map(s=>Object.hasOwn(dabEnglish,s)?dabEnglish[s]:s).join('');
  }
  function translate(source){
    if(!english||typeof source!=='string'||!source||source.length>4096)return source;
    const trimmed=source.trim();
    if(!han.test(trimmed)&&trimmed!=='。')return source;
    const clean=trimmed.replace(/\s+/g,' ');
    const translated=Object.hasOwn(dabEnglish,clean)?dabEnglish[clean]:compose(clean);
    return translated===clean?source:source.replace(trimmed,()=>translated);
  }

  function label(node,attr){
    const value=attr?node.getAttribute(attr):node.data;
    if(!value)return;
    const saved=original.get(node),prior=saved?.get(attr);
    const source=prior?.translated===value?prior.source:value;
    const recipe=attr==='aria-label'&&node.matches('[data-recipe],[data-remove-recipe]');
    const next=english&&recipe?translate(source.slice(0,2))+' '+source.slice(2):translate(source);
    if(next===value)return;
    if(english){
      if(!saved)original.set(node,new Map());
      original.get(node).set(attr,{source,translated:next});
    }else saved?.delete(attr);
    if(attr)node.setAttribute(attr,next);
    else node.data=next;
  }
  function visit(node){
    if(node.nodeType===Node.TEXT_NODE){
      const parent=node.parentElement;
      if(!parent||parent.matches('textarea,.assistant-output,option:not([value])'))return;
      if(parent.closest(excluded))return;
      label(node);
    }else if(node.nodeType===Node.ELEMENT_NODE){
      if(node.matches('.language-switch')){
        const name=english?'中文':'English';
        if(!node.classList.contains('icon-button')&&node.textContent!==name)node.textContent=name;
        node.lang=english?'zh-CN':'en';
        const label=english?'切换到中文':'Switch to English';
        if(!node.closest('.rail-links'))node.title=label;
        node.setAttribute('aria-label',label);
        return;
      }
      if(node.matches(excluded))return;
      if(node.matches('input[data-default-label]'))node.value=translate(node.dataset.defaultLabel);
      for(const attr of attributes)if(node.hasAttribute(attr))label(node,attr);
      for(const child of node.childNodes)visit(child);
    }
  }
  // Saved button labels must still be reversible after a submit or a retry.
  function sourceLabel(button){
    const prior=original.get(button.firstChild)?.get(undefined);
    return prior?.translated===button.textContent?prior.source:button.textContent;
  }
  function summary(html){
    if(!english)return html;
    const doc=new DOMParser().parseFromString(html,'text/html');
    doc.documentElement.lang='en';
    visit(doc.documentElement);
    return '<!doctype html>'+doc.documentElement.outerHTML;
  }
  const observer=new MutationObserver(records=>{
    for(const record of records){
      const target=record.target;
      if(!target.isConnected)continue;
      if(record.type==='attributes'){
        if(!target.closest(excluded))label(target,record.attributeName);
      }else if(record.type==='characterData')visit(target);
      else for(const child of record.addedNodes){
        if(child.isConnected&&!target.closest(excluded))visit(child);
      }
    }
  });
  function apply(en){
    observer.disconnect();
    english=en;
    document.documentElement.lang=en?'en':'zh-CN';
    visit(document.documentElement);
    if(en)observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true,
      attributes:true,attributeFilter:attributes});
    document.dispatchEvent(new Event('dab-language'));
  }
  document.addEventListener('click',event=>{
    if(!event.target.closest('.language-switch'))return;
    apply(!english);
    try{localStorage.setItem(key,english?'en':'zh-CN');}catch{ /* Offline or private tab. */ }
  });
  window.addEventListener('storage',event=>{
    if(event.key===key||event.key===null)apply(event.newValue==='en');
  });
  let saved=false;
  try{saved=localStorage.getItem(key)==='en';}catch{ /* Default to Chinese. */ }
  apply(saved);
  return {translate,summary,sourceLabel};
})();
