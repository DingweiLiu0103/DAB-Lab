// Use a small, dismissible row so regular users can get straight to their records.
function homeShortcuts(emptyWorkspace){
  const draft=state.drafts?.find(d=>!d.published);
  const scenes=['text','table'].map(kind=>({kind,...recallWork('scenario.'+kind)}))
    .filter(d=>d.title||d.brief).sort((a,b)=>(b.at||0)-(a.at||0));
  const run=experimentDrafts()[0],scene=scenes[0];
  const shortcuts=[];
  if(run&&(!scene||run.at>=scene.at))shortcuts.push(action(icon('replay')+'继续上次实验','flow-resume','','text-btn'));
  else if(scene)shortcuts.push(action(icon('replay')+'继续写场景','flow-scene',scene.kind,'text-btn'));
  else if(draft&&!scenarioJobs.has(draft.id))shortcuts.push(action(icon('replay')+'继续编辑草稿','flow-draft',draft.id,'text-btn'));
  if(emptyWorkspace&&!shortcuts.length&&!savedRecipes().length)return '';
  const collapsed=recallWork('shortcutsClosed')===true;
  if(!shortcuts.length&&!state.models.some(m=>m.has_key))shortcuts.push(action(icon('model')+'配置模型','flow-model','','text-btn'));
  if(!emptyWorkspace)shortcuts.push(`<a class="text-btn" href="#assistant">${icon('assistant')}让助手出题</a>`);
  shortcuts.push(action(icon('compare')+'发起模型对比','flow-compare','','text-btn'));
  shortcuts.push(importMenu(icon('book')+'导入数据','text-btn'));
  shortcuts.push(action(icon('stack')+'模板与草稿','flow-templates','','text-btn'));
  return `<section class="home-actions" aria-label="快捷操作">
    <button type="button" class="text-btn" data-action="flow-toggle" aria-expanded="${!collapsed}" aria-controls="quick-actions">${icon('right')}快捷操作</button>
    <div id="quick-actions" ${collapsed?'hidden':''}>${shortcuts.join('')}</div>
  </section>`;
}

async function homeAction(name,id,button){
  switch(name){
    case 'flow-toggle':{
      const closed=button.getAttribute('aria-expanded')==='true';
      rememberWork('shortcutsClosed',closed);
      button.setAttribute('aria-expanded',String(!closed));
      $('#quick-actions').hidden=closed;
      break;
    }
    case 'flow-scene':return openScenarios(id);
    case 'flow-model':return modelForm(state.models[0]?.id);
    case 'flow-draft':{
      button.disabled=true;
      const doc=await scenarioApi(encodeURIComponent(id));
      if(button.isConnected)scenarioEditor(doc);
      break;
    }
    case 'flow-resume':return newExperiment(null,[],null,null,{resume:true,compare:!!experimentDrafts()[0]?.compare});
    case 'flow-compare':return newExperiment(null,[],null,null,{quick:true,compare:true});
    case 'flow-templates':return newExperiment(null,[],null,null,{quick:true,templates:true});
  }
}
