'use strict';
// Render a server-provided delay; do not resubmit credentials when it expires.
export function waitToRetry(button, seconds) {
  if(!Number.isFinite(seconds) || seconds<=0 || !button.isConnected)return;
  const deadline=Date.now()+seconds*1000;
  const label=typeof dabLocale==='undefined'?button.textContent:dabLocale.sourceLabel(button);
  button.disabled=true;
  function tick(){
    if(!button.isConnected)return;
    const ms=deadline-Date.now();
    if(ms<=0){
      button.disabled=false;
      button.textContent=label;
      return;
    }
    button.textContent=Math.ceil(ms/1000)+' 秒后可重试';
    setTimeout(tick,ms%1000||1000);
  }
  tick();
}
