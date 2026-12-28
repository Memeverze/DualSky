'use strict';
const $=id=>document.getElementById(id);
const colors=['#57d6e6','#f5bd82','#aaa2ef'];
const sectors=['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'];
const fmt=(x,n=0)=>x===null||x===undefined||!Number.isFinite(Number(x))?'—':Number(x).toLocaleString(undefined,{maximumFractionDigits:n,minimumFractionDigits:n});
const esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const when=t=>new Date(t*1000).toLocaleTimeString();
const duration=n=>n==null?'—':(n>=86400?Math.floor(n/86400)+'d ':'')+Math.floor(n%86400/3600)+'h '+Math.floor(n%3600/60)+'m';
// Presentation only: colors describe the meaning of a value, not a new
// quality score. Negative dBFS, rejected attempts and sampling limits are not faults.
const numericLabel=/^(USB (index|serial)|Process ID|Farthest ICAO|Connection epoch|Dashboard|Matched frames|Frame count|Gain pair)$/;
const isTelemetry=(label,value)=>typeof value==='number'||/^[+−-]?(?:[0-9]|—)/.test(String(value??''))||numericLabel.test(label);
const kv=(label,value,tone='')=>'<div class="kv"><span>'+esc(label)+'</span><strong class="'+(isTelemetry(label,value)?'data-value ':'')+(tone?'tone-'+tone:'')+'">'+esc(value)+'</strong></div>';
const pairKV=(label,values)=>'<div class="kv"><span>'+esc(label)+'</span><strong class="data-value pair-value"><span class="a-text">'+esc(values[0]??'—')+'</span><span class="pair-separator">/</span><span class="b-text">'+esc(values[1]??'—')+'</span></strong></div>';
const faultTone=(n,severity='warn')=>n==null||!Number.isFinite(n)?'muted':n>0?severity:'good';
const peerTone=i=>i===0?'rx1':i===1?'rx2':'muted';
const deltaTone=(v,positive='rx1',negative='rx2')=>v==null||!Number.isFinite(v)?'muted':v>0?positive:v<0?negative:'';
const profileTone=p=>p==='full'?'info':p==='eco'?'warn':'muted';
const badge=s=>'<span class="badge '+(s==='online'?'ok':['retrying','mismatch','discovery_error','missing','ambiguous'].includes(s)?'bad':['stopped','unbound','standby'].includes(s)?'':'warn')+'">'+esc(s.toUpperCase())+'</span>';
function statusBadge(id,text,tone='') {const el=$(id);el.textContent=text;el.className='badge'+(tone?' '+tone:'');}

