# Key points

[中文版](KEY_POINTS.md)

A key-value store replicated with Raft, written from scratch in Rust: one Raft group of up to seven nodes, membership changes one server at a time, snapshots and log compaction, linearizable reads, and one sync to disk for writes that arrive together. New to the subject? Start with the [README](../README.md).

## Architecture

```mermaid
flowchart TB
    C["① client tools"] --> N["② raft-node<br/>network, threads"]
    N -->|event| R["③ raft-core<br/>decisions only"]
    R -->|what to do, in order| N
    N --> S["④ raft-storage<br/>writes to disk"]
    N --> K["⑤ kv-state<br/>the data itself"]
    M["simulator"] -->|same code| R
```

`raft-core` takes one event and returns an ordered list of things to do; it never touches a clock, the network or a disk. The real node and the repeatable simulator therefore run the same decisions. Diagrams with code locations: [ARCHITECTURE.md](ARCHITECTURE.md) (in Chinese).

## Design decisions

| Decision | Reason | Cost |
|---|---|---|
| Decisions are separate from input and output | the same random seed repeats exactly the same run | the node must carry out the returned actions strictly in order |
| A node reports, and is counted, only after its disk has the data | a crash cannot make it forget what it promised | every write waits for a disk |
| Reads stay out of the log; the leader first confirms with a majority that it still leads (ReadIndex) | reads do not grow the log and never return old values | one more round of messages per read |
| Writes of the same round share one sync (group commit) | the more clients at once, the more syncs are saved | no gain with a single client |
| Membership changes one server at a time | the majorities of the old and new lists always overlap | replacing a server takes two steps |
| Each data directory has its own number | votes of a node that comes back wiped do not count | that node has to be removed and added again |

## Effect of sharing a sync

Measured in stage S5 (2026-11-15, one WSL2 machine running all three nodes, the project's own run):

| Clients at once | Writes per second before | Writes per second after | Syncs on the leader |
|---:|---:|---:|---|
| 1 | 279 | 272 | no clear change |
| 8 | 533 | 880 | 480 → 209 |
| 32 | 600 | 1,767 | 1,920 → 349 |

Conditions and full numbers: [PERFORMANCE.md](PERFORMANCE.md) §14 (in Chinese). They say nothing about other hardware.

## Verification

| What | How |
|---|---|
| Unit and integration tests | `cargo test --workspace`, `.venv/bin/python -m pytest -q tests` |
| Lints | `cargo fmt --all -- --check`, `cargo clippy --workspace --all-targets -- -D warnings` |
| Simulation | 1,000 seeds (a seed fixes every random choice, so a run can be repeated exactly) × 10,000 events, checking invariants, conditions that must hold at every step, such as at most one leader per term. Since S17 it also wipes nodes and bootstraps second clusters |
| Crashes | failpoints (test switches that make a process stop itself at a chosen point) between writing, syncing, acknowledging, committing, applying and replying; real processes killed with SIGKILL and restarted on the same data |
| Network faults | proxies that drop, delay, duplicate and reorder whole frames; histories checked for linearizability, of tens of thousands of operations since S17 |
| Soak test | three nodes reading and writing for one hour under seven rotating faults: 343,833 operations, 466 faults (leader isolated 67, follower isolated 66, partition 67, SIGKILL and restart 66, faulty link 67, node 4 added or removed 66, follower wiped, removed and added back 67); the whole history passes the check. Acceptance runs a 90-second version |
| Mutation testing | 91 planted bugs, each run in an isolated copy; every one must make a test fail |
| Lesson reproductions | the reproduction script of each of the 24 bug lessons still runs and reaches the saved conclusion (`bash scripts/run_lesson_repros.sh`) |
| CI | every push to main and every pull request runs format, clippy, the Rust tests, the Python tests and the client demo on GitHub Actions, the same steps as `scripts/clean_rebuild.py`; the simulation, benchmarks and mutation tests stay in the full acceptance |
| Acceptance contract | 19 phases in `acceptance/final.json`, run by `scripts/verify_gate.py`. P00–P08 are the nine phases of the original specification; S1–S6, S10, S12, S16 and S17 added P10–P19, one each. P09 is not used |

Each phase that passes leaves a receipt (a file recording the commands, the results and the source fingerprint) under `artifacts/`, which is not under version control.
`.venv/bin/python scripts/status.py` shows the latest result of each phase and whether it matches the current source.
`bash scripts/final_acceptance.sh` reruns everything from the mutation tests to P19; it can resume after an interruption and stops if a source file changes. It takes about 64 minutes on the author's machine.
The latest tag, `s18-lessons-followed-verified`, is created only after every phase passed on the exact source of that commit.

## Three bugs worth reading

- [A damaged length made a node forget its vote](lessons/01-wal-length-corruption/README.md): an irreversible decision based on a number nobody had checked.
- [A wiped node voted, and committed data was gone](lessons/22-a-wiped-voter-lost-a-committed-entry/README.md): when an algorithm's assumption is broken, something has to notice.
- [The benchmark measured itself](lessons/14-the-benchmark-measured-itself/README.md): when a cost has no explanation, suspect the stopwatch.

All 24 are in the [bug lessons](lessons/README.md) (in Chinese).

## What is not verified

- There is no formal proof, of Raft or of this code.
- The soak test ran once, for one hour, on one WSL machine; the test program decides when faults happen, unsynchronized with the nodes' internal steps.
- The simulator's administrator sends one membership change at a time, and each seed has 64 client operations.
- S1 and S17 were reviewed by someone who did not write them, but only in pieces, because the review tool could read only part of the code at a time; no review read the whole storage layer or the whole change at once ([review record](INDEPENDENT_REVIEW_S1_S17.md), in Chinese).
- The bug lessons are drafts: an AI reader new to the project followed all of them from a fresh clone, and what stopped it was fixed; no person has done so yet.
- SIGKILL is not a power failure; a successful `sync_all` is trusted to mean the data is on disk.
- Restoring a data directory from an old backup is not detected: the storage ID is unchanged, and the node forgets the votes and entries after the backup.
- Performance numbers come from one WSL machine and say nothing about other hardware.
- The diagrams were checked only as Mermaid source; no renderer works on the author's machine.
