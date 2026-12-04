"""LINE Messaging API push：只推給指定的 User ID（不廣播給官方帳號所有好友）。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable

PUSH_URL = "https://api.line.me/v2/bot/message/push"
MAX_TEXT = 5000
RETRIES = 3
RETRY_STATUS = {429, 500, 502, 503, 504}


class LinePushError(RuntimeError):
    """推播失敗；訊息不含 token。"""


def _send_once(request: urllib.request.Request, opener: Callable) -> tuple[int, str]:
    try:
        with opener(request, timeout=15) as response:
            return response.status, ""
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read().decode("utf-8", "replace")[:200]


def push_text(text: str, *, token: str, user_id: str,
              opener: Callable = urllib.request.urlopen, sleep: Callable = time.sleep) -> None:
    """推一則文字給 user_id；429／5xx／連線錯誤重試（間隔 1、2、4 秒），其他錯誤直接拋出。"""
    if not token or not user_id:
        raise LinePushError("缺少 LINE_CHANNEL_TOKEN 或 LINE_USER_ID")
    if len(text) > MAX_TEXT:
        raise LinePushError(f"文字超過 {MAX_TEXT} 字（{len(text)}）")
    body = json.dumps({"to": user_id, "messages": [{"type": "text", "text": text}]}).encode("utf-8")
    request = urllib.request.Request(PUSH_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    last_error = ""
    for attempt in range(RETRIES + 1):
        try:
            status, detail = _send_once(request, opener)
        except urllib.error.URLError as error:
            status, detail = 0, f"連線錯誤：{error.reason}"
        if status == 200:
            return
        last_error = f"HTTP {status}：{detail}" if status else detail
        if status and status not in RETRY_STATUS:
            break
        if attempt < RETRIES:
            sleep(2 ** attempt)
    raise LinePushError(f"LINE 推播失敗（{last_error}）")
