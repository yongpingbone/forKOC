import os,tempfile,io,base64,zipfile
from pathlib import Path
from PIL import Image,ImageDraw
from fastapi.testclient import TestClient
import fitz
with tempfile.TemporaryDirectory() as td:
 output=Path(os.getenv('KOC_TEST_OUTPUT',td));output.mkdir(parents=True,exist_ok=True)
 os.environ['LINE_ADMIN_ACCESS_DB']=str(Path(td)/'test-access.sqlite3')
 os.environ.update(LINE_CHANNEL_ID='1234567890',LINE_CHANNEL_SECRET='fictional-test-secret',LINE_ADMIN_USER_IDS='U'+'1'*32,PUBLIC_BASE_URL='https://testserver')
 import app
 import line_auth,time
 c=TestClient(app.app,base_url='https://testserver');headers={'X-KOC-Request':'1'}
 line_auth.SESSIONS[line_auth.digest('fictional-test-session')]=('U'+'1'*32,time.time()+3600)
 auth={'__Host-forkoc_session':'fictional-test-session'}
 def image(text):
  im=Image.new('RGB',(1000,400),'white');d=ImageDraw.Draw(im);d.rectangle((30,30,970,370),outline='gray',width=3);d.text((50,50),text,fill='black');d.line((80,250,220,100,300,280,420,130,620,220,900,140),fill='black',width=6);buf=io.BytesIO();im.save(buf,'PNG');return base64.b64encode(buf.getvalue()).decode()
 photo=image('FICTIONAL TEST ONLY - NOT A REAL ID OR BANK DOCUMENT');sig=image('TEST SIGNATURE')
 for claim in ['salary','9a','invoice']:
  t='company' if claim=='invoice' else 'person'
  a=c.post('/api/admin/create',cookies=auth,headers=headers,json={'label':'TEST '+t,'reason':'KOC 影片合作測試','gross':40000});assert a.status_code==200,a.text
  created=a.json();path=created['path'];token=path.split('/')[-1];id=created['id'];assert 172795<=created['expires']-app.now()<=172800
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id);assert row['path']==path and row['status']=='pending'
  assert c.get('/api/admin/list').status_code==401
  assert c.post('/api/admin/'+id+'/renew',headers=headers).status_code==401
  assert c.post('/api/admin/'+id+'/renew',cookies=auth).status_code==403
  with app.db() as db:db.execute('UPDATE invites SET expires=? WHERE token=?',(app.now()-1,id))
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id);assert row['status']=='expired' and row['path'] is None
  assert c.get(path).status_code==410
  renewed=c.post('/api/admin/'+id+'/renew',cookies=auth,headers=headers);assert renewed.status_code==200,renewed.text
  new=renewed.json();assert new['id']==id and new['path']!=path and 172795<=new['expires']-app.now()<=172800
  assert c.get(path).status_code==410
  path=new['path'];token=path.split('/')[-1];case=c.get('/api/case/'+token);assert case.status_code==200;assert '蘊陽' in case.json()['notices']['labor_person'];assert case.json()['case']['gross']==40000
  d=dict(type=t,name='測試創作者' if t=='person' else '測試經紀公司',english='TEST PERSON' if t=='person' else 'TEST AGENCY',id='A123456789' if t=='person' else '12345678',phone='0912000000',registered='新北市測試路一號',mailing='新北市測試路二號',postal='247001',contact='測試聯絡人',mobile='0912000000',email='test@example.invalid',bank='中國信託',branch='測試分行',bank_code='822',account='000000000000',account_name='測試創作者' if t=='person' else '測試經紀公司',payment='匯款',representative='測試負責人',established='2020-01-01',capital='1000000',title='經紀人',terms='30',performer_name='測試表演人',performer_id='A123456789',performer_phone='0912000000',performer_email='performer@example.invalid',performer_address='新北市測試路三號',consent=True,remit_consent=True,labor_consent=True,sign_consent=True,signature=sig,photos={k:photo for k in ['id_front','id_back','passbook','registration','company_stamp','representative_stamp','invoice_stamp']})
  d['claim_type']=claim;d['stamp_consent']=True
  if t=='company':
   d.pop('signature')
   for k in ('performer_name','performer_id','performer_phone','performer_email','performer_address','labor_consent','sign_consent'):d.pop(k,None)
   for k in ('id_front','id_back'):d['photos'].pop(k)
   with fitz.open() as reg:
    reg.new_page().insert_text((50,50),'FICTIONAL REGISTRATION')
    d['photos']['registration']=base64.b64encode(reg.tobytes()).decode()
  assert c.post('/api'+path,headers=headers,json=dict(d,mobile='',landline='')).status_code==400
  assert c.post('/api'+path,headers=headers,json=dict(d,consent=False)).status_code==400
  if t=='person':assert c.post('/api'+path,headers=headers,json=dict(d,claim_type='invoice')).status_code==400
  else:assert c.post('/api'+path,headers=headers,json=dict(d,stamp_consent=False)).status_code==400
  for postal in ('','1234','ABCDEF'):
   invalid=dict(d,postal=postal);assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  invalid=dict(d);invalid['photos']={};assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  a=c.post('/api'+path,headers=headers,json=d);assert a.status_code==200,a.text
  assert c.post('/api'+path,headers=headers,json=d).status_code==410
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id);id=row['id'];assert 'photos' not in row['data'] and 'signature' not in row['data'] and 'pdfs' not in row['data']
  assert row['data']['claim_type']==claim
  if t=='company':
   assert not {'id_front','id_back','union_proof'}.intersection(row['data']['attachments'])
   reg=c.get('/api/admin/attachment/'+id+'/registration',cookies=auth);assert reg.status_code==200 and reg.content.startswith(b'%PDF-')
   for k in ('company_stamp','representative_stamp','invoice_stamp'):assert c.get('/api/admin/attachment/'+id+'/'+k,cookies=auth).status_code==404
  assert row['data']['postal']=='247001' and row['path'] is None and row['status']=='submitted'
  assert c.post('/api/admin/'+id+'/renew',cookies=auth,headers=headers).status_code==409
  remittance=c.get('/api/admin/pdf/'+id+'/remittance',cookies=auth);assert remittance.status_code==200
  with fitz.open(stream=remittance.content,filetype='pdf') as pdf:assert '247001' in pdf[0].get_text()
  assert c.get('/api/admin/labor/'+id).status_code==401
  assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==(404 if t=='company' else 409)
  pay=dict(gross=40000,payment_date='2027-01-15',union_verified=False,finance_confirmed=True)
  endpoint='/api/admin/'+id+'/payment'
  preview=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=pay);assert preview.status_code==200,preview.text
  v=preview.json()
  if t=='person':
   assert v['tax']==(4000 if claim=='9a' else 0) and v['nhi']==844
   exempt=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,union_verified=True));assert exempt.json()['nhi']==0
   assert c.post(endpoint,cookies=auth,headers=headers,json=dict(pay,finance_confirmed=False)).status_code==400
   def quote(gross,year=2027):
    res=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,gross=gross,payment_date=f'{year}-01-15'));assert res.status_code==200,res.text;return res.json()
   if claim=='salary':
    assert quote(90500)['tax']==0 and quote(90501)['tax']==4525
    assert quote(30899)['nhi']==0 and quote(30900)['nhi']==652
    assert quote(29499,2026)['nhi']==0 and quote(29500,2026)['nhi']==622
   else:
    assert quote(19999)['nhi']==0 and quote(20000)['nhi']==422 and quote(20000)['tax']==0
    assert quote(30000)['tax']==3000
  else:assert v['tax'] is None and v['nhi'] is None
  saved=c.post(endpoint,cookies=auth,headers=headers,json=pay);assert saved.status_code==200,saved.text
  for kind in ('supplier','remittance','attachments','both'):
   res=c.get('/api/admin/pdf/'+id+'/'+kind,cookies=auth);assert res.status_code==200,res.text
   with fitz.open(stream=res.content,filetype='pdf') as pdf:
    assert len(pdf)>=1
    if kind=='attachments':assert len(pdf)==2
    if kind=='both':assert len(pdf)==4
    for j,page in enumerate(pdf):page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).save(str(output/(claim+'_'+kind+'_'+str(j)+'.png')))
  if t=='person':
   labor=c.get('/api/admin/labor/'+id,cookies=auth);assert labor.status_code==200,labor.text
   with fitz.open(stream=labor.content,filetype='pdf') as doc:
    assert len(doc)==2 and len(doc[1].get_images())>=2
    assert ('10％' if claim=='9a' else '5％') in doc[0].get_text()
    page=doc[0]
    with fitz.open(app.ROOT/'templates'/('labor_company.pdf' if claim=='9a' else 'labor_person.pdf')) as master:
     original=master[0]
     assert len(page.get_images())==len(original.get_images()),'Unexpected image/signature on first labor page'
     for label,rect in [('consent',fitz.Rect(65,500,85,530)),('signature/date',fitz.Rect(415,565,567,635))]:
      assert page.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,alpha=False).samples==original.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,alpha=False).samples, 'Unsigned field changed: '+label
     bands=[fitz.Rect(0,max(0,h.y0-10),page.rect.width,min(page.rect.height,h.y1+10)) for h in original.search_for('支領方式')]
     assert any('2027' in page.get_text(clip=band) and '15' in page.get_text(clip=band) for band in bands),'Payment date missing from designated payment line'
    print('PASS:',claim,'unsigned consent, signature/date unchanged; payment date on designated line')
    for j,page in enumerate(doc):page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).save(str(output/(claim+'_labor_'+str(j)+'.png')))
  else:assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==404
  package=c.get('/api/admin/package/'+id,cookies=auth);assert package.status_code==200
  with zipfile.ZipFile(io.BytesIO(package.content)) as z:assert len([x for x in z.namelist() if x.endswith('.pdf')])>=(3 if t=='company' else 4)
 print('PASS: salary, 9A, invoice, payment, attachments, unsigned labor, auth and expiry')
