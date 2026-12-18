import React, {useMemo,useState,useRef} from 'react';
import {createRoot} from 'react-dom/client';
import {grades,labels,colors,routeColors,displayRisk,float,time,duration,projection,corridorSamples,initialDeparture} from './model.js';
import './style.css';
import topology from 'us-atlas/states-10m.json';
import { feature } from 'topojson-client';
const states=feature(topology,topology.objects.states).features.filter(s=>Number(s.id)<=56&&!['02','15'].includes(s.id));

const defaultForm=()=>({origin:'Chicago, IL',destination:'Detroit, MI',departure:initialDeparture(),loadLb:'35000',interval:25,mode:'demo'});
function Risk({value}){
 return <span className="risk" style={{'--risk':colors[grades.indexOf(value)]??colors[5]}}><i/>{displayRisk(value)}</span>;
}
function RouteMap({routes,active,onSelect,onCheckpoint,checkpoint,hour,layer}){
 const transform=useMemo(()=>projection(routes.flatMap(r=>r.geometry)),[routes]);
 const heat=useMemo(()=>layer?corridorSamples(routes,hour):[],[routes,hour,layer]);
 const boundaries=useMemo(()=>{
   if(!routes.length)return [];
   return states.map(s=>({id:s.id,path:(s.geometry.type==='MultiPolygon'?s.geometry.coordinates:[s.geometry.coordinates]).flat()
    .map(ring=>ring.map((p,i)=>`${i?'L':'M'}${transform(p).map(n=>n.toFixed(1)).join(',')}`).join(' ')+'Z').join(' ')}));
 },[routes,transform]);
 const paths=useMemo(()=>routes.map((r,i)=>({...r,color:routeColors[i%routeColors.length],path:r.geometry.map((p,j)=>`${j?'L':'M'}${transform(p).join(',')}`).join(' ')})),[routes,transform]);
 const origin=paths[0]?.geometry[0],dest=paths[0]?.geometry.at(-1);
 return <svg className="map" viewBox="0 0 800 450" aria-label="Trip corridor map, checkpoint details are also available in the table" role="img">
 <defs><pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M 32 0 L 0 0 0 32" fill="none" stroke="#22373c" strokeWidth="1"/></pattern>
 {colors.slice(0,5).map((color,i)=><radialGradient id={'heat'+i} key={color}><stop stopColor={color} stopOpacity=".82"/><stop offset=".50" stopColor={color} stopOpacity=".55"/><stop offset="1" stopColor={color} stopOpacity="0"/></radialGradient>)}</defs>
 <rect width="800" height="450" fill="#101e23"/><rect width="800" height="450" fill="url(#grid)"/>
 <g aria-hidden="true">{boundaries.map(b=><path key={b.id} d={b.path} fill="#192c30" stroke="#305053" strokeWidth="1" fillRule="evenodd"/>)}<text x="24" y="34" fill="#9eb5bb" fontSize="12" letterSpacing="2">CORRIDOR MAP • NORTH UP</text><text x="762" y="36" fill="#b8d0d5" fontSize="17">↑</text><text x="761" y="54" fill="#b8d0d5" fontSize="10">N</text></g>
 {heat.map(c=>{const [x,y]=transform([c.lon,c.lat]);return <circle key={c.key} cx={x} cy={y} r={31} fill={`url(#heat${c.risk})`}/>})}
 {[...paths].sort((a,b)=>(a.id===active)-(b.id===active)).map(r=><g key={r.id}>
 <path d={r.path} fill="none" stroke="#080f12" strokeWidth={r.id===active?8:5} strokeLinejoin="round"/>
 <path d={r.path} fill="none" stroke={r.color} strokeWidth={r.id===active?4:2.4} strokeLinejoin="round" strokeDasharray={r.id===active?undefined:'6 4'} opacity={r.id===active?1:.72}/>
 <path d={r.path} fill="none" stroke="transparent" strokeWidth="14" className="clickable" onClick={()=>onSelect(r.id)}/>
 {r.checkpoints.map((c,i)=>{const [x,y]=transform([c.lon,c.lat]);const current=checkpoint===i&&active===r.id;return <circle key={i} cx={x} cy={y} r={current?7:r.id===active?4.5:2.4} fill={colors[grades.indexOf(c.risk)]??colors[5]} stroke={current?'white':'#101e23'} strokeWidth={current?2:1.5} className="clickable" onClick={()=>onCheckpoint(r.id,i)}><title>{r.name}, mile {float(c.mile)}, {displayRisk(c.risk)} · ETA {time(c.eta)}</title></circle>})}
 </g>)}
 {[origin,dest].map((p,i)=>{if(!p)return null; const [x,y]=transform(p);return <g key={i} pointerEvents="none"><circle cx={x} cy={y} r="8" stroke="#c9f9e0" fill="#173031"/><text x={x+12} y={y-9} fill="#e9f4f1" stroke="#101e23" strokeWidth="4" paintOrder="stroke" fontSize="13" fontWeight="bold">{i?'Destination':'Origin'}</text></g>})}
 {!paths.length&&<text x="400" y="234" textAnchor="middle" fill="#b4cccd" fontSize="18">Plan a trip to view the corridor</text>}
 </svg>
}

