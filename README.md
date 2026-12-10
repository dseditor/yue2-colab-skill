# yue2-colab-skill

讓 AI agent（Claude Code、Codex、Hermes…）**寫歌詞，再用你自己的 Google Colab GPU 唱成一首完整的歌**。

- 模型：[goldhub/YuE2-RS-FTW-4.6B](https://huggingface.co/goldhub/YuE2-RS-FTW-4.6B)（YuE2 的 38 層版本，人聲＋伴奏，中日英都能唱）
- 引擎：[Ruach Studio](https://github.com/igrbible/Ruach_Studio) Linux AppImage 裡預先編好的 yue2.cpp（ggml / CUDA）＋ GGUF Q8_0，**不用編譯**
- 下載來源：全部從 [dseditor/yue2-colab-mirror](https://huggingface.co/dseditor/yue2-colab-mirror) 拉（上游原檔不改一個位元組，來源與授權寫在該 repo 的 README）
- 預設 GPU：**T4**（Colab 最便宜的卡）。實測 120 秒的歌 197 秒生成完；兩首一批含開機 10 分鐘、約 0.3 運算單元

## 一行安裝（貼給你的 AI）

```text
請照 https://github.com/dseditor/yue2-colab-skill/blob/main/INSTALL_FOR_AGENTS.md 幫我安裝 yue2-music-colab 這個 skill：開始之前先跟我說明它會做什麼、要什麼訂閱、何時要登入，我同意後再安裝。
```

更新到最新版（已經裝過的人）：

```text
請到 https://github.com/dseditor/yue2-colab-skill 抓最新版，重新執行 install 腳本更新 yue2-music-colab 這個 skill（不用重新登入），更新完告訴我版本差異。
```

AI 會先跟你說明，你同意才安裝。安裝完只需要**登入一次**：AI 給你一個 Google 網址，用有 Colab 運算單元的帳號登入、按允許，把畫面上的授權碼貼回對話。
之後只要說「幫我寫一首冬天的抒情歌」，AI 會寫歌詞和 style、送去 Colab、把 mp3 下載回來，然後關掉 GPU。
**你的電腦不需要顯示卡**，引擎和模型都在 Colab 上下載與執行。

## 內容

| | |
|---|---|
| `yue2-music-colab/SKILL.md` | agent 讀的流程說明 |
| `yue2-music-colab/references/lyrics-guide.md` | style 與歌詞怎麼寫 |
| `yue2-music-colab/references/measured.md` | T4 實測（yue2.cpp GGUF，附當初淘汰 ComfyUI 路線的對照數字） |
| `yue2-music-colab/scripts/yue2run.py` | 本機端：開機、上傳、輪詢、下載、關機、閒置計時器 |
| `yue2-music-colab/remote/remote_job.py` | Colab 端：拉引擎與模型、生成、轉 mp3 |
| `install/` | 安裝 uv ＋ google-colab-cli 0.7.4 ＋ Windows 補丁，複製 skill |

## 授權

- 本 repo 的程式：MIT（見 `LICENSE`）
- **模型權重：CC BY-NC-SA 4.0，只能非商用**
- **VAE：CC BY-NC 4.0，只能非商用**
- 引擎：執行時從 HF 鏡像下載官方原版 AppImage（未修改，原始碼一併放在鏡像的 `engine/source/`），未隨本 repo 散布。Ruach Studio 為 AGPL-3.0，其中的 yue2.cpp 與 ggml 為 MIT
