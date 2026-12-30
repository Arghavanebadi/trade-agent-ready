"""Background scanner for public USDT-margined perpetual data, no order execution."""
import copy, json, os, tempfile, threading, time, urllib.parse, urllib.request
import research
import diagnostics
import headlines, learner
from audit import Audit
from pathlib import Path

ROLES = [
 ('Trend architect','روند EMA'), ('Momentum analyst','مومنتوم RSI'),
 ('Volatility guard','نوسان ATR'), ('Breakout watcher','شکست محدوده'),
 ('Mean reversion','بازگشت به میانگین'), ('Volume analyst','حجم نسبی'),
 ('Price action','بازده کوتاه‌مدت'), ('Market regime','وضعیت بازار'),
 ('Risk manager','کنترل ریسک'), ('Data quality','کیفیت داده'),
 ('Stochastic analyst','استوکاستیک'), ('VWAP analyst','میانگین وزنی حجم'),
 ('Range analyst','دامنه معاملاتی'), ('Candle analyst','ساختار کندل'),
 ('Acceleration analyst','شتاب بازده')]

CATALOG_PATH=Path(__file__).resolve().parent/'data'/'market_catalog.json'
CATALOG_MAX_AGE=24*3600
POPULAR_BASES=('BTC','ETH','SOL','BNB','XRP','DOGE','ADA','AVAX','LINK','DOT')
MARKET_CAP_IDS={'BTC':'bitcoin','ETH':'ethereum','SOL':'solana','BNB':'binancecoin','XRP':'ripple','DOGE':'dogecoin','ADA':'cardano','AVAX':'avalanche-2','LINK':'chainlink','DOT':'polkadot','TRX':'tron','TON':'the-open-network','LTC':'litecoin','BCH':'bitcoin-cash','SUI':'sui','UNI':'uniswap','NEAR':'near','AAVE':'aave','ATOM':'cosmos','XLM':'stellar'}

def fetch_market_caps():
 params=urllib.parse.urlencode({'vs_currency':'usd','ids':','.join(MARKET_CAP_IDS.values()),'per_page':100,'page':1})
 request=urllib.request.Request('https://api.coingecko.com/api/v3/coins/markets?'+params,headers={'Accept':'application/json','User-Agent':'EbadiMarketDesk/1.0'})
 with urllib.request.urlopen(request,timeout=8) as response: rows=json.load(response)
 if not isinstance(rows,list): raise ValueError('Invalid market-cap response')
 ids={value:key for key,value in MARKET_CAP_IDS.items()}
 return {ids[row['id']]:{'rank':row['market_cap_rank'],'market_cap':row['market_cap']} for row in rows if isinstance(row,dict) and row.get('id') in ids and isinstance(row.get('market_cap_rank'),int) and row['market_cap_rank']>0 and isinstance(row.get('market_cap'),(int,float)) and row['market_cap']>0}

def rank_markets(symbols, turnover=None, market_caps=None):
 turnover=turnover or {}
 market_caps=market_caps or {}
 fallback={base:index for index,base in enumerate(POPULAR_BASES)}
 return sorted(symbols,key=lambda symbol:(0,market_caps[symbol.split('/')[0]]['rank'],symbol) if symbol.split('/')[0] in market_caps else (1,-turnover[symbol],symbol) if symbol in turnover else (2,fallback.get(symbol.split('/')[0],len(fallback)),symbol))

def read_catalog(path,exchange,now):
 try:
  data=json.loads(path.read_text(encoding='utf-8'))
  stamp=float(data['checked_at']); symbols=data['symbols']
  if data['exchange']!=exchange or not 0<=now-stamp<=CATALOG_MAX_AGE or not isinstance(symbols,list) or not symbols: return None
  if any(not isinstance(symbol,str) or len(symbol)>80 or not symbol.endswith('/USDT:USDT') for symbol in symbols): return None
  return {symbol:{'swap':True,'linear':True,'settle':'USDT','active':True} for symbol in symbols},stamp
 except (OSError,ValueError,KeyError,TypeError,OverflowError): return None

