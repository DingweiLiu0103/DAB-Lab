'use strict';
const $=selector=>document.querySelector(selector);
let setup=false;
let waitToRetry;
const form=$('#login'), alertBox=$('#login-error'), submit=$('#login-submit');
let name='DataForge';
try {
  const identity=JSON.parse(localStorage.getItem('dab-lab.identity.v1'));
  if(typeof identity?.name==='string' && identity.name.trim() && identity.name.length<=32){
    name=identity.name.trim();
    $('.entry-mark b').textContent=name.replace(/\s+benchmark$/i,'');
    if(typeof identity.logo==='string' && identity.logo.length<250000 && /^data:image\/png;base64,[a-zA-Z0-9+/]+={0,2}$/.test(identity.logo)){
      $('.entry-mark img').src=$('link[rel=icon]').href=identity.logo;
    }
  }
} catch { /* Local branding is optional. */ }
for(let i=0;i<31;i++){
  const path=document.createElementNS('http://www.w3.org/2000/svg','path');
  const a=i/30;
  path.setAttribute('d',`M-20 ${127+108*a}C104 ${-105+276*a} 248 ${362-165*a} 505 ${34+118*a}`);
  path.setAttribute('opacity',.83-.55*a);
  $('#mesh-lines').append(path);
}
async function initialize(){
  const response=await fetch('/api/auth/status',{cache:'no-store'});
  if(!response.ok)throw Error('无法连接登录服务。');
  const status=await response.json();
  $('.demo-link').hidden=status.training_only;
  const projectHint='请将“项目名”换成启动时的名称（默认 dataforge）。';
  if(status.container){
    const reset=$('#reset-help code');
    reset.textContent='docker compose -p 项目名 exec -it web python start.py --reset-admin';
    reset.previousSibling.textContent=projectHint+'请在本机应用目录运行 ';
  }
  if(location.port==='8769' && !status.min_password && status.setup){
    $('h1').textContent='工作台已更新';
    const link=document.createElement('a');
    link.href='http://127.0.0.1:8770/';
    link.textContent='前往新版设置管理员';
    alertBox.replaceChildren(link);
    return;
  }
  if(status.username){location.reload();return;}
  if(status.retry_after!=null)({waitToRetry}=await import('/retry.js'));
  setup=status.setup;
  if(setup&&status.container){
    $('#initial small').textContent=projectHint+'在项目目录运行 docker compose -p 项目名 exec -T web cat /var/lib/dab/setup-code.txt，粘贴初始化码。';
    if(status.training_only)$('#initial small').textContent='请从服务器当前工作区的 web 容器读取 /var/lib/dab/setup-code.txt，粘贴一次性初始化码。';
    $('#choose-code').hidden=true;
  }
  $('h1').textContent=setup?'设置管理员':'登录';
  document.title=$('h1').textContent+' · '+name;
  submit.textContent=setup?'创建账号并登录':'登录';
  $('#initial').hidden=$('#confirm-box').hidden=!setup;
  $('#reset-help').hidden=setup;
  $('#code').required=$('#confirm').required=setup;
  if(setup){
    $('#username').placeholder='为当前工作区设置管理员账号';
    $('#password').autocomplete='new-password';
    $('#password').minLength=status.min_password||8;
  }
  form.hidden=false;
  if(status.retry_after)waitToRetry(submit,status.retry_after);
}
for(const toggle of document.querySelectorAll('.password-input button')){
  const field=document.getElementById(toggle.getAttribute('aria-controls'));
  toggle.onclick=()=>{
    const show=field.type==='password';
    field.type=show?'text':'password';
    toggle.textContent=show?'隐藏':'显示';
    toggle.setAttribute('aria-label',toggle.textContent+(field.id==='confirm'?'确认密码':'密码'));
  };
}
function fieldError(field,message){
  alertBox.textContent=message;
  field.setAttribute('aria-invalid','true');
  field.setAttribute('aria-describedby','login-error');
  field.focus();
}
form.addEventListener('input',()=>{
  const invalid=form.querySelector('[aria-invalid]');
  if(invalid){
    invalid.removeAttribute('aria-invalid');
    invalid.removeAttribute('aria-describedby');
    alertBox.textContent='';
  }
});
$('#choose-code').onclick=()=>$('#local-code').click();
$('#local-code').onchange=async event=>{
  const file=event.target.files[0];
  if(!file)return;
  event.target.value='';
  const code=file.size<=80?(await file.text().catch(()=>'')).trim():'';
  if(!/^[a-zA-Z0-9_-]{32}$/.test(code)){
    alertBox.textContent='请选择本机的 setup-code.txt 文件。';return;
  }
  alertBox.textContent='';
  $('#code').value=code;
  $('#code').dispatchEvent(new Event('input',{bubbles:true}));
  $('#username').focus();
};
form.addEventListener('submit',async event=>{
  event.preventDefault();
  if(submit.disabled)return;
  alertBox.textContent='';
  if(setup && !/^[a-zA-Z0-9_-]{32}$/.test($('#code').value.trim())){
    return fieldError($('#code'),'请填入当前工作区 setup-code.txt 中的 32 位初始化码。');
  }
  if(setup && $('#password').value!==$('#confirm').value){
    return fieldError($('#confirm'),'两次输入的密码不一致。');
  }
  submit.disabled=true;
  const label=typeof dabLocale==='undefined'?submit.textContent:dabLocale.sourceLabel(submit);
  submit.textContent=setup?'正在创建账号…':'正在登录…';
  try{
    const data={username:$('#username').value.trim(),password:$('#password').value};
    if(setup)data.code=$('#code').value.trim();
    const response=await fetch('/api/auth/'+(setup?'setup':'login'),{
      method:'POST',headers:{'Content-Type':'application/json','X-DAB-Client':'web'},body:JSON.stringify(data)
    });
    const result=await response.json();
    submit.textContent=label;
    if(response.status===429 && result.retry_after){
      alertBox.textContent=result.error;
      const retry=waitToRetry || (await import('/retry.js')).waitToRetry;
      retry(submit,result.retry_after);
      return;
    }
    if(response.status===429){
      alertBox.textContent=setup?'请核对当前工作区的 setup-code.txt，稍后再试。':'连续登录失败，请稍后再试。';
      submit.disabled=false;
      return;
    }
    if(!response.ok)throw Error(result.error||'登录失败。');
    form.reset();
    const session=await (await fetch('/api/auth/status',{cache:'no-store'})).json();
    if(!session.username)throw Error('账号已验证，但浏览器未保存会话。请允许本机 Cookie 后刷新页面。');
    location.reload();
  }catch(e){alertBox.textContent=e.message;submit.textContent=label;submit.disabled=false;}
});
async function connect(){
  $('#retry-login').hidden=true;
  $('h1').textContent='正在连接…';
  alertBox.textContent='';
  try{await initialize();}
  catch{
    $('h1').textContent='暂时无法登录';
    alertBox.textContent='请检查本机服务是否已启动，再重新连接。';
    $('#retry-login').hidden=false;
  }
}
$('#retry-login').onclick=connect;
connect();
window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
