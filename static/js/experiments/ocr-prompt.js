// Keep free-form instructions separate from immutable image and answer records.
function savedOcrPrompt(manifest){
  if(!manifest || manifest.architecture!=='vision')return null;
  return {system:manifest.system_prompt,user:manifest.user_prompt??manifest.datasets[0]?.tasks[0]?.question};
}
function showOcrPrompt(prompt,title='本次 OCR 提示词',key='detail'){
  if(!prompt)return '';
  return `<details class="ocr-prompt-view" data-preserve="prompt-${esc(key)}"><summary>${esc(title)}</summary>
    <b>识别要求</b><pre>${esc(prompt.user)}</pre><b>系统提示词</b><pre>${esc(prompt.system)}</pre></details>`;
}
function ocrPromptEditor(defaults,clone,limit){
  if(!defaults)return '';
  const prompt=savedOcrPrompt(clone?.manifest)||defaults;
  return `<fieldset id="ocr-prompt" hidden disabled>
    <div class="form-section"><label for="ocr-instructions">识别提示词</label>
      <div class="ocr-shortcuts">
        <button type="button" class="text-btn" data-rule="types">＋ 票种清单</button>
        <button type="button" class="text-btn" data-rule="zeros">＋ 核对零位</button>
        <button type="button" class="text-btn" data-rule="reset">恢复默认</button>
      </div>
    </div>
    <textarea id="ocr-instructions" maxlength="${limit}" rows="5" spellcheck="false" required>${esc(prompt.user)}</textarea>
    <div class="helper">可直接编辑。评分仍读取 JSON 中的发票类型、发票号码、发票金额和发票日期。</div>
    <details ${prompt.system!==defaults.system?'open':''}><summary>系统提示词</summary>
      <textarea id="ocr-system" aria-label="系统提示词" maxlength="${limit}" rows="3" required>${esc(prompt.system)}</textarea>
    </details>
  </fieldset>`;
}
function bindOcrPrompt(defaults){
  if(!defaults)return ()=>null;
  const box=$('#ocr-prompt'), system=$('#ocr-system'), user=$('#ocr-instructions');
  const rules={
    types:state.capabilities.ocr_type_rule,
    zeros:'发票号码按字符串逐位抄录。输出前再从右向左核对位数，特别检查开头、末尾和中间连续的 0 的数量，不要增减任何一位，也不要将数字 0 写成字母 O。'
  };
  function validate(input){
    input.setCustomValidity(!input.value.trim()?'请填写提示词':input.value.length>input.maxLength?'提示词超过长度限制':'');
  }
  for(const input of [user,system]){
    input.oninput=()=>validate(input);
    validate(input);
  }
  box.onclick=event=>{
    const rule=event.target.closest('[data-rule]')?.dataset.rule;
    if(!rule)return;
    if(rule==='reset'){
      user.value=defaults.user;system.value=defaults.system;
    }else if(!user.value.includes(rules[rule])){
      user.value=[user.value.trimEnd(),rules[rule]].filter(Boolean).join('\n');
    }
    validate(user);validate(system);
    user.focus();user.setSelectionRange(user.value.length,user.value.length);user.scrollTop=user.scrollHeight;
  };
  return active=>{
    box.disabled=box.hidden=!active;
    return active?{system:system.value,user:user.value}:null;
  };
}
