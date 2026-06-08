import os; BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, 'ng.html'), 'r', encoding='utf-8') as f:
    c = f.read()

# === 1. Replace task CSS ===
old_css = '.task-item{padding:10px 0;border-bottom:1px solid var(--border);font-size:13px;display:flex;justify-content:space-between;align-items:center}'
new_css = '''.task-filters{display:flex;gap:6px;margin-bottom:12px}
.task-filters button{padding:4px 14px;border:1px solid var(--border);background:transparent;cursor:pointer;font-family:inherit;font-size:11px;color:var(--muted);border-radius:12px;transition:all .2s}
.task-filters button.on{background:var(--rose);color:#fff;border-color:var(--rose)}
.task-create{display:flex;gap:6px;margin-bottom:14px;padding:10px;background:rgba(0,0,0,.015);border:1px solid var(--border);border-radius:4px}
.task-create input{flex:1;padding:6px 10px;border:1px solid var(--border);outline:none;font-family:inherit;font-size:11px;background:rgba(255,255,255,.8);color:var(--text)}
.task-create select{padding:6px 8px;border:1px solid var(--border);font-family:inherit;font-size:10px;background:rgba(255,255,255,.8);color:var(--text)}
.task-create button{padding:6px 14px;background:var(--rose);color:#fff;border:none;cursor:pointer;font-family:inherit;font-size:11px;border-radius:2px}
.task-group{margin-bottom:16px}
.task-group-title{font-size:10px;color:var(--rose);letter-spacing:2px;text-transform:uppercase;padding:4px 0;border-bottom:1px solid var(--border);margin-bottom:6px;display:flex;align-items:center;justify-content:space-between}
.task-group-title .agent{font-size:11px;color:var(--text);font-weight:600;letter-spacing:0;text-transform:none}
.task-item{padding:8px 12px;border-left:2px solid var(--border);margin-bottom:4px;font-size:12px;display:flex;justify-content:space-between;align-items:center;background:rgba(0,0,0,.008)}
.task-item .status-pending{color:#999;font-size:10px}
.task-item .status-progress{color:#7c5ce7;font-size:10px;font-weight:600}
.task-item .status-done{color:#2d9d6c;font-size:10px}
.task-duration{font-size:9px;color:var(--muted)}'''

c = c.replace(old_css, new_css)

# === 2. Replace task HTML ===
old_html = '<div id="viewTasks"><div id="taskContent"></div></div>'
new_html = '''<div id="viewTasks">
<div class="task-filters">
<button class="on" onclick="filterTasks('all',this)">全部</button>
<button onclick="filterTasks('pending',this)">待处理</button>
<button onclick="filterTasks('in_progress',this)">进行中</button>
<button onclick="filterTasks('completed',this)">已完成</button>
</div>
<div class="task-create">
<input id="taskTitle" placeholder="新建任务标题...">
<select id="taskAgent"><option value="">指派给</option></select>
<button onclick="createTask()">创建</button>
</div>
<div id="taskContent"></div>
</div>'''
c = c.replace(old_html, new_html)

# === 3. Replace loadTasks + add new functions ===
old_js = """function loadTasks(){api('GET','/api/state').then(function(d){if(!d.tasks)return;var tasks=d.tasks||[];var el=document.getElementById('taskContent');el.innerHTML='';if(!tasks.length){el.innerHTML='<div style=\"text-align:center;color:var(--muted);padding:60px;font-size:14px\">暂无任务</div>';return}tasks.forEach(function(t){var sc=t.status==='completed'?'#2d9d6c':t.status==='in_progress'?'#7c5ce7':'#999';var st=t.status==='completed'?'已完成':t.status==='in_progress'?'进行中':'待处理';el.innerHTML+='<div class=\"task-item\"><span>'+esc(t.title)+'</span><span style=\"color:'+sc+';font-weight:600;font-size:11px\">'+st+' · '+esc(t.to_bot||'auto')+'</span></div>'});document.getElementById('sideTasks').innerHTML='<div style=\"font-size:12px;color:var(--muted);margin-bottom:8px;letter-spacing:1px\">任务列表</div>'+el.innerHTML})}"""

new_js = """var taskFilter='all';
function filterTasks(f,btn){taskFilter=f;document.querySelectorAll('.task-filters button').forEach(function(b){b.classList.remove('on')});if(btn)btn.classList.add('on');loadTasks()}
function createTask(){var title=document.getElementById('taskTitle').value.trim();if(!title)return;var to=document.getElementById('taskAgent').value;api('POST','/api/tasks',{title:title,to_bot:to,from_bot:'用户'}).then(function(d){if(d.ok){document.getElementById('taskTitle').value='';loadTasks()}})}
function fmtDuration(created,completed){if(!created)return'';var end=completed?new Date(completed):new Date();var ms=end-new Date(created);if(ms<0)return'';var m=Math.floor(ms/60000);if(m<60)return m+'分钟';var h=Math.floor(m/60);if(h<24)return h+'小时';return Math.floor(h/24)+'天'}
function loadTasks(){api('GET','/api/state').then(function(d){TASKS=d.tasks||[];if(d.bots&&d.bots.length){var sel=document.getElementById('taskAgent');sel.innerHTML='<option value=\"\">指派给</option>';d.bots.forEach(function(b){sel.innerHTML+='<option value=\"'+b.name+'\">'+b.name+'</option>'})}var tasks=TASKS;if(taskFilter!=='all')tasks=tasks.filter(function(t){return t.status===taskFilter});var el=document.getElementById('taskContent');el.innerHTML='';if(!tasks.length){el.innerHTML='<div style=\"text-align:center;color:var(--muted);padding:40px;font-size:13px\">'+(d.tasks&&d.tasks.length?'没有匹配的任务':'暂无任务')+'</div>'}}
else{var groups={};tasks.forEach(function(t){var key=t.to_bot||'未分配';if(!groups[key])groups[key]=[];groups[key].push(t)});Object.keys(groups).sort().forEach(function(agent){var items=groups[agent];var done=items.filter(function(t){return t.status==='completed'}).length;el.innerHTML+='<div class=\"task-group\"><div class=\"task-group-title\"><span class=\"agent\">'+esc(agent)+'</span>'+done+'/'+items.length+' 完成</div>';items.forEach(function(t){var sc=t.status==='completed'?'status-done':t.status==='in_progress'?'status-progress':'status-pending';var st=t.status==='completed'?'已完成':t.status==='in_progress'?'进行中':'待处理';var dur=fmtDuration(t.created_at,t.completed_at);el.innerHTML+='<div class=\"task-item\"><span>'+esc(t.title)+'</span><span><span class=\"task-duration\">'+(dur?dur+' · ':'')+'</span><span class=\"'+sc+'\">'+st+'</span></span></div>'});el.innerHTML+='</div>'})}var side=document.getElementById('sideTasks');side.innerHTML='<div style=\"font-size:12px;color:var(--muted);margin-bottom:8px;letter-spacing:1px\">任务列表 ('+TASKS.length+')</div>'+el.innerHTML})}"""

c = c.replace(old_js, new_js)

with open(os.path.join(BASE, 'ng.html'), 'w', encoding='utf-8') as f:
    f.write(c)
print('Task upgrade complete')
