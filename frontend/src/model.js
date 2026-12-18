export const grades=['low','moderate','high','severe','no-travel','unknown'];
export const labels=['Low','Moderate','High','Severe','No travel','Unknown'];
export const colors=['#4ed5a4','#e1bc61','#f39360','#f66576','#d18afa','#9aadb9'];
export const routeColors=['#6fe1c3','#8aabff','#eab66f'];
export const displayRisk = r => labels[grades.indexOf(r)] ?? 'Unknown';
export const float = (x, n=1) => x!==null && x!==undefined && Number.isFinite(Number(x)) ? Number(x).toFixed(n) : '—';
export const time = x => !x || Number.isNaN(Date.parse(x)) ? '—' : new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric', hour:'2-digit',minute:'2-digit',timeZone:'UTC',timeZoneName:'short'}).format(new Date(x));
export const duration = x => !Number.isFinite(x) ? '—' : `${Math.floor(Math.round(x)/60)}h ${Math.round(x)%60}m`;
export const initialDeparture=()=>new Date(Date.now()+3600000).toISOString().slice(0,16);
export const projection = points => {
 const m=([x,y])=>[x,Math.log(Math.tan(Math.PI/4+Math.max(-85,Math.min(85,y))*Math.PI/360))*180/Math.PI];
 const coords=points.map(m);
 if(!coords.length) return ()=>[400,225];
 let [a,b]=coords[0], c=a,d=b;
 for(const [x,y] of coords){a=Math.min(a,x); b=Math.min(b,y); c=Math.max(c,x); d=Math.max(d,y)}
 const s=Math.min(680/Math.max(c-a,.01),340/Math.max(d-b,.01));
 return p=>{const [x,y]=m(p);return [400+(x-(a+c)/2)*s,225-(y-(b+d)/2)*s]};
};
export function corridorSamples(routes,hour){
 const all=new Map();
 for(const route of routes)for(const c of route.checkpoints){
   const risk=c.forecast?.[hour]; if(!Number.isInteger(risk)||risk<0||risk>4)continue;
   const k=`${c.lon.toFixed(3)},${c.lat.toFixed(3)}`;
   const old=all.get(k);
   if(!old || old.risk<risk)all.set(k,{...c,key:k,risk});
 }
 return [...all.values()];
}