function App(){
 const [form,setForm]=useState(defaultForm);
 const [plan,setPlan]=useState(null), [active,setActive]=useState(null), [checkpoint,setCheckpoint]=useState(null), [hour,setHour]=useState(0), [layer,setLayer]=useState(true), [pending,setPending]=useState(false),[error,setError]=useState('');
 const controller=useRef(null);
 const routes=plan?.routes??[],selected=routes.find(r=>r.id===active),point=selected?.checkpoints[checkpoint];
 const forecastStamp=plan?.forecastStart&&Number.isFinite(Date.parse(plan.forecastStart))?new Date(Date.parse(plan.forecastStart)+hour*3600000).toISOString():null;
 const pick=(id,i=null)=>{setActive(id);setCheckpoint(i)};
 const update=(k,v)=>setForm(f=>({...f,[k]:v}));
 async function run(e){
  e.preventDefault();
  if(!form.origin.trim()||!form.destination.trim()||!form.departure){setError('Enter both locations and a UTC departure time.');return}
  if(form.origin.trim().toLowerCase()===form.destination.trim().toLowerCase()){setError('Choose different locations for origin and destination.');return}
  controller.current?.abort();const c=new AbortController();controller.current=c;
  setError('');setPending(true);setPlan(null);setCheckpoint(null);setHour(0);
  try{
   const res=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...form,origin:form.origin.trim(),destination:form.destination.trim(),departure:new Date(form.departure+'Z').toISOString(),loadLb:Number(form.loadLb)}),signal:c.signal});
   const body=await res.json().catch(()=>null);
   if(!res.ok)throw new Error(typeof body?.error==='string'?body.error:'Could not load a route plan. Try again or use the demo.');
   if(!Array.isArray(body?.routes)||!body.routes.every(r=>Array.isArray(r.geometry)&&Array.isArray(r.checkpoints)))throw new Error('The route service returned an unexpected response.');
   if(controller.current!==c)return;
   setPlan(body);pick(body.recommendedId??body.routes[0]?.id??null);
  }catch(ex){if(!c.signal.aborted&&controller.current===c)setError(ex.message==='Failed to fetch'?'Route service is unavailable. Check your connection and try again.':ex.message)}
  finally{if(controller.current===c)setPending(false)}
 }
 function reset(){controller.current?.abort();controller.current=null;setPending(false);setForm(defaultForm());setPlan(null);setError('');setCheckpoint(null);setHour(0)}
 return <><header><a className="brand" href="./"><span>◈</span> Routewatch</a><span className="headtag">TRIP PLANNING / WEATHER RISK</span></header>
 <main>
 <div className="heading"><div><div className="eyebrow">DISPATCH TOOL / REVIEW BUILD</div><h1>Plan around the weather.</h1><p>Compare truck routes against the weather expected when you reach each checkpoint.</p></div><div className="unitBadge">MI / LB / MPH<br/><span>Times shown in UTC</span></div></div>
 <div className="layout">
 <section className="panel inputs" aria-labelledby="trip"><div className="eyebrow">01 / TRIP DETAILS</div><h2 id="trip">Set your route</h2>
 <form onSubmit={run}>
 <div className="seg" role="group" aria-label="Data mode">{['demo','live'].map(m=><button key={m} type="button" aria-pressed={form.mode===m} onClick={()=>setForm(f=>m==='demo'?({...f,mode:m,origin:'Chicago, IL',destination:'Detroit, MI'}):({...f,mode:m}))}>{m==='demo'?'Demo':'Live'}</button>)}</div>
 <p className="muted hint">{form.mode==='demo'?'Fixed Chicago–Detroit fixture with simulated weather. Not for travel.':'Uses configured routing and forecast services. Coverage may vary.'}</p>
 <label>Origin<input required readOnly={form.mode==='demo'} maxLength="160" value={form.origin} onChange={e=>update('origin',e.target.value)}/></label>
 <label>Destination<input required readOnly={form.mode==='demo'} maxLength="160" value={form.destination} onChange={e=>update('destination',e.target.value)}/></label>
 <label>Departure (UTC)<input type="datetime-local" required value={form.departure} onChange={e=>update('departure',e.target.value)}/></label>
 <label>Load weight (lb)<input required type="number" min="0" max="100000" step="any" value={form.loadLb} onChange={e=>update('loadLb',e.target.value)}/></label>
 <fieldset><legend>Sample every</legend><div className="seg">{[10,25,50].map(n=><button key={n} type="button" aria-pressed={form.interval===n} onClick={()=>update('interval',n)}>{n} mi</button>)}</div></fieldset>
 <button className="primary" type="submit" disabled={pending}>{pending?'Calculating routes…':'Compare routes →'}</button>
 <button className="link" type="button" onClick={reset}>Reset trip</button>
 {error&&<div className="notice error" role="alert">{error}</div>}
 </form></section>
 <section className="panel mapPanel" aria-labelledby="corridor" aria-busy={pending}><div className="mapHead"><div><div className="eyebrow">02 / CORRIDOR MAP</div><h2 id="corridor">Route conditions</h2></div>{plan&&<span className="badge">{plan.mode==='demo'?'SIMULATED':'LIVE DATA'}</span>}</div>
 <RouteMap routes={routes} active={active} onSelect={pick} onCheckpoint={pick} checkpoint={checkpoint} hour={hour} layer={layer}/>
 {point&&<div className="mapPoint" role="status"><strong>{selected.name} · mile {float(point.mile)}</strong> <span>ETA {time(point.eta)}</span> <Risk value={point.risk}/></div>}
 <div className="mapCredit">Boundary data: <a href="https://github.com/topojson/us-atlas" target="_blank" rel="noreferrer">U.S. Census Bureau / us-atlas</a></div><div className="forecast"><div className="forecastTop"><div><strong>Corridor forecast</strong><div className="muted">Snapshot only. Route risk is calculated at checkpoint ETAs.</div></div><label className="check"><input type="checkbox" checked={layer} onChange={e=>setLayer(e.target.checked)}/> Heatmap</label></div>
 <label className="sliderLabel" htmlFor="forecastHour"><span>+{hour} hours</span><span>{time(forecastStamp)}</span></label>
 <input id="forecastHour" type="range" min="0" max="48" value={hour} disabled={!routes.length||!layer} onChange={e=>setHour(Number(e.target.value))}/>
 <div className="sliderTicks"><span>0 h</span><span>12 h</span><span>24 h</span><span>36 h</span><span>48 h</span></div>
 <div className="legend">{grades.map(k=><Risk value={k} key={k}/>)}</div></div>
 </section></div>
 {plan?.warning&&<div className="notice" role="status">{plan.warning}</div>}
 {plan&&!plan.recommendedId&&<div className="notice" role="status">No route recommended. Review any No travel conditions or missing forecast data.</div>}
 {routes.length>0&&<section className="compare" aria-labelledby="compare"><div className="eyebrow">03 / ROUTE COMPARISON</div><h2 id="compare">Choose a route to inspect</h2><p className="muted">Ranked by severe miles, high miles, average risk, then travel time. Routes with No travel or unknown miles are excluded from recommendation.</p>
 <div className="routeCards">{routes.map((r,i)=><button className="routeCard" key={r.id} aria-pressed={active===r.id} onClick={()=>pick(r.id)} style={{'--route':routeColors[i%3]}}>
 <span className="cardTitle"><strong>{r.name}</strong>{r.id===plan.recommendedId&&<span className="recommend">Recommended</span>}</span><span className="cardLead">{float(r.miles)} mi <span>·</span> {duration(r.minutes)}</span><span>Arrival: {time(r.arrival)}</span><Risk value={r.status}/><span className="stats"><span>Severe <b>{float(r.severeMiles)} mi</b></span><span>High <b>{float(r.highMiles)} mi</b></span><span>Avg risk <b>{float(r.averageRisk,2)}</b></span><span>No travel <b>{float(r.noTravelMiles)} mi</b></span><span>Unknown <b>{float(r.unknownMiles)} mi</b></span></span></button>)}</div>
 </section>}
 {selected&&<section className="panel detail" aria-labelledby="checkpoints"><div className="eyebrow">04 / CHECKPOINTS</div><h2 id="checkpoints">{selected.name} conditions at arrival</h2>
 {point&&<div className="notice">Mile {float(point.mile)} · {time(point.eta)} · <Risk value={point.risk}/> · {point.reason}</div>}
 <div className="tableWrap" tabIndex="0"><table><thead><tr>{['Mile','Estimated arrival','Risk','Wind mph','Rain in/h','Snow in/h','Driver note'].map(v=><th key={v} scope="col">{v}</th>)}</tr></thead><tbody>{selected.checkpoints.map((c,i)=><tr key={i} className={checkpoint===i?'activeRow':''}><td><button type="button" aria-pressed={checkpoint===i} className="mile" onClick={()=>pick(active,i)}>{float(c.mile)}</button></td><td>{time(c.eta)}</td><td><Risk value={c.risk}/></td><td>{float(c.wind)}</td><td>{float(c.rain,2)}</td><td>{float(c.snow,2)}</td><td>{c.reason??'—'}</td></tr>)}</tbody></table></div></section>}
 <footer>Planning aid only. Check official closures, restrictions and current conditions before driving. Forecasts and ETAs can change.</footer>
 </main></>
}
createRoot(document.getElementById('root')).render(<App/>);
