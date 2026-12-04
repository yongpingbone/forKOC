import os,time,hashlib,base64
from unittest.mock import patch
from urllib.parse import urlparse,parse_qs
from fastapi.testclient import TestClient
os.environ.update(LINE_CHANNEL_ID='1234567890',LINE_CHANNEL_SECRET='fictional-test-secret',LINE_ADMIN_USER_IDS='U'+'1'*32,PUBLIC_BASE_URL='https://koc.beybey.app')
import app,line_auth
with TestClient(app.app,base_url='https://koc.beybey.app') as c:
 assert c.get('/api/admin/list').status_code==401
 def begin():
  start=c.get('/auth/line',follow_redirects=False)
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
