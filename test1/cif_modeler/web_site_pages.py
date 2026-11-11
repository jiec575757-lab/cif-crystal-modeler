"""Small help and feedback pages sharing the modeling navigation."""
from .web_navigation import sidebar, NAV_STYLE
from .web_account_pages import STYLE


def _page(token, user, title, selected, content, script='', *, authenticated=False):
    nav = sidebar(token, user, authenticated=authenticated, selected=selected)
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · CIF Modeler</title>'
            f'<style>{STYLE}{NAV_STYLE}textarea,select{{font:inherit;max-width:100%;border:1px solid #d4dce6;'
            'border-radius:7px;padding:9px 12px}textarea{width:100%;min-height:160px;resize:vertical}'
            '.feedback-body{white-space:pre-wrap;overflow-wrap:anywhere}.feedback-card h2{overflow-wrap:anywhere}'
            '</style></head><body><div class="shell">' + nav + '<main><h1>' + title + '</h1>' + content +
            '</main></div><script>' + script.replace('__TOKEN__', token) + '</script></body></html>').encode('utf-8')


def information_page(token, user=None, *, authenticated=False):
    return _page(token, user, '网站说明', 'help', '''
<div class="card"><h2>开始建模</h2><ol>
<li>选择“文本建模”，粘贴中文或英文结构描述，或导入 TXT；也可以选择“关键词建模”逐项填写。</li>
<li>点击“读取并检查”，核对化学式、空间群、配位与缺失信息。</li>
<li>点击“生成 CIF”。服务器忙时任务自动排队，轮到后开始运行，无须保持网页打开。</li>
<li>在结果中查看晶体图、完整 CIF 和报告，下载需要的文件。“我的账号”可恢复任务与结果。</li></ol></div>
<div class="card"><h2>建议提供的信息</h2><p>化学式为必需项。已知时请提供空间群编号或符号、结构原型、局部配位、
多面体连接方式、晶格参数与晶胞角、Z、不等价位点与 Wyckoff 位置、分数坐标、占位率和键长范围。</p>
<p>例如：NaCl is rock-salt structured and crystallizes in the cubic Fm-3m space group (No. 225).
Na is bonded to six Cl atoms in an octahedron. a=b=c=5.64 Å.</p></div>
<div class="card"><h2>任务排队</h2><p>全站同时运行 1 个建模任务，其余按提交顺序等待。最多容纳 50 个等待任务，
每个账号最多同时保留 3 个未完成任务。等待期间可取消，取消后不会启动计算。</p>
<p>关闭网页不取消任务。
服务重启后恢复尚未运行的排队任务；已运行的任务会标记中断，已有文件保留。</p>
<p>运行达到 1800 秒会提示继续或终止，请在任务页处理；超时任务仍占用运行位置。</p></div>
<div class="card"><h2>怎样理解结果</h2><p>已结束只表示任务运行结束。请核对报告中的验收状态、假设和未满足条件。
初步几何与组成候补不能视为可靠预测，也不能据此证明物理稳定性。</p>
<p>普通用户仅能查看自己的任务与反馈。管理员可以查看全站任务和反馈，管理账号并处理问题。</p></div>''', authenticated=authenticated)


def feedback_page(token, user):
    return _page(token, user, '用户反馈', 'feedback', '''
<p class="muted">提交使用问题或改进建议，可在下方查看处理状态和管理员回复。</p>
<p id="notice" role="status"></p><div class="card"><h2>提交反馈</h2><form id="feedback-form">
<label for="feedback-title">标题</label><input id="feedback-title" maxlength="120" required style="width:100%">
<label for="feedback-body">问题描述</label><textarea id="feedback-body" maxlength="5000" required
placeholder="请说明输入描述、出现的问题和预期结果；有相关任务时可粘贴任务编号。"></textarea>
<p class="note">每天最多提交 5 条。请勿填写密码、API 密钥或身份证件信息。</p>
<button class="primary" id="send-feedback">提交反馈</button></form></div>
<div class="actions"><h2>我的反馈</h2><button id="refresh-feedback">刷新</button></div><div id="feedback-list"></div>''', '''
const TOKEN='__TOKEN__',$=id=>document.getElementById(id);
async function api(path,body){const r=await fetch(path,body===undefined?{}:{method:'POST',headers:{
'Content-Type':'application/json','X-CIF-Token':TOKEN},body:JSON.stringify(body)});const x=await r.json();
if(r.status===401){location.assign('/auth/login');throw Error('请重新登录。')}if(!r.ok)throw Error(x.error);return x}
function note(t,error=false){$('notice').textContent=t;$('notice').className=error?'error':'success'}
function text(parent,tag,value,cls=''){const n=document.createElement(tag);n.textContent=value;n.className=cls;parent.append(n)}
async function refresh(){const x=await api('/api/feedback');$('feedback-list').replaceChildren();
if(!x.feedback.length)text($('feedback-list'),'p','暂时没有反馈。','muted');
for(const f of x.feedback){const card=document.createElement('section');card.className='card feedback-card';
text(card,'h2','#'+f.id+' '+f.title);text(card,'p',({new:'待处理',reviewed:'处理中',resolved:'已处理'}[f.status]||f.status)+
' · '+f.created_at,'note');text(card,'p',f.body,'feedback-body');if(f.reply){text(card,'strong','管理员回复');text(card,'p',f.reply,'feedback-body')}
$('feedback-list').append(card)}}
$('feedback-form').onsubmit=async e=>{e.preventDefault();$('send-feedback').disabled=true;try{
await api('/api/feedback',{title:$('feedback-title').value,body:$('feedback-body').value});
$('feedback-form').reset();note('反馈已提交。');await refresh()}catch(e){note(e.message,true)}finally{$('send-feedback').disabled=false}};
$('refresh-feedback').onclick=()=>refresh().catch(e=>note(e.message,true));refresh().catch(e=>note(e.message,true));
''', authenticated=True)
