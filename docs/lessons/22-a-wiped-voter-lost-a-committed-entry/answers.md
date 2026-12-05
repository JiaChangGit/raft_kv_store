# 第 22 篇的解答

**1. 節點 3 只是重開機，沒有被清空，會怎樣？**
它的 log 還有第 1～111 筆，比節點 1 的 81 新，依選舉限制（論文 §5.4.1）不會投給節點 1。節點 1 在 {1,2,3} 裡只有自己一票，選不上。重開機只丟掉記憶體裡的東西，term、投票與 log 都落盤了；清空連磁碟上的也丟了。

**2. 節點 1 被移出設定了，為什麼還能參選？危險嗎？**
它沒收到「把自己移除」的那筆設定，所以它以為自己還在 {1,2,3} 裡（[成員變更](../../MEMBERSHIP.md) §4.2.3 與 N6）。這本身不危險：正常情況下 {1,2,3} 裡的其他節點 log 比它新，不會投給它；G7 也讓它干擾不到現任 leader。危險來自它和一台清空的節點湊在一起。

**3. 為什麼檢查放在計票的一方？**
投票的一方要判斷「候選人的資料目錄編號對不對」，得看自己的設定；它的設定可能落後，例如還沒收到「把某台移除再加回」的那兩筆設定，就會把合法的新 leader 當成冒牌的，拒絕它的 AppendEntries，然後永遠追不上。計票的一方（候選人、leader）用的是自己的設定，判斷錯了最多是選不上或 commit 慢，不會讓別人卡住。規格 §5 有寫這個取捨。

**4. 沒有先移除就 `add 3`，會怎樣？**
節點 3 已經在設定裡，成員變更的第 6 步直接回覆完成，設定不變（[成員變更](../../MEMBERSHIP.md) §7）。它仍然是過期成員：票與確認都不算，`kv_admin.py status` 繼續提醒。測試 `removing_and_adding_a_wiped_voter_records_its_new_storage_id` 的前半段檢查這件事。

**練習的一種做法**
加在 `crates/raft-core/src/membership_tests.rs` 的最後（`Net`、`config`、`noop`、`link` 都在同一個檔案）：

```rust
#[test]
fn exercise_lesson_22() {
    // Node 1 is behind; nodes 2 and 3 hold a later entry. Node 3 is wiped.
    let behind = DurableState::new(1, None, vec![config(1, 1, &[1, 2, 3])]);
    let ahead = DurableState::new(2, None, vec![config(1, 1, &[1, 2, 3]), noop(2, 2)]);
    let mut net = Net::new(&[(1, behind), (2, ahead.clone()), (3, ahead)]);
    net.wipe(3, 903);
    net.timeout(1);
    net.deliver(link(1, 3));
    assert_eq!(net.core(3).state.voted_for, Some(1), "the wiped node granted");
    assert_ne!(net.core(1).role, Role::Leader, "its vote must not elect node 1");
}
```

2026-12-05 實測：照原樣執行 `cargo test -p raft-core exercise_lesson_22` 通過；把 `reply_counts` 的檢查改成 `if false {` 再執行，失敗在 `its vote must not elect node 1`。
