"""進入點：python -m watcher

環境變數：
  PRODUCT_URL         商品頁網址
  PRODUCT_NAME        推播裡顯示的商品名稱
  SIZES               要追蹤的尺寸，逗號分隔，例如 33,34
  STATE_FILE          上次檢查結果存放位置（預設 state.json）
  LINE_CHANNEL_TOKEN  LINE Messaging API 的 Channel access token
  LINE_USER_ID        要收提醒的 User ID
  DRY_RUN=1           只檢查、印結果，不推播也不寫狀態檔
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .alerts import SizeState, build_alert_text, next_state, plan_alerts, state_from_json, state_to_json
from .line_client import push_text
from .stock_page import parse_size_stocks, pick_sizes

USER_AGENT = "Mozilla/5.0 (compatible; jeans-stock-watch/1.0)"


@dataclass(frozen=True)
class WatchConfig:
    product_url: str
    product_name: str
    sizes: list[str]
    state_file: Path
    is_dry_run: bool

    @classmethod
    def from_env(cls, env: dict[str, str]) -> "WatchConfig":
        sizes = [size.strip() for size in env.get("SIZES", "").split(",") if size.strip()]
        if not env.get("PRODUCT_URL") or not sizes:
            raise SystemExit("請設定 PRODUCT_URL 與 SIZES")
        return cls(product_url=env["PRODUCT_URL"], product_name=env.get("PRODUCT_NAME", "商品"),
                   sizes=sizes, state_file=Path(env.get("STATE_FILE", "state.json")),
                   is_dry_run=env.get("DRY_RUN") == "1")


def fetch_page(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


def load_state(path: Path) -> dict[str, SizeState]:
    return state_from_json(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else {}


def save_state(path: Path, state: dict[str, SizeState]) -> None:
    path.write_text(json.dumps(state_to_json(state), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(config: WatchConfig, env: dict[str, str], now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    current = pick_sizes(parse_size_stocks(fetch_page(config.product_url)), config.sizes)
    summary = "、".join(f"{size}:{'有貨' if stock.is_in_stock else '售完'}" for size, stock in current.items())
    print(f"檢查結果 {summary}")
    if config.is_dry_run:
        return
    previous = load_state(config.state_file)
    plan = plan_alerts(previous, current, now)
    if plan.alerted_sizes:
        push_text(build_alert_text(config.product_name, plan, config.product_url),
                  token=env.get("LINE_CHANNEL_TOKEN", ""), user_id=env.get("LINE_USER_ID", ""))
        print(f"已推播：{'、'.join(plan.alerted_sizes)}")
    save_state(config.state_file, next_state(previous, current, plan, now))


if __name__ == "__main__":
    environment = dict(os.environ)
    try:
        run(WatchConfig.from_env(environment), environment)
    except Exception as error:  # 失敗讓 job 變紅，GitHub 會寄信通知
        print(f"檢查失敗：{type(error).__name__}: {error}", file=sys.stderr)
        sys.exit(1)
