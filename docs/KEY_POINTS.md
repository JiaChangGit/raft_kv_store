# 重點報告

[English](KEY_POINTS.en.md)

用 Rust 從零實作的 Raft key-value store。一個 Raft group，最多七台，成員一次增減一台；支援快照與 log 壓縮、線性一致的讀取，以及把同時到達的寫入合併成一次落盤。第一次接觸這個題目，先讀 [README](../README.zh-TW.md)。

## 架構

```mermaid
flowchart TB
    C["① client 工具"] --> N["② raft-node<br/>網路、執行緒"]
    N -->|事件| R["③ raft-core<br/>只做判斷"]
    R -->|要做的事，依順序| N
    N --> S["④ raft-storage<br/>寫進磁碟"]
    N --> K["⑤ kv-state<br/>實際的資料"]
    M["模擬器"] -->|同一份程式| R
```

`raft-core` 收到一個事件，就回傳一串依順序要做的事，從不自己碰時鐘、網路或磁碟。所以真正的節點和可重現的模擬器跑的是同一份判斷。流程圖與程式位置在[架構說明](ARCHITECTURE.md)。

## 設計決定

| 決定 | 理由 | 代價 |
|---|---|---|
| 判斷和輸入輸出完全分開 | 同一個隨機種子可以重跑出完全相同的過程 | 節點要嚴格照順序執行回傳的動作 |
| 落盤完成才回報、才算進多數 | 當機之後不會忘記自己答應過的事 | 每次寫入都要等磁碟 |
| 讀取不寫進 log，改成先向多數確認自己還是 leader（ReadIndex） | 讀取不會讓 log 變長，也讀不到舊值 | 每次讀取多一輪訊息 |
| 同一輪的寫入合併成一次落盤（group commit） | 同時的用戶端越多，省下越多次落盤 | 只有一個用戶端時沒有好處 |
| 成員一次只改一台 | 新舊兩份名單的多數一定重疊 | 換掉一台要分兩步 |
| 每份資料目錄有自己的編號 | 清空後用原編號回來的節點，票不會被算進去 | 那台要先移除再重新加入 |

## 合併落盤的效果

S5 的量測（2026-11-15，一台 WSL2 電腦，三台節點都在同一台上，自己跑的）：

| 同時的用戶端 | 修改前，每秒寫入 | 修改後，每秒寫入 | leader 落盤次數 |
|---:|---:|---:|---|
| 1 | 279 | 272 | 沒有明顯改變 |
| 8 | 533 | 880 | 480 → 209 |
| 32 | 600 | 1,767 | 1,920 → 349 |

條件與完整數字在[效能規格](PERFORMANCE.md) §14。這些數字不能套到其他硬體。

## 驗證到哪裡

| 檢查 | 怎麼做 |
|---|---|
| 單元與整合測試 | `cargo test --workspace`、`.venv/bin/python -m pytest -q tests` |
| 格式與靜態檢查 | `cargo fmt --all -- --check`、`cargo clippy --workspace --all-targets -- -D warnings` |
| 模擬 | 1,000 個種子（決定隨機事件的數字，同一個種子能重跑出完全相同的過程），每個種子 10,000 個事件；每一步都檢查不變量，也就是任何時刻都必須成立的條件，例如同一個 term 最多一個 leader。S17 起也會清空節點、把節點引導成第二個叢集 |
| 當機 | failpoint（讓 process 在指定位置自行終止的測試開關）設在寫入、同步、回覆 ACK、commit、套用、回覆 client 之間；真實 process 用 SIGKILL 終止，再以原資料目錄重啟 |
| 網路故障 | proxy 以完整的 frame 為單位丟棄、延遲、重複、調換順序；歷史紀錄做線性一致性檢查，S17 起可檢查上萬個操作 |
| 浸泡測試 | 三台節點在七種輪流注入的故障下持續讀寫 1 小時：343,833 個操作、466 次故障（隔離 leader 67 次、隔離 follower 66 次、切成兩邊 67 次、SIGKILL 後重啟 66 次、一條連線出錯 67 次、加入或移除節點 4 共 66 次、清空一台再移除、加回 67 次），整段歷史檢查通過。驗收跑 90 秒的短版 |
| mutation 測試 | 91 個刻意植入的錯誤，各自在隔離的副本裡跑，每一個都必須讓某個測試失敗 |
| 教學的重現 | 24 篇 bug 教學的重現腳本都能執行，結論和保存的輸出相同（`bash scripts/run_lesson_repros.sh`） |
| CI | 每次 push 到 main、每個 pull request，都在 GitHub Actions 上跑格式、clippy、Rust 測試、Python 測試與 client 示範，步驟和 `scripts/clean_rebuild.py` 相同；模擬、效能量測與 mutation 測試留在完整驗收裡 |
| 驗收契約 | `acceptance/final.json` 的 19 個階段，由 `scripts/verify_gate.py` 執行。P00～P08 是最初規格的九個階段，S1～S6、S10、S12、S16 與 S17 依序各加了 P10～P19；P09 沒有使用 |

每個階段驗收通過後，會在 `artifacts/` 留下 receipt（記錄命令、結果與來源指紋的檔案）；`artifacts/` 不在版本控制內。
`.venv/bin/python scripts/status.py` 列出每個階段最近一次的結果，以及它是否對應目前的來源。
`bash scripts/final_acceptance.sh` 從 mutation 測試一路重跑到 P19，中斷後可以續跑，來源檔一變就停；在作者的機器上約 64 分鐘。
最新的 tag `s18-lessons-followed-verified` 只在每個階段都對那個 commit 的來源通過後才建立。

## 三個值得看的錯誤

- [一個壞掉的長度，讓節點忘記投過的票](lessons/01-wal-length-corruption/README.md)：用還沒驗證的數字做了不能反悔的決定。
- [清空資料的節點投了一票，已經算數的資料就不見了](lessons/22-a-wiped-voter-lost-a-committed-entry/README.md)：演算法的前提被違反時，要有人發現。
- [量測工具量到的是它自己](lessons/14-the-benchmark-measured-itself/README.md)：找不到原因的成本，先懷疑碼表。

全部 24 篇在 [bug 教學](lessons/README.md)。

## 沒有驗證的事

- 沒有形式化證明，不論是 Raft 本身還是這份程式。
- 浸泡測試只在一台 WSL 上跑過一次 1 小時；故障的時機由測試程式決定，和節點內部的時間點沒有同步。
- 模擬器的管理者一次只送一個成員變更，每個種子只有 64 個用戶端操作。
- S1 與 S17 經過沒有參與撰寫的審查者審查，但審查工具一次能讀的份量有限，只能分段看，沒有一次看完整個儲存層或整個改動（[審查紀錄](INDEPENDENT_REVIEW_S1_S17.md)）。
- bug 教學都是草稿：沒看過專案的 AI 讀者在全新的 clone 上照著做過一遍，走不通的地方已修正；還沒有真人照著做過。
- SIGKILL 不等於斷電；`sync_all` 成功就假設資料已經寫到磁碟上。
- 用舊的備份還原資料目錄偵測不到：資料目錄編號和原本相同，節點會忘記備份之後的投票與 entry。
- 效能數字只來自一台 WSL 機器，不能套到其他硬體。
- 架構圖只檢查過 Mermaid 圖源；作者的機器上沒有能用的渲染器。
