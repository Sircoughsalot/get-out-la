/* Public calendar adapters for Griffith Observatory and Star Party Silver Lake.
   Never execute third-party HTML/JS; extract factual schedule metadata only. */
(function(root){
"use strict";
const GO="https://griffithobservatory.lacity.gov/", SILVER="https://starpartysl.com/", NSN="https://nightsky.jpl.nasa.gov/";
const HERO="template--23976269381717__star_party_hero_qLE3tD", BLOG="template--23976269250645__featured_blog_posts_rm8TJK";
const statusIds=["griffith-star-parties","starpartysl.com","starpartysl-news","laas-night-sky-network"];
const norm=s=>String(s??"").toLowerCase().replace(/[^a-z0-9]+/g," ").trim();
function plain(s){return String(s??"").replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi," ").replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi," ").replace(/<[^>]*>/g," ").replace(/&#(x[0-9a-f]+|\d+);/gi,(_,n)=>{const v=n[0].toLowerCase()==="x"?parseInt(n.slice(1),16):Number(n);return v>0&&v<=0x10ffff?String.fromCodePoint(v):""}).replace(/&(amp|nbsp|ndash|mdash|rsquo|lsquo|quot|apos|#39|lt|gt);/gi,(_,n)=>({"amp":"&","nbsp":" ","ndash":"–","mdash":"—","rsquo":"’","lsquo":"‘","quot":'"',"apos":"'","#39":"'","lt":"<","gt":">"}[n.toLowerCase()]||"")).replace(/\s+/g," ").trim()}
function safeUrl(url,base){try{let u=new URL(url,base);return u.protocol==="https:"&&u.hostname===new URL(base).hostname?u.href:base}catch{return base}}
function validDate(d){return /^\d{4}-\d{2}-\d{2}$/.test(d)&&!isNaN(Date.parse(d))&&new Date(d+"T00:00:00Z").toISOString().slice(0,10)===d}
function isoTime(t){const m=String(t??"").match(/(?:^|[ T])(\d{2}):(\d{2})(?::\d{2})?$/);if(!m||+m[1]>23||+m[2]>59)return "";return (+m[1]%12||12)+":"+m[2]+" "+(+m[1]>=12?"PM":"AM")}
function humanTime(t){const m=String(t??"").match(/\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?/i);if(!m||+m[1]<1||+m[1]>12||+(m[2]||0)>59)return "";return +m[1]+":"+(m[2]||"00")+" "+m[3].toUpperCase()+"M"}
const span=(a,b)=>a?(b&&b!==a?a+" – "+b:a):"Time unknown";
const cancelled=s=>/cancel(?:led|ed|ation)|postponed|rescheduled|private event/i.test(s||"");
const inRange=(d,start,end)=>validDate(d)&&d>=start&&d<=end;
function event({id,title,date,time,venue,area,address,category,price=null,url,source,description,note="",statusLabel=""}){
 return {id,title,date,time,venue,area,address,category,price,priceLabel:price===0?"Free":price===null?"Price unknown":"From $"+price,url,linkType:"event",source,description,note,statusLabel};
}
function griffithRows(doc,start,end,category){
 if(!Array.isArray(doc?.events)||!Number.isInteger(doc.total_pages))throw Error("Unexpected Observatory calendar response");
 return doc.events.flatMap(e=>{
  const title=plain(e.title), date=String(e.start_date||"").slice(0,10), c=e.categories||[];
  if(!inRange(date,start,end)||!Array.isArray(c)||!c.some(x=>x.slug==="star-parties"||x.id===43)||cancelled(title+" "+(e.status||""))||e.status!=="publish"||!isoTime(e.start_date))return [];
  return [event({id:"astro:griffith:"+e.id,title:"Public Star Party at Griffith Observatory",date,time:span(isoTime(e.start_date),isoTime(e.end_date)),venue:"Griffith Observatory",area:"Griffith Park",address:"2800 E Observatory Rd, Los Angeles, CA 90027",category,price:0,url:safeUrl(e.url,GO),source:"Griffith Observatory — official calendar",description:"Public telescope viewing on the Observatory lawn, with local astronomy volunteers.",note:"Weather and observing conditions may affect access; check the event page before visiting."})];
 });
}
function laasRows(doc,start,end,category){
 if(!Array.isArray(doc?.events)||typeof doc.has_more!=="boolean")throw Error("Unexpected astronomical society calendar response");
 return doc.events.flatMap(e=>{
  const m=String(e.date||"").match(/^(\d{2})-(\d{2})-(\d{4})$/),d=m?m[3]+"-"+m[1]+"-"+m[2]:"";
  if(!inRange(d,start,end)||!/^star\s*party\s*silver\s*lake$/i.test(String(e.title||"").trim())||!e.public||cancelled(e.event_status_display)||String(e.state).toUpperCase()!=="CA"||!humanTime(e.start_time_display))return [];
  const a=[e.address1,e.city,e.state,e.zip_code].filter(Boolean).join(", "), standard=/3700\s+sunset/i.test(a);
  return [event({id:"astro:laas:"+e.event_id,title:"Star Party Silver Lake",date:d,time:span(humanTime(e.start_time_display),humanTime(e.end_time_display)),venue:standard?"Sunset Triangle Plaza":e.address1||"Silver Lake (check location)",area:"Silver Lake",address:a,category,price:0,url:NSN+"events/laas/"+encodeURIComponent(e.event_id)+"/",source:"Los Angeles Astronomical Society · Star Party Silver Lake",description:"Public community astronomy gathering with telescope viewing.",note:"Listed by the astronomy club, not necessarily confirmed by the Star Party organizer. Check starpartysl.com before visiting.",statusLabel:"Organizer confirmation needed"})];
 });
}
const months="january february march april may june july august september october november december".split(" ");
function dateIn(text){
 const m=String(text).match(/\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s+(20\d{2})\b/i);
 if(!m)return ""; const mo=months.findIndex(x=>x.startsWith(m[1].toLowerCase().slice(0,3)))+1,d=m[3]+"-"+String(mo).padStart(2,"0")+"-"+m[2].padStart(2,"0");return validDate(d)?d:"";
}
function fromSilver(text,title,url,kind,start,end,category){
 const date=dateIn(text), t=humanTime(text), v=text.match(/\bat\s+([^.!;]{2,100})\s*$/i);
 if(!inRange(date,start,end)||!t||cancelled(text+" "+title))return null;
 const standard=kind==="home"||/^star\s*party\s*silver\s*lake$/i.test(title);
 const venue=v?plain(v[1]):"Silver Lake (check organizer)";
 return event({id:"astro:silver:"+kind+":"+date+":"+norm(title),title:standard?"Star Party Silver Lake":title,date,time:t,venue,area:standard?"Silver Lake":"Los Angeles",address:"",category,price:standard||/\bfree\b/i.test(text)?0:null,url,source:"Star Party Silver Lake — official announcement",description:"Dated stargazing event announcement from Star Party Silver Lake.",note:"Confirm exact location, access and weather on the organizer’s event page.",statusLabel:v?"":"Confirm meeting location"});
}
function silverHome(doc,start,end,category){
 const html=doc?.[HERO];if(typeof html!=="string"||!/COSMIC HAPPENINGS/i.test(html))throw Error("Organizer home announcement section unavailable");
 return [...html.matchAll(/<p\b[^>]*>([\s\S]*?)<\/p>/gi)].flatMap(m=>{
  const t=plain(m[1]);if(!/star\s*party\s*silver\s*lake\s*:/i.test(t))return [];
  const e=fromSilver(t,"Star Party Silver Lake",SILVER,"home",start,end,category);return e?[e]:[];
 });
}
function silverBlog(doc,start,end,category){
 const html=doc?.[BLOG];if(typeof html!=="string"||!/featured-blog-posts-card/i.test(html))throw Error("Organizer news section unavailable");
 return html.split(/data-testid=["']featured-blog-posts-card["']/i).slice(1).flatMap(card=>{
  const a=card.match(/<a\b[^>]*class=["'][^"']*featured-blog-posts-card__title-row[^"']*["'][^>]*href=["']([^"']+)["'][^>]*>([\s\S]*?)<\/a>/i);
  if(!a||!/<span\b[^>]*>\s*Events\s*<\/span>/i.test(a[2]))return [];
  const title=plain(a[2].match(/<h[1-6]\b[^>]*>([\s\S]*?)<\/h[1-6]>/i)?.[1]);
  const desc=card.match(/<rte-formatter\b[^>]*class=["'][^"']*blog-post-card__content-text[^"']*["'][^>]*>([\s\S]*?)<\/rte-formatter>/i);
  if(!title||!desc)return [];
  const text=plain(desc[1].replace(/<a\b[^>]*>[\s\S]*?<\/a>/gi,""));
  const e=fromSilver(text,title,safeUrl(a[1],SILVER),"blog",start,end,category);return e?[e]:[];
 });
}
function astroKey(e){
 if(/star\s*party/i.test(e.title)&&/griffith observatory/i.test(e.venue+" "+e.title))return "griffith|"+e.date;
 if(/^star\s*party\s*silver\s*lake$/i.test(e.title.trim()))return "silver|"+e.date;
 return "other|"+norm(e.title)+"|"+e.date+"|"+norm(e.time)+"|"+norm(e.venue);
}
function merge(rows){
 const out=new Map();
 for(const e of rows){
  const k=astroKey(e),old=out.get(k);
  if(!old){out.set(k,e);continue}
  if(k.startsWith("silver|")){
   const official=e.id.startsWith("astro:silver:")?e:old.id.startsWith("astro:silver:")?old:null;
   const club=e.id.startsWith("astro:laas:")?e:old.id.startsWith("astro:laas:")?old:null;
   if(official&&club){out.set(k,{...official,venue:/check organizer/i.test(official.venue)?club.venue:official.venue,address:official.address||club.address,source:"Star Party Silver Lake · Los Angeles Astronomical Society",note:"Organizer announcement and supporting astronomy club calendar. Club observing schedule: "+club.time+". Confirm latest announcement and weather.",statusLabel:""});continue}
  }
 }
 return [...out.values()];
}
async function fetchJSON(url,signal){
 const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),12000),abort=()=>controller.abort();
 if(signal?.aborted)controller.abort();else signal?.addEventListener("abort",abort,{once:true});
 try{
  const response=await fetch(url,{signal:controller.signal,cache:"no-cache",credentials:"omit",headers:{Accept:"application/json"}});
  if(!response.ok)throw Error("HTTP "+response.status);
  const type=response.headers.get("content-type")||"";
  if(!/json/i.test(type))throw Error("Non-JSON response");
  return await response.json();
 }finally{clearTimeout(timeout);signal?.removeEventListener("abort",abort)}
}
async function load({start,end,category,signal,onPart}){
 const q=(url,params)=>url+"?"+new URLSearchParams(params).toString();
 const tasks=[
  ["griffith-star-parties",async()=>{
   let events=[],page=1,total=1;do{const j=await fetchJSON(q(GO+"wp-json/tribe/events/v1/events",{categories:"43",start_date:start,end_date:end,per_page:"50",page:String(page)}),signal);events.push(...griffithRows(j,start,end,category));total=j.total_pages;page++;if(page>20&&page<=total)throw Error("Calendar pagination limit");}while(page<=total);
   return events;
  }],
  ["starpartysl.com",async()=>silverHome(await fetchJSON(q("/_astro/silver-home",{sections:HERO}),signal),start,end,category)],
  ["starpartysl-news",async()=>silverBlog(await fetchJSON(q("/_astro/silver-news",{sections:BLOG}),signal),start,end,category)],
  ["laas-night-sky-network",async()=>{
   let rows=[],offset=0;for(let page=0;page<20;page++){
    const j=await fetchJSON(q("/_astro/laas",{club_id:"451",event_date_begin:start,event_date_end:end,view:"list",offset:String(offset),limit:"100"}),signal);
    rows.push(...laasRows(j,start,end,category));if(!j.has_more)return rows;
    if(!j.events.length)throw Error("Calendar pagination stopped early");offset+=j.events.length;
   }throw Error("Calendar pagination limit");
  }]
 ];
 const parts={};await Promise.all(tasks.map(async ([id,get])=>{
  try{const events=await get();parts[id]={ok:true,events,audit:{id,status:id==="griffith-star-parties"?"checked":"partial",detail:"Public calendar checked "+start+" to "+end+"; "+events.length+" explicit matching dated listings. Other announcements or changes may not be reflected."}}}
  catch(e){parts[id]={ok:false,events:[],audit:{id,status:"inaccessible",detail:"Calendar refresh unavailable; retained saved records. "+String(e.message||e).slice(0,100)}}}
  if(!signal?.aborted)onPart?.({...parts});
 }));
 return parts;
}
function sourceId(e){const id=String(e.id||"");if(id.startsWith("astro:griffith:"))return "griffith-star-parties";if(id.startsWith("astro:laas:"))return "laas-night-sky-network";if(id.startsWith("astro:silver:home:"))return "starpartysl.com";if(id.startsWith("astro:silver:blog:"))return "starpartysl-news";return ""}
function combine(base,seed,state){
 const originals=base.events.filter(e=>!sourceId(e));
 const saved=merge([...(seed?.events||[]),...base.events.filter(e=>sourceId(e))]);
 const retained=saved.filter(e=>!state||e.date<state.start||e.date>state.end||!state.parts[sourceId(e)]?.ok);
 const updated=state?Object.values(state.parts).flatMap(p=>p.events):[];
 // Keep the more detailed, researched note for dates with discrepancies until the organizer confirms.
 const annotated=updated.map(e=>{
  if(!e.id.startsWith("astro:laas:"))return e;
  const prior=saved.find(s=>s.id===e.id);
  return prior?.statusLabel?{...e,note:prior.note,statusLabel:prior.statusLabel}:e;
 });
 const astronomy=merge([...annotated,...retained]), keys=new Set(astronomy.map(astroKey));
 const audits=new Map([...base.audit,...(seed?.audit||[])].map(a=>[a.id,a]));
 if(state)for(const p of Object.values(state.parts))audits.set(p.audit.id,p.audit);
 return {...base,events:[...astronomy,...originals.filter(e=>!keys.has(astroKey(e)))],audit:[...audits.values()]};
}
const api={load,combine,merge,astroKey,griffithRows,laasRows,silverHome,silverBlog,dateIn,humanTime,sourceId,statusIds};
if(typeof module==="object"&&module.exports)module.exports=api;else root.Astronomy=api;
})(typeof window!=="undefined"?window:globalThis);
