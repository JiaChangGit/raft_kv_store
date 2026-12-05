# S17 規格：浸泡測試與大量操作的線性一致性檢查

狀態：**實作中（2026-12-05）**。驗收結果以 `scripts/status.py` 與 `artifacts/acceptance-final/` 的階段 19 為準；實作後的補記寫在 §9。

用語：

- **線性一致性**（linearizability）：每個操作看起來都在「送出請求」到「收到回覆」之間的某一瞬間一次完成，而且這些瞬間排成的順序符合單機 KV 的行為。
- **歷史**（history）：測試記下的操作清單，每筆有請求、送出時間、回覆時間、狀態與結果。
- **浸泡測試**（soak test）：讓叢集在持續的故障注入下長時間運作，看長時間才會出現的問題。

## 1. 為什麼要做

README「沒有驗證的事」第 2 條：真實 process 的線性一致性檢查，一次最多只看 24 個操作，也沒有長時間的測試。

24 的上限來自檢查器的做法：`tools/linearizability.py` 把「還沒排進順序的操作」存成一個位元集合，窮舉所有排法。
操作一多，排法的數量指數成長，所以超過 24 個就直接回報 `INCONCLUSIVE`。現有的三個種子各只產生 6 筆左右的歷史。

## 2. 來源

- M. Herlihy、J. Wing，〈Linearizability: A Correctness Condition for Concurrent Objects〉，TOPLAS 1990：定義，以及「局部性」（locality）：
  整個系統線性一致，若且唯若每個物件各自線性一致。
- J. Wing、C. Gong，〈Testing and Verifying Concurrent Objects〉，JPDC 1993：沿著歷史往前搜尋、走不通就回頭的檢查法（下稱 WGL）。
- G. Lowe，〈Testing for linearizability〉，Concurrency and Computation: Practice and Experience，2017：在 WGL 上記住「已排進順序的操作集合＋狀態」，同樣的組合不再搜第二次。
- A. Horn、D. Kroening，〈Faster linearizability checking via P-compositionality〉，FORTE 2015：把歷史拆成互不影響的部分分開檢查。

## 3. 檢查器

輸入格式與 `check(history, max_states)` 的介面不變，現有的測試照樣適用。

1. **拆成互不影響的部分。** 寫入（Put、Delete）會改 key，也會改那個 client 的 session（每個 client 只記最新一筆，`CLIENT_CONTRACT.md`）；GET 只讀 key（S3 起不經 session）。
   所以用並查集（union-find）把「同一個 client 寫過的 key」併成一組。每一組的 key 與這些 client 的 session 構成一個獨立的物件，依局部性分開檢查。
   合併過頭只會變慢，不會出錯。
2. **每一組用 WGL 加記憶。** 把每個操作的開始與結束當成事件，依時間排序；時間相同時開始排在結束前面（兩者重疊，不算先後）。
   從頭開始，遇到開始事件就試著把這個操作排進順序：套用到模型，結果相符而且「已排進的集合＋模型狀態」沒見過，就記下來、往下走；
   遇到某個操作的結束事件、它卻還沒排進順序，就回頭換一個排法。
3. **結果不確定的操作**（`TIMEOUT_UNKNOWN`、`STORAGE_ERROR`）沒有結束事件：可以排在開始之後的任何時候，任何結果都算相符，也可以永遠不排（等於沒有生效）。
   所以「確定的操作全部排完」就算通過。
4. **上限。** 試過的組合超過 `max_states`（預設 2,000,000）就回報 `INCONCLUSIVE`，不是 `PASS` 也不是 `FAIL`。
5. **輸出。** `status`、`operation_count`、`components`（組數）、`states`；`FAIL` 時另附失敗那一組的 key 與那一組的操作數。

舊的窮舉法搬到 `tests/history/reference_checker.py`，只在測試裡當對照組（§4），不再出貨。

## 4. 檢查器自己的驗證

檢查器說 `PASS`，只有在它也能說 `FAIL` 時才有意義。

- **差分測試**（differential test）：隨機產生上萬筆小歷史（2～3 個 client、1～3 個 key、最多 9 個操作，含不確定的結果與重送），
  一半照某個合法順序產生，一半再隨機改壞一個結果。新舊兩個檢查器的結論必須完全相同，而且兩種結論都要出現夠多次。
