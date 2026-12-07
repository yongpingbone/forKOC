import os, sqlite3, secrets, hashlib, hmac, json, time, re, base64, io, html, zipfile
from pathlib import Path
from urllib.parse import quote
import tax_rules
from datetime import datetime, timezone, timedelta, date
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, Response, JSONResponse
from contextlib import contextmanager, asynccontextmanager
import asyncio, threading
import fitz
from PIL import Image, ImageOps, UnidentifiedImageError
from line_auth import router as line_router, auth, owner, login_page, cleanup as cleanup_login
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
def home():return HTMLResponse('<meta charset=utf-8><h2>合作資料建檔</h2><p>請使用管理員提供的專屬連結。</p><a href="/admin">管理後台</a>')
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
 if not r['case_data']:raise HTTPException(409,'請管理員重新建立合作案件')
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
 if not label:raise HTTPException(400,'請輸入合作對象名稱')
 case=case_values(p)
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
OPTIONAL=['english','landline','mobile','website','fax','bank_english','account_english','swift','postal','extension','terms','note']

def validate(p,require_consent=True):
 if not isinstance(p,dict) or p.get('type') not in ('person','company'):raise HTTPException(400,'請選擇身分')
 typ=p['type']; fields=COMMON+COMPANY+OPTIONAL
 d={k:str(p.get(k,'')).strip() for k in fields};d['type']=typ
 if any(len(v)>200 or '\n' in v or '\r' in v for v in d.values()):raise HTTPException(400,'欄位過長或含換行')
 if typ=='person':
  d['contact']=d['name']
  for k in COMPANY:d[k]=''
  if p.get('claim_type') not in ('salary','9a'):raise HTTPException(400,'請選擇個人勞務報酬單或9A執行業務所得')
  d['claim_type']=p['claim_type']
 else:d['claim_type']='invoice'
 required=['name','id','phone','registered','mailing','postal','contact','email','bank','branch','bank_code','account','account_name','payment']
 if typ=='person':required+=['english']
 else:required+=['representative','established','capital','title']
 if any(not d[k] for k in required):raise HTTPException(400,'請填寫必填欄位')
 if not re.fullmatch(r'(?:[0-9]{3}|[0-9]{5}|[0-9]{6})',d['postal']):raise HTTPException(400,'郵遞區號請輸入3、5或6位數字')
 if not(d['mobile'] or d['landline']):raise HTTPException(400,'市話、行動電話務必擇一填寫。')
 for k in ('phone','mobile'):
  if d[k] and not re.fullmatch(r'09[0-9]{8}',d[k]):raise HTTPException(400,'＊請填寫正確的電話格式：09開頭的10位數字')
 if d['landline'] and not re.fullmatch(r'0[1-8][0-9]{7,8}',d['landline']):raise HTTPException(400,'請填寫正確的市話格式：含區碼9或10位數字')
 if typ=='company':
  try:date.fromisoformat(d['established'])
  except ValueError:raise HTTPException(400,'設立日期格式錯誤')
  if not re.fullmatch(r'[0-9]{1,15}',d['capital']):raise HTTPException(400,'資本額請輸入整數')
  if d['website'] and not re.fullmatch(r'https?://[^\s]+',d['website']):raise HTTPException(400,'公司網址請輸入 http:// 或 https:// 開頭的網址')
 if typ=='person' and not re.fullmatch(r'[A-Z][12]\d{8}',d['id'].upper()):raise HTTPException(400,'身分證格式錯誤')
 if typ=='company' and not re.fullmatch(r'\d{8}',d['id']):raise HTTPException(400,'統一編號須為八碼')
 if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',d['email']):raise HTTPException(400,'Email 格式錯誤')
 if not re.fullmatch(r'\d{3}(?:\d{4})?',d['bank_code']):raise HTTPException(400,'銀行代碼須為三碼或七碼')
 if not re.fullmatch(r'\d{5,20}',d['account']):raise HTTPException(400,'銀行帳號請輸入數字，不含空格或符號')
 if d['payment']!='匯款':raise HTTPException(400,'本線上流程的勞報單為銀行轉帳；支票案件請聯絡財務另行辦理')
 if typ=='company' and d['terms'] and not re.fullmatch(r'\d{1,3}',d['terms']):raise HTTPException(400,'月結天數請輸入數字')
 if require_consent and (p.get('consent') is not True or p.get('remit_consent') is not True or (typ=='person' and p.get('labor_consent') is not True)):raise HTTPException(400,'請完成資料確認')
 return d

