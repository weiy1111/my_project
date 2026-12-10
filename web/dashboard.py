from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from data.kline import TencentDailyKlineProvider
from data.tencent import TencentProvider
from storage.dashboard import DashboardRepository
from web.scoring import scoring_details
from data.index_regime import completed_session
from data.etf_regime import ETFRegimeService, ETF_UNIVERSE
from features.index_regime import combine_index_regime, IndexRegimeConfig
from features.market_phase import build_market_phase, EXCLUDED_SECTORS
from features.technical import attach_technical
from features.trin_guidance import add_trin_guidance
from features.index_advice import index_advice
from web.market_phase import MARKET_PHASE_CSS, MARKET_PHASE_JS
from web.technical import TECHNICAL_CSS, TECHNICAL_JS
from web.etf_t0 import ETF_T0_CSS, ETF_T0_JS
from etf_t0.report import build_report as build_etf_t0_report
from app.market_schedule import AShareMarketSchedule


INDEX_HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A股推送监控</title>
<style>
:root{--bg:#f4f7fb;--bg2:#fff;--surface:#fff;--surface2:#f8fafc;--line:#dce5ef;--line2:#e8eef5;--text:#172b4d;--muted:#66758a;--faint:#8795a8;--accent:#1769c2;--up:#d9414d;--down:#16835f;--warn:#b87916;--mono:"SFMono-Regular",Consolas,"Liberation Mono",monospace}
*{box-sizing:border-box}html{min-height:100%;background:var(--bg)}body{min-height:100vh;margin:0;color:var(--text);font-family:Inter,"PingFang SC","Microsoft YaHei",sans-serif;background:linear-gradient(180deg,#fff 0,#f4f7fb 430px,#eef3f8 100%)}
.shell{width:100%;max-width:1840px;margin:auto;padding:28px 28px 64px}.topbar{display:flex;justify-content:space-between;align-items:center;gap:22px;padding-bottom:24px;border-bottom:1px solid var(--line2)}.brand{display:flex;align-items:center;gap:13px}.brand-mark{width:34px;height:34px;border:1px solid #9ec5ed;border-radius:9px;background:linear-gradient(135deg,#e5f1ff,#f7fbff);display:grid;place-items:center;color:var(--accent);font-weight:800;letter-spacing:-2px}.brand-kicker{font-size:11px;letter-spacing:2px;color:var(--accent);text-transform:uppercase}.brand-title{font-size:22px;font-weight:750;letter-spacing:.3px;margin-top:2px}.top-actions{display:flex;align-items:center;gap:14px}.live{display:inline-flex;align-items:center;gap:7px;color:#16835f;font:12px var(--mono)}.live-dot{width:7px;height:7px;border-radius:50%;background:var(--down);box-shadow:0 0 0 4px #16835f1c}.refresh{border:1px solid #b7cde3;background:#fff;color:#245985;border-radius:7px;padding:9px 14px;cursor:pointer;font-size:12px}.refresh:hover{background:#eef6ff;border-color:#6fa6d8}
h1{margin:0;font-size:28px}h2{margin:0 0 16px;font-size:17px;letter-spacing:.2px}.sub{color:var(--muted);margin-top:8px;font-size:12px;line-height:1.5}.summary{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:24px 0 30px}.metric,.panel{background:var(--surface);border:1px solid var(--line);border-radius:10px;box-shadow:0 8px 24px #25476b12}.metric{padding:15px 17px;position:relative;overflow:hidden}.metric:after{content:"";position:absolute;right:-28px;bottom:-35px;width:105px;height:105px;border-radius:50%;background:#4ea1ff0d}.metric b{font:700 26px var(--mono);display:block;letter-spacing:-1px}.metric span{color:var(--muted);font-size:12px;display:block;margin-top:7px}.section{margin-top:30px}.section-head{display:flex;justify-content:space-between;align-items:center;padding-bottom:11px;border-bottom:1px solid var(--line2)}.section-head h2{margin:0}.count{font:12px var(--mono);color:var(--faint)}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(285px,1fr));gap:12px;margin-top:13px}
.card{display:block;text-decoration:none;color:inherit;padding:17px;transition:.16s;cursor:pointer;position:relative;overflow:hidden}.card:before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--faint)}.card:hover{transform:translateY(-2px);border-color:#9fc1df;box-shadow:0 12px 28px #25476b24}.card-top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}.name{font-weight:700;font-size:16px;letter-spacing:.2px}.code{font:12px var(--mono);color:var(--faint);margin-top:5px}.badge{font-size:11px;border-radius:4px;padding:5px 8px;font-weight:600;white-space:nowrap;letter-spacing:.2px}.badge.ok{color:#167052;background:#e7f6ef;border:1px solid #a7dec5}.badge.review{color:#9a6517;background:#fff5df;border:1px solid #ecd092}.stats{display:grid;grid-template-columns:1fr 1fr;margin-top:18px;gap:10px;padding-top:12px;border-top:1px solid var(--line2)}.stat label{display:block;color:var(--faint);font-size:10px;margin-bottom:6px;letter-spacing:.3px}.stat strong{font:600 14px var(--mono);color:#294365}.date{font-size:11px!important;color:#5c718b!important;white-space:nowrap}.empty{color:var(--faint);padding:26px 4px}.hidden{display:none}
.back{display:inline-flex;text-decoration:none;color:#1769c2;font-size:12px;margin-bottom:22px;align-items:center;gap:5px}.detail-head{display:flex;justify-content:space-between;align-items:flex-start;gap:15px}.detail-title{font-size:26px;font-weight:750}.chart-wrap{margin-top:20px;padding:20px}.chart-meta{display:flex;gap:22px;color:var(--muted);font:12px var(--mono);margin-bottom:8px;flex-wrap:wrap}.chart{width:100%;height:430px;display:block}.axis{font:11px var(--mono);fill:#71879e}.gridline{stroke:#dfe7ef;stroke-width:1}.up{fill:var(--up);stroke:var(--up)}.down{fill:var(--down);stroke:var(--down)}.line{stroke:#7798c1;fill:none;stroke-width:1.5}.detail-grid{display:grid;grid-template-columns:1.2fr .8fr;gap:14px;margin-top:14px}.info{padding:20px}.info dl{display:grid;grid-template-columns:110px 1fr;gap:12px;margin:0;font-size:12px}.info dt{color:var(--faint)}.info dd{margin:0;color:#405873}.reason{line-height:1.7;color:#5c718b;font-size:12px}
.board-section{margin-top:34px}.board-title{display:flex;align-items:center;gap:10px;margin:0;padding:0 0 12px;border-bottom:2px solid #d8e4f0;font-size:19px}.board-title:before{content:"";width:4px;height:20px;border-radius:3px;background:var(--accent)}.board-count{font:12px var(--mono);font-weight:400;color:var(--faint)}.status-section{margin-top:20px}.status-section .section-head{border-bottom:1px solid var(--line2)}
.score-panel{margin-top:14px;padding:20px}.formula{padding:11px 13px;background:#f5f9fd;border:1px solid #dce8f3;border-radius:7px;color:#49637d;font:12px var(--mono);line-height:1.7}.score-table{width:100%;border-collapse:collapse;margin-top:14px;font-size:12px}.score-table th,.score-table td{padding:9px 8px;text-align:left;border-bottom:1px solid var(--line2)}.score-table th{font-size:11px;color:var(--faint);font-weight:500}.score-table td:nth-child(n+2){font-family:var(--mono);text-align:right}.score-total{font-weight:700;color:var(--accent)}.score-note{font-size:11px;color:var(--muted);margin-top:12px;line-height:1.6}
.index-panel{margin-top:20px;padding:18px}.index-panel-head{display:flex;justify-content:space-between;align-items:center;gap:12px}.index-state{font-weight:700;color:var(--accent)}.index-metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:14px}.index-metric{padding:11px;background:#f7fafd;border:1px solid var(--line2);border-radius:7px}.index-metric b{display:block;font:700 18px var(--mono);color:#294365}.index-metric span{display:block;margin-top:5px;color:var(--muted);font-size:11px}.index-table{width:100%;border-collapse:collapse;margin-top:14px;font-size:12px}.index-table th,.index-table td{padding:8px;border-bottom:1px solid var(--line2);text-align:left}.index-table th{font-size:11px;color:var(--muted);font-weight:500}.index-table td:nth-child(n+2){font-family:var(--mono)}.index-tag{font-size:11px;color:#1769c2;background:#edf5ff;border:1px solid #c9dff5;border-radius:4px;padding:3px 6px}.index-note{margin-top:10px;color:var(--muted);font-size:11px;line-height:1.6}
.raw-score{margin-top:12px;border:1px solid var(--line);border-radius:8px;background:#fff}.raw-score summary{cursor:pointer;padding:14px;color:var(--text);font-weight:600;font-size:13px}.raw-score summary span{float:right;color:var(--accent);font-family:var(--mono)}.raw-score-body{padding:0 14px 14px}.trace-table{width:100%;min-width:640px;border-collapse:collapse;font-size:12px;line-height:1.65}.trace-table th,.trace-table td{text-align:left;vertical-align:top;padding:10px 8px;border-bottom:1px solid var(--line2);overflow-wrap:anywhere}.trace-table th{color:var(--muted);font-weight:500}.trace-table td:first-child{width:15%}.trace-table td:nth-child(2){width:39%}.trace-table td:last-child{white-space:nowrap;font-family:var(--mono);color:var(--accent)}.trace-note{color:var(--muted);font-size:11px;margin-top:5px}
.etf-toolbar{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:18px 0 12px}.etf-table{width:100%;border-collapse:collapse;font-size:12px}.etf-table th,.etf-table td{padding:11px 9px;border-bottom:1px solid var(--line2);text-align:left;vertical-align:top}.etf-table th{font-size:11px;color:var(--muted);font-weight:500}.etf-table td:nth-child(n+3){font-family:var(--mono)}.etf-rank{font:700 16px var(--mono);color:var(--accent)}.etf-name{font-weight:700}.etf-signal{display:inline-block;border-radius:4px;padding:4px 7px;font-size:11px;background:#f3f6fa;color:#52677f}.etf-signal.near{background:#fff5df;color:#9a6517}.etf-signal.cross{background:#e7f6ef;color:#167052}.etf-muted{color:var(--muted);font-size:11px;line-height:1.6}.etf-back{margin-top:17px}
.zoomable-chart{position:relative;cursor:zoom-in}.zoomable-chart:after{content:'点击放大';position:absolute;right:10px;top:8px;padding:4px 7px;border-radius:4px;background:#172b4dcc;color:#fff;font-size:10px;pointer-events:none;opacity:.8}.chart-modal{position:fixed;inset:0;z-index:1000;display:none;align-items:center;justify-content:center;padding:28px;background:#10243dcc}.chart-modal.open{display:flex}.chart-modal-card{position:relative;width:min(96vw,1500px);height:min(88vh,850px);padding:38px 18px 18px;background:#fff;border-radius:12px;box-shadow:0 20px 70px #06142680;overflow:auto}.chart-modal-card .zoom-content{min-width:760px}.chart-modal-card svg{width:100%;height:auto;min-height:480px}.chart-modal-close{position:absolute;right:13px;top:9px;border:0;background:#edf3f8;color:#294365;border-radius:6px;padding:7px 11px;font-size:18px;line-height:1;cursor:pointer}.chart-modal-title{position:absolute;left:18px;top:13px;color:#5d7187;font-size:12px}
@media(max-width:700px){.shell{padding:20px 15px 45px}.summary{grid-template-columns:1fr 1fr}.summary .metric:last-child{grid-column:span 2}.topbar{align-items:flex-start;flex-direction:column}.top-actions{width:100%;justify-content:space-between}.detail-grid{grid-template-columns:1fr}.chart{height:300px}}
</style></head><body><main class="shell" id="app"></main>
<script>
const fmt=(v)=>{if(!v)return '--';const d=new Date(v);return isNaN(d)?v:d.toLocaleString('zh-CN',{hour12:false})};
const esc=(v)=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function get(path){const r=await fetch(path);if(!r.ok)throw Error(await r.text());return r.json()}
function closeChartModal(){const modal=document.getElementById('chart-modal');if(modal)modal.classList.remove('open')}
function openChartModal(el,title='行情走势图'){
let modal=document.getElementById('chart-modal');
if(!modal){document.body.insertAdjacentHTML('beforeend','<div id="chart-modal" class="chart-modal" onclick="if(event.target===this)closeChartModal()"><div class="chart-modal-card"><button class="chart-modal-close" onclick="closeChartModal()" aria-label="关闭">×</button><div class="chart-modal-title"></div><div class="zoom-content"></div></div></div>');modal=document.getElementById('chart-modal')}
modal.querySelector('.chart-modal-title').textContent=title;modal.querySelector('.zoom-content').innerHTML=el.querySelector('svg')?.outerHTML||el.outerHTML;modal.classList.add('open')
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeChartModal()})
const scoreNumber=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'暂无记录';
function scoreTable(section){
const rows=section.components;
const formula=rows.map(r=>`${r.label} × ${typeof r.weight==='number'?scoreNumber(r.weight*100)+'%':'未知权重'}`).join(' ＋ ');
return `<div class="formula">${esc(formula)} ＝ ${scoreNumber(section.total)} 分</div><div style="overflow-x:auto"><table class="score-table"><thead><tr><th>评分项</th><th>原始分 / 100</th><th>权重</th><th>满分贡献</th><th>本次贡献分</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(r.label)}</td><td>${scoreNumber(r.score)}</td><td>${typeof r.weight==='number'?scoreNumber(r.weight*100)+'%':'暂无记录'}</td><td>${typeof r.weight==='number'?scoreNumber(r.weight*100):'暂无记录'}</td><td>${scoreNumber(r.contribution)}</td></tr>`).join('')}<tr class="score-total"><td colspan="4">合计（百分制）</td><td>${scoreNumber(section.total)}</td></tr></tbody></table></div>`;
}
function rawScorePanel(trace){
if(!trace)return '';
const value=v=>v===null||v===undefined?'暂无记录':typeof v==='boolean'?(v?'是':'否'):typeof v==='number'?(Number.isFinite(v)?String(Number(v.toFixed(4))):'暂无记录'):String(v);
return `<h3>原始分是怎么得到的</h3><div class="score-note">${trace.recorded?'以下为当次计算时保存的步骤与输入。':'旧记录没有保存逐步计算过程；以下公式仅作当前规则参考，不代表当时已执行。'}“限幅”表示将结果限制在0～100；涨跌幅与换手率按百分数输入，例如涨2%输入2。步骤保留更多小数，最终原始分取两位小数。点击标题可收起或展开。</div>${trace.groups.map(g=>`<details class="raw-score" open><summary>${esc(g.label)}<span>${scoreNumber(g.total)} 分</span></summary><div class="raw-score-body" style="overflow-x:auto"><table class="trace-table"><thead><tr><th>步骤</th><th>计算公式 / 触发条件</th><th>本次输入与说明</th><th>结果 / 加分</th></tr></thead><tbody>${g.steps.map(r=>`<tr><td>${esc(r.label)}</td><td>${esc(r.formula)}</td><td>${Object.entries(r.inputs||{}).map(([k,v])=>`${esc(k)}：${esc(value(v))}`).join('<br>')}<div class="trace-note">${esc(r.note)}</div></td><td>${esc(value(r.result))}</td></tr>`).join('')}</tbody></table></div></details>`).join('')}`;
}
function scoringPanel(d){
if(!d)return '';
const source=d.source==='push_snapshot'?'推送时保存的评分快照':d.source==='historical_match'?'历史关联记录（按推送前 5 分钟内的同策略记录匹配，非完整推送快照）':'该次推送未留存本地评分明细';
return `<section class="panel score-panel"><h2>评分公式与权重</h2><div class="score-note">${esc(source)} · 推送时间：${esc(fmt(d.pushed_at))}${d.evaluated_at?' · 评分时间：'+esc(fmt(d.evaluated_at)):''}${d.strategy_version?' · 策略：'+esc(d.strategy_version):''}</div><h3>本地策略分</h3>${d.baseline?scoreTable(d.baseline):`<div class="empty">本地总分：${scoreNumber(d.recorded_baseline_score)}；各项权重或评分明细未留存，无法还原。</div>`}<div class="score-note">风险安全分＝100－风险分；本次风险分：${scoreNumber(d.risk_score)}。数据质量分：${scoreNumber(d.quality_score)}，用于门槛检查，不额外加入本地总分。</div>${rawScorePanel(d.raw_scores)}<h3>模型门禁综合分</h3>${scoreTable(d.gate)}<div class="score-note">模型放行分由记录中的放行概率 × 100 换算；模型综合分＝模型放行分 × 模型权重＋本地策略分 × 本地权重。综合分门槛：${scoreNumber(d.gate.threshold)} 分；放行概率门槛：${typeof d.gate.probability_threshold==='number'?scoreNumber(d.gate.probability_threshold)+'%':'暂无记录'}。推送还需满足风险、数据质量及执行条件，分数达标不等于一定推送。缺失数据表示未计算或未留存，非零分；表格四舍五入可能产生微小尾差。</div></section>`;
}
function card(s){
const change=s.return_since_first_push_pct;
const valid=typeof change==='number'&&Number.isFinite(change);
const price=v=>typeof v==='number'?v.toFixed(2):'--';
return `<a class="card panel" href="/stock/${esc(s.code)}"><div class="card-top"><div><div class="name">${esc(s.name)}</div><div class="code">${esc(s.code)}</div></div><span class="badge ${s.category==='qualified'?'ok':'review'}">${s.category==='qualified'?'符合推送要求':'人工复核'}</span></div>
<div class="stat" style="margin-top:18px"><label>${s.return_basis==='first_push'?'首次推送至今涨跌幅':'最早留存推送至今涨跌幅'}</label><strong style="font-size:26px;color:${!valid||change===0?'#708096':change>0?'#d94b4b':'#20835f'}">${valid?(change>0?'+':'')+change.toFixed(2)+'%':'暂无数据'}</strong></div>
<div class="sub">推送价 ¥${price(s.first_push_price)} → 最新价 ¥${price(s.latest_price)}</div>
<div class="sub">${s.latest_price_source==='tencent'?'腾讯行情':'最近记录行情'} · ${esc(fmt(s.latest_price_at))}</div>
${s.return_basis!=='first_push'?'<div class="sub">历史推送曾被覆盖，按最早留存记录计算</div>':''}
<div class="stats"><div class="stat"><label>推送次数</label><strong>${s.push_count} 次</strong></div><div class="stat"><label>最后推送</label><strong class="date">${fmt(s.last_pushed_at)}</strong></div></div><div class="sub">${s.return_basis==='first_push'?'首次推送':'最早留存推送'} ${fmt(s.first_pushed_at)} · ${s.channels.join('、')}</div></a>`}
function boardOf(stock){const code=String(stock.code||'').padStart(6,'0');if(/^30/.test(code))return '创业板';if(/^68/.test(code))return '科创板';return '主板'}
function indexHover(el,text){const svg=el.closest('svg'),label=svg&&svg.querySelector('.index-hover');if(label){label.textContent=text;label.setAttribute('fill','#1769c2')}}
function indexChart(rows,provisional,options={}){
if(!rows?.length)return '';
const price=v=>options.etf?'价格 '+Number(v).toFixed(3):'点数 '+Math.round(Number(v));
const chartWindow=options.etf?360:180;
const dailyBars=rows.slice(-chartWindow);
// Append an unfinished bar only when it belongs to the same timeframe as
// this chart. The daily chart therefore receives a daily estimate; the
// separate hourly chart may receive a 60-minute estimate.
const live=provisional&&provisional.quality==='provisional'&&Number.isFinite(Number(provisional.k))&&Number.isFinite(Number(provisional.d))
  ? {...provisional,date:String(provisional.date||'').replace('T',' '),intraday:provisional.intraday===true,daily_provisional:provisional.daily_provisional===true}:null;
const bars=live?[...dailyBars,live]:dailyBars;
const confirmedBars=live?bars.slice(0,-1):bars;
const x=i=>40+i*900/Math.max(1,bars.length-1),y=v=>180-v*1.5;
const path=key=>bars.map((r,i)=>(i?'L':'M')+x(i).toFixed(2)+','+y(r[key]).toFixed(2)).join(' ');
const confirmedPath=key=>confirmedBars.map((r,i)=>(i?'L':'M')+x(i).toFixed(2)+','+y(r[key]).toFixed(2)).join(' ');
const projectedPath=key=>live&&confirmedBars.length?`M${x(confirmedBars.length-1).toFixed(2)},${y(confirmedBars[confirmedBars.length-1][key]).toFixed(2)} L${x(bars.length-1).toFixed(2)},${y(live[key]).toFixed(2)}`:'';
const left=bars.length>1?bars[bars.length-2]:bars[0],right=bars[bars.length-1];
const point=(r,label,anchor,xpos)=>r&&!options.etf?`<g><rect x="${anchor==='start'?xpos:xpos-360}" y="4" width="360" height="18" rx="3" fill="#fff" opacity=".94"/><text x="${xpos}" y="17" text-anchor="${anchor}" class="axis" style="font-size:10px">${label} ${esc(r.date)}${r.intraday?' · 60分钟盘中预判':r.daily_provisional?' · 日线盘中预估':''} · ${price(r.close)} · K${Number(r.k).toFixed(2)} D${Number(r.d).toFixed(2)} J${Number(r.j).toFixed(2)}</text></g>`:'';
const liveMark=live?`<line x1="${x(bars.length-1)}" x2="${x(bars.length-1)}" y1="30" y2="180" stroke="#8a58c7" stroke-dasharray="4 3"><title>${esc(live.date)} · ${live.intraday?'60分钟盘中预判':live.daily_provisional?'日线盘中预估':'盘中预判'} · ${price(live.close)} · K${Number(live.k).toFixed(2)} D${Number(live.d).toFixed(2)} J${Number(live.j).toFixed(2)}</title></line>`:'';
return `<div class="zoomable-chart" onclick="openChartModal(this,'${options.etf?'ETF':'指数'} K/D 走势')"><svg viewBox="0 0 980 230" role="img" aria-label="${options.etf?'ETF K与D走势':'指数K与D走势，显示最近左侧和右侧数值点及日线盘中预估'}" style="width:100%;min-width:320px"><rect x="40" y="30" width="900" height="30" fill="#fff0ef"/><rect x="40" y="150" width="900" height="30" fill="#edf5ff"/>${[20,80].map(v=>`<line x1="40" x2="940" y1="${y(v)}" y2="${y(v)}" stroke="#9aafc4" stroke-dasharray="4 4"/><text x="6" y="${y(v)+4}" class="axis">${v}</text>`).join('')}<path d="${confirmedPath('k')}" stroke="#c95448" fill="none" stroke-width="1.7"/><path d="${confirmedPath('d')}" stroke="#467cac" fill="none" stroke-width="1.7"/>${live?`<path d="${projectedPath('k')}" stroke="#c95448" fill="none" stroke-width="1.7" stroke-dasharray="6 4"/><path d="${projectedPath('d')}" stroke="#467cac" fill="none" stroke-width="1.7" stroke-dasharray="6 4"/>`:''}${bars.map((r,i)=>r.bottom_confirmed||r.top_confirmed?`<circle cx="${x(i)}" cy="${y(r.k)}" r="3" fill="${r.bottom_confirmed?'#16835f':'#d9414d'}"><title>${esc(r.date)} ${r.bottom_confirmed?'低位金叉':'高位死叉'}</title></circle>`:'').join('')}${liveMark}${bars.map((r,i)=>{const step=900/Math.max(1,bars.length-1),leftX=Math.max(40,x(i)-step/2),width=Math.min(900,step);return `<rect x="${leftX}" y="24" width="${width}" height="158" fill="transparent" style="cursor:crosshair" onmouseenter="indexHover(this,'${esc(r.date)}${r.intraday?' · 60分钟盘中预判':r.daily_provisional?' · 日线盘中预估':''} · ${price(r.close)} · K${Number(r.k).toFixed(2)} D${Number(r.d).toFixed(2)} J${Number(r.j).toFixed(2)}')"><title>${esc(r.date)}${r.intraday?' · 60分钟盘中预判':r.daily_provisional?' · 日线盘中预估':''} · ${price(r.close)}</title></rect>`}).join('')}${point(left,'左侧点','start',44)}${point(right,'右侧点','end',936)}<text x="40" y="204" class="axis">${esc(bars[0].date)}</text><text x="940" y="204" text-anchor="end" class="axis">${esc(bars[bars.length-1].date)}</text><text x="490" y="222" text-anchor="middle" class="axis index-hover">数据图表 · 点击放大 · 鼠标移动到图中查看对应日期与数值</text></svg></div>`;
}
function indexPanel(context,historical=false){
const title=historical?'最近一次推送时的指数环境':'指数环境';
if(!context||!Object.keys(context).length)return `<section class="panel index-panel"><h2>${title}</h2><div class="empty">${historical?'该次推送未保存指数记录。':'尚无指数记录，等待监控进程首次更新。'}</div></section>`;
const rows=Object.values(context.indexes||{}),n=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'--';
const quality=q=>({fresh:'已收盘数据',cached:'缓存（本次抓取失败）',stale:'数据日期滞后',unavailable:'不可用'}[q]||'未知');
return `<section class="panel index-panel"><div class="index-panel-head"><h2 style="margin:0">${title}</h2><span class="index-state">${esc(context.label)}</span></div><div class="index-note">${esc(context.advice||'')} · ${historical?'历史快照':'当前记录'} · ${quality(context.quality)}<br>盘中60分钟综合：${esc(context.intraday_regime?.label||'暂无数据')} · ${esc(context.intraday_regime?.advice||'收盘后以日线确认结果为准')}</div>
<div class="index-metrics">${[['bottom_area_score','底部区域强度'],['bottom_confirm_score','低位金叉权重'],['top_area_score','顶部区域强度'],['top_confirm_score','高位死叉权重']].map(([key,label])=>`<div class="index-metric"><b>${n(context[key])}</b><span>${label} / 100</span></div>`).join('')}</div>
<div style="overflow-x:auto"><table class="index-table"><thead><tr><th>指数 / 权重</th><th>日期 / 来源</th><th>收盘</th><th>K / D / J</th><th>MA20 / MA60</th><th>区域 / 趋势</th><th>最近左右点</th><th>交叉记录</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(r.name||r.code)}<div class="sub">${esc(r.code)} · ${n((context.weights?.[r.code]??r.weight??0)*100)}%</div></td><td>${esc(r.date||'--')}<div class="sub">${esc(r.source||'--')} · ${quality(r.quality)}</div></td><td>${n(r.close)}</td><td>${n(r.k)} / ${n(r.d)} / ${n(r.j)}</td><td>${n(r.ma20)} / ${n(r.ma60)}</td><td>${esc(r.label||'数据不可用')}<div class="sub">${r.below_trend?'收盘 < MA20 < MA60':r.above_trend?'收盘 > MA20 > MA60':'趋势未形成多空排列'} · 低位${r.oversold_days??0}日 / 高位${r.overbought_days??0}日</div><div class="sub">盘中60分钟：${esc(r.intraday?.label||'暂无数据')} · K${n(r.intraday?.k)} / D${n(r.intraday?.d)} · ${esc(r.intraday?.date||'--')} · ${r.intraday?.quality==='provisional'?'实时预判':r.intraday?.quality==='cached'?'缓存':'不可用'}${r.intraday?.fetched_at?' · 获取 '+esc(fmt(r.intraday.fetched_at)):''}</div></td><td>左侧点数：${r.previous_close==null?'--':Math.round(r.previous_close)}<br>右侧点数：${r.close==null?'--':Math.round(r.close)}<div class="sub">左 K/D：${n(r.previous_k)} / ${n(r.previous_d)}<br>右 K/D：${n(r.k)} / ${n(r.d)}</div></td><td>${r.golden_cross?'当日金叉':r.death_cross?'当日死叉':'当日无交叉'}<div class="sub">最近金叉 ${esc(r.last_golden_cross||'--')}<br>最近死叉 ${esc(r.last_death_cross||'--')}</div></td></tr>`).join('')}</tbody></table></div>
${historical?'':rows.map((r,i)=>`<details class="raw-score index-technical" ontoggle="renderTechnicalCharts(this)" ${i===0?'open':''}><summary>${esc(r.name)} · 多指标行情${technicalCard(r)}</summary><div class="raw-score-body"><h3>日线 K/D</h3><div class="sub">红线 K · 蓝线 D · 绿点=低位确认，橙红点=高位确认；末端虚线为日线盘中预估。RSI和威克夫分图使用已收盘日线。</div>${indexChart(r.history,r.daily_provisional?{...r.daily_provisional,daily_provisional:true}:null)||'<div class="empty">暂无日线KDJ历史</div>'}${technicalChartsSlot(r,180)}</div></details>`).join('')}
<details class="raw-score"><summary>判断公式与本次输入</summary><div class="raw-score-body"><div class="formula">${esc(context.method||'')}</div><div class="index-note">K、D同时低于20或高于80，连续2日进入观察；最近5个已收盘交易日进入过区域＋当日交叉形成确认。综合低位观察：至少2个指数连续超跌，且加权区域强度≥60；综合高位观察：至少2个指数连续超买；确认需至少2个指数近期进入过对应区域，交叉权重≥50%。高低区域并存优先标记分化。强度为规则数值，不是涨跌概率。</div><div class="formula">低位强度=max(0,(20−max(K,D))/20×100)；高位强度=max(0,(min(K,D)−80)/20×100)；综合强度=Σ指数权重×单指数强度。</div><div class="sub">${rows.map(r=>`${esc(r.name)}：RSV ${n(r.rsv)}，9日最低 ${n(r.llv)} / 最高 ${n(r.hhv)}，昨日K ${n(r.previous_k)} / D ${n(r.previous_d)}`).join('<br>')}</div></div></details>
<div class="index-note">数据截止：${esc(context.as_of||'不同步')} · 最近获取：${esc(fmt(context.observed_at))} · 日历：${esc(context.calendar||'--')}。日线只使用收盘数据（15:05后纳入当日）；盘中另用60分钟线每小时更新临时预判，标记为“盘中”，不会重写日线确认。指数环境不直接增加个股原始分；数据缺失、过期或不同步时暂停综合判断。</div></section>`;
}
function indexAdviceCell(a){
if(!a)return '<div class="sub">等待建议更新</div>';
const n=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'--',l=a.levels;
return `<strong>${esc(a.action)}</strong><div class="sub">${esc(a.period||'')} · ${esc(techQuality(a.quality))}<br>计算 ${esc(fmt(a.calculated_at))}<br>下次刷新 ${esc(fmt(a.next_refresh_at))}<br>日线依据 ${esc(a.daily_date||'--')} · ${esc(a.source||'--')}${a.price_source?`<br>当前预估源：${esc(a.price_source)}`:''}</div>${l?`<div class="sub">参考价 ${n(a.price)} · ${esc(fmt(a.price_at))}<br>买入观察支撑：${n(l.support)} 点<br>突破确认位：${n(l.confirmation)} 点<br>反弹卖出观察压力：${n(l.resistance)} 点${l.resistance<=a.price?'（已突破，不能机械卖出）':''}<br>失效参考：${n(l.invalidation)} 点</div>`:''}<details class="raw-score"><summary>依据与触发条件</summary><div class="raw-score-body sub">${(a.reasons||[]).map(esc).join('<br>')}<br>${esc(a.buy_condition||'')}<br>${esc(a.sell_condition||'')}<br>${esc(a.level_basis||'')}<br>${esc(a.rule||'')}</div></details>`;
}
let adviceRefreshBusy=false;
async function refreshIndexAdvice(){
if(location.pathname!=='/'||adviceRefreshBusy||!document.getElementById('index-summary'))return;
adviceRefreshBusy=true;
try{const context=await get('/api/market-context');if(!context?.indexes)throw Error('尚无指数快照');document.getElementById('index-summary').outerHTML=indexSummary(context)}
catch(e){const status=document.getElementById('advice-refresh-status');if(status)status.textContent=' · 本次刷新失败，以下为旧建议，请勿视为当前信号';document.querySelectorAll('#index-summary tbody tr').forEach(row=>{row.lastElementChild.innerHTML='<strong>刷新失败，暂停今日建议</strong><div class="sub">等待下次更新或手动刷新。</div>'})}
finally{adviceRefreshBusy=false}
}
setInterval(refreshIndexAdvice,30*60*1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshIndexAdvice()});
function indexSummary(context){
if(!context||!context.indexes)return '';
const n=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'--';
return `<section id="index-summary" class="panel index-panel"><div class="index-panel-head"><h2 style="margin:0">指数行情快照</h2><a class="refresh" href="/etf">查看 ETF 板块排序 →</a></div><div class="index-note">日线为最近收盘确认；盘中 K/D 为60分钟预判。今日建议每30分钟自动读取最新监控数据重算；点位为指数点数，盘中预判以收盘确认为准。若日线源尚未发布今日收盘，系统会用当日60分钟分时聚合显示“日线预估”。<span id="advice-refresh-status"></span></div><div style="overflow-x:auto"><table class="index-table"><thead><tr><th>指数</th><th>日线日期</th><th>日线 K / D / J</th><th>盘中日期</th><th>盘中 K / D / J</th><th>多指标总结 / RSI14</th><th>今日买卖建议 / 参考点位</th></tr></thead><tbody>${Object.values(context.indexes).map(r=>{const p=r.daily_provisional||{};return `<tr><td>${esc(r.name||r.code)}<div class="sub">${esc(r.code)}</div></td><td>${esc(r.date||'--')}${p.quality==='provisional'?`<div class="sub">预估 ${esc(p.date)} · ${esc(p.source||'分时聚合')}</div>`:''}</td><td>${n(r.k)} / ${n(r.d)} / ${n(r.j)}${p.quality==='provisional'?`<div class="sub">预估 K/D/J ${n(p.k)} / ${n(p.d)} / ${n(p.j)}</div>`:''}</td><td>${esc(r.intraday?.date||'--')}</td><td>${n(r.intraday?.k)} / ${n(r.intraday?.d)} / ${n(r.intraday?.j)}</td><td>${esc(r.technical?.headline||r.label||'不可用')}<div class="sub">RSI14 ${techNum(r.technical?.latest?.rsi14)} · ${esc(techQuality(r.technical?.quality))}</div></td><td style="min-width:290px;max-width:380px">${indexAdviceCell(r.today_advice)}</td></tr>`}).join('')}</tbody></table></div></section>`;
}
function etfSignal(row){const s=row.signal||'等待确认';return `<span class="etf-signal ${s==='已金叉'?'cross':s==='接近金叉'?'near':''}">${esc(s)}</span>`}
function openEtfChart(link){
const target=document.getElementById(link.hash.slice(1));
if(target){target.open=true;target.scrollIntoView({behavior:'smooth',block:'start'})}
}
function etfHistoryChart(history,intraday=false,quality='unavailable',provisional=null){
const bars=(history||[]).filter(r=>r.date&&['close','k','d','j'].every(key=>typeof r[key]==='number'&&Number.isFinite(r[key]))).slice(-360);
if(!bars.length)return '<div class="empty">暂无走势数据，等待下次行情更新。</div>';
const last=bars[bars.length-1],left=bars.length>1?bars[bars.length-2]:null;
const live=provisional&&provisional.quality==='provisional'&&!intraday&&provisional.date>last.date;
const point=(r,label)=>r?`<div class="sub"><strong>${label}</strong> ${esc(r.date.replace('T',' '))} · 价格 ${r.close.toFixed(3)} · K ${r.k.toFixed(2)} / D ${r.d.toFixed(2)} / J ${r.j.toFixed(2)}</div>`:'';
return `${point(live?last:left,'左侧点')}${point(live?provisional:last,live?'右侧点 · 日线盘中预估':'右侧点')}<div style="overflow-x:auto"><div style="min-width:640px">${indexChart(bars,live?{...provisional,daily_provisional:true,date:String(provisional.date||'').replace('T',' ')}:null,{etf:true})}</div></div>`;
}
function etfCharts(rows){
const quality=q=>({fresh:'已收盘数据',provisional:'盘中预判',stale:'数据日期滞后',cached:'缓存',unavailable:'不可用'}[q]||'不可用');
return `<section class="panel index-panel"><h2>ETF 多指标行情</h2><div class="index-note">卡片汇总趋势、KDJ、RSI与威克夫量价。点击名称展开独立图表，点击图表放大，悬停查看完整日期。日线最多360个交易日；KDJ末端虚线为盘中预估，RSI和威克夫仅使用收盘数据。超买不直接等于卖出，超卖不直接等于买入。</div>${rows.map((r,i)=>`<details id="etf-chart-${esc(r.code)}" class="raw-score etf-technical" ontoggle="renderTechnicalCharts(this)" ${i===0?'open':''}><summary>#${r.rank} ${esc(r.name)} · ${esc(r.code)} · ${esc(r.sector)}${technicalCard(r)}</summary><div class="raw-score-body"><h3>日线 K/D · ${quality(r.quality)}</h3><div class="sub">日线范围 ${esc(r.history?.[0]?.date||'--')} 至 ${esc(r.history?.[r.history.length-1]?.date||'--')} · 数据截止 ${esc(r.date||'--')} · ${esc(r.source||'--')}</div>${etfHistoryChart(r.history,false,r.quality,r.daily_provisional)}${technicalChartsSlot(r)}<h3>60分钟 K/D · ${quality(r.intraday?.quality)}</h3><div class="sub">数据截止 ${esc(r.intraday?.date||'--')} · 获取 ${esc(fmt(r.intraday?.fetched_at))} · ${esc(r.intraday?.source||'--')}。未结束的周期数值会变化，日期以行情时间为准。</div>${etfHistoryChart(r.intraday?.history,true,r.intraday?.quality)}</div></details>`).join('')}</section>`;
}
function etfTable(rows){
const n=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'--';
return `<div style="overflow-x:auto"><table class="etf-table"><thead><tr><th>排序</th><th>ETF / 板块</th><th>信号</th><th>日线 K / D / J</th><th>盘中60分钟 K / D / J</th><th>D−K</th><th>数据</th><th>多指标总结</th></tr></thead><tbody>${rows.map(r=>`<tr><td class="etf-rank">${r.rank}</td><td><div class="etf-name">${esc(r.name)}</div><div class="etf-muted">${esc(r.code)} · ${esc(r.sector)}</div><a href="#etf-chart-${esc(r.code)}" onclick="openEtfChart(this);return false">查看走势图 ↓</a></td><td>${etfSignal(r)}<div class="etf-muted">排序周期：${esc(r.rank_timeframe||'日线')}</div></td><td>${n(r.k)} / ${n(r.d)} / ${n(r.j)}<div class="etf-muted">${esc(r.date||'--')}</div></td><td>${n(r.intraday?.k)} / ${n(r.intraday?.d)} / ${n(r.intraday?.j)}<div class="etf-muted">${esc(r.intraday?.date||'--')}</div></td><td>${r.cross_gap==null?'--':n(r.cross_gap)}</td><td>${r.quality==='fresh'?'已收盘':r.quality==='stale'?'日期滞后':'不可用'}<div class="etf-muted">${esc(r.source||'--')}</div></td><td class="etf-muted">${esc(r.technical?.headline||'等待日线更新')}<br>RSI14 ${techNum(r.technical?.latest?.rsi14)}<br>${esc(r.technical?.latest?.event_label||'量价数据不足')}</td></tr>`).join('')}</tbody></table></div>`;
}
async function etfPage(){
const data=await get('/api/etf-regime');
document.getElementById('app').innerHTML=`<div class="topbar"><div class="brand"><div class="brand-mark">↗</div><div><div class="brand-kicker">A-SHARE SIGNAL DESK</div><div class="brand-title">ETF 板块多指标雷达</div></div></div><div class="top-actions"><span class="live"><i class="live-dot"></i>盘中监控</span><button class="refresh" onclick="etfPage()">↻ 刷新数据</button></div></div><a class="back" href="/">← 返回推送首页</a><div class="detail-head"><div><div class="detail-title">主要 ETF 板块行情</div><div class="sub">按照低位金叉接近程度排序，优先展示盘中 60 分钟 KDJ；数据获取：${esc(fmt(data.as_of))}</div></div></div><section class="panel index-panel"><div class="etf-toolbar"><h2 style="margin:0">金叉观察排序</h2><span class="count">${data.etfs.length} 个 ETF</span></div><div class="index-note">${esc(data.method)} 日线日期：${esc(data.expected_date)}。D−K 越接近 0，代表越接近上穿；已金叉会单独标记。排序仅用于观察优先级，不等于买入建议。</div>${etfTable(data.etfs)}</section>${etfCharts(data.etfs)}<section class="panel index-panel"><h2>使用说明</h2><div class="index-note">优先核对盘中 K 上穿 D 是否持续、指数是否止跌、价格是否重新站上关键均线。超跌但仍在收盘 < MA20 < MA60 的 ETF，先观察反弹确认；接口失败或日期滞后的项目不会排在前面。ETF 指标与主页面指数环境独立计算；多指标总结解释趋势、动量和量价分歧，排序仍沿用原KDJ观察规则。</div></section>`;
}
function statusSection(items,label,english){return `<section class="status-section"><div class="section-head"><h2>${label} <span class="count">/ ${english}</span></h2><span class="count">${items.length} 只</span></div><div class="grid">${items.length?items.map(card).join(''):`<div class="empty">暂无${label}记录</div>`}</div></section>`}
async function home(){
const [data,context,phase]=await Promise.all([get('/api/stocks'),get('/api/market-context').catch(()=>null),get('/api/market-phase').catch(()=>null)]);
const qualified=data.stocks.filter(x=>x.category==='qualified'),review=data.stocks.filter(x=>x.category==='manual_review');
const boards=['主板','创业板','科创板'];
const boardHtml=boards.map(board=>{const stocks=data.stocks.filter(x=>boardOf(x)===board);return `<section class="board-section"><h2 class="board-title">${board}<span class="board-count">${stocks.length} 只</span></h2>${statusSection(stocks.filter(x=>x.category==='qualified'),'符合推送要求','QUALIFIED')}${statusSection(stocks.filter(x=>x.category==='manual_review'),'人工复核','MANUAL REVIEW')}</section>`}).join('');
document.getElementById('app').innerHTML=`<div class="topbar"><div class="brand"><div class="brand-mark">↗</div><div><div class="brand-kicker">A-SHARE SIGNAL DESK</div><div class="brand-title">推送监控终端</div></div></div><div class="top-actions"><span class="live"><i class="live-dot"></i>监控服务在线</span><a class="refresh" href="/etf-t0">513310 T+0 看板 →</a><a class="refresh" href="/etf">ETF 多指标雷达 →</a><button class="refresh" onclick="home()">↻ 刷新数据</button></div></div>${marketPhaseBanner(phase)}<div class="sub" style="margin-top:14px">成功推送信号的跟踪面板 · 按股票板块分组，点击卡片查看首次推送后的日K走势</div><div class="summary"><div class="metric"><b>${data.stocks.length}</b><span>已推送股票</span></div><div class="metric"><b style="color:#167052">${qualified.length}</b><span>符合推送要求</span></div><div class="metric"><b style="color:#9a6517">${review.length}</b><span>人工复核</span></div></div>${indexSummary(context)}${indexPanel(context)}${boardHtml}`;
}
function chart(rows){if(!rows.length)return '<div class="empty">没有获取到日K数据</div>';const w=1000,h=420,p={l:48,r:20,t:18,b:34};const hi=Math.max(...rows.map(x=>+x.high)),lo=Math.min(...rows.map(x=>+x.low)),range=hi-lo||1;const x=i=>p.l+i*(w-p.l-p.r)/Math.max(1,rows.length-1),y=v=>p.t+(hi-v)/range*(h-p.t-p.b);let svg=`<svg class="chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">`;for(let i=0;i<5;i++){let v=lo+(range*i/4);let yy=y(v);svg+=`<line class="gridline" x1="${p.l}" x2="${w-p.r}" y1="${yy}" y2="${yy}"/><text class="axis" x="2" y="${yy+4}">${v.toFixed(2)}</text>`}const bw=Math.max(2,Math.min(12,(w-p.l-p.r)/rows.length*.62));rows.forEach((r,i)=>{const xx=x(i),up=+r.close>=+r.open,top=y(Math.max(+r.open,+r.close)),bot=y(Math.min(+r.open,+r.close));svg+=`<line class="${up?'up':'down'}" x1="${xx}" x2="${xx}" y1="${y(+r.high)}" y2="${y(+r.low)}"/><rect class="${up?'up':'down'}" x="${xx-bw/2}" y="${top}" width="${bw}" height="${Math.max(1,bot-top)}"/>`;if(i%Math.max(1,Math.floor(rows.length/6))===0)svg+=`<text class="axis" text-anchor="middle" x="${xx}" y="${h-8}">${esc(r.date)}</text>`});return `<div class="zoomable-chart" onclick="openChartModal(this,'日K走势')">${svg}</div>`}
async function detail(code){const d=await get('/api/stocks/'+encodeURIComponent(code));const s=d.stock;document.getElementById('app').innerHTML=`<div class="topbar"><div class="brand"><div class="brand-mark">↗</div><div><div class="brand-kicker">A-SHARE SIGNAL DESK</div><div class="brand-title">推送监控终端</div></div></div><div class="top-actions"><span class="live"><i class="live-dot"></i>历史信号详情</span></div></div><a class="back" href="/">← 返回推送列表</a><div class="detail-head"><div><div class="detail-title">${esc(s.name)} <span class="code">${esc(s.code)}</span></div><div class="sub">首次成功推送：${fmt(s.first_pushed_at)} · 走势从首次推送日开始</div></div><span class="badge ${s.category==='qualified'?'ok':'review'}">${s.category==='qualified'?'符合推送要求':'人工复核'}</span></div><div class="summary" style="margin-top:20px"><div class="metric"><b>${s.push_count}</b><span>推送次数</span></div><div class="metric"><b>${fmt(s.last_pushed_at)}</b><span>最后推送时间</span></div><div class="metric"><b>${d.rows.length}</b><span>日K数据条数</span></div></div><section class="panel chart-wrap"><h2>首次推送后的日K走势 <span class="count">/ DAILY K-LINE</span></h2><div class="chart-meta"><span>数据源：${esc(d.source||'腾讯')}</span><span>区间：${esc(d.from_date)} 至 ${esc(d.to_date)}</span></div>${chart(d.rows)}</section>${indexPanel(d.scoring?.index_regime, true)}${scoringPanel(d.scoring)}<div class="detail-grid"><section class="panel info"><h2>最近一次推送</h2><dl><dt>状态</dt><dd>${s.category==='qualified'?'符合推送要求':'人工复核'}</dd><dt>推送渠道</dt><dd>${s.channels.join('、')}</dd><dt>最近决策</dt><dd>${esc(s.latest.decision_action||'--')}</dd><dt>决策模型</dt><dd>${esc(s.latest.decision_provider||'--')}</dd><dt>最近理由</dt><dd class="reason">${esc((s.latest.recommendation?.reasons||[]).join('；')||s.latest.decision_raw?.api_rationale||'暂无')}</dd></dl></section><section class="panel info"><h2>推送历史</h2>${s.events.map(e=>`<div class="sub" style="padding:7px 0;border-bottom:1px solid #e8eef5">${fmt(e.sent_at)} · ${esc(e.channel)} · ${esc(e.decision_action||'')}</div>`).join('')}</section></div>`}
const path=location.pathname;path==='/market-phase'?marketPhasePage().catch(showPhaseError):path==='/etf-t0'?etfT0Page().catch(e=>document.getElementById('app').innerHTML='<div class="empty">加载失败：'+esc(e.message)+'</div>'):path==='/etf'?etfPage().catch(e=>document.getElementById('app').innerHTML='<div class="empty">加载失败：'+esc(e.message)+'</div>'):path.startsWith('/stock/')?detail(decodeURIComponent(path.slice(7))).catch(e=>document.getElementById('app').innerHTML='<div class="empty">加载失败：'+esc(e.message)+'</div>'):home().catch(e=>document.getElementById('app').innerHTML='<div class="empty">加载失败：'+esc(e.message)+'</div>');
</script></body></html>'''

INDEX_HTML = INDEX_HTML.replace("</style>", MARKET_PHASE_CSS + TECHNICAL_CSS + ETF_T0_CSS + "\n</style>").replace(
    "const path=location.pathname;", MARKET_PHASE_JS + TECHNICAL_JS + ETF_T0_JS + "\nconst path=location.pathname;"
)


class DashboardService:
    def __init__(self, db_path: str | Path = "data/monitor.db") -> None:
        self.repository = DashboardRepository(db_path)
        self.kline = TencentDailyKlineProvider(count=240)
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()
        self.quotes = TencentProvider(timeout=3)
        self._quote_cache: dict = {}
        self._quote_checked_at = 0.0
        self._quote_lock = threading.Lock()
        self.etfs = ETFRegimeService(cache_path="data/etf_regime_cache.json")
        self.etf_t0_db = Path("data/etf_t0/factors.db")
        self._t0_bars: tuple[float, list] = (0.0, [])
        self._t0_lock = threading.Lock()

    def _etf_t0_daily_bars(self) -> list:
        """513310 daily closes for the premium history, cached for 30 minutes.

        Fetch failures keep the previous bars so the page still renders.
        """
        import time

        with self._t0_lock:
            fetched_at, bars = self._t0_bars
            if time.monotonic() - fetched_at < 1800 and bars:
                return bars
            try:
                bars, _source = self.etfs.provider.daily_with_source("513310")
                bars = [{"date": str(b["date"])[:10], "close": b["close"]} for b in bars[-90:]]
            except Exception:
                bars = bars or []
            self._t0_bars = (time.monotonic(), bars)
            return bars

    def etf_t0(self) -> dict:
        return build_etf_t0_report(self.etf_t0_db, self._etf_t0_daily_bars())

    def etf_regime(self) -> dict:
        return self.etfs.fetch()

    def market_phase(self) -> dict:
        from app.config import Settings
        from datetime import date

        settings = Settings()
        schedule = AShareMarketSchedule({
            date.fromisoformat(day.strip()) for day in settings.trading_holidays.split(",") if day.strip()
        })
        expected = completed_session(datetime.now(timezone.utc), schedule).isoformat()
        # Read existing snapshots only: this endpoint never fans out into
        # stock/ETF network requests or notification code on page navigation.
        context = self.repository.latest_market_context() or {}
        try:
            breadth = json.loads(Path(settings.universe_cache_path).with_suffix(".breadth.json").read_text(encoding="utf-8"))
            if not isinstance(breadth, dict):
                breadth = {}
        except (OSError, ValueError):
            breadth = {}
        breadth = add_trin_guidance(breadth, context, expected)
        return build_market_phase(
            context, self.etfs._read_disk_cache(), breadth, expected, schedule,
            {sector for _, _, sector in ETF_UNIVERSE if sector not in EXCLUDED_SECTORS},
        )

    def market_context(self) -> dict:
        from app.config import Settings

        context = self.repository.latest_market_context()
        if not context:
            return {}
        from datetime import date
        schedule = AShareMarketSchedule({
            date.fromisoformat(day.strip()) for day in Settings().trading_holidays.split(",") if day.strip()
        })
        current_local_date = schedule.localize(datetime.now(timezone.utc)).date().isoformat()
        expected = completed_session(datetime.now(timezone.utc), schedule).isoformat()
        # A stopped monitor must not leave yesterday's signal looking current.
        try:
            breadth = json.loads(Path(Settings().universe_cache_path).with_suffix(".breadth.json").read_text(encoding="utf-8"))
            if not isinstance(breadth, dict):
                breadth = {}
        except (OSError, ValueError, TypeError):
            breadth = {}
        for row in context.get("indexes", {}).values():
            if row.get("quality") == "fresh" and row.get("date") != expected:
                row["quality"] = "stale"
            attach_technical(row, expected=expected)
            row["today_advice"] = index_advice(row, breadth, datetime.now(timezone.utc), schedule)
            intraday = row.get("intraday") or {}
            fetched_at = intraday.get("fetched_at")
            if intraday.get("quality") == "provisional" and fetched_at:
                try:
                    if datetime.fromisoformat(fetched_at).astimezone(timezone.utc).astimezone(schedule.timezone).date().isoformat() != current_local_date:
                        intraday["quality"] = "cached"
                except (TypeError, ValueError):
                    intraday["quality"] = "cached"
        updated = combine_index_regime(context.get("indexes", {}),
                                       IndexRegimeConfig(**context.get("parameters", {})), context.get("weights"))
        return {**context, **updated, "expected_date": expected}

    def stocks(self) -> dict:
        stocks = self.repository.stocks()
        self._attach_returns(stocks)
        # Do not expose full event payloads on the list endpoint.
        return {"stocks": [
            {key: value for key, value in stock.items() if key not in {"events", "latest"}}
            for stock in stocks
        ]}

    def _attach_returns(self, stocks: list[dict]) -> None:
        if not stocks:
            return
        with self._quote_lock:
            now = datetime.now(timezone.utc).timestamp()
            if now - self._quote_checked_at >= 60:
                try:
                    self._quote_cache = {q.code: q for q in self.quotes.fetch([s["code"] for s in stocks])}
                except Exception:
                    self._quote_cache = {}
                self._quote_checked_at = now
            quotes = dict(self._quote_cache)
        for stock in stocks:
            quote = quotes.get(stock["code"])
            recorded_at = self._price_time(stock["latest_price_at"])
            if (quote is not None and not quote.stale and self.repository.price(quote.price) is not None
                    and (recorded_at is None or quote.timestamp.timestamp() >= recorded_at)):
                stock["latest_price"] = quote.price
                stock["latest_price_at"] = quote.timestamp.isoformat()
                stock["latest_price_source"] = "tencent"
            first, last = stock["first_push_price"], stock["latest_price"]
            baseline_at = self._price_time(stock["first_push_price_at"])
            latest_at = self._price_time(stock["latest_price_at"])
            valid_time = latest_at is not None and (baseline_at is None or latest_at >= baseline_at)
            stock["return_since_first_push_pct"] = round((last / first - 1) * 100, 2) if first and last and valid_time else None

    @staticmethod
    def _price_time(value: str | None) -> float | None:
        try:
            return datetime.fromisoformat(value).timestamp() if value else None
        except (TypeError, ValueError):
            return None

    def stock(self, code: str) -> dict:
        stock = self.repository.stock(code)
        if not stock:
            raise KeyError(code)
        now = datetime.now(timezone.utc).timestamp()
        with self._lock:
            cached = self._cache.get(stock["code"])
            if cached and now - cached[0] < 300:
                rows_data = cached[1]
            else:
                first_date = str(stock["first_pushed_at"])[:10]
                try:
                    rows, source = self.kline.fetch_history(stock["code"])
                except Exception:
                    # The list remains useful when Tencent is temporarily
                    # unreachable; the detail page can explain that the chart
                    # data is currently unavailable instead of failing whole
                    # page navigation.
                    rows, source = [], "unavailable"
                filtered = [row for row in rows if str(row.get("date", "")) >= first_date]
                rows_data = {
                    "rows": filtered or rows,
                    "source": source,
                    "from_date": first_date,
                    "to_date": str(rows[-1].get("date")) if rows else "",
                }
                self._cache[stock["code"]] = (now, rows_data)
        return {"stock": stock, "scoring": scoring_details(stock), **rows_data}


class Handler(BaseHTTPRequestHandler):
    service: DashboardService

    def _send(self, body: str | bytes, content_type: str = "text/html; charset=utf-8", status: int = 200) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/" or path.startswith("/stock/"):
                self._send(INDEX_HTML)
            elif path in {"/etf", "/market-phase", "/etf-t0"}:
                self._send(INDEX_HTML)
            elif path == "/api/etf-t0":
                self._send(json.dumps(self.service.etf_t0(), ensure_ascii=False), "application/json; charset=utf-8")
            elif path == "/api/stocks":
                self._send(json.dumps(self.service.stocks(), ensure_ascii=False), "application/json; charset=utf-8")
            elif path == "/api/market-context":
                self._send(json.dumps(self.service.market_context(), ensure_ascii=False), "application/json; charset=utf-8")
            elif path == "/api/market-phase":
                self._send(json.dumps(self.service.market_phase(), ensure_ascii=False, allow_nan=False), "application/json; charset=utf-8")
            elif path == "/api/etf-regime":
                self._send(json.dumps(self.service.etf_regime(), ensure_ascii=False), "application/json; charset=utf-8")
            elif path.startswith("/api/stocks/"):
                code = unquote(path.rsplit("/", 1)[-1])
                payload = self.service.stock(code)
                self._send(json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")
            else:
                self._send("Not Found", status=404)
        except KeyError:
            self._send(json.dumps({"error": "stock not found"}), "application/json; charset=utf-8", 404)
        except Exception as exc:
            self._send(json.dumps({"error": str(exc)}, ensure_ascii=False), "application/json; charset=utf-8", 500)

    def log_message(self, format: str, *args: object) -> None:
        return


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: str | Path = "data/monitor.db",
) -> ThreadingHTTPServer:
    service = DashboardService(db_path)
    handler = type("DashboardHandler", (Handler,), {"service": service})
    server = ThreadingHTTPServer((host, int(port)), handler)
    server.daemon_threads = True
    return server


def start_dashboard(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: str | Path = "data/monitor.db",
) -> tuple[ThreadingHTTPServer, threading.Thread]:
    """Start the dashboard in a daemon thread and return it for shutdown."""
    server = create_server(host, port, db_path)
    thread = threading.Thread(
        target=server.serve_forever,
        name="a-share-dashboard",
        daemon=True,
    )
    thread.start()
    print(f"dashboard: http://{host}:{port}")
    return server, thread


def serve(host: str = "127.0.0.1", port: int = 8765, db_path: str | Path = "data/monitor.db") -> None:
    server = create_server(host, port, db_path)
    print(f"dashboard: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("dashboard stopped")
    finally:
        server.server_close()
