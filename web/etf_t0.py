"""Dashboard fragments for the 513310 T+0 factor board (/etf-t0)."""

ETF_T0_CSS = r'''
.t0-cards{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;margin:18px 0}
.t0-card{padding:15px 16px;background:#fff;border:1px solid var(--line);border-radius:9px}
.t0-card .k{font-size:12px;color:var(--muted)}.t0-card .v{font-size:23px;font-weight:720;margin:6px 0 4px;font-family:var(--mono)}
.t0-card .s{font-size:12px;color:var(--faint);line-height:1.6}
.t0-up{color:var(--up)}.t0-down{color:var(--down)}.t0-warn{color:var(--warn)}
.t0-box{padding:18px 20px;background:#fff;border:1px solid var(--line);border-radius:10px;margin-top:14px}
.t0-box h2{margin:0 0 4px;font-size:16px}.t0-note{font-size:12px;color:var(--muted);line-height:1.7}
.t0-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.t0-chart{width:100%;height:auto;display:block;margin-top:8px}
.t0-chart .axis{font-size:11px;fill:#8795a8}
.t0-legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:8px;font-size:12px;color:var(--muted)}
.t0-legend label{display:inline-flex;align-items:center;gap:5px;cursor:pointer;user-select:none}
.t0-legend i{display:inline-block;width:14px;height:3px;border-radius:2px}
.t0-table{width:100%;border-collapse:collapse;font-size:13px;margin-top:8px}
.t0-table th,.t0-table td{padding:8px 10px;border-bottom:1px solid var(--line2);text-align:right;white-space:nowrap}
.t0-table th:first-child,.t0-table td:first-child,.t0-table th:nth-child(2),.t0-table td:nth-child(2){text-align:left}
.t0-table th{color:var(--muted);font-weight:600;background:#f8fbfe}
.t0-status{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
.t0-dot{width:8px;height:8px;border-radius:50%;background:#16835f}.t0-dot.off{background:#b87916}
.t0-banner{margin-top:14px;padding:12px 16px;border-radius:8px;background:#fff7e8;border:1px solid #f0d9a8;color:#7a5410;font-size:13px;line-height:1.7}
@media(max-width:1100px){.t0-cards{grid-template-columns:repeat(3,minmax(0,1fr))}.t0-grid{grid-template-columns:1fr}}
@media(max-width:640px){.t0-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
'''