PHOTO_KEYS=('id_front','id_back','passbook')
EXTRA_KEYS=('registration','union_proof','company_stamp','representative_stamp','invoice_stamp')
def public_data(d):
 return {**{k:v for k,v in d.items() if k not in ('photos','signature','pdfs','original_pdfs','edit_history','original_name')},'attachments':list(d.get('photos',{})),'labor_ready':d['type']=='person' and labor_ready(d),'original_signed_available':bool(d.get('original_pdfs')),'edit_count':len(d.get('edit_history',[]))}

def normalize_photo(value):
 if not isinstance(value,str) or len(value)>8_000_000:raise HTTPException(400,'照片大小不得超過 6 MB')
 try:
  raw=base64.b64decode(value,validate=True)
  if len(raw)>6_000_000:raise ValueError()
  with Image.open(io.BytesIO(raw)) as im:
   if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>24_000_000:raise ValueError()
   im=ImageOps.exif_transpose(im)
   if im.mode in ('RGBA','LA') or 'transparency' in im.info:
    rgba=im.convert('RGBA');bg=Image.new('RGBA',rgba.size,'white');bg.alpha_composite(rgba);im=bg.convert('RGB')
   else:im=im.convert('RGB')
   im.thumbnail((2200,2200))
   f=io.BytesIO();im.save(f,format='JPEG',quality=90,optimize=True)
   return base64.b64encode(f.getvalue()).decode('ascii')
 except (ValueError,OSError,Image.DecompressionBombError,UnidentifiedImageError):raise HTTPException(400,'照片格式錯誤，請上傳 JPG、PNG 或 WebP')

def normalize_registration(value):
 # Rasterize PDF pages to discard scripts, links, embedded files and annotations.
 if not isinstance(value,str) or len(value)>8_000_000:raise HTTPException(400,'登記表大小不得超過6 MB')
 try:raw=base64.b64decode(value,validate=True)
 except (ValueError,TypeError):raise HTTPException(400,'登記表格式錯誤')
 if len(raw)>6_000_000:raise HTTPException(400,'登記表大小不得超過6 MB')
 if not raw.startswith(b'%PDF-'):
  if not (raw.startswith(b'\xff\xd8\xff') or raw.startswith(b'\x89PNG\r\n\x1a\n')):raise HTTPException(400,'登記表僅支援 JPG、PNG、PDF')
  return normalize_photo(value)
 try:
  with fitz.open(stream=raw,filetype='pdf') as src, fitz.open() as out:
   if src.needs_pass or not 1<=len(src)<=15:raise ValueError()
   for page in src:
    rect=page.rect
    if rect.is_empty or rect.width<1 or rect.height<1:raise ValueError()
    zoom=min(2,1800/max(rect.width,rect.height))
    pix=page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),alpha=False,annots=False)
    scale=min(1,842/max(rect.width,rect.height))
    target=out.new_page(width=rect.width*scale,height=rect.height*scale)
    target.insert_image(target.rect,stream=pix.tobytes('jpeg',jpg_quality=85))
   return base64.b64encode(out.tobytes(garbage=4,deflate=True)).decode()
 except Exception:raise HTTPException(400,'登記表PDF無法讀取、已加密或超過15頁')

def is_pdf(data):
 return base64.b64decode(data[:12]).startswith(b'%PDF-')

