# ski-reel：用 AI 助手剪滑雪 Reel

跟 AI 助手說「用這週的素材剪一支 Reel」，它會從你的手機影片和 Insta360 360 影片找出滑雪片段，用兩個網頁讓你挑：**總覽頁**列出全部候選，照規則先勾好要／不要並寫原因，你只改勾錯的；**挑片頁**只放要的，拉起訖、360 轉方向和遠近。調好色後放進 Edits。**選片、選歌、選色調和發布都由你決定。**

## 你需要

- **Apple 晶片的 Mac**，至少 10GB 空間
- **Edits**：Instagram 的 Mac 版剪輯 App
- **一個 AI 助手**，要能在你的 Mac 上執行指令、看圖片、連 MCP，例如 Claude Code、Codex、Gemini CLI
- 滑雪影片：手機拍的原始檔，或 Insta360 X5 的 `.insv` 和 `.lrv`（兩種都要）

## 安裝

在這個 GitHub 頁面按綠色的 **Code → Download ZIP**，解壓縮後會得到 `ski-reel-main` 資料夾。跟你的 AI 助手說（路徑換成你的）：

> 把「下載項目/ski-reel-main/skills」裡的兩個資料夾安裝成你的 skill，然後照 ski-reel 的 references/setup.md 帶我做第一次設定。

會用 git 的話，也可以直接把這頁的網址給助手，請它 clone 下來安裝。

它會檢查缺什麼、問你影片放哪裡、去過哪些雪場、喜歡怎麼剪。要安裝軟體前會先問你。

<details><summary>想自己動手</summary>

把 `skills/` 裡的 `ski-reel` 和 `color-style` **一起**複製到助手的 skill 資料夾（兩個要在同一層），再重開助手：

| 助手 | 資料夾 |
|---|---|
| Claude Code | `~/.claude/skills/` |
| Codex、Gemini CLI | `~/.agents/skills/` |
| 其他 | 看它的說明；不支援 skill 的，直接叫它讀 `ski-reel/SKILL.md` 照做 |

</details>

## 開始用

> 用 ski-reel 看看我這個月的素材可以剪什麼

它會先給你總覽頁。挑完跟它說「挑好了」，它再做挑片頁。總覽頁幾乎不花 AI 用量（不用看圖）；挑片頁的 360 片段一段要做約 5 分鐘。

更新時把兩個資料夾整個換掉就好。你的設定、偏好和自己存的色調放在 `~/.config/ski-reel/` 和 `~/.config/color-style/`，不會被蓋掉。

## 隱私

- 影片的掃描、認人、調色都在你的 Mac 上做，原始影片不會被修改。
- **AI 助手看圖時，那幾張截圖會傳給它的公司**，跟你平常傳圖給它一樣。不想被看到的資料夾，設定時先講。
- 用手機開挑片網頁時，影片只在你家的 Wi-Fi 裡傳。網址含密碼，不要轉傳。

## 目前的限制

- 只在一台 Mac、一台 Insta360 X5 和 iPhone 影片上完整用過，助手是 Claude Code。其他助手還沒有實際跑過整個流程。
- 別台 X5 的鏡頭會有一點差異，兩顆鏡頭交接的地方可能對不準。X5 以外的 360 相機沒測過。
- 360 正式輸出一段要 2–5 分鐘。

## 授權

這個專案用 MIT 授權（見 `LICENSE`）：可以自由使用、修改、轉傳，保留授權聲明就好。

用到的其他軟體：
- 360 檢視器用了 Photo Sphere Viewer 和 three.js（MIT，見 `skills/ski-reel/scripts/page/LICENSES.txt`）。
- 人物偵測用 Ultralytics YOLO（**AGPL-3.0**）。它不在這個專案裡，設定時才從官方下載。自己用沒問題；要把它包進自己的產品或服務前，請先看它的授權。
