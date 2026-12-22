# Rust Raft KV Store

[![CI](https://github.com/JiaChangGit/raft_kv_store/actions/workflows/ci.yml/badge.svg)](https://github.com/JiaChangGit/raft_kv_store/actions/workflows/ci.yml)

[中文版](README.zh-TW.md)

Data kept on one computer is gone when that computer breaks. Data kept on three raises another question: **when they disagree, which one is right?** This project is a small database, written from scratch in Rust, that lives on several machines and uses a set of rules called Raft to make them always tell the same story. If one of three breaks, reading and writing go on.

For the design decisions and the test results, read the [key-points report](docs/KEY_POINTS.en.md).

## Picture three clerks with three ledgers

A shop has three clerks. Each keeps a ledger, and the three must stay identical. They first choose one clerk to be on duty, and every customer goes to that one. The clerk on duty writes the entry down and asks the other two to copy it. **Once two ledgers have it, the entry counts.**

```mermaid
flowchart TB
    C["① customer: set x to A"] --> L["② clerk on duty (leader)<br/>writes it in its own ledger"]
    L --> F1["③ clerk 2<br/>copies it, then reports"]
    L --> F2["③ clerk 3<br/>copies it, then reports"]
    F1 --> M["④ two ledgers have it<br/>the entry counts"]
    M --> R["⑤ tell the customer: done"]
```

1. Every request goes to the clerk on duty, who decides the order, so there is only one order.
2. The entry goes into that clerk's own ledger first. The ledger is on disk and is still there after a restart.
3. The other two write it into theirs, and report only when it is written.
4. With two of three ledgers done, the entry counts; nobody waits for the slowest one.
5. Only now is the customer told that it worked.

If the clerk on duty disappears, the other two choose a new one. A clerk whose ledger is behind cannot be chosen, so an entry that counted is still there. A single clerk left alone stops accepting writes, because it cannot tell whether the others have already chosen someone else.

## Try it

You need Linux (WSL2 is fine), Python 3 and Rust installed through rustup. [docs/SETUP.md](docs/SETUP.md) walks through the installation (in Chinese).

```bash
git clone https://github.com/JiaChangGit/raft_kv_store.git
cd raft_kv_store
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cargo build --workspace --locked
.venv/bin/python -m tools.learning_demo --output-dir artifacts/runs/my-first-demo
```

If `cargo` is not found, run `. "$HOME/.cargo/env"` first. The last line is a demo; it took about 2 seconds on the author's machine. It does this:

1. Start three nodes and let them choose a leader.
2. Write `lesson-x=A` and read it back.
3. Kill the leader.
4. Wait until the other two have a new leader, and read again: still `A`.
5. Restart the killed node and wait until it has caught up.

It ends by printing the path of a `result.json`; `"status": "PASS"` inside means that every step went as expected. Use a new folder name for another run. [docs/HANDS_ON.md](docs/HANDS_ON.md) explains where each number comes from (in Chinese).

## Three things that are easy to get wrong

**Say "written" only after it is written.** A node that reports before its disk has the entry can lose it in a crash while the others still count on it.

**A read must check that the leader is still the leader.** When the network splits, the old leader may not know that the others have chosen a new one. Before it answers, it asks a majority.

**A clerk with a blank ledger is not the same clerk.** It has forgotten its votes; voting again under its old name can elect a leader that lacks data. This project gives each data directory its own number and recognizes the case.

## Words

| Word | In plain terms |
|---|---|
| node | one of the machines; one clerk |
| leader, follower | the one on duty, and the ones that copy |
| term | which turn of duty it is; every election adds one |
| log | the ledger, entry after entry in order |
| commit | a majority has it, so the entry counts |
| WAL | the file on disk that is written first and used to recover after a restart |
| snapshot | the current result, saved so that old pages of the ledger can go |

## What to read next

Most documents are in Traditional Chinese; the [glossary](docs/GLOSSARY.md) explains every term they use.

1. [Hands on](docs/HANDS_ON.md): every step and number of the demo above.
2. [Architecture](docs/ARCHITECTURE.md): the parts of the program, one write and one read, in four diagrams.
3. [Guided reading](docs/LEARNING_GUIDE.md): one write through the whole program.
4. [Bug lessons](docs/lessons/README.md): 24 bugs met while building it, each of which you can reproduce.
5. [Questions and answers](docs/FAQ.md): 27 questions to check your understanding.

[docs/README.md](docs/README.md) lists every document, and [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) says what each stage added and why.

## Starting the three nodes yourself

Run everything from the repository root.

Start three nodes, each in its own terminal. Only node 1 bootstraps, and only once for the whole cluster; the others start empty.
`--bootstrap` acts only on an empty data directory, so keeping it on a restart is harmless. The nodes keep printing JSON log lines; redirect them to a file if you like.

```bash
cargo run -p raft-node -- --id 1 --config config/cluster.toml --data-dir data/node-1 --bootstrap
cargo run -p raft-node -- --id 2 --config config/cluster.toml --data-dir data/node-2
cargo run -p raft-node -- --id 3 --config config/cluster.toml --data-dir data/node-3
```

After a few seconds, once node 1 is the leader, add nodes 2 and 3 to the membership configuration from another terminal, then write and read a key:

```bash
.venv/bin/python tools/kv_admin.py --config config/cluster.toml add 2
.venv/bin/python tools/kv_admin.py --config config/cluster.toml add 3
.venv/bin/python -m tools.kv_client --address 127.0.0.1:7201 --address 127.0.0.1:7202 --address 127.0.0.1:7203 --client-id 7 --sequence 0 Put x A
.venv/bin/python -m tools.kv_client --address 127.0.0.1:7201 --address 127.0.0.1:7202 --address 127.0.0.1:7203 --client-id 7 --sequence 1 Get x
```

What to expect:
- `add 2` replies `"status": "OK", "result": "1,2"`, then prints a warning that two nodes cannot tolerate a failure. It is a reminder, not an error.
- `add 3` replies `"result": "1,2,3"`.
- Put replies `"status": "OK", "result": null`; `null` means x had no previous value.
- Get replies `"result": "A"`.

A client sends one request at a time. After `TIMEOUT_UNKNOWN`, retry with the same client ID, sequence and content; a new request uses the next sequence. Put and Delete return the previous value.
`.venv/bin/python tools/kv_admin.py --config config/cluster.toml status` prints a summary of the cluster: the leader, the term, the members, where the membership configuration sits in the log and whether it is committed. `remove N` takes a node out.
To replace a failed node, add the new one first, then remove the old one.
A node that comes back under its old ID with a wiped data directory is recognized: its votes and acknowledgements do not count, and `status` lists it under `stale_members`; `remove` it, then `add` it, and it is a member again with its new directory.
A second node started with `--bootstrap` becomes another cluster; `add` replies `CATCH_UP_FAILED` and says why. Wipe its data directory, restart it without `--bootstrap` and add it.
Restoring a data directory from an old backup is not detected; do not do it.
[docs/HANDS_ON.md](docs/HANDS_ON.md) runs an election, a write, killing the leader and restarting it with one command, and explains where each number comes from (in Chinese).

## About AI tools

Most of the code, tests and documents were written by AI coding assistants under the author's direction. The author set the scope, approved the specification of every stage, spot-checked results and approved every outward action (push, release).
Correctness does not rest on the writer's word: every feature has to pass the tests and acceptance listed in the report, and each of the three independent reviews was done by a reviewer who had not worked on the part under review, except for S1 (see the [key-points report](docs/KEY_POINTS.en.md#what-is-not-verified)).

## Licence

MIT; see [LICENSE](LICENSE).
