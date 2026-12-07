import os,tempfile,io,base64,zipfile
from urllib.parse import unquote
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
 front=image('FICTIONAL FRONT');back=image('FICTIONAL BACK');proof=image('FICTIONAL UNION PROOF')
 rule_url='/api/admin/tax-rules'
 assert c.get(rule_url).status_code==401
 rules=c.get(rule_url,cookies=auth).json()['rules'];assert rules['2026']['salary_nhi_min']==29500 and rules['2027']['salary_nhi_min']==30900
 assert c.post(rule_url+'/2026',cookies=auth,json=rules['2026']).status_code==403
 assert c.post(rule_url+'/2026',cookies=auth,headers=headers,json=dict(rules['2026'],nhi_rate='-1')).status_code==400
 new_rule=dict(rules['2026'],salary_tax_min=100000)
 assert c.post(rule_url+'/2028',cookies=auth,headers=headers,json=new_rule).status_code==200
 assert app.tax_rules.get(2028)['salary_tax_min']==100000
 assert c.get(rule_url,cookies=auth).json()['rules']['2028']==app.tax_rules.get(2028)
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
  d['claim_type']=claim
  if t=='person':d['photos'].update(id_front=front,id_back=back,union_proof=proof)
  if t=='company':
   d.pop('signature');d['terms']=''
   for k in ('performer_name','performer_id','performer_phone','performer_email','performer_address','labor_consent','sign_consent'):d.pop(k,None)
   for k in ('id_front','id_back'):d['photos'].pop(k)
   with fitz.open() as reg:
    reg.new_page().insert_text((50,50),'FICTIONAL REGISTRATION')
    d['photos']['registration']=base64.b64encode(reg.tobytes()).decode()
  assert c.post('/api'+path,headers=headers,json=dict(d,mobile='',landline='')).status_code==400
  assert c.post('/api'+path,headers=headers,json=dict(d,consent=False)).status_code==400
  if t=='person':assert c.post('/api'+path,headers=headers,json=dict(d,claim_type='invoice')).status_code==400
  for bad in ('091234567','09123456789','0212345678','abcdefghij'):
   assert c.post('/api'+path,headers=headers,json=dict(d,phone=bad)).status_code==400
   assert c.post('/api'+path,headers=headers,json=dict(d,mobile=bad)).status_code==400
  for postal in ('','1234','ABCDEF'):
   invalid=dict(d,postal=postal);assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  invalid=dict(d);invalid['photos']={};assert c.post('/api'+path,headers=headers,json=invalid).status_code==400
  a=c.post('/api'+path,headers=headers,json=d);assert a.status_code==200,a.text
  assert c.post('/api'+path,headers=headers,json=d).status_code==410
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id);id=row['id'];assert 'photos' not in row['data'] and 'signature' not in row['data'] and 'pdfs' not in row['data']
  assert row['data']['claim_type']==claim
  if t=='company':
   assert not {'id_front','id_back','union_proof','company_stamp','representative_stamp','invoice_stamp'}.intersection(row['data']['attachments'])
   assert row['data']['terms']==''
   reg=c.get('/api/admin/attachment/'+id+'/registration',cookies=auth);assert reg.status_code==200 and reg.content.startswith(b'%PDF-')
   for k in ('company_stamp','representative_stamp','invoice_stamp'):assert c.get('/api/admin/attachment/'+id+'/'+k,cookies=auth).status_code==404
  assert row['data']['postal']=='247001' and row['path'] is None and row['status']=='submitted'
  assert c.post('/api/admin/'+id+'/renew',cookies=auth,headers=headers).status_code==409
  remittance=c.get('/api/admin/pdf/'+id+'/remittance',cookies=auth);assert remittance.status_code==200
  with fitz.open(stream=remittance.content,filetype='pdf') as pdf:assert '247001' in pdf[0].get_text()
  assert c.get('/api/admin/labor/'+id).status_code==401
  assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==(404 if t=='company' else 409)
  pay=dict(gross=40000,payment_date='2027-01-15',claim_type=claim,union_reviewed=False,union_valid_at_payment=False,finance_confirmed=True,revision=row['data']['revision'])
  endpoint='/api/admin/'+id+'/payment'
  preview=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=pay);assert preview.status_code==200,preview.text
  v=preview.json()
  if t=='person':
   assert v['tax']==(4000 if claim=='9a' else 0) and v['nhi']==844
   review=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,union_reviewed=True));assert review.json()['nhi']==844
   assert c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,union_valid_at_payment=True)).status_code==400
   exempt=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,union_reviewed=True,union_valid_at_payment=True));assert exempt.json()['nhi']==0 and exempt.json()['tax']==v['tax']
   assert c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,payment_date='2029-01-01')).status_code==400
   other='9a' if claim=='salary' else 'salary'
   switch=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,claim_type=other));assert switch.json()['tax']==(4000 if other=='9a' else 0)
   assert c.post(endpoint,cookies=auth,headers=headers,json=dict(pay,finance_confirmed=False)).status_code==400
   def quote(gross,year=2027):
    res=c.post(endpoint+'-preview',cookies=auth,headers=headers,json=dict(pay,gross=gross,payment_date=f'{year}-01-15'));assert res.status_code==200,res.text;return res.json()
   if claim=='salary':
    assert quote(90500)['tax']==0 and quote(90501)['tax']==4525
    assert quote(30899)['nhi']==0 and quote(30900)['nhi']==652
    assert quote(29499,2026)['nhi']==0 and quote(29500,2026)['nhi']==622
   else:
    assert quote(19999)['nhi']==0 and quote(20000)['nhi']==422 and quote(20000)['tax']==0
    assert quote(20001)['tax']==2000 and quote(30000)['tax']==3000
   assert quote(10000001)['nhi']==211000
   assert quote(20000000)['nhi']==211000
   assert quote(40000,2028)['nhi']==844
   pay['rule_version']=v['rule_version']
  else:assert v['tax'] is None and v['nhi'] is None
  saved=c.post(endpoint,cookies=auth,headers=headers,json=pay);assert saved.status_code==200,saved.text
  assert c.post(endpoint,cookies=auth,headers=headers,json=pay).status_code==409
  for kind in ('supplier','remittance','attachments','both'):
   res=c.get('/api/admin/pdf/'+id+'/'+kind,cookies=auth);assert res.status_code==200,res.text
   with fitz.open(stream=res.content,filetype='pdf') as pdf:
    assert len(pdf)>=1
    if kind=='attachments':
     assert len(pdf)==2
     if t=='person':assert len(pdf[0].get_image_info())>=3
    if kind=='both':assert len(pdf)==4
    for j,page in enumerate(pdf):page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).save(str(output/(claim+'_'+kind+'_'+str(j)+'.png')))
  if t=='person':
   labor=c.get('/api/admin/labor/'+id,cookies=auth);assert labor.status_code==200,labor.text
   with fitz.open(stream=labor.content,filetype='pdf') as doc:
    assert len(doc)==1
    assert ('10%' if claim=='9a' else '5%') in doc[0].get_text()
    page=doc[0]
    with fitz.open(app.ROOT/'templates'/('labor_company.pdf' if claim=='9a' else 'labor_person.pdf')) as master:
     original=master[0]
     imgs=[fitz.Rect(x['bbox']) for x in page.get_image_info() if x['bbox'][1]>=670]
     assert len(imgs)==2 and imgs[0].x1<imgs[1].x0,'ID images must be side by side below heading'
     assert all(x.y1<=page.rect.height for x in imgs)
     assert len(page.get_image_info())==len(original.get_image_info())+2,'Unexpected image/signature on labor page'
     for label,rect in [('consent',fitz.Rect(65,500,85,530)),('signature/date',fitz.Rect(415,565,567,635))]:
      assert page.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,alpha=False).samples==original.get_pixmap(matrix=fitz.Matrix(2,2),clip=rect,alpha=False).samples, 'Unsigned field changed: '+label
     bands=[fitz.Rect(0,max(0,h.y0-10),page.rect.width,min(page.rect.height,h.y1+10)) for h in original.search_for('支領方式')]
     assert any('2027' in page.get_text(clip=band) and '15' in page.get_text(clip=band) for band in bands),'Payment date missing from designated payment line'
    print('PASS:',claim,'unsigned consent, signature/date unchanged; payment date on designated line')
    for j,page in enumerate(doc):page.get_pixmap(matrix=fitz.Matrix(1.3,1.3)).save(str(output/(claim+'_labor_'+str(j)+'.png')))
  else:assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==404
  package=c.get('/api/admin/package/'+id,cookies=auth);assert package.status_code==200
  name=d['name'];filename=lambda n:n+'-'+name+'.pdf'
  assert unquote(package.headers['content-disposition']).endswith('全部文件-'+name+'.zip')
  with zipfile.ZipFile(io.BytesIO(package.content)) as z:
   expected={filename('供應商基本資料'),filename('匯款同意書')}
   expected|={filename('營業登記資料'),filename('存摺封面')} if t=='company' else {filename('身份證及存摺封面'),filename('職業工會證明'),filename('9A 執行業務所得' if claim=='9a' else '個人勞務報酬單')}
   assert set(z.namelist())==expected,z.namelist()
   if t=='person':
    with fitz.open(stream=z.read(filename('身份證及存摺封面')),filetype='pdf') as pdf:assert len(pdf)==1 and len(pdf[0].get_image_info())==3
   else:
    for n in ('供應商基本資料','匯款同意書'):
     with fitz.open(stream=z.read(filename(n)),filetype='pdf') as pdf:
      with fitz.open(app.ROOT/'templates'/('supplier.pdf' if n=='供應商基本資料' else 'remittance.pdf')) as original:assert len(pdf[0].get_image_info())==len(original[0].get_image_info())
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id)
  revision=row['data']['revision'];edit='/api/admin/'+id+'/edit'
  assert c.post(edit,cookies=auth,headers=headers,json={'revision':revision-1,'fields':{'name':'修改名稱'}}).status_code==409
  assert c.post(edit,cookies=auth,headers=headers,json={'revision':revision,'fields':{'phone':'123'}}).status_code==400
  assert c.post(edit,cookies=auth,headers=headers,json={'revision':revision,'fields':{'type':'company'}}).status_code==400
  if t=='person':
   rule=dict(rules['2027'],salary_nhi_min=31000)
   assert c.post(rule_url+'/2027',cookies=auth,headers=headers,json=rule).status_code==200
   assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==409
   assert c.post(rule_url+'/2027',cookies=auth,headers=headers,json=rules['2027']).status_code==200
   before=c.get('/api/admin/pdf/'+id+'/supplier',cookies=auth).content
  edited=c.post(edit,cookies=auth,headers=headers,json={'revision':revision,'fields':{'name':'測試修訂名稱'}});assert edited.status_code==200,edited.text
  row=next(r for r in c.get('/api/admin/list',cookies=auth).json() if r['id']==id)
  assert row['data']['name']=='測試修訂名稱' and row['data']['edit_count']==1
  if t=='person':
   assert row['data']['signature_status']=='needs_resign' and row['data']['original_signed_available'] and not row['data']['labor_ready']
   assert c.get('/api/admin/pdf/'+id+'/original_supplier',cookies=auth).content==before
   assert c.get('/api/admin/labor/'+id,cookies=auth).status_code==409
   assert c.get('/api/admin/package/'+id,cookies=auth).status_code==409
 print('PASS: annual rules, three claim types, phone validation, proof review, same-page ID, named ZIP, edit/revision and original signatures')
