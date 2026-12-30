"""Self-contained Triplus Studio document for browsers and native web views."""
import json


def render_app_html(*, session_token: str) -> str:
    token = json.dumps(session_token).replace("<", "\\u003c")
    return _HTML.replace("SESSION_TOKEN", token)


_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Triplus Studio</title>
<style>
:root{
  color-scheme:light;
  --bg:#f4f6f9;--panel:#ffffff;--side:#eceff4;--ink:#162332;--muted:#5e6f82;
  --line:#dde4ec;--accent:#2e4f7a;--soft:#e6eef8;--ok:#1e7459;--warn:#b8782e;--danger:#b84747;
}
@media(prefers-color-scheme:dark){
  :root{
    color-scheme:dark;
    --bg:#12161c;--side:#171c24;--panel:#1d242e;--ink:#e8eef6;--muted:#9aa9bc;
    --line:#2d3746;--accent:#527ab0;--soft:#243040;--ok:#5ab893;--warn:#d19e61;--danger:#cc6b6b;
  }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:13.5px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
h1,h2,h3,p{margin:0}h1{font-size:23px;font-weight:680;letter-spacing:-.5px}h2{font-size:15px;font-weight:640}h3{font-size:13.5px;font-weight:620}
small,.sub,label{color:var(--muted);font-size:12px}
button,select,input,textarea{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:7px 11px;min-width:0}
button,select{cursor:pointer}
button{font-size:12.5px;font-weight:560;transition:background .14s,border-color .14s,color .14s,opacity .14s}
button:hover:not(:disabled){border-color:var(--accent);color:var(--accent)}
button:disabled{opacity:.42;cursor:not-allowed}
:focus-visible{outline:2.5px solid #527ab070;outline-offset:1px}
button.primary{background:var(--accent);color:#fff;border-color:transparent}
button.primary:hover:not(:disabled){color:#fff;filter:brightness(1.1)}
button.danger-btn{color:var(--danger)}
button.danger-btn:hover:not(:disabled){border-color:var(--danger);color:var(--danger);background:#cc6b6b14}
input,select,textarea{font-size:13px;width:100%;display:block}
input[type=checkbox]{width:auto;accent-color:var(--accent)}
textarea{resize:vertical;min-height:72px;line-height:1.65}
label{display:grid;gap:5px;align-content:start}
label.check{display:inline-flex;align-items:center;gap:6px;cursor:pointer;user-select:none}
aside{position:fixed;inset:0 auto 0 0;width:208px;background:var(--side);padding:22px 14px 18px;display:flex;flex-direction:column;gap:22px;border-right:1px solid var(--line);user-select:none;-webkit-user-select:none}
.brand{display:flex;align-items:center;gap:10px;padding:2px 8px;font-size:17px;letter-spacing:-.3px;font-weight:700}
.brand small{display:block;font-size:9.5px;letter-spacing:2.2px;font-weight:600;margin-top:1px}
.logo{background:var(--panel);border:1px solid var(--line);border-radius:11px;width:36px;height:36px;padding:2px;flex-shrink:0}
nav{display:grid;gap:4px}
nav button{display:flex;gap:11px;align-items:center;padding:10px 12px;font-size:13.5px;color:var(--muted);text-align:left;border:0;background:transparent;border-radius:9px}
nav button:hover:not(:disabled){color:var(--ink);background:#527ab012}
nav button.active{background:var(--panel);color:var(--accent);font-weight:620;box-shadow:0 1px 3px rgba(0,0,0,.07)}
nav svg{width:17px;height:17px;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;flex-shrink:0}
.foot{margin-top:auto;padding:10px 10px 2px;border-top:1px solid var(--line);font-size:12px}
.dot{display:inline-block;border-radius:50%;width:8px;height:8px;background:var(--ok);margin-right:6px;vertical-align:middle}
main{margin-left:208px;padding:26px clamp(18px,3vw,44px) 42px;max-width:1360px}
header,.row,.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header,.bar{justify-content:space-between}
header{margin-bottom:20px}header .sub{margin-top:2px}
section,.stack{display:grid;gap:14px}[hidden]{display:none!important}
.panel{background:var(--panel);border-radius:14px;border:1px solid var(--line);padding:18px 20px;box-shadow:0 2px 8px rgba(0,0,0,.03);min-width:0}
.grid,.three,.metrics,.hero,.bench{display:grid;gap:12px;grid-template-columns:repeat(2,minmax(0,1fr))}
.three{grid-template-columns:repeat(3,minmax(0,1fr))}
.metrics{grid-template-columns:repeat(4,minmax(0,1fr))}
.metric strong{display:block;font-size:22px;letter-spacing:-.5px;font-weight:660;margin-top:4px;color:var(--ink)}
.metric span{display:block;font-size:11.5px;color:var(--muted);margin-top:2px}
.hero{grid-template-columns:230px minmax(280px,1fr);align-items:center;gap:28px;padding:4px 0}
#rings{width:220px;height:220px;display:block;margin:auto}
#rings circle{transition:stroke-dashoffset .4s ease,stroke .25s ease}
.legend{display:grid;gap:0}
.legend>div{padding:12px 0;border-bottom:1px solid var(--line)}
.legend>div:last-child{border:0}
.legend strong{font-size:19px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.pill{background:var(--bg);color:var(--muted);border:1px solid var(--line);border-radius:6px;font-size:11px;font-weight:540;padding:2px 7px;display:inline-flex;align-items:center;white-space:nowrap}
.pill.good{background:#1e745918;color:var(--ok);border-color:#1e745935}
.pill.warn{background:#b8782e18;color:var(--warn);border-color:#b8782e35}
.pill.bad{background:#b8474718;color:var(--danger);border-color:#b8474735}
.segment{background:var(--bg);border:1px solid var(--line);padding:2px;display:inline-flex;gap:2px;border-radius:9px}
.segment button{border:0;padding:4px 12px;background:transparent;color:var(--muted);white-space:nowrap;border-radius:7px;font-size:12px}
.segment button.active{color:var(--ink);background:var(--panel);box-shadow:0 1px 3px rgba(0,0,0,.1)}
#themes{border-top:1px solid var(--line);padding-top:13px;gap:6px}
#themes button{display:inline-flex;align-items:center;gap:6px;padding:5px 10px;font-size:12px;border-color:transparent;background:transparent}
#themes button.active{border-color:var(--accent);background:var(--soft);color:var(--ink)}
.swatch{width:14px;height:14px;border-radius:50%;flex-shrink:0}
.advisory{background:var(--soft);border-radius:10px;padding:10px 13px;font-size:12.5px;color:var(--ink);display:grid;gap:4px}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;text-align:left;font-size:12.5px;white-space:nowrap}
th{font-size:11.5px;font-weight:580;color:var(--muted)}
th,td{padding:9px 8px;border-bottom:1px solid var(--line)}
tr:last-child td{border:0}.num{text-align:right;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.empty{padding:26px;text-align:center;color:var(--muted)}
.filters input[type=search]{flex:1;min-width:180px}
.filters select{width:auto}
#library{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(285px,100%),1fr));gap:11px}
.model{display:flex;flex-direction:column;align-items:start;gap:8px;overflow-wrap:anywhere;padding:15px 16px}
.model button{margin-top:auto;width:100%;text-align:center}
.model .row{gap:5px}
.model h3{max-width:100%;font-size:14px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.bench{grid-template-columns:minmax(340px,1fr) minmax(300px,1.08fr);align-items:start}
#output{white-space:pre-wrap;overflow-wrap:anywhere;max-height:68vh;overflow:auto;min-height:260px;margin:0;font:13px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:13px 15px}
#output.code,code{font:12px/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
#notice{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);border-radius:10px;box-shadow:0 6px 20px rgba(0,0,0,.22);background:var(--ink);color:var(--panel);padding:10px 18px;font-size:13px;max-width:85vw;overflow-wrap:anywhere;z-index:10}
#notice.error{background:var(--danger);color:#fff}
@media(max-width:1020px){aside{width:174px;padding:18px 10px}main{margin-left:174px;padding:22px 18px}.bench{grid-template-columns:1fr}.metrics{grid-template-columns:repeat(2,1fr)}.hero{grid-template-columns:190px 1fr;gap:18px}#rings{width:184px;height:184px}}
@media(max-width:760px){aside{position:static;width:auto;flex-direction:row;align-items:center;padding:10px 12px;gap:10px;border-right:0;border-bottom:1px solid var(--line)}.foot,nav svg,.brand small{display:none}nav{display:flex;flex-wrap:wrap}nav button{padding:6px 10px;font-size:12.5px}main{margin:0;padding:16px}.grid,.hero{grid-template-columns:1fr}}
</style></head>
<body>
<aside>
<div class="brand"><svg class="logo" id="brandLogo" viewBox="0 0 40 40" fill="none" stroke-width="3.2" stroke-linecap="round">
<circle cx="20" cy="20" r="13.5" stroke="#527AB0" stroke-dasharray="66 24" transform="rotate(-90 20 20)"/>
<circle cx="20" cy="20" r="9" stroke="#7A9EC7" stroke-dasharray="40 20" transform="rotate(-90 20 20)"/>
<circle cx="20" cy="20" r="4.5" stroke="#ADC7E0" stroke-dasharray="18 14" transform="rotate(-90 20 20)"/></svg>
<div>Triplus<small>STUDIO</small></div></div>
<nav>
<button class="active"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4.5"/></svg>总览看板</button>
<button><svg viewBox="0 0 24 24"><path d="M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v4"/></svg>连接与 API</button>
<button><svg viewBox="0 0 24 24"><path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/></svg>全量模型库</button>
<button><svg viewBox="0 0 24 24"><rect x="2" y="4" width="20" height="16" rx="3"/><path d="m6 9 3 3-3 3m6 0h5"/></svg>任务工作台</button>
</nav>
<div class="foot"><span class="dot"></span>本地受控会话<br><small>127.0.0.1 · 零外部依赖</small></div>
</aside>
<main>
<header><div><h1 id="title">总览看板</h1><div class="sub" id="updated">正在读取本机数据…</div></div>
<div class="row"><button id="reload">刷新数据</button><button id="new" class="primary">＋ 新建任务</button></div></header>

<section>
<div class="panel stack">
<div class="bar"><h2>三族实时额度与 API 预算</h2><div class="segment" id="window"><button class="active">5h 窗口</button><button>7 天周限</button></div></div>
<div class="hero"><svg id="rings" viewBox="0 0 240 240" role="img" aria-label="Gemini、Claude、Codex 剩余额度"></svg><div class="legend" id="legend"></div></div>
<div id="advisories" class="advisory" hidden></div>
<div class="bar"><div class="row" id="themes"></div><small id="scope"></small></div></div>
<div class="metrics" id="metrics"></div>
<div class="panel stack" id="insightsBox" hidden><h2>效率与分流建议</h2><div id="insights" class="stack" style="gap:6px;font-size:13px"></div></div>
<div class="panel stack"><div class="bar"><h2>最近运行记录</h2><small>最近 30 条（自动脱敏）</small></div><div class="scroll" id="recent"></div></div>
</section>

<section hidden>
<div class="panel stack"><div class="bar"><div><h2>路由后端偏好</h2><small>Auto 优先使用已登录的本机 CLI；当 CLI 未安装、未登录或额度耗尽时自动回退至已配置密钥的直连 API。</small></div>
<div id="prefer" class="segment"><button>Auto 自动混合</button><button>仅 CLI 订阅</button><button>仅 API 直连</button></div></div></div>
<div class="grid" id="cli"></div>
<div class="bar"><h2>API 密钥与滚动 Token 预算</h2><small id="storage"></small></div>
<div class="grid" id="providers"></div>
</section>

<section hidden>
<div class="panel stack"><div class="row filters"><input type="search" id="search" placeholder="搜索模型 ID、显示名称或提供商…">
<select id="family"><option value="">全部系列</option><option value="gemini">Gemini 系列</option><option value="claude">Claude 系列</option><option value="codex">Codex / OpenAI 系列</option></select>
<select id="source"><option value="">全部来源</option><option value="agy">Antigravity (agy)</option><option value="codex">Codex CLI</option><option value="api">直连 API</option></select>
<button class="primary" id="refresh">刷新实时目录</button></div>
<div class="bar"><div class="row" style="gap:16px">
<label class="check"><input type="checkbox" id="liveOnly">仅显示本机已发现模型</label>
<label class="check"><input type="checkbox" id="hiddenModels" checked>包含隐藏模型 (gpt-reserve / codex-auto-review)</label>
</div><small id="count"></small></div>
<small id="discovery"></small></div>
<div id="library"></div>
</section>

<section hidden>
<div class="bench">
<form class="panel stack" id="task">
<label>任务模式<select id="kind"><option value="route">智能路由评估 (Route)</option><option value="claude">Claude 只读审核门禁</option><option value="gemini">Gemini 写作与无损锁块</option><option value="codex">Codex 沙箱执行 / 问答</option></select></label>
<div class="grid"><label>任务类型<select id="type"><option value="general">通用 (general)</option><option value="code">工程编码 (code)</option><option value="writing">报告写作 (writing)</option><option value="vision">视觉多模态 (vision)</option><option value="review">代码审阅 (review)</option></select></label>
<label id="tierBox">任务等级<select id="tier"><option>T1</option><option selected>T2</option><option>T3</option></select></label>
<label id="uncertaintyBox">不确定性<select id="uncertainty"><option value="">按等级默认</option><option value="low">低 (规范已锁定)</option><option value="medium">中 (常规评审/实现)</option><option value="high">高 (架构/高风险红线)</option></select></label>
<label id="backendBox" hidden>执行后端<select id="backend"><option value="auto">Auto (自动优先 CLI)</option><option value="cli">CLI (agy / codex)</option><option value="api">API (直连 HTTPS)</option><option value="gemini-cli">独立 Gemini CLI</option></select></label></div>
<div class="stack" id="options" hidden>
<div class="grid"><label>目录模型选择<select id="model"></select></label>
<label>自定义模型 ID（可选覆盖）<input id="customModel" placeholder="例如 gemini-2.5-flash / deepseek-chat"></label></div>
<div class="grid"><label>思考强度<select id="effort"></select></label>
<label id="providerBox" hidden>API 通道<select id="apiProvider"><option value="">自动匹配</option><option value="gemini">Gemini API</option><option value="anthropic">Anthropic API</option><option value="openai">OpenAI API</option><option value="custom_openai">自定义兼容接口</option></select></label>
<label id="stageBox">审核阶段<select id="stage"><option value="kickoff">开局方向与基调 (kickoff)</option><option value="drift">中途偏航复核 (drift)</option><option value="final">交付终审 (final)</option></select></label>
<label id="sandboxBox">沙箱权限<select id="sandbox"><option value="workspace-write" selected>workspace-write (推荐)</option><option value="read-only">read-only (只读分析)</option></select></label>
<label class="check" id="lockBox" style="padding-top:22px"><input type="checkbox" id="lock" checked>锁定 Markdown 代码块与表格</label></div>
<label>任务简报与要求<textarea rows="5" id="prompt" placeholder="输入清晰的任务目标、约束红线与验收条件…"></textarea></label>
<div class="grid"><label>工作目录 (--workdir)<input id="workdir" placeholder="留空默认当前目录"></label>
<label id="imageBox">附加图片 (--image，每行一个路径)<input id="images" placeholder="可选：截图路径，配合 6.1-terra 或 API"></label></div>
<label>紧凑上下文文件 (--files，每行 path 或 path:start-end)<textarea rows="2" id="files" placeholder="例如 src/triplus/routing.py:1-90"></textarea></label>
<label class="check"><input type="checkbox" id="diff">自动附带当前工作目录 Git diff</label>
<small id="policy"></small></div>
<div class="bar"><button class="primary" id="run">执行任务</button><span id="timer" role="status" style="font-family:ui-monospace,monospace;font-size:12.5px"></span></div>
</form>
<div class="panel stack"><div class="bar"><h2>执行输出</h2><div class="segment" id="tabs"><button class="active">结构化视图</button><button>原始 JSON</button></div></div>
<pre id="output">选择左侧模式后点击「执行任务」，结果将实时显示在这里。</pre><button hidden id="resume">沿用当前会话 ID 续跑 (Resume)</button></div>
</div>
</section></main>
<div id="notice" role="status" hidden></div>
<script>
'use strict';
const token=SESSION_TOKEN, $=id=>document.getElementById(id), all=q=>[...document.querySelectorAll(q)];
const esc=v=>String(v??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const fmt=n=>n==null?'—':Number(n).toLocaleString('zh-CN');
const pct=n=>typeof n==='number'&&!Number.isNaN(n)?(n%1===0?n.toFixed(0):n.toFixed(1))+'%':'—';
const names={gemini:'Gemini API',anthropic:'Anthropic API',openai:'OpenAI API',custom_openai:'自定义 OpenAI 兼容接口'};
const urlHints={
  gemini:'https://generativelanguage.googleapis.com',
  anthropic:'https://api.anthropic.com',
  openai:'https://api.openai.com/v1',
  custom_openai:'例如 https://openrouter.ai/api/v1 或 http://127.0.0.1:11434/v1'
};
const modelHints={gemini:'gemini-2.5-pro',anthropic:'claude-opus-4-6',openai:'gpt-5.4',custom_openai:'例如 deepseek-chat / llama3.2'};
const sourceNames={env:'环境变量',keychain:'macOS 钥匙串',dpapi:'Windows DPAPI',file:'本地 0600 文件',none:'未设密钥'};
/* Exact 5 dual-calibrated dark/light themes synced with TriplusHUD.swift & TriplusWidget.swift */
const PALETTES={
  slate:{label:'雾蓝',dark:['#527AB0','#7A9EC7','#ADC7E0'],light:['#2E4F7A','#5275A6','#7D9EC4']},
  sage:{label:'松青',dark:['#4D9170','#74AD90','#A3CCBA'],light:['#296449','#4B8368','#74A48E']},
  graphite:{label:'石墨',dark:['#7C8594','#9DA6B4','#C2C9D4'],light:['#424A57','#667080','#8C96A6']},
  plum:{label:'暮紫',dark:['#876EA8','#A791C4','#C9BAE0'],light:['#563E75','#775F99','#9B86BA']},
  triband:{label:'三色',dark:['#527AB0','#8C75AD','#4D9170'],light:['#2E4F7A','#644C87','#2F6B4F']}
};
let state=null, models=[], themeKey='slate', period='five_hour', notifyTimer, result, jsonView=false, previous=null;
const qTheme=new URLSearchParams(location.search).get('theme');
try{themeKey=(qTheme&&PALETTES[qTheme])?qTheme:(localStorage.getItem('triplus-theme-key')||'slate')}catch{}
if(!PALETTES[themeKey])themeKey='slate';

function isDark(){return window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches}
function currentColors(){const p=PALETTES[themeKey]||PALETTES.slate;return isDark()?p.dark:p.light}
function applyAccent(){
  const cs=currentColors();
  document.documentElement.style.setProperty('--accent',cs[0]);
  const circles=all('#brandLogo circle');
  circles.forEach((c,i)=>c.setAttribute('stroke',cs[i]||cs[0]));
}
function ringStroke(base,val,ok,allowed){
  const warn=state?.quota?.routing?.warn_threshold_pct??20, crit=state?.quota?.routing?.critical_threshold_pct??10;
  const wCol=isDark()?'#D19E61':'#B8782E', cCol=isDark()?'#CC6B6B':'#B84747';
  if(!ok||allowed===false)return cCol;
  if(typeof val!=='number')return 'var(--muted)';
  if(val<=crit)return cCol;
  if(val<=warn)return wCol;
  return base;
}
function notice(msg,error=false){
  clearTimeout(notifyTimer);$('notice').textContent=msg;$('notice').className=error?'error':'';$('notice').hidden=false;
  notifyTimer=setTimeout(()=>$('notice').hidden=true,4500);
}
async function api(path,data){
  const response=await fetch('/api/app/'+path,{method:data?'POST':'GET',headers:{'X-Triplus-Token':token,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});
  const value=await response.json();
  if(!response.ok)throw Error(response.status===403?'会话令牌已过期，请刷新窗口':value.error||'请求失败');
  return value;
}
async function action(button,fn){
  button.disabled=true;
  try{await fn()}catch(e){notice(e.message,true)}finally{button.disabled=false}
}
function active(buttons,index){buttons.forEach((b,i)=>b.classList.toggle('active',i===index))}
function view(index){
  const buttons=all('nav button');active(buttons,index);$('title').textContent=buttons[index].textContent.trim();
  all('main section').forEach((s,i)=>s.hidden=index!==i);window.scrollTo(0,0);
}
all('nav button').forEach((b,i)=>b.onclick=()=>view(i));
$('new').onclick=()=>view(3);

function overview(){
  applyAccent();
  if(!state)return;
  const q=state.quota||{}, stats=state.stats||{}, cs=currentColors();
  const ag=q.antigravity||{}, cx=q.codex||{}, x=cx.codex||{};
  const secKey=period==='five_hour'?'weekly':'five_hour', secLabel=period==='five_hour'?'周':'5h';
  const rows=[
    {name:'Neon',role:'Gemini 监管',b:ag.gemini,ok:!!(ag.ok&&ag.gemini),err:ag.error,allowed:true,base:cs[0],r:94},
    {name:'Opus',role:'Claude 审核',b:ag.claude,ok:!!(ag.ok&&ag.claude),err:ag.error,allowed:true,base:cs[1],r:71},
    {name:'Codex',role:'Codex 执行',b:x,ok:!!(cx.ok&&cx.codex),err:cx.error,allowed:x.ordinary_usage_allowed!==false,base:cs[2],r:48}
  ];
  let rings='', legend='';
  rows.forEach(item=>{
    const w=item.b?.[period], sw=item.b?.[secKey], left=w?.remaining_pct;
    const budget=item.b?.source==='api_budget'||w?.source==='api_budget';
    const col=ringStroke(item.base,left,item.ok,item.allowed);
    const circ=2*Math.PI*item.r, clamped=item.ok&&typeof left==='number'?Math.max(0,Math.min(100,left)):0;
    const offset=circ*(1-clamped/100);
    rings+='<circle cx="120" cy="120" r="'+item.r+'" fill="none" stroke="'+col+'" stroke-opacity="0.16" stroke-width="14"/>';
    if(clamped>0.4){
      rings+='<circle cx="120" cy="120" r="'+item.r+'" fill="none" stroke="'+col+'" stroke-width="14" stroke-linecap="round" stroke-dasharray="'+circ.toFixed(2)+'" stroke-dashoffset="'+offset.toFixed(2)+'" transform="rotate(-90 120 120)"/>';
    }
    const pillCls=!item.ok?'bad':(typeof left==='number'&&left<=(q.routing?.critical_threshold_pct??10)?'bad':(typeof left==='number'&&left<=(q.routing?.warn_threshold_pct??20)?'warn':'good'));
    const pillTxt=budget?'API 预算':(item.ok?'官方订阅':'未就绪');
    const subParts=[];
    if(item.ok){
      if(budget&&w?.budget_tokens)subParts.push('已用 '+fmt(w.used_tokens)+' / '+fmt(w.budget_tokens)+' tok');
      else if(sw&&typeof sw.remaining_pct==='number')subParts.push(secLabel+' '+Math.round(sw.remaining_pct)+'%');
      subParts.push(w?.countdown?(w.countdown+(budget?' 后释放':' 后重置')):'满额');
    }else{
      subParts.push(item.err||'未检测到登录或 API 密钥');
    }
    legend+='<div><div class="bar"><div class="row" style="gap:8px"><span class="swatch" style="width:10px;height:10px;background:'+col+'"></span><h3>'+esc(item.name)+'</h3><small>'+esc(item.role)+'</small><span class="pill '+pillCls+'">'+pillTxt+'</span></div><strong style="color:'+col+'">'+(item.ok?esc(pct(left)):'--')+'</strong></div><small style="display:block;margin-top:3px">'+esc(subParts.join(' · '))+'</small></div>';
  });
  $('rings').innerHTML=rings+'<g text-anchor="middle" fill="currentColor"><text x="120" y="118" font-size="21" font-weight="680">'+(period==='weekly'?'周限':'5h')+'</text><text x="120" y="138" font-size="11.5" fill="var(--muted)">剩余比例</text></g>';
  $('legend').innerHTML=legend;

  const advs=q.routing?.advisories||[];
  $('advisories').hidden=!advs.length;
  $('advisories').innerHTML=advs.map(a=>'<div>• '+esc(a)+'</div>').join('');

  $('themes').innerHTML=Object.entries(PALETTES).map(([k,p])=>{
    const sw=isDark()?p.dark:p.light;
    return '<button type="button" data-theme="'+k+'" class="'+(themeKey===k?'active':'')+'"><i class="swatch" style="background:linear-gradient(120deg,'+sw.join(',')+')"></i>'+p.label+'</button>';
  }).join('');
  all('#themes button').forEach(b=>b.onclick=()=>{themeKey=b.dataset.theme;try{localStorage.setItem('triplus-theme-key',themeKey)}catch{}overview()});
  $('scope').textContent=q.bucket_disclosure||'';

  const rw=stats.rework||{}, vd=rw.claude_verdicts||{}, tk=stats.tokens||{};
  const hitTxt=tk.cache_hit_pct!=null?'缓存命中 '+tk.cache_hit_pct+'%':(tk.runs_with_usage?'已统计 '+tk.runs_with_usage+' 次':'新运行自动采集');
  const rwTxt='Claude 通过 '+(vd.approved??0)+' / 修订 '+(vd.revise??0)+' / 拦截 '+(vd.block??0);
  $('metrics').innerHTML=[
    ['累计运行',fmt(stats.total_runs),'成功率 '+pct(stats.success_rate_pct)],
    ['Token 总计',tk.runs_with_usage?fmt(tk.total_tokens):'—',hitTxt],
    ['Codex 返工率',(rw.codex_resume_runs??0)+' / '+(rw.codex_runs??0)+' ('+(rw.codex_rework_rate_pct??0)+'%)',rwTxt],
    ['平均耗时',fmt(stats.avg_duration_seconds)+' s','总耗时 '+fmt(stats.total_duration_seconds)+' s']
  ].map(([k,v,sub])=>'<div class="panel metric"><small>'+k+'</small><strong>'+esc(v)+'</strong><span>'+esc(sub)+'</span></div>').join('');

  const ins=stats.insights||[];
  $('insightsBox').hidden=!ins.length;
  $('insights').innerHTML=ins.map(x=>'<div>• '+esc(x)+'</div>').join('');

  $('recent').innerHTML=state.recent_runs?.length?'<table><thead><tr><th>时间</th><th>角色 / 阶段</th><th>模型</th><th>档位</th><th>后端</th><th>结果</th><th class="num">Token</th><th class="num">耗时</th></tr></thead><tbody>'+[...state.recent_runs].reverse().map(r=>'<tr><td>'+esc(r.ts?new Date(r.ts).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—')+'</td><td>'+esc(r.role||'—')+(r.stage?' ('+esc(r.stage)+')':'')+'</td><td><code>'+esc(r.model||'—')+'</code></td><td>'+esc(r.effort||'—')+'</td><td>'+esc(r.backend||(r.mode==='api'?'api':'cli'))+'</td><td><span class="pill '+(r.ok?'good':'bad')+'">'+(r.ok?(esc(r.verdict)||'成功'):'失败')+'</span></td><td class="num">'+fmt(r.usage?.total_tokens)+'</td><td class="num">'+fmt(r.duration_seconds)+' s</td></tr>').join('')+'</tbody></table>':'<div class="empty">暂无本机运行记录</div>';
}
all('#window button').forEach((b,i)=>b.onclick=()=>{period=i?'weekly':'five_hour';active(all('#window button'),i);overview()});

function connections(){
  const cfg=state.config.api;
  $('storage').textContent='当前安全存储后端：'+({keychain:'macOS 系统钥匙串 (Keychain)',dpapi:'Windows DPAPI 用户级加密',file:'本机 0600 私有文件',none:'已禁用持久化'}[state.storage]||state.storage);
  active(all('#prefer button'),['auto','cli','api'].indexOf(cfg.prefer_mode));
  $('cli').innerHTML=['agy','codex'].map(p=>'<div class="panel bar"><div><h3>'+(p==='agy'?'Antigravity CLI (agy)':'Codex CLI (codex)')+'</h3><small>'+(p==='agy'?'支持 Google 订阅、企业版及 GEMINI_API_KEY':'支持 ChatGPT Plus/Pro、OPENAI_API_KEY 及 --oss 本地模型')+'</small></div><span class="pill '+(state.cli[p]?'good">已就绪':'">未检测到')+'</span></div>').join('');
  $('providers').innerHTML=Object.entries(names).map(([p,name])=>{
    const s=state.providers[p], c=cfg[p], canRemove=s.configured&&s.source!=='env';
    function field(k,title,kind='text',ph=''){
      return '<label>'+title+'<input name="'+k+'" type="'+kind+'" autocomplete="off" placeholder="'+esc(ph)+'" value="'+esc(c[k]??'')+'" '+(kind==='number'?'min="1"':'')+'></label>';
    }
    return '<div class="panel stack" data-provider="'+p+'"><div class="bar"><h3>'+name+'</h3><span class="pill '+(s.configured?'good':'')+'">'+esc(sourceNames[s.source]||s.source)+'</span></div>'+
      '<label>密钥 ('+esc(s.env_var)+')<input type="password" autocomplete="new-password" placeholder="'+esc(s.masked?('已保存 '+s.masked+'（留空保持不变）'):'粘贴新 API Key（仅写入安全凭据库）')+'"></label>'+
      field('base_url','接口地址 (Base URL)','text',urlHints[p])+field('default_model','默认模型 ID','text',modelHints[p])+
      '<div class="grid">'+field('five_hour_token_budget','5 小时 Token 预算','number','')+field('weekly_token_budget','7 天周限 Token 预算','number','')+'</div>'+
      '<div class="row"><button type="button" class="primary">保存设置</button><button type="button">测试连接</button><button type="button" class="danger-btn" '+(canRemove?'':'disabled title="当前无已存本机密钥（或由环境变量提供）"')+'>移除密钥</button></div><small role="status"></small></div>';
  }).join('');
  all('[data-provider]').forEach(card=>{
    const p=card.dataset.provider, key=card.querySelector('input[type=password]'), status=card.querySelector('small');
    card.querySelectorAll('button').forEach((b,index)=>b.onclick=()=>action(b,async()=>{
      const opts={};
      for(const el of card.querySelectorAll('[name]')){
        if(!el.reportValidity())return;
        const v=el.value.trim();
        if(el.type==='number'){if(v)opts[el.name]=Number(v)}
        else if(v||p==='custom_openai'){opts[el.name]=v}
      }
      if(index===1){
        status.textContent='正在验证连接与模型列表…';
        const test=await api('secrets',{action:'test',provider:p,api_key:key.value.trim()||undefined,base_url:opts.base_url||undefined});
        status.textContent=test.ok?('连接成功 · '+test.latency_ms+' ms · 发现 '+test.models_discovered+' 个模型'+(test.sample_models?.length?'（'+test.sample_models.slice(0,4).join(', ')+'）':'')):('连接失败：'+test.error);
        return;
      }
      if(index===2){
        if(!b.dataset.armed){
          b.dataset.armed='1';b.textContent='确认移除？';
          setTimeout(()=>{if(b.dataset.armed){delete b.dataset.armed;b.textContent='移除密钥'}},3500);
          return;
        }
        delete b.dataset.armed;b.textContent='移除密钥';
        await api('secrets',{action:'delete',provider:p});
        notice('已从本机安全存储移除 '+names[p]+' 密钥');
      }else{
        if(key.value.trim()){
          if(Object.values(opts).some(v=>v&&String(v).includes(key.value.trim())))throw Error('请勿将 API 密钥填入地址或模型名字段');
          await api('secrets',{action:'set',provider:p,api_key:key.value.trim(),base_url:opts.base_url||undefined,default_model:opts.default_model||undefined});
        }
        await api('config',{api:{[p]:opts}});
        notice('已保存 '+names[p]+' 配置');
      }
      key.value='';await load();
    }));
  });
}
all('#prefer button').forEach((b,i)=>b.onclick=()=>action(b,async()=>{
  const mode=['auto','cli','api'][i];
  await api('config',{api:{prefer_mode:mode}});active(all('#prefer button'),i);notice('已切换全局后端偏好为 '+mode.toUpperCase());
  await load();
}));

function catalog(data){
  models=['agy','codex','api'].flatMap(k=>data[k]||[]);
  const liveTotal=models.filter(m=>m.live).length;
  const errs=Object.values(data.errors||{});
  $('discovery').textContent=errs.length?('部分探测提示：'+errs.join(' · ')):('本机实测发现 '+liveTotal+' 个在线模型，另含离线与企业版参考基线。');
  library();selectModels();
}
function library(){
  const keyword=$('search').value.trim().toLowerCase(), family=$('family').value, source=$('source').value;
  const liveOnly=$('liveOnly').checked, showHidden=$('hiddenModels').checked;
  let count=0, cards='';
  models.forEach((m,i)=>{
    if((family&&m.family_group!==family)||(source&&m.source!==source)||(liveOnly&&!m.live)||(m.hidden&&!showHidden))return;
    if(![m.id,m.label,m.provider,m.source].join(' ').toLowerCase().includes(keyword))return;
    count++;
    const tags=[...(m.modalities||[]),...(m.efforts||[])].map(t=>'<span class="pill">'+esc(t)+'</span>').join('');
    cards+='<div class="model panel"><div class="row"><span class="pill '+(m.live?'good':'')+'">'+esc(m.provider||m.source)+' · '+(m.live?'实测可用':'离线基线')+'</span>'+(m.hidden?'<span class="pill warn">隐藏模型</span>':'')+'</div><h3>'+esc(m.id)+'</h3>'+(m.label&&m.label!==m.id?'<small>'+esc(m.label)+'</small>':'')+'<div class="row">'+tags+'</div><button type="button" data-index="'+i+'">送入工作台 →</button></div>';
  });
  $('count').textContent='显示 '+count+' / 共 '+models.length+' 个模型';
  $('library').innerHTML=cards||'<div class="empty">没有匹配的模型（可取消“仅显示本机已发现模型”或点击“刷新实时目录”）</div>';
}
$('library').onclick=e=>{
  const index=e.target.dataset.index;if(index==null)return;
  const m=models[index];
  $('kind').value=['claude','gemini','codex'].includes(m.family_group)?m.family_group:'codex';
  $('backend').value=m.source==='api'?'api':'cli';
  $('customModel').value='';
  if(m.provider)$('apiProvider').value=m.provider;
  selectModels();$('model').value=String(index);efforts();view(3);$('prompt').focus();
};
['search','family','source','liveOnly','hiddenModels'].forEach(k=>$(k).oninput=library);
$('refresh').onclick=()=>action($('refresh'),async()=>{catalog(await api('models/refresh',{}));notice('已刷新 CLI 与 API 全量模型目录')});

function selectModels(){
  const k=$('kind').value, route=k==='route';
  $('options').hidden=$('backendBox').hidden=route;
  $('tierBox').hidden=$('uncertaintyBox').hidden=!route;
  $('stageBox').hidden=k!=='claude';$('lockBox').hidden=k!=='gemini';
  $('sandboxBox').hidden=k!=='codex';$('imageBox').hidden=k!=='codex';
  $('backend').options[3].disabled=k!=='gemini';
  if(k!=='gemini'&&$('backend').value==='gemini-cli')$('backend').value='auto';
  const backend=$('backend').value;
  $('providerBox').hidden=!(backend==='api'||backend==='auto');
  $('model').replaceChildren(new Option('按路由策略自动选择默认模型',''));
  models.forEach((m,i)=>{
    if(m.family_group!==k||backend==='gemini-cli'||(backend==='cli'&&m.source==='api')||(backend==='api'&&m.source!=='api'))return;
    $('model').add(new Option(m.id+' ('+(m.provider||m.source)+(m.live?' · 在线':'')+')',String(i)));
  });
  efforts();
}
function efforts(){
  const m=models[$('model').value];
  $('effort').replaceChildren(new Option('按模型默认',''));
  for(const e of m?.efforts?.length?m.efforts:['low','medium','high','xhigh'])$('effort').add(new Option(e,e));
  const isApi=$('backend').value==='api'||m?.source==='api';
  $('policy').textContent=isApi?'提示：直连 API 模式会将提示词与所选上下文直接发送至对应 HTTPS 接口（Codex 纯 API 模式仅返回文本方案，不执行本机 Shell 命令）。':'提示：CLI 模式在受控沙箱（只读 plan 或 workspace-write）中运行。';
}
$('kind').onchange=selectModels;$('backend').onchange=selectModels;$('model').onchange=efforts;

function display(){
  if(!result)return;
  const rec=result.recommendations;
  let preview=result.error||result.last_message||result.response;
  if(rec)preview=Object.entries(rec).map(([name,r])=>'【'+name.toUpperCase()+'】 后端: '+(r.backend||'cli')+'\n推荐模型: '+(r.model||'暂停')+'  |  思考强度: '+(r.effort||'—')+'\n依据: '+r.reason).join('\n\n');
  if(result.review&&!result.error)preview=Object.entries(result.review).map(([k,v])=>'■ '+k+'\n'+(Array.isArray(v)?(v.length?v.map(x=>'  - '+x).join('\n'):'  (无)'):v)).join('\n\n');
  $('output').className=jsonView?'code':'';
  $('output').textContent=jsonView?JSON.stringify(result,null,2):[preview||JSON.stringify(result,null,2),...(result.warnings||[])].join('\n\n');
}
all('#tabs button').forEach((b,i)=>b.onclick=()=>{active(all('#tabs button'),i);jsonView=!!i;display()});

async function run(resume){
  const kind=$('kind').value, m=models[$('model').value], customM=$('customModel').value.trim();
  const payload={kind,task_type:$('type').value,tier:$('tier').value};
  if($('uncertainty').value)payload.uncertainty=$('uncertainty').value;
  if(kind!=='route'){
    const chosenProv=$('apiProvider').value||m?.provider||undefined;
    Object.assign(payload,{
      prompt:$('prompt').value,backend:$('backend').value,workdir:$('workdir').value,
      files:$('files').value.split(/\r?\n/).map(s=>s.trim()).filter(Boolean),
      images:$('images').value.split(/\r?\n|,/).map(s=>s.trim()).filter(Boolean),
      diff:$('diff').checked,lock_blocks:$('lock').checked,
      effort:$('effort').value,model:customM||m?.id||undefined,provider:chosenProv,
      sandbox:$('sandbox').value,stage:$('stage').value
    });
    if(!customM&&m?.source==='api')payload.backend='api';
  }
  if(resume){
    if(!previous||previous.kind!==kind||previous.workdir!==payload.workdir)throw Error('续跑需保持原任务模式与工作目录不变');
    Object.assign(payload,{thread_id:result.thread_id,conversation_id:result.conversation_id,backend:result.backend||previous.backend,model:previous.model,provider:previous.provider});
  }
  $('resume').hidden=true;result=null;$('output').textContent='正在执行任务，请稍候…';
  const start=performance.now(), clock=setInterval(()=>$('timer').textContent=((performance.now()-start)/1000).toFixed(1)+' s',100);
  try{
    const ticket=await api('run',payload);
    for(;;){
      await new Promise(resolve=>setTimeout(resolve,750));
      const job=await api('jobs/'+ticket.job_id);
      if(job.status==='running')continue;
      result=job.result;previous=payload;display();
      $('timer').textContent=(job.status==='done'?'已完成':'执行失败')+' · '+job.elapsed_seconds+' s';
      $('resume').hidden=!(result?.thread_id||result?.conversation_id);
      if(kind!=='route')api('bootstrap').then(s=>{state=s;overview();$('updated').textContent='上次同步 · '+new Date().toLocaleTimeString()}).catch(()=>notice('看板刷新失败',true));
      break;
    }
  }catch(e){$('output').textContent=e.message;$('timer').textContent='失败';throw e}
  finally{clearInterval(clock)}
}
$('task').onsubmit=e=>{e.preventDefault();action($('run'),()=>run(false))};
$('resume').onclick=()=>action($('run'),()=>run(true));

async function load(){
  state=await api('bootstrap');overview();connections();
  $('hiddenModels').checked=state.config.executor.include_hidden_models!==false;
  catalog(state.catalog);
  $('updated').textContent='上次同步 · '+new Date().toLocaleTimeString();
}
if(window.matchMedia){
  const mq=window.matchMedia('(prefers-color-scheme: dark)');
  if(mq.addEventListener)mq.addEventListener('change',()=>overview());
}
$('reload').onclick=()=>action($('reload'),load);
selectModels();$('reload').click();
</script></body></html>"""
