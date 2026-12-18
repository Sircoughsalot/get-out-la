/* Event Synoptic's public, documented read-only REST API.
   No API key is required for anonymous usage. Respect the 20 requests/minute
   limit and keep the provider's ticket redirects and attribution intact. */
(function (root) {
"use strict";
const API="https://go.eventsynoptic.com/api/v1/events";
const ZONE="America/Los_Angeles";
const PAGE_SIZE=25;
const RATE_SPACING=3200;
const localFormat=new Intl.DateTimeFormat("en-US",{timeZone:ZONE,year:"numeric",month:"2-digit",day:"2-digit",hour:"numeric",minute:"2-digit",hour12:true});
const offsetFormat=new Intl.DateTimeFormat("en-US",{timeZone:ZONE,timeZoneName:"longOffset"});
const offsetMs=ms=>{
 const val=offsetFormat.formatToParts(new Date(ms)).find(x=>x.type==="timeZoneName").value;
 const m=val.match(/GMT([+-])(\d{2}):(\d{2})/);
 return m?(m[1]==="-"?-1:1)*(+m[2]*60+ +m[3])*60000:0;
};
function midnight(d){
 const utc=Date.parse(d+"T00:00:00Z");let guess=utc;
 for(let i=0;i<3;i++)guess=utc-offsetMs(guess);
 return new Date(guess).toISOString();
}
function nextDay(d){const t=new Date(d+"T12:00:00Z");t.setUTCDate(t.getUTCDate()+1);return t.toISOString().slice(0,10)}
function localParts(iso){const d=new Date(iso);if(!Number.isFinite(d.valueOf()))return null;const p=Object.fromEntries(localFormat.formatToParts(d).map(x=>[x.type,x.value]));return {date:p.year+"-"+p.month+"-"+p.day,time:p.hour+":"+p.minute+" "+p.dayPeriod}}
const text=x=>typeof x==="string"?x:"";
function categoryFor(e,categories){
 const tag=(Array.isArray(e.tags)?e.tags:[]).map(x=>String(x).toLowerCase().replace(/^#/,""));
 const has=(...t)=>t.some(x=>tag.includes(x));const title=text(e.title).toLowerCase();
 if(has("comedy","improv","standup","stand-up","magic")||/\b(comedy|improv|stand-up|open mic comedy|magic show)\b/.test(title))return categories[3];
 if(has("film","cinema","screening","arthouse"))return categories[2];
 if(has("sport","sports","fitness","outdoors","hiking","basketball","football","soccer","hockey","baseball"))return categories[7];
 if(has("theater","theatre","musical","ballet","opera","dance-performance"))return categories[4];
 if(has("party","techno","house","edm","dj","rave","nightlife","electronic"))return categories[0];
 if(has("concerts","concert","music","jazz","rock","pop","classical"))return categories[1];
 if(has("art","gallery","museum","workshop","exhibition"))return categories[5];
 return categories[6];
}
function convert(e,categories){
 if(!e||!e.id||!e.title)return null;
 const dt=localParts(e.start);if(!dt)return null;
 const p=e.provenance||{},v=e.venue||{},links=e.links||{};
 const price=e.price_from_usd===null||e.price_from_usd===undefined||e.price_from_usd===""?null:Number(e.price_from_usd);
 const min=Number.isFinite(price)&&price>=0?price:null;
 const cancelled=Boolean(p.cancelled_at_source)||p.still_listed===false||Boolean(p.delisted_since);
 const confidence=text(p.confidence);
 const note=["Event Synoptic · "+(text(e.source)||"Underlying source unspecified"),confidence?"Source confidence: "+confidence:"",cancelled?"Cancelled or delisted at source — verify before relying":confidence==="low"?"Older listing — verify before relying":"",text(p.note),p.price_as_of?"Price timestamp: "+String(p.price_as_of).slice(0,10):"",e.popularity?.sold_out?"Sold out indicated by source":""].filter(Boolean).join(" · ");
 const age=[Number.isFinite(e.min_age)?"Minimum age "+e.min_age:"",...(Array.isArray(e.entry_requirements)?e.entry_requirements.filter(x=>typeof x==="string"):[])].filter(Boolean).join(" · ");
 return {id:"synoptic:"+e.id,title:String(e.title),...dt,venue:text(v.name)||"Venue not announced",address:text(v.address),area:"",category:categoryFor(e,categories),price:min,priceLabel:min===null?"Price unknown":min===0?"Free":"From $"+min.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2}),url:text(links.tickets)||"https://eventsynoptic.com/on/"+dt.date,linkType:links.tickets?"event":"calendar",source:"Event Synoptic"+(e.source?" · "+e.source:""),description:[Array.isArray(e.artists)&&e.artists.length?"Artists: "+e.artists.join(", "):"",text(e.description).slice(0,650)].filter(Boolean).join(" · "),note,age,statusLabel:cancelled?"Cancelled / delisted — verify":confidence==="low"?"Low source confidence — verify":e.popularity?.sold_out?"Sold out listed":"",mapUrl:text(links.maps)||text(links.map)||""};
}
function abortError(){return new DOMException("Cancelled","AbortError")}
function wait(ms,signal){return new Promise((resolve,reject)=>{if(signal?.aborted){reject(abortError());return}const onAbort=()=>{clearTimeout(t);reject(abortError())};const t=setTimeout(()=>{signal?.removeEventListener("abort",onAbort);resolve()},ms);signal?.addEventListener("abort",onAbort,{once:true})})}
function createClient({fetcher=root.fetch?.bind(root),spacing=RATE_SPACING,proxy=true}={}){
 let last=0,transport=null;
 async function call(start,end,page,signal){
  if(signal?.aborted)throw abortError();
  const delay=Math.max(0,last+spacing-Date.now());if(delay)await wait(delay,signal);
  if(signal?.aborted)throw abortError();
  const query=new URLSearchParams({from:midnight(start),to:midnight(nextDay(end)),limit:String(PAGE_SIZE),page:String(page)}).toString();
  const direct=API+"?"+query, proxied="/_synoptic/events?"+query;
  const request=async url=>{last=Date.now();const res=await fetcher(url,{signal,cache:"no-store",headers:{Accept:"application/json"}});if(!res.ok){const err=new Error("Event Synoptic returned HTTP "+res.status+(res.status===429?" (rate limit; try again later)":""));err.status=res.status;throw err}const j=await res.json();if(!Array.isArray(j.events)||!Number.isFinite(Number(j.total_found))||Number(j.page)!==page)throw new Error("Unexpected Event Synoptic response or pagination mismatch");return j};
  if(transport==="proxy")return request(proxied);
  try{const j=await request(direct);transport="direct";return j}
  catch(e){if(e.name==="AbortError"||e.status||!proxy||transport==="direct"||!(e instanceof TypeError))throw e;
   // Browser network/CORS failure only: use the documented Netlify same-origin rewrite.
   // Never switch transport to circumvent an HTTP denial or the provider's rate limits.
   const delay=Math.max(0,last+spacing-Date.now());if(delay)await wait(delay,signal);const j=await request(proxied);transport="proxy";return j;}
 }
 async function load({start,end,categories,signal,onPage=()=>{}}){
  let page=1,total=0,firstTotal=null,changed=false,duplicates=0,skipped=0,outside=0,seen=new Map(),events=[];
  while(true){
   if(signal?.aborted)throw abortError();
   const response=await call(start,end,page,signal);
   let current=Number(response.total_found);if(firstTotal===null)firstTotal=current;else if(current!==firstTotal)changed=true;
   total=Math.max(total,current);
   if(response.events.length===0&&seen.size<total)throw new Error("API returned an empty page before all listings were retrieved");
   let fresh=0;
   for(const item of response.events){
    if(!item||!item.id){skipped++;continue}
    const id=String(item.id);if(seen.has(id)){duplicates++;continue}
    seen.set(id,true);fresh++;
    const ev=convert(item,categories);if(!ev)skipped++;else if(ev.date>=start&&ev.date<=end)events.push(ev);else outside++;
   }
   onPage({events:events.slice(),received:seen.size,total,page,complete:false,skipped,outside,duplicates,changed});
   if(seen.size>=total||response.events.length<PAGE_SIZE||page*PAGE_SIZE>=total)break;
   if(!fresh)throw new Error("API repeated a page; completeness cannot be verified");
   page++;
  }
  const complete=seen.size>=total&&!changed&&skipped===0&&duplicates===0;
  return {events,received:seen.size,total,page,complete,skipped,outside,duplicates,changed,updated:new Date().toISOString()};
 }
 return {load};
}
const exported={createClient,convert,categoryFor,midnight,nextDay,localParts,PAGE_SIZE};if(typeof module!=="undefined"&&module.exports)module.exports=exported;else root.Synoptic=exported;
})(typeof window!=="undefined"?window:globalThis);
