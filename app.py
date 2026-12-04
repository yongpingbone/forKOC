import os, sqlite3, secrets, hashlib, hmac, json, time, re, base64, io, html, zipfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, Response, JSONResponse
from contextlib import contextmanager, asynccontextmanager
import asyncio, threading
import fitz
from PIL import Image, ImageOps, UnidentifiedImageError
from line_auth import router as line_router, auth, login_page, cleanup as cleanup_login
Image.MAX_IMAGE_PIXELS=24_000_000
ROOT=Path(__file__).parent
RETENTION_SECONDS=int(os.getenv('PDF_RETENTION_SECONDS','86400'))
if not 60<=RETENTION_SECONDS<=604800: raise RuntimeError('PDF_RETENTION_SECONDS must be between 60 and 604800.')
LINK_TTL_SECONDS=48*3600
EXPIRED_CASE_RETENTION_SECONDS=7*86400
LOCK=threading.RLock()
DB=sqlite3.connect(':memory:',check_same_thread=False)
DB.row_factory=sqlite3.Row
DB.execute('PRAGMA temp_store=MEMORY')
DB.execute('PRAGMA secure_delete=ON')
DB.execute('CREATE TABLE invites (token TEXT PRIMARY KEY, link_hash TEXT NOT NULL UNIQUE, link_token TEXT, label TEXT NOT NULL, created INTEGER, expires INTEGER, submitted INTEGER, payload BLOB, case_data BLOB)')
DB.commit()

@contextmanager
def db():
 with LOCK, DB:
  t=int(time.time())
  DB.execute('UPDATE invites SET link_token=NULL WHERE submitted IS NULL AND expires<=? AND link_token IS NOT NULL',(t,))
  DB.execute('DELETE FROM invites WHERE (submitted IS NULL AND expires+?<=?) OR (submitted IS NOT NULL AND submitted+?<=?)',(EXPIRED_CASE_RETENTION_SECONDS,t,RETENTION_SECONDS,t))
  yield DB

async def cleanup_loop():
 while True:
  await asyncio.sleep(30)
  with db():pass
  cleanup_login()

@asynccontextmanager
async def lifespan(app):
 task=asyncio.create_task(cleanup_loop())
 try:yield
 finally:
  task.cancel()
  try:await task
  except asyncio.CancelledError:pass
  with LOCK, DB:DB.execute('DELETE FROM invites')

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
app.include_router(line_router)

def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def write_guard(req):
 if req.headers.get('x-koc-request')!='1':raise HTTPException(403,'Invalid request')

def get_invite(token):
 with db() as c: r=c.execute('SELECT * FROM invites WHERE link_hash=?',(digest(token),)).fetchone()
 if not r:raise HTTPException(410,'連結已失效，請聯絡管理員取得新連結')
 return r

def now():return int(time.time())

def taipei_date(t=None):
 d=datetime.fromtimestamp(t or now(),timezone(timedelta(hours=8)));return str(d.year-1911),str(d.month),str(d.day)

@app.middleware('http')
async def headers(request,call_next):
 resp=await call_next(request); resp.headers['Cache-Control']='no-store';resp.headers['Referrer-Policy']='no-referrer';resp.headers['X-Content-Type-Options']='nosniff';resp.headers['X-Frame-Options']='DENY';resp.headers['Content-Security-Policy']="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";return resp

@app.get('/health')
def health():return {'ok':True}
@app.get('/')
def home():return HTMLResponse('<meta charset=utf-8><h2>創作者合作建檔</h2><p>請使用管理員提供的專屬連結。</p><a href="/admin">管理後台</a>')
@app.get('/admin')
def admin(req:Request):
 try:auth(req)
 except HTTPException:return login_page()
 return HTMLResponse((ROOT/'admin.html').read_text())
@app.get('/fill/{token}')
def form(token:str):
 try:r=get_invite(token)
 except HTTPException as e:
  if e.status_code!=410:raise
  return HTMLResponse('<meta charset=utf-8><h2>連結已失效</h2><p>請聯絡管理員取得新的填寫連結。</p>',status_code=410)
 if r['submitted']:return HTMLResponse('<meta charset=utf-8><h2>資料已送出，謝謝！</h2>')
 if r['expires']<=now():return HTMLResponse('<meta charset=utf-8><h2>連結已失效</h2><p>請聯絡管理員取得新的填寫連結。</p>',status_code=410)
 return HTMLResponse((ROOT/'form.html').read_text())