- **已知的反例**：讀到舊值、寫入的結果被改、重送拿到不同結果、被拒的舊序號卻生效；每個都要回報 `FAIL`。
- **規模**：一段 10,000 個操作、5 個 client 同時進行的合法歷史要在 60 秒內回報 `PASS`；在中間改壞一筆後要回報 `FAIL`。
- **拆組正確**：兩個 client 各寫各的 key 時拆成兩組；同一個 client 寫兩個 key 時兩個 key 在同一組。

## 5. 浸泡測試

新工具 `tools/soak.py`，用既有的 `tools/cluster.py` 起叢集，所以每條節點之間的連線都經過 fault proxy。

- **叢集**：3 台（位址表 4 台，節點 4 用來輪流加入、移除），`--snapshot-every 50`，讓壓縮與 InstallSnapshot 一直發生。
- **工作負載**：5 個 client 各自依序送 Put、Get、Delete（比例 4:4:2），key 從 5 個裡隨機挑，value 不重複，每筆之間停 20 ms。
  每個 client 同時只有一個請求。
- **重送與歷史**：沒拿到明確結果（逾時、連線失敗、`NOT_LEADER`）就用**同一個** client 與序號換一台重送，直到拿到 `OK`、`INVALID_ARGUMENT` 或 `REQUEST_ID_REUSE`。
  寫入有去重，所以整串重送只生效一次、拿到的是第一次的結果；GET 的重送是新的讀取，最後一次讀取也發生在整串的時間內。
  因此歷史裡一串重送記成一個操作：開始時間取第一次送出，結束時間與結果取最後一次。每一次嘗試另外記在 `attempts.jsonl` 供除錯。
  浸泡結束後先停止故障、讓叢集恢復，再把還沒結束的操作重送完；到最後仍沒有結果的記成 `TIMEOUT_UNKNOWN`。
- **故障**（每 3～8 秒隨機挑一種，記在 `nemesis.jsonl`，有種子可重現挑選順序）：
  隔離 leader、隔離一台 follower、切成多數與少數兩邊、SIGKILL 一台再重啟、一條連線改成丟棄／延遲／重複／重排、
  加入或移除節點 4；S17 的另一半做完後再加上「清空一台的資料目錄後重啟，偵測到之後移除再加回」（[叢集身分](CLUSTER_IDENTITY.md) §7）。
  每種故障持續 1～5 秒後恢復；同時最多一台被殺或被清空，讓叢集一直有機會恢復。
- **結束條件與輸出**：跑滿指定時間（`--duration`），用 §3 的檢查器檢查歷史。輸出 `soak.json`：
  操作數、各狀態的數量、各種故障的次數、每台重啟次數、檢查結果與耗時；另存歷史、嘗試紀錄、故障紀錄與節點 log。
- **兩種長度**：
  - 驗收與 CI 跑短版：pytest 的 `tests/integration/test_soak.py`，90 秒。
  - 一次 1 小時的長版：`python -m tools.soak --duration 3600 --out artifacts/soak-s17`，結果寫進 README 與本文件 §9。

## 6. 保證與不保證

**保證（都有測試）**

- G1 檢查器在差分測試中和窮舉法的結論完全相同。
- G2 浸泡的歷史經檢查器回報 `PASS`，才算通過；`INCONCLUSIVE` 不算通過。
- G3 每次浸泡都留下可以重跑檢查的歷史，以及可以對照的故障紀錄。

**不保證**

- N1 浸泡只證明這段時間、這組故障下沒有找到違反，不是證明沒有。
- N2 故障的時機由 Python 端決定，和 Rust 端的時間點沒有同步；模擬器那種「每一步都能控制」的精細度這裡沒有。
- N3 單機上的 1 小時，和多台機器、真實網路的數天不同；時鐘、磁碟與網路的行為都只來自這台 WSL。
- N4 檢查器只檢查 KV 與 session 的語意，不檢查成員變更請求本身的結果。

## 7. 驗收

驗收契約新增階段 19（和 [叢集身分](CLUSTER_IDENTITY.md) 共用）：列出 §4 的測試、短版浸泡、檢查器的對照組，以及兩份規格。

## 8. 模型分工

- 規格、檢查器與浸泡工具：Opus 5.5（本 session）。
- 獨立審查：另一家的模型 gpt-oss-120b，看檢查器與浸泡工具的 diff，不給預期答案；只送公開的程式碼。

## 9. 實作補記

（實作後填寫。）
