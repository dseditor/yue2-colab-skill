---
name: yue2-music-colab
description: Write and generate full songs (vocals + accompaniment, any language including Mandarin and Japanese) with the open YuE2-RS-FTW-4.6B lyrics-to-song model on the user's own Google Colab GPU (T4 is enough), driven from this computer through google-colab-cli. Use when the user asks to 作曲／寫一首歌／做歌／生成音樂／BGM／主題曲／遊戲配樂／歌詞變成歌, or wants a song made locally instead of Suno. You write the style line and the lyrics; Colab sings them.
---

# YuE2 作曲（Colab GPU）

一顆開源的「歌詞→整首歌」模型 **YuE2-RS-FTW-4.6B**（Ruach Studio，基於 m-a-p YuE2），
在使用者自己的 Colab GPU 上跑：**你寫 style 和歌詞 → Colab 寫譜、唱歌、編曲 → mp3 下載回這台電腦**。

你（大模型）負責：**理解使用者要什麼歌、寫歌詞、寫 style、挑 seed、檢查成品**。
生成全部在 Colab：腳本自動拉 Ruach Studio 預先編好的 **yue2.cpp** 引擎（GGUF Q8_0）、下載模型、在背景生成，使用者不用開任何網頁，也不用編譯任何東西。

⚠️ **授權：CC BY-NC-SA 4.0，只能非商用**（模型卡明寫）。使用者說要商用、上架、接案時，先提醒這一點。

---

## 0. 第一次使用：先說清楚，再安裝

`python scripts/yue2run.py check` 找不到 colab 或還沒登入時，**先停下來**，用使用者的語言說明，等對方說「好」：

1. **會做什麼**：在使用者的 Google 帳號開一台 Colab GPU，拉引擎＋下載 YuE2 模型（約 7 GB，在 Colab 上，不佔這台電腦），
   生成完把 mp3 下載回來，然後**關掉那台 GPU**。
2. **要什麼訂閱**：Colab 的運算單元（Google AI Pro 附送，或 Colab Pro / 付費點數）。
3. **花多少**：預設用 **T4**（最便宜的卡）。實測 120 秒的歌 197 秒生成完（約 1.6 倍歌長，含載入約 2 倍）。開機＋拉引擎＋下載模型約 4 分鐘
   （實測數字見 `references/measured.md`）。
4. **何時要登入**：只有第一次。你給他一個 Google 網址，他登入、按允許，把授權碼貼回來：
   ```
   python scripts/colab_login.py url          # 把網址給使用者
   python scripts/colab_login.py code <授權碼>  # 使用者貼回來之後
   python scripts/yue2run.py check            # 看到剩餘運算單元＝成功
   ```
安裝 colab-cli：照 repo 的 `INSTALL_FOR_AGENTS.md`（裝 uv → google-colab-cli 0.7.4 → Windows 補丁）。

---

## 1. 每次做歌的流程

1. **問清楚要什麼歌**：用途（BGM／主題曲／生日歌…）、語言、曲風、快慢、大概多長、歌詞要講什麼。
   使用者只說「做一首歡樂的歌」也可以，**你直接決定其餘的**，不用問一長串。
2. **寫歌詞和 style**：照 `references/lyrics-guide.md`。這一步是你的主要工作，寫得像一首真的歌：
   有主歌鋪陳、副歌好記、一行一個樂句、段落標記用英文。
3. **寫 `manifest.json`**（放在一個工作資料夾，例如 `songjob/manifest.json`）：
   ```json
   {
     "songs": [
       {
         "id": "birthday",
         "style": "Mandarin, pop, bright female voice, acoustic guitar, piano, warm, hopeful, 100 BPM",
         "lyrics": "[verse]\n...\n\n[chorus]\n...",
         "seeds": [101, 202],
         "max_duration": 180
       }
     ]
   }
   ```
   - `id`：英數、`-`、`_`。成品檔名＝`<id>_s<seed>.mp3`
   - `seeds`：**每首至少 2 個**（同一首歌不同 seed 準確度差很多，挑一版最好的）。最多 6 個
   - `max_duration`：上限秒數（10–480），歌詞唱完會自己收尾；預設 180
   - `cfg`／`cfg_lyrics`：音樂與歌詞的雙引導，預設照模型卡 2.4／1.6，通常不用動
   - 頂層 `"weights"`：預設 `auto`＝`q8`（GGUF Q8_0）；`q6` 省 1 GB；`bf16`／`int8` 是舊的 ComfyUI 路線（慢約 4 倍，只當備援）
   - 整批一次送：好幾首歌放同一個 manifest，開一次機全部做完
