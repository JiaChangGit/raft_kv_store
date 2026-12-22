# Commit 規則與 Figure 8

來源：Raft 論文擴充版的 Figure 2、Figure 3、§5.4.2 與 Figure 8；成員設定的多數見 [成員變更規格](MEMBERSHIP.md)。

`Core::advance_commit` 從本機已落盤的最後一筆往回找 N，要同時符合兩件事才 commit：

- `log[N].term` 等於目前的任期。
- 目前的成員設定裡，已落盤 N 的投票者達到多數。leader 自己是投票者時才算一票。

leader 自己的進度，只在 `persisted(barrier_id)` 成功後增加。收到 follower 的成功回覆時，Core 核對 RPC 編號、
任期、這一任 leader 的編號與那次送出的範圍（prev 加筆數）；對方回報的最後 index 不能取代這次確認的範圍。
已經作廢的 RPC，成功或失敗的回覆都不改變狀態。

Figure 8 的重點：舊任期的 entry 就算暫時存在多數節點，之後任期更高、log 較新的候選人仍可能當選並覆蓋它，
所以不能直接用副本數決定 commit。目前任期的 entry 達到多數並 commit 之後，Log Matching 與選舉限制
會讓它前面的 entry 一起間接 commit。這是協定的條件，不是可以拿掉的保守選項。

測試 `previous_term_entry_requires_current_term_commit` 先建立這個狀態：舊任期的 entry 已在多數節點落盤，
目前任期的 NoOp 只在本機。這時 commit 必須維持不動；等目前任期的 entry 也達到多數，才依序套用舊的 entry 與 NoOp。
另外有一個反例測試：leader 還沒落盤的進度不能算票。這些是有限的測試與推理，不是形式化證明。

Follower 的 commit 上限是這次 AppendEntries 確認的範圍；空的 heartbeat 不會確認自己多出來的尾巴。
commit 不倒退，套用的進度依序增加、不超過 commit。所有 log 變更都先落盤，才送出依賴它的回覆。
