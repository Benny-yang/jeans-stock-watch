"""決定要不要提醒：
- 補貨：上次沒貨（或第一次檢查）→ 這次有貨，立刻提醒。
- 仍有貨：持續有貨時，距離上次提醒滿 30 分鐘再提醒一次。
- 同一波補貨（含第一次）最多提醒 MAX_ALERTS_PER_RESTOCK 次，避免一直有貨時耗盡 LINE 額度。
- 賣完後清掉提醒時間與次數，下次補貨重新算。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .stock_page import SizeStock

REMIND_INTERVAL = timedelta(minutes=30)
MAX_ALERTS_PER_RESTOCK = 3
# GitHub 排程啟動時間會飄移幾十秒到幾分鐘，兩次執行的間隔可能只有 29 分多；
# 容許 2 分鐘誤差，避免「差幾秒沒滿 30 分」而拖到下一輪（45 分）才提醒。
SCHEDULE_TOLERANCE = timedelta(minutes=2)


@dataclass(frozen=True)
class SizeState:
    is_in_stock: bool
    last_alert_at: datetime | None = None
    alert_count: int = 0


@dataclass(frozen=True)
class AlertPlan:
    restocked: list[str]
    still_in_stock: list[str]

    @property
    def alerted_sizes(self) -> list[str]:
        return self.restocked + self.still_in_stock


def _is_reminder_due(previous: SizeState, now: datetime) -> bool:
    if previous.alert_count >= MAX_ALERTS_PER_RESTOCK:
        return False
    if previous.last_alert_at is None:
        return True
    return now - previous.last_alert_at >= REMIND_INTERVAL - SCHEDULE_TOLERANCE


def plan_alerts(previous: dict[str, SizeState], current: dict[str, SizeStock], now: datetime) -> AlertPlan:
    restocked, still_in_stock = [], []
    for size, stock in current.items():
        if not stock.is_in_stock:
            continue
        before = previous.get(size, SizeState(is_in_stock=False))
        if not before.is_in_stock:
            restocked.append(size)
        elif _is_reminder_due(before, now):
            still_in_stock.append(size)
    return AlertPlan(restocked=restocked, still_in_stock=still_in_stock)


def next_state(previous: dict[str, SizeState], current: dict[str, SizeStock],
               plan: AlertPlan, now: datetime) -> dict[str, SizeState]:
    """推播成功後才呼叫：有提醒的尺寸記下時間並累加次數，賣完的尺寸清掉時間與次數。"""
    state = {}
    for size, stock in current.items():
        if not stock.is_in_stock:
            state[size] = SizeState(is_in_stock=False)
        elif size in plan.restocked:
            state[size] = SizeState(is_in_stock=True, last_alert_at=now, alert_count=1)
        elif size in plan.still_in_stock:
            state[size] = SizeState(is_in_stock=True, last_alert_at=now, alert_count=previous[size].alert_count + 1)
        else:
            state[size] = previous[size]
    return state


def state_from_json(raw: dict) -> dict[str, SizeState]:
    """讀狀態檔；相容舊格式 {"33": false}。"""
    state = {}
    for size, value in raw.items():
        if isinstance(value, bool):
            state[size] = SizeState(is_in_stock=value)
        else:
            alerted = value.get("last_alert_at")
            state[size] = SizeState(is_in_stock=value["in_stock"],
                                    last_alert_at=datetime.fromisoformat(alerted) if alerted else None,
                                    alert_count=value.get("alert_count", 0))
    return state


def state_to_json(state: dict[str, SizeState]) -> dict:
    return {
        size: {"in_stock": item.is_in_stock,
               "last_alert_at": item.last_alert_at.isoformat(timespec="seconds") if item.last_alert_at else None,
               "alert_count": item.alert_count}
        for size, item in state.items()
    }


def build_alert_text(product_name: str, plan: AlertPlan, product_url: str) -> str:
    lines = [f"【庫存提醒】{product_name}"]
    if plan.restocked:
        lines.append(f"尺寸 {'、'.join(plan.restocked)} 補貨了，現在有貨")
    if plan.still_in_stock:
        lines.append(f"尺寸 {'、'.join(plan.still_in_stock)} 還有貨（每 30 分鐘提醒一次，同一波最多 {MAX_ALERTS_PER_RESTOCK} 次）")
    lines.append(f"快去下單：\n{product_url}")
    return "\n".join(lines)