def standalone_attachment(d,k):
 data=d.get('photos',{}).get(k)
 if not data:raise HTTPException(404,'未上傳附件')
 if is_pdf(data):return base64.b64decode(data)
 with fitz.open() as out:
  page=out.new_page(width=595,height=842)
  image_at(page,data,(36,36,559,806))
  return out.tobytes(garbage=4,deflate=True)

def personal_attachments(d):
 with fitz.open() as out:
  p=out.new_page(width=595,height=842)
  p.insert_textbox(fitz.Rect(36,30,559,64),'身分證及存摺附件',fontname='china-t',fontsize=18,align=1)
  for k,label,rect in [('id_front','身分證正面',(36,101,290,300)),('id_back','身分證反面',(305,101,559,300)),('passbook','存摺封面',(36,352,559,800))]:
   x,y,_,_=rect
   p.insert_text((x,y-12),label,fontname='china-t',fontsize=13)
   image_at(p,d['photos'][k],rect)
  return out.tobytes(garbage=4,deflate=True)

def attachment_pdf(d):
 if d['type']=='person':
  parts=[personal_attachments(d)]
  if d.get('photos',{}).get('union_proof'):parts.append(standalone_attachment(d,'union_proof'))
  return merge_pdfs(*parts)
 return merge_pdfs(standalone_attachment(d,'registration'),standalone_attachment(d,'passbook'))

def rebuild_documents(d):
 try:
  for k in ('supplier','remittance'):d['pdfs'][k]=base64.b64encode(generate(d,d['signed_at'],k)).decode()
  d['pdfs']['attachments']=base64.b64encode(attachment_pdf(d)).decode()
  d['pdfs']['both']=base64.b64encode(merge_pdfs(*(base64.b64decode(d['pdfs'][k]) for k in ('supplier','remittance','attachments')))).decode()
 except ValueError as e:raise HTTPException(422,str(e))

def merge_pdfs(*parts):
 with fitz.open() as out:
  for part in parts:
   with fitz.open(stream=part,filetype='pdf') as doc:out.insert_pdf(doc)
  return out.tobytes(garbage=4,deflate=True)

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
 required=('passbook','registration') if d['type']=='company' else PHOTO_KEYS
 if any(not photos.get(k) for k in required):raise HTTPException(400,'請上傳所有必要證明文件')
 allowed=('passbook','registration') if d['type']=='company' else PHOTO_KEYS+('union_proof',)
 d['photos']={k:(normalize_registration(photos[k]) if k=='registration' else normalize_photo(photos[k])) for k in allowed if photos.get(k)}
 if d['type']=='person':
  d['signature']=normalize_photo(p.get('signature',''))
  with Image.open(io.BytesIO(base64.b64decode(d['signature']))) as im:
   if sum(im.convert('L').histogram()[:180])<30:raise HTTPException(400,'請親筆簽名')
 d['consent']=True;d['remit_consent']=True
 d['labor_consent']=d['type']=='person';d['stamp_consent']=False
 d['signature_status']='signed' if d['type']=='person' else 'awaiting_company_seal'
 d['revision']=0
 names=['supplier','remittance']+(['labor_person' if d['claim_type']=='salary' else 'labor_company'] if d['type']=='person' else [])
 d['template_sha256']={name:hashlib.sha256((ROOT/'templates'/f'{name}.pdf').read_bytes()).hexdigest() for name in names}
 if not r['case_data']:raise HTTPException(409,'請重新建立案件')
 d['case']=json.loads(r['case_data']);d['signed_at']=now()
 d['pdfs']={}
 rebuild_documents(d)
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
  out.insert_pdf(src);src.close()
 if kind in ('remittance','both'):
  src=fitz.open(ROOT/'templates/remittance.pdf');p=src[0]
  def s(k,x,y,w,h=23):stamp(p,d.get(k,''),x,y,w,h)
  mark(p,60,89)
  p.draw_rect(fitz.Rect(290.2,84,399,100),color=None,fill=(1,1,1),overlay=True)
  stamp(p,yr,292,82,18,19,9);stamp(p,'年',310,82,11,19,9);stamp(p,mo,323,82,12,19,9);stamp(p,'月',336,82,11,19,9);stamp(p,day,350,82,12,19,9);stamp(p,'日',364,82,11,19,9)
  s('name',247,102,137,28);s('id',454,102,96,28)
  s('representative',102,130,63,27);s('contact',215,130,39,27)
  s('mobile' if d.get('mobile') else 'landline' if d.get('landline') else 'phone',260,141,159,15);s('fax',455,130,95,27)
  s('email',119,185,430,23);s('mailing',170,208,379,27)
  stamp(p,'TWD',373,235,175,17,9)
  s('account_name',134,253,414,26);s('account_english',134,280,414,24)
  stamp(p,' '.join([d['bank'],d['branch']]),164,304,382,23)
  s('bank_english',164,328,382,23)
  # Original placeholder squares are preserved underneath; cover only their interior for the bank code.
  p.draw_rect(fitz.Rect(119,356,186,374),color=None,fill=(1,1,1),overlay=True)
  s('bank_code',120,352,66,25);s('swift',382,352,166,25)
  s('account',111,377,437,26)
  if d.get('postal'):
   # Clear the legacy postal-code squares without touching the address label or row borders.
   p.draw_rect(fitz.Rect(121.5,211,166,231),color=None,fill=(1,1,1),overlay=True)
   stamp(p,d['postal'],123,208,42,27,9)
  if d['type']=='person' and d.get('signature'):image_at(p,d['signature'],(235,565,375,670))
  out.insert_pdf(src);src.close()
 result=out.tobytes(garbage=4,deflate=True);out.close();return result