@app.get('/api/case/{token}')
def case_info(token:str):
 r=get_invite(token)
 if r['submitted'] or r['expires']<=now():raise HTTPException(410,'連結已使用或失效')
 if not r['case_data']:raise HTTPException(409,'請管理員重新建立2027年合作案件')
 return {'case':json.loads(r['case_data']),'notices':notices(),'retention_seconds':RETENTION_SECONDS}
@app.get('/api/admin/list')
def listing(req:Request):
 auth(req)
 with db() as c: rows=c.execute('SELECT * FROM invites ORDER BY created DESC, rowid DESC').fetchall()
 t=now()
 return [{'id':r['token'],'label':r['label'],'created':r['created'],'expires':r['expires'],'submitted':r['submitted'],'status':'submitted' if r['submitted'] else 'expired' if r['expires']<=t else 'pending','path':'/fill/'+r['link_token'] if not r['submitted'] and r['expires']>t and r['link_token'] else None,'delete_at':r['submitted']+RETENTION_SECONDS if r['submitted'] else r['expires']+EXPIRED_CASE_RETENTION_SECONDS,'case':json.loads(r['case_data']) if r['case_data'] else None,'data':public_data(json.loads(r['payload'])) if r['payload'] else None} for r in rows]
@app.post('/api/admin/create')
async def create(req:Request):
 auth(req);write_guard(req); p=await req.json();label=str(p.get('label','')).strip()[:100]
 if not label:raise HTTPException(400,'請輸入創作者名稱')
 case={'reason':str(p.get('reason','')).strip(),'gross':p.get('gross')}
 for typ in ('person','company'):
  case[typ]=labor_values({'reason':case['reason'],'gross':case['gross'],'tax':p.get(typ+'_tax'),'nhi':p.get(typ+'_nhi')})
 case['gross']=case['person']['gross']
 token=secrets.token_urlsafe(32);case_id=secrets.token_hex(32);t=now()
 with db() as c:c.execute('INSERT INTO invites(token,link_hash,link_token,label,created,expires,case_data) VALUES(?,?,?,?,?,?,?)',(case_id,digest(token),token,label,t,t+LINK_TTL_SECONDS,json.dumps(case,ensure_ascii=False)))
 return {'id':case_id,'path':'/fill/'+token,'expires':t+LINK_TTL_SECONDS}

@app.post('/api/admin/{id}/renew')
def renew(id:str,req:Request):
 auth(req);write_guard(req)
 token=secrets.token_urlsafe(32);expires=now()+LINK_TTL_SECONDS
 with db() as c:
  row=c.execute('SELECT submitted,case_data FROM invites WHERE token=?',(id,)).fetchone()
  if not row:raise HTTPException(404,'案件已清除，請重新建立')
  if row['submitted']:raise HTTPException(409,'已填寫案件不可重新開放')
  if not row['case_data']:raise HTTPException(409,'案件資料不完整，請重新建立')
  c.execute('UPDATE invites SET link_hash=?,link_token=?,expires=? WHERE token=? AND submitted IS NULL',(digest(token),token,expires,id))
 return {'id':id,'path':'/fill/'+token,'expires':expires}
@app.delete('/api/admin/{id}')
def revoke(id:str,req:Request):
 auth(req);write_guard(req)
 with db() as c:c.execute('DELETE FROM invites WHERE token=?',(id,))
 return {'ok':True}

COMMON=['name','english','id','phone','registered','mailing','contact','landline','mobile','email','bank','branch','bank_code','account','account_name','payment']
COMPANY=['representative','website','established','capital','title','terms']
OPTIONAL=['performer_name','performer_id','performer_phone','performer_email','performer_address','english','landline','mobile','website','fax','bank_english','account_english','swift','postal','extension','terms','note']

