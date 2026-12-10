# 寫歌指南（style＋lyrics）

YuE2 先寫一份「譜」（旋律＋和弦），再照譜唱出整首歌。你給它兩樣東西：**一行 style**、**一份分段的歌詞**。

## style：一行，照這個順序

```
語言, 曲風, 人聲, 樂器, 情緒, 速度
Mandarin, city pop, bright young female voice, electric piano, slap bass, warm, 104 BPM
```

- **語言放最前面**（Mandarin／English／Japanese／Korean／Russian／French…），它決定咬字。
- **寫 BPM 會被照做**（實測寫 160～170，譜面就落在 160～184）。快歌 150 以上、抒情 70～90。
- 用模型**學過的字**最有效。下面是它的訓練詞彙裡出現最多的（取自官方詞典 `dictionary/ftw-vocabulary.json`）：

| 類別 | 常用字 |
|---|---|
| 曲風 | pop、rock、Electronic、dance、house、techno、trance、Synth Pop、electropop、disco、Hip-Hop、rap、jazz、blues、funk、Folk、Lo-Fi、ambient、cinematic、orchestral、soundtrack、metal、Punk、Chiptune、Chip Music、8bit、Dubstep、Trip-Hop、city pop、J-pop、anime |
| 人聲 | female voice、male voice、choir、no vocals |
| 樂器 | piano、electric piano、rhodes、synthesizer、pad、guitar、electric guitar、acoustic guitar、bass、slap bass、drums、drum machine、strings、violin、cello、brass、saxophone、flute、accordion、harp、ukulele、organ、bell |
| 情緒 | playful、bright、euphoric、ecstatic、warm、tender、romantic、hopeful、yearning、melancholic、dark、epic、triumphant、soothing、serene、energetic、upbeat、dramatic |
| 主題 | game、retro、animation、children、party、adventure、action、christmas、summer、love |

⚠️ 詞典裡**沒有** eurobeat、idol、magical girl、vocaloid（後者只有 1 首）。想要「魔法少女」就用
`anime, kawaii, playful, bright, sparkling synths` 去組；想要「遊戲配樂」用 `video game music, Chiptune, 8bit, game`。

## lyrics：分段，一行一句

```
[verse]
早上七點半 鬧鐘還在唱
頭髮翹起來 像一隻小綿羊

[chorus]
星星糖 甜甜的 放在口袋裡
走到哪裡 都有一點勇氣
```

- **段落標記一律英文**：`[verse]` `[chorus]` `[bridge]` `[pre-chorus]` `[intro]` `[outro]`。不論歌詞是什麼語言。
- **一行＝一個樂句**。中文一行 7～12 字最好唱；太長它會趕拍、吃字。
- **副歌整段重複寫出來**（不要寫「重複副歌」），它照字唱。
- 段與段之間空一行。
- 中文繁體、簡體都可以（實測繁體唱得出來）。

## 長度

- 一首歌大約 = 唱的行數 × 5～7 秒（含前奏、間奏、尾奏）。兩段主歌＋兩次副歌＋一段 bridge（約 20 行）≈ 2～2.5 分鐘。
- `max_duration` 是上限，不是目標：歌詞唱完它會自己收尾，**但上限比歌短就會被硬截斷**。
  所以一律設「預估歌長＋45～60 秒」：20～28 行的歌設 **240**，更長的給 270～300。上限給多不會變慢，只是保險。
- 上限 8 分鐘，但第一次先做 2 分鐘以內的。

## 哪裡容易出錯（實測）

| 狀況 | 怎麼辦 |
|---|---|
| 快歌（150 BPM 以上）比較會吃字、唱錯同音字（砰砰→胖胖、星糖→心臟） | **每首至少跑 2 個 seed** 再挑；或把 `cfg` 從 2.0 拉到 2.4（作者：guidance 高，發音比較穩） |
| 同一首歌不同 seed，準確度差很多 | 正常。喜歡哪一版就記下它的 seed |
| 想要同一段旋律、不同的聲音質感 | 這個 skill 的一個 seed 同時決定譜和聲音；換 seed 就是換一版 |
| 疊字、狀聲詞（啦啦啦、砰砰砰） | 會唱，但最容易唱成別的字；重要的歌名別只靠狀聲詞 |

## 給使用者看的成品說明

每一版都告訴使用者：檔名、長度、用的 seed、你覺得哪一版最好、哪幾句可能唱錯了。
有聽寫工具（ASR）就把成品聽寫一次，對照歌詞挑出錯字；沒有就請使用者自己聽。
