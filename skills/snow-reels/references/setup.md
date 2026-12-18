# 第一次設定

需要 **Apple 晶片的 Mac** 和 **Edits**（Instagram 的免費剪輯 App，Mac 版）。AI 助手不限哪一家，但要能執行終端機指令、能看圖片、能連 MCP。

以下 `start.py …` 的完整指令寫法見 SKILL.md。每一步都先告訴使用者要做什麼；安裝軟體、下載檔案前先得到同意。

## 1. 裝好需要的軟體

**不要假設使用者有 Homebrew**，先查：`command -v brew uv ffmpeg exiftool`（也看 `/opt/homebrew/bin/brew` 和 `~/.pixi/bin`）。缺什麼就照下表，一次告訴使用者要裝哪些、從哪裡來、要不要密碼，得到同意才裝。

| 缺的 | 有 Homebrew | 沒有 Homebrew（不用密碼，AI 可以代跑） |
|---|---|---|
| uv | `brew install uv` | 官方安裝程式：`curl -LsSf https://astral.sh/uv/install.sh \| sh`，裝在 `~/.local/bin` |
| ffmpeg、ffprobe、exiftool | `brew install ffmpeg exiftool` | 用 pixi（conda-forge 社群套件）：`curl -fsSL https://pixi.sh/install.sh \| PIXI_NO_TELEMETRY=1 sh`，再 `~/.pixi/bin/pixi global install "ffmpeg[build=gpl*]" exiftool` |

**沒有 Homebrew 時用 pixi**，不要叫使用者為了這個去裝 Homebrew：
- 一定要寫 `"ffmpeg[build=gpl*]"`：一般版沒有輸出影片要用的 x264 編碼器。`start.py check` 會驗證這點。
- 下載約 550MB、裝好佔約 600MB（`~/.pixi` 和 `~/Library/Caches/rattler`），先告訴使用者。
- 安裝程式會在 `~/.zshrc` 加一行 PATH；沒重開終端機也沒關係，skill 的程式會自己找 `~/.pixi/bin`。
- 程式只裝在使用者自己的家目錄，移除就是刪掉 `~/.pixi`。
- ffmpeg 官方沒有給 Apple 晶片的現成版本（官網連到的是 Intel 版），所以不用那個。

使用者偏好 Homebrew 也可以：它要 Mac 的登入密碼，**由使用者自己裝**，AI 可以用 `open https://brew.sh` 打開官網，請使用者把首頁那一行安裝指令貼到自己的終端機執行，最後的「Next steps」幾行也要照貼。裝好再 `brew install ffmpeg exiftool`。

接著 `start.py check` 會逐項列出還缺什麼和怎麼修。第一次執行會下載約 1GB 的 Python 套件，先告訴使用者。`start.py model` 下載人物偵測模型（5.4MB，Ultralytics YOLO11n，AGPL-3.0 授權）。

## 2. 裝 Edits，接到 AI 助手

**一定要有 Edits**（Instagram 的免費剪輯 App，Mac 版要 Apple 晶片）：配樂、拍點、匯出、發布都靠它，快閃版也要靠它取拍點。

**沒裝**：用 `open https://edits.instagram.com/desktop/` 幫使用者打開官方下載頁，請使用者按下載、把 Edits 拖進「應用程式」，打開後照畫面完成設定。使用者要 AI 代為下載時，只從這個官方頁面下載，先說明檔名和大小、得到同意；第一次打開和登入仍由使用者自己做。

**接到 AI 助手**：這幾步要使用者自己按，AI 照這段一步一步提示，每步等使用者說好了再往下：

1. 打開 Edits 的**設定**（Mac App 通常可以按 `⌘,`；找不到就請使用者描述畫面，或截圖給你看）。
2. 找到 **Automation**，打開 **Enable Automation Server**。
3. 同一頁有給 Claude Code、Codex 的安裝指令，按**複製**，貼到**使用者自己的終端機**執行。
4. 重開 AI 助手（Claude Code 要結束再重開），回來跟 AI 說「接好了」。

- 其他助手：在它的 MCP 設定新增一個 HTTP 伺服器，網址和 Access token 都在同一頁，以 `Authorization: Bearer …` 標頭傳送。
- **Access token 等於密碼**：由使用者自己貼進設定，不要請使用者貼到對話裡，也不要寫進個人設定檔。
- 接好後 AI 查一次專案清單（`projects`），有回應就成功。沒回應依序確認：Edits 有開著、Automation 有打開、AI 助手有重開。
- 之後每次用，Edits 都要開著。

## 3. 問使用者，寫進設定

一次問完，不要猜：