@app.get('/api/admin/pdf/{id}/{kind}')
def export(id:str,kind:str,req:Request):
 auth(req)
 if kind not in ('supplier','remittance','attachments','both','original_supplier','original_remittance'):raise HTTPException(404)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404,'尚未填寫')
 try:
  d=json.loads(r['payload'])
  if kind.startswith('original_'):
   data=d.get('original_pdfs',{}).get(kind.removeprefix('original_'))
   if not data:raise HTTPException(404,'無原始簽署文件')
   return download_response(base64.b64decode(data),document_name({'name':d.get('original_name',d['name'])},'原始簽署-'+('供應商基本資料' if kind=='original_supplier' else '匯款同意書'),'pdf'),'application/pdf')
  b=base64.b64decode(d['pdfs'][kind]) if kind in d.get('pdfs',{}) else attachment_pdf(d) if kind=='attachments' else generate(d,r['submitted'],kind)
 except ValueError as e:raise HTTPException(422,str(e))
 return download_response(b,document_name(d,{'supplier':'供應商基本資料','remittance':'匯款同意書','attachments':'建檔證明文件附件','both':'合併建檔資料'}[kind],'pdf'),'application/pdf')


def case_values(payload):
 if not isinstance(payload,dict):raise HTTPException(400,'資料格式錯誤')
 reason=str(payload.get('reason','')).strip()
 if not reason or len(reason)>120 or '\n' in reason or '\r' in reason:raise HTTPException(400,'合作內容說明必填，最多120字')
 return {'reason':reason,'gross':positive_amount(payload.get('gross'))}

def positive_amount(value):
 v=str(value)
 if not re.fullmatch(r'\d{1,9}',v) or int(v)<=0:raise HTTPException(400,'合作金額請輸入正整數（最多9位）')
 return int(v)

@app.get('/api/admin/tax-rules')
def list_rules(req:Request):
 auth(req)
 return {'rules':tax_rules.all_rules()}

@app.post('/api/admin/tax-rules/{year}')
async def update_rules(year:str,req:Request):
 owner(req);write_guard(req)
 try:return {'year':year,'rule':tax_rules.save(year,await bounded_json(req,10000))}
 except ValueError as e:raise HTTPException(400,str(e))

