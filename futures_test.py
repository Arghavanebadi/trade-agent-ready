"""Replay fixed dashboard signals on historical hourly perpetual contracts."""
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import research
from history_fetch import HOUR, SYMBOLS, WARMUP


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def replay(rows, rates, fee=.0006, slip=.0005):
    errors = research.validate(rows)
    if errors or len(rows) <= WARMUP or not (0 <= fee < 1 and 0 <= slip < 1):
        raise ValueError(errors or 'Invalid parameters')
    expected = {row['time'] for row in rows[WARMUP:] if row['time'] % (8*HOUR) == 0}
    if set(rates) != expected or not all(math.isfinite(rate) for rate in rates.values()):
        raise ValueError('Incomplete funding')
    balance = peak = 10000.
    drawdown = 0.
    position = None
    trades = []
    skipped = 0
    for index in range(WARMUP, len(rows)):
        bar = rows[index]
        stamp, opening = bar['time'], bar['open']
        if position:
            funding = units * opening * rates.get(stamp, 0)
            balance -= funding
            position['funding_cost'] += funding
        else:
            signal = research.evaluate(rows[index-WARMUP:index], now=stamp)
            side = {'WATCH_LONG': 1, 'AVOID': -1}.get(signal['action'])
            if not side:
                continue
            stop, target = signal['stop_reference'], signal['target_reference']
            fill = opening * (1 + side*slip)
            if min(side*(fill-stop), side*(target-fill), side*(opening-stop), side*(target-opening)) <= 0:
                skipped += 1
                continue
            units = side * balance * .01 / fill
            position = dict(entry_utc=utc(stamp), side='LONG' if side>0 else 'SHORT',
                            entry=fill, stop=stop, target=target, funding_cost=0.,
                            units=abs(units), votes=signal['votes'])
            balance -= abs(units) * fill * fee
        adverse, favorable = (bar['low'], bar['high']) if side>0 else (bar['high'], bar['low'])
        price = None
        if side*(opening-stop) <= 0:
            price, reason = opening, 'gap_stop'
        elif side*(opening-target) >= 0:
            price, reason = target, 'gap_target'
        elif side*(adverse-stop) <= 0:
            price, reason = stop, 'stop'
        elif side*(favorable-target) >= 0:
            price, reason = target, 'target'
        elif index == len(rows)-1:
            price, reason = bar['close'], 'end'
        if price is not None:
            exit_fill = price*(1-side*slip)
            gross = units*(exit_fill-fill)
            fees = abs(units)*(fill+exit_fill)*fee
            balance += gross - abs(units)*exit_fill*fee
            trades.append(dict(**position, exit_bar_utc=utc(stamp), exit=exit_fill, reason=reason,
                               fees=fees, net=gross-fees-position['funding_cost']))
            position = None
        equity = balance + (units*(bar['close']-fill) if position else 0)
        peak = max(peak, equity)
        drawdown = max(drawdown, 1-equity/peak)
    wins = sum(trade['net']>0 for trade in trades)
    return dict(start=utc(rows[WARMUP]['time']), end_exclusive=utc(rows[-1]['time']+HOUR),
                hours=len(rows)-WARMUP, trades=len(trades), skipped=skipped, initial=10000,
                final=balance, net_pct=(balance/10000-1)*100, max_dd_pct=drawdown*100,
                wins=wins, fee=fee, slip=slip, funding_events=len(rates),
                win_pct=100*wins/len(trades) if trades else None), trades


def run(directory):
    summaries = {}
    ledger = []
    for symbol in SYMBOLS:
        data = json.loads((directory/(symbol+'.json')).read_text())
        rows = data['rows']
        if data['symbol'] != symbol or rows[-1]['time']+HOUR != data['end']:
            raise ValueError('Snapshot mismatch')
        rates = {int(stamp):value for stamp,value in data['rates'].items()}
        summary, trades = replay(rows, rates)
        summaries[symbol] = summary
        ledger.extend(dict(symbol=symbol, **trade) for trade in trades)
        print(symbol, summary)
    if ledger:
        with open('trades.csv','w',newline='',encoding='utf8') as output:
            writer = csv.DictWriter(output,fieldnames=ledger[0])
            writer.writeheader()
            writer.writerows(ledger)
    Path('backtest.json').write_text(json.dumps(summaries,indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    run(Path(sys.argv[1]))