| 問題 | 指令 |
|---|---|
| 手機影片放在哪個資料夾？（先從「照片」App 匯出**未修改的原始檔**，或用 NAS、外接硬碟上的備份） | `start.py init --phone 資料夾 …` |
| 有 360 相機的影片嗎？是哪一台？放在哪？ | Insta360 X5：`start.py init --360 資料夾 … --camera x5`（`.insv` 和 `.lrv` 都要；填直接放著這些檔案的那一層）<br>其他 360 相機：先用相機的 App 把要用的影片匯出成「360 全景影片」（寬高 2:1，開水平校正／防抖），放進一個資料夾 → `start.py init --360 資料夾 … --camera 其他` |
| 照片放在哪？快閃版才用到，和手機影片同一個資料夾就不用填 | `start.py init --photos 資料夾 …` |
| 去了哪些雪場？（查出緯度、經度，念給使用者確認） | `start.py init --resort 名稱 緯度 經度 15`，一個雪場執行一次 |
| 哪些資料夾或檔名絕對不能打開？ | `start.py init --exclude 字串 …` |
| 剪片的資料要放哪裡？預設 `~/snow-reels` | `start.py init --data 資料夾` |

`--phone`、`--360`、`--photos`、`--exclude` 每次都要給完整清單，會取代舊的。設定存在 `~/.config/snow-reels/config.json`，只在這台 Mac。

**雪衣顏色**：請使用者給 2–5 張看得到全身、穿這季雪衣的照片，最好沒背背包 → `start.py outfit 照片…`，**打開檢查圖看**框和色塊對不對。換雪衣要重跑。穿黑、白、灰的很難分辨，可以不設定，改成挑片時由人看。

## 4. 問剪輯偏好

把下面的選項給使用者勾，寫成 `~/.config/snow-reels/偏好.md`（一個項目一行，寫明是使用者選的）。沒選的就不要寫，也不要替使用者決定。**每一項都可以不用選項、自己寫**，例如「開頭要有雪噴到鏡頭」。

| 項目 | 可以選 |
|---|---|
| 挑片方式 | 自己看過全部（總覽頁）／交給 AI 推薦一版／照主題挑／每支再決定 |
| AI 看圖 | 可以（預設；AI 自己打開的截圖會傳到 AI 公司）／不要（要看圖的地方都改成打開給你確認，畫面不進對話） |
| 開頭 | 有衝擊力的動作／風景慢慢帶入／每支再決定 |
| 結尾 | 最後一個畫面停久／跟著節奏俐落收掉 |
| 跳躍 | 落地乾淨才用／有氣氛就好，落地不完美也可以 |
| 視角 | 優先別人低角度跟拍／優先自拍的 360／混著用 |
| 360 段數 | 最多幾段（預設 3）／不設上限。改了要一起跑 `start.py init --max360 數字` 或 `start.py init --max360 不限`。不管哪一種，360 都不會連著放 |
| 360 構圖 | 開闊，人小、天空山景多（預設）／人物大一點（把 `config.json` 的 `frame360.scale` 改成 1） |
| 太暗或太糊 | 換手機拍的／有氣氛就留 |
| 色調 | 每支都並排給我選／固定用某一種 |
| 交片 | 要不要先看草稿；正式匯出的畫質 |

勾完一定再問一句開放的問題，不給選項：「**還有什麼想法或習慣想讓我知道嗎？**」例如喜歡的節奏、想學的 Reel、不想出現的畫面、配樂類型、字幕、片長。使用者說沒有就跳過。
- 寫進 `偏好.md` 最後的「## 其他想法」，**用使用者自己的話**，一條一行，不要改寫成你的解讀。
- 說得模糊的（例如「要有感覺」），先用一句話複述你會怎麼做，使用者說對了才寫。
- 和這份說明寫「不可」的規則衝突的（例如要 AI 直接發布到 Instagram），照實告訴使用者做不到、原因是什麼，不要寫進去。
- 之後使用者隨時說「以後都這樣」「記下來」，也是先確認再加進這一段。單支片的選擇不要自動變成固定偏好。

其他只跟這位使用者有關的事（素材的特殊放法、常見的誤判）寫進同資料夾的 `個人補充.md`。

## 5. 先試一小段

`scan.py list` 列一個月 → `scan.py check` → `scan.py run --limit 5` → 打開看過再放大。有 360 的先 `scan.py 360`，再用 `cut360.py … --draft` 出一段 3 秒草稿，看地平線平不平、人在不在中間。

## 已測過和沒測過的

- 測過：macOS 27、Apple 晶片、一台 Insta360 X5、iPhone 影片（含 HDR）。
- **別台 X5**：`x5/lens.npy` 是那一台的鏡頭校正值，每台可能差一點。正式輸出後放大看兩顆鏡頭交接的地方，有明顯斷線就告訴使用者，這一版還沒有簡單的重新校正方式。
- **其他 360 相機**（X4、X3、GoPro Max、Ricoh…）：讀 App 匯出的全景影片。整個流程用「模擬的匯出檔」（X5 拼好的全景，人物方向故意偏掉）測過，還沒用真的相機匯出檔測過。X5 以外的 Insta360 也走這條（`--camera 其他`），原始檔的鏡頭參數不同，不能用 X5 的路。
- **只用手機影片、沒有 360**：掃描、總覽頁、挑片頁、排片、正式輸出用 10 支 iPhone 影片完整跑過。`scan.py 360` 會自己略過。挑的段數比 template 少時會有空槽，還沒選歌就用 `pick.py --order`。