const attr=x=>esc(x);
let state=null,tab='overview',live=[],history=[],busy=false,toastTimer,historyAt=0,settingsReady=false,analyticsReady=false,coopReady=false,feederReady=false;
const titles={overview:'Overview',coverage:'Range & coverage',spatial:'Spatial intelligence',recorder:'Flight recorder',aircraft:'Aircraft comparison',history:'History',capture:'Capture & forecast',cooperation:'Cooperative RF',rfLab:'RF laboratory',feeder:'ADSB.im add-on',diagnostics:'Diagnostics',settings:'Configuration'};
function toast(msg,error=false){$('toast').textContent=msg;$('toast').classList.toggle('error',error);$('toast').classList.remove('hidden');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').classList.add('hidden'),4500)}
async function api(path,data){const opts=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-DualSky-Token':state?.control_token||''},body:JSON.stringify(data)};const resp=await fetch(path,opts);const json=await resp.json();if(!resp.ok)throw Error(json.error||resp.statusText);return json}
async function action(path,data,message){try{await api(path,data);toast(message);await refresh()}catch(e){toast(e.message,true)}}
function selectTab(t){if(!window.dualskyAuth.allowedTab(t))return;tab=t;document.querySelectorAll('.view').forEach(v=>v.classList.toggle('hidden',v.id!==t));document.querySelectorAll('#nav button').forEach(v=>v.classList.toggle('active',v.dataset.tab===t));$('pageTitle').textContent=titles[t];if(t==='settings'){settingsReady=false;window.dualskyAuth.refreshSecurity()}if(t==='capture')analyticsReady=false;if(t==='cooperation')coopReady=false;if(t==='feeder')feederReady=false;if(t==='history'){historyAt=0;loadHistory()}if(t==='diagnostics')loadLog();if(t==='spatial'){spatialReady=false;spatialAt=0}if(t==='recorder'){recorderReady=false;recorderAt=0}render()}
document.querySelectorAll('#nav button').forEach(b=>b.onclick=()=>selectTab(b.dataset.tab));
function compact(s){return {ts:s.ts,rx:s.receivers.map(r=>({rate:r.rate,aircraft:r.aircraft,p95_nm:r.p95_nm,signal:r.signal,noise:r.noise})),union:s.comparison.union,output_rate:s.merge.rate}}
async function refresh(){if(busy)return;busy=true;try{if(!await window.dualskyAuth.refresh())return;state=await api('/api/state');live.push(compact(state));if(live.length>450)live.shift();$('linkDot').className='dot good';$('linkStatus').textContent='API online';$('live').innerHTML='<span class="dot"></span>Live';render();if(tab==='history'&&Date.now()-historyAt>30000)loadHistory()}catch(e){$('linkDot').className='dot bad';$('linkStatus').textContent='API disconnected';$('live').innerHTML='<span class="dot bad"></span>Disconnected';}finally{busy=false}}
function render(){if(!state)return;if(tab==='cooperation')renderCooperation();if(tab==='rfLab')renderRF();if(tab==='feeder')renderFeeder();const s=state;$('siteName').textContent=s.site.name.toUpperCase();$('clock').textContent=when(s.ts);$('uptime').textContent='Uptime '+duration(s.uptime);$('demoTag').classList.toggle('hidden',!s.demo);$('version').textContent='v'+s.version;$('sideOutputs').innerHTML=s.outputs.map(o=>'<div class="side-stream"><span>'+esc(o.name)+'</span><strong>'+o.port+(s.demo?' · demo':o.port?' · '+o.clients.length:' · off')+'</strong></div>').join('');
let alerts=[];if(s.role==='viewer'){}else if(s.demo)alerts.push('Offline demonstration: simulated reception only. No SDRs or Beast listener are active.');else {if(s.site.latitude==null&&s.can_control)alerts.push('Station coordinates are not set. <a id="setupLink">Configure latitude and longitude</a> to enable range and coverage.');for(const r of s.receivers){if(['unbound','missing','ambiguous','mismatch','discovery_error'].includes(r.state))alerts.push(esc(r.name)+': '+esc(r.identity_error||r.error||'Pair the SDR in Configuration.')+' <a data-open-settings>Configure SDR identity</a>');else if(r.state==='retrying')alerts.push(esc(r.name)+': '+esc(r.error));else if(r.state==='silent')alerts.push(esc(r.name)+': Beast connection is idle. Check the SDR, antenna, and decoder log.');}if(s.capture?.error)alerts.push('Capture: '+esc(s.capture.error));if(s.capture?.dropped)alerts.push('Capture dropped '+fmt(s.capture.dropped)+' records; full history is incomplete.');if(s.merge.overload)alerts.push('Merge input overflow: '+fmt(s.merge.overload)+' frames could not enter the merge queue. Individual feeds remain independent.');}
$('alerts').innerHTML=alerts.map(a=>'<div class="notice">'+a+'</div>').join('');if($('setupLink'))$('setupLink').onclick=()=>selectTab('settings');document.querySelectorAll('[data-open-settings]').forEach(a=>a.onclick=()=>selectTab('settings'));
if(tab==='spatial')renderSpatial();if(tab==='recorder')renderRecorder();if(tab==='overview')overview();if(tab==='coverage')coverage();if(tab==='aircraft')aircraft();if(tab==='history')drawHistory();if(tab==='capture')renderAnalytics();if(tab==='diagnostics')diagnostics();if(tab==='settings'){if(!settingsReady)settings();else updateDeviceSelectors();renderUpdates()}
}
function metric(label,value,unit,info,accent='neutral'){return '<div class="metric accent-'+accent+'"><label>'+esc(label)+'</label><strong>'+esc(value)+(unit?' <span class="unit">'+esc(unit)+'</span>':'')+'</strong><small>'+esc(info)+'</small></div>'}
function viewerOverview(){
 const s=state,c=s.comparison,m=s.merge;
 $('receiverSubtitle').textContent='Coarse aggregate telemetry · no station or aircraft identifiers';
 $('feedPanel').classList.add('hidden');
 $('summary').innerHTML=metric('Aircraft observed',fmt(c.union),'','Current aggregate','merged')+metric('Combined throughput',fmt(m.rate),'frames/s','Rounded rate','merged')+metric('Diversity uplift',fmt(c.gain_over_best),'','Compared with best receiver','range')+metric('Duplicates removed',fmt(m.duplicates),'','Rounded session total');
 $('receiverCards').innerHTML=s.receivers.map((x,i)=>'<section class="panel receiver" style="--accent:'+colors[i]+'"><div class="rx-heading"><h2>'+esc(x.name)+'</h2>'+badge(x.state)+'</div><div class="rx-stats"><div><label>Aircraft</label><strong>'+fmt(x.aircraft)+'</strong></div><div><label>Frames/s</label><strong>'+fmt(x.rate)+'</strong></div><div><label>P95 range (nm)</label><strong>'+fmt(x.p95_nm)+'</strong></div></div><div class="rx-detail">'+kv('Signal',fmt(x.signal)+' dBFS')+kv('Noise',fmt(x.noise)+' dBFS')+'</div></section>').join('');
 const total=c.union||1,seg=[c.only[0]||0,c.shared||0,c.only[1]||0];
 $('overlap').innerHTML='<div class="overlap-total">'+fmt(c.union)+' <span class="muted">aircraft</span></div><div class="overlap-bar">'+seg.map((n,i)=>'<div class="segment '+['a','c','b'][i]+'" style="width:'+100*n/total+'%"></div>').join('')+'</div><div class="overlap-legend">'+seg.map((n,i)=>'<div><strong class="'+['a','c','b'][i]+'-text">'+fmt(n)+'</strong><span>'+['RX1 only','Both','RX2 only'][i]+'</span></div>').join('')+'</div>';
 $('comparisonFacts').innerHTML=kv('Viewer access','Read-only','muted');
 drawChart('liveChart',live,[{f:p=>p.rx[0]?.rate,c:colors[0]},{f:p=>p.rx[1]?.rate,c:colors[1]},{f:p=>p.output_rate,c:colors[2]}],{zero:true});
}
function overview(){
if(state.role==='viewer'){viewerOverview();return}
$('feedPanel').classList.remove('hidden');
$('receiverSubtitle').textContent='Independent decoder processes · shared antenna location';
const s=state,r=s.receivers,c=s.comparison,m=s.merge,peak=Math.max(...r.map(x=>x.peak_nm??0));
$('summary').innerHTML=metric('Unique aircraft',fmt(c.union),'','+'+fmt(c.gain_over_best)+' vs best single SDR','merged')+metric('Combined throughput',fmt(m.rate),'frames/s',fmt(m.frames)+' frames forwarded','merged')+metric('Session peak range',peak?fmt(peak,1):'—','nm',s.site.latitude==null?'Set station coordinates':'Observed valid positions','range')+metric('Duplicate copies removed',fmt(m.duplicates),'',m.mode==='union'?'Cross-receiver matching':'Single-source output mode');
$('receiverCards').innerHTML=r.map((x,i)=>'<section class="panel receiver" style="--accent:'+colors[i]+'"><div class="rx-heading"><div><div class="receiver-label">RX'+(i+1)+' / '+(x.device_index==null?'NOT MAPPED':'USB INDEX '+x.device_index)+'</div><h2>'+esc(x.name)+'</h2><small>Gain '+fmt(x.gain,1)+' dB · PPM '+x.ppm+'</small></div>'+badge(x.state)+'</div><div class="rx-stats"><div><label>Aircraft</label><strong>'+fmt(x.aircraft)+'</strong></div><div><label>Frames/s</label><strong>'+fmt(x.rate)+'</strong></div><div><label>Peak range (nm)</label><strong>'+fmt(x.peak_nm,1)+'</strong></div></div><div class="rx-detail">'+kv('Current maximum',fmt(x.max_live_nm,1)+' nm','info')+kv('P95 current range',fmt(x.p95_nm,1)+' nm','info')+kv('Signal / noise',fmt(x.signal,1)+' / '+fmt(x.noise,1)+' dBFS')+kv('Signal − noise',x.signal!=null&&x.noise!=null?fmt(x.signal-x.noise,1)+' dB':'—','info')+kv('Selected for output',fmt(x.selected),peerTone(i))+kv('Session aircraft',fmt(x.session_unique))+'</div><div class="rx-actions"><button class="secondary" data-rx="'+i+'" data-action="start" '+(!s.can_control||s.rf_lab?.trial?.active||x.desired?'disabled':'')+'>Start</button><button class="secondary" data-rx="'+i+'" data-action="stop" '+(!s.can_control||s.rf_lab?.trial?.active||!x.desired?'disabled':'')+'>Stop</button><button class="secondary" data-rx="'+i+'" data-action="restart" '+(!s.can_control||s.rf_lab?.trial?.active?'disabled':'')+'>Restart</button><span class="muted" style="margin-left:auto">'+(x.uptime==null?'—':duration(x.uptime))+'</span></div></section>').join('');
document.querySelectorAll('[data-action]').forEach(b=>b.onclick=()=>action('/api/control',{receiver:+b.dataset.rx,action:b.dataset.action},'Receiver '+(+b.dataset.rx+1)+': '+b.dataset.action+' requested'));
const total=c.union||1, seg=[c.only[0],c.shared,c.only[1]];
$('overlap').innerHTML='<div class="overlap-total">'+fmt(c.union)+' <span class="muted">unique aircraft</span></div><div class="overlap-bar">'+seg.map((n,i)=>'<div class="segment '+['a','c','b'][i]+'" style="width:'+100*n/total+'%"></div>').join('')+'</div><div class="overlap-legend">'+seg.map((n,i)=>'<div><strong class="'+['a','c','b'][i]+'-text">'+fmt(n)+'</strong><span>'+['RX1 only','Both receivers','RX2 only'][i]+'</span></div>').join('')+'</div>';
$('comparisonFacts').innerHTML=kv('Shared aircraft',c.union?fmt(c.shared/c.union*100,1)+'%':'—','research')+kv('Median RX1 − RX2 RSSI',c.median_signal_delta_db==null?'—':fmt(c.median_signal_delta_db,1)+' dB',deltaTone(c.median_signal_delta_db))+kv('Diversity uplift','+'+fmt(c.gain_over_best)+' aircraft',c.gain_over_best>0?'good':'muted');
$('mergeMode').textContent=m.mode==='union'?'Diversity · '+m.dedup_ms+' ms':m.mode==='primary0'?'RX1 only':'RX2 only';
$('feedRows').innerHTML=s.outputs.map((o,i)=>'<div class="feed-row"><div><strong class="stream-'+i+'">'+esc(o.name)+'</strong><small class="data-value">'+(!o.port?'Disabled':s.demo?'Simulation only':esc(o.host)+':'+o.port)+'</small></div><div><small>Clients</small><span class="data-value '+(o.clients.length>0?'tone-good':'tone-muted')+'">'+fmt(o.clients.length)+'</span></div><div><small>Frames</small><span class="data-value">'+fmt(o.frames)+'</span></div><div><small>Connected IPs</small><span class="data-value">'+esc(o.clients.map(c=>c.ip).join(', ')||'None')+'</span></div></div>').join('');
drawChart('liveChart',live,[{f:p=>p.rx[0].rate,c:colors[0]},{f:p=>p.rx[1].rate,c:colors[1]},{f:p=>p.output_rate,c:colors[2]}],{zero:true});
}
function canvas(id){const e=$(id),rect=e.getBoundingClientRect(),w=rect.width,h=+(e.dataset.logicalHeight||e.getAttribute('height'));e.dataset.logicalHeight=String(h);if(w<10)return null;const d=window.devicePixelRatio||1;e.width=Math.round(w*d);e.height=Math.round(h*d);e.style.height=h+'px';const ctx=e.getContext('2d');ctx.scale(d,d);return {ctx,w,h}}
function drawChart(id,rows,series,opt={}){const cv=canvas(id);if(!cv)return;const{ctx,w,h}=cv;const p={left:51,right:18,top:12,bottom:28};const W=w-p.left-p.right,H=h-p.top-p.bottom;let vals=rows.flatMap(r=>series.map(s=>s.f(r))).filter(v=>v!=null&&Number.isFinite(v));ctx.font='400 11px "IBM Plex Mono", monospace';ctx.textAlign='center';ctx.fillStyle='#8a9eb4';if(!vals.length){ctx.fillText('Waiting for samples',w/2,h/2);return}let min=opt.zero?0:Math.min(...vals),max=Math.max(...vals);if(min===max){max+=Math.max(1,Math.abs(max)*.1);if(!opt.zero)min-=1}if(!opt.zero){let pad=(max-min)*.1;min-=pad;max+=pad}else max*=1.12;const start=rows[0].ts,end=rows.at(-1).ts,tsSpan=Math.max(1,end-start);const xp=t=>p.left+(t-start)/tsSpan*W,yp=v=>p.top+H-(v-min)/(max-min)*H;ctx.lineWidth=1;ctx.strokeStyle='#223346';ctx.textAlign='right';for(let i=0;i<=4;i++){let y=p.top+H*i/4;ctx.beginPath();ctx.moveTo(p.left,y);ctx.lineTo(w-p.right,y);ctx.stroke();ctx.fillStyle='#8a9eb4';ctx.fillText(fmt(max-(max-min)*i/4,0),p.left-6,y+4)}ctx.textAlign='center';for(let i=0;i<=3;i++){let t=start+tsSpan*i/3;let x=xp(t);ctx.fillText(new Date(t*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}),Math.max(25,Math.min(w-25,x)),h-7)}const gaps=rows.slice(1).map((r,i)=>r.ts-rows[i].ts).filter(x=>x>0).sort((a,b)=>a-b);let gapLimit=Math.max(8,(gaps[Math.floor(gaps.length/2)]||2)*3);for(const se of series){ctx.strokeStyle=se.c;ctx.fillStyle=se.c;ctx.lineWidth=2;ctx.beginPath();let previous=false,lastTs=0;for(const row of rows){const val=se.f(row);if(val==null||!Number.isFinite(val)){previous=false;continue}const x=xp(row.ts),y=yp(val);if(previous&&row.ts-lastTs<=gapLimit)ctx.lineTo(x,y);else ctx.moveTo(x,y);previous=true;lastTs=row.ts;}ctx.stroke();if(rows.length===1){const v=se.f(rows[0]);if(v!=null){ctx.beginPath();ctx.arc(p.left,yp(v),3,0,Math.PI*2);ctx.fill()}}}}
function polarBase(id,max){const cv=canvas(id);if(!cv)return null;const {ctx,w,h}=cv;const cx=w/2,cy=h/2,R=Math.min(w,h)/2-34;ctx.font='400 11px "Oxanium", sans-serif';ctx.textAlign='center';let pos=(bearing,range)=>[cx+Math.sin(bearing*Math.PI/180)*R*range/max,cy-Math.cos(bearing*Math.PI/180)*R*range/max];ctx.strokeStyle='#263749';ctx.lineWidth=1;ctx.fillStyle='#8298ad';for(let i=1;i<=4;i++){ctx.beginPath();ctx.arc(cx,cy,R*i/4,0,Math.PI*2);ctx.stroke();ctx.fillText(fmt(max*i/4)+' nm',cx+27,cy-R*i/4+12)}for(let i=0;i<16;i++){let [x,y]=pos(i*22.5,max);ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(x,y);ctx.stroke();let [tx,ty]=pos(i*22.5,max*(1+22/R));ctx.fillText(sectors[i],tx,ty+4)}ctx.fillStyle='#cfd9e5';ctx.beginPath();ctx.arc(cx,cy,3,0,Math.PI*2);ctx.fill();return{ctx,pos,cx,cy,R}}
function coverage(){const s=state,r=s.receivers,layer=+$('altFilter').value,mode=$('coverageMode').value,max=Math.max(50,Math.ceil(Math.max(...r.map(x=>x.max_range_nm))/50)*50);let t=polarBase('radar',max);if(t){for(let i=0;i<2;i++){const vals=r[i][mode][layer],{ctx,pos}=t;ctx.strokeStyle=colors[i];ctx.fillStyle=colors[i]+'28';ctx.lineWidth=2;ctx.beginPath();vals.forEach((v,j)=>{const[x,y]=pos(j*22.5,v);j?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.closePath();ctx.fill();ctx.stroke();vals.forEach((v,j)=>{if(v){let[x,y]=pos(j*22.5,v);ctx.fillStyle=colors[i];ctx.beginPath();ctx.arc(x,y,2.6,0,Math.PI*2);ctx.fill()}})}}
let p=polarBase('scatter',max);if(p){for(const row of s.aircraft){if(row.range_nm==null)continue;const alt=row.altitude,bin=typeof alt!=='number'?0:alt<10000?1:alt<20000?2:alt<30000?3:4;if(layer&&bin!==layer)continue;let[x,y]=p.pos(row.bearing,row.range_nm);p.ctx.fillStyle=row.receivers.every(Boolean)?colors[2]:row.receivers[0]?colors[0]:colors[1];p.ctx.beginPath();p.ctx.arc(x,y,3.8,0,Math.PI*2);p.ctx.fill()}}
$('rangeFacts').innerHTML=r.map((x,i)=>'<h3 class="'+(i?'b':'a')+'-text" style="margin-top:12px">'+esc(x.name)+'</h3>'+kv('Current position count',fmt(x.positions))+kv('Median current range',fmt(x.p50_nm,1)+' nm','info')+kv('95th percentile',fmt(x.p95_nm,1)+' nm','info')+kv('Session maximum',fmt(x.peak_nm,1)+' nm','info')+kv('Farthest ICAO',x.peak_hex||'—')).join('');
$('sectorTable').innerHTML='<div class="table-wrap" style="max-height:375px"><table><thead><tr><th>Bearing</th><th>RX1 (nm)</th><th>RX2 (nm)</th><th>Better</th></tr></thead><tbody>'+sectors.map((n,i)=>{const a=r[0][mode][layer][i],b=r[1][mode][layer][i];return '<tr><td>'+n+'</td><td class="a-text">'+(a?fmt(a,1):'—')+'</td><td class="b-text">'+(b?fmt(b,1):'—')+'</td><td>'+(a===b?'—':a>b?'RX1':'RX2')+'</td></tr>'}).join('')+'</tbody></table></div>';
$('resetCoverage').disabled=!s.can_control;
}
function aircraft(){let rows=state.aircraft.slice(),mode=$('airFilter').value,query=$('airSearch').value.trim().toLowerCase(),sort=$('airSort').value;rows=rows.filter(r=>(!query||r.hex.includes(query)||r.flight.toLowerCase().includes(query)||(r.registry?.registration||'').toLowerCase().includes(query))&&(mode==='all'||mode==='both'&&r.receivers.every(Boolean)||mode==='rx0'&&r.receivers[0]&&!r.receivers[1]||mode==='rx1'&&r.receivers[1]&&!r.receivers[0]||mode==='position'&&(r.lat!=null||r.has_position)));if(sort==='seen')rows.sort((a,b)=>a.seen-b.seen);if(sort==='signal')rows.sort((a,b)=>Math.abs(b.delta_db??-0.1)-Math.abs(a.delta_db??-0.1));if(sort==='hex')rows.sort((a,b)=>a.hex.localeCompare(b.hex));$('airCount').textContent=rows.length+' of '+state.aircraft.length+' aircraft';$('airRows').innerHTML=rows.map(r=>{let both=r.receivers.every(Boolean),source=both?'Both':r.receivers[0]?'RX1':'RX2';return '<tr><td>'+esc(r.hex.toUpperCase())+'</td><td>'+esc(r.flight||'—')+'</td><td><span class="source '+(both?'c':r.receivers[0]?'a':'b')+'">'+source+'</span></td><td>'+ (r.cooperative?'RX'+(r.cooperative.primary+1):'—')+'</td><td>'+esc(typeof r.altitude==='number'?fmt(r.altitude)+' ft':r.altitude||'—')+'</td><td>'+fmt(r.speed)+'</td><td>'+fmt(r.range_nm,1)+'</td><td>'+r.correlated_ranges_nm.map((v,i)=>v==null?'':('RX'+(i+1)+': '+fmt(v,1)+' <small>('+esc(r.correlated_sources[i])+')</small>')).filter(Boolean).join(' · ')+'</td><td>'+esc([r.registry?.registration,r.registry?.type].filter(Boolean).join(' · ')||'—')+'</td><td class="a-text">'+fmt(r.rssi_by_receiver[0],1)+'</td><td class="b-text">'+fmt(r.rssi_by_receiver[1],1)+'</td><td class="'+(r.delta_db>0?'a-text':r.delta_db<0?'b-text':'')+'">'+(r.delta_db>0?'+':'')+fmt(r.delta_db,1)+'</td><td>'+fmt(r.seen,1)+'s</td></tr>'}).join('')||'<tr><td colspan="13" class="muted">No aircraft match the filters.</td></tr>'}
async function loadHistory(){historyAt=Date.now();if(!state)return;const hours=Math.min(+$('historyHours').value,state.config.retention_days*24);$('historyCsv').href='/api/history.csv?hours='+hours;try{history=await api('/api/history?hours='+hours);if(tab==='history')drawHistory()}catch(e){toast(e.message,true)}}
function drawHistory(){let series=(key)=>[{f:r=>r.rx[0][key],c:colors[0]},{f:r=>r.rx[1][key],c:colors[1]}];drawChart('histRate',history,[...series('rate'),{f:r=>r.output_rate,c:colors[2]}],{zero:true});drawChart('histAircraft',history,[...series('aircraft'),{f:r=>r.union,c:colors[2]}],{zero:true});drawChart('histRange',history,series('p95_nm'),{zero:true});drawChart('histSignal',history,series('signal'));drawChart('histNoise',history,series('noise'))}
function diagnostics(){const s=state;const d=s.dashboard_runtime||{};const known=!!d.host;$('dashboardRuntimePanel').classList.toggle('hidden',!known);if(known){statusBadge('dashboardRuntimeBadge',d.reason?'LOOPBACK FALLBACK':d.listening?'LISTENING':'RECOVERING',d.reason?'warn':d.listening?'ok':'bad');$('dashboardRuntime').innerHTML=kv('Mode',d.supervised?'Windows supervisor':'Console')+kv('Requested bind',d.requested_host+':'+d.port)+kv('Effective bind',d.host+':'+d.port,d.reason?'warn':'good')+kv('Transport',d.https?'HTTPS':'Local HTTP')+kv('Configuration',d.config_path)+kv('Data directory',d.data_path)+(d.reason?'<p class="notice">'+esc(d.reason)+'</p>':'')}$('diagnosticCards').innerHTML=s.receivers.map((r,i)=>'<section class="panel receiver" style="--accent:'+colors[i]+'"><div class="panel-head"><h2>'+esc(r.name)+'</h2>'+badge(r.state)+'</div>'+kv('USB index',r.device_index??'—')+kv('USB serial',r.device_identity?.serial??'Not paired')+kv('Identity verified',r.identity_verified?'Yes':'No',r.identity_verified?'good':'warn')+kv('Startup evidence',r.identity_proof??'—')+kv('Process ID',r.pid??'—')+kv('Beast reconnects',fmt(r.connections))+kv('Automatic restarts',fmt(r.restarts),faultTone(r.restarts))+kv('Last frame',r.last_frame_age==null?'—':fmt(r.last_frame_age,1)+'s ago')+kv('Telemetry age',r.http_age==null?'—':fmt(r.http_age,1)+'s ago')+kv('Raw Beast frames',fmt(r.frames))+kv('Average Beast amplitude (session)',fmt(r.avg_beast_dbfs,1)+' dBFS')+kv('Clean accepted (decoder window)',fmt(r.accepted_clean),r.accepted_clean>0?'good':'muted')+kv('CRC-repaired accepted',fmt(r.accepted_repaired),'info')+kv('Bad messages',fmt(r.bad))+kv('Unknown ICAO',fmt(r.unknown_icao))+kv('Samples processed',fmt(r.samples_processed))+kv('Samples dropped',fmt(r.samples_dropped),faultTone(r.samples_dropped,'bad'))+kv('Strong signals',fmt(r.strong_signals))+kv('Peak signal',fmt(r.peak_signal,1)+' dBFS')+(r.error?'<p class="notice">'+esc(r.error)+'</p>':'')+(r.poll_error?'<p class="notice">Telemetry: '+esc(r.poll_error)+'</p>':'')+'</section>').join('');
$('events').innerHTML=s.events.map(e=>'<div class="event"><time>'+when(e.ts)+'</time><span>'+esc(e.message)+'</span></div>').join('')||'<span class="muted">No events yet.</span>'}
async function loadLog(){try{const d=await api('/api/log?rx='+$('logReceiver').value);$('logContent').textContent=d.log}catch(e){$('logContent').textContent=e.message}}
function field(id,label,value,type='text',extra=''){return '<div class="field"><label for="'+id+'">'+label+'</label><input id="'+id+'" type="'+type+'" value="'+attr(value??'')+'" '+extra+'></div>'}
let discoveryStamp=null;
function identityValue(identity){return identity?JSON.stringify({vendor:identity.vendor,product:identity.product,serial:identity.serial}):''}
function identityLabel(identity){return [identity.vendor,identity.product,'SN '+identity.serial].filter(Boolean).join(' / ')}
function deviceField(i){return '<div class="field"><label for="device'+i+'">Paired physical SDR · RX'+(i+1)+'</label><select id="device'+i+'" '+(!state.can_control?'disabled':'')+'></select><small id="deviceInfo'+i+'" class="muted"></small></div>'}
function updateDeviceSelectors(force=false){
    const d=state.discovery||{},stamp=JSON.stringify([d.devices,d.error]);
    if($('scanStatus'))$('scanStatus').textContent=d.rescan_pending?'Waiting for receivers to stop before fresh USB scan…':d.error?'Scan failed: '+d.error:d.time?('Last idle scan '+when(d.time)+' · '+(d.devices||[]).length+' device(s)'+(d.cached?' · cached while receivers are running':'')):'Waiting for device discovery…';
    for(let i=0;i<2;i++){const r=state.receivers[i];if($('deviceInfo'+i))$('deviceInfo'+i).textContent=r.identity_verified?'Verified · USB index '+r.device_index+(d.cached?' · cached idle scan':''):(r.identity_error||'Select the physical receiver once; the current USB index is determined automatically.')}
    if(!force&&stamp===discoveryStamp)return;
    discoveryStamp=stamp;
    for(let i=0;i<2;i++){
        const sel=$('device'+i);if(!sel)continue;
        const previous=force?identityValue(state.config.receivers[i].device_identity):sel.value;
        const options=['<option value="">Unpaired — choose physical SDR</option>'];
        const included=new Set();
        for(const dev of d.devices||[]){
            const value=identityValue(dev.identity);
            if(included.has(value))continue;
            included.add(value);
            if(!dev.bindable){
                options.push('<option disabled value="'+attr(value)+'">'+esc(identityLabel(dev.identity)+' — ambiguous/unreadable')+'</option>');
            }else{
                options.push('<option value="'+attr(value)+'">'+esc('USB index '+dev.index+' — '+identityLabel(dev.identity))+'</option>');
            }
        }
        // Keep a previously paired or selected device even if it is unplugged.
        if(previous&&!included.has(previous)){
            try{options.push('<option value="'+attr(previous)+'">'+esc(identityLabel(JSON.parse(previous))+' — not currently detected')+'</option>')}catch{}
        }
        sel.innerHTML=options.join('');
        sel.value=previous;
        if(previous&&sel.value!==previous)sel.value='';
        const r=state.receivers[i];$('deviceInfo'+i).textContent=r.identity_verified?'Verified · USB index '+r.device_index+(d.cached?' · cached idle scan':''):(r.identity_error||'Select the physical receiver once; the current USB index is determined automatically.');
    }
    if($('scanStatus'))$('scanStatus').textContent=d.rescan_pending?'Waiting for receivers to stop before fresh USB scan…':d.error?'Scan failed: '+d.error:d.time?('Last idle scan '+when(d.time)+' · '+(d.devices||[]).length+' device(s)'+(d.cached?' · cached while receivers are running':'')):'Waiting for device discovery…';
}
async function scanNow(){
    try{if(state.discovery?.rescan_pending){toast('USB rescan already queued');return}const active=state.receivers.some(r=>r.pid!=null);if(active&&!confirm('A fresh USB scan briefly stops both decoders, then restores those requested to run. Continue?'))return;$('scanStatus').textContent='Scanning…';const result=await api('/api/discover',{rescan:true});await refresh();toast(result.queued?'USB rescan queued; both decoders will restart':'USB device list refreshed')}
    catch(e){toast(e.message,true)}
}
function settings(){const s=state,c=s.config,r=c.receivers;settingsReady=true;
$('settingsForm').innerHTML='<div class="settings-card"><h3>Station reference</h3>'+field('cfgName','Station name',c.site.name)+'<div class="field-row">'+field('cfgLat','Latitude (decimal degrees)',c.site.latitude,'number','step="any" min="-90" max="90"')+field('cfgLon','Longitude (decimal degrees)',c.site.longitude,'number','step="any" min="-180" max="180"')+'</div><small>Use the coordinates of the actual antennas. Leave both blank to disable range calculation.</small></div><div class="settings-card below"><div class="panel-head"><div><h3>Physical SDR pairing</h3><small>RX1 must be the official V3c; RX2 the V4 clone. USB indexes may change.</small></div><button class="secondary" id="scanDevices" '+(!s.can_control?'disabled':'')+'>Scan SDRs</button></div><p class="muted">Identify each dongle by its USB descriptors. If unsure, unplug one, scan, pair the remaining dongle, then connect the other and scan again. Indistinguishable identities cannot be assigned safely.</p><p id="scanStatus" class="muted"></p></div><div class="settings-grid below">'+r.map((x,i)=>'<div class="settings-card"><h3 class="'+(i?'b':'a')+'-text">Receiver '+(i+1)+'</h3>'+field('name'+i,'Receiver label',x.name)+'<div class="field-row">'+deviceField(i)+field('gain'+i,'Gain in dB (−10 = automatic)',x.gain,'number','step="0.1" min="-10" max="60"')+field('ppm'+i,'Frequency correction (PPM)',x.ppm,'number','step="1" min="-300" max="300"')+field('range'+i,'Decoder max range (nm)',x.max_range_nm,'number','step="1" min="1" max="500"')+'</div><div class="check-group">'+[['fix','CRC fix'],['oversample','Oversample'],['phase_enhance','Phase enhance'],['measure_noise','Noise measurement'],['dcfilter','DC filter']].map(([key,label])=>'<label><input type="checkbox" id="'+key+i+'" '+(x[key]?'checked':'')+'>'+label+'</label>').join('')+'</div></div>').join('')+'</div><div class="settings-card below"><h3>Output selection</h3><div class="field-row"><div class="field"><label>Combined Beast mode</label><select id="cfgMode"><option value="union">Union · strongest duplicate</option><option value="primary0">RX1 only</option><option value="primary1">RX2 only</option></select></div>'+field('cfgDedup','Cross-receiver dedup window (ms)',c.beast.dedup_ms,'number','min="0" max="500" step="1"')+'</div><small>Use 0 to disable cross-receiver deduplication. Individual Beast streams never undergo this merge.</small></div><div class="toolbar below"><button class="primary" id="saveSettings" '+(!s.can_control?'disabled':'')+'>Save & apply</button><span class="muted">'+(s.can_control?'Affected decoders restart; merged output listener stays active.':'Read-only: configuration requires an administrator session.')+'</span></div>';
$('cfgMode').value=c.beast.mode;$('saveSettings').onclick=saveSettings;$('scanDevices').onclick=scanNow;updateDeviceSelectors(true);
$('integration').innerHTML=s.outputs.map(o=>kv(o.name,o.port?'TCP '+o.port:'Disabled')).join('')+kv('Dashboard',c.dashboard.host+':'+c.dashboard.port)+kv('History retention',c.retention_days+' days')+kv('History sampling',c.sample_seconds+' seconds')+kv('Advanced ports and flags','Edit config.json, restart DualSky');
}
async function saveSettings(){const num=id=>$(id).value.trim()===''?null:Number($(id).value);const data={site:{name:$('cfgName').value,latitude:num('cfgLat'),longitude:num('cfgLon')},receivers:[0,1].map(i=>{let r={name:$('name'+i).value,device_identity:$('device'+i).value?JSON.parse($('device'+i).value):null,gain:num('gain'+i),ppm:num('ppm'+i),max_range_nm:num('range'+i)};for(let k of ['fix','oversample','phase_enhance','measure_noise','dcfilter'])r[k]=$(k+i).checked;return r}),beast:{mode:$('cfgMode').value,dedup_ms:num('cfgDedup')}};try{if(!data.site.name.trim())throw Error('Station name is required.');await api('/api/settings',data);settingsReady=false;toast('Settings saved.');refresh()}catch(e){toast(e.message,true)}}
$('resetCoverage').onclick=()=>{if(confirm('Reset session coverage maxima for both receivers?'))action('/api/reset-coverage',{},'Session coverage reset')};
['altFilter','coverageMode'].forEach(x=>$(x).onchange=()=>state&&coverage());['airSearch','airFilter','airSort'].forEach(x=>$(x).oninput=()=>state&&aircraft());
$('historyHours').onchange=loadHistory;$('logReceiver').onchange=loadLog;$('refreshLog').onclick=loadLog;

function renderAnalytics(){
 const s=state,c=s.capture,t=s.timing,a=s.analytics,p=s.config.power,e=s.config.enrichment,cap=s.config.capture,m=s.mlat,mc=s.config.mlat;
 statusBadge('captureStatus',s.demo?'DEMO':c.error?'ERROR':c.running?'RECORDING':'OFFLINE',s.demo?'research':c.error?'bad':c.running?'ok':'');
 $('captureMetrics').innerHTML=kv('Retention','24 hours')+kv('Capture storage',fmt(c.bytes/1073741824,2)+' GiB')+kv('Disk free',c.disk_free==null?'—':fmt(c.disk_free/1073741824,2)+' GiB')+kv('Oldest segment',c.oldest?new Date(c.oldest*1000).toLocaleString():'—')+kv('Records written',fmt(c.written))+kv('Dropped records',fmt(c.dropped+c.events_dropped),faultTone(c.dropped+c.events_dropped,'bad'))+kv('Queued records',fmt(c.queued))+kv('Capacity evictions',fmt(c.evicted))+kv('Partial segments',fmt(c.partial_segments))+kv('Filesystem retry failures',fmt(c.io_failures||0),faultTone(c.io_failures||0))+kv('Gap recoveries',fmt(c.recoveries||0))+kv('Unsealed records (uncertain)',fmt(c.unsealed_records||0),faultTone(c.unsealed_records||0))+kv('Capture status',c.error||'No reported writer error',c.error?'bad':'good');
 $('timingMetrics').innerHTML=kv('Matched frames',fmt(t.matched))+kv('RX1 arrived first',fmt(t.first[0]),'rx1')+kv('RX2 arrived first',fmt(t.first[1]),'rx2')+kv('Same host timestamp',fmt(t.first[2]))+kv('Recent measured pairs',fmt(t.recent_n))+kv('Median Δ',fmt(t.median_ms,3)+' ms')+kv('P05 / P95 Δ',fmt(t.p05_ms,3)+' / '+fmt(t.p95_ms,3)+' ms')+kv('Max absolute Δ',fmt(t.max_abs_ms,3)+' ms');
 statusBadge('powerStatus',a.power.profiles.join(' / ').toUpperCase(),a.power.profiles.some(x=>x!=='full')?'warn':'');
 $('powerMetrics').innerHTML=kv('RX1 actual',a.power.profiles[0],profileTone(a.power.profiles[0]))+kv('RX2 actual',a.power.profiles[1],profileTone(a.power.profiles[1]))+kv('Target',a.power.target_profiles.join(' / '))+kv('Decision',a.power.reason)+kv('Manual hold',a.power.manual_override_seconds?fmt(a.power.manual_override_seconds)+'s':'None');
 $('enrichmentMetrics').innerHTML=kv('Registry entries',fmt(a.enrichment.registry))+kv('Fresh feeder positions',fmt(a.enrichment.positions))+kv('Source status',a.enrichment.error|| (e.url?'Configured':'Local correlation only'));
 const providers=[['adsbfi','adsb.fi',5760],['adsblol','adsb.lol',7200],['airplanes','Airplanes.live',7200]];
 const providerStats=a.enrichment.network||{};
 $('networkProviderMetrics').innerHTML=providers.map(([id,label])=>{
   const r=providerStats[id];
   if(!r)return kv(label,e.providers?.[id]?.enabled?'Waiting for first poll':'Disabled');
   const pair=values=>(values||[null,null]).map(v=>v==null?'—':fmt(v)).join(' / ');
   return '<div class="kv"><span>'+esc(label)+'</span><strong>'+esc(r.status)+'</strong></div>'+
      kv('Requests today / budget',fmt(r.requests_today)+' / '+fmt(r.daily_limit))+
      kv('Fresh API positions / session matches',fmt(r.fresh_positions)+' / '+fmt(r.matches_session))+
      kv('RX1 / RX2 correlated aircraft',pair(r.correlated_counts))+
      kv('RX1 / RX2 correlated max (nm)',pair(r.correlated_max_nm))+
      kv('RX1 / RX2 correlated P95 (nm)',pair(r.correlated_p95_nm))+
      (id==='adsbfi'?'':kv('API key configured',r.key_configured?'Yes':'No / IP or keyless access'));
 }).join('');

 $('forecastStatus').textContent=a.error|| (a.updated?'Updated '+when(a.updated):'Learning from recorded history');
 const midnight=new Date();midnight.setHours(0,0,0,0);
 const rows=a.forecast.map(r=>({...r,ts:midnight.getTime()/1000+r.hour*3600}));
 drawChart('forecastRate',rows,[{f:r=>r.rate_p50,c:colors[0]},{f:r=>r.rate_p90,c:colors[1]}],{zero:true});
 $('forecastRows').innerHTML=a.forecast.map(r=>'<tr><td>'+String(r.hour).padStart(2,'0')+':00</td><td>'+fmt(r.days)+'</td><td>'+fmt(r.rate_p50,1)+'</td><td>'+fmt(r.rate_p90,1)+'</td><td>'+fmt(r.aircraft_p90,1)+'</td><td>'+fmt(r.rx2_only_p90,1)+'</td><td>'+fmt(r.union_p50,1)+'</td><td>'+fmt(r.rx1_range_p50,1)+'</td><td>'+fmt(r.rx2_range_p50,1)+'</td></tr>').join('')||'<tr><td colspan="9" class="muted">Waiting for history. Automatic power management needs at least three days of qualified hourly evidence.</td></tr>';
 $('mlatPort').textContent=mc.port;
 statusBadge('mlatStatus',m.selected==null?'NO SOURCE':('RX'+(m.selected+1)+(m.settling?' · RESETTLING':' · ELECTED')),m.selected==null?'warn':m.settling?'warn':peerTone(m.selected));
 $('mlatMetrics').innerHTML=kv('Selection mode',mc.mode+' / '+mc.strategy)+kv('Current clock',m.selected==null?'—':'RX'+(m.selected+1),peerTone(m.selected))+kv('Connection epoch',m.epoch??'—')+kv('Source / epoch changes',fmt(m.source_changes??m.switches))+kv('Confirmed elected clock resets',fmt(m.clock_jumps),faultTone(m.clock_jumps))+kv('MLAT keepalives',fmt(m.heartbeats))+pairKV('RX1 / RX2 quarantined frames',(m.clock_health||[]).map(x=>fmt(x.quarantined_frames)))+pairKV('RX1 / RX2 confirmed resets',(m.clock_health||[]).map(x=>fmt(x.confirmed_resets)))+pairKV('RX1 / RX2 maximum backward offset',(m.clock_health||[]).map(x=>fmt(x.max_backward_seconds,3)+'s'))+kv('Invalid MLAT timestamps',fmt(m.invalid_timestamps),faultTone(m.invalid_timestamps,'bad'))+kv('Candidate',m.candidate==null?'None':'RX'+(m.candidate+1),peerTone(m.candidate))+kv('Candidate hold',fmt(m.candidate_seconds)+' / '+fmt(mc.hold_seconds)+'s')+kv('Decision',m.reason)+kv('Last router event',m.router_reason||'—')+kv('MLAT client connections',fmt(s.outputs[3]?.clients?.length||0));
 $('mlatQuality').innerHTML=kv('RX1 Mode-S rate',fmt(m.quality.mode_s_rate[0],1)+'/s','rx1')+kv('RX2 Mode-S rate',fmt(m.quality.mode_s_rate[1],1)+'/s','rx2')+kv('Matched pairs',fmt(m.quality.pairs))+kv('Median RX2 − RX1',fmt(m.quality.median_delta_db,2)+' dB',deltaTone(m.quality.median_delta_db,'rx2','rx1'))+kv('RX1 stronger',m.quality.win_fraction[0]==null?'—':fmt(m.quality.win_fraction[0]*100,1)+'%','rx1')+kv('RX2 stronger',m.quality.win_fraction[1]==null?'—':fmt(m.quality.win_fraction[1]*100,1)+'%','rx2')+kv('Observation window',fmt(m.quality.observation_seconds)+'s');
 const q=m.composite,n=q.network,f=m.feedback;
 statusBadge('compositeStatus',q.ready?(mc.strategy==='composite'?'ACTIVE MODEL':mc.strategy==='shadow'?'SHADOW · READY':'READ ONLY'):'LEARNING',q.ready&&mc.strategy==='composite'?'ok':'research');
 $('compositeScores').innerHTML=kv('RX1 composite score',fmt(q.scores[0],1)+' / 100','rx1')+kv('RX2 composite score',fmt(q.scores[1],1)+' / 100','rx2')+kv('Composite preference',q.preferred==null?'No eligible preference':'RX'+(q.preferred+1),peerTone(q.preferred))+kv('Local / final Δ points',fmt(q.local_delta,1)+' / '+fmt(q.delta,1))+kv('Matched SNR samples',fmt(m.quality.snr_pairs))+kv('Estimated SNR RX2 − RX1',fmt(m.quality.median_snr_delta_db,2)+' dB',deltaTone(m.quality.median_snr_delta_db,'rx2','rx1'))+kv('Paired telemetry',fmt(q.samples)+' samples · '+fmt(q.seconds)+'s')+kv('Model status',q.reason);
 const names={matched_snr:'Matched SNR',mode_s_rate:'Mode-S rate',clean_fraction:'Clean fraction',coverage:'Coverage',stability:'Stability',network:'Network feedback'};
 $('compositeComponents').innerHTML=Object.entries(names).map(([k,v])=>kv(v,fmt(q.components[k],2))).join('')+kv('Clean RX1 / RX2',q.clean_fraction?.map(v=>v==null?'—':fmt(v*100,1)+'%').join(' / ')||'—')+kv('Median noise RX1 / RX2',q.noise?.map(v=>fmt(v,1)).join(' / ')||'—')+kv('1h full-power health RX1 / RX2',q.hour_health_fraction?.map(v=>v==null?'—':fmt(v*100,1)+'%').join(' / ')||'—')+kv('1h reconnect/restart events',q.hour_disruptions?.join(' / ')||'—');
 statusBadge('feedbackStatus',!mc.feedback_url?'DISABLED':f.error?'UNAVAILABLE':n.ready?'COMPARABLE':f.updated&&!f.networks.length?'NO REPORTS':'LEARNING',!mc.feedback_url?'':f.error?'bad':n.ready?'ok':'research');
 $('feedbackSummary').innerHTML=kv('Bridge status',f.error||(!mc.feedback_url?'Not configured':f.updated?'Polled '+when(f.updated):'Waiting for bridge'),f.error?'bad':f.updated?'good':'muted')+kv('Eligible MLAT connections',fmt(f.eligible_hosts))+kv('RX1 / RX2 stored provider samples',n.counts.join(' / '))+kv('Comparable providers',n.networks.length?n.networks.join(', '):'None')+kv('Network evidence',n.reason);
 $('feedbackRows').innerHTML=f.networks.map(r=>'<tr><td>'+esc(r.host)+'</td><td>'+fmt(r.peer_count)+'</td><td>'+fmt(r.outlier_percent,1)+'%</td><td>'+fmt(r.bad_sync_timeout)+'</td><td>'+fmt(r.positions_per_minute,1)+'</td><td>'+fmt(Math.max(0,s.ts-r.at))+'s</td></tr>').join('')||'<tr><td colspan="6" class="muted">No current network reports. Local comparison is independent of the optional bridge.</td></tr>';
 if(analyticsReady)return;analyticsReady=true;
 $('powerForm').innerHTML='<div class="field"><label for="powerMode">Automatic profile</label><select id="powerMode"><option value="off">Disabled · full reception</option><option value="standby">Standby · stronger eco, other sleeps</option><option value="eco">Eco · both reduced DSP</option><option value="aggressive">Aggressive · both eco, then one sleeps</option></select></div><div class="field-row">'+field('powerRate','Max frames/s per active SDR',p.max_rate,'number','min="1" max="10000"')+field('powerAircraft','Max combined aircraft',p.max_aircraft,'number','min="0" max="1000"')+field('powerQuiet','Quiet minutes',p.quiet_minutes,'number','min="1" max="120"')+field('powerSleep','Maximum reduced minutes',p.max_sleep_minutes,'number','min="5" max="120"')+field('powerProbe','Full-power probe minutes',p.probe_minutes,'number','min="1" max="60"')+field('powerDays','Minimum history days',p.min_days,'number','min="3" max="14"')+field('powerExclusive','Max exclusive aircraft allowed on sleeping SDR',p.max_exclusive,'number','min="0" max="20"')+field('powerPrewake','Wake before busy hour (min)',p.prewake_minutes,'number','min="0" max="45"')+'</div><div class="check-group"><label><input type="checkbox" id="lockMlat1" '+(p.mlat_rx1?'checked':'')+'> RX1 continuous full profile</label><label><input type="checkbox" id="lockMlat" '+(p.mlat_rx2?'checked':'')+'> RX2 continuous full profile</label><label><input type="checkbox" id="protectElected" '+(p.protect_elected?'checked':'')+'> Preserve elected MLAT clock at full profile</label></div><button class="secondary" id="aggressivePreset">Load aggressive preset</button>';
 $('powerMode').value=p.mode;
 $('aggressivePreset').onclick=()=>{$('powerMode').value='aggressive';$('powerRate').value=180;$('powerAircraft').value=5;$('powerQuiet').value=2;$('powerSleep').value=15;$('powerProbe').value=2;$('powerDays').value=3;$('powerExclusive').value=1;toast('Aggressive preset selected; save to apply')};
 $('mlatForm').innerHTML='<div class="field"><label for="mlatMode">MLAT source</label><select id="mlatMode"><option value="auto">Auto · sustained eligible advantage</option><option value="rx1">Pin RX1</option><option value="rx2">Pin RX2</option><option value="off">Disable MLAT output</option></select></div><div class="field-row">'+field('mlatWindow','Quality window (s)',mc.window_seconds,'number','min="30" max="600"')+field('mlatHold','Advantage hold (s)',mc.hold_seconds,'number','min="60" max="3600"')+field('mlatCooldown','Switch cooldown (s)',mc.cooldown_seconds,'number','min="60" max="7200"')+field('mlatPairs','Minimum matched pairs',mc.min_pairs,'number','min="10" max="100000"')+field('mlatMargin','Signal margin dB',mc.margin_db,'number','step="0.1" min="0.5" max="15"')+field('mlatRate','Min message rate ratio',mc.min_rate_ratio,'number','step="0.01" min="0.5" max="1.2"')+field('mlatWin','Min stronger-match fraction',mc.min_win_fraction,'number','step="0.01" min="0.51" max="0.95"')+field('mlatSilence','Clock silence failover (s)',mc.failover_silence_seconds,'number','min="10" max="180"')+'</div><div class="field"><label for="mlatStrategy">Election strategy</label><select id="mlatStrategy"><option value="shadow">Shadow · old election, new score only</option><option value="legacy">Legacy · matched amplitude</option><option value="composite">Composite · experimental active election</option></select></div><div class="field-row">'+field('mlatScoreMargin','Composite margin (points)',mc.score_margin,'number','min="2" max="40" step="0.5"')+field('mlatFeedbackAge','Network comparison max age (s)',mc.feedback_max_age_seconds,'number','min="1800" max="21600"')+'</div>'+field('mlatFeedbackUrl','Optional network feedback JSON URL',mc.feedback_url);
 $('mlatMode').value=mc.mode;
 $('mlatStrategy').value=mc.strategy;
 $('saveMlat').disabled=!s.can_control;
 $('saveMlat').onclick=async()=>{try{if($('mlatStrategy').value==='composite'&&mc.strategy!=='composite'&&!confirm('Enable experimental score-based automatic MLAT elections? Switches disconnect clients for clock resynchronization.'))return;await api('/api/settings',{mlat:{mode:$('mlatMode').value,strategy:$('mlatStrategy').value,score_margin:+$('mlatScoreMargin').value,feedback_url:$('mlatFeedbackUrl').value.trim(),feedback_max_age_seconds:+$('mlatFeedbackAge').value,window_seconds:+$('mlatWindow').value,hold_seconds:+$('mlatHold').value,cooldown_seconds:+$('mlatCooldown').value,min_pairs:+$('mlatPairs').value,margin_db:+$('mlatMargin').value,min_rate_ratio:+$('mlatRate').value,min_win_fraction:+$('mlatWin').value,failover_silence_seconds:+$('mlatSilence').value}});analyticsReady=false;await refresh();toast('MLAT settings saved')}catch(err){toast(err.message,true)}};
 $('captureForm').innerHTML='<div class="field-row">'+field('capMax','Capture size cap GiB (0 = unlimited)',cap.max_gib,'number','min="0" step="0.1"')+field('capReserve','Free disk reserve GiB',cap.reserve_gib,'number','min="0.1" step="0.1"')+'</div>'+field('enrichUrl','Feeder aircraft.json URL (optional)',e.url)+field('registryPath','Registry CSV path',e.registry)+field('enrichAge','Maximum correlated position age (sec)',e.max_age_seconds,'number','min="5" max="60"');
 $('networkProviderForm').innerHTML=providers.map(([id,label,max])=>{
   const p=e.providers?.[id]||{enabled:false,daily_limit:id==='adsbfi'?5760:500};
   return '<div class="field-row"><label class="check"><input type="checkbox" id="net-'+id+'" '+(p.enabled?'checked':'')+'> Enable '+esc(label)+'</label>'+
      field('quota-'+id,'Maximum requests per day',p.daily_limit,'number','min="1" max="'+max+'" step="1"')+'</div>';
 }).join('');
 $('networkProviderForm').innerHTML+='<label class="check"><input type="checkbox" id="networkAssist" '+(e.shadow_assist?'checked':'')+'> Network-assisted AP / one-bit candidate research (shadow only)</label><p class="muted">Uses fresh matching API ICAOs as plausibility hints, never to approve or forward candidate frames.</p>';
 $('saveAnalytics').disabled=!s.can_control;
 $('saveAnalytics').onclick=async()=>{
    const mode=$('powerMode').value;
    if(providers.some(([id])=>$('net-'+id).checked&&!e.providers?.[id]?.enabled)&&!confirm('Enable external ICAO lookups? Only locally observed addresses without fresh positions are sent. Network positions are for local personal analytics only; provider access terms and quotas apply.'))return;
    if(mode!=='off'&&p.mode==='off'&&!confirm('Enable automatic dual-SDR power changes? Reduced DSP and standby may cost reception; MLAT clocks may need to resynchronize. The controller stages changes to keep a healthy receiver active.'))return;
    try{await api('/api/settings',{power:{mode,max_rate:+$('powerRate').value,max_aircraft:+$('powerAircraft').value,quiet_minutes:+$('powerQuiet').value,max_sleep_minutes:+$('powerSleep').value,probe_minutes:+$('powerProbe').value,min_days:+$('powerDays').value,mlat_rx2:$('lockMlat').checked,mlat_rx1:$('lockMlat1').checked,max_exclusive:+$('powerExclusive').value,prewake_minutes:+$('powerPrewake').value,protect_elected:$('protectElected').checked},capture:{max_gib:+$('capMax').value,reserve_gib:+$('capReserve').value},enrichment:{url:$('enrichUrl').value.trim(),registry:$('registryPath').value.trim(),max_age_seconds:+$('enrichAge').value,shadow_assist:$('networkAssist').checked,providers:Object.fromEntries(providers.map(([id])=>[id,{enabled:$('net-'+id).checked,daily_limit:+$('quota-'+id).value}]))}});analyticsReady=false;await refresh();toast('Capture and prediction settings saved')}catch(err){toast(err.message,true)}
 };
}

function renderCooperation(){
 const s=state,c=s.cooperative||{},cfg=s.config.cooperative;
 if(!cfg)return;
 const a=c.candidates||[{},{}],d=c.decoders||[],study=c.gain_study||{};
 $('coopOwners').innerHTML=pairKV('RX1 / RX2 ownership',(c.ownership||[]).map(v=>fmt(v)))+kv('Total handoffs',fmt(c.handoffs||0),'research')+pairKV('Fresh verified ICAOs',(c.verified_cache||[]).map(v=>fmt(v)));
 $('coopHandoffs').innerHTML=(c.recent_handoffs||[]).map(x=>'<tr><td>'+esc(x.hex)+'</td><td class="tone-'+peerTone(x.from)+'">RX'+(x.from+1)+'</td><td class="tone-'+peerTone(x.to)+'">RX'+(x.to+1)+'</td><td class="handoff-reason">'+esc(x.reason)+'</td></tr>').join('')||'<tr><td colspan="4" class="muted">No handoffs yet.</td></tr>';
 $('coopCandidates').innerHTML=pairKV('RX1 / RX2 received',a.map(x=>fmt(x.received||0)))+pairKV('Rejected candidates',a.map(x=>fmt(x.rejected||0)))+pairKV('Peer-cache validation candidates',a.map(x=>fmt(x.peer_cache_candidates||0)))+kv('Fresh network shadow hints',fmt(c.network_hints||0))+pairKV('Network AP plausibility candidates',a.map(x=>fmt(x.network_ap_matches||0)))+pairKV('Network single-bit shadow hypotheses',a.map(x=>fmt(x.network_one_bit_hypotheses||0)))+pairKV('Ambiguous network hypotheses',a.map(x=>fmt(x.network_ambiguous_hypotheses||0)))+pairKV('Unique sampled hypotheses evaluated',a.map(x=>fmt(x.network_evaluated||0)))+pairKV('Clean peer payload corroboration',a.map(x=>fmt(x.network_clean_corroborated||0)))+pairKV('One-bit corroborated',a.map(x=>fmt(x.network_one_bit_clean_corroborated||0)))+pairKV('Expired unmatched (inconclusive)',a.map(x=>fmt(x.network_unmatched_expired||0)))+pairKV('Evidence pending',c.network_evidence?.pending?.map(v=>fmt(v))||['—','—'])+pairKV('Evidence interrupted / overflow',a.map(x=>fmt((x.network_interrupted||0)+(x.network_overflow||0))))+kv('CRC-consistent shadow hypotheses',fmt(c.shadow_recovered||0),'research')+pairKV('Soft-bit candidates',a.map(x=>fmt(x.softbit_candidates||0)))+kv('Soft-bit shadow hypotheses',fmt(c.soft_recovered||0),'research')+kv('Ambiguous pairs',fmt(c.ambiguous||0),c.ambiguous>0?'warn':'muted')+kv('Candidate journal',c.journal?.enabled?fmt(c.journal.written)+' records':'Off',c.journal?.enabled?'info':'muted')+kv('Journal drops',fmt(c.journal?.dropped||0),c.journal?.enabled?faultTone(c.journal.dropped,'bad'):'muted');
 $('coopHypotheses').innerHTML=(c.hypotheses||[]).map(x=>'<tr><td>'+esc(new Date(x.ts*1000).toISOString())+'</td><td><code>'+esc(x.hex)+'</code><br><small>'+esc(x.classification)+'</small></td></tr>').join('')||'<tr><td colspan="2" class="muted">No qualified hypotheses.</td></tr>';
 $('coopDecoders').innerHTML=d.map((x,i)=>'<div><h3>RX'+(i+1)+' · '+(x.available?'DualSky1090':'Stock / unavailable')+'</h3>'+kv('Runtime gain',x.status?fmt(x.status.gain_db,1)+' dB':'—')+kv('Runtime phase',x.status?x.status.phase_enhance?'On':'Off':'—')+kv('Runtime range limit',x.status?fmt(x.status.range_nm)+' nm':'—')+kv('Sampling limited',fmt(x.status?.limited||0),'muted')+kv('Packet sequence gaps',fmt(x.sequence_gaps||0),x.available?faultTone(x.sequence_gaps||0):'muted')+kv('Tuning exclusion',fmt(c.tuning_exclusion_s?.[i]||0,1)+' s')+kv('Last trial',esc(c.last_tune?.[i]?.state||'None'))+kv('Native peer ICAO cache',x.peer_cache?fmt(x.peer_cache.cached)+' entries · '+fmt(x.peer_cache.hits)+' shadow hits':'Off / unavailable',x.peer_cache?'research':'muted')+'</div>').join('');
 $('gainStudy').innerHTML=kv('Status',esc(study.status||'Waiting'))+kv('Gain pair',study.gains_db?.join(' / ')||'—');
 $('gainRows').innerHTML=(study.comparisons||[]).map(x=>'<tr><td>'+x.gains_db.map(v=>fmt(v,1)).join(' / ')+'</td><td>'+fmt(x.windows)+'</td><td>'+fmt(x.mean_diversity_ratio,3)+'</td><td>'+fmt(x.mean_frames_per_aircraft,2)+'</td></tr>').join('')||'<tr><td colspan="4" class="muted">No comparable observations yet.</td></tr>';
 const i=+$('tuneReceiver').value,link=d[i],selected=s.mlat.selected;
 $('tuneApply').disabled=!s.can_control||state.rf_lab?.trial?.active||!cfg.experimental_tuning||!link?.available||!link?.status?.tuning_allowed||selected==null||selected===i||c.tuning_exclusion_s?.some(v=>v>0);
 $('tuneHint').textContent=link?.gain_steps_db?.length?'Supported gain steps: '+link.gain_steps_db.join(', ')+' dB':'No gain steps reported yet.';
 if(!coopReady){
   coopReady=true;
   $('coopSettings').innerHTML=field('coopRate','Rejected candidates per second',cfg.candidate_rate,'number','min="0" max="1000"')+field('coopCap','Candidate cap (MiB)',cfg.candidate_cap_mib,'number','min="16" max="4096"')+field('coopHold','Ownership hold (s)',cfg.owner_hold_s,'number','min="5" max="120"')+field('coopMargin','Ownership score margin',cfg.owner_margin,'number','min="1" max="50"')+'<label><input type="checkbox" id="coopJournal" '+(cfg.candidate_capture?'checked':'')+'> Retain sampled candidates for up to 24 h</label><br><label><input type="checkbox" id="coopSoftbits" '+(cfg.softbits?'checked':'')+'> Export sampled rejected soft bits (next decoder restart)</label><br><label><input type="checkbox" id="coopPeerHints" '+(cfg.peer_hints?'checked':'')+'> Native peer ICAO shadow hints (next decoder restart)</label><br><label><input type="checkbox" id="coopExperimental" '+(cfg.experimental_tuning?'checked':'')+'> Enable experimental session tuning on next restart</label><br><label><input type="checkbox" id="coopStudy" '+(cfg.gain_trials==='shadow'?'checked':'')+'> Rank observed gain pairs (shadow)</label>';
   $('saveCoop').disabled=!s.can_control;
 }
}
function renderRF(){
 const lab=state.rf_lab||{},groups=lab.groups?.[$('rfGrouping').value]||[];
 $('rfGroups').innerHTML=groups.map(g=>{
   const n=g.only[0]+g.shared+g.only[1],width=v=>n?100*v/n:0;
   return '<div class="rf-group"><div class="rf-label"><strong>'+esc(g.label)+'</strong><span>'+fmt(n)+' aircraft</span></div><div class="rf-bar"><i style="width:'+width(g.only[0])+'%;background:var(--a)"></i><i style="width:'+width(g.shared)+'%;background:var(--c)"></i><i style="width:'+width(g.only[1])+'%;background:var(--b)"></i></div><small>'+g.only[0]+' / '+g.shared+' / '+g.only[1]+' · Δ RSSI '+fmt(g.median_delta_db,1)+' dB</small></div>'
 }).join('');
 const fs=state.receivers.map(r=>r.formats||{}),keys=[...new Set(fs.flatMap(x=>Object.keys(x)))].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));
 $('rfFormats').innerHTML=keys.map(k=>'<tr><td>'+esc(k)+'</td>'+fs.map(x=>'<td>'+fmt(x[k]||0)+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="3" class="muted">Waiting for live Beast frames.</td></tr>';
 const history=lab.history;
 const histGroups=history?.groups_14d?.[$('rfGrouping').value]||[];
 $('rfHistoricGroups').innerHTML=histGroups.map(g=>'<tr><td>'+esc(g.label)+'</td><td>'+fmt(g.snapshots)+'</td><td>'+fmt(g.only[0])+'</td><td>'+fmt(g.shared)+'</td><td>'+fmt(g.only[1])+'</td>'+g.median_snapshot_p95_nm.map(v=>'<td>'+fmt(v,1)+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="7" class="muted">Waiting for full/full historical observations.</td></tr>';

 $('rfPeriods').innerHTML=(history?.periods||[]).map(p=>'<tr><td>'+({1:'1 h',24:'24 h',168:'7 d',336:'14 d'}[p.hours])+'</td><td>'+fmt(p.coverage_minutes,1)+'</td>'+p.median_rates.map(v=>'<td>'+fmt(v,1)+'</td>').join('')+'<td>'+fmt(p.median_union,1)+'</td></tr>').join('')||'<tr><td colspan="5" class="muted">Waiting for history analysis.</td></tr>';
 $('rfAlerts').innerHTML=(history?.alerts||[]).map(a=>'<div class="notice">RX'+(a.receiver+1)+' · '+esc(a.kind)+' · '+fmt(a.change,1)+' '+esc(a.unit)+' · '+a.days+' baseline dates</div>').join('')||'<p class="muted">'+(history?'No qualifying regression alerts. A quiet watch is not proof of good reception.':'Waiting for the first history analysis.')+'</p>';
 const ops=lab.operations||{},clock=ops.clock_health||[];
 $('rfClocks').innerHTML=kv('Elected source',ops.elected==null?'None':'RX'+(ops.elected+1),peerTone(ops.elected))+clock.map((x,i)=>kv('RX'+(i+1)+' · resets / quarantined',fmt(x.confirmed_resets)+' / '+fmt(x.quarantined_frames))+kv('RX'+(i+1)+' · maximum backward jump',fmt(x.max_backward_seconds,3)+' s')).join('');
 $('rfPower').innerHTML=kv('RX1 / RX2 profiles',(ops.profiles||[]).join(' / '))+kv('Next forecast busy hour',ops.next_busy_hour_local==null?'Not established':String(ops.next_busy_hour_local).padStart(2,'0')+':00 (node local time)')+kv('Measured electrical power','Not instrumented');
 const p=lab.gain_plan||{};$('rfGain').innerHTML=kv('Status',p.status||'Waiting')+(p.receiver===undefined?'':kv('Trial receiver','RX'+(p.receiver+1))+kv('Baseline / trial / restore',fmt(p.baseline_db,1)+' / '+fmt(p.trial_db,1)+' / '+fmt(p.baseline_db,1)+' dB')+kv('Control','RX'+(2-p.receiver)));
 const tr=lab.trial||{},result=tr.last_result;
 $('trialBadge').textContent=(tr.phase||'idle').toUpperCase();$('trialBadge').className='badge '+(tr.active?'warn':tr.phase==='complete'?'ok':tr.phase==='rollback_required'?'bad':'');
 $('trialFacts').innerHTML=kv('Experiment',tr.reason||'Idle')+kv('Remaining phase time',tr.remaining_seconds==null?'—':fmt(tr.remaining_seconds)+' s')+kv('A / B / A samples',(tr.sample_counts||[]).join(' / '));
 $('trialStart').disabled=!state.can_control||tr.active||p.trial_db==null||!state.config.cooperative.experimental_tuning;
 $('trialCancel').disabled=!state.can_control||!tr.active||tr.cancel_requested;
 $('rfTune').disabled=tr.active;
 $('trialResult').innerHTML=result?'<div class="notice">'+esc(result.reason)+' · '+esc(result.status)+' · baseline '+(result.restored?'restored':'NOT VERIFIED')+'</div>'+kv('Median relative change',result.median_relative_change_percent==null?'Inconclusive':fmt(result.median_relative_change_percent,2)+'%',deltaTone(result.median_relative_change_percent,'good','warn'))+(result.bands||[]).map(b=>kv('Traffic band '+b.band,fmt(b.delta_percent,2)+'% · baseline drift '+fmt(b.baseline_drift_percent,2)+'% · '+(b.comparable?'comparable':'excluded'))).join(''):'';
 const cond=lab.conditional||{};
 $('conditionalRows').innerHTML=(cond.rows||[]).map(r=>'<tr><td>'+esc(r.format)+'</td><td>'+fmt(r.union)+'</td><td>'+fmt(r.shared)+'</td><td>'+fmt(r.only[0])+'</td><td>'+fmt(r.only[1])+'</td>'+r.conditional_detection_ratio.map(v=>'<td>'+(v==null?'Learning':fmt(v*100,1)+'%')+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="7" class="muted">Waiting for sufficient simultaneous observations.</td></tr>';
 $('conditionalNote').textContent=cond.note||'';

}
$('rfGrouping').onchange=()=>state&&renderRF();
$('trialStart').onclick=async()=>{if(!confirm('Run a session-only three-arm gain experiment on the non-elected receiver? The saved gain will not change.'))return;await action('/api/gain-trial/start',{minutes:Number($('trialMinutes').value)},'Supervised gain experiment started')};
$('trialCancel').onclick=()=>action('/api/gain-trial/cancel',{},'Cancellation requested; verifying restoration');
$('rfTune').onclick=()=>{selectTab('cooperation');const p=state?.rf_lab?.gain_plan;if(p?.receiver!==undefined&&p.trial_db!=null){$('tuneReceiver').value=p.receiver;$('tuneOp').value='gain';$('tuneValue').value=p.trial_db;renderCooperation()}};
let addonBusy=false;
function renderFeeder(){
 const f=state.feeder||{},cfg=state.config.feeder;
 $('feederState').textContent=(f.state||'waiting').toUpperCase();$('feederState').className='badge '+(f.state==='online'?'ok':f.state==='unreachable'?'bad':'warn');
 $('feederFacts').innerHTML=kv('Decoder version',f.version)+kv('Aircraft data age',f.age_seconds==null?'—':fmt(f.age_seconds,1)+' s')+kv('Feeder aircraft',fmt(f.aircraft))+kv('Positioned',fmt(f.positions))+kv('MLAT positions',fmt(f.mlat_positions))+kv('Shared / local-only / feeder-only',[f.shared,f.local_only,f.feeder_only].map(x=>fmt(x)).join(' / '))+kv('Last poll',f.updated?when(f.updated):'—');
 $('feederErrors').innerHTML=Object.entries(f.errors||{}).map(([k,v])=>'<div class="notice">'+esc(k)+': '+esc(v)+'</div>').join('');
 $('flowCombined').textContent='ADS-B  TCP '+state.outputs[0].port+' →';$('flowMLAT').textContent='MLAT  TCP '+state.outputs[3].port+' →';
 if(!feederReady&&cfg){feederReady=true;$('feederURL').value=cfg.url;$('feederInterval').value=cfg.interval_seconds;$('feederEnabled').checked=cfg.enabled;$('saveFeeder').disabled=!state.can_control;for(const x of ['feederURL','feederInterval','feederEnabled'])$(x).disabled=!state.can_control}
 const u=f.upstream;
 $('addonCheck').disabled=!state.can_control||!cfg?.enabled||addonBusy;
 $('addonKit').disabled=!state.can_control||!cfg?.enabled||!u||addonBusy;
 $('addonTag').textContent=u?.tag||'NOT CHECKED';
 $('addonFacts').innerHTML=u?kv('Stable upstream release',u.tag)+kv('Published',u.published||'—')+kv('Official assets',fmt(u.assets?.length||0)):kv('Official source','adsbim/adsb-feeder-image');
 $('addonReleaseLink').href=u?.url||'https://github.com/adsbim/adsb-feeder-image/releases';
 $('addonAssets').innerHTML=(u?.assets||[]).map(a=>'<div class="kv"><a class="data-link" href="'+attr(a.url)+'" target="_blank" rel="noopener">'+esc(a.name)+'</a><span>'+fmt(a.bytes/1048576,1)+' MiB '+(a.sha256?'· checksum available':'')+'</span></div>').join('')||'<p class="muted">Check the latest release first.</p>';

}
$('addonCheck').onclick=async()=>{addonBusy=true;renderFeeder();try{await api('/api/adsbim/check',{});await refresh();toast('Official upstream release checked')}catch(e){toast(e.message,true)}finally{addonBusy=false;renderFeeder()}};
$('addonKit').onclick=async()=>{if(!confirm('Download the tagged official installer for review on a NEW Linux host? Nothing will execute on this node.'))return;addonBusy=true;renderFeeder();try{
 const r=await fetch('/api/adsbim/kit',{method:'POST',headers:{'Content-Type':'application/json','X-DualSky-Token':state.control_token},body:'{}'});
 if(!r.ok)throw new Error((await r.json()).error||'Upstream download failed');
 const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');
 a.href=url;a.download='ADSBim-'+state.feeder.upstream.tag+'-install-kit.zip';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),3000);
 toast('Official source kit downloaded; review before installing');
 }catch(e){toast(e.message,true)}finally{addonBusy=false;renderFeeder()}};
$('saveFeeder').onclick=()=>action('/api/settings',{feeder:{enabled:$('feederEnabled').checked,url:$('feederURL').value.trim(),interval_seconds:Number($('feederInterval').value)}},'Feeder companion settings saved');
$('tuneReceiver').onchange=renderCooperation;
$('tuneOp').onchange=renderCooperation;
$('tuneApply').onclick=async()=>{if(!$('tuneValue').value.trim())return toast('Enter a value',true);if(!confirm('Apply a session-only change to the non-elected SDR? This is a hardware experiment.'))return;await action('/api/live-tune',{receiver:+$('tuneReceiver').value,op:$('tuneOp').value,value:+$('tuneValue').value},'Decoder acknowledged the session trial')};
$('saveCoop').onclick=async()=>{try{await api('/api/settings',{cooperative:{candidate_rate:+$('coopRate').value,candidate_cap_mib:+$('coopCap').value,owner_hold_s:+$('coopHold').value,owner_margin:+$('coopMargin').value,candidate_capture:$('coopJournal').checked,softbits:$('coopSoftbits').checked,peer_hints:$('coopPeerHints').checked,experimental_tuning:$('coopExperimental').checked,gain_trials:$('coopStudy').checked?'shadow':'off'}});coopReady=false;await refresh();toast('Cooperation settings saved; restart decoder for capability changes.')}catch(e){toast(e.message,true)}};
let updateReady=false;
function renderUpdates(){
 const u=state?.updates; $('updatesPanel').classList.toggle('hidden',!u);
 if(!u)return;
 if(!updateReady){updateReady=true;$('updateChannel').value=u.settings.channel;$('updateEnabled').checked=u.settings.enabled;$('updateAutoDownload').checked=u.settings.auto_download}
 statusBadge('updateBadge',u.busy?'CHECKING':u.error?'ERROR':u.staged?'STAGED':u.available?'AVAILABLE':'NOT AVAILABLE',u.error?'bad':u.staged?'ok':u.available?'warn':'');
 $('updateFacts').innerHTML=kv('Installed',u.current)+kv('Available',u.available?.tag||'—')+kv('Transaction package',u.available?.transaction_asset?.sha256?'Available · signature required':'Not offered')+kv('Last check',u.checked?when(u.checked):'—')+kv('Staged file',u.staged||'—')+(u.error?'<div class="notice">'+esc(u.error)+'</div>':'');
 $('updateNotes').textContent=u.available?.changelog||'';
 $('stageUpdate').disabled=u.busy||!(u.available?.transaction_asset?.sha256||u.available?.sha256);
 $('checkUpdates').disabled=u.busy;
}
$('saveUpdateSettings').onclick=async()=>{await action('/api/updates/settings',{channel:$('updateChannel').value,enabled:$('updateEnabled').checked,auto_download:$('updateAutoDownload').checked},'Update settings saved');updateReady=false};
$('checkUpdates').onclick=()=>action('/api/updates/check',{},'Update check queued');
$('stageUpdate').onclick=()=>action('/api/updates/download',{},'Verified download queued; not executed');
let spatialReady=false,spatialAt=0,spatialBusy=false,spatialResult=null,spatialError='';
let recorderReady=false,recorderAt=0,recorderBusy=false,recorderResult=null;
const spatialCanvasIds=['spatialRx1','spatialRx2','spatialCombined','spatialReference'];
const spatialHoverIds=['spatialHover1','spatialHover2','spatialHover3','spatialHover4'];
const spatialModes={count:['rx1','rx2'],exclusive:['only1','only2'],direct:['direct1','direct2'],rssi:['rssi1','rssi2'],snr:['snr1','snr2']};
const spatialNames={count:'Observed aircraft samples',exclusive:'Exclusive samples',direct:'Same-cell own position',rssi:'Mean RSSI (dBFS)',snr:'Signal − window noise (dB)'};
function spatialKey(i){return i<2?spatialModes[$('spatialMetric').value][i]:i===2?$('spatialUnion').value:$('spatialRef').value}
function renderSpatial(){
 if(!state?.config?.spatial)return;
 const cfg=state.config.spatial;
 if(!spatialReady){
   spatialReady=true;$('spatialEnabled').checked=cfg.enabled;$('spatialDays').value=cfg.days;$('spatialCap').value=cfg.max_mib;
   $('spatialSave').disabled=!state.can_control;
   const select=$('spatialHours');for(const opt of select.options)opt.disabled=+opt.value>cfg.days*24;
   if(+select.value>cfg.days*24)select.value='24';
   const link=$('openTarHeat');link.classList.add('hidden');
   try{const u=new URL(state.config.enrichment.url);if(['http:','https:'].includes(u.protocol)&&!u.username&&!u.password&&u.pathname.endsWith('/data/aircraft.json')){
      u.pathname=u.pathname.slice(0,-'data/aircraft.json'.length);u.search='?heatmap=200000&heatDuration=24&realHeat';u.hash='';link.href=u.href;link.classList.remove('hidden');
   }}catch(_){}
 }
 const q=state.spatial||{};
 $('spatialStatus').innerHTML=kv('Collection',q.enabled?'Enabled':'Disabled')+kv('Recorded this session',fmt(q.recorded_session))+kv('Dropped spatial samples',fmt(q.dropped_session),faultTone(q.dropped_session))+kv('Writer status',q.error||'Ready',q.error?'warn':'good');
 if(Date.now()-spatialAt>30000)loadSpatial();
 if(spatialResult)drawSpatial();
 else $('spatialSummary').innerHTML=metric('Spatial history',spatialError?'Unavailable':'Waiting','','Collecting snapshots');
}
async function loadSpatial(){
 if(spatialBusy||!state)return;
 spatialBusy=true;spatialAt=Date.now();
 try{
   const q=new URLSearchParams({hours:$('spatialHours').value,alt:$('spatialAlt').value,source:$('spatialSource').value,phase:$('spatialPhase').value});
   const result=await api('/api/spatial?'+q.toString());
   if(spatialAt===0){spatialResult=null;return}
   spatialResult=result;spatialError='';
   if(tab==='spatial')drawSpatial();
 }catch(e){spatialResult=null;spatialError=e.message;if(tab==='spatial')$('spatialSummary').innerHTML=metric('Spatial history','Unavailable','',e.message)}
 finally{spatialBusy=false}
}
function drawSpatial(){
 const r=spatialResult;if(!r)return;
 $('spatialSummary').innerHTML=metric('Positioned samples',fmt(r.mapped),'','All live sources · selected window','merged')+
 metric('Unpositioned samples',fmt(Math.max(0,r.observed-r.mapped)),'','Not assumed missed traffic')+
 metric('Observed snapshots',fmt(r.samples),'',fmt(r.expected_samples)+' possible (UTC-hour aligned)','range')+
 metric('Reference snapshots',fmt(r.reference_live_samples)+' / '+fmt(r.history_samples),'','Live with positions / imported');
 $('spatialLabel1').textContent=spatialNames[$('spatialMetric').value];$('spatialLabel2').textContent=spatialNames[$('spatialMetric').value];
 for(let i=0;i<4;i++)drawSpatialCanvas(i,r);
 $('spatialCells').innerHTML=r.rows.slice().sort((a,b)=>Math.max(b.union,b.reference_live,b.reference_history)-Math.max(a.union,a.reference_live,a.reference_history)).slice(0,14).map(c=>'<tr><td>'+esc(sectors[c.sector])+'</td><td>'+c.ring*10+'–'+(c.ring+1)*10+'</td>'+['rx1','rx2','both','direct1','direct2','reference_live','reference_history'].map(k=>'<td>'+fmt(c[k])+'</td>').join('')+'</tr>').join('')||'<tr><td colspan="9" class="muted">No samples for these filters.</td></tr>';
}
function drawSpatialCanvas(i,r){
 const cv=canvas(spatialCanvasIds[i]);if(!cv)return;
 const {ctx,w,h}=cv,cx=w/2,cy=h/2-4,rad=Math.max(10,Math.min(w,h)/2-29),max=+$('spatialRange').value,key=spatialKey(i),db=/^(rssi|snr)/.test(key);
 const palette=[[72,210,229],[255,186,115],[162,152,255],[105,192,165]][i];
 const cells=r.rows.filter(c=>(c.ring+1)*10<=max);
 // Shared scale across the two receiver plots, not independent visual normalization.
 const scaleKeys=i<2&&!db?spatialModes[$('spatialMetric').value]:[key];
 const top=Math.max(1,...cells.flatMap(c=>scaleKeys.map(k=>c[k]||0)));
 const data=new Map(cells.map(c=>[c.sector+':'+c.ring,c]));
 const arc=(sector,ring)=>{const a=(sector*22.5-11.25-90)*Math.PI/180,b=a+Math.PI/8,inner=ring*10/max*rad,outer=(ring+1)*10/max*rad;ctx.beginPath();ctx.arc(cx,cy,outer,a,b);if(inner>0)ctx.arc(cx,cy,inner,b,a,true);else ctx.lineTo(cx,cy);ctx.closePath()};
 ctx.fillStyle='#0c1723';ctx.beginPath();ctx.arc(cx,cy,rad,0,2*Math.PI);ctx.fill();
 for(const c of cells){
   const val=c[key];if(val==null||(!db&&val<=0))continue;
   const n=db?(key.startsWith('rssi')?Math.max(0,Math.min(1,(val+45)/45)):Math.max(0,Math.min(1,(val+5)/40))):Math.log1p(val)/Math.log1p(top);
   arc(c.sector,c.ring);ctx.fillStyle='rgba('+palette.join(',')+','+(0.14+n*0.82)+')';ctx.fill();
 }
 ctx.strokeStyle='#354b5d';ctx.lineWidth=.7;ctx.font='11px "IBM Plex Mono", monospace';ctx.textAlign='center';ctx.fillStyle='#9aafc0';
 for(let j=1;j<=4;j++){let v=rad*j/4;ctx.beginPath();ctx.arc(cx,cy,v,0,2*Math.PI);ctx.stroke();ctx.fillText(fmt(max*j/4),cx+15,cy-v+11)}
 for(let j=0;j<16;j++){const a=j*Math.PI/8-Math.PI/2;ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(cx+Math.cos(a+Math.PI/16)*rad,cy+Math.sin(a+Math.PI/16)*rad);ctx.stroke();if(j%2===0)ctx.fillText(sectors[j],cx+Math.cos(a)*(rad+14),cy+Math.sin(a)*(rad+14)+4)}
 ctx.fillStyle='#e4edf6';ctx.beginPath();ctx.arc(cx,cy,2.5,0,2*Math.PI);ctx.fill();
 ctx.fillStyle='#91a5b7';ctx.fillText(!cells.some(c=>c[key]!=null&&(db||c[key]>0))?'No matching samples':db?(key.startsWith('rssi')?'Scale −45 to 0 dBFS':'Scale −5 to 35 dB'):'Log color scale · max '+fmt(top),w/2,h-3);
 const el=$(spatialCanvasIds[i]);el.onclick=e=>{const p=el.getBoundingClientRect(),x=e.clientX-p.left-cx,y=e.clientY-p.top-cy,d=Math.hypot(x,y)/rad*max;if(d>=max)return;
   const sector=Math.floor(((Math.atan2(x,-y)*180/Math.PI+360+11.25)%360)/22.5),ring=Math.floor(d/10),c=data.get(sector+':'+ring);
   $(spatialHoverIds[i]).textContent=sectors[sector]+' · '+ring*10+'–'+(ring+1)*10+' NM · '+(c?fmt(c[key],db?1:0)+' '+(db?'dB':'samples')+' · RX1 '+fmt(c.rx1)+' / RX2 '+fmt(c.rx2)+' · overlap '+fmt(c.both):'No matching samples');
 };
}
for(const id of ['spatialHours','spatialAlt','spatialSource','spatialPhase'])$(id).onchange=()=>{spatialAt=0;spatialResult=null;loadSpatial()};
for(const id of ['spatialRange','spatialMetric','spatialUnion','spatialRef'])$(id).onchange=()=>drawSpatial();
$('spatialRefresh').onclick=()=>loadSpatial();
$('spatialSave').onclick=async()=>{try{await api('/api/settings',{spatial:{enabled:$('spatialEnabled').checked,days:+$('spatialDays').value,max_mib:+$('spatialCap').value}});spatialReady=false;spatialAt=0;await refresh();toast('Spatial settings saved')}catch(e){toast(e.message,true)}};

function renderRecorder(){
 if(!state?.config?.flight_recorder)return;
 if(!recorderReady){recorderReady=true;$('recorderEnabled').checked=state.config.flight_recorder.enabled;$('recorderSave').disabled=!state.can_control}
 if(Date.now()-recorderAt>10000)loadRecorder();
 if(recorderResult)drawRecorder();
}
async function loadRecorder(){
 if(recorderBusy)return;recorderBusy=true;recorderAt=Date.now();
 try{recorderResult=await api('/api/flight-recorder');if(tab==='recorder')drawRecorder()}catch(e){$('recorderSummary').innerHTML=metric('Recorder','Unavailable','',e.message)}finally{recorderBusy=false}
}
function drawRecorder(){
 const r=recorderResult;if(!r)return;
 $('recorderSummary').innerHTML=metric('Status',r.active?'Collecting':r.enabled?'Armed':'Disabled','',r.error||'Aggregate telemetry only','merged')+
 metric('Saved incidents',fmt(r.incidents.length),'','Bounded local retention')+metric('Dropped incidents',fmt(r.dropped),'','Writer queue or storage errors')+
 metric('Window',fmt(r.pre_seconds/60)+' + '+fmt(r.post_seconds/60),'min','Pre-trigger / post-trigger');
 $('recorderTrigger').disabled=!state.can_control||!r.enabled||!!r.active;
 $('recorderIncidents').innerHTML=(r.active?'<div class="notice">Collecting: '+esc(r.active.triggers.join(' · '))+'</div>':'')+
 r.incidents.map(x=>'<div class="incident-row"><div><strong>'+esc(x.triggers.join(' · '))+'</strong><small>'+esc(new Date(x.trigger_ts*1000).toLocaleString())+' · '+fmt(x.samples)+' samples · '+(x.complete?'complete':'partial')+'</small></div><a class="secondary" href="/api/flight-recorder/incident?id='+encodeURIComponent(x.id)+'">JSON</a></div>').join('')+(r.incidents.length?'':'<p class="muted">No sealed incident windows yet.</p>');
 $('recorderTimeline').innerHTML=r.timeline.slice(0,50).map(x=>'<div class="kv"><span>'+esc(new Date(x.ts*1000).toLocaleTimeString())+'</span><strong>'+esc(x.event)+'</strong></div>').join('')||'<p class="muted">Waiting for operational transitions.</p>';
}
$('recorderRefresh').onclick=loadRecorder;
$('recorderTrigger').onclick=async()=>{try{await api('/api/flight-recorder/trigger',{});await loadRecorder();toast('Incident window started')}catch(e){toast(e.message,true)}};
$('recorderSave').onclick=async()=>{try{await api('/api/settings',{flight_recorder:{enabled:$('recorderEnabled').checked}});recorderReady=false;recorderAt=0;await refresh();toast('Recorder settings saved')}catch(e){toast(e.message,true)}};

window.addEventListener('resize',()=>{if(state)render()});
if(document.fonts)document.fonts.ready.then(()=>{if(state)render()});
refresh();setInterval(refresh,2000);
