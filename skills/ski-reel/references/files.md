# 資料放在哪裡

`<data>` 是設定裡的 `data`，預設 `~/ski-reels`。個人設定在 `~/.config/ski-reel/`，skill 資料夾裡沒有個人資料，更新 skill 直接整個換掉即可。

| 東西 | 位置 | 注意 |
|---|---|---|
| 設定、偏好、個人補充 | `~/.config/ski-reel/` | 用 `start.py init` 改；`config.json` 也可以直接改 |
| 候選資料庫 | `<data>/catalog/catalog.sqlite` | `scan.py` 產生，只需掃新檔 |
| 片段清單 | `<data>/片段清單/片段.jsonl` | 用 `clips.py` 讀寫，不要手改 |
| 挑片網頁 | `<data>/挑片頁/名稱/` | `page.py` 產生；`選擇.json`、`picks.json` 是使用者的選擇 |
| 片段和成品 | `~/Movies/ski-reels_名稱/` | **不可搬動、改名或刪除**，Edits 專案直接讀這裡 |
| 自己存的調色風格 | `~/.config/color-style/styles/` | 內建的在 color-style skill 裡 |

- **空間**：輸出前先 `df -h ~`，建議留 10GB。不夠就告訴使用者差多少，不要自己刪 `~/Movies` 的舊版，Edits 專案可能還在用。
- **截圖和挑片頁含人物**：只給使用者看；做成網頁時維持私人。
