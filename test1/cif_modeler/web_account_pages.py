"""Account pages served with the modeler; no remote scripts or UI dependency."""
import base64
import hashlib
import html
from .web_navigation import sidebar, NAV_STYLE


STYLE = '''
*{box-sizing:border-box}body{margin:0;background:#f8f9fb;color:#26313d;font:14px/1.65
Inter,"Segoe UI","Microsoft YaHei",system-ui,sans-serif}a{color:#245fbc;text-decoration:none}
main{max-width:1200px;margin:36px auto;padding:0 24px}header,.actions{display:flex;align-items:center;
justify-content:space-between;gap:12px;flex-wrap:wrap}h1{font-size:24px;margin:8px 0}h2{font-size:18px}
.muted{color:#6d7886}.card{background:white;border:1px solid #e1e6ec;border-radius:12px;padding:24px;
margin:20px 0}.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;text-align:left;
white-space:nowrap}th,td{padding:12px 10px;border-bottom:1px solid #edf0f4}th{color:#6d7886;font-weight:500}
input,button{font:inherit;border:1px solid #d4dce6;border-radius:7px;padding:8px 12px;background:white}
button{cursor:pointer}button:hover{background:#f0f4fa}.primary{background:#245fbc;color:white;border-color:#245fbc}
.primary:hover{background:#194e9d}input:focus-visible,button:focus-visible,a:focus-visible{
outline:2px solid #245fbc;outline-offset:2px}button:disabled{opacity:.5;cursor:wait}label{display:block;
margin-top:14px}label input{display:block;margin-top:6px;width:100%}.narrow{max-width:440px}
.login{min-height:100vh;display:grid;place-items:center;padding:24px}.login main{width:100%;margin:0}
.login .card{margin:0;padding:32px}.brand{font-weight:650;color:#245fbc}.error{color:#a1382b;
white-space:pre-wrap}.error:empty{display:none}.success{color:#26724c}.note{font-size:12px;color:#6d7886}
.login button{width:100%;margin-top:24px}.pill{background:#edf3fc;color:#245fbc;padding:3px 9px;
border-radius:20px}.stack{display:flex;gap:8px;align-items:center}.limit{width:78px}
.login-options{display:flex;flex-wrap:wrap;gap:8px 20px;margin-top:18px}
.login-options label{display:flex;align-items:center;gap:7px;margin:0;font-size:13px;color:#526171;cursor:pointer}
.login-options input[type=checkbox]{width:16px;height:16px;margin:0;padding:0;accent-color:#245fbc;flex:none}
@media(max-width:600px){main{margin:20px auto;padding:0 14px}.card{padding:16px}header{align-items:flex-start}}
'''


LOGIN_SCRIPT = '''(()=>{
const form=document.getElementById('login-form'),name=document.getElementById('username'),
save=document.getElementById('remember-account'),auto=document.getElementById('remember-login');
if(!form||!save)return;
const key='cif-login-preferences-v1';
try{const value=JSON.parse(localStorage.getItem(key)||'null');
if(value&&typeof value.username==='string'&&value.username.length<=256){
name.value=value.username;save.checked=true;auto.checked=value.autoLogin===true;
if(name.value)document.getElementById('password').focus();}}catch(e){}
function store(){try{if(save.checked){localStorage.setItem(key,JSON.stringify({
username:name.value.trim(),autoLogin:auto.checked}));}else{localStorage.removeItem(key);}}catch(e){}}
save.addEventListener('change',store);auto.addEventListener('change',store);
form.addEventListener('submit',store);
})();'''
LOGIN_SCRIPT_CSP = "'sha256-" + base64.b64encode(hashlib.sha256(LOGIN_SCRIPT.encode('utf-8')).digest()).decode() + "'"


