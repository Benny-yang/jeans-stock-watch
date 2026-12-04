# jeans-stock-watch

每 15 分鐘檢查 UNIQUE JEAN STORE 商品頁指定尺寸有沒有貨，**有貨時**用 SoleMate 官方帳號（@439howdf）推播 LINE 提醒給指定的一個人（不廣播）。在 GitHub Actions 上執行，不需要開電腦。

## 運作方式

1. 抓商品頁，讀尺寸下拉選單；尺寸後面有「(品切れ中)」就是售完。
2. 跟 `state.json`（上次結果與上次提醒時間）比較：「售完 → 有貨」立刻推播；持續有貨時，距上次提醒滿 30 分鐘再推一次（容許 2 分鐘排程誤差）；同一波補貨含第一次最多推 3 次，避免耗盡 LINE 額度；賣完再補貨重新算。
3. 推播成功後才更新 `state.json` 並 commit；推播失敗下次會重試。
4. 頁面結構變了、找不到尺寸、推播失敗 → job 失敗，GitHub 會寄信通知。

## 設定

| 位置 | 名稱 | 內容 |
|---|---|---|
| Secrets | `LINE_CHANNEL_TOKEN` | SoleMate 官方帳號（@439howdf）的 Messaging API Channel access token（long-lived） |
| Secrets | `LINE_USER_ID` | 收提醒的 User ID（收件人要是 @439howdf 的好友；ID 可從官方帳號 Webhook 事件或 SoleMate 資料庫 system_settings 取得） |
| workflow `env` | `PRODUCT_URL`／`PRODUCT_NAME`／`SIZES` | 商品網址、推播顯示名稱、追蹤尺寸（逗號分隔） |

改追蹤尺寸或商品：編輯 `.github/workflows/stock-watch.yml` 的 `env`。

## 測試

```bash
python3 -m unittest -v                     # 單元測試（不連網）
PRODUCT_URL=https://unique-jean.co.jp/products/detail/15720 SIZES=33,34 DRY_RUN=1 python3 -m watcher   # 只看目前狀態
```

實際推播測試：GitHub → Actions → stock-watch → Run workflow，`test_sizes` 填一個現在有貨的尺寸（例如 `30`），會真的推一則 LINE，且不寫入 `state.json`。

## 注意

- GitHub 排程在尖峰時段可能延遲 10～30 分鐘，偶爾跳過一次。
- 公開 repo 的 Actions 免費；repo 連續 60 天沒有活動，GitHub 會自動停用排程。
- 只用 Python 標準函式庫，沒有外部依賴。
