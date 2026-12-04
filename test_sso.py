import os,time
from unittest.mock import patch
from urllib.parse import urlparse,parse_qs
from fastapi.testclient import TestClient
os.environ.update(LINE_ADMIN_USER_IDS='U'+'1'*32,PUBLIC_BASE_URL='https://koc.beybey.app')
import app,line_auth
with TestClient(app.app,base_url='https://koc.beybey.app') as c:
 assert c.get('/api/admin/list').status_code==401
 start=c.get('/auth/line',follow_redirects=False)
 assert start.status_code==302
 dest=urlparse(start.headers['location']);params=parse_qs(dest.query)
 assert dest.netloc=='liaoliao-open.yihanhsu123.workers.dev' and dest.path=='/auth/koc/start'
 state=params['state'][0]
 assert c.get('/auth/line/callback',params={'state':'invalid','grant':'fake'}).status_code==400
 def claims(fields):
  assert fields['state']==state and fields['grant']=='fake'
  import hashlib,base64
  challenge=base64.urlsafe_b64encode(hashlib.sha256(fields['verifier'].encode()).digest()).decode().rstrip('=')
  assert challenge==params['challenge'][0]
  return {'sub':'U'+'1'*32,'aud':'https://koc.beybey.app','state':state,'exp':int(time.time())+60}
 with patch.object(line_auth,'post_broker',side_effect=claims):
  assert c.get('/auth/line/callback',params={'state':state,'grant':'fake'},follow_redirects=False).status_code==303
 assert c.get('/api/admin/list').status_code==200
 assert c.get('/auth/line/callback',params={'state':state,'grant':'fake'},follow_redirects=False).status_code==400
 c.post('/auth/logout',headers={'X-KOC-Request':'1'},follow_redirects=False)
 assert c.get('/api/admin/list').status_code==401
 next=c.get('/auth/line',follow_redirects=False)
 st=parse_qs(urlparse(next.headers['location']).query)['state'][0]
 with patch.object(line_auth,'post_broker',return_value={'sub':'U'+'2'*32,'aud':'https://koc.beybey.app','state':st,'exp':int(time.time())+60}):
  assert c.get('/auth/line/callback',params={'state':st,'grant':'fake'},follow_redirects=False).status_code==403
 assert c.get('/api/admin/list').status_code==401
 print('PASS: shared login callback, PKCE, one-use state, administrator allowlist and logout')
