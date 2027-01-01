"""Download a validated snapshot of closed hourly futures bars and funding."""
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

from bitget_public import BitgetPublic
from research import validate

HOUR = 3600
DAYS = 84
WARMUP = 120
SYMBOLS = ('BTCUSDT', 'ETHUSDT', 'SOLUSDT')


def capture(symbol, end):
    market = BitgetPublic()
    start = end - DAYS * 24 * HOUR
    cursor = end
    bars = {}
    while cursor > start - WARMUP * HOUR:
        page = market.api('history-candles', dict(symbol=symbol, granularity='1H',
                                                  limit=200, endTime=cursor * 1000))
        for row in page:
            stamp = int(row[0]) // 1000
            if stamp >= cursor or stamp in bars or int(row[0]) % 3600000:
                raise ValueError('Duplicate or misaligned candle')
            bars[stamp] = dict(time=stamp, **dict(zip(
                ('open','high','low','close','volume'), map(float, row[1:6]))))
        if not page:
            raise ValueError('History unavailable')
        cursor = min(bars)
    rows = [bars[stamp] for stamp in range(start-WARMUP*HOUR, end, HOUR)]
    errors = validate(rows, end)
    if errors:
        raise ValueError(errors)
    funding = {}
    for number in range(1, 5):
        page = market.api('history-fund-rate', dict(symbol=symbol, pageSize=100, pageNo=number))
        for record in page:
            stamp = int(record['fundingTime']) // 1000
            rate = float(record['fundingRate'])
            if record['symbol'] != symbol or not math.isfinite(rate) or stamp in funding:
                raise ValueError('Invalid funding record')
            funding[stamp] = rate
        if min(funding) <= start:
            break
    rates = {stamp:rate for stamp,rate in funding.items() if start <= stamp < end}
    if set(rates) != set(range(start, end, 8*HOUR)):
        raise ValueError(f'{symbol}: incomplete or non-8h funding series ({len(rates)})')
    return dict(symbol=symbol, end=end, rows=rows, rates=rates, source='public mix market v2')


if __name__ == '__main__':
    cutoff = int(time.time() // 86400) * 86400
    directory = Path('data') / datetime.fromtimestamp(cutoff,timezone.utc).date().isoformat()
    directory.mkdir(parents=True, exist_ok=True)
    for symbol in SYMBOLS:
        snapshot = capture(symbol, cutoff)
        (directory / (symbol+'.json')).write_text(json.dumps(snapshot), encoding='utf8')
        print(directory, symbol, len(snapshot['rows']), len(snapshot['rates']), flush=True)
