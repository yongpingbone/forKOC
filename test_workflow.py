import os,tempfile,io,base64,zipfile
from pathlib import Path
from PIL import Image,ImageDraw
from fastapi.testclient import TestClient
import fitz
with tempfile.TemporaryDirectory() as td:
 output=Path(os.getenv('KOC_TEST_OUTPUT',td));output.mkdir(parents=True,exist_ok=True)
 os.environ.update(LINE_CHANNEL_ID='1234567890',LINE_CHANNEL_SECRET='fictional-test-secret',LINE_ADMIN_USER_IDS='U'+'1'*32,PUBLIC_BASE_URL='https://testserver')
 import app
 import line_auth,time
 c=TestClient(app.app,base_url='https://testserver');headers={'X-KOC-Request':'1'}
 line_auth.SESSIONS[line_auth.digest('fictional-test-session')]=('U'+'1'*32,time.time()+3600)
 auth={'__Host-forkoc_session':'fictional-test-session'}
 def image(text):
  im=Image.new('RGB',(1000,400),'white');d=ImageDraw.Draw(im);d.rectangle((30,30,970,370),outline='gray',width=3);d.text((50,50),text,fill='black');d.line((80,250,220,100,300,280,420,130,620,220,900,140),fill='black',width=6);buf=io.BytesIO();im.save(buf,'PNG');return base64.b64encode(buf.getvalue()).decode()
 photo=image('FICTIONAL TEST ONLY - NOT A REAL ID OR BANK DOCUMENT');sig=image('TEST SIGNATURE')
 for t in ['person','company']:
  a=c.post('/api/admin/create',cookies=auth,headers=headers,json={'label':'TEST '+t,'reason':'KOC 影片合作測試','gross':40000,'person_tax':0,'person_nhi':844,'company_tax':4000,'company_nhi':844});assert a.status_code==200,a.text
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
  path=new['path'];token=path.split('/')[-1];case=c.get('/api/case/'+token);assert case.status_code==200;assert '蘊陽' in case.json()['notices']['labor_person'];print(t,case.json()['notices'])
  d=dict(type=t,name='測試創作者' if t=='person' else '測試經紀公司',english='TEST PERSON' if t=='person' else 'TEST AGENCY',id='A123456789' if t=='person' else '12345678',phone='0912000000',registered='新北市測試路一號',mailing='新北市測試路二號',postal='247001',contact='測試聯絡人',mobile='0912000000',email='test@example.invalid',bank='中國信託',branch='測試分行',bank_code='822',account='000000000000',account_name='測試創作者' if t=='person' else '測試經紀公司',payment='匯款',representative='測試負責人',established='2020-01-01',capital='1000000',title='經紀人',terms='30',performer_name='測試表演人',performer_id='A123456789',performer_phone='0912000000',performer_email='performer@example.invalid',performer_address='新北市測試路三號',consent=True,remit_consent=True,labor_consent=True,sign_consent=True,signature=sig,photos={k:photo for k in ['id_front','id_back','passbook','registration','company_stamp','representative_stamp','invoice_stamp']})
  for postal in ('','1234','ABCDEF'):
   invalid=dict(d,postal=postal);assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  invalid=dict(d);invalid['photos']={};assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  a=c.post('/api'+path,headers=headers,json=d);assert a.status_code==200,a.text
  assert c.post('/api'+path,headers=headers,json=d).status_code==410
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['label']=='TEST '+t);id=row['id'];assert 'photos' not in row['data'] and 'signature' not in row['data'] and 'pdfs' not in row['data']
  assert row['data']['postal']=='247001' and row['path'] is None and row['status']=='submitted'
  assert c.post('/api/admin/'+id+'/renew',cookies=auth,headers=headers).status_code==409
  remittance=c.get('/api/admin/pdf/'+id+'/remittance',cookies=auth);assert remittance.status_code==200
  with fitz.open(stream=remittance.content,filetype='pdf') as pdf:assert '247001' in pdf[0].get_text()
  assert c.get('/api/admin/labor/'+id).status_code==401
  labor=c.get('/api/admin/labor/'+id,cookies=auth);assert labor.status_code==200
  doc=fitz.open(stream=labor.content,filetype='pdf');assert len(doc)==2;assert len(doc[1].get_images())>=1;assert ('10％' if t=='company' else '5％') in doc[0].get_text()
  for j,page in enumerate(doc):page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).save(str(output/('koc_'+t+'_page'+str(j+1)+'.png')))
  open(output/('KOC_2027_'+t+'_demo.pdf'),'wb').write(labor.content)
  package=c.get('/api/admin/package/'+id,cookies=auth);assert package.status_code==200
  with zipfile.ZipFile(io.BytesIO(package.content)) as z:
   assert len([x for x in z.namelist() if x.endswith('.pdf')])==3
   for n in z.namelist():
    if n.endswith('.pdf') and not n.startswith('勞務'):
     pdf=fitz.open(stream=z.read(n),filetype='pdf');pdf[0].get_pixmap().save(str(output/('koc_'+t+('_supplier' if '供應' in n else '_remittance')+'.png')))
 print('PASS: both paths, guardrails, signed PDFs, ZIP, one-time access, auth')
