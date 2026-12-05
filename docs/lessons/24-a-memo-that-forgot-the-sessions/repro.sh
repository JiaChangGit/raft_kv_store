#!/usr/bin/env bash
# Lesson 24: the S17 linearizability checker remembers which states it has
# already tried. Leave the client sessions out of what it remembers, and it
# still agrees with the old exhaustive checker on 12,000 random histories,
# yet calls one real, linearizable history a violation.
# Works on a copy in a temporary directory; changes nothing in the repository.
set -euo pipefail

LESSON="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$LESSON/../../.." && pwd)"
PY="$ROOT/.venv/bin/python"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/memo-sessions.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
say() { printf '\n== %s\n' "$*"; }

for copy in correct mistake; do
  mkdir "$WORK/$copy"
  (cd "$ROOT" && git ls-files -co --exclude-standard -z -- tools tests/history tests/conftest.py \
     | tar --null -T - -cf -) | tar -x -C "$WORK/$copy"
done
"$PY" -I - "$WORK/mistake/tools/linearizability.py" <<'PY'
import sys
path = sys.argv[1]
text = open(path).read()
old = "tuple(sorted(next_kv.items())),tuple(sorted(next_sessions.items())))"
new = "tuple(sorted(next_kv.items())))"
assert text.count(old) == 1, "anchor not found"
open(path, "w").write(text.replace(old, new, 1))
PY

say "1. The 12,000 random histories (tests/history/test_checker_scale.py::test_same_answers_as_the_exhaustive_search)"
for copy in correct mistake; do
  if (cd "$WORK/$copy" && "$PY" -m pytest -q -p no:cacheprovider \
        "tests/history/test_checker_scale.py::test_same_answers_as_the_exhaustive_search" >"$WORK/$copy.txt" 2>&1); then
    echo "   $copy checker: agrees with the exhaustive search on every history"
  else
    echo "   $copy checker: disagrees (see output)"; tail -5 "$WORK/$copy.txt"
  fi
done

say "2. One history: two writes time out, their retries show the order"
cat > "$WORK/history.py" <<'PY'
import importlib.util, json, sys
root = sys.argv[1]
sys.path.insert(0, root); sys.path.insert(0, root + "/tests/history")
from tools.kv_client import request
from reference_checker import reference_check
spec = importlib.util.spec_from_file_location("checker", root + "/tools/linearizability.py")
checker = importlib.util.module_from_spec(spec); spec.loader.exec_module(checker)
def op(client, kind, key, value, start, end, status, result):
    return {**request(client, 1, kind, key, value), "invocation_time": start,
            "response_time": end, "status": status, "result": result}
history = [
    op(1, "Put", "x", "A", 0, 3, "TIMEOUT_UNKNOWN", None),  # client 1, timed out
    op(2, "Put", "x", "A", 0, 3, "TIMEOUT_UNKNOWN", None),  # client 2, timed out
    op(3, "Put", "x", "C", 3.2, 3.4, "OK", "A"),            # client 3 saw A
    op(1, "Put", "x", "A", 4, 5, "OK", "A"),                # retry of client 1: earlier value A
    op(2, "Put", "x", "A", 4, 5, "OK", None),               # retry of client 2: earlier value none
]
print(json.dumps({"exhaustive": reference_check(history)["status"],
                  "checker": checker.check(history)["status"]}))
PY
for copy in correct mistake; do
  echo "   $copy copy: $("$PY" -I "$WORK/history.py" "$WORK/$copy")"
done

say "RESULT"
echo "Both copies agree with the exhaustive search on all 12,000 random histories."
echo "On the five-operation history, the exhaustive search and the correct checker say PASS;"
echo "the copy whose memo leaves out the sessions says FAIL."