def payment_values(d, payload):
 if not isinstance(payload,dict):raise HTTPException(400,'資料格式錯誤')
 gross=positive_amount(payload.get('gross'))
 reason=case_values({'reason':payload.get('reason',d['case']['reason']),'gross':gross})['reason']
 try:day=date.fromisoformat(str(payload.get('payment_date','')))
 except ValueError:raise HTTPException(400,'請輸入有效支付日期')
 typ=payload.get('claim_type',d['claim_type'])
 if d['type']=='company':
  if typ!='invoice':raise HTTPException(400,'公司只能使用發票請款')
  return {'gross':gross,'payment_date':day.isoformat(),'claim_type':typ,'amount_basis':'未稅','union_verified':False,'tax':None,'nhi':None,'net':None,'reason':reason}
 if typ not in ('salary','9a'):raise HTTPException(400,'請款類別不明')
 reviewed=payload.get('union_reviewed',False);valid=payload.get('union_valid_at_payment',False)
 if type(reviewed) is not bool or type(valid) is not bool:raise HTTPException(400,'工會證明欄位錯誤')
 if (reviewed or valid) and not d.get('photos',{}).get('union_proof'):raise HTTPException(400,'尚未上傳工會證明，不可核准免扣')
 if valid and not reviewed:raise HTTPException(400,'請先審核工會證明，再確認付款時仍具免扣資格')
 union=reviewed and valid
 try:rule=tax_rules.get(day.year);values=tax_rules.calculate(gross,typ,union,rule)
 except ValueError as e:raise HTTPException(400,str(e))
 return {'gross':gross,'payment_date':day.isoformat(),'claim_type':typ,'amount_basis':'含稅','union_reviewed':reviewed,'union_valid_at_payment':valid,'union_verified':union,**values,'reason':reason,'rule_year':day.year,'rule':rule,'rule_version':tax_rules.version(rule),'finance_confirmed':payload.get('finance_confirmed') is True}

def get_submitted(id):
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404,'尚未填寫或資料已清除')
 return r

def check_revision(d,p):
 if type(p.get('revision')) is not int or p['revision']!=d.get('revision',0):
  raise HTTPException(409,'案件已更新，請重新整理再操作')

@app.post('/api/admin/{id}/payment-preview')
async def preview_payment(id:str,req:Request):
 auth(req);write_guard(req);p=await bounded_json(req,10000)
 d=json.loads(get_submitted(id)['payload'])
 if not isinstance(p,dict):raise HTTPException(400,'資料格式錯誤')
 check_revision(d,p)
 return payment_values(d,p)

@app.post('/api/admin/{id}/payment')
async def save_payment(id:str,req:Request):
 auth(req);write_guard(req);p=await bounded_json(req,10000)
 r=get_submitted(id);d=json.loads(r['payload'])
 if not isinstance(p,dict):raise HTTPException(400,'資料格式錯誤')
 check_revision(d,p);v=payment_values(d,p)
 if d['type']=='person':
  if not v['finance_confirmed']:raise HTTPException(400,'請先確認適用扣繳規則及工會資格')
  if p.get('rule_version')!=v['rule_version']:raise HTTPException(409,'年度規則已更新或尚未試算，請重新試算及確認')
 d['claim_type']=v['claim_type'];d['case']['reason']=v['reason'];d['payment_record']=v;d['revision']=d.get('revision',0)+1
 d['pdfs'].pop('labor',None)
 if d['type']=='person':
  try:d['pdfs']['labor']=base64.b64encode(generate_labor(d,v)).decode()
  except ValueError as e:raise HTTPException(422,str(e))
 with db() as c:
  cur=c.execute('UPDATE invites SET payload=?,case_data=? WHERE token=? AND payload=?',(json.dumps(d,ensure_ascii=False),json.dumps(d['case'],ensure_ascii=False),id,r['payload']))
  if cur.rowcount!=1:raise HTTPException(409,'案件已變更或清除，請重新整理')
 return v