def write_catalog(path,exchange,markets,now):
 symbols=sorted(symbol for symbol,market in markets.items() if market.get('swap') and market.get('linear') and market.get('settle')=='USDT' and market.get('active') is not False)
 if not symbols: return
 path.parent.mkdir(parents=True,exist_ok=True)
 temporary=None
 try:
  with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as file:
   temporary=Path(file.name); json.dump({'exchange':exchange,'checked_at':now,'symbols':symbols},file)
  os.replace(temporary,path)
 finally:
  try:
   if temporary: temporary.unlink(missing_ok=True)
  except OSError: pass

class FuturesScanner:
 def __init__(self, factory=None):
  self.factory=factory; self.lock=threading.RLock(); self.stop_event=threading.Event(); self.wake_event=threading.Event(); self.thread=None
  self.exchange_id=os.getenv('EXCHANGE_ID','bitget'); self.symbols=[s.strip() for s in os.getenv('FUTURES_SYMBOLS','BTC/USDT:USDT,ETH/USDT:USDT,SOL/USDT:USDT').split(',') if s.strip()][:20]
  self.catalog=[]; self.rotation=0; self.generation=0; self.market_cache=None; self.market_cache_time=0
  self.market_caps={}; self.market_caps_checked_at=0; self.market_caps_attempted_at=0
  self.market_cache_checked_at=0
  try: self.interval=max(60,int(os.getenv('SCAN_INTERVAL_SECONDS','300')))
  except ValueError: self.interval=300
  self.data={'status':'starting','exchange':self.exchange_id,'last_scan':None,'next_scan':None,'results':[],'errors':[],'selected':None,'focus':None,'scope':'USDT perpetual swaps','catalog_status':'unavailable','catalog_checked_at':None,'activity':[],'progress':{'completed':0,'total':len(self.symbols),'symbol':None},'agents':[{'name':name,'role':role,'status':'در انتظار داده','detail':'هنوز تحلیل معتبر دریافت نشده است'} for name,role in ROLES]}
  if self.factory is None:
   cached=read_catalog(CATALOG_PATH,self.exchange_id,time.time())
   if cached:
    self.market_cache,self.market_cache_checked_at=cached
    self.catalog=rank_markets(self.market_cache)
 def event(self, message, level='info'):
  with self.lock:
   self.data['activity'].insert(0,{'time':time.time(),'level':level,'message':message})
   self.data['activity']=self.data['activity'][:100]
 def client(self):
  if self.factory: return self.factory()
  if self.exchange_id=='bitget':
   from bitget_public import BitgetPublic
   return BitgetPublic()
  if self.exchange_id=='bybit':
   from bybit_public import BybitPublic
   return BybitPublic(self.symbols)
  try: import ccxt
  except ImportError: raise ValueError('برای این صرافی باید کتابخانه CCXT نصب شود') from None
  if self.exchange_id not in ccxt.exchanges: raise ValueError('صرافی در CCXT پشتیبانی نمی‌شود')
  return getattr(ccxt,self.exchange_id)({'enableRateLimit':True,'timeout':15000,'options':{'defaultType':'swap'}})
 def get(self):
  with self.lock:
   result=copy.deepcopy(self.data)
  result['symbols']=self.catalog[:] or self.symbols[:]
  result['scan_interval_seconds']=self.interval
  now=time.time()
  result['results']=[item for item in result['results'] if 0<=now-item.get('checked_at',0)<=900 and 0<=now-(item.get('last_candle',0)+3600)<=4500]
  progress=result['progress']
  if progress.get('agents') and not (0<=now-progress.get('agents_at',0)<=900 and 0<=now-(progress.get('last_candle',0)+3600)<=4500): progress['agents']=[]
  if result['selected']:
   result['selected']=next((item for item in result['results'] if item['symbol']==result['selected'].get('symbol')),None)
  if result['focus']:
   focus_result=next((item for item in result['results'] if item['symbol']==result['focus']),None)
   result['selected']=focus_result
   result['agents']=copy.deepcopy(focus_result['agents']) if focus_result else [{'name':name,'role':role,'status':'بدون داده' if result['status']=='error' else 'در انتظار داده','detail':'تحلیل این قرارداد هنوز آماده نیست'} for name,role in ROLES]
  # Never present stale results as actionable.
  if result['last_scan'] and time.time()-result['last_scan']>max(2*self.interval,900):
   result['status']='stale'; result['selected']=None; result['results']=[]
   for agent in result['agents']:
    agent['status']='داده قدیمی'; agent['detail']='تا دریافت داده جدید نتیجه معتبر نیست'
  return result
 def request_analysis(self,symbol):
  if symbol not in (self.catalog or self.symbols): raise ValueError('نماد در فهرست پیکربندی‌شده نیست')
  with self.lock:
   self.generation+=1
   self.data['focus']=symbol; self.data['results']=[]; self.data['selected']=None; self.data['errors']=[]; self.data['last_scan']=None
   self.data['status']='starting'
   self.data['progress']={'completed':0,'total':0,'symbol':symbol,'stage':'queued','agents':[]}
  self.event('درخواست تحلیل مجدد '+symbol)
  self.wake_event.set()
 def run_once(self):
  now=time.time(); results=[]; errors=[]; feed=None
  with self.lock:
   generation=self.generation
   self.data['status']='scanning'; self.data['progress']={'completed':0,'total':len(self.symbols),'symbol':None,'stage':'catalog','agents':[]}
  self.event('شروع دریافت داده بازار از منبع عمومی')
  try:
   ex=self.client()
   if self.market_cache is not None and time.monotonic()-self.market_cache_time<300:
    markets=self.market_cache
   else:
    try:
     markets=ex.catalog() if hasattr(ex,'catalog') else ex.load_markets()
     if not markets: raise ValueError('فهرست قراردادهای فعال خالی است')
     self.market_cache=markets; self.market_cache_time=time.monotonic(); self.market_cache_checked_at=time.time()
     with self.lock: self.data.update(catalog_status='live',catalog_checked_at=self.market_cache_checked_at)
     if self.factory is None:
      try: write_catalog(CATALOG_PATH,self.exchange_id,markets,self.market_cache_checked_at)
      except OSError: self.event('ثبت فهرست محلی بازار ناموفق بود','error')
    except Exception:
     if self.market_cache is None or not 0<=time.time()-self.market_cache_checked_at<=CATALOG_MAX_AGE:
      with self.lock: self.data.update(catalog_status='unavailable')
      raise
     markets=self.market_cache
     with self.lock: self.data.update(catalog_status='cached',catalog_checked_at=self.market_cache_checked_at)
     self.event('فهرست بازار از نسخه ذخیره‌شده استفاده می‌کند؛ وضعیت قرارداد ممکن است تغییر کرده باشد.','warning')
   universe=sorted(k for k,m in markets.items() if m.get('swap') and m.get('linear') and m.get('settle')=='USDT' and m.get('active') is not False)
   if self.factory is None and time.time()-self.market_caps_attempted_at>=900:
    self.market_caps_attempted_at=time.time()
    try:
     caps=fetch_market_caps()
     if not caps: raise ValueError('Empty market-cap response')
     self.market_caps=caps; self.market_caps_checked_at=time.time()
    except Exception: self.event('ارزش بازار فعلاً در دسترس نیست؛ از داده موجود استفاده می‌شود.','warning')
   caps=self.market_caps if 0<=time.time()-self.market_caps_checked_at<=3600 else {}
   turnover={}
   if hasattr(ex,'popularity'):
    try: turnover=ex.popularity()
    except Exception: self.event('ترتیب حجم معاملات در دسترس نیست؛ ترتیب پیش‌فرض نمایش داده می‌شود.','warning')
   with self.lock:
    self.catalog=rank_markets(universe,turnover,caps)
    self.data['market_caps']=caps; self.data['market_caps_checked_at']=self.market_caps_checked_at if caps else None
    self.data['catalog_order']='market_cap' if caps else 'turnover' if turnover else 'fallback'
    extra=(universe[self.rotation:]+universe[:self.rotation])[:3] if not self.factory else []
    self.rotation=(self.rotation+len(extra))%max(1,len(universe))
    batch=list(dict.fromkeys(filter(None,[self.data['focus'],*self.symbols,*extra])))
    self.data['progress']['total']=len(batch)
   for symbol in batch:
    with self.lock:
     if generation!=self.generation: return None
    with self.lock: self.data['progress'].update(symbol=symbol,stage='fetching',agents=[])
    self.event('بررسی قرارداد '+symbol)
    try:
     market=markets.get(symbol)
     if not market or not market.get('swap') or not market.get('linear') or market.get('settle')!='USDT' or market.get('active') is False: raise ValueError('قرارداد دائمی خطی USDT فعال نیست')
     raw=ex.fetch_ohlcv(symbol,'1h',limit=120)
     rows=[{'time':int(r[0]/1000),'open':r[1],'high':r[2],'low':r[3],'close':r[4],'volume':r[5]} for r in raw if r[0]/1000+3600<=now]
     with self.lock:
      if generation!=self.generation: return None
      self.data['progress']['stage']='analyzing'
     analysis=research.evaluate(rows,now=now)
     if not analysis['valid']: raise ValueError('; '.join(analysis['errors']))
     with self.lock:
      if generation!=self.generation: return None
      self.data['progress'].update(stage='enriching',agents=copy.deepcopy(analysis['agents']),agents_at=time.time(),last_candle=rows[-1]['time'])
     indicators=analysis['indicators']; p=indicators['price']; atr=indicators['atr']; direction='LONG' if analysis['action']=='WATCH_LONG' else 'SHORT' if analysis['action']=='AVOID' else 'WAIT'
     # Direction is a research label, not an order or a performance guarantee.
     data={'symbol':symbol,'direction':direction,'votes':analysis['votes'],'positive':analysis['positive'],'negative':analysis['negative'],'price':p,'stop':p-2*atr if direction=='LONG' else p+2*atr if direction=='SHORT' else None,'target':p+3*atr if direction=='LONG' else max(0,p-3*atr) if direction=='SHORT' else None,'atr':atr,'rsi':indicators['rsi'],'last_candle':rows[-1]['time'],'candles':rows[-60:],'agents':analysis['agents'],'funding_rate':None,'open_interest':None,'missing':[]}
     for capability,method,field,key in [('fetchFundingRate','fetch_funding_rate','fundingRate','funding_rate'),('fetchOpenInterest','fetch_open_interest','openInterestAmount','open_interest')]:
      if ex.has.get(capability):
       try:
        value=getattr(ex,method)(symbol).get(field)
        if isinstance(value,(int,float)) and __import__('math').isfinite(value): data[key]=value
        else: data['missing'].append(key)
       except Exception: data['missing'].append(key)
      else: data['missing'].append(key)
     try: data['diagnostics']=diagnostics.evaluate_votes(rows)
     except Exception:
      data['diagnostics']=None; data['missing'].append('diagnostics'); self.event(symbol+' · ارزیابی تاریخی در دسترس نیست','error')
     if feed is None:
      try: feed=headlines.fetch() if self.factory is None else []
      except Exception: feed=False; self.event('دریافت خبر ناموفق بود','error')
     observed=time.time()
     try: news=headlines.feature(feed,symbol,observed) if feed is not False else {'available':False,'vote':0,'headlines':[]}
     except Exception:
      news={'available':False,'vote':0,'headlines':[]}; self.event(symbol+' · پردازش خبر ناموفق بود','error')
     data['news']=news
     flow=None
     if hasattr(ex,'flow'):
      try: flow=ex.flow(symbol,time.time())
      except Exception: pass
     data['flow']=flow
     data['checked_at']=time.time()
     extra_votes=[{'name':'Large public prints','vote':flow['vote']}] if flow else []
     if self.factory is None:
      try: data['adaptive']=learner.observe(Path(__file__).resolve().parent/'data'/'learning.sqlite3',self.exchange_id,symbol,rows,data['agents']+extra_votes,news['vote'],time.time())
      except Exception:
       data['missing'].append('adaptive'); self.event(symbol+' · ارزیابی تطبیقی در دسترس نیست','error')
     data['missing']+=['order_book','whale_attribution']
     if not news['available']: data['missing'].append('news')
     results.append(data)
     with self.lock:
      if generation!=self.generation: return None
      self.data['results']=copy.deepcopy(results)
      self.data['errors']=copy.deepcopy(errors)
      self.data['last_scan']=time.time()
      self.data['agents']=copy.deepcopy(data['agents'])
      self.data['progress'].update(stage='complete',agents=[])
     self.event(symbol+' · نتیجه '+direction)
    except Exception as e:
     error=str(e)[:200]; errors.append({'symbol':symbol,'error':error}); self.event(symbol+' · '+error,'error')
     with self.lock:
      if generation==self.generation:
       self.data['errors']=copy.deepcopy(errors); self.data['progress'].update(stage='failed',agents=[])
       self.data['results']=[item for item in self.data['results'] if item['symbol']!=symbol]
       if self.data['selected'] and self.data['selected'].get('symbol')==symbol: self.data['selected']=None
    finally:
     with self.lock:
      if generation==self.generation: self.data['progress']['completed']+=1
   with self.lock:
    if generation!=self.generation: return None
   candidates=[r for r in results if r['direction']!='WAIT']
   selected=max(candidates,key=lambda x:abs(x['votes'])) if candidates else None
   state={'status':'running' if results else 'error','exchange':self.exchange_id,'last_scan':time.time(),'next_scan':time.time()+self.interval,'results':results,'errors':errors,'selected':selected,'scope':'USDT perpetual swaps'}
  except Exception as e:
   state={'status':'error','exchange':self.exchange_id,'last_scan':None,'next_scan':time.time()+self.interval,'results':[],'errors':[{'symbol':'*','error':str(e)[:200]}],'selected':None,'scope':'USDT perpetual swaps'}
   self.event('دریافت داده ناموفق بود: '+str(e)[:200],'error')
  try:
   Audit(Path(__file__).resolve().parent/'data'/'audit.sqlite3').record(state)
  except Exception:
   self.event('ثبت گزارش پایدار ناموفق بود', 'error')
  self.event('اسکن پایان یافت؛ '+str(len(results))+' بازار بررسی شد', 'info' if results else 'error')
  with self.lock:
   if generation!=self.generation: return None
   self.data.update(state); self.data['progress'].update(symbol=None,stage='idle',agents=[])
   display=selected if results else None
   if not display and results: display=results[0]
   if display:
    self.data['agents']=copy.deepcopy(display['agents'])
   else:
    self.data['agents']=[{'name':name,'role':role,'status':'بدون داده','detail':'تحلیل اجرا نشد؛ اتصال یا ورودی در دسترس نیست'} for name,role in ROLES]
  return state
 def loop(self):
  failures=0
  while not self.stop_event.is_set():
   state=self.run_once()
   failures=failures+1 if state and state['status']=='error' else 0
   delay=min(self.interval,15*2**min(failures-1,4)) if failures else self.interval
   with self.lock:
    if state is not None: self.data['next_scan']=time.time()+delay
   self.wake_event.wait(delay); self.wake_event.clear()
 def start(self):
  if not self.thread or not self.thread.is_alive():
   self.thread=threading.Thread(target=self.loop,name='futures-scanner',daemon=True); self.thread.start()
 def stop(self): self.stop_event.set(); self.wake_event.set()
