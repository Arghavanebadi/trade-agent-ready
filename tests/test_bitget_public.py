import unittest
from unittest.mock import patch
from bitget_public import BitgetPublic

class PublicDataTests(unittest.TestCase):
 def test_catalog_filters_inactive_and_invalid(self):
  rows=[{'baseCoin':'BTC','symbol':'BTCUSDT','quoteCoin':'USDT','symbolStatus':'normal','symbolType':'perpetual'}, {'baseCoin':'ETH','symbol':'ETHUSDT','quoteCoin':'USDT','symbolStatus':'off'}]
  with patch.object(BitgetPublic,'api',return_value=rows):
   self.assertEqual(list(BitgetPublic().catalog()),['BTC/USDT:USDT'])

 def test_candles_are_sorted_and_symbol_validated(self):
  rows=[['2000','2','3','1','2','7'],['1000','1','2','1','2','4']]
  with patch.object(BitgetPublic,'api',return_value=rows):
   self.assertEqual([row[0] for row in BitgetPublic().fetch_ohlcv('BTC/USDT:USDT')],[1000,2000])
   with self.assertRaises(ValueError): BitgetPublic().fetch_ohlcv('../BTC')