@app.post('/api/admin/{id}/edit')
async def edit_data(id:str,req:Request):
 uid=auth(req);write_guard(req)
 p=await bounded_json(req)
 if not isinstance(p,dict) or not isinstance(p.get('fields'),dict):raise HTTPException(400,'資料格式錯誤')
 r=get_submitted(id);d=json.loads(r['payload']);check_revision(d,p)
 fields=p['fields'];allowed=set(COMMON+OPTIONAL)-{'contact','website','terms'} if d['type']=='person' else set(COMMON+COMPANY+OPTIONAL)
 if set(fields)-allowed:raise HTTPException(400,'不允許修改該欄位')
 if any(not isinstance(v,str) for v in fields.values()):raise HTTPException(400,'欄位必須為文字')
 candidate=validate({**d,**fields},require_consent=False)
 changed=[k for k in allowed if candidate.get(k)!=d.get(k)]
 photos=p.get('photos',{})
 if not isinstance(photos,dict):raise HTTPException(400,'附件格式錯誤')
 photo_keys=('passbook','registration') if d['type']=='company' else PHOTO_KEYS+('union_proof',)
 if set(photos)-set(photo_keys):raise HTTPException(400,'不允許修改該附件')
 replacements={k:(normalize_registration(v) if k=='registration' else normalize_photo(v)) for k,v in photos.items()}
 if not changed and not replacements:return {'ok':True,'revision':d.get('revision',0)}
 if d['type']=='person' and d.get('signature') and (changed or set(replacements)-{'union_proof'}):
  d['original_pdfs']={k:d['pdfs'][k] for k in ('supplier','remittance') if k in d['pdfs']}
  d['original_name']=d['name']
  d.pop('signature',None);d['signature_status']='needs_resign';d['consent']=False;d['remit_consent']=False
 d.update(candidate);d['photos'].update(replacements)
 for k in ('company_stamp','representative_stamp','invoice_stamp'):d['photos'].pop(k,None)
 d['revision']=d.get('revision',0)+1
 d.setdefault('edit_history',[]).append({'at':now(),'actor':digest(uid),'fields':sorted(changed),'attachments':sorted(replacements)})
 if d.get('payment_record'):
  d['payment_record']['finance_confirmed']=False
  d['payment_record']['union_reviewed']=False;d['payment_record']['union_valid_at_payment']=False;d['payment_record']['union_verified']=False
 d['pdfs'].pop('labor',None)
 rebuild_documents(d)
 with db() as c:
  cur=c.execute('UPDATE invites SET payload=? WHERE token=? AND payload=?',(json.dumps(d,ensure_ascii=False),id,r['payload']))
  if cur.rowcount!=1:raise HTTPException(409,'案件已變更或清除，請重新整理')
 return {'ok':True,'revision':d['revision'],'signature_status':d.get('signature_status')}

def labor_ready(d):
 v=d.get('payment_record',{})
 if not v.get('finance_confirmed') or not d.get('pdfs',{}).get('labor'):return False
 try:return v.get('rule_version')==tax_rules.version(tax_rules.get(v['rule_year']))
 except (KeyError,ValueError):return False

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
   else:clip=fitz.Rect(25,410,570,530)
   result[name]=p.get_text(clip=clip).strip()
 return result

def insert_payment_date(page, value):
 # Find the payment line in the actual master rather than using signature-date coordinates.
 line_hits=page.search_for('支領方式')
 for line in line_hits:
  band=fitz.Rect(0,max(0,line.y0-3),page.rect.width,min(page.rect.height,line.y1+4))
  candidates=[]
  for label in ('於','年','月','日','匯款'):
   candidates.append(sorted(page.search_for(label,clip=band),key=lambda r:r.x0))
  # The payment line contains only one sequence after "於".
  for at in candidates[0]:
   years=[r for r in candidates[1] if r.x0>at.x1]
   if not years:continue
   yr=years[0];months=[r for r in candidates[2] if r.x0>yr.x1]
   if not months:continue
   mo=months[0];days=[r for r in candidates[3] if r.x0>mo.x1]
   if not days:continue
   dy=days[0]
   if not any(r.x0>dy.x1 for r in candidates[4]):continue
   dt=date.fromisoformat(value)
   for text,left,right in ((str(dt.year),at.x1,yr.x0),(str(dt.month),yr.x1,mo.x0),(str(dt.day),mo.x1,dy.x0)):
    if right-left<6:raise ValueError('原始母版匯款日期欄位空間不足')
    fs=min(9,(right-left-1)/max(fitz.Font('helv').text_length(text,1),1))
    if fs<5:raise ValueError('匯款日期欄位空間不足')
    page.insert_text((left+.5,yr.y1-1.5),text,fontname='helv',fontsize=fs,color=(0,0,0))
   return
 raise ValueError('找不到原始勞報單匯款日期欄，請確認PDF母版')

