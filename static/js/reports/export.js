function chartDocument() {
  const source=$('.journal-figure .paper-plot');
  const copy=source.cloneNode(true);
  const {width,height}=source.viewBox.baseVal;
  let y=height+18;
  for(const [i,caption] of $$('.journal-figure figcaption div').entries()){
    if(uiLocale()==='en'&&caption.lang==='zh-CN')continue;
    const size=i?16:18;
    for(const line of figureLines(caption.textContent,width-24,size)){
      const text=document.createElementNS(copy.namespaceURI,'text');
      text.setAttribute('x',width/2); text.setAttribute('y',y);
      text.setAttribute('text-anchor','middle'); text.setAttribute('font-size',size);
      text.textContent=line;
      copy.append(text);
      y+=size+7;
    }
  }
  copy.removeAttribute('class');
  copy.firstElementChild.setAttribute('height',y);
  copy.setAttribute('viewBox',`0 0 ${width} ${y}`);
  copy.setAttribute('width','180mm');
  copy.setAttribute('height',`${(180*y/width).toFixed(3)}mm`);
  return {svg:new XMLSerializer().serializeToString(copy),ratio:y/width};
}
// Canvas defaults to 96 dpi. Replace the pHYs chunk, including its PNG CRC.
function pngResolution(bytes,dpi) {
  const chunk=new Uint8Array(21), data=new DataView(chunk.buffer);
  data.setUint32(0,9);
  chunk.set([112,72,89,115],4);
  data.setUint32(8,Math.round(dpi/.0254));
  data.setUint32(12,Math.round(dpi/.0254));
  chunk[16]=1;
  let crc=0xffffffff;
  for(const byte of chunk.subarray(4,17)){
    crc^=byte;
    for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);
  }
  data.setUint32(17,~crc);
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.length);
  const parts=[bytes.slice(0,33),chunk];
  for(let p=33;p<bytes.length;){
    const end=p+12+view.getUint32(p);
    if(view.getUint32(p+4)!==0x70485973)parts.push(bytes.slice(p,end));
    p=end;
  }
  return new Blob(parts,{type:'image/png'});
}
async function downloadChart(type) {
  const {svg,ratio}=chartDocument();
  let blob=new Blob([svg],{type:'image/svg+xml;charset=utf-8'});
  if(type==='png'){
    const img=new Image();
    img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
    await img.decode();
    const canvas=document.createElement('canvas');
    canvas.width=Math.round(180*600/25.4);
    canvas.height=Math.round(canvas.width*ratio);
    canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);
    const png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
    if(!png)throw Error('图片生成失败，请尝试导出 SVG。');
    blob=pngResolution(new Uint8Array(await png.arrayBuffer()),600);
  }
  const link=document.createElement('a');
  const dimension=$('.figure-switch [aria-pressed=true]')?.dataset.id;
  link.download=route.id?'concurrency-'+route.id+'.'+type:(dimension?'Pass-at-1-':'OCR-accuracy-')+(route.batchId||route.ids[0])+(dimension?'-'+dimension:'')+'.'+type;
  link.href=URL.createObjectURL(blob);
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),2000);
}
