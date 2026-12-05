#!/usr/bin/env bash
# Lesson 23: the simulator's new invariant I11 ("a commit counts only the
# storage IDs its configuration recorded") reported two violations that were
# its own mistakes. Three versions of the observer on the same S17 source
# (commit 6bd3500): the first and second drafts, and the one that shipped.
# Builds in a temporary directory; changes nothing in the repository.
set -euo pipefail

LESSON="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$LESSON/../../.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/observer-evidence.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
say() { printf '\n== %s\n' "$*"; }
SOURCE=6bd3500
CURRENT_DISK_ONLY='            if storage[i] == id {
                Some(&disks[i].durable)
            } else {
                retired
                    .iter()
                    .find(|(node, old, _)| *node == i && *old == id)
                    .map(|(_, _, state)| state)
            }'
NO_RETIRED='            let _ = retired;
            (storage[i] == id).then_some(&disks[i].durable)'

patch() {  # patch FILE OLD NEW
  python3 -I - "$@" <<'PY'
import sys
path, old, new = sys.argv[1:]
text = open(path).read()
assert text.count(old) == 1, f"anchor not found in {path}: {old[:60]}"
open(path, "w").write(text.replace(old, new, 1))
PY
  touch "$1"  # a copy keeps old modification times; make cargo rebuild (lesson 06)
}

campaign() {  # campaign NAME: run the simulator on $WORK/NAME, print one line
  local dir="$WORK/$1"
  (cd "$dir" && CARGO_TARGET_DIR="$dir/target" cargo run -q --release --locked -p raft-sim -- \
     --seeds 1000 --events 10000 --output "$dir.json" >/dev/null 2>"$dir.err") || true
  python3 -I - "$dir.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
if report["failures"]:
    failure = report["failures"][0]
    print(f"FAILED at seed {failure['seed']}: {failure['invariant']}")
else:
    print(f"all {report['pass_count']} seeds passed; commits checked by I11: {report['commits_checked']}")
PY
}

for name in draft-1 draft-2 shipped; do
  mkdir "$WORK/$name"
  git -C "$ROOT" archive "$SOURCE" crates config Cargo.toml Cargo.lock rust-toolchain.toml | tar -x -C "$WORK/$name"
done
for name in draft-1 draft-2; do
  patch "$WORK/$name/crates/raft-sim/src/cluster.rs" "$CURRENT_DISK_ONLY" "$NO_RETIRED"
done
patch "$WORK/draft-1/crates/raft-sim/src/cluster.rs" "                [old_members, n.members()]," "                [None, n.members()],"

say "Draft 1: the configuration after the event, the disks as they are now"
echo "   $(campaign draft-1)"
say "Draft 2: the configuration before or after the event, the disks as they are now"
echo "   $(campaign draft-2)"
say "Shipped: before or after the event, and a wiped disk's last durable state"
echo "   $(campaign shipped)"

say "RESULT"
echo "Both drafts report I11 violations that the code did not commit: the first judged a"
echo "commit by a configuration appended after it, the second ignored an acknowledgement"
echo "sent before its disk was wiped. The shipped observer passes every seed."
