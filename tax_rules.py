"""Only annual configuration is persistent; no partner information is stored here."""
import json, re, hashlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_DOWN
from pathlib import Path
import admin_access

DEFAULTS=json.loads((Path(__file__).parent/'tax_rules_defaults.json').read_text())
INT_FIELDS=('salary_tax_min','nine_a_tax_exemption','salary_nhi_min','nine_a_nhi_min','nhi_cap')
RATE_FIELDS=('salary_tax_rate','nine_a_tax_rate','nhi_rate')
FIELDS=set(INT_FIELDS+RATE_FIELDS+('nine_a_threshold_basis','tax_rounding'))

def year_key(year):
    if not re.fullmatch(r'20\d{2}',str(year)):
        raise ValueError('請輸入西元年度 2000–2099')
    return str(year)

def validate(data):
    if not isinstance(data,dict) or set(data)!=FIELDS:
        raise ValueError('年度規則欄位不完整')
    result={}
    for k in INT_FIELDS:
        v=str(data[k])
        if not re.fullmatch(r'\d{1,9}',v):raise ValueError(k+' 須為非負整數')
        result[k]=int(v)
    if result['nhi_cap']<max(result['salary_nhi_min'],result['nine_a_nhi_min'],1):
        raise ValueError('健保計費上限不得低於起扣門檻')
    for k in RATE_FIELDS:
        v=str(data[k])
        if not re.fullmatch(r'\d{1,2}(?:\.\d{1,4})?|100(?:\.0{1,4})?',v):
            raise ValueError(k+' 須為0至100的百分比，最多四位小數')
        result[k]=format(Decimal(v).normalize(),'f')
    if any(Decimal(result[k])+Decimal(result['nhi_rate'])>100 for k in ('salary_tax_rate','nine_a_tax_rate')):
        raise ValueError('所得稅與健保費率合計不可超過100%')
    for k,choices in [('nine_a_threshold_basis',('raw','rounded')),('tax_rounding',('half_up','floor'))]:
        if data[k] not in choices:raise ValueError('未知的扣繳判斷方式')
        result[k]=data[k]
    return result

def version(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def table(c):
    c.execute('CREATE TABLE IF NOT EXISTS annual_tax_rules (year TEXT PRIMARY KEY, data TEXT NOT NULL)')
    for y,v in DEFAULTS.items():
        c.execute('INSERT OR IGNORE INTO annual_tax_rules VALUES (?,?)',(y,json.dumps(validate(v))))

def all_rules():
    with admin_access.db() as c:
        table(c)
        return {r['year']:validate(json.loads(r['data'])) for r in c.execute('SELECT year,data FROM annual_tax_rules ORDER BY year')}

def get(year):
    key=year_key(year)
    data=all_rules().get(key)
    if data is None:raise ValueError('尚未設定 '+key+' 年度扣繳規則，請先由最高管理員新增年度設定')
    return data

def save(year,data):
    key=year_key(year);data=validate(data)
    with admin_access.db() as c:
        table(c)
        c.execute('INSERT INTO annual_tax_rules VALUES (?,?) ON CONFLICT(year) DO UPDATE SET data=excluded.data',(key,json.dumps(data)))
    return data

def calculate(gross,claim,exempt,rule):
    if claim not in ('salary','9a'):raise ValueError('未知的所得類別')
    rate=Decimal(rule['salary_tax_rate' if claim=='salary' else 'nine_a_tax_rate'])
    raw=Decimal(gross)*rate/100
    rounding=ROUND_HALF_UP if rule['tax_rounding']=='half_up' else ROUND_DOWN
    rounded=int(raw.quantize(Decimal('1'),rounding=rounding))
    eligible=(gross>=rule['salary_tax_min']) if claim=='salary' else ((raw if rule['nine_a_threshold_basis']=='raw' else rounded)>rule['nine_a_tax_exemption'])
    tax=rounded if eligible else 0
    nhi_min=rule['salary_nhi_min' if claim=='salary' else 'nine_a_nhi_min']
    nhi=0 if exempt or gross<nhi_min else int((Decimal(min(gross,rule['nhi_cap']))*Decimal(rule['nhi_rate'])/100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    return {'tax':tax,'nhi':nhi,'net':gross-tax-nhi,'nhi_minimum':nhi_min}
