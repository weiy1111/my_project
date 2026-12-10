"""Shared index/ETF daily technical cards and independently zoomable charts."""

TECHNICAL_CSS = r'''
.technical-card{margin-top:12px;padding-top:12px;border-top:1px solid var(--line2);font-weight:400;line-height:1.7}
.technical-headline{font-size:15px;font-weight:700;color:#294365}.technical-meta{font-size:11px;color:var(--muted);overflow-wrap:anywhere}
.technical-chips{display:flex;flex-wrap:wrap;gap:7px;margin:10px 0}.technical-chip{display:block;padding:5px 9px;background:#f4f8fc;border:1px solid #dce6f0;border-radius:5px;font-size:12px;font-weight:400;color:#405873}
.technical-chip b{font-family:var(--mono)}.technical-notes{font-size:12px;color:#536980;font-weight:400}.technical-notes p{margin:4px 0}
.technical-stale{border-left:3px solid #c48b2b;padding-left:12px}.technical-chart{margin-top:22px;border-top:1px solid var(--line2);padding-top:16px}.technical-chart h3{font-size:14px;margin:0 0 7px}
.technical-scroll{overflow-x:auto;margin-top:10px}.technical-svg{display:block;width:100%;min-width:760px;height:auto}.technical-empty{padding:20px;background:#f7f9fc;color:var(--muted);font-size:12px}
.technical-method{font-size:12px;line-height:1.8;color:var(--muted)}.technical-method p{margin:8px 0}.technical-current{font-size:12px;line-height:1.8;background:#f5f9fd;padding:12px;margin:10px 0;border-radius:6px}
.raw-score summary .technical-card{cursor:pointer}.raw-score summary .technical-chip{float:none;color:#405873;font-family:inherit}
@media(max-width:700px){.technical-headline{font-size:14px}.technical-chips{gap:5px}.technical-chip{font-size:11px}.technical-notes{font-size:11px}}
'''

