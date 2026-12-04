"""決定要不要提醒：只有「上次沒貨（或第一次檢查）→ 這次有貨」才提醒，
同一個尺寸持續有貨時不重複推播，賣完後再補貨會再提醒一次。"""
from __future__ import annotations

from .stock_page import SizeStock


def find_restocked_sizes(previous_in_stock: dict[str, bool], current: dict[str, SizeStock]) -> list[str]:
    return [
        size
        for size, stock in current.items()
        if stock.is_in_stock and not previous_in_stock.get(size, False)
    ]


def to_state(current: dict[str, SizeStock]) -> dict[str, bool]:
    return {size: stock.is_in_stock for size, stock in current.items()}


def build_alert_text(product_name: str, restocked_sizes: list[str], product_url: str) -> str:
    sizes = "、".join(restocked_sizes)
    return f"【補貨提醒】{product_name}\n尺寸 {sizes} 現在有貨，快去下單：\n{product_url}"
