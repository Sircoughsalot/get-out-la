"use strict";
const $=id=>document.getElementById(id), $$=q=>Array.from(document.querySelectorAll(q));
const esc=value=>String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const norm=v=>String(v??"").normalize("NFKD").toLowerCase().replace(/[^a-z0-9]+/g," ").trim();
const urlSafe=v=>{try{const u=new URL(v);return ["http:","https:"].includes(u.protocol)?u.href:""}catch{return ""}};
const link=(url,label,extra="")=>urlSafe(url)?'<a href="'+esc(urlSafe(url))+'" target="_blank" rel="noopener noreferrer" '+extra+'>'+esc(label)+'</a>':"";
const readStore=(k,fallback)=>{try{return JSON.parse(localStorage.getItem(k))??fallback}catch{return fallback}};
const writeStore=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v));return true}catch{return false}};
const today=()=>{const parts=new Intl.DateTimeFormat("en-CA",{timeZone:"America/Los_Angeles",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date());const by=k=>parts.find(p=>p.type===k).value;return by("year")+"-"+by("month")+"-"+by("day")};
const dateObj=d=>new Date(d+"T12:00:00Z");
const shift=(d,n)=>{const x=dateObj(d);x.setUTCDate(x.getUTCDate()+n);return x.toISOString().slice(0,10)};
const fmt=(d,opts)=>new Intl.DateTimeFormat("en-US",{timeZone:"UTC",...opts}).format(dateObj(d));
const shortDay=d=>fmt(d,{weekday:"short"}), nice=d=>fmt(d,{weekday:"long",month:"long",day:"numeric",year:"numeric"});
const mapQuery=(venue,area,address)=>address||[venue,area,"California, USA"].filter(Boolean).join(", ");
const mapURL=q=>"https://www.google.com/maps/search/?api=1&query="+encodeURIComponent(q);
const lookupURL=q=>"https://www.google.com/search?q="+encodeURIComponent(q);
const PRICE=["Free–$20","Over $20–$40","Over $40–$100","Over $100","Price unknown"];
const ICONS=["♬","♪","▣","☺","★","✦","◈","⚽"];
const PLACE_ICONS=["✦","▧","◉","♟","★","✎","❋","♫","◈","☕","▣"];
const isEventView=v=>v==="events"||v==="all-events";
const tier=p=>p===null||p===undefined?4:p<=20?0:p<=40?1:p<=100?2:3;
const timeVal=s=>{const m=String(s).match(/(\d+):(\d+)\s*(AM|PM)/i);return m?(+m[1]%12+(m[3].toUpperCase()==="PM"?12:0))*60+ +m[2]:1440};
const validDate=d=>typeof d==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(d)&&!isNaN(dateObj(d))&&dateObj(d).toISOString().slice(0,10)===d;
let data=window.LA_DIRECTORY, originalFeed=window.LA_FEED, feed, view="events", period="today", remote=readStore("latodo-remote",""), saved=readStore("latodo-saved",{}), visibleEvents=[];
if(!saved||typeof saved!=="object"||Array.isArray(saved))saved={};
const eventKey=e=>"e:"+[e.title,e.date,e.time,e.venue].map(norm).join("|");
const placeKey=p=>"p:"+p.id;
/* The imported/researched snapshot stays separate from the live data. */
let baseFeed=null,liveReady=false,liveState=null,liveJob=null,remotePending=0,remoteFailed=false,initFailed=false;
let astronomyState=null,astronomyJob=null;
const astronomyEnabled=location.protocol!=="file:"&&!!window.Astronomy;
let liveEnabled=readStore("latodo-synoptic-enabled",true)!==false;
const liveClient=window.Synoptic?.createClient({proxy:location.protocol!=="file:"});
const cacheTTL=30*60*1000;
let cache=readStore("latodo-synoptic-cache-v2",{});
if(!cache||typeof cache!=="object"||Array.isArray(cache))cache={};
function rangeKey(){return $("date-start").value+"|"+$("date-end").value}
function isSynoptic(e){return /^Event Synoptic(?:$|\s*·)/i.test(e.source||"")||String(e.id).startsWith("synoptic:")}
function storeLive(key,result){
 cache[key]=result;
 const entries=Object.entries(cache).sort((a,b)=>Date.parse(b[1].updated)-Date.parse(a[1].updated)).slice(0,2);
 cache=Object.fromEntries(entries);
 writeStore("latodo-synoptic-cache-v2",cache);
}
const sunLoader=window.SunLoader.create($("event-sunset"),$("sun-traveller"),$("sun-loader-label"),window);
function updateSunLoader(){
 const key=rangeKey();
 sunLoader.update(window.SunLoader.derive({ready:liveReady,enabled:liveEnabled,clientAvailable:!!liveClient,live:liveState,key,remotePending:(!!remote&&remotePending>0)||(astronomyEnabled&&(!astronomyState||astronomyState.key!==key||astronomyState.phase==="loading")),remoteFailed:(!!remote&&remoteFailed)||(astronomyState?.key===key&&astronomyState.phase==="partial"),initFailed}),key);
}
function updateLiveUI(){
 updateSunLoader();
 const status=$("synoptic-status"),progress=$("synoptic-progress"),stop=$("synoptic-stop");
 if(!liveEnabled){status.textContent="Automatic live loading is off. Enable it in Update listings or click Refresh live.";progress.hidden=true;stop.hidden=true;return}
 if(!liveState){status.textContent="Preparing live connection…";progress.hidden=true;stop.hidden=true;return}
 const s=liveState,r=s.result;
 stop.hidden=s.phase!=="loading";progress.hidden=s.phase!=="loading";
 if(r?.total>0){progress.value=Math.min(100,100*r.received/r.total)}else progress.value=0;
 if(s.phase==="loading"){status.textContent=r?"Loading "+r.received.toLocaleString()+" of "+r.total.toLocaleString()+" API listings · "+r.page+" page"+(r.page===1?"":"s")+" retrieved. All matching events will be shown.":"Connecting to the official API…";return}
 if(s.phase==="complete"){status.textContent=r.received.toLocaleString()+" of "+r.total.toLocaleString()+" API listings retrieved · "+r.events.length.toLocaleString()+" within the selected LA dates"+(s.cached?" · cached snapshot":" · complete API pagination")+". Exact duplicate listings are combined.";return}
 if(s.phase==="partial"){status.textContent="Partial coverage · "+(r?r.received.toLocaleString()+" of "+r.total.toLocaleString()+" API listings retrieved. ":"")+s.message+" Existing listings are retained. Refresh to retry.";return}
 if(s.phase==="stopped"){status.textContent="Loading stopped. "+(r?r.received.toLocaleString()+" of "+r.total.toLocaleString()+" API listings retrieved. ":"")+"Click Refresh live to continue with a new query.";return}
 status.textContent="Live API unavailable: "+s.message+". Showing retained listings. Try again after deployment or later.";
}
function applyLive({preserveOpen=true}={}){
 if(!baseFeed)return;
 const s=liveState, key=rangeKey();
 const combined=window.Astronomy.combine(baseFeed,data.astronomy,astronomyState?.key===key?astronomyState:null);
 if(!liveEnabled||!s||s.key!==key||!s.result){
  feed=normalizeFeed(combined);
 }else{
  const r=s.result,[start,end]=key.split("|");
  // Keep other researched and imported events. Replace old Synoptic snapshot
  // rows in the selected dates only once pagination is demonstrably complete.
  const old=combined.events.filter(e=>!(s.phase==="complete"&&isSynoptic(e)&&e.date>=start&&e.date<=end));
  const retained=s.phase!=="complete"&&cache[key]?.complete?cache[key].events:[];
  const audits=combined.audit.filter(a=>a.id!=="eventsynoptic.com");
  const status=s.phase==="complete"?"checked":"partial";
  audits.push({id:"eventsynoptic.com",status,detail:"Official API · "+start+" to "+end+" · "+r.received+"/"+r.total+" API records loaded · "+(s.phase==="complete"?"pagination completed":"partial or still loading")+". Does not imply every original source calendar was independently checked."});
  const astronomyKeys=new Set(old.filter(e=>window.Astronomy.sourceId(e)).map(window.Astronomy.astroKey));
  const synoptic=[...r.events,...retained].filter(e=>!astronomyKeys.has(window.Astronomy.astroKey(e)));
  feed=normalizeFeed({...combined,events:[...synoptic,...old],audit:audits,scope:baseFeed.scope});
 }
 const keys=preserveOpen?Array.from($("events-list").querySelectorAll("details[open]")).map(d=>d.dataset.accKey).filter(Boolean):[];
 renderEvents();
 if(keys.length)$("events-list").querySelectorAll("details").forEach(d=>{if(keys.includes(d.dataset.accKey))d.open=true});
 updateLiveUI();
}
function cancelLive(){
 if(liveJob){liveJob.controller.abort();liveJob=null}
}
async function ensureLive(force=false){
 if(!liveReady||!liveEnabled||!liveClient)return;
 const key=rangeKey(),[start,end]=key.split("|");
 if(!validDate(start)||!validDate(end)||end<start)return;
 if(!force&&liveState?.key===key&&(liveState.phase==="loading"||liveState.phase==="complete"&&Date.now()-Date.parse(liveState.result.updated)<cacheTTL))return;
 if(liveJob)cancelLive();
 const stored=cache[key];const cached=stored?.complete&&Array.isArray(stored.events)?stored:null;
 if(!force&&cached&&Date.now()-Date.parse(cached.updated)<cacheTTL){
  liveState={key,phase:"complete",result:cached,cached:true};applyLive({preserveOpen:false});return;
 }
 const previous=liveState?.key===key?liveState.result:null;
 const controller=new AbortController(),job={controller,key};liveJob=job;
 liveState={key,phase:"loading",result:cached||previous||null,freshProgress:false};applyLive({preserveOpen:false});
 try{
  const r=await liveClient.load({start,end,categories:data.categories,signal:controller.signal,onPage:partial=>{
   if(liveJob!==job)return;
   liveState={key,phase:"loading",result:partial,freshProgress:true};applyLive();
  }});
  if(liveJob!==job)return;
  liveJob=null;
  liveState={key,phase:r.complete?"complete":"partial",result:r,message:r.complete?"":"The API result count changed or some rows could not be normalized. Completeness is unconfirmed."};
  if(r.complete)storeLive(key,r);applyLive();
 }catch(e){
  if(liveJob!==job)return;
  liveJob=null;
  liveState={key,phase:liveState?.result?"partial":"error",result:liveState?.result||null,message:e.message||"Request failed"};
  applyLive();
 }
}

async function ensureAstronomy(force=false){
 if(!astronomyEnabled||!liveReady||!data.astronomy)return;
 const key=rangeKey(),[start,end]=key.split("|");
 if(!validDate(start)||!validDate(end)||end<start)return;
 if(!force&&astronomyState?.key===key&&(astronomyState.phase==="loading"||astronomyState.phase==="complete"&&Date.now()-astronomyState.updated<cacheTTL))return;
 if(astronomyJob)astronomyJob.controller.abort();
 const controller=new AbortController(),job={key,controller};
 const prior=astronomyState?.key===key?astronomyState.parts:{};
 const retain=parts=>Object.fromEntries(Object.entries(parts).map(([id,p])=>[id,!p.ok&&prior[id]?.events?.length?{...p,events:prior[id].events}:p]));
 astronomyJob=job;
 astronomyState={key,start,end,phase:"loading",parts:prior,updated:0};
 applyLive();
 try{
  const parts=await window.Astronomy.load({start,end,category:data.categories[7],signal:controller.signal,onPart:parts=>{
   if(astronomyJob!==job)return;
   astronomyState={key,start,end,phase:"loading",parts:{...astronomyState.parts,...retain(parts)},updated:0};applyLive();
  }});
  if(astronomyJob!==job)return;
  astronomyJob=null;astronomyState={key,start,end,parts:retain(parts),phase:Object.values(parts).every(p=>p.ok)?"complete":"partial",updated:Date.now()};applyLive();
 }catch(e){
  if(astronomyJob!==job)return;
  astronomyJob=null;astronomyState={key,start,end,parts:prior,phase:"partial",updated:Date.now()};applyLive();
 }
}

function normalizeFeed(raw){
 if(!raw||!Array.isArray(raw.events))throw new Error("A feed must contain an events array.");
 if(raw.events.length>20000)throw new Error("Feed exceeds the 20,000 event safety limit.");
 let seen=new Set(), events=[];
 for(let i=0;i<raw.events.length;i++){
  const e=raw.events[i];if(!e||typeof e!=="object"||!e.title||!e.venue||!validDate(e.date))throw new Error("Event "+(i+1)+" needs a title, venue and ISO date (YYYY-MM-DD).");
  if(!data.categories.includes(e.category))throw new Error("Event "+(i+1)+" has an invalid category.");
  const price=e.price===null||e.price===undefined||e.price===""?null:Number(e.price);
  if(price!==null&&(!Number.isFinite(price)||price<0))throw new Error("Invalid price for "+e.title+".");
  let clean={id:String(e.id||"import-"+i),title:String(e.title),date:e.date,time:String(e.time||"Time unknown"),venue:String(e.venue),area:String(e.area||""),address:String(e.address||""),category:e.category,price,priceLabel:price===null?"Price unknown":String(e.priceLabel||(price===0?"Free":"From $"+price)),url:urlSafe(e.url)||"",linkType:e.linkType==="event"?"event":"calendar",source:String(e.source||"Imported feed"),description:String(e.description||""),note:String(e.note||""),age:String(e.age||""),mapUrl:urlSafe(e.mapUrl)||"",statusLabel:String(e.statusLabel||"")};
  const k=eventKey(clean);if(!seen.has(k)){events.push(clean);seen.add(k)}
 }
 const dates=events.map(e=>e.date).sort();
 const audits=(list,key)=>Array.isArray(list)?list.filter(a=>a&&typeof a[key]==="string").map(a=>({...a,status:["checked","partial","inaccessible","not-checked"].includes(a.status)?a.status:"not-checked",detail:String(a.detail||"")})):[];
 return {updated:String(raw.updated||"Unknown"),coverageStart:validDate(raw.coverageStart)?raw.coverageStart:dates[0]||"",coverageEnd:validDate(raw.coverageEnd)?raw.coverageEnd:dates.at(-1)||"",scope:String(raw.scope||"Imported snapshot — completeness unconfirmed"),events,audit:audits(raw.audit,"id"),venueAudit:audits(raw.venueAudit,"name")};
}
function preset(p){
 const d=today();period=p;let start=d,end=d;
 if(p==="tomorrow")start=end=shift(d,1);else if(p==="week")end=shift(d,6);else if(p==="weekend"){let wd=dateObj(d).getUTCDay();start=shift(d,wd===0?-2:wd===6?-1:(5-wd+7)%7);end=shift(start,2)}
 $("date-start").value=start;$("date-end").value=end;$$("[data-period]").forEach(b=>b.classList.toggle("active",b.dataset.period===p));renderEvents();if(liveReady){ensureAstronomy();ensureLive()}
}
function setView(v,scroll=true){
 if(!["events","all-events","happy","places","saved","settings"].includes(v))v="events";view=v;
 const eventView=isEventView(v),sectionId=eventView?"events-view":v+"-view";
 $$(".view").forEach(s=>s.hidden=s.id!==sectionId);
 $$(".nav, .hero-event-link").forEach(b=>{
  const active=b.dataset.view===v;b.classList.toggle("active",active);
  if(active)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");
 });
 $("filter-panel").hidden=!eventView;document.querySelector(".sidebar").hidden=!eventView;
 document.querySelector(".layout").style.gridTemplateColumns=eventView?"":"minmax(0,1fr)";
 $("happy-home").hidden=!eventView;if(v==="happy"||eventView)window.HappyHours?.render();if(v==="places")renderPlaces();if(v==="saved")renderSaved();if(v==="settings")$("remote-url").value=remote||"";
 if(eventView)renderEvents();
 if(location.hash!=="#"+v){if(scroll)history.pushState(null,"","#"+v);else history.replaceState(null,"","#"+v)}
 if(scroll)document.querySelector(".layout").scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth",block:"start"});
}
function accordion(title,count,icon,body,key=""){return '<details class="accordion" data-acc-key="'+esc(key)+'"><summary><span class="cat-symbol" aria-hidden="true">'+esc(icon)+'</span><span class="acc-name">'+esc(title)+'</span><span class="acc-count">'+count+'</span><span class="chevron" aria-hidden="true">›</span></summary><div class="acc-body">'+body+'<div class="hide-row"><button data-hide>Hide All</button></div></div></details>'}
function saveButton(key){return '<button type="button" class="save '+(saved[key]?"saved":"")+'" title="'+(saved[key]?"Remove from saved":"Save for later")+'" aria-label="'+(saved[key]?"Remove from saved":"Save for later")+'" aria-pressed="'+Boolean(saved[key])+'" data-save="'+esc(key)+'">'+(saved[key]?"♥":"♡")+'</button>'}
function eventRow(e){
 const key=eventKey(e),q=mapQuery(e.venue,e.area,e.address);
 return '<article class="event-row"><div class="event-date"><span>'+esc(shortDay(e.date))+'</span><strong>'+esc(fmt(e.date,{day:"numeric"}))+'</strong><span>'+esc(fmt(e.date,{month:"short"}))+'</span><span style="margin-top:5px;text-transform:none;letter-spacing:0">'+esc(e.time)+'</span></div><div class="entry-main"><h3>'+esc(e.title)+'</h3><div class="event-sub">'+esc([e.venue,e.area].filter(Boolean).join(" · "))+'</div><span class="event-price '+(e.price===null?"unknown":"")+'">'+esc(e.priceLabel)+'</span>'+(e.statusLabel?'<span class="event-warning">'+esc(e.statusLabel)+'</span>':'')+'<div class="entry-actions">'+link(e.url,e.linkType==="event"?"Event / tickets ↗":"Calendar ↗")+link(e.mapUrl||mapURL(q),"Map ↗")+'<button data-read aria-expanded="false">Read more</button></div><div class="read-content" hidden><p>'+esc(e.description||"Description not verified; refer to the listing.")+'</p><p><strong>Schedule:</strong> '+esc(nice(e.date)+" · "+e.time)+'</p><p><strong>Admission:</strong> '+esc(e.priceLabel)+' (subject to change)</p>'+(e.age?'<p><strong>Age restrictions:</strong> '+esc(e.age)+'</p>':'')+(e.address?'<p><strong>Address:</strong> '+esc(e.address)+'</p>':'')+(e.note?'<p>'+esc(e.note)+'</p>':'')+'<p><strong>Source:</strong> '+esc(e.source)+(e.linkType==="calendar"?" · Calendar fallback, direct page not verified":"")+'</p></div></div>'+saveButton(key)+'</article>'
}
function planetariumSchedule(){
 const a=data.astronomy?.planetarium;if(!a||!Array.isArray(a.shows))return "";
 return '<div class="planetarium-schedule"><h4>Samuel Oschin Planetarium — Now playing</h4><div class="planetarium-showtimes">'+a.shows.map(show=>'<div class="planetarium-show"><strong>'+link(show.url,show.name)+'</strong>'+(show.duration?' <span class="planetarium-duration">'+esc(show.duration)+'</span>':'')+'<div><b>Tue–Fri</b> '+esc(show.weekday.join(" · "))+'</div><div><b>Sat–Sun</b> '+esc(show.weekend.join(" · "))+'</div></div>').join("")+'</div><p class="planetarium-ticket">'+esc(a.prices)+'</p><p class="planetarium-ticket">'+esc(a.tickets)+'</p><div class="entry-actions">'+link(a.dailyUrl,"Today’s official schedule ↗")+link(a.url,"Planetarium details ↗")+'</div><p class="planetarium-checked">Schedule checked '+esc(a.verified)+'. Confirm times before your visit.</p></div>';
}
function placeRow(p){
 const q=mapQuery(p.name,"Los Angeles",p.address||"");
 const astronomy=p.id==="place-28"||p.name==="Griffith Observatory";
 const detail=astronomy?'<p><strong>Hours:</strong> '+esc(p.hours||"Tue–Fri noon–10 PM; Sat–Sun 10 AM–10 PM; closed Monday")+'</p><p><strong>Admission:</strong> '+esc(p.admission||"Free observatory admission; planetarium shows separately ticketed")+'</p><p><strong>Address:</strong> '+esc(p.address||"2800 E Observatory Rd, Los Angeles, CA 90027")+'</p><p>'+link("https://griffithobservatory.lacity.gov/visit/calendar/star-parties/","Public star-party calendar ↗")+'</p>':'<p>'+esc(p.description)+'.</p><p>Original directory entry. Current operating status, hours, admission and address not individually verified. '+(p.url?"Website from source roster.":"Use the website lookup to confirm official information.")+'</p>';
 return '<article class="place-row"><div class="place-icon" aria-hidden="true">'+esc(PLACE_ICONS[placeGroups().indexOf(p.group)]||"✦")+'</div><div class="entry-main"><h3>'+esc(p.name)+'</h3><div class="event-sub">'+esc(p.description)+'</div><div class="entry-actions">'+(p.url?link(p.url,"Website ↗"):link(lookupURL(p.name+" Los Angeles official website"),"Find website ↗"))+link(mapURL(q),"Map ↗")+'<button data-read aria-expanded="false">Read more</button></div>'+(astronomy?planetariumSchedule():"")+'<div class="read-content" hidden>'+detail+'</div></div>'+saveButton(placeKey(p))+'</article>'
}
const placeGroups=()=>Array.from(new Set(data.attractions.map(p=>p.group)));
function renderEvents(){
 const start=$("date-start").value,end=$("date-end").value;
 if(!validDate(start)||!validDate(end)||end<start){$("results-summary").textContent="Choose a valid date range.";$("matching-event-count").textContent="—";return}
 const query=norm($("event-search").value),cat=$("category-select").value,p=$("price-select").value;
 visibleEvents=feed.events.filter(e=>e.date>=start&&e.date<=end&&(!cat||cat===e.category)&&(!p||Number(p)===tier(e.price))&&(!query||norm([e.title,e.venue,e.area,e.description,e.category].join(" ")).includes(query))).sort((a,b)=>a.date.localeCompare(b.date)||timeVal(a.time)-timeVal(b.time)||a.title.localeCompare(b.title));
 $("range-title").textContent=start===end?nice(start):fmt(start,{month:"short",day:"numeric"})+" – "+fmt(end,{month:"short",day:"numeric",year:"numeric"});
 $("results-summary").textContent="Los Angeles local time";
 $("matching-event-count").textContent=visibleEvents.length.toLocaleString("en-US");
 // Both views use the same date-filtered, sorted and deduplicated list.
 const all=view==="all-events";
 $("event-grouping-title").textContent=all?"All Events":"Events by $$$";
 function categoriesHTML(list,scope){
  return data.categories.map((c,i)=>{
   const items=list.filter(e=>e.category===c);
   return items.length?accordion(c,items.length,ICONS[i],items.map(eventRow).join(""),scope+"|"+c):"";
  }).join("");
 }
 let html="";
 if(all){
  html=categoriesHTML(visibleEvents,"all");
 }else{
  for(let n=0;n<PRICE.length;n++){
   const list=visibleEvents.filter(e=>tier(e.price)===n);if(!list.length)continue;
   html+='<section class="tier"><h3 class="tier-header">'+esc(PRICE[n])+' <span class="tier-count">'+list.length+'</span></h3>'+categoriesHTML(list,n)+"</section>";
  }
 }
 $("events-list").innerHTML=html||'<div class="empty"><strong>No matching listings in this feed</strong>Try another date or filter, or update the event feed. This does not mean there are no events in Los Angeles.<br><button class="text-btn" data-view="settings">Update listings →</button></div>';
 renderMap();if(!$("inline-places").innerHTML)renderInlinePlaces();updateLiveUI()
}
function renderMap(){
 const locs=[...new Map(visibleEvents.map(e=>[norm(e.venue+" "+e.area),e])).values()];
 $("map-panel").innerHTML='<h3>Event locations</h3><p class="muted" style="margin-bottom:10px">Venue searches open in Google Maps. Addresses are used when present; otherwise search by venue and city.</p><div class="map-links">'+locs.map(e=>link(e.mapUrl||mapURL(mapQuery(e.venue,e.area,e.address)),e.venue+" ↗")).join("")+'</div>'+(!locs.length?'<p class="muted">No locations match your filters.</p>':'');
}
function renderPlaceList(container,query="",group=""){
 let places=data.attractions.filter(p=>(!group||p.group===group)&&(!query||norm(p.name+" "+p.description+" "+p.group).includes(norm(query))));
 container.innerHTML=placeGroups().map((g,i)=>{let list=places.filter(p=>p.group===g);return list.length?accordion(g,list.length,PLACE_ICONS[i],list.map(placeRow).join("")):""}).join("")||'<div class="empty">No matching places.</div>';return places.length
}
function renderInlinePlaces(){let n=renderPlaceList($("inline-places"));$("places-inline-count").textContent=n+" places · "+placeGroups().length+" categories"}
function renderPlaces(){const n=renderPlaceList($("places-list"),$("place-search").value,$("place-category").value);$("places-count").textContent=n+" matching places"}
function updateSavedCount(){$("saved-count").textContent=Object.keys(saved).length}
function renderSaved(){
 const records=Object.values(saved).filter(r=>r&&r.item);const events=records.filter(r=>r.type==="event").map(r=>r.item),places=records.filter(r=>r.type==="place").map(r=>r.item);
 $("saved-list").innerHTML=records.length?(events.length?'<div class="block-panel"><h3>Saved events</h3>'+events.map(eventRow).join("")+'</div>':"")+(places.length?'<div class="block-panel"><h3>Saved places</h3>'+places.map(placeRow).join("")+'</div>':""):'<div class="empty"><strong>No saved items yet</strong>Open an event or attraction category and tap the heart.</div>'
}
function toggleSave(key){
 if(saved[key])delete saved[key];else if(key.startsWith("e:")){let e=feed.events.find(e=>eventKey(e)===key);if(e)saved[key]={type:"event",item:e}}else{let p=data.attractions.find(p=>placeKey(p)===key);if(p)saved[key]={type:"place",item:p}}
 writeStore("latodo-saved",saved);updateSavedCount();
 $$("[data-save]").filter(b=>b.dataset.save===key).forEach(b=>{let yes=!!saved[key];b.textContent=yes?"♥":"♡";b.classList.toggle("saved",yes);b.setAttribute("aria-pressed",yes);b.setAttribute("aria-label",yes?"Remove from saved":"Save for later");b.title=yes?"Remove from saved":"Save for later"});
 if(view==="saved")renderSaved()
}
function expand(container,on){container.querySelectorAll("details").forEach(d=>d.open=on)}
function setFeed(raw,persist){
 const next=normalizeFeed(raw);baseFeed=next;feed=next;if(persist)writeStore("latodo-feed",next);applyLive();if(view==="saved")renderSaved();return next
}
async function remoteRefresh(){
 if(!remote)return;
 remotePending++;remoteFailed=false;updateSunLoader();
 $("remote-status").textContent="Fetching feed…";
 try{const u=urlSafe(remote);if(!u||!u.startsWith("https:"))throw new Error("Use an HTTPS URL.");const r=await fetch(u,{cache:"no-store",signal:AbortSignal.timeout(15000)});if(!r.ok)throw new Error("HTTP "+r.status);let raw=await r.json();setFeed(raw,true);$("remote-status").textContent="Connected · "+feed.events.length+" events · Updated "+feed.updated}
 catch(e){remoteFailed=true;$("remote-status").textContent="Could not refresh feed: "+e.message+". Existing listings retained."}
 finally{remotePending=Math.max(0,remotePending-1);updateSunLoader()}
}
function researchPrompt(){
 return "Create an exhaustive verified Los Angeles Event Guide JSON feed covering "+$("date-start").value+" through "+$("date-end").value+" (America/Los_Angeles). Check each of the "+data.sources.length+" sources below, every required category, and individually check the 20 mandatory theater calendars. Deduplicate across sources, preserve each distinct date and time, include verified direct event pages, price minimum in USD (null if unknown), and mark any unverified fields clearly. No arbitrary limit, no fabricated listings. Return a downloadable JSON file with {updated, coverageStart, coverageEnd, scope, events:[{id,title,date,time,venue,area,address,category,price,priceLabel,url,linkType,source,description,note,age}], audit:[{id,status,detail}], venueAudit:[{name,status,detail}]}. Status values: checked, partial, inaccessible, not-checked. LinkType event or calendar. Date YYYY-MM-DD; time local e.g. 7:30 PM or Time unknown. Use these exact eight categories: "+data.categories.join(" | ")+"\n\nMandatory theaters:\n"+data.mandatory.map(s=>s.name+" — "+s.url).join("\n")+"\n\nApproved source IDs and URLs:\n"+data.sources.map(s=>s.id+" — "+s.url).join("\n");
}
async function copyText(text){if(navigator.clipboard&&window.isSecureContext){await navigator.clipboard.writeText(text);return}const t=document.createElement("textarea");t.value=text;document.body.append(t);t.select();const ok=document.execCommand("copy");t.remove();if(!ok)throw new Error("Copy is unavailable.");}
async function init(){
 try{
  if(location.protocol!=="file:"){try{const [d,f,c]=await Promise.all([fetch("assets/directory.json",{cache:"no-cache"}),fetch("assets/events.json",{cache:"no-cache"}),fetch("assets/config.json",{cache:"no-cache"})]);if(d.ok)data=await d.json();if(f.ok)originalFeed=await f.json();if(c.ok&&readStore("latodo-remote",null)===null){const cfg=await c.json();const address=urlSafe(cfg.publicFeedUrl);if(address.startsWith("https:"))remote=address}}catch(e){console.info("Using bundled launch data",e)}}
  if(!data||!originalFeed)throw new Error("Site files missing. Extract the complete ZIP.");
  for(const c of data.categories)$("category-select").add(new Option(c,c));
  for(const g of placeGroups())$("place-category").add(new Option(g,g));
  $("la-date").textContent="TODAY IN LA · "+nice(today()).toUpperCase();
  try{feed=normalizeFeed(readStore("latodo-feed",originalFeed))}catch{feed=normalizeFeed(originalFeed)}
  baseFeed=feed;feed=normalizeFeed(window.Astronomy.combine(baseFeed,data.astronomy,null));$("synoptic-enabled").checked=liveEnabled;
  updateSavedCount();preset("today");renderPlaces();setView(location.hash.slice(1)||"events",false);
  liveReady=true;ensureAstronomy();if(liveEnabled&&liveClient)ensureLive();else updateLiveUI();if(remote)remoteRefresh();setInterval(()=>{if(astronomyEnabled&&!document.hidden&&isEventView(view)&&(!astronomyState||astronomyState.phase!=="loading"&&Date.now()-astronomyState.updated>=cacheTTL))ensureAstronomy();if(remote&&!document.hidden)remoteRefresh();if(liveEnabled&&!document.hidden&&isEventView(view)&&liveState?.phase==="complete"&&Date.now()-Date.parse(liveState.result.updated)>=cacheTTL)ensureLive()},600000);
 }catch(e){initFailed=true;updateSunLoader();$("events-list").innerHTML='<div class="empty">Unable to load site: '+esc(e.message)+'</div>'}
}
document.addEventListener("click",e=>{
 const v=e.target.closest("[data-view]");if(v){e.preventDefault();setView(v.dataset.view);return}
 const h=e.target.closest("[data-hide]");if(h){const d=h.closest("details");d.open=false;d.querySelector("summary").focus();return}
 const read=e.target.closest("[data-read]");if(read){let panel=read.closest(".entry-main").querySelector(".read-content");panel.hidden=!panel.hidden;read.textContent=panel.hidden?"Read more":"Show less";read.setAttribute("aria-expanded",!panel.hidden);return}
 const s=e.target.closest("[data-save]");if(s){toggleSave(s.dataset.save);return}
 const p=e.target.closest("[data-period]");if(p)preset(p.dataset.period);
});
for(const id of ["date-start","date-end"]){$(id).addEventListener("change",()=>{if($("date-end").value<$("date-start").value)$("date-end").value=$("date-start").value;period="custom";$$("[data-period]").forEach(b=>b.classList.remove("active"));renderEvents();ensureAstronomy();ensureLive()})}
for(const id of ["event-search","category-select","price-select"])$(id).addEventListener(id==="event-search"?"input":"change",renderEvents);
for(const id of ["place-search","place-category"])$(id).addEventListener(id==="place-search"?"input":"change",renderPlaces);
$("reset-filters").onclick=()=>{$("event-search").value="";$("category-select").value="";$("price-select").value="";preset("today")};
for(const [name,id] of [["events","events-list"],["inline","inline-places"],["places","places-list"]]){ $(name+"-expand").onclick=()=>expand($(id),true);$(name+"-collapse").onclick=()=>expand($(id),false)}
$("map-toggle").onclick=()=>{$("map-panel").hidden=!$("map-panel").hidden;$("map-toggle").setAttribute("aria-expanded",!$("map-panel").hidden);$("map-toggle").textContent=$("map-panel").hidden?"Map links":"Hide map links"};
$("feed-file").addEventListener("change",async()=>{const file=$("feed-file").files[0];if(!file)return;try{if(file.size>15000000)throw new Error("Maximum feed size: 15 MB");if(remote)throw new Error("Disconnect the hosted feed before importing a file.");setFeed(JSON.parse(await file.text()),true);$("import-result").textContent="Imported "+feed.events.length+" performances. Your browser now uses this feed."}catch(e){$("import-result").textContent="Import failed: "+e.message}finally{$("feed-file").value=""}});
$("download-feed").onclick=()=>{const a=document.createElement("a");const u=URL.createObjectURL(new Blob([JSON.stringify(feed,null,2)],{type:"application/json"}));a.href=u;a.download="events.json";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)};
$("connect-feed").onclick=async()=>{let v=urlSafe($("remote-url").value);if(!v||!v.startsWith("https:")){$("remote-status").textContent="Enter a valid HTTPS JSON URL.";return}remote=v;writeStore("latodo-remote",v);await remoteRefresh()};
$("disconnect-feed").onclick=()=>{remote="";writeStore("latodo-remote","");$("remote-url").value="";$("remote-status").textContent="Disconnected. Existing event snapshot retained.";updateSunLoader()};
$("restore-feed").onclick=()=>{if(!confirm("Replace your browser's imported event feed with the included launch feed?"))return;remote="";writeStore("latodo-remote","");$("remote-url").value="";$("remote-status").textContent="Disconnected.";setFeed(originalFeed,true);$("import-result").textContent="Launch feed restored."};
$("copy-prompt").onclick=async()=>{try{await copyText(researchPrompt());$("copy-status").textContent="Copied. Paste into a new ChatGPT conversation to request a fresh JSON feed."}catch(e){$("copy-status").textContent=e.message}};
$("synoptic-refresh").onclick=()=>{liveEnabled=true;$("synoptic-enabled").checked=true;writeStore("latodo-synoptic-enabled",true);ensureAstronomy(true);ensureLive(true)};
$("synoptic-stop").onclick=()=>{cancelLive();if(liveState){liveState.phase="stopped";applyLive()}};
$("synoptic-enabled").onchange=()=>{liveEnabled=$("synoptic-enabled").checked;writeStore("latodo-synoptic-enabled",liveEnabled);if(liveEnabled)ensureLive(true);else{cancelLive();liveState=null;applyLive()}};
window.addEventListener("hashchange",()=>setView(location.hash.slice(1),false));init();