def rewrite_labor_rules(p,v):
 # Rebuild only the rate labels and rules paragraph. Preserve the master grid and consent/signature fields.
 q=v['rule'];salary=v['claim_type']=='salary'
 tax_rate=q['salary_tax_rate' if salary else 'nine_a_tax_rate']
 boxes=[(fitz.Rect(205,261,294,282),'扣繳'+tax_rate+'%所得稅'),
        (fitz.Rect(386,261,478,282),'扣繳'+q['nhi_rate']+'%健保費')]
 note=fitz.Rect(28,313,567,401)
 for rect,_ in boxes:p.add_redact_annot(rect,fill=(1,1,1),cross_out=False)
 p.add_redact_annot(note,fill=(1,1,1),cross_out=False)
 p.apply_redactions(images=0,graphics=0,text=0)
 for rect,label in boxes:
  size=min(8.2,rect.width/(len(label)+1))
  if p.insert_textbox(rect+(2,3,-2,0),label,fontname='china-t',fontsize=size,color=(0.12,0.15,0.6),align=1)<0:raise ValueError('費率欄位無法完整置入')
 if salary:
  t=f"1. 依薪資所得扣繳辦法，{v['rule_year']}年度非每月給付薪資及兼職所得，單次給付達{q['salary_tax_min']:,}元，按全額{tax_rate}%扣繳所得稅，未達免扣。"
 else:
  basis='未取整稅額' if q['nine_a_threshold_basis']=='raw' else '取整後稅額'
  t=f"1. 依各類所得扣繳率標準，{v['rule_year']}年度執行業務所得按全額{tax_rate}%計算，{basis}不超過{q['nine_a_tax_exemption']:,}元免扣。"
 t+=f"\n2. 依全民健康保險法，單次給付達{v['nhi_minimum']:,}元，按計費基數{q['nhi_rate']}%扣補充保費；基數上限{q['nhi_cap']:,}元。\n3. 經審核且付款時仍符合補充保費免扣資格者，免扣補充保費。"
 rect=fitz.Rect(43,316,560,401)
 for size in (9,8.5,8,7.5):
  if p.insert_textbox(rect,t,fontname='china-t',fontsize=size,color=(0.12,0.15,0.6),lineheight=1.3)>=0:break
 else:raise ValueError('年度規則文字無法完整置入勞報單')

def generate_labor(d,values):
 if d['type']!='person' or d['claim_type'] not in ('salary','9a'):raise ValueError('公司不產生勞務報酬單')
 if any(k not in d.get('photos',{}) for k in ('id_front','id_back')):raise ValueError('缺少身分證正反面')
 out=fitz.open(ROOT/'templates'/('labor_company.pdf' if d['claim_type']=='9a' else 'labor_person.pdf'));p=out[0]
 def put(txt,x,y,w,h=20,fs=10):stamp(p,txt,x,y,w,h,fs)
 def white(rect):p.draw_rect(fitz.Rect(rect),color=None,fill=(1,1,1),overlay=True)
 put(d['name'],90,143,110,23)
 put(d['id'],298,143,114,23)
 put(d.get('mobile') or d.get('landline') or d['phone'],450,143,115,23)
 put(d['email'],90,168,475,24)
 put(d['registered'],90,193,475,24)
 put(values['reason'],90,218,475,39)
 put(f"NT$ {values['gross']:,}",90,260,108,23)
 for k,x in [('tax',325),('nhi',507)]:
  white((x,260,x+56,282));put(f"{values[k]:,}",x+2,260,51,23)
 white((89,285,382,307));put('新台幣'+chinese_amount(values['net']),91,285,288,23)
 white((416,285,567,307));put(f"{values['net']:,}",419,285,145,23)
 # Never reuse the onboarding signature/date or precheck the labor consent.
 rewrite_labor_rules(p,values)
 insert_payment_date(p,values['payment_date'])
 # Both ID images belong immediately below the original attachment heading.
 image_at(p,d['photos']['id_front'],(45,678,293,815))
 image_at(p,d['photos']['id_back'],(302,678,550,815))
 b=out.tobytes(garbage=4,deflate=True);out.close();return b

