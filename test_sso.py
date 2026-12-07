import os,time,hashlib,base64,tempfile
access_tmp=tempfile.TemporaryDirectory()
os.environ['LINE_ADMIN_ACCESS_DB']=access_tmp.name+'/access.sqlite3'
from unittest.mock import patch
from urllib.parse import urlparse,parse_qs
from fastapi.testclient import TestClient
os.environ.update(LINE_CHANNEL_ID='1234567890',LINE_CHANNEL_SECRET='fictional-test-secret',LINE_ADMIN_USER_IDS='U'+'1'*32,PUBLIC_BASE_URL='https://koc.beybey.app')
import app,line_auth
with TestClient(app.app,base_url='https://koc.beybey.app') as c:
 assert c.get('/api/admin/list').status_code==401
 def begin(invite=''):
  start=c.get('/auth/line',params={'invite':invite} if invite else {},follow_redirects=False)
  assert start.status_code==302
  dest=urlparse(start.headers['location']);params=parse_qs(dest.query)
  assert dest.netloc=='access.line.me' and dest.path=='/oauth2/v2.1/authorize'
  assert params['redirect_uri']==['https://koc.beybey.app/auth/line/callback']
  assert params['client_id']==['1234567890']
  return params
 def mock_line(params,uid,wrong_nonce=False):
  def call(path,fields):
   if path.endswith('/token'):
    assert fields['code']=='fake' and fields['redirect_uri']==params['redirect_uri'][0]
    challenge=base64.urlsafe_b64encode(hashlib.sha256(fields['code_verifier'].encode()).digest()).decode().rstrip('=')
    assert challenge==params['code_challenge'][0]
    return {'id_token':'fictional-token'}
   assert path.endswith('/verify') and fields['nonce']==params['nonce'][0]
   return {'sub':uid,'aud':'1234567890','iss':'https://access.line.me','nonce':'wrong' if wrong_nonce else params['nonce'][0],'exp':int(time.time())+60}
  return call
 p=begin();state=p['state'][0]
 assert c.get('/auth/line/callback',params={'state':'invalid','code':'fake'}).status_code==400
 with patch.object(line_auth,'post_line',side_effect=mock_line(p,'U'+'1'*32)):
  assert c.get('/auth/line/callback',params={'state':state,'code':'fake'},follow_redirects=False).status_code==303
 assert c.get('/api/admin/list').status_code==200
 assert c.get('/auth/line/callback',params={'state':state,'code':'fake'},follow_redirects=False).status_code==400
 c.post('/auth/logout',headers={'X-KOC-Request':'1'},follow_redirects=False)
 assert c.get('/api/admin/list').status_code==401
 p=begin()
 with patch.object(line_auth,'post_line',side_effect=mock_line(p,'U'+'2'*32)):
  assert c.get('/auth/line/callback',params={'state':p['state'][0],'code':'fake'},follow_redirects=False).status_code==403
 p=begin()
 with patch.object(line_auth,'post_line',side_effect=mock_line(p,'U'+'1'*32,True)):
  assert c.get('/auth/line/callback',params={'state':p['state'][0],'code':'fake'},follow_redirects=False).status_code==401
 assert c.get('/api/admin/list').status_code==401
 print('PASS: direct LINE Login, PKCE, nonce, one-use state, administrator allowlist and logout')

 # Owner creates an invitation. A second browser redeems it via verified LINE.
 p=begin()
 with patch.object(line_auth,'post_line',side_effect=mock_line(p,'U'+'1'*32)):
  assert c.get('/auth/line/callback',params={'state':p['state'][0],'code':'fake'},follow_redirects=False).status_code==303
 h={'X-KOC-Request':'1'}
 assert c.post('/auth/access/invitations',json={'label':'Test colleague'}).status_code==403
 invite=c.post('/auth/access/invitations',headers=h,json={'label':'Test colleague'});assert invite.status_code==200,invite.text
 token=parse_qs(urlparse(invite.json()['url']).query)['invite'][0]
 owner_cookies=dict(c.cookies)
 c.cookies.clear()
 p=begin(token)
 with patch.object(line_auth,'post_line',side_effect=mock_line(p,'U'+'2'*32)):
  assert c.get('/auth/line/callback',params={'state':p['state'][0],'code':'fake'},follow_redirects=False).status_code==303
 assert c.get('/api/admin/list').status_code==200
 assert c.get('/auth/access').json()=={'owner':False}
 annual=c.get('/api/admin/tax-rules');assert annual.status_code==200
 assert c.post('/api/admin/tax-rules/2026',headers=h,json=annual.json()['rules']['2026']).status_code==403
 assert c.post('/auth/access/invitations',headers=h,json={'label':'Unauthorized'}).status_code==403
 assert c.get('/auth/line',params={'invite':token},follow_redirects=False).status_code==410
 member_cookies=dict(c.cookies)
 c.cookies.clear();c.cookies.update(owner_cookies)
 data=c.get('/auth/access').json();assert len(data['members'])==1 and not data['invitations']
 assert c.delete('/auth/access/members/'+data['members'][0]['id'],headers=h).status_code==200
 assert c.get('/auth/access').json()['members']==[]
 c.cookies.clear();c.cookies.update(member_cookies)
 assert c.get('/api/admin/list').status_code==401
 c.cookies.clear();c.cookies.update(owner_cookies)
 invite=c.post('/auth/access/invitations',headers=h,json={'label':'Cancelled'}).json()
 token=parse_qs(urlparse(invite['url']).query)['invite'][0]
 key=c.get('/auth/access').json()['invitations'][0]['id']
 assert c.delete('/auth/access/invitations/'+key,headers=h).status_code==200
 assert c.get('/auth/line',params={'invite':token},follow_redirects=False).status_code==410
 print('PASS: invite, single use, member restrictions, revoke session and cancel')
