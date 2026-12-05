#!/usr/bin/env bash
# Lesson 22: a node whose data directory is wiped forgets its votes. Let its
# vote count, and the simulator finds a leader that lacks a committed entry.
# Both runs use the S17 source (commit 6bd3500) with the observer as it was
# before S17, so only the classic Raft invariants judge; one run also removes
# the S17 check that ignores replies from a replaced voter.
# Builds in a temporary directory; changes nothing in the repository.
set -euo pipefail

LESSON="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$LESSON/../../.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/wiped-voter.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
say() { printf '\n== %s\n' "$*"; }
SOURCE=6bd3500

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

campaign() {  # campaign NAME SEEDS: run the simulator on $WORK/NAME, print one line
  local dir="$WORK/$1"
  (cd "$dir" && CARGO_TARGET_DIR="$dir/target" cargo run -q --release --locked -p raft-sim -- \
     --seeds "$2" --events 10000 --output "$dir.json" >/dev/null 2>"$dir.err") || true
  python3 -I - "$dir.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
wipes = f"wipes: {report['wipes']}, of them second clusters: {report['rebootstraps']}"
if report["failures"]:
    failure = report["failures"][0]
    print(f"FAILED at seed {failure['seed']}: {failure['invariant']} ({wipes})")
else:
    print(f"all {report['pass_count']} seeds passed ({wipes})")
PY
}

for name in check-kept check-removed; do
  mkdir "$WORK/$name"
  git -C "$ROOT" archive "$SOURCE" crates config Cargo.toml Cargo.lock rust-toolchain.toml | tar -x -C "$WORK/$name"
  sim="$WORK/$name/crates/raft-sim/src/cluster.rs"
  # The observer as before S17: any durable vote of the node counts, and no I11.
  patch "$sim" "                    && ids.of(*voter) == *storage
" ""
  patch "$sim" "        if !configurations.into_iter().flatten().any(majority) {" \
               "        if false && !configurations.into_iter().flatten().any(majority) {"
done
patch "$WORK/check-removed/crates/raft-core/src/lib.rs" \
  "        if self.voters().contains(from) && self.storage_ids().of(from) != message.storage_id {" \
  "        if false {"

say "S17 check kept: replies from a replaced voter are ignored"
echo "   $(campaign check-kept 1000)"
say "S17 check removed: a replaced voter's vote and acknowledgement count"
echo "   $(campaign check-removed 3000)"

say "RESULT"
echo "With the check, 1,000 seeds pass although nodes are wiped. Without it, a node that"
echo "forgot its vote helps elect a leader whose log lacks a committed entry (I4)."
