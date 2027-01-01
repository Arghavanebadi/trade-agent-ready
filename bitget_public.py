"""Read-only public linear perpetual market data."""
import json
import math
import time
import re
import urllib.parse
import urllib.request

class BitgetPublic:
 has={'fetchFundingRate':True,'fetchOpenInterest':True}

 def __init__(self):
  self.tickers={}

 def popularity(self):
  ranking={}
  for row in self.api('tickers',{}):
   try:
    native=row['symbol']
    if not native.endswith('USDT') or not -5<=time.time()-int(row['ts'])/1000<=300: continue
    self.tickers[native]=row
    amount=float(row['usdtVolume'])
    if math.isfinite(amount) and amount>=0: ranking[native[:-4]+'/USDT:USDT']=amount
   except (KeyError,TypeError,ValueError): continue
  return ranking

 def metric(self,symbol,field):
  row=self.tickers.get(self.native(symbol))
  if not row or not -5<=time.time()-int(row['ts'])/1000<=300: return None
  value=float(row[field])
  return value if math.isfinite(value) else None

 def fetch_funding_rate(self,symbol):
  return {'fundingRate':self.metric(symbol,'fundingRate')}

 def fetch_open_interest(self,symbol):
  value=self.metric(symbol,'holdingAmount')
  return {'openInterestAmount':value if value is not None and value>=0 else None}

 def api(self,path,params):
  url='https://api.bitget.com/api/v2/mix/market/'+path+'?'+urllib.parse.urlencode({'productType':'USDT-FUTURES',**params})
  request=urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'FuturesResearch/1.0'})
  with urllib.request.urlopen(request,timeout=12) as response: result=json.load(response)
  if result.get('code')!='00000' or not isinstance(result.get('data'),list): raise ValueError('Market data unavailable')
  return result['data']

 @staticmethod
 def native(symbol):
  match=re.fullmatch(r'([A-Za-z0-9]{1,64})/USDT:USDT',symbol)
  if not match: raise ValueError('Invalid contract')
  return match.group(1)+'USDT'

 def catalog(self):
  markets={}
  for row in self.api('contracts',{}):
   base=row.get('baseCoin',''); native=row.get('symbol','')
   if isinstance(base,str) and re.fullmatch(r'[A-Za-z0-9]{1,64}',base) and native==base+'USDT' and row.get('quoteCoin')=='USDT' and row.get('symbolStatus')=='normal' and row.get('symbolType')=='perpetual' and row.get('isRwa')!='YES':
    markets[base+'/USDT:USDT']={'swap':True,'linear':True,'settle':'USDT','active':True}
  return markets

 def fetch_ohlcv(self,symbol,timeframe='1h',limit=120):
  if timeframe!='1h': raise ValueError('Unsupported timeframe')
  rows=self.api('candles',{'symbol':self.native(symbol),'granularity':'1H','limit':min(limit,1000)})
  return sorted([[int(row[0]),*[float(value) for value in row[1:6]]] for row in rows],key=lambda row:row[0])