TECHNICAL_JS = r'''
const technicalRows=new Map();
const techNum=(v,d=2)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(d):'--';
const techQuality=q=>({fresh:'已收盘',cached:'缓存 · 抓取失败',stale:'日期滞后',unavailable:'不可用'}[q]||'等待更新');
function technicalCard(row){
const t=row.technical||{},v=t.latest||{},sameDay=row.date===t.date;
return `<div class="technical-card ${t.quality==='fresh'?'':'technical-stale'}"><div class="technical-headline">${esc(t.headline||'等待日线更新，暂不综合判断')}</div><div class="technical-chips"><div class="technical-chip">趋势 · <b>${esc(v.trend_label||'--')}</b></div><div class="technical-chip">日线 K / D · <b>${sameDay?techNum(row.k)+' / '+techNum(row.d):'--'}</b></div><div class="technical-chip">RSI14 · <b>${techNum(v.rsi14)}</b></div><div class="technical-chip">威克夫 · <b>${esc(v.event_label||'数据不足')}</b></div></div><div class="technical-notes">${(t.notes||[]).map(note=>`<p>${esc(note)}</p>`).join('')}</div><div class="technical-meta">日线收盘截止 ${esc(t.date||'--')} · ${esc(techQuality(t.quality))} · ${esc(t.source||row.source||'--')} · 展开查看分图和判断规则</div></div>`;
}
function technicalChartsSlot(row,limit=360){
technicalRows.set(String(row.code),row);
return `<div class="technical-slot" data-technical="${esc(row.code)}" data-window="${limit}"></div>`;
}
function renderTechnicalCharts(details){
if(!details.open)return;
const slot=details.querySelector('.technical-slot');if(!slot||slot.dataset.rendered)return;
const row=technicalRows.get(slot.dataset.technical);if(!row)return;
slot.innerHTML=technicalCharts(row,Number(slot.dataset.window));slot.dataset.rendered='true';
}
function techHover(el){
const svg=el.closest('svg');if(!svg)return;
svg.querySelector('.technical-hover').textContent=el.dataset.tip;
const line=svg.querySelector('.technical-crosshair');line.setAttribute('x1',el.dataset.x);line.setAttribute('x2',el.dataset.x);line.style.display='';
}
function technicalPlot(history,kind){
const valid=v=>typeof v==='number'&&Number.isFinite(v);
const rows=history||[],present=rows.some(r=>kind==='rsi'?valid(r.rsi14):kind==='volume'?valid(r.volume_ratio):r.ohlc_valid);
if(!present)return `<div class="technical-empty">${kind==='price'?'缺少真实开高低收，暂不能绘制威克夫价格结构。':kind==='volume'?'成交量历史不足，暂不能判断量价事件。':'RSI14 至少需要15个日线收盘价。'}</div>`;
const w=1000,h=300,left=64,right=24,top=28,bottom=62,plotBottom=h-bottom,step=(w-left-right)/Math.max(1,rows.length),x=i=>left+step*(i+.5);
let lo=0,hi=100;
if(kind==='price'){
const values=rows.flatMap(r=>[r.high,r.low,r.ma20,r.ma60,...(r.range_valid?[r.support,r.resistance]:[])]).filter(valid);
lo=Math.min(...values);hi=Math.max(...values);const pad=(hi-lo||hi*.02)*.07;lo-=pad;hi+=pad;
}else if(kind==='volume'){hi=Math.max(2,...rows.map(r=>valid(r.volume_ratio)?r.volume_ratio:0))*1.1}
const y=v=>top+(hi-v)/(hi-lo||1)*(plotBottom-top);
let svg=`<svg class="technical-svg" data-chart="${kind}" viewBox="0 0 ${w} ${h}" role="img" aria-label="${kind==='rsi'?'日线RSI14':kind==='price'?'威克夫日线价格结构':'相对成交量'}，悬停查看日期">`;
if(kind==='rsi')svg+=`<rect x="${left}" y="${y(100)}" width="${w-left-right}" height="${y(70)-y(100)}" fill="#fff3ef"/><rect x="${left}" y="${y(30)}" width="${w-left-right}" height="${y(0)-y(30)}" fill="#eff6ff"/>`;
const ticks=kind==='rsi'?[0,30,50,70,100]:kind==='volume'?[0,1,1.5,hi]:[lo,lo+(hi-lo)/3,lo+2*(hi-lo)/3,hi];
ticks.forEach(v=>svg+=`<line x1="${left}" x2="${w-right}" y1="${y(v)}" y2="${y(v)}" stroke="#dfe7ef" ${kind==='rsi'||kind==='volume'?'stroke-dasharray="4 4"':''}/><text x="${left-7}" y="${y(v)+4}" text-anchor="end" class="axis">${kind==='rsi'?v:techNum(v,kind==='price'?2:1)}</text>`);
const line=(key,color,dash='',condition=()=>true)=>{
let pen=false,d='';rows.forEach((r,i)=>{if(!valid(r[key])||!condition(r)){pen=false;return}d+=(pen?' L':' M')+x(i).toFixed(2)+','+y(r[key]).toFixed(2);pen=true});
return `<path d="${d}" stroke="${color}" stroke-width="1.5" fill="none" ${dash?`stroke-dasharray="${dash}"`:''}/>`;
};
if(kind==='rsi')svg+=line('rsi14','#1769c2');
if(kind==='price'){
rows.forEach((r,i)=>{if(!r.ohlc_valid)return;const color=r.close>=r.open?'#c54c50':'#188566',bw=Math.max(.8,Math.min(10,step*.6));svg+=`<line x1="${x(i)}" x2="${x(i)}" y1="${y(r.high)}" y2="${y(r.low)}" stroke="${color}"/><rect x="${x(i)-bw/2}" y="${y(Math.max(r.open,r.close))}" width="${bw}" height="${Math.max(.8,Math.abs(y(r.open)-y(r.close)))}" fill="${color}"/>`});
svg+=line('ma20','#d09121')+line('ma60','#6679ad')+line('support','#16835f','5 4',r=>r.range_valid)+line('resistance','#be6656','5 4',r=>r.range_valid);
rows.forEach((r,i)=>{if(!r.event)return;const color=['ut','sow'].includes(r.event)?'#b96135':'#1769c2';svg+=`<path d="M${x(i)-3},${y(r.high)-6} L${x(i)+3},${y(r.high)-6} L${x(i)},${y(r.high)-2} Z" fill="${color}"/>`});
}
if(kind==='volume')rows.forEach((r,i)=>{if(!valid(r.volume_ratio))return;svg+=`<rect x="${x(i)-step*.3}" y="${y(r.volume_ratio)}" width="${Math.max(.8,step*.6)}" height="${plotBottom-y(r.volume_ratio)}" fill="${r.close>=r.open?'#cc7779':'#6cae98'}"/>`});
const indices=[...new Set([0,Math.round((rows.length-1)/3),Math.round(2*(rows.length-1)/3),rows.length-1])];
indices.forEach(i=>svg+=`<text x="${x(i)}" y="${plotBottom+19}" text-anchor="${i===0?'start':i===rows.length-1?'end':'middle'}" class="axis">${esc(rows[i].date)}</text>`);
svg+=`<line class="technical-crosshair" x1="0" x2="0" y1="${top}" y2="${plotBottom}" stroke="#7993ad" stroke-dasharray="3 3" style="display:none"/><text class="technical-hover axis" x="${left}" y="${h-9}">移动到图中查看完整日期与指标；点击放大</text>`;
rows.forEach((r,i)=>{
const tip=r.date+(kind==='rsi'?` · RSI14 ${techNum(r.rsi14)} · ${r.trend_label}`:kind==='volume'?` · 量比 ${techNum(r.volume_ratio)} · 同源原始量 ${techNum(r.volume,0)} · ${r.event_label}`:` · 开 ${techNum(r.open,3)} 高 ${techNum(r.high,3)} 低 ${techNum(r.low,3)} 收 ${techNum(r.close,3)} · ${r.event_label}`);
svg+=`<rect class="technical-hit" x="${x(i)-step/2}" y="${top}" width="${step}" height="${plotBottom-top}" fill="transparent" data-tip="${esc(tip)}" data-x="${x(i)}" onpointerenter="techHover(this)" onclick="techHover(this)"><title>${esc(tip)}</title></rect>`;
});
return `<div class="technical-scroll"><div class="zoomable-chart" onclick="openChartModal(this,'${kind==='rsi'?'RSI14 日线动量':kind==='price'?'威克夫日线价格结构':'日线相对成交量'}')">${svg}</svg></div></div>`;
}
function technicalCharts(row,limit){
const t=row.technical||{},rows=(t.history||[]).slice(-limit),v=t.latest||{},events=rows.filter(r=>r.event).slice(-8).reverse();
const meta=`${esc(rows[0]?.date||'--')} 至 ${esc(rows[rows.length-1]?.date||'--')} · ${esc(techQuality(t.quality))} · 仅已收盘日线`;
return `<section class="technical-chart"><h3>RSI14 · 日线动量</h3><div class="technical-meta">${meta}<br>30 / 70 为超卖、超买参考，50 为动量中线；趋势行情可持续高位或低位，不单独作为买卖信号。</div>${technicalPlot(rows,'rsi')}</section><section class="technical-chart"><h3>威克夫 · 日线价格结构</h3><div class="technical-meta">${meta}<br>红涨绿跌 · 金线 MA20 · 灰蓝线 MA60 · 绿/棕虚线为此前40日有效区间下/上沿。三角标记是量价候选事件，悬停查看；不是买卖点，也不自动认定吸筹/派发阶段。</div>${technicalPlot(rows,'price')}<div class="technical-current">${esc(v.event_label||'等待价格和成交量历史')} · 前40日下沿 ${techNum(v.support,3)} / 上沿 ${techNum(v.resistance,3)} · ${v.range_valid?'区间有效':'区间未确认'}<br>${(v.evidence||[]).map(esc).join('；')}${v.invalidation!=null?'<br>当前候选失效参考：'+techNum(v.invalidation,3)+'（'+(['ut','sow'].includes(v.event)?'向上突破':'向下失守')+'）':''}${v.effort?'<br>'+esc(v.effort):''}</div><details class="raw-score"><summary>最近量价候选事件 · ${events.length} 条</summary><div class="raw-score-body technical-method">${events.map(r=>`<p><strong>${esc(r.date)} · ${esc(r.event_label)}</strong><br>${(r.evidence||[]).map(esc).join('；')} · 当时失效参考 ${techNum(r.invalidation,3)}</p>`).join('')||'<p>当前展示区间内暂无候选事件。</p>'}</div></details></section><section class="technical-chart"><h3>威克夫 · 相对成交量</h3><div class="technical-meta">${meta}<br>当日成交量 ÷ 此前20日平均成交量，排除当日；1 为常量参考，1.5 为放量参考。只比较同一来源，不将不同接口的手数/份数直接拼接。</div>${technicalPlot(rows,'volume')}</section><details class="raw-score"><summary>多指标判断规则与公式</summary><div class="raw-score-body technical-method">${(t.method||[]).map(rule=>`<p>${esc(rule)}</p>`).join('')||'<p>等待监控进程更新日线指标。</p>'}</div></details>`;
}
'''
