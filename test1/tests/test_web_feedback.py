"""Feedback privacy, administrative replies and consistent sidebar routes."""
from test_web_accounts import site, call, register, login


def test_feedback_ownership_reply_and_persistence(site):
    alice, bob, admin = register(site, 'alice'), register(site, 'bobby'), login(site)
    content = {'title': '排队界面建议', 'body': '<script>alert(1)</script> 请增加进度说明。'}
    assert call(site, '/api/feedback', cookie=alice, body={'title':'', 'body':'x'})[0] == 400
    code, _, response = call(site, '/api/feedback', cookie=alice, body=content)
    assert code == 201
    feedback_id = response['id']
    assert call(site, '/api/feedback', cookie=bob)[2]['feedback'] == []
    mine = call(site, '/api/feedback', cookie=alice)[2]['feedback']
    assert len(mine) == 1 and mine[0]['body'] == content['body']
    path = '/api/admin/feedback/'+str(feedback_id)
    assert call(site, '/api/admin/feedback', cookie=alice)[0] == 403
    assert call(site, path, cookie=alice, body={'status':'resolved','reply':'答复'})[0] == 403
    assert call(site, path, cookie=admin, body={'status':'invalid'})[0] == 400
    assert call(site, path, cookie=admin, body={'status':'reviewed','reply':'已收到，将检查。'})[0] == 200
    row = call(site, '/api/feedback', cookie=alice)[2]['feedback'][0]
    assert row['reply'] == '已收到，将检查。' and row['status'] == 'reviewed'
    assert call(site, '/api/admin/feedback', cookie=admin)[2]['feedback'][0]['owner'] == 'alice'
    assert site.auth.database.exists()
    for _ in range(4):
        assert call(site, '/api/feedback', cookie=alice, body=content)[0] == 201
    assert call(site, '/api/feedback', cookie=alice, body=content)[0] == 429


def test_shared_navigation_role_visibility(site):
    alice, admin = register(site, 'alice'), login(site)
    for path in ('/','/help','/feedback','/account'):
        code, _, page = call(site, path, cookie=alice)
        assert code == 200
        assert '主要功能'.encode() in page
        assert b'href="/feedback"' in page and b'href="/account"' in page
        assert b'href="/admin"' not in page
    for path in ('/','/help','/feedback','/account','/admin'):
        page = call(site, path, cookie=admin)[2]
        assert b'href="/admin"' in page
        assert b'<!--SIDEBAR-->' not in page
    assert call(site, '/help')[0] == 303
    assert call(site, '/api/feedback')[0] == 401
