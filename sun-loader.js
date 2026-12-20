/* LA To Do — small functional sun-and-palm loading indicator. */
(function(root){
 "use strict";
 const clamp=(n,min,max)=>Math.max(min,Math.min(max,n));
 function actualFraction(s){
  const r=s?.result;
  // Retained cached data is not progress for a newly refreshed request.
  if(s?.phase==="loading"&&!s.freshProgress)return null;
  if(!r||!Number.isFinite(r.received)||!Number.isFinite(r.total)||r.total<=0)return null;
  return clamp(r.received/r.total,0,1);
 }
 function derive({ready,enabled,clientAvailable,live,key,remotePending=false,remoteFailed=false,initFailed=false}){
  if(initFailed)return {phase:"incomplete",progress:.10,label:"Events unavailable"};
  const state=live?.key===key?live:null;
  if(!ready)return {phase:"loading",progress:.13,label:"Loading events…"};
  const liveLoading=enabled&&clientAvailable&&(!state||state.phase==="loading");
  if(liveLoading||remotePending){
   const fraction=actualFraction(state);
   const progress=liveLoading?(fraction===null?.14:clamp(.10+.84*fraction,.10,.94)):.90;
   return {phase:"loading",progress:remotePending?Math.min(.91,progress):progress,label:"Loading events…"};
  }
  if(remoteFailed||(enabled&&(!clientAvailable||state?.phase!=="complete"))){
   const fraction=actualFraction(state);
   return {phase:"incomplete",progress:fraction===null?.18:clamp(.10+.78*fraction,.10,.88),label:"Showing available events"};
  }
  return {phase:"complete",progress:1,label:enabled?"Events loaded":"Saved listings ready"};
 }
 // The sun follows a quadratic arc, then passes fully below the ocean horizon.
 function positionAt(progress){
  const p=clamp(progress,0,1);
  return {x:17+208*p,y:82+14*p-292*p*(1-p)};
 }
 function create(scene,sun,label,environment=root){
  if(!scene||!sun||!label)return {update(){}};
  let position=0,frame=null,lastKey=null,lastPhase=null,target=0,flashTimer=null;
  const raf=environment.requestAnimationFrame.bind(environment);
  const cancel=environment.cancelAnimationFrame.bind(environment);
  function paint(p){
   position=clamp(p,0,1);
   const {x,y}=positionAt(position);
   sun.style.transform="translate("+x.toFixed(2)+"px,"+y.toFixed(2)+"px) translate(-50%,-50%)";
  }
  function clearFlash(){
   if(flashTimer!==null){environment.clearTimeout(flashTimer);flashTimer=null;}
   scene.classList.remove("is-green-flash");
  }
  function greenFlash(){
   clearFlash();
   if(environment.matchMedia?.("(prefers-reduced-motion: reduce)").matches||scene.dataset.phase!=="complete")return;
   scene.classList.add("is-green-flash");
   flashTimer=environment.setTimeout(()=>{scene.classList.remove("is-green-flash");flashTimer=null;},680);
  }
  function animate(next){
   if(frame!==null){cancel(frame);frame=null;}
   target=next;
   if(environment.matchMedia?.("(prefers-reduced-motion: reduce)").matches||Math.abs(position-next)<.002){paint(next);return;}
   const from=position,duration=next===1?1200:Math.max(500,1100*Math.abs(next-from));
   let start=null;
   function step(now){
    if(start===null)start=now;
    const t=clamp((now-start)/duration,0,1),ease=t*t*(3-2*t);
    paint(from+(next-from)*ease);
    if(t<1)frame=raf(step);else {frame=null;if(next===1&&scene.dataset.phase==="complete")greenFlash();}
   }
   frame=raf(step);
  }
  paint(0);
  return {update(state,key){
   const reset=state.phase==="loading"&&(key!==lastKey||lastPhase!=="loading");
   if(reset){clearFlash();if(frame!==null){cancel(frame);frame=null;}paint(0);target=0;}
   if(state.phase!=="complete")clearFlash();
   if(label.textContent!==state.label)label.textContent=state.label;
   scene.dataset.phase=state.phase;
   scene.setAttribute("aria-busy",String(state.phase==="loading"));
   if(reset||Math.abs(target-state.progress)>.002)animate(state.progress);
   lastPhase=state.phase;lastKey=key;
  }};
 }
 const api={derive,positionAt,create};
 if(typeof module==="object"&&module.exports)module.exports=api;else root.SunLoader=api;
})(typeof window!=="undefined"?window:globalThis);