4. **送出**：
   ```
   python scripts/yue2run.py run songjob/manifest.json
   ```
   預設 T4。它會開機 → 拉引擎 → 下載模型 → 背景生成 → 每 30 秒回報 → 每完成一版就下載到 `songjob/out/`。
   想更快：`--gpu L4`（未實測）或 `--gpu G4`（一小時約 11 點）。每一版旁邊還會下載 `.abc`（模型寫的樂譜，可以看它把歌詞排成怎樣的旋律）。
5. **檢查成品**：有 ASR／聽寫工具就把每一版聽寫一次，對照歌詞找唱錯的字；挑出最好的一版。
6. **回報，並問要不要保留 GPU**：每個檔案的路徑、長度、seed、你推薦哪一版、可能唱錯的句子。
   做完後 GPU **先留 15 分鐘**（模型還在上面），一定要問：
   「要改歌詞或多跑幾版嗎？要的話 GPU 先留著；不用的話我現在關掉。」
   - 要繼續 → 下一批加 `--session <名字>`，不用重新下載模型
   - 多留一下 → `python scripts/yue2run.py keep --session <名字> --minutes 60`（最多 240）
   - 不用了 → `python scripts/yue2run.py stop --session <名字>`
   - 使用者沒回答也沒關係：本機有獨立計時器，15 分鐘沒有新工作就自動關掉

### 改歌、補版本
- 「副歌改一下」「再來兩版」：改 manifest 再跑，加 `--session` 沿用；已經在 `out/` 的版本會自動跳過（要重做加 `--force`）。
- 確定只做一次：加 `--stop-after`。
- 中途失敗、被中斷的批次**一律馬上關機**。
- `python scripts/yue2run.py sessions` 列出開著的 GPU。

---

## 2. 失敗時

| 訊息 | 原因／處理 |
|---|---|
| `manifest 有問題，沒有開機` | 照列出的項目修 manifest（沒段落標記、seed 不是整數…） |
| `yue-synth saw no CUDA device` | Colab 的驅動不在 `/usr/lib64-nvidia` 了。`ls /usr/lib*/libcuda.so.1` 找到新位置，改 `remote_job.py` 的 `RUACH_LIBRARY_PATH` |
| `the AppImage holds no build/build/yue-synth` | Ruach Studio 改了 AppImage 的結構，或該版本號已下架。到 https://github.com/igrbible/Ruach_Studio/releases 看最新版號，設 `YUE2JOB_RUACH` 或改 `RUACH_VERSION` |
| `the 38-layer depth patch neither applies nor is already present`（只在 bf16/int8 路線） | ComfyUI 上游改了 YuE2 的程式。到模型頁 https://huggingface.co/goldhub/YuE2-RS-FTW-4.6B 看有沒有新版補丁，換掉 `remote/comfyui-yue2-depth-from-checkpoint.patch` |
| `out of memory` | 歌太長：`max_duration` 降到 180 以下，或 `--gpu L4` |
| 一直讀不到進度 | colab-cli 的連線偶爾會斷，腳本會重試；連續 10 次（約 5 分鐘）才放棄並關機 |
| 運算單元不到 5 | 腳本不開機，請使用者補點數 |

**為什麼引擎不自己編**：Ruach Studio 的 Linux AppImage 裡就帶著編好的 yue2.cpp（CUDA 7.5～12.0 全架構，連 glibc 都自帶），
拆開（`--appimage-extract`，不需要 FUSE）就能直接用，比在 Colab 2 核 CPU 上編譯快得多。
唯一要補的是 `RUACH_LIBRARY_PATH=/usr/lib64-nvidia`：包裝腳本會刻意丟掉映像外的 `LD_LIBRARY_PATH`，不設就只看得到 CPU。

**為什麼舊路線要補丁**：ComfyUI 內建的 YuE2 節點寫死 28 層，FTW 是 38 層；不打補丁時它**不報錯**、照樣出聲音，
只是悄悄丟掉 10 層、跑的是另一個網路。補丁由腳本在 Colab 上自動套用；ComfyUI 上游收進去之後會自動略過。

---

## 3. 檔案

- `scripts/yue2run.py`：本機端（開機、上傳、輪詢、下載、關機、計時器）
- `scripts/colab_login.py`：兩段式登入
- `remote/remote_job.py`：在 Colab 上跑（拉 AppImage 引擎、下載 GGUF、yue-synth、ffmpeg 轉 mp3；舊的 ComfyUI 路線也在）
- `remote/comfyui-yue2-depth-from-checkpoint.patch`：模型作者提供的 ComfyUI 補丁（只有 bf16/int8 路線用）
- `references/lyrics-guide.md`：怎麼寫 style 和歌詞（**寫歌前必讀**）
- `references/measured.md`：實測時間與點數
