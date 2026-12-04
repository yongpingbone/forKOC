"""LINE Login authorization code flow. No password or persistent session storage."""
import os, re, time, secrets, hashlib, base64, threading, json
from urllib.parse import urlencode, urlsplit
from urllib.request import Request as URLRequest, urlopen
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import RedirectResponse, HTMLResponse

router=APIRouter()
BROKER="https://liaoliao-open.yihanhsu123.workers.dev"
ORIGIN=os.getenv('PUBLIC_BASE_URL','https://koc.beybey.app').strip().rstrip('/')
ALLOWED={x.strip() for x in os.getenv('LINE_ADMIN_USER_IDS','').split(',') if x.strip()}
COOKIE='__Host-forkoc_session'
STATE_COOKIE='__Host-forkoc_state'
LOCK=threading.RLock()
PENDING={}
SESSIONS={}
SESSION_TTL=8*3600

def configured():
    u=urlsplit(ORIGIN)
    return bool(ALLOWED and all(re.fullmatch(r'U[0-9a-fA-F]{32}',x) for x in ALLOWED) and u.scheme=='https' and u.hostname and not u.username and not u.password and not u.path and not u.query and not u.fragment)

def cleanup():
    now=time.time()
    with LOCK:
        for store in (PENDING,SESSIONS):
            for k,v in list(store.items()):
                if v[-1]<=now:store.pop(k,None)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def auth(req):
    cleanup()
    token=req.cookies.get(COOKIE,'')
    with LOCK:
        row=SESSIONS.get(digest(token)) if token else None
    if not configured() or not row or row[0] not in ALLOWED:
        raise HTTPException(401,'請使用已授權的 LINE 帳號登入')
    return row[0]

def cookie(resp,name,value,max_age):
    resp.set_cookie(name,value,max_age=max_age,secure=True,httponly=True,samesite='lax',path='/')
    return resp

def clear(resp,name):
    resp.delete_cookie(name,path='/',secure=True,httponly=True,samesite='lax')

def login_page():
    if not configured():
        return HTMLResponse('<meta charset="utf-8"><h2>LINE Login 尚未設定</h2><p>請聯絡管理員。</p>',status_code=503)
    return HTMLResponse('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>forKOC 管理員登入</title><style>body{font:16px system-ui;background:#f3f5f7;color:#18344c;margin:0}main{max-width:360px;margin:12vh auto;background:white;border-radius:16px;padding:30px;text-align:center}a{display:block;background:#06c755;color:white;border-radius:8px;padding:14px;text-decoration:none;font-weight:600}</style><main><h1>forKOC</h1><p>僅限授權管理員登入</p><a href="/auth/line">使用 LINE 登入</a></main></html>')

@router.get('/auth/line')
def begin(req:Request):
    if not configured():return login_page()
    cleanup()
    state='koc_'+secrets.token_hex(32)
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with LOCK:
        if len(PENDING)>=500:raise HTTPException(429,'登入請求過多，請稍後重試')
        PENDING[digest(state)]=(verifier,time.time()+600)
    params={'state':state,'challenge':challenge}
    return cookie(RedirectResponse(BROKER+'/auth/koc/start?'+urlencode(params),status_code=302),STATE_COOKIE,state,600)

def post_broker(fields):
    req=URLRequest(BROKER+'/auth/koc/exchange',data=json.dumps(fields).encode(),headers={'Content-Type':'application/json','Accept':'application/json'},method='POST')
    with urlopen(req,timeout=15) as resp:
        if resp.geturl()!=BROKER+'/auth/koc/exchange':
            raise ValueError('unexpected broker URL')
        return json.loads(resp.read(65536))

@router.get('/auth/line/callback')
def callback(req:Request,grant:str='',state:str='',error:str=''):
    if not configured():return login_page()
    cleanup()
    saved=req.cookies.get(STATE_COOKIE,'')
    if not state or not saved or not secrets.compare_digest(state,saved):
        raise HTTPException(400,'登入驗證已失效，請重新登入')
    with LOCK:pending=PENDING.pop(digest(state),None)
    if not pending or error or not grant or len(grant)>4096:
        raise HTTPException(400,'登入未完成，請重新登入')
    verifier,expiry=pending
    try:
        claims=post_broker({'grant':grant,'state':state,'verifier':verifier})
        if claims.get('aud')!=ORIGIN or claims.get('state')!=state or int(claims.get('exp',0))<=time.time():
            raise ValueError()
        uid=claims['sub']
    except Exception:
        raise HTTPException(401,'LINE 共用登入驗證失敗，請重新登入')
    if uid not in ALLOWED:
        resp=HTMLResponse('<meta charset="utf-8"><h2>此 LINE 帳號未獲管理員授權</h2><a href="/admin">返回</a>',status_code=403)
        clear(resp,STATE_COOKIE)
        return resp
    token=secrets.token_urlsafe(32)
    with LOCK:
        old=req.cookies.get(COOKIE,'')
        if old:SESSIONS.pop(digest(old),None)
        SESSIONS[digest(token)]=(uid,time.time()+SESSION_TTL)
    resp=RedirectResponse('/admin',status_code=303)
    clear(resp,STATE_COOKIE)
    return cookie(resp,COOKIE,token,SESSION_TTL)

@router.post('/auth/logout')
def logout(req:Request):
    auth(req)
    if req.headers.get('x-koc-request')!='1':raise HTTPException(403,'Invalid request')
    with LOCK:SESSIONS.pop(digest(req.cookies.get(COOKIE,'')),None)
    resp=RedirectResponse('/admin',status_code=303)
    clear(resp,COOKIE)
    return resp
