# Rust Raft KV Store

[![CI](https://github.com/JiaChangGit/raft_kv_store/actions/workflows/ci.yml/badge.svg)](https://github.com/JiaChangGit/raft_kv_store/actions/workflows/ci.yml)

[English](README.md)

資料只存在一台電腦，那台壞了就沒了。存在三台，又會有新的問題：**三台說的不一樣時，該信誰？** 這個專案用 Rust 從零寫出一個存在好幾台機器上的小型資料庫，用一套叫 Raft 的規則讓它們永遠說同一件事。三台裡壞了一台，照樣能讀能寫。

想直接看設計決定和驗證結果，讀[重點報告](docs/KEY_POINTS.md)。

## 先想像三位店員和三本帳本

一家店有三位店員，每人一本帳本，內容要一模一樣。大家先選出一位值班的人，客人要記帳都找他。他記下一筆，再請另外兩位也照著寫。**有兩本寫好了，這一筆才算數。**

```mermaid
flowchart TB
    C["① 客人：把 x 記成 A"] --> L["② 值班的人（leader）<br/>先寫進自己的帳本"]
    L --> F1["③ 店員 2<br/>照著寫，寫好才回報"]
    L --> F2["③ 店員 3<br/>照著寫，寫好才回報"]
    F1 --> M["④ 連自己有兩本寫好了<br/>這一筆算數"]
    M --> R["⑤ 告訴客人：記好了"]
```

1. 客人的要求都交給值班的人，順序由他決定，所以不會有兩種順序。
2. 他先寫進自己的帳本。帳本在磁碟上，停電再開也還在。
3. 另外兩位也寫進自己的帳本，寫好才回報。
4. 三本裡有兩本寫好，這一筆就算數，不必等最慢的那位。
5. 這時才告訴客人成功。

值班的人突然不見了怎麼辦？剩下兩位會重新選一位。帳本比較舊的人選不上，所以算數的那一筆一定還在。三台裡只剩一台時就不再接受寫入，因為它沒辦法確定別人是不是已經選了新的人。

## 自己跑一次

需要 Linux（WSL2 也可以）、Python 3，以及用 rustup 安裝的 Rust。還沒裝的話，[從零開始](docs/SETUP.md)會帶著一步一步裝。

```bash
git clone https://github.com/JiaChangGit/raft_kv_store.git
cd raft_kv_store
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cargo build --workspace --locked
.venv/bin/python -m tools.learning_demo --output-dir artifacts/runs/my-first-demo
```

如果說找不到 `cargo`，先執行 `. "$HOME/.cargo/env"`。最後一行是示範，在作者的電腦上約 2 秒。它會做這些事：

1. 開三台，選出值班的那台。
2. 寫入 `lesson-x=A`，再讀出來。
3. 直接終止值班的那台。
4. 等另外兩台選出新的，再讀一次，還是 `A`。
5. 把被終止的那台重新開起來，等它補上缺的部分。

結尾印出 `結果：…/result.json`，裡面的 `"status": "PASS"` 表示每一步都符合預期。要再跑一次時，換一個資料夾名稱。每個數字是怎麼來的，寫在[實際操作](docs/HANDS_ON.md)。

## 最容易弄錯的三件事

**寫好才能說寫好。** 還沒寫進磁碟就回報，停電之後那一筆就不見了，別人卻以為它還在。

**讀取也要確認自己還在值班。** 網路斷掉時，舊的值班者可能不知道別人已經選了新的。所以回答之前，它要先問過多數人。

**清空帳本再回來，不能當作原本那個人。** 它忘了自己投過的票，用原來的身分再投一次，就可能選出一個缺了資料的人。這個專案給每份資料一個編號，認得出這種情況。

## 名詞

| 名詞 | 白話 |
|---|---|
| 節點（node） | 一台參與的機器，也就是一位店員 |
| leader、follower | 值班的、跟著寫的 |
| term | 第幾次值班；每選一次就加一 |
| log | 帳本，一筆一筆依順序寫 |
| commit | 多數都寫好，這一筆算數了 |
| WAL | 先寫進磁碟的紀錄檔，重開機後靠它恢復 |
| 快照（snapshot） | 帳本太長時，記下目前的結果，把舊的頁拿掉 |

更完整的列表在[名詞表](docs/GLOSSARY.md)。

## 接著讀什麼

1. [實際操作](docs/HANDS_ON.md)：上面那個示範的每一步、每個數字。
2. [架構說明](docs/ARCHITECTURE.md)：程式分成哪幾塊，一次寫入和一次讀取怎麼走，有四張圖。
3. [帶讀](docs/LEARNING_GUIDE.md)：跟著一筆寫入走完整個程式。
4. [bug 教學](docs/lessons/README.md)：開發時真的碰到的 24 個錯誤，每個都可以自己重現。
5. [自問自答](docs/FAQ.md)：27 題，檢查自己懂了沒有。

[docs/README.md](docs/README.md) 列出全部文件。各階段加了什麼、為什麼這樣排，寫在[開發歷程](docs/DEVELOPMENT.md)。

## 三台分開啟動

想自己操作每一台，照這一節。所有命令都在專案根目錄執行。

開三個 terminal，各啟動一台。只有節點 1 帶 `--bootstrap`，整個叢集也只引導這一次；其他節點以空的資料目錄啟動。
`--bootstrap` 只對完全空白的資料目錄有作用，之後重啟時帶著也沒關係。節點會持續印出 JSON 格式的紀錄，可以導到檔案。

```bash
cargo run -p raft-node -- --id 1 --config config/cluster.toml --data-dir data/node-1 --bootstrap
cargo run -p raft-node -- --id 2 --config config/cluster.toml --data-dir data/node-2
cargo run -p raft-node -- --id 3 --config config/cluster.toml --data-dir data/node-3
```

等幾秒，節點 1 成為 leader 之後，在另一個 terminal 把節點 2、3 加進成員設定，再寫入並讀回一個 key：

```bash
.venv/bin/python tools/kv_admin.py --config config/cluster.toml add 2
.venv/bin/python tools/kv_admin.py --config config/cluster.toml add 3
.venv/bin/python -m tools.kv_client --address 127.0.0.1:7201 --address 127.0.0.1:7202 --address 127.0.0.1:7203 --client-id 7 --sequence 0 Put x A
.venv/bin/python -m tools.kv_client --address 127.0.0.1:7201 --address 127.0.0.1:7202 --address 127.0.0.1:7203 --client-id 7 --sequence 1 Get x
```

預期的結果：
- `add 2` 回 `"status": "OK", "result": "1,2"`，接著印一行警告：只有兩台時，任何一台故障都會讓叢集停下來。這是提醒，不是錯誤。
- `add 3` 回 `"result": "1,2,3"`。
- Put 回 `"status": "OK", "result": null`：`null` 表示 x 原本沒有值。
- Get 回 `"result": "A"`。

每個 client 一次只送一個請求。收到 `TIMEOUT_UNKNOWN` 時，用相同的 client ID、sequence 與內容重試；新的請求用下一個 sequence。Put 與 Delete 會回傳先前的值。
`.venv/bin/python tools/kv_admin.py --config config/cluster.toml status` 印出叢集的摘要：leader、term、成員、成員設定的位置與它是否已 commit。`remove N` 移除一台。
換掉故障的節點時，先加入新的，再移除舊的。
清空過資料目錄的節點用原來的編號回來時，叢集認得出它：它的票與確認都不算，`status` 把它列在 `stale_members`；照提示先 `remove` 再 `add`，它就以新的資料目錄重新成為成員。
第二台節點也用 `--bootstrap` 啟動時，它會成為另一個叢集；`add` 會回覆 `CATCH_UP_FAILED` 並說明原因，要清空它的資料目錄、不帶 `--bootstrap` 重啟再加入。
用舊的備份還原資料目錄偵測不到，不要這樣做（原因見 [自問自答](docs/FAQ.md) Q20 與 [叢集身分](docs/CLUSTER_IDENTITY.md)）。
[docs/HANDS_ON.md](docs/HANDS_ON.md) 用一行命令跑完選舉、寫入、終止 leader 再重新啟動，並解釋每個數字是怎麼來的。

## 關於 AI 工具

程式、測試與文件大多由 AI 程式助理在作者的規劃下撰寫。作者決定範圍、核准每個階段的規格、抽查結果，所有對外的操作（push、發布）都經作者核准。
正確與否不靠撰寫者自己說：每項功能都要通過上面列的測試與驗收；三次獨立審查的審查者都沒有參與被審查部分的實作，只有 S1 例外（見[重點報告](docs/KEY_POINTS.md#沒有驗證的事)）。

## 授權

MIT，見 [LICENSE](LICENSE)。
