"""解析 EC-CUBE 商品頁的尺寸選單，判斷各尺寸有沒有貨。

商品頁的尺寸下拉選單長這樣：
    <select id="classcategory_id1" name="classcategory_id1">
      <option value="__unselected">選択してください
      <option value="91">28
      <option value="92">29(品切れ中)
售完的尺寸後面會加「(品切れ中)」。
"""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser

SIZE_SELECT_NAME = "classcategory_id1"
SOLD_OUT_MARK = "品切れ中"
UNSELECTED_VALUE = "__unselected"


class StockPageError(ValueError):
    """頁面結構跟預期不同（找不到尺寸選單或指定尺寸），需要人工檢查。"""


@dataclass(frozen=True)
class SizeStock:
    size: str
    is_in_stock: bool


class _SizeOptionParser(HTMLParser):
    """收集尺寸選單裡每個 option 的文字。"""

    def __init__(self) -> None:
        super().__init__()
        self.option_labels: list[str] = []
        self.has_size_select = False
        self._is_inside_size_select = False
        self._current_label: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "select" and attributes.get("name") == SIZE_SELECT_NAME:
            self.has_size_select = True
            self._is_inside_size_select = True
        elif tag == "option" and self._is_inside_size_select:
            self._finish_option()
            if attributes.get("value") != UNSELECTED_VALUE:
                self._current_label = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "option":
            self._finish_option()
        elif tag == "select" and self._is_inside_size_select:
            self._finish_option()
            self._is_inside_size_select = False

    def handle_data(self, text: str) -> None:
        if self._current_label is not None:
            self._current_label.append(text)

    def _finish_option(self) -> None:
        if self._current_label is not None:
            self.option_labels.append("".join(self._current_label).strip())
            self._current_label = None


def _to_size_stock(label: str) -> SizeStock:
    is_sold_out = SOLD_OUT_MARK in label
    size = label.split("(")[0].strip()
    return SizeStock(size=size, is_in_stock=not is_sold_out)


def parse_size_stocks(html: str) -> dict[str, SizeStock]:
    """回傳 {尺寸: SizeStock}；找不到尺寸選單時拋 StockPageError。"""
    parser = _SizeOptionParser()
    parser.feed(html)
    parser.close()
    if not parser.has_size_select:
        raise StockPageError(f"頁面找不到尺寸選單（select name={SIZE_SELECT_NAME}）")
    stocks = [_to_size_stock(label) for label in parser.option_labels if label]
    return {stock.size: stock for stock in stocks}


def pick_sizes(stocks: dict[str, SizeStock], wanted_sizes: list[str]) -> dict[str, SizeStock]:
    """只留下要追蹤的尺寸；有任何尺寸不在頁面上就拋 StockPageError。"""
    missing = [size for size in wanted_sizes if size not in stocks]
    if missing:
        raise StockPageError(f"頁面沒有尺寸 {', '.join(missing)}（現有：{', '.join(stocks)}）")
    return {size: stocks[size] for size in wanted_sizes}
