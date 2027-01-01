import unittest
from unittest.mock import patch

from futures_test import replay, HOUR, WARMUP


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(time=index*HOUR, open=100, close=100, high=101, low=99, volume=1)
                     for index in range(WARMUP+9)]
        self.rates = {WARMUP*HOUR: .002, (WARMUP+8)*HOUR: .001}

    def test_short_funding_and_fee_reconciliation(self):
        signal = dict(action='AVOID', stop_reference=102, target_reference=97)
        with patch('research.evaluate', return_value=dict(signal, votes=-3)) as predict:
            result, trades = replay(self.rows, self.rates, fee=.001, slip=0)
        self.assertEqual(predict.call_args.args[0], self.rows[:WARMUP])
        self.assertAlmostEqual(trades[0]['funding_cost'], -.1)
        self.assertAlmostEqual(result['final'], 9999.9)

    def test_next_open_and_stop_first(self):
        self.rows[WARMUP].update(open=101, high=105, low=95)
        signal = dict(action='WATCH_LONG', stop_reference=98, target_reference=103, votes=3)
        with patch('research.evaluate', side_effect=[signal]+[dict(action='NO_SIGNAL')]*8):
            result, trades = replay(self.rows, self.rates, fee=0, slip=0)
        self.assertEqual(trades[0]['entry'],101)
        self.assertEqual(trades[0]['exit'],98)
        self.assertAlmostEqual(result['final'], 10000 - 300/101)

    def test_missing_funding_is_not_zero(self):
        with self.assertRaises(ValueError):
            replay(self.rows, {})
