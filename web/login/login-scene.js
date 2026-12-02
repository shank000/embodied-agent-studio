/* Decorative canvas only. No authentication, model or simulator requests. */
(() => {
  const scene=document.querySelector('.scene');
  const canvas=scene?.querySelector('.scene-particles');
  if(!canvas||!window.ResizeObserver||!window.requestAnimationFrame)return;
  const ctx=canvas.getContext('2d');
  if(!ctx)return;
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)');
  let width=1,height=1,frame=0,last=0,elapsed=0;
  const pointer={x:0,y:0};
  const active=()=>!document.hidden&&!reduced.matches&&document.body.dataset.motion!=='paused';
  function draw(t){
    ctx.clearRect(0,0,width,height);
    const cx=width*.52,cy=height*.69,rx=width*.43,ry=height*.18;
    // Three moving light packets on orbital paths; shorter trails keep the robot legible.
    for(let orbit=0;orbit<3;orbit++){
      const angle=t*(orbit===1?-.55:.42)+orbit*2.1;
      for(let i=36;i>=0;i--){
        const a=angle-i*.016*(orbit===1?-1:1);
        const x=cx+Math.cos(a)*rx*(1-orbit*.11)+pointer.x*5;
        const y=cy+Math.sin(a)*ry*(1-orbit*.11)+pointer.y*3;
        const alpha=(1-i/37)*.75;
        ctx.beginPath();ctx.fillStyle=`rgba(62,99,221,${alpha})`;
        ctx.arc(x,y,i===0?3:1.4,0,Math.PI*2);ctx.fill();
        if(i===0){
          const glow=ctx.createRadialGradient(x,y,0,x,y,15);
          glow.addColorStop(0,'rgba(95,145,255,.5)');glow.addColorStop(1,'rgba(95,145,255,0)');
          ctx.fillStyle=glow;ctx.fillRect(x-15,y-15,30,30);
        }
      }
    }
    // A sparse spatial field, with nearby nodes briefly connecting as they drift.
    const nodes=[];
    for(let i=0;i<24;i++){
      const phase=i*2.39996;
      const x=width*(.1+(i*.618033%1)*.8)+Math.sin(t*.3+phase)*12+pointer.x*8;
      const y=height*(.14+(i*.381966%1)*.68)+Math.cos(t*.38+phase)*10+pointer.y*5;
      const alpha=.22+(.5+.5*Math.sin(t*1.2+phase))*.4;
      nodes.push({x,y,alpha});ctx.beginPath();ctx.fillStyle=`rgba(89,125,226,${alpha})`;
      ctx.arc(x,y,i%5===0?2.2:1.2,0,Math.PI*2);ctx.fill();
    }
    for(let i=0;i<nodes.length;i++)for(let j=i+1;j<nodes.length;j++){
      const a=nodes[i],b=nodes[j],distance=Math.hypot(a.x-b.x,a.y-b.y);
      if(distance>width*.14)continue;
      ctx.beginPath();ctx.strokeStyle=`rgba(102,137,228,${.13*(1-distance/(width*.14))})`;ctx.lineWidth=1;
      ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.stroke();
    }
  }
  function tick(now){
    frame=0;
    if(!active()){last=0;return;}
    if(!last||now-last>=1000/30){elapsed+=last?Math.min((now-last)/1000,.1):0;last=now;draw(elapsed);}
    frame=requestAnimationFrame(tick);
  }
  function sync(){
    if(active()){if(!frame)frame=requestAnimationFrame(tick);}
    else{cancelAnimationFrame(frame);frame=0;last=0;draw(elapsed);scene.style.removeProperty('--pointer-x');scene.style.removeProperty('--pointer-y');}
  }
  function resize(){
    const rect=scene.getBoundingClientRect(),dpr=Math.min(window.devicePixelRatio||1,2);
    width=Math.max(1,rect.width);height=Math.max(1,rect.height);
    canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);draw(elapsed);
  }
  scene.addEventListener('pointermove',event=>{
    if(!active()||event.pointerType==='touch')return;
    const rect=scene.getBoundingClientRect();
    pointer.x=(event.clientX-rect.left)/rect.width-.5;pointer.y=(event.clientY-rect.top)/rect.height-.5;
    scene.style.setProperty('--pointer-x',`${pointer.x*10}px`);scene.style.setProperty('--pointer-y',`${pointer.y*7}px`);
  },{passive:true});
  scene.addEventListener('pointerleave',()=>{pointer.x=pointer.y=0;scene.style.removeProperty('--pointer-x');scene.style.removeProperty('--pointer-y');});
  new ResizeObserver(resize).observe(scene);
  new MutationObserver(sync).observe(document.body,{attributes:true,attributeFilter:['data-motion']});
  document.addEventListener('visibilitychange',sync);reduced.addEventListener('change',sync);
  resize();sync();
})();
