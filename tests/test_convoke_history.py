import unittest
from unittest.mock import patch, Mock
from convoke_auth import fetch_history

def response(page, rows, limit=2, status=200):
    r=Mock(status_code=status)
    r.json.return_value={"page":page,"limit":limit,"data":rows}
    return r

class HistoryTests(unittest.TestCase):
    @patch("convoke_auth.requests.get")
    def test_pages_and_overlap(self,get):
        get.side_effect=[response(1,[{"matchId":"a"},{"matchId":"b"}]),response(2,[{"matchId":"b"},{"matchId":"c"}]),response(3,[])]
        status,rows=fetch_history("test")
        self.assertEqual(status,200)
        self.assertEqual([r["matchId"] for r in rows],["a","b","c"])
        self.assertEqual([c.kwargs["params"]["page"] for c in get.call_args_list],[1,2,3])

    @patch("convoke_auth.requests.get")
    def test_repeated_page(self,get):
        get.side_effect=[response(1,[{"matchId":"a"},{"matchId":"b"}]),response(2,[{"matchId":"a"},{"matchId":"b"}])]
        with self.assertRaises(ValueError):
            fetch_history("test")

    @patch("convoke_auth.requests.get")
    def test_later_auth_failure_discards_partial_results(self,get):
        get.side_effect=[response(1,[{"matchId":"a"},{"matchId":"b"}]),response(2,[],status=401)]
        self.assertEqual(fetch_history("test"),(401,None))

if __name__=="__main__":
    unittest.main()