ETF_T0_JS = r'''
const t0n=(v,d=2)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'--';
const t0pct=(v,d=2)=>typeof v==='number'&&Number.isFinite(v)?(v>0?'+':'')+v.toFixed(d)+'%':'--';
const t0cls=v=>typeof v==='number'?(v>0?'t0-up':v<0?'t0-down':''):'';
const T0_COLORS={sh513310:'#172b4d',iopv:'#1769c2',kr000660:'#e0832b',kr005930:'#7b4fd6',kr036930:'#c25b9e',b_KOSPI:'#16835f',sh512480:'#b23a76',sh588200:'#8a6d1e',sh512800:'#c0392b',sh688256:'#d9414d',sz002371:'#2f8f9d',sh688012:'#6b8e23',sh603986:'#a0522d',sh688008:'#4f6bd6',sh688981:'#00897b',sh688041:'#b8860b',hf_NQ:'#5b7083','gb_$sox':'#9aa8b8',fx_susdkrw:'#2aa1b3',fx_susdcnh:'#c2a83e'};
const T0_DEFAULT_ON=new Set(['sh513310','iopv','kr000660','kr005930','b_KOSPI','sh512480']);
let t0Timer=null,t0Hidden=null;
const t0Min=t=>{const [h,m]=t.split(':').map(Number);return h*60+m};
function t0Chart(series,{w=1000,h=260,xMin,xMax,xOf=t0Min,fmt=v=>t0n(v,3),zero=false}={}){
  const pts=series.flatMap(s=>s.points.filter(p=>typeof p.v==='number'));
  if(!pts.length)return '<div class="empty">暂无数据</div>';
  let lo=Math.min(...pts.map(p=>p.v)),hi=Math.max(...pts.map(p=>p.v));
  if(zero){lo=Math.min(lo,0);hi=Math.max(hi,0)}
  const pad=(hi-lo)*.08||Math.abs(hi)*.01||1;lo-=pad;hi+=pad;
  const xs=series.flatMap(s=>s.points.map(p=>xOf(p.t)));
  const x0=xMin??Math.min(...xs),x1=xMax??Math.max(...xs);
  const L=58,R=24,T=12,B=26;
  const X=v=>L+(v-x0)*(w-L-R)/Math.max(1,x1-x0),Y=v=>T+(hi-v)*(h-T-B)/(hi-lo);
  let s=`<svg class="t0-chart" viewBox="0 0 ${w} ${h}" role="img">`;
  for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;s+=`<line x1="${L}" x2="${w-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#e8eef5"/><text class="axis" x="4" y="${Y(v)+4}">${esc(fmt(v))}</text>`}
  if(zero&&lo<0&&hi>0)s+=`<line x1="${L}" x2="${w-R}" y1="${Y(0)}" y2="${Y(0)}" stroke="#a9b6c6" stroke-dasharray="4 3"/>`;
  const ticks=[];for(let m=Math.ceil(x0/30)*30;m<=x1;m+=30)ticks.push(m);
  ticks.forEach(m=>{s+=`<text class="axis" x="${X(m)-14}" y="${h-6}">${String(Math.floor(m/60)).padStart(2,'0')}:${String(m%60).padStart(2,'0')}</text>`});
  series.forEach(se=>{
    let d='',prev=null;
    se.points.forEach(p=>{if(typeof p.v!=='number')return;const xv=xOf(p.t);d+=(prev===null||xv-prev>5?'M':'L')+X(xv).toFixed(1)+','+Y(p.v).toFixed(1);prev=xv});
    s+=`<path d="${d}" fill="none" stroke="${se.color}" stroke-width="${se.width||1.6}" ${se.dash?'stroke-dasharray="5 4"':''}/>`;
  });
  const byT={};series.forEach(se=>se.points.forEach(p=>{(byT[p.t]=byT[p.t]||[]).push(se.name+' '+fmt(p.v))}));
  const keys=Object.keys(byT).sort(),bw=Math.max(2,(w-L-R)/Math.max(1,x1-x0));
  keys.forEach(t=>{s+=`<rect x="${X(xOf(t))-bw/2}" y="${T}" width="${bw}" height="${h-T-B}" fill="transparent"><title>${esc(t+'\n'+byT[t].join('\n'))}</title></rect>`});
  return s+'</svg>';
}
function t0PremiumBars(rows,current){
  if(!rows.length)return '<div class="empty">暂无历史收盘溢价（需要日线和净值数据）</div>';
  const w=1000,h=200,L=40,R=10,T=12,B=26,vals=rows.map(r=>r.premium).concat(current??[]);
  const hi=Math.max(...vals,0)*1.1||1,lo=Math.min(0,...vals);
  const step=(w-L-R)/rows.length,Y=v=>T+(hi-v)*(h-T-B)/(hi-lo);
  let s=`<svg class="t0-chart" viewBox="0 0 ${w} ${h}" role="img">`;
  for(let i=0;i<=3;i++){const v=lo+(hi-lo)*i/3;s+=`<line x1="${L}" x2="${w-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#e8eef5"/><text class="axis" x="2" y="${Y(v)+4}">${v.toFixed(1)}%</text>`}
  rows.forEach((r,i)=>{const x=L+i*step,y=Y(Math.max(0,r.premium)),hh=Math.abs(Y(r.premium)-Y(0));
    s+=`<rect x="${x+step*.15}" y="${y}" width="${step*.7}" height="${Math.max(1,hh)}" fill="${r.premium>=8?'#d9414d':r.premium>=5?'#e0a03b':'#7fa7d6'}"><title>${esc(r.date)} 收盘 ${t0n(r.close,3)} 净值 ${t0n(r.nav,4)} 溢价 ${t0pct(r.premium)}</title></rect>`;
    if(i%10===0)s+=`<text class="axis" x="${x}" y="${h-6}">${esc(r.date.slice(5))}</text>`});
  if(typeof current==='number')s+=`<line x1="${L}" x2="${w-R}" y1="${Y(current)}" y2="${Y(current)}" stroke="#172b4d" stroke-dasharray="5 4"/><text class="axis" x="${w-R-110}" y="${Y(current)-5}">当前 ${t0pct(current)}</text>`;
  return s+'</svg>';
}
function t0Body(p){
  if(!p.available)return `<div class="t0-banner">${esc(p.message||'暂无数据')}</div>`;
  const t=p.target||{},st=p.premium_stats||{},status=p.status||{};
  const pctl=st.hist_percentile;
  const premCls=typeof st.current==='number'&&typeof st.hist_mean==='number'?(st.current>=st.hist_mean+2?'t0-up':st.current<=st.hist_mean-2?'t0-down':''):'';
  const cards=[
    ['最新价',t0n(t.price,3),`<span class="${t0cls(t.pct_change)}">${t0pct(t.pct_change)}</span> · 昨收 ${t0n(t.prev_close,3)}`,t0cls(t.pct_change)],
    ['IOPV（实时参考净值）',t0n(t.iopv,4),`昨日净值 ${t0n(t.nav,4)}`,''],
    ['实时溢价率',t0pct(st.current),`今日 ${t0pct(st.day_min)} ~ ${t0pct(st.day_max)}`,premCls],
    ['溢价历史分位',pctl==null?'--':pctl.toFixed(0)+'%',`近 ${st.hist_days||0} 日收盘溢价 · 均值 ${t0pct(st.hist_mean)}`,pctl>=80?'t0-up':pctl<=20?'t0-down':''],
    ['买一 / 卖一',`${t0n(t.bid1,3)} / ${t0n(t.ask1,3)}`,`价差 ${t0n(t.spread,3)} · 挂单 ${t0n((t.bid1_volume||0)/1e4,0)}万 / ${t0n((t.ask1_volume||0)/1e4,0)}万份`,''],
    ['成交额',typeof t.amount==='number'?(t.amount/1e8).toFixed(1)+' 亿':'--',`行情时间 ${esc((t.source_time||'--').slice(11,19))}`,''],
  ];
  const fair=(p.intraday||[]).map(r=>({t:r.t,v:typeof r.iopv==='number'&&typeof st.hist_mean==='number'?r.iopv*(1+st.hist_mean/100):null}));
  const priceChart=t0Chart([
    {name:'价格',color:'#172b4d',width:2,points:p.intraday.map(r=>({t:r.t,v:r.price}))},
    {name:'IOPV',color:'#1769c2',points:p.intraday.map(r=>({t:r.t,v:r.iopv}))},
    {name:'IOPV×(1+均值溢价)',color:'#e0832b',dash:true,points:fair},
  ],{xMin:570,xMax:900,w:640,h:240});
  const premChart=t0Chart([{name:'溢价率',color:'#d9414d',width:2,points:p.intraday.map(r=>({t:r.t,v:r.premium}))}],{xMin:570,xMax:900,w:640,h:240,fmt:v=>t0n(v,2)+'%'});
  if(!t0Hidden)t0Hidden=new Set(p.factors_meta.map(m=>m.symbol).filter(s=>!T0_DEFAULT_ON.has(s)));
  const fs=p.factors_meta.filter(m=>p.factors[m.symbol]&&!t0Hidden.has(m.symbol)).map(m=>({name:m.label,color:T0_COLORS[m.symbol]||'#888',width:m.symbol==='sh513310'?2.4:1.5,dash:m.group==='汇率',points:p.factors[m.symbol]}));
  const legend=p.factors_meta.filter(m=>p.factors[m.symbol]).map(m=>`<label><input type="checkbox" ${t0Hidden.has(m.symbol)?'':'checked'} onchange="t0Toggle('${m.symbol}')"><i style="background:${T0_COLORS[m.symbol]||'#888'}"></i>${esc(m.label)}</label>`).join('');
  const factorChart=t0Chart(fs,{xMin:480,xMax:905,fmt:v=>t0n(v,2)+'%',zero:true,h:300});
  const rows=p.latest.map(r=>{const stale=r.age_seconds==null||r.age_seconds>p.stale_seconds;return `<tr><td>${esc(r.label)}</td><td>${esc(r.group)}</td><td>${r.weight==null?'--':t0n(r.weight,2)+'%'}</td><td>${t0n(r.price,r.price>1000?0:r.price>100?2:4)}</td><td class="${t0cls(r.pct_change)}">${t0pct(r.pct_change)}</td><td>${esc((r.source_time||'--').replace('T',' ').slice(0,19))}</td><td class="${stale?'t0-warn':''}">${r.age_seconds==null?'未采集':stale?'未变化 '+Math.round(r.age_seconds/60)+' 分钟':'实时'}</td></tr>`}).join('');
  return `<div class="t0-cards">${cards.map(c=>`<div class="t0-card"><div class="k">${c[0]}</div><div class="v ${c[3]}">${c[1]}</div><div class="s">${c[2]}</div></div>`).join('')}</div>
  <div class="t0-grid">
   <div class="t0-box"><h2>价格与 IOPV</h2><div class="t0-note">价格和 IOPV 的距离就是溢价。橙色虚线 = IOPV 乘以近 ${st.hist_days||0} 日平均收盘溢价，可作为“常态溢价下的参考价”。</div>${priceChart}</div>
   <div class="t0-box"><h2>盘中溢价率</h2><div class="t0-note">交易所实时溢价（相对 IOPV）。溢价快速收敛时，即使底层资产不跌，ETF 价格也会下跌。</div>${premChart}</div>
  </div>
  <div class="t0-box"><h2>候选影响因子 · 当日涨跌幅</h2><div class="t0-note">横轴为北京时间 08:00–15:05。韩股 08:00–14:30 交易（含 A 股午休），A 股 ETF 09:30–15:00。汇率为虚线。勾选切换显示；悬停查看同一分钟各因子数值。</div><div class="t0-legend">${legend}</div>${factorChart}</div>
  <div class="t0-box"><h2>近 60 日收盘溢价</h2><div class="t0-note">收盘价 ÷ 当日公布净值 − 1。红色 ≥8%，橙色 5%–8%。虚线为当前实时溢价（相对 IOPV，口径近似）。</div>${t0PremiumBars(p.daily_premium||[],st.current)}</div>
  <div class="t0-box"><h2>因子最新值</h2><table class="t0-table"><thead><tr><th>因子</th><th>分组</th><th>基金持仓权重</th><th>最新值</th><th>涨跌幅</th><th>数据源时间</th><th>状态</th></tr></thead><tbody>${rows}</tbody></table>
  <div class="t0-note" style="margin-top:10px">数据日期 ${esc(p.date)} · 本日记录 ${status.rows} 行 · 只在数值变化时写入，休市品种显示“未变化”属正常。持仓权重来自 ${esc(p.holdings_as_of||'--')} 季报前十大持仓，之后会有漂移。</div></div>
  <div class="t0-banner">本页只展示记录数据，不是买卖信号。影响因子的权重和领先关系需积累 1–2 周数据后回归验证；网格与买卖点规则尚未回测。</div>`;
}
function t0Toggle(symbol){t0Hidden.has(symbol)?t0Hidden.delete(symbol):t0Hidden.add(symbol);t0Refresh()}
async function t0Refresh(){
  const p=await get('/api/etf-t0'),s=p.status||{};
  const el=document.getElementById('t0-status');
  if(el)el.innerHTML=`<i class="t0-dot ${s.recording?'':'off'}"></i>${s.recording?'记录中':'记录未更新'} · 最后写入 ${esc((s.last_observed_at||'--').slice(11,19))} · 每 15 秒刷新`;
  const body=document.getElementById('t0-body');if(body)body.innerHTML=t0Body(p);
}
async function etfT0Page(){
  document.title='513310 中韩半导体 · T+0 看板';
  document.getElementById('app').innerHTML=`<div class="topbar"><div class="brand"><div class="brand-mark">↗</div><div><div class="brand-kicker">T+0 ETF DESK · 513310</div><div class="brand-title">中韩半导体ETF 因子看板</div></div></div><div class="top-actions"><span class="t0-status" id="t0-status">正在读取…</span><a class="refresh" href="/">← 返回首页</a><button class="refresh" onclick="t0Refresh()">↻ 刷新</button></div></div><div id="t0-body"><div class="empty">正在读取记录数据…</div></div>`;
  await t0Refresh();
  if(t0Timer)clearInterval(t0Timer);
  t0Timer=setInterval(()=>{if(location.pathname==='/etf-t0'&&!document.hidden)t0Refresh().catch(()=>{})},15000);
}
'''
