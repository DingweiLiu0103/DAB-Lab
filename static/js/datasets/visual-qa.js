// Previews and source bytes live only in this dialog. Publish cropped pixels after review.
function visualQuestion(){
  const t=projectLabel;
  modal(projectText('图文问答','Document QA'),`<form id="modal-form" class="studio-form" autocomplete="off">
    <label class="field">${t('文档或图片（最多 10 页、12 MiB）','PDF or image (10 pages, 12 MiB max)')}<input id="visual-file" type="file" accept=".pdf,.png,.jpg,.jpeg" required></label>
    <p role="status" id="visual-status"></p>
    <section id="visual-pages" hidden></section>
    <label class="field">${t('题集名称','Dataset name')}<input name="title" required maxlength="80"></label>
    <label class="field">${t('问题','Question')}<input name="question" required maxlength="1000"></label>
    <label class="field">${t('评分类型','Answer type')}<select name="kind">
      <option value="text">${t('文本','Text')}</option><option value="money">${t('金额','Money')}</option><option value="date">${t('日期','Date')}</option>
    </select></label>
    <label class="field">${t('参考答案','Reference answer')}<input name="answer" required maxlength="512"></label>
    <label class="check"><input name="allow_images" type="checkbox">${t('允许后续评测申请发送裁剪后的图片。留空仅限本地查看。','Allow later requests to send cropped pages. Leave off for local viewing only.')}</label>
    <label class="check"><input name="reviewed" type="checkbox" required>${t('我已核对所有页面、裁剪、证据、答案和外发权限。','I reviewed all pages, crops, evidence, labels and permissions.')}</label>
    ${formActions(t('发布图文问答','Publish document QA'))}</form>`);
  const form=$('#modal-form'),input=$('#visual-file'),status=$('#visual-status'),pages=$('#visual-pages');
  let current=null,seq=0;
  const changed=()=>{form.elements.reviewed.checked=false;};
  form.oninput=e=>{if(e.target!==form.elements.reviewed)changed();};
  const coords=value=>value.trim()?value.split(/[,，]/).map(s=>/^\d+$/.test(s.trim())?Number(s):NaN):null;
  function annotate(info){
    const w=info.width,h=info.height;
    const box=document.createElement('fieldset');
    box.innerHTML=`<legend>${t('第','Page')} ${info.page} · ${w} × ${h}</legend>
      <select aria-label="${projectText('拖动标记','Drag to mark')}"><option value="evidence">${t('标记证据','Mark evidence')}</option><option value="crop">${t('选取裁剪区','Select crop')}</option></select>
      <canvas aria-label="${projectText('文档页面','Document page')}"></canvas>
      <label class="field">${t('裁剪区域','Crop')}<input data-box="crop" required value="0,0,${w},${h}"></label>
      <label class="field">${t('证据位置（可留空）','Evidence (optional)')}<input data-box="evidence"></label>`;
    pages.append(box);
    const canvas=box.querySelector('canvas'),ctx=canvas.getContext('2d'),img=new Image();
    const crop=box.querySelector('[data-box=crop]'),evidence=box.querySelector('[data-box=evidence]');
    const draw=()=>{
      if(!img.naturalWidth)return;
      ctx.drawImage(img,0,0);
      for(const field of [crop,evidence]){
        const values=coords(field.value);
        if(!values||values.length!==4||!values.every(Number.isInteger))continue;
        const [l,u,r,b]=values.map((v,i)=>v*(i%2?canvas.height/h:canvas.width/w));
        ctx.lineWidth=3;
        ctx.setLineDash(field===crop?[7,4]:[]);
        ctx.strokeStyle=field===crop?'#135cd2':'#c03516';
        ctx.strokeRect(l,u,r-l,b-u);
      }
    };
    img.onload=()=>{canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;draw();};
    img.src='data:image/jpeg;base64,'+info.preview;
    crop.oninput=evidence.oninput=draw;
    const point=e=>{
      const r=canvas.getBoundingClientRect();
      return [Math.max(0,Math.min(w,Math.round((e.clientX-r.left)*w/r.width))),Math.max(0,Math.min(h,Math.round((e.clientY-r.top)*h/r.height)))];
    };
    let start=null;
    canvas.onpointerdown=e=>{
      if(!e.isPrimary||e.button!==0)return;
      start=point(e);canvas.setPointerCapture(e.pointerId);
    };
    canvas.onpointermove=canvas.onpointerup=e=>{
      if(!start||!e.isPrimary)return;
      const [x,y]=point(e),[a,b]=start;
      if(x!==a&&y!==b){
        const field=box.querySelector('select').value==='crop'?crop:evidence;
        field.value=[Math.min(a,x),Math.min(b,y),Math.max(a,x),Math.max(b,y)].join(',');
        draw();changed();
      }
      if(e.type==='pointerup')start=null;
    };
    canvas.onpointercancel=()=>{start=null;};
    return ()=>({page:info.page,crop:coords(crop.value),evidence:coords(evidence.value)});
  }
  input.onchange=async()=>{
    const source=input.files[0],id=++seq;
    current=null;pages.hidden=true;pages.replaceChildren();changed();
    if(!source)return;
    status.textContent=projectText('正在本地读取页面…','Reading pages locally…');
    try{
      if(source.size>12*1024**2)throw Error(projectText('文件超过 12 MiB。','File exceeds 12 MiB.'));
      const file={name:source.name,content:await readFileBase64(source)};
      if(id!==seq||!form.isConnected)return;
      const result=await api('/api/invoices/pages',{file});
      if(id!==seq||!form.isConnected)return;
      pages.hidden=false;
      status.textContent=projectText('拖动标记或填写左、上、右、下像素坐标。蓝色虚线内的内容将保存，至少在一页用红框标出证据。','Drag or enter left, top, right, bottom pixels. Keep the blue crop and mark evidence in red on at least one page.');
      current={file,proof:result.proof,rows:result.pages.map(annotate)};
      changed();
    }catch(e){if(id===seq)status.textContent=e.message;}
  };
  bindForm(async data=>{
    if(!current)throw Error(projectText('请先读取完整文档。','Load all pages first.'));
    const rows=current.rows.map(read=>read());
    if(!rows.some(row=>row.evidence))throw Error(projectText('请至少标记一处证据。','Mark at least one evidence region.'));
    if(rows.some(r=>[r.crop,r.evidence].some(box=>box&&(box.length!==4||!box.every(Number.isInteger)))))throw Error(projectText('每个区域应填写四个整数。','Use four integers for each region.'));
    const body={file:current.file,proof:current.proof,pages:rows,title:data.get('title'),question:data.get('question'),
      kind:data.get('kind'),answer:data.get('answer'),allow_images:data.has('allow_images'),reviewed:data.has('reviewed')};
    form.inert=true;
    try{
      const ds=await api('/api/invoices/visual',body);
      Object.assign(datasetView,initialDatasetView,{source:'invoice'});
      history.replaceState(null,'','#datasets/invoice');
      toast(ds.name+projectText(' · 已发布',' · Published'));
    }finally{form.inert=false;}
  });
}
