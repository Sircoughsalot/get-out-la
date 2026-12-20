/* GET OUT, LA! Recurring happy-hour directory with LA-local schedule math.
   Active = the published window contains the current wall-clock time,
   and the start/service date has no recorded closure. Not live venue status. */
(function(root){
"use strict";
const TZ="America/Los_Angeles",DAY=["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
const laFormat=new Intl.DateTimeFormat("en-US",{timeZone:TZ,year:"numeric",month:"2-digit",day:"2-digit",weekday:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const displayFormat=new Intl.DateTimeFormat("en-US",{timeZone:TZ,weekday:"long",month:"short",day:"numeric",hour:"numeric",minute:"2-digit",hour12:true});
const validTime=s=>typeof s==="string"&&/^([01]\d|2[0-3]):[0-5]\d$/.test(s);
const min=s=>Number(s.slice(0,2))*60+Number(s.slice(3));
function laTime(date=new Date()){
 const p=Object.fromEntries(laFormat.formatToParts(date).map(x=>[x.type,x.value]));
 return {date:p.year+"-"+p.month+"-"+p.day,day:DAY.indexOf(p.weekday),minute:Number(p.hour)*60+Number(p.minute)};
}
function shiftDate(date,offset){const d=new Date(date+"T12:00:00Z");d.setUTCDate(d.getUTCDate()+offset);return d.toISOString().slice(0,10)}
function timeLabel(n){const h=Math.floor((n%1440)/60),m=n%60;return (h%12||12)+(m?":"+String(m).padStart(2,"0"):"")+" "+(h<12?"AM":"PM")}
function dayLabel(days){
 const s=[...new Set(days)].sort((a,b)=>a-b);
 if(s.length===7)return "Daily";
 if(s.join(",")==="1,2,3,4,5")return "Mon–Fri";
 if(s.join(",")==="1,2,3,4")return "Mon–Thu";
 if(s.join(",")==="0,6")return "Sat–Sun";
 if(s.join(",")==="0,1,2,3,4")return "Sun–Thu";
 if(s.join(",")==="0,2,3,4,5,6")return "Tue–Sun";
 if(s.join(",")==="0,1,4,5,6")return "Thu–Mon";
 return s.map(d=>DAY[d]).join(", ");
}
function rangeLabel(w){return timeLabel(min(w.start))+"–"+timeLabel(min(w.end))}
function validData(data){
 if(!data||data.timezone!==TZ||!Array.isArray(data.venues)||typeof data.verified!=="string")return false;
 const ids=new Set();
 return data.venues.every(v=>{
  if(!v||typeof v.id!=="string"||ids.has(v.id)||!v.name||!v.area||!v.url||!Array.isArray(v.windows)||!v.windows.length)return false;
  ids.add(v.id);
  return v.windows.every(w=>Array.isArray(w.days)&&w.days.length>0&&w.days.every(d=>Number.isInteger(d)&&d>=0&&d<=6)&&validTime(w.start)&&validTime(w.end)&&w.start!==w.end);
 });
}
function windowsFor(venue,at,offset){
 const day=(at.day+offset+7*10)%7,date=shiftDate(at.date,offset);
 if((venue.closedDates||[]).includes(date))return [];
 return venue.windows.filter(w=>w.days.includes(day)).map(w=>{
  const start=min(w.start),end=min(w.end),overnight=end<=start;
  return {start:offset*1440+start,end:offset*1440+end+(overnight?1440:0),w,serviceDate:date,day,offset};
 });
}
function status(venue,at){
 const prev=windowsFor(venue,at,-1).filter(w=>w.end>0),today=windowsFor(venue,at,0);
 const relevant=[...prev,...today].sort((a,b)=>a.start-b.start);
 const active=relevant.filter(w=>w.start<=at.minute&&at.minute<w.end);
 if(active.length){const current=active.reduce((a,b)=>a.end>=b.end?a:b);return {state:"active",current,today:relevant,next:null}}
 const next=today.find(w=>w.start>at.minute);
 if(next)return {state:"upcoming",current:null,today:relevant,next};
 return {state:relevant.length?"ended":"none",current:null,today:relevant,next:null};
}
function evaluate(data,date=new Date()){
 const at=laTime(date),rows=data.venues.map(venue=>({venue,...status(venue,at)}));
 return {at,rows,activeCount:rows.filter(r=>r.state==="active").length};
}
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function safe(url){try{const u=new URL(url);return u.protocol==="https:"||u.protocol==="http:"?u.href:""}catch{return ""}}
function link(url,label){const u=safe(url);return u?'<a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>':""}
function statusLabel(row,at){
 if(row.state==="active"){const end=row.current.end;return "Ends "+timeLabel(end)+(end>=1440?" tomorrow":"")}
 if(row.state==="upcoming")return "Starts "+timeLabel(row.next.start);
 if(row.state==="ended")return "Finished today";
 if((row.venue.closedDates||[]).includes(at.date))return "Published closure today";
 return "Not scheduled today";
}
function rowHTML(row,at){
 const v=row.venue,current=row.state==="active",state=current?"Active now":row.state==="upcoming"?"Later today":row.state==="ended"?"Finished":"Not today";
 const hours=v.windows.map(w=>'<div><strong>'+esc(dayLabel(w.days))+'</strong> '+esc(rangeLabel(w))+(min(w.end)<min(w.start)&&min(w.end)!==0?' <small>(next day)</small>':'')+'</div>').join("");
 const maps="https://www.google.com/maps/search/?api=1&query="+encodeURIComponent(v.address||v.name+", "+v.area+", California");
 return '<article class="hh-card '+(current?"hh-card-active":"")+'"><div class="hh-card-top"><div><h3>'+esc(v.name)+'</h3><div class="hh-area">'+esc(v.area)+'</div></div><span class="hh-status hh-'+esc(row.state)+'">'+esc(state)+'</span></div><div class="hh-current-time">'+esc(statusLabel(row,at))+(current?'<span class="hh-live-dot" aria-hidden="true"></span>':'')+'</div><div class="hh-weekly">'+hours+'</div>'+(v.deal?'<p class="hh-deal">'+esc(v.deal)+'</p>':'')+(v.note?'<p class="hh-note">'+esc(v.note)+'</p>':'')+'<div class="hh-address">'+esc(v.address)+'</div><div class="entry-actions">'+link(v.menuUrl||v.url,"Menu / info ↗")+(v.menuUrl&&v.menuUrl!==v.url?link(v.url,"Hours ↗"):"")+link(maps,"Map ↗")+'</div></article>';
}
let refresh=()=>{};
function mount(doc,fallback){
 const $=id=>doc.getElementById(id),nav=$("happy-nav-count"),section=$("happy-view"),list=$("happy-list");
 if(!nav||!section||!list)return;
 let data=validData(fallback)?fallback:null,mode="active",filterArea="",query="",lastPaint="",lastHomePaint="",revision=0;
 const area=$("happy-area"),search=$("happy-search"),counter=$("happy-active-count"),matches=$("happy-matches"),clock=$("happy-clock"),scope=$("happy-scope");
 const home=$("happy-home"),homeCount=$("happy-home-count"),homeNote=$("happy-home-note"),homeList=$("happy-home-list");
 function syncAreas(){
  if(!data)return;
  const names=[...new Set(data.venues.map(v=>v.area))].sort((a,b)=>a.localeCompare(b));
  area.innerHTML='<option value="">All neighborhoods</option>'+names.map(n=>'<option value="'+esc(n)+'">'+esc(n)+'</option>').join("");
  area.value=names.includes(filterArea)?filterArea:"";filterArea=area.value;
 }
 function render(date=new Date()){
  if(!data){nav.textContent="—";counter.textContent="—";if(homeCount)homeCount.textContent="—";if(homeList)homeList.textContent="Schedules currently unavailable.";list.innerHTML='<div class="empty">Happy-hour schedules are unavailable.</div>';scope.textContent="";return}
  const result=evaluate(data,date),{at,rows,activeCount}=result;
  const label=activeCount.toLocaleString("en-US"),navLabel=label+" now";
  if(nav.textContent!==navLabel)nav.textContent=navLabel;
  nav.closest("button").setAttribute("aria-label","Happy Hours, "+label+" scheduled active now");
  if(counter.textContent!==label)counter.textContent=label;
  if(homeCount&&homeCount.textContent!==label)homeCount.textContent=label;
  if(homeNote)homeNote.textContent=data.venues.length+" venues · Los Angeles time · based on published hours";
  const homeKey=[at.date,at.minute,revision].join("|");
  if(home&&!home.hidden&&homeList&&homeKey!==lastHomePaint){
   lastHomePaint=homeKey;
   const active=rows.filter(r=>r.state==="active").sort((a,b)=>a.current.end-b.current.end||a.venue.name.localeCompare(b.venue.name));
   const upcoming=rows.filter(r=>r.state==="upcoming").sort((a,b)=>a.next.start-b.next.start||a.venue.name.localeCompare(b.venue.name));
   const sample=(active.length?active:upcoming).slice(0,3);
   homeList.innerHTML=sample.length?sample.map(r=>'<div class="hh-home-item"><div><strong>'+esc(r.venue.name)+'</strong><span>'+esc(r.venue.area)+'</span></div><div class="hh-home-time">'+esc(statusLabel(r,at))+'</div><div class="hh-home-deal">'+esc(r.venue.deal||"Check venue menu")+'</div><div class="hh-home-links">'+link(r.venue.menuUrl||r.venue.url,"Menu ↗")+'</div></div>').join(""):'<p>No scheduled happy hours remaining today. Browse the full directory for other days.</p>';
  }
  clock.textContent=displayFormat.format(date)+" PT";
  scope.textContent=data.venues.length+" tracked venues · schedules checked "+data.verified+". Based on posted hours; holidays, private events and last-minute changes may affect availability.";
  if(section.hidden)return;
  const paintKey=[at.date,at.minute,mode,filterArea,query,revision].join("|");
  if(paintKey===lastPaint)return;lastPaint=paintKey;
  const rank={active:0,upcoming:1,ended:2,none:3};
  const text=String(query).toLowerCase().trim();
  const filtered=rows.filter(r=>(mode==="all"||mode==="active"&&r.state==="active"||mode==="today"&&r.today.length)&&(!filterArea||r.venue.area===filterArea)&&(!text||[r.venue.name,r.venue.area,r.venue.address,r.venue.deal].join(" ").toLowerCase().includes(text)));
  filtered.sort((a,b)=>rank[a.state]-rank[b.state]||(a.state==="active"?a.current.end-b.current.end:a.state==="upcoming"?a.next.start-b.next.start:0)||a.venue.name.localeCompare(b.venue.name));
  matches.textContent=filtered.length+" "+(filtered.length===1?"venue":"venues")+(mode==="active"?" active and matching filters":mode==="today"?" with a window today":" matching filters");
  list.innerHTML=filtered.map(r=>rowHTML(r,at)).join("")||'<div class="empty"><strong>'+ (mode==="active"?"No matching happy hours active right now":"No happy hours match these filters")+'</strong><span>Try another neighborhood, clear your search or look at the full schedule.</span>'+(mode==="active"?'<button class="outline" data-hh-mode="today">See today’s schedules</button>':"")+'</div>';
 }
 refresh=render;
 section.addEventListener("click",e=>{const b=e.target.closest("[data-hh-mode]");if(!b)return;mode=b.dataset.hhMode;section.querySelectorAll(".hh-mode").forEach(x=>{const active=x.dataset.hhMode===mode;x.classList.toggle("active",active);x.setAttribute("aria-pressed",String(active))});render()});
 search.addEventListener("input",()=>{query=search.value;render()});
 area.addEventListener("change",()=>{filterArea=area.value;render()});
 syncAreas();render();
 if(root.location?.protocol!=="file:")root.fetch("assets/happy-hours.json",{cache:"no-cache"}).then(r=>{if(!r.ok)throw Error("HTTP "+r.status);return r.json()}).then(next=>{if(validData(next)){data=next;revision++;syncAreas();render()}}).catch(()=>{});
 root.setInterval(()=>render(),15000);
 doc.addEventListener("visibilitychange",()=>{if(!doc.hidden)render()});
}
const api={laTime,status,evaluate,validData,timeLabel,dayLabel,rangeLabel,windowsFor,rowHTML,render:()=>refresh()};
if(typeof module==="object"&&module.exports)module.exports=api;
else {root.HappyHours=api;mount(root.document,root.LA_HAPPY_HOURS)}
})(typeof window!=="undefined"?window:globalThis);