def document_name(d,prefix,ext):
 # Windows-safe names, no paths, control characters, or header injection.
 name=re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]','_',d['name']).strip(' .')[:80].rstrip(' .') or '合作對象'
 return f'{prefix}-{name}.{ext}'

def download_response(content,name,media):
 return Response(content,media_type=media,headers={'Content-Disposition':"attachment; filename=\"download."+name.rsplit('.',1)[-1]+"\"; filename*=UTF-8''"+quote(name,safe='')})

def labor_title(d):
 return '9A 執行業務所得' if d['claim_type']=='9a' else '個人勞務報酬單'

@app.get('/api/admin/labor/{id}')
def export_labor(id:str,req:Request):
 auth(req);d=json.loads(get_submitted(id)['payload'])
 if d['type']=='company':raise HTTPException(404,'公司發票請款不產生勞報單')
 if not labor_ready(d):raise HTTPException(409,'請依目前年度規則重新試算並儲存請款資料')
 return download_response(base64.b64decode(d['pdfs']['labor']),document_name(d,labor_title(d),'pdf'),'application/pdf')

@app.get('/api/admin/package/{id}')
def export_package(id:str,req:Request):
 auth(req);d=json.loads(get_submitted(id)['payload']);buf=io.BytesIO()
 if d['type']=='person' and d.get('payment_record') and not labor_ready(d):raise HTTPException(409,'請重新確認請款資料後下載完整ZIP')
 with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
  for k,n in [('supplier','供應商基本資料'),('remittance','匯款同意書')]:
   z.writestr(document_name(d,n,'pdf'),base64.b64decode(d['pdfs'][k]))
  if d['type']=='person':
   z.writestr(document_name(d,'身份證及存摺封面','pdf'),personal_attachments(d))
   if d.get('photos',{}).get('union_proof'):z.writestr(document_name(d,'職業工會證明','pdf'),standalone_attachment(d,'union_proof'))
   if labor_ready(d):z.writestr(document_name(d,labor_title(d),'pdf'),base64.b64decode(d['pdfs']['labor']))
  else:
   for k,n in [('registration','營業登記資料'),('passbook','存摺封面')]:
    z.writestr(document_name(d,n,'pdf'),standalone_attachment(d,k))
 return download_response(buf.getvalue(),document_name(d,'全部文件','zip'),'application/zip')

@app.get('/api/admin/attachment/{id}/{kind}')
def download_attachment(id:str,kind:str,req:Request):
 auth(req)
 if kind not in PHOTO_KEYS+('registration','union_proof'):raise HTTPException(404)
 with db() as c:r=c.execute('SELECT * FROM invites WHERE token=? AND submitted IS NOT NULL',(id,)).fetchone()
 if not r:raise HTTPException(404)
 d=json.loads(r['payload']);photo=d.get('photos',{}).get(kind)
 if not photo:raise HTTPException(404,'未上傳')
 pdf=is_pdf(photo)
 return download_response(base64.b64decode(photo),document_name(d,{'registration':'營業登記資料','id_front':'身份證正','id_back':'身份證反','passbook':'存摺封面','union_proof':'職業工會證明'}[kind],'pdf' if pdf else 'jpg'),'application/pdf' if pdf else 'image/jpeg')