def validate(p):
 if not isinstance(p,dict) or p.get('type') not in ('person','company'):raise HTTPException(400,'請選擇身分')
 typ=p['type']; fields=COMMON+COMPANY+OPTIONAL
 d={k:str(p.get(k,'')).strip() for k in fields};d['type']=typ
 if any(len(v)>200 or '\n' in v or '\r' in v for v in d.values()):raise HTTPException(400,'欄位過長或含換行')
 if typ=='person':
  d['contact']=d['name']
  for k in COMPANY:d[k]=''
 required=['name','id','phone','registered','mailing','postal','contact','email','bank','branch','bank_code','account','account_name','payment']
 if typ=='person':required+=['english']
 else:required+=['representative','established','capital','title','terms','performer_name','performer_id','performer_phone','performer_email','performer_address']
 if any(not d[k] for k in required):raise HTTPException(400,'請填寫必填欄位')
 if not re.fullmatch(r'(?:[0-9]{3}|[0-9]{5}|[0-9]{6})',d['postal']):raise HTTPException(400,'郵遞區號請輸入3、5或6位數字')
 if not(d['mobile'] or d['landline']):raise HTTPException(400,'聯絡市話及行動電話至少填寫一項')
 if typ=='person' and not re.fullmatch(r'[A-Z][12]\d{8}',d['id'].upper()):raise HTTPException(400,'身分證格式錯誤')
 if typ=='company' and (not re.fullmatch(r'[A-Z][12]\d{8}',d['performer_id'].upper()) or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',d['performer_email'])):raise HTTPException(400,'表演人身分證或Email格式錯誤')
 if typ=='company' and not re.fullmatch(r'\d{8}',d['id']):raise HTTPException(400,'統一編號須為八碼')
 if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',d['email']):raise HTTPException(400,'Email 格式錯誤')
 if not re.fullmatch(r'\d{3}(?:\d{4})?',d['bank_code']):raise HTTPException(400,'銀行代碼須為三碼或七碼')
 if not re.fullmatch(r'\d{5,20}',d['account']):raise HTTPException(400,'銀行帳號請輸入數字，不含空格或符號')
 if d['payment']!='匯款':raise HTTPException(400,'本線上流程的勞報單為銀行轉帳；支票案件請聯絡財務另行辦理')
 if typ=='company' and not re.fullmatch(r'\d{1,3}',d['terms']):raise HTTPException(400,'月結天數請輸入數字')
 if p.get('consent') is not True or p.get('labor_consent') is not True or p.get('remit_consent') is not True or p.get('sign_consent') is not True:raise HTTPException(400,'請確認資料及個資告知')
 return d

PHOTO_KEYS=('id_front','id_back','passbook')
EXTRA_KEYS=('registration','union_proof','company_stamp','representative_stamp','invoice_stamp')
def public_data(d):
 return {**{k:v for k,v in d.items() if k not in ('photos','signature','pdfs')},'attachments':list(d.get('photos',{}))}

def normalize_photo(value):
 if not isinstance(value,str) or len(value)>8_000_000:raise HTTPException(400,'照片大小不得超過 6 MB')
 try:
  raw=base64.b64decode(value,validate=True)
  if len(raw)>6_000_000:raise ValueError()
  with Image.open(io.BytesIO(raw)) as im:
   if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>24_000_000:raise ValueError()
   im=ImageOps.exif_transpose(im).convert('RGB');im.thumbnail((2200,2200))
   f=io.BytesIO();im.save(f,format='JPEG',quality=90,optimize=True)
   return base64.b64encode(f.getvalue()).decode('ascii')
 except (ValueError,OSError,Image.DecompressionBombError,UnidentifiedImageError):raise HTTPException(400,'照片格式錯誤，請上傳 JPG、PNG 或 WebP')

async def bounded_json(req,limit=70_000_000):
 buf=bytearray()
 async for chunk in req.stream():
  buf.extend(chunk)
  if len(buf)>limit:raise HTTPException(413,'上傳資料過大')
 try:return json.loads(buf)
 except (ValueError,UnicodeError):raise HTTPException(400,'資料格式錯誤')

@app.post('/api/fill/{token}')
async def submit(token:str,req:Request):
 write_guard(req);r=get_invite(token)
 if r['submitted'] or r['expires']<=now():raise HTTPException(410,'連結已使用或失效')
 p=await bounded_json(req);d=validate(p)
 photos=p.get('photos',{})
 if not isinstance(photos,dict):raise HTTPException(400,'附件格式錯誤')
 required=PHOTO_KEYS+('registration',) if d['type']=='company' else PHOTO_KEYS
 if any(not photos.get(k) for k in required):raise HTTPException(400,'請上傳所有必要證明照片')
 allowed=PHOTO_KEYS+EXTRA_KEYS if d['type']=='company' else PHOTO_KEYS+('union_proof',)
 d['photos']={k:normalize_photo(photos[k]) for k in allowed if photos.get(k)}
 d['signature']=normalize_photo(p.get('signature',''))
 with Image.open(io.BytesIO(base64.b64decode(d['signature']))) as im:
  hist=im.convert('L').histogram()
  if sum(hist[:180])<30:raise HTTPException(400,'請親筆簽名')
 d['consent']=True;d['labor_consent']=True;d['remit_consent']=True;d['sign_consent']=True
 d['template_sha256']={name:hashlib.sha256((ROOT/'templates'/f'{name}.pdf').read_bytes()).hexdigest() for name in ('supplier','remittance','labor_company' if d['type']=='company' else 'labor_person')}
 if not r['case_data']:raise HTTPException(409,'請重新建立案件')
 case=json.loads(r['case_data']);d['case']=case[d['type']];d['signed_at']=now()
 d['pdfs']={}
 try:
  for k in ('supplier','remittance','both'):d['pdfs'][k]=base64.b64encode(generate(d,d['signed_at'],k)).decode()
  d['pdfs']['labor']=base64.b64encode(generate_labor(d,d['case'])).decode()
 except ValueError as e:raise HTTPException(422,str(e))
 with db() as c:
  cur=c.execute('UPDATE invites SET payload=?,submitted=?,link_token=NULL WHERE link_hash=? AND submitted IS NULL AND expires>?',(json.dumps(d,ensure_ascii=False),now(),digest(token),now()))
  if cur.rowcount!=1:raise HTTPException(409,'連結已使用或過期')
 return {'ok':True}

FONT=fitz.Font('china-t')
def stamp(p,txt,x,y,w,h=18,fs=10):
 txt=str(txt or '')
 if not txt:return
 ascii_only=txt.isascii()
 f=fitz.Font('helv') if ascii_only else FONT
 s=min(fs,w/max(f.text_length(txt,1) if ascii_only else len(txt),1))
 if s<5:raise ValueError('欄位文字過長，無法完整置入原表格：')
 p.insert_text((x,y+(h+s)/2-2),txt,fontname='helv' if ascii_only else 'china-t',fontsize=s,color=(0,0,0))

def mark(p,x,y):
 p.draw_line((x,y+3),(x+2,y+6),color=(0,0,0),width=1.1);p.draw_line((x+2,y+6),(x+7,y-1),color=(0,0,0),width=1.1)

def generate(d,t,kind='both'):
 out=fitz.open();yr,mo,day=taipei_date(t)
 if kind in ('supplier','both'):
  src=fitz.open(ROOT/'templates/supplier.pdf');p=src[0]
  def s(k,x,y,w,h=23):stamp(p,d.get(k,''),x,y,w,h)
  for k,y in [('name',117),('english',140),('registered',210),('mailing',233),('website',257),('email',349)]:s(k,146,y,410)
  for k,y in [('id',163),('phone',187),('established',280),('contact',303),('landline',326),('bank',373),('bank_code',396)]:s(k,146,y,148)
  for k,y in [('representative',163),('fax',187),('capital',280),('title',303),('mobile',326),('branch',373),('account',396)]:s(k,408,y,149)
  p.draw_rect(fitz.Rect(412,99,488,114),color=None,fill=(1,1,1),overlay=True)
  stamp(p,f'{yr} / {mo} / {day}',414,98,72,14,10)
  mark(p,148 if d['payment']=='支票' else 189,428)
  if d.get('terms'):stamp(p,d['terms'],433,420,23,22)
  s('note',146,443,410,25)
  if d['type']=='person' and d.get('signature'):image_at(p,d['signature'],(48,518,205,578))
  elif d['type']=='company':
   for k,x in [('company_stamp',48),('representative_stamp',180),('invoice_stamp',312)]:
    if d.get('photos',{}).get(k):image_at(p,d['photos'][k],(x,518,x+120,580))
  out.insert_pdf(src);src.close()
 if kind in ('remittance','both'):
  src=fitz.open(ROOT/'templates/remittance.pdf');p=src[0]
  def s(k,x,y,w,h=23):stamp(p,d.get(k,''),x,y,w,h)
  mark(p,60,89)
  p.draw_rect(fitz.Rect(290.2,84,399,100),color=None,fill=(1,1,1),overlay=True)
  stamp(p,yr,292,82,18,19,9);stamp(p,'年',310,82,11,19,9);stamp(p,mo,323,82,12,19,9);stamp(p,'月',336,82,11,19,9);stamp(p,day,350,82,12,19,9);stamp(p,'日',364,82,11,19,9)
  s('name',247,102,137,28);s('id',454,102,96,28)
  s('representative',102,130,63,27);s('contact',215,130,39,27)
  s('mobile' if d.get('mobile') else 'phone',260,141,159,15);s('fax',455,130,95,27)
  s('email',119,185,430,23);s('mailing',170,208,379,27)
  stamp(p,'TWD',373,235,175,17,9)
  s('account_name',134,253,414,26);s('account_english',134,280,414,24)
  stamp(p,' '.join([d['bank'],d['branch']]),164,304,382,23)
  s('bank_english',164,328,382,23)
  # Original placeholder squares are preserved underneath; cover only their interior for the bank code.
  p.draw_rect(fitz.Rect(119,356,186,374),color=None,fill=(1,1,1),overlay=True)
  s('bank_code',120,352,66,25);s('swift',382,352,166,25)
  s('account',111,377,437,26)
  if d.get('postal'):stamp(p,d['postal'],124,210,43,22,8)
  if d['type']=='person' and d.get('signature'):image_at(p,d['signature'],(235,565,375,670))
  elif d['type']=='company':
   for k,x in [('company_stamp',65),('representative_stamp',232),('invoice_stamp',398)]:
    if d.get('photos',{}).get(k):image_at(p,d['photos'][k],(x,562,x+145,680))
  out.insert_pdf(src);src.close()
 result=out.tobytes(garbage=4,deflate=True);out.close();return result

@app.get('/api/admin/pdf/{id}/{kind}')
def export(id:str,kind:str,req:Request):
 auth(req)
 if kind not in ('supplier','remittance','both'):raise HTTPException(404)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404,'尚未填寫')
 try:
  d=json.loads(r['payload']);b=base64.b64decode(d['pdfs'][kind]) if kind in d.get('pdfs',{}) else generate(d,r['submitted'],kind)
 except ValueError as e:raise HTTPException(422,str(e))
 return Response(b,media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="KOC-{kind}.pdf"'})


def labor_values(payload):
 if not isinstance(payload,dict):raise HTTPException(400,'資料格式錯誤')
 reason=str(payload.get('reason','')).strip()
 if not reason or len(reason)>120 or '\n' in reason or '\r' in reason:raise HTTPException(400,'請款事由必填，最多120字')
 vals={}
 for k in ('gross','tax','nhi'):
  v=str(payload.get(k,''))
  if not re.fullmatch(r'\d{1,9}',v):raise HTTPException(400,'金額請輸入非負整數')
  vals[k]=int(v)
 vals['net']=vals['gross']-vals['tax']-vals['nhi']
 if vals['gross']<=0 or vals['net']<0:raise HTTPException(400,'請確認金額及扣繳')
 vals['reason']=reason
 return vals

def chinese_amount(n):
 if n==0:return '零元整'
 digits='零壹貳參肆伍陸柒捌玖';units=['','拾','佰','仟','萬','拾萬','佰萬','仟萬','億']
 # Group four digits to avoid repeating the ten-thousand unit.
 def group(v):
  t='';zero=False
  for i in range(3,-1,-1):
   a=v//10**i%10
   if a:
    if zero and t:t+='零'
    t+=digits[a]+units[i];zero=False
   elif t:zero=True
  return t
 parts=[];pending=False
 for i in (2,1,0):
  v=n//(10000**i)%10000
  if not v:
   if parts:pending=True
   continue
  if parts and (pending or v<1000):parts.append('零')
  parts.append(group(v)+['','萬','億'][i]);pending=False
 return ''.join(parts)+'元整'

def image_at(page,data,rect):
 page.insert_image(fitz.Rect(rect),stream=base64.b64decode(data),keep_proportion=True)

def notices():
 result={}
 for name in ('supplier','remittance','labor_person','labor_company'):
  with fitz.open(ROOT/'templates'/f'{name}.pdf') as doc:
   p=doc[0]
   if name=='supplier':clip=fitz.Rect(30,595,565,685)
   elif name=='remittance':clip=fitz.Rect(57,410,554,516)
   else:clip=fitz.Rect(25,312,570,570)
   result[name]=p.get_text(clip=clip).strip()
 return result

def generate_labor(d,values):
 if any(k not in d.get('photos',{}) for k in PHOTO_KEYS):raise ValueError('缺少必要證明照片')
 company=d['type']=='company'
 out=fitz.open(ROOT/'templates'/('labor_company.pdf' if company else 'labor_person.pdf'));p=out[0]
 def put(txt,x,y,w,h=20,fs=10):stamp(p,txt,x,y,w,h,fs)
 def white(rect):p.draw_rect(fitz.Rect(rect),color=None,fill=(1,1,1),overlay=True)
 put(d['performer_name'] if company else d['name'],90,143,110,23)
 put(d['performer_id'] if company else d['id'],298,143,114,23)
 put(d['performer_phone'] if company else d.get('mobile') or d['phone'],450,143,115,23)
 put(d['performer_email'] if company else d['email'],90,168,475,24)
 put(d['performer_address'] if company else d['registered'],90,193,475,24)
 put(values['reason'],90,218,475,39)
 put(f"NT$ {values['gross']:,}",90,260,108,23)
 for k,x in [('tax',325),('nhi',507)]:
  white((x,260,x+56,282));put(f"{values[k]:,}",x+2,260,51,23)
 white((89,285,382,307));put('新台幣'+chinese_amount(values['net']),91,285,288,23)
 white((416,285,567,307));put(f"{values['net']:,}",419,285,145,23)
 mark(p,73,515 if not company else 511)
 image_at(p,d['signature'],(419,569,564,600))
 yr,mo,day=taipei_date(d['signed_at']);put(str(int(yr)+1911),422,603,41,23,9);put(mo,480,603,13,23,9);put(day,509,603,14,23,9)
 a=out.new_page(width=p.rect.width,height=p.rect.height)
 a.insert_textbox(fitz.Rect(40,35,555,66),'勞務報酬簽收單｜證明文件附件',fontname='china-t',fontsize=18,align=1)
 a.insert_textbox(fitz.Rect(40,70,555,95),'僅供本次勞務報酬、付款及財務建檔使用',fontname='china-t',fontsize=10,align=1)
 for k,label,y,h in [('id_front','身分證正面',110,192),('id_back','身分證反面',320,192),('passbook','存摺封面',530,260)]:
  a.insert_text((45,y+12),label,fontname='china-t',fontsize=13)
  r=fitz.Rect(45,y+20,550,y+h);a.draw_rect(r,color=(.75,.75,.75),width=.6)
  image_at(a,d['photos'][k],r+(8,8,-8,-8))
 b=out.tobytes(garbage=4,deflate=True);out.close();return b

@app.get('/api/admin/labor/{id}')
def export_labor(id:str,req:Request):
 auth(req)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404,'尚未填寫')
 d=json.loads(r['payload'])
 if 'labor' not in d.get('pdfs',{}):raise HTTPException(409,'尚未簽署2027年勞報單')
 return Response(base64.b64decode(d['pdfs']['labor']),media_type='application/pdf',headers={'Content-Disposition':'attachment; filename="KOC-labor.pdf"'})

@app.get('/api/admin/package/{id}')
def export_package(id:str,req:Request):
 auth(req)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404,'尚未填寫')
 d=json.loads(r['payload']);buf=io.BytesIO()
 with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
  for k,n in [('supplier','供應商基本資料'),('remittance','匯款同意書'),('labor','勞務報酬單')]:
   if k in d.get('pdfs',{}):z.writestr(n+'.pdf',base64.b64decode(d['pdfs'][k]))
  for k,v in d.get('photos',{}).items():
   if k in EXTRA_KEYS:z.writestr(k+'.jpg',base64.b64decode(v))
 return Response(buf.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="KOC-documents.zip"'})

@app.get('/api/admin/attachment/{id}/{kind}')
def download_attachment(id:str,kind:str,req:Request):
 auth(req)
 if kind not in PHOTO_KEYS+EXTRA_KEYS:raise HTTPException(404)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404)
 photo=json.loads(r['payload']).get('photos',{}).get(kind)
 if not photo:raise HTTPException(404,'未上傳')
 return Response(base64.b64decode(photo),media_type='image/jpeg',headers={'Content-Disposition':f'attachment; filename="{kind}.jpg"'})
