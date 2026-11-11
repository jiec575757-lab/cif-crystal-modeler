"""Shared navigation for modeling, accounts, help and feedback."""
import html


NAV_STYLE = '''
.shell{display:grid;grid-template-columns:215px minmax(0,1fr);min-height:100vh}
aside{padding:29px 20px;background:#f0f2f5;border-right:1px solid #e3e7ed}
aside .brand{font-size:18px;font-weight:650;line-height:1.6;letter-spacing:.4px}
aside .brand small{display:block;font-size:11px;color:#687585;font-weight:400;letter-spacing:1px;margin-top:2px}
.nav{margin-top:34px}.nav a,.nav button{display:block;width:100%;text-align:left;margin:7px 0;
background:transparent;border:1px solid transparent;border-radius:8px;padding:9px 14px;
font:inherit;line-height:1.5;color:#344254;text-decoration:none;cursor:pointer}
.nav a:hover,.nav button:hover{background:#e7ebf1}.nav .selected{background:white;
border-color:#e0e5eb;box-shadow:0 2px 6px #172e4807;color:#245fbc}
.nav-divider{height:1px;background:#dfe4eb;margin:18px 0}
.aside-note{margin-top:28px;line-height:1.8;font-size:12px;color:#687585;overflow-wrap:anywhere}
.aside-account{margin-top:28px;font-size:12px;color:#687585}.aside-account form{margin-top:8px}
.aside-account button{background:transparent;border:0;padding:4px 0;font:inherit;color:#687585;cursor:pointer}
.shell>main{min-width:0;width:100%;max-width:1230px;margin:0 auto;padding:32px 32px 70px}
@media(max-width:1000px){.shell{grid-template-columns:175px minmax(0,1fr)}.shell>main{padding:25px 20px}}
@media(max-width:650px){.shell{display:block}aside{padding:15px 16px;border-right:0;border-bottom:1px solid #e3e7ed}
aside .brand small,.aside-note,.nav-divider{display:none}.nav{display:flex;flex-wrap:wrap;gap:5px;margin-top:10px}
.nav a,.nav button{width:auto;margin:0;padding:8px 10px}.aside-account{margin-top:8px;display:flex;gap:14px;align-items:center}
.aside-account form{margin:0}.shell>main{padding:20px 12px 40px}}
'''


def sidebar(token, user=None, *, authenticated=False, selected='text', home=False):
    parts = ['<aside><div class="brand">CIF Modeler<small>CRYSTAL STRUCTURE WORKSPACE</small></div>',
             '<nav class="nav" aria-label="主要功能">']
    entries = [('text', '文本建模', '/#text'), ('keywords', '关键词建模', '/#keywords'),
               ('help', '网站说明', '/help')]
    if user:
        entries += [('feedback', '用户反馈', '/feedback'), ('account', '我的账号', '/account')]
        if user['role'] == 'admin':
            entries.append(('admin', '管理后台', '/admin'))
    for key, label, href in entries:
        cls = ' class="selected" aria-current="page"' if key == selected else ''
        if home and key in {'text', 'keywords'}:
            parts.append(f'<button id="mode-{key}"{cls}>{label}</button>')
        else:
            parts.append(f'<a href="{href}"{cls}>{label}</a>')
    parts.append('</nav>')
    if authenticated:
        name = html.escape(user['username']) if user else '已登录'
        parts.append(f'<div class="aside-account"><span>{name}</span><form method="post" action="/auth/logout">'
                     f'<input type="hidden" name="token" value="{html.escape(token, quote=True)}">'
                     '<button type="submit">退出登录</button></form></div>')
    parts.append('<div class="aside-note">' + ('服务器运行 · 文件保存在服务器' if authenticated else
                 '本地运行 · 文件保存在本机') + '<br>结果状态与假设会保留在报告中。</div></aside>')
    return ''.join(parts)
