import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from watcher import __main__ as main
from datetime import datetime, timedelta, timezone

from watcher.alerts import (AlertPlan, SizeState, build_alert_text, next_state, plan_alerts,
                            state_from_json, state_to_json)
from watcher.line_client import LinePushError, push_text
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


NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


class AlertsTest(unittest.TestCase):
    current = {"33": SizeStock("33", False), "34": SizeStock("34", True)}

    def plan(self, previous):
        return plan_alerts(previous, self.current, NOW)

    def test_restock_alerts_immediately(self):
        plan = self.plan({"33": SizeState(False), "34": SizeState(False)})
        self.assertEqual((plan.restocked, plan.still_in_stock), (["34"], []))

    def test_first_check_in_stock_counts_as_restock(self):
        self.assertEqual(self.plan({}).restocked, ["34"])

    def test_no_reminder_within_30_minutes(self):
        plan = self.plan({"34": SizeState(True, NOW - timedelta(minutes=15))})
        self.assertEqual(plan.alerted_sizes, [])

    def test_reminds_after_30_minutes(self):
        plan = self.plan({"34": SizeState(True, NOW - timedelta(minutes=30))})
        self.assertEqual((plan.restocked, plan.still_in_stock), ([], ["34"]))

    def test_tolerates_schedule_drift(self):
        plan = self.plan({"34": SizeState(True, NOW - timedelta(minutes=29))})
        self.assertEqual(plan.still_in_stock, ["34"])

    def test_stops_after_three_alerts(self):
        plan = self.plan({"34": SizeState(True, NOW - timedelta(hours=1), alert_count=3)})
        self.assertEqual(plan.alerted_sizes, [])

    def test_third_alert_still_sent(self):
        plan = self.plan({"34": SizeState(True, NOW - timedelta(minutes=30), alert_count=2)})
        self.assertEqual(plan.still_in_stock, ["34"])

    def test_old_state_without_alert_time_reminds(self):
        self.assertEqual(self.plan({"34": SizeState(True)}).still_in_stock, ["34"])

    def test_next_state_records_alert_time_and_clears_sold_out(self):
        previous = {"33": SizeState(True, NOW - timedelta(hours=1)), "34": SizeState(False)}
        state = next_state(previous, self.current, AlertPlan(["34"], []), NOW)
        self.assertEqual(state, {"33": SizeState(False), "34": SizeState(True, NOW, alert_count=1)})

    def test_next_state_counts_reminders(self):
        previous = {"34": SizeState(True, NOW - timedelta(minutes=30), alert_count=1)}
        state = next_state(previous, self.current, AlertPlan([], ["34"]), NOW)
        self.assertEqual(state["34"], SizeState(True, NOW, alert_count=2))

    def test_next_state_keeps_alert_time_when_not_alerted(self):
        earlier = NOW - timedelta(minutes=15)
        state = next_state({"34": SizeState(True, earlier)}, self.current, AlertPlan([], []), NOW)
        self.assertEqual(state["34"].last_alert_at, earlier)

    def test_state_json_round_trip(self):
        state = {"33": SizeState(False), "34": SizeState(True, NOW, alert_count=2)}
        self.assertEqual(state_from_json(json.loads(json.dumps(state_to_json(state)))), state)

    def test_reads_legacy_bool_state(self):
        self.assertEqual(state_from_json({"33": False, "34": True}),
                         {"33": SizeState(False), "34": SizeState(True)})

    def test_alert_text_separates_restock_and_reminder(self):
        text = build_alert_text("蝦夷", AlertPlan(["33"], ["34"]), "https://example.com/p")
        self.assertIn("尺寸 33 補貨了", text)
        self.assertIn("尺寸 34 還有貨", text)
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
    def test_sends_push_to_user(self):
        opener = mock.Mock(return_value=FakeResponse())
        push_text("hi", token="tok", user_id="U123", opener=opener)
        request = opener.call_args.args[0]
        self.assertEqual(json.loads(request.data)["to"], "U123")
        self.assertEqual(request.get_header("Authorization"), "Bearer tok")

    def test_retries_on_server_error_then_succeeds(self):
        opener = mock.Mock(side_effect=[http_error(503), FakeResponse()])
        sleep = mock.Mock()
        push_text("hi", token="tok", user_id="U123", opener=opener, sleep=sleep)
        self.assertEqual(opener.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_does_not_retry_on_client_error(self):
        opener = mock.Mock(side_effect=http_error(401))
        with self.assertRaisesRegex(LinePushError, "401"):
            push_text("hi", token="tok", user_id="U123", opener=opener, sleep=mock.Mock())
        self.assertEqual(opener.call_count, 1)

    def test_error_message_hides_token(self):
        opener = mock.Mock(side_effect=http_error(400))
        with self.assertRaises(LinePushError) as caught:
            push_text("hi", token="secret-token", user_id="U123", opener=opener, sleep=mock.Mock())
        self.assertNotIn("secret-token", str(caught.exception))

    def test_requires_credentials(self):
        with self.assertRaises(LinePushError):
            push_text("hi", token="", user_id="U123")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state_file = Path(self.directory.name) / "state.json"
        self.config = main.WatchConfig(product_url="https://example.com/p", product_name="蝦夷",
                                       sizes=["33", "34"], state_file=self.state_file, is_dry_run=False)
        self.env = {"LINE_CHANNEL_TOKEN": "tok", "LINE_USER_ID": "U123"}

    def tearDown(self):
        self.directory.cleanup()

    def run_with_page(self, page: str, now: datetime = NOW) -> mock.Mock:
        with mock.patch.object(main, "fetch_page", return_value=page), \
                mock.patch.object(main, "push_text") as push, \
                mock.patch("builtins.print"):
            main.run(self.config, self.env, now=now)
        return push

    def test_pushes_and_saves_state_on_restock(self):
        push = self.run_with_page(SAMPLE_PAGE)
        push.assert_called_once()
        self.assertIn("34", push.call_args.args[0])
        self.assertEqual(json.loads(self.state_file.read_text()), {
            "33": {"in_stock": False, "last_alert_at": None, "alert_count": 0},
            "34": {"in_stock": True, "last_alert_at": "2026-12-04T12:00:00+00:00", "alert_count": 1}})

    def test_run_15_minutes_later_does_not_push(self):
        self.run_with_page(SAMPLE_PAGE)
        self.run_with_page(SAMPLE_PAGE, now=NOW + timedelta(minutes=15)).assert_not_called()

    def test_still_in_stock_reminds_every_30_minutes(self):
        self.run_with_page(SAMPLE_PAGE)
        self.run_with_page(SAMPLE_PAGE, now=NOW + timedelta(minutes=15))
        push = self.run_with_page(SAMPLE_PAGE, now=NOW + timedelta(minutes=30))
        push.assert_called_once()
        self.assertIn("34 還有貨", push.call_args.args[0])

    def test_three_alerts_then_silent_until_sold_out_and_restocked(self):
        sold_out_page = make_page({"96": "33(品切れ中)", "97": "34(品切れ中)"})
        pushes = [self.run_with_page(SAMPLE_PAGE, now=NOW + timedelta(minutes=30 * step)).called
                  for step in range(5)]
        self.assertEqual(pushes, [True, True, True, False, False])
        self.run_with_page(sold_out_page, now=NOW + timedelta(hours=3)).assert_not_called()
        self.run_with_page(SAMPLE_PAGE, now=NOW + timedelta(hours=4)).assert_called_once()

    def test_keeps_old_state_when_push_fails(self):
        self.state_file.write_text('{"33": false, "34": false}')
        with mock.patch.object(main, "fetch_page", return_value=SAMPLE_PAGE), \
                mock.patch.object(main, "push_text", side_effect=LinePushError("x")), \
                mock.patch("builtins.print"):
            with self.assertRaises(LinePushError):
                main.run(self.config, self.env, now=NOW)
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
