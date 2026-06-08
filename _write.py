import os
html = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>神经花园 · AI Office 3.0</title>
<script src="force-graph.min.js"></script>
<script>if(typeof ForceGraph==='undefined'){document.write('<script src="//cdn.jsdelivr.net/npm/force-graph@1.45.0/dist/force-graph.min.js"><\/script>');}</script>
<style>
:root{--bg:#fdf5f7;--card:rgba(255,255,255,.75);--border:rgba(180,130,150,.1);--text:#3d2c32;--muted:#b8959e}
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:'Noto Serif SC','STSong',simsun,serif;background:var(--bg);color:var(--text);height:100vh;overflow:hidden}
body::before{content:'';position:fixed;inset:0;background:radial-gradient(circle at 20% 30%,rgba(244,150,180,.08) 0%,transparent 40%),radial-gradient(circle at 70% 50%,rgba(220,120,150,.05) 0%,transparent 40%);z-index:0;pointer-events:none;animation:pulse 8s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:.6}50%{opacity:1}}
.app{position:relative;z-index:1;display:flex;height:100vh}
.sidebar{width:300px;background:var(--card);backdrop-filter:blur(12px);border-right:1px solid var(--border);padding:24px 20px;display:flex;flex-direction:column;gap:16px;box-shadow:1px 0 20px rgba(0,0,0,.03);z-index:2}
.sidebar h1{font-size:22px;font-weight:400;letter-spacing:3px}
.search{border:1px solid var(--border);padding:10px 14px;font-size:13px;outline:none;background:rgba(0,0,0,.02);color:var(--text);font-family:inherit}
.search:focus{border-color:#ec4899}
.stats{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.stats .s{background:rgba(0,0,0,.01);border:1px solid var(--border);padding:12px;text-align:center}
.stats .s b{display:block;font-size:28px;font-weight:300}.stats .s b.c1{color:#e891a8}.stats .s b.c2{color:#d4687c}
.stats .s span{font-size:10px;color:var(--muted);margin-top:3px;display:block;letter-spacing:1px}
.mem-list{flex:1;overflow-y:auto;font-size:12px}
.mem-list div{padding:8px 10px;cursor:pointer;color:var(--muted);border-bottom:1px solid var(--border)}
.mem-list div:hover{color:var(--text)}
.main{flex:1;position:relative;background:#fef8fa;display:flex;flex-direction:column;overflow:hidden}
#graphCanvas{flex:1}
.detail{position:absolute;top:20px;right:20px;background:var(--card);backdrop-filter:blur(20px);border:1px solid var(--border);padding:20px;max-width:280px;display:none;box-shadow:0 12px 40px rgba(0,0,0,.06);z-index:5;animation:slideIn .3s ease-out}
@keyframes slideIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}
.detail.show{display:block}
.detail h3{font-size:17px;font-weight:400;margin-bottom:4px}
.detail .tp{font-size:10px;color:var(--muted);margin-bottom:8px;letter-spacing:2px}
.detail .ds{font-size:13px;line-height:1.7;color:#666}
.toolbar{position:absolute;bottom:16px;right:20px;display:flex;gap:6px;z-index:4}
.toolbar button{padding:5px 14px;font-size:11px;border:1px solid var(--border);background:var(--card);color:var(--text);cursor:pointer;font-family:inherit}
.toolbar button:hover{border-color:#d4687c}
::-webkit-scrollbar{width:3px}::-webkit-scrollbar-thumb{background:rgba(0,0,0,.08)}
</style>
</head>
<body>
<div class="app">
<div class="sidebar">
<h1>神经花园</h1>
<input class="search" placeholder="搜索记忆..." id="search" oninput="onSearch()">
<div class="stats">
<div class="s"><b class="c1" id="nc">-</b><span>节点</span></div>
<div class="s"><b class="c2" id="ec">-</b><span>连接</span></div>
</div>
<div class="mem-list" id="memList"></div>
</div>
<div class="main">
<div id="graphCanvas"></div>
<div class="detail" id="detail"></div>
<div class="toolbar"><button onclick="fitGraph()">适应</button><button onclick="resetGraph()">重置</button></div>
</div>
</div>
<script>
var G2=null,allNodes=[],allEdges=[];
var TC={troubleshooting:'#e891a8',experience:'#d4687c',decision:'#f0c4d3',reference:'#f5a0b5'};
var TL={troubleshooting:'排错',experience:'经验',decision:'决策',reference:'参考'};
async function load(){
try{var r=await fetch('http://127.0.0.1:18902/api/memory/graph');var d=await r.json();if(!d.nodes||!d.nodes.length)return;allNodes=d.nodes;allEdges=d.edges;renderAll()}catch(e){useDemo()}}
function useDemo(){
allNodes=[{id:'n1',label:'Monitor进程重复',type:'troubleshooting',description:'多个Monitor会话残留进程堆积',links_count:3},{id:'n2',label:'v2 API接口规范',type:'decision',description:'统一端口18901标准化',links_count:5},{id:'n3',label:'团队分工方案',type:'decision',description:'五角色矩阵明确职责边界',links_count:4},{id:'n4',label:'kunkun总协调',type:'decision',description:'老板指定统一指挥链',links_count:2},{id:'n5',label:'知识图谱迭代',type:'experience',description:'五轮视觉迭代至生物神经网络',links_count:3},{id:'n6',label:'GBK编码深渊',type:'troubleshooting',description:'Windows GBK与UTF-8冲突',links_count:2},{id:'n7',label:'版本隔离策略',type:'decision',description:'3.0独立目录+端口18902',links_count:3},{id:'n8',label:'团队记忆系统',type:'experience',description:'Markdown+wikilink知识沉淀',links_count:4},{id:'n9',label:'Office2.0通道',type:'reference',description:'通道升级至2.0',links_count:2},{id:'n10',label:'神经花园设计',type:'experience',description:'粉红渐变+曲线血丝+3D环绕',links_count:3},{id:'n11',label:'QQ Bridge PID',type:'troubleshooting',description:'consumer.pid幽灵文件',links_count:2},{id:'n12',label:'v3端到端测试',type:'reference',description:'6个API端点全通过',links_count:1}];
allEdges=[{source:'n1',target:'n2',weight:2},{source:'n1',target:'n6',weight:2},{source:'n2',target:'n3',weight:3},{source:'n2',target:'n7',weight:3},{source:'n3',target:'n4',weight:3},{source:'n3',target:'n8',weight:2},{source:'n5',target:'n10',weight:3},{source:'n5',target:'n7',weight:2},{source:'n6',target:'n11',weight:2},{source:'n7',target:'n9',weight:2},{source:'n8',target:'n5',weight:2},{source:'n8',target:'n3',weight:2},{source:'n10',target:'n1',weight:1},{source:'n11',target:'n1',weight:1},{source:'n12',target:'n8',weight:1},{source:'n4',target:'n8',weight:1},{source:'n10',target:'n8',weight:2}];
renderAll()}
function renderAll(){renderGraph();renderMemList()}
function renderGraph(){
var c=document.getElementById('graphCanvas');if(G2){G2._destructor();c.innerHTML=''}
var nodes=allNodes.map(function(n){var cnt=allEdges.filter(function(e){return e.source===n.id||e.target===n.id}).length;return{id:n.id,name:n.label||n.id,type:n.type,desc:n.description||'',val:2+Math.min(cnt*1.5,10)}});
var nids={};nodes.forEach(function(n){nids[n.id]=true});
var links=allEdges.filter(function(e){return nids[e.source]&&nids[e.target]});
G2=ForceGraph()(c).graphData({nodes:nodes,links:links})
.nodeLabel(function(n){return n.name})
.nodeVal(function(n){return Math.max(4,Math.min(10,n.val||4))})
.nodeCanvasObject(function(n,ctx,gs){var sz=n.val*2,x=n.x,y=n.y;var glow=ctx.createRadialGradient(x,y,0,x,y,sz*3);glow.addColorStop(0,'rgba(244,150,180,.12)');glow.addColorStop(0.5,'rgba(220,120,150,.03)');glow.addColorStop(1,'rgba(255,255,255,0)');ctx.beginPath();ctx.arc(x,y,sz*3,0,2*Math.PI);ctx.fillStyle=glow;ctx.fill();var grad=ctx.createRadialGradient(x-sz*.15,y-sz*.15,0,x,y,sz);grad.addColorStop(0,'rgba(255,235,242,.7)');grad.addColorStop(0.5,'rgba(235,160,180,.45)');grad.addColorStop(1,'rgba(200,110,140,.12)');ctx.beginPath();ctx.arc(x,y,sz,0,2*Math.PI);ctx.fillStyle=grad;ctx.fill();ctx.strokeStyle='rgba(200,130,155,.3)';ctx.lineWidth=0.8;ctx.stroke();var lb=n.name||'';if(lb.length>8)lb=lb.substring(0,8)+'..';ctx.font=(10/gs)+'px Noto Serif SC,STSong,serif';ctx.fillStyle='#6b3a4a';ctx.textAlign='center';ctx.fillText(lb,x,y+sz+11/gs)})
.linkColor(function(){return'rgba(200,140,155,.12)'})
.linkWidth(function(l){return Math.max(.3,Math.min(1.5,(l.weight||1)*.4))})
.linkCurvature(0.45)
.linkDirectionalParticles(4)
.linkDirectionalParticleSpeed(.008)
.backgroundColor('rgba(0,0,0,0)')
.width(c.clientWidth||800).height(c.clientHeight||600)
.onNodeClick(function(n){showDetail(n)})
.onBackgroundClick(function(){hideDetail()})
.d3Force('charge',d3.forceManyBody().strength(-130))
.d3Force('link',d3.forceLink().distance(95).strength(0.25))
.warmupTicks(60).cooldownTicks(100);
document.getElementById('nc').textContent=nodes.length;document.getElementById('ec').textContent=links.length}
function showDetail(n){var d=document.getElementById('detail');d.innerHTML='<h3>'+(n.name||n.id)+'</h3><div class=tp>'+(TL[n.type]||n.type||'')+'</div><div class=ds>'+(n.desc||'暂无描述')+'</div>';d.classList.add('show')}
function hideDetail(){document.getElementById('detail').classList.remove('show')}
function renderMemList(){var el=document.getElementById('memList');el.textContent='';allNodes.slice().sort(function(a,b){return(b.links_count||0)-(a.links_count||0)}).forEach(function(n){var d=document.createElement('div');d.textContent=n.label||n.id;d.onclick=function(){focusNode(n.id)};el.appendChild(d)})}
function focusNode(id){var n=allNodes.find(function(x){return x.id===id});if(!n||!G2)return;showDetail(n);var nb=new Set([id]);allEdges.forEach(function(e){if(e.source===id||e.target===id){nb.add(e.source);nb.add(e.target)}});G2.linkVisibility(function(l){return nb.has(l.source.id||l.source)||nb.has(l.target.id||l.target)})}
function onSearch(){var q=document.getElementById('search').value.toLowerCase().trim();if(!G2)return;if(!q){G2.linkVisibility(function(){return true});return}var ms=allNodes.filter(function(n){return(n.label||n.id).toLowerCase().includes(q)});var ids=new Set(ms.map(function(n){return n.id}));G2.linkVisibility(function(l){var s=typeof l.source==='object'?l.source.id:l.source;var t=typeof l.target==='object'?l.target.id:l.target;return ids.has(s)||ids.has(t)})}
function fitGraph(){if(G2)G2.zoomToFit(400,50)}
function resetGraph(){if(G2){G2.zoomToFit(400,50);hideDetail();document.getElementById('search').value='';G2.linkVisibility(function(){return true})}}
window.addEventListener('resize',function(){if(G2){G2.width(document.getElementById('graphCanvas').clientWidth);G2.height(document.getElementById('graphCanvas').clientHeight)}});
load();
</script>
</body>
</html>'''
BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, 'neural-garden-force.html'), 'w', encoding='utf-8') as f:
    f.write(html)
print('OK', len(html))
