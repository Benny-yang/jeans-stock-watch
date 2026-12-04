import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from watcher import __main__ as main
from watcher.alerts import build_alert_text, find_restocked_sizes, to_state
from watcher.line_client import LinePushError, broadcast_text
from watcher.stock_page import SizeStock, StockPageError, parse_size_stocks, pick_sizes


def make_page(options: dict[str, str]) -> str:
    """產生跟商品頁相同結構的 HTML；options 為 {option value: 顯示文字}。"""
    rows = "\n".join(f'<option value="{value}">{label}' for value, label in options.items())
    return f"""<html><body>
<select id="classcategory_id1" name="classcategory_id1" class="form-control">
<option value="__unselected">選択してください
{rows}
</select>
<select name="quantity"><option value="1">1</option></select>
</body></html>"""


SAMPLE_PAGE = make_page({"91": "28", "92": "29(品切れ中)", "96": "33(品切れ中)", "97": "34"})


class ParseSizeStocksTest(unittest.TestCase):
    def test_marks_sold_out_and_in_stock_sizes(self):
        stocks = parse_size_stocks(SAMPLE_PAGE)
        self.assertEqual(list(stocks), ["28", "29", "33", "34"])
        self.assertTrue(stocks["28"].is_in_stock)
        self.assertFalse(stocks["33"].is_in_stock)
        self.assertTrue(stocks["34"].is_in_stock)

    def test_ignores_options_of_other_selects(self):
        self.assertNotIn("1", parse_size_stocks(SAMPLE_PAGE))

    def test_handles_closed_option_tags(self):
        page = SAMPLE_PAGE.replace('34\n', '34</option>\n')
        self.assertTrue(parse_size_stocks(page)["34"].is_in_stock)

    def test_raises_when_size_select_missing(self):
        with self.assertRaises(StockPageError):
            parse_size_stocks("<html><body>メンテナンス中</body></html>")


class PickSizesTest(unittest.TestCase):
    def test_keeps_only_wanted_sizes(self):
        picked = pick_sizes(parse_size_stocks(SAMPLE_PAGE), ["33", "34"])
        self.assertEqual(list(picked), ["33", "34"])

    def test_raises_when_wanted_size_missing(self):
        with self.assertRaisesRegex(StockPageError, "35"):
            pick_sizes(parse_size_stocks(SAMPLE_PAGE), ["33", "35"])


class AlertsTest(unittest.TestCase):
    current = {"33": SizeStock("33", False), "34": SizeStock("34", True)}

    def test_alerts_when_sold_out_becomes_in_stock(self):
        self.assertEqual(find_restocked_sizes({"33": False, "34": False}, self.current), ["34"])

    def test_alerts_on_first_check_when_in_stock(self):
        self.assertEqual(find_restocked_sizes({}, self.current), ["34"])

    def test_no_repeat_alert_while_still_in_stock(self):
        self.assertEqual(find_restocked_sizes({"33": False, "34": True}, self.current), [])

    def test_state_round_trip(self):
        self.assertEqual(to_state(self.current), {"33": False, "34": True})

    def test_alert_text_contains_sizes_and_url(self):
        text = build_alert_text("蝦夷ジーンズ", ["33", "34"], "https://example.com/p")
        self.assertIn("33、34", text)
        self.assertIn("https://example.com/p", text)


class FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.line.me", code, "err", {}, io.BytesIO(b'{"message":"bad"}'))


class PushTextTest(unittest.TestCase):
    def test_broadcasts_text(self):
        opener = mock.Mock(return_value=FakeResponse())
        broadcast_text("hi", token="tok", opener=opener)
        request = opener.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/broadcast"))
        self.assertEqual(json.loads(request.data), {"messages": [{"type": "text", "text": "hi"}]})
        self.assertEqual(request.get_header("Authorization"), "Bearer tok")

    def test_retries_on_server_error_then_succeeds(self):
        opener = mock.Mock(side_effect=[http_error(503), FakeResponse()])
        sleep = mock.Mock()
        broadcast_text("hi", token="tok", opener=opener, sleep=sleep)
        self.assertEqual(opener.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_does_not_retry_on_client_error(self):
        opener = mock.Mock(side_effect=http_error(401))
        with self.assertRaisesRegex(LinePushError, "401"):
            broadcast_text("hi", token="tok", opener=opener, sleep=mock.Mock())
        self.assertEqual(opener.call_count, 1)

    def test_error_message_hides_token(self):
        opener = mock.Mock(side_effect=http_error(400))
        with self.assertRaises(LinePushError) as caught:
            broadcast_text("hi", token="secret-token", opener=opener, sleep=mock.Mock())
        self.assertNotIn("secret-token", str(caught.exception))

    def test_requires_credentials(self):
        with self.assertRaises(LinePushError):
            broadcast_text("hi", token="")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state_file = Path(self.directory.name) / "state.json"
        self.config = main.WatchConfig(product_url="https://example.com/p", product_name="蝦夷",
                                       sizes=["33", "34"], state_file=self.state_file, is_dry_run=False)
        self.env = {"LINE_CHANNEL_TOKEN": "tok"}

    def tearDown(self):
        self.directory.cleanup()

    def run_with_page(self, page: str) -> mock.Mock:
        with mock.patch.object(main, "fetch_page", return_value=page), \
                mock.patch.object(main, "broadcast_text") as push, \
                mock.patch("builtins.print"):
            main.run(self.config, self.env)
        return push

    def test_pushes_and_saves_state_on_restock(self):
        push = self.run_with_page(SAMPLE_PAGE)
        push.assert_called_once()
        self.assertIn("34", push.call_args.args[0])
        self.assertEqual(json.loads(self.state_file.read_text()), {"33": False, "34": True})

    def test_second_run_does_not_push_again(self):
        self.run_with_page(SAMPLE_PAGE)
        self.run_with_page(SAMPLE_PAGE).assert_not_called()

    def test_keeps_old_state_when_push_fails(self):
        self.state_file.write_text('{"33": false, "34": false}')
        with mock.patch.object(main, "fetch_page", return_value=SAMPLE_PAGE), \
                mock.patch.object(main, "broadcast_text", side_effect=LinePushError("x")), \
                mock.patch("builtins.print"):
            with self.assertRaises(LinePushError):
                main.run(self.config, self.env)
        self.assertEqual(json.loads(self.state_file.read_text()), {"33": False, "34": False})

    def test_dry_run_neither_pushes_nor_writes_state(self):
        self.config = main.WatchConfig(**{**self.config.__dict__, "is_dry_run": True})
        self.run_with_page(SAMPLE_PAGE).assert_not_called()
        self.assertFalse(self.state_file.exists())


class ConfigTest(unittest.TestCase):
    def test_parses_sizes(self):
        config = main.WatchConfig.from_env({"PRODUCT_URL": "u", "SIZES": "33, 34"})
        self.assertEqual(config.sizes, ["33", "34"])

    def test_requires_url_and_sizes(self):
        with self.assertRaises(SystemExit):
            main.WatchConfig.from_env({"SIZES": "33"})


if __name__ == "__main__":
    unittest.main()