def login_page(token, error='', register=False, *, shared=False):
    title = '注册账号' if register else '登录晶体结构建模'
    action = 'register' if register else 'login'
    confirm = ('''<label for="confirm">确认密码</label><input id="confirm" name="confirm"
        type="password" autocomplete="new-password" minlength="10" maxlength="128" required>'''
        if register else '')
    switch = ('已有账号？<a href="/auth/login">去登录</a>' if register
              else '还没有账号？<a href="/auth/register">注册账号</a>')
    if shared:
        switch = '使用管理员提供的试用账号登录。'
    note = ('用户名 3–32 字符，支持中文、字母、数字、下划线和短横线；密码至少 10 字符。'
            '注册后可提交建模任务、保存结果并查看历史记录。' if register else
            '未勾选时登录有效期为 8 小时；勾选自动登录后，30 天内可直接进入。'
            '密码保存与自动填充由浏览器管理。')
    if shared:
        note += '共享试用服务重启后需要重新登录。'
    options = ('''<div class="login-options"><label for="remember-account">
    <input id="remember-account" type="checkbox">记住账号</label><label for="remember-login">
    <input id="remember-login" name="remember" type="checkbox" value="1">记住密码并自动登录（30 天）
    </label></div>''' if not register else '')
    script = f'<script>{LOGIN_SCRIPT}</script>' if not register else ''
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · CIF Modeler</title>
    <style>{STYLE}</style></head><body class="login"><main class="narrow"><div class="card">
    <a class="brand" href="/">CIF Modeler</a><h1>{title}</h1>
    <p class="muted">用结构信息构建、检查和查看晶体模型。</p>
    <p class="error" role="alert">{html.escape(error)}</p><form id="login-form" method="post" action="/auth/{action}">
    <input type="hidden" name="token" value="{html.escape(token, quote=True)}">
    <label for="username">用户名</label><input id="username" name="username" autocomplete="username"
    maxlength="256" required autofocus><label for="password">密码</label>
    <input id="password" name="password" type="password" autocomplete="{'new-password' if register else 'current-password'}"
    maxlength="128" {'minlength="10"' if register else ''} required>{confirm}{options}
    <button class="primary" type="submit">{'注册并登录' if register else '登录'}</button></form>
    <p>{switch}</p><p class="note">{note}</p></div></main>{script}</body></html>'''.encode('utf-8')


PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>账号管理 · CIF Modeler</title>
<style>__STYLE__</style></head><body><div class="shell"><!--SIDEBAR--><main><header><div>
<h1 id="title">我的账号</h1><div class="muted" id="identity"></div></div></header><p id="notice" role="status"></p>
<section id="personal"><div class="card"><h2>任务规则</h2>
<p class="note">服务同时处理一个建模任务，其余按顺序排队；每个账号最多保留 3 个未完成任务。可在下方查看任务状态与结果。</p></div>
<div class="card narrow"><h2>修改密码</h2><form id="password-form"><label>当前密码
<input id="old-password" type="password" autocomplete="current-password" maxlength="128" required></label>
<label>新密码<input id="new-password" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>
<label>确认新密码<input id="confirm-password" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>
<p><button class="primary">保存并重新登录</button></p></form>
<p class="note">忘记密码时请联系站点管理员重置，本站暂未提供邮件找回。</p></div></section>
<section id="management" hidden><div class="card"><header><h2>用户管理</h2><div class="stack">
<input id="search" placeholder="搜索用户名" aria-label="搜索用户名"><button id="refresh">刷新</button></div></header>
<p class="note">账号停用或重置密码会立即使已有登录失效。管理员不能在网页中被停用。后台不会显示用户密码。</p>
<div class="scroll"><table><thead><tr><th>用户</th><th>角色 / 状态</th><th>每日配额</th><th>任务数</th>
<th>注册时间（UTC）</th><th>上次登录（UTC）</th><th>操作</th></tr></thead><tbody id="users"></tbody></table></div></div>
<div class="card"><header><h2>用户反馈</h2><button id="feedback-refresh">刷新反馈</button></header>
<p class="note">查看最近 100 条反馈，回复后用户可在“用户反馈”中查看。</p><div id="admin-feedback"></div></div>
<div class="card narrow" id="reset-card" hidden><h2>重置用户密码</h2><p id="reset-name"></p>
<form id="reset-form"><label>新密码<input id="reset-password" type="password" autocomplete="new-password"
minlength="10" maxlength="128" required></label><p><button class="primary">确认重置</button>
<button id="reset-cancel" type="button">取消</button></p></form></div></section>
<div class="card"><header><h2 id="jobs-title">我的任务</h2><button id="jobs-refresh">刷新任务</button></header>
<p class="note">显示最近 100 条，每 10 秒更新任务状态。等待位置会自动变化；点击查看可恢复任务与结果。</p>
<div class="scroll"><table><thead><tr><th>任务</th><th>用户</th><th>状态</th><th>提交时间（UTC）</th><th>操作</th></tr></thead>
<tbody id="jobs"></tbody></table></div></div><div class="card" id="audit-card" hidden><h2>最近管理记录</h2>
<div class="scroll"><table><thead><tr><th>时间（UTC）</th><th>操作者</th><th>对象</th><th>操作</th><th>内容</th></tr></thead>
<tbody id="audit"></tbody></table></div></div></main></div><script>
const TOKEN='__TOKEN__',ADMIN=__ADMIN__, $=id=>document.getElementById(id);
let users=[],resetId=null;
function note(message,error=false){$('notice').textContent=message;$('notice').className=error?'error':'success'}
async function api(path,body){const r=await fetch(path,body===undefined?{}:{method:'POST',
headers:{'Content-Type':'application/json','X-CIF-Token':TOKEN},body:JSON.stringify(body)});
const x=await r.json();if(r.status===401){location.assign('/auth/login');throw Error('请重新登录。')}
if(!r.ok)throw Error(x.error||'请求失败');return x}
function row(parent,values){const tr=document.createElement('tr');for(const v of values){const td=document.createElement('td');
if(v instanceof Node)td.append(v);else td.textContent=v??'—';tr.append(td)}$(parent).append(tr)}
function button(text,action){const b=document.createElement('button');b.textContent=text;b.onclick=async()=>{
b.disabled=true;try{await action()}catch(e){note(e.message,true)}finally{b.disabled=false}};return b}
function date(x){return x?x.replace('T',' ').replace('+00:00',''):'—'}
async function edit(id,body){await api('/api/admin/users/'+id,body);note('账号已更新。');await refresh()}
function renderUsers(){const key=$('search').value.toLowerCase();$('users').replaceChildren();
for(const u of users.filter(u=>u.username.toLowerCase().includes(key))){const quota=document.createElement('div');quota.className='stack';
const input=document.createElement('input');input.type='number';input.min=0;input.max=1000;input.value=u.daily_limit;
input.className='limit';input.setAttribute('aria-label',u.username+'每日配额');quota.append(input,
button('保存',()=>edit(u.id,{daily_limit:Number(input.value)})));
const actions=document.createElement('div');actions.className='stack';if(u.role!=='admin')actions.append(button(u.active?'停用':'启用',async()=>{
if(confirm('确认'+(u.active?'停用':'启用')+'账号 '+u.username+'？'))await edit(u.id,{active:!u.active})}));
actions.append(button('重置密码',async()=>{resetId=u.id;$('reset-name').textContent=u.username;
$('reset-password').value='';$('reset-card').hidden=false;$('reset-card').scrollIntoView({block:'center'});$('reset-password').focus()}));
row('users',[u.username,(u.role==='admin'?'管理员':'用户')+' / '+(u.active?'启用':'停用'),quota,u.job_count,date(u.created_at),date(u.last_login),actions])}}
async function jobs(){const x=await api(ADMIN?'/api/admin/jobs':'/api/jobs');$('jobs').replaceChildren();
for(const j of x.jobs){const actions=document.createElement('div');actions.className='stack';actions.append(button('查看',async()=>{
localStorage.setItem('cif-web-job',j.id);location.assign('/')}));if(!['completed','error','cancelled'].includes(j.status))
actions.append(button('终止',async()=>{if(confirm('确认终止任务？')){await api('/api/jobs/'+j.id+'/cancel',{});note('已请求终止。');await jobs()}}));
const status=j.status==='queued'?'排队第 '+(j.queue_position||'—')+' 位 · 等待 '+(j.wait_seconds||0)+' 秒':
({completed:'已结束',error:'失败 / 中断',cancelled:'已取消',running:'运行中',timeout_waiting:'等待选择'}[j.status]||j.status);
row('jobs',[j.id,j.owner||'本人',status,date(j.created_at),actions])}}
async function refresh(){const me=await api('/api/me');$('identity').textContent=me.user.username+' · '+(me.user.role==='admin'?'管理员':'普通用户');
if(ADMIN){users=(await api('/api/admin/users')).users;renderUsers();$('audit').replaceChildren();for(const a of (await api('/api/admin/audit')).records)
row('audit',[date(a.created_at),a.actor,a.target,{register:'注册',edit_user:'修改账号',change_password:'修改密码',cancel_job:'终止任务',reply_feedback:'回复反馈'}[a.action]||a.action,a.detail]);await feedback()}await jobs()}
async function feedback(){const x=await api('/api/admin/feedback');$('admin-feedback').replaceChildren();
if(!x.feedback.length){$('admin-feedback').textContent='暂无用户反馈。';return}
for(const f of x.feedback){const box=document.createElement('section');box.style.cssText='border-top:1px solid #e3e7ed;padding:18px 0';
for(const [tag,value] of [['h2','#'+f.id+' '+f.title],['p',f.owner+' · '+date(f.created_at)],['p',f.body]]){
const n=document.createElement(tag);n.textContent=value;n.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere';box.append(n)}
const status=document.createElement('select');status.setAttribute('aria-label','反馈 #'+f.id+' 状态');
for(const [value,label] of [['new','待处理'],['reviewed','处理中'],['resolved','已处理']]){const o=document.createElement('option');o.value=value;o.textContent=label;status.append(o)}status.value=f.status;
const reply=document.createElement('textarea');reply.value=f.reply;reply.maxLength=5000;reply.setAttribute('aria-label','反馈 #'+f.id+' 回复');
reply.placeholder='回复用户';reply.style.cssText='display:block;width:100%;min-height:90px;margin:10px 0;font:inherit;border:1px solid #d4dce6;border-radius:7px;padding:10px';
box.append(status,reply,button('保存回复',async()=>{await api('/api/admin/feedback/'+f.id,{status:status.value,reply:reply.value});note('反馈已更新。')}));$('admin-feedback').append(box)}}
$('feedback-refresh').onclick=()=>feedback().catch(e=>note(e.message,true));
$('search').oninput=renderUsers;$('refresh').onclick=()=>refresh().catch(e=>note(e.message,true));
$('jobs-refresh').onclick=()=>jobs().catch(e=>note(e.message,true));$('reset-cancel').onclick=()=>{$('reset-card').hidden=true;$('reset-password').value=''};
$('reset-form').onsubmit=async e=>{e.preventDefault();const b=e.submitter;b.disabled=true;try{await edit(resetId,{password:$('reset-password').value});
$('reset-card').hidden=true;$('reset-password').value=''}catch(e){note(e.message,true)}finally{b.disabled=false}};
$('password-form').onsubmit=async e=>{e.preventDefault();if($('new-password').value!==$('confirm-password').value){note('两次新密码不一致。',true);return}
const b=e.submitter;b.disabled=true;try{await api('/api/account/password',{old_password:$('old-password').value,new_password:$('new-password').value});
location.assign('/auth/login')}catch(e){note(e.message,true)}finally{b.disabled=false}};
if(ADMIN){$('title').textContent='管理后台';$('personal').hidden=true;$('management').hidden=false;$('audit-card').hidden=false;$('jobs-title').textContent='全站任务'}
refresh().catch(e=>note(e.message,true));
setInterval(()=>{if(!document.hidden)jobs().catch(e=>note(e.message,true))},10000);
</script></body></html>'''


def account_page(token, admin=False, user=None):
    return PAGE.replace('__STYLE__', STYLE + NAV_STYLE).replace('<!--SIDEBAR-->',
        sidebar(token, user, authenticated=True, selected='admin' if admin else 'account')).replace('__TOKEN__', token).replace(
        '__ADMIN__', 'true' if admin else 'false').encode('utf-8')
