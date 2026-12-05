"""S17 checker: same answers as the exhaustive search, and large histories (docs/LONG_RUN_CHECKS.md section 4)."""
import random
import time

from reference_checker import reference_check
from tools.kv_client import request
from tools.linearizability import UNCERTAIN, apply, check, components


def entry(client, sequence, kind, key, value, start, end, status, result):
    return {**request(client, sequence, kind, key, value), "invocation_time": start,
            "response_time": end, "status": status, "result": result}


def legal_history(rng, operations, clients, keys, uncertain=0.0, retry=0.1, stale=0.05, width=3.0, values=None):
    """A history with a known linearization: each operation takes effect at its own
    point in time, inside an interval drawn around that point. Each client sends one
    request at a time, as the real clients do."""
    kv, sessions = {}, {}
    history = []
    sequence = {c: 0 for c in range(1, clients + 1)}
    last_command = {}
    busy_until = {c: 0.0 for c in sequence}
    now = 0.0
    for n in range(operations):
        now += rng.uniform(.1, 1.0)
        free = [c for c in sequence if busy_until[c] <= now] or [min(busy_until, key=busy_until.get)]
        client = rng.choice(free)
        point = max(now, busy_until[client] + .01)
        roll = rng.random()
        if client in last_command and roll < retry:
            kind, key, value = last_command[client]  # a retry: same request, same sequence
        else:
            kind = rng.choice(["Put", "Put", "Get", "Get", "Delete"])
            key = f"k{rng.randrange(keys)}"
            value = (rng.choice(values) if values else f"v{n}") if kind == "Put" else None
            if kind != "Get":
                sequence[client] += 1
            last_command[client] = (kind, key, value)
        seq = sequence[client]
        if kind != "Get" and roll > 1 - stale and seq > 1:
            seq -= 1  # a delayed older request: rejected without effect
        item = entry(client, seq, kind, key, value, point - rng.uniform(0, width), point + rng.uniform(0, width), "OK", None)
        item["invocation_time"] = max(item["invocation_time"], busy_until[client])
        takes_effect = True
        if rng.random() < uncertain:
            item["status"] = "TIMEOUT_UNKNOWN"
            takes_effect = rng.random() < .5
        if takes_effect:
            kv, sessions, (status, result) = apply(kv, sessions, item)
            if item["status"] not in UNCERTAIN:
                item["status"], item["result"] = status, result
        if item["status"] in UNCERTAIN:
            item["result"] = None
        busy_until[client] = item["response_time"]
        history.append(item)
    return history


def corrupt(rng, history):
    definite = [h for h in history if h["status"] not in UNCERTAIN]
    if not definite:
        return history
    victim = rng.choice(definite)
    choices = [None] + [h["operation"].get("Put", {}).get("value") for h in history if "Put" in h["operation"]]
    victim["result"] = rng.choice([c for c in choices if c != victim["result"]] or ["never-written"])
    if rng.random() < .3:  # or move it earlier, before the write it observed
        victim["invocation_time"] -= 5
        victim["response_time"] = victim["invocation_time"] + .01
    return history


def test_same_answers_as_the_exhaustive_search():
    rng = random.Random(1717)
    counts = {"PASS": 0, "FAIL": 0}
    for case in range(12000):
        # Repeated values let two orders reach the same data with different sessions.
        history = legal_history(rng, rng.randrange(2, 10), rng.choice([2, 3]), rng.choice([1, 2, 3]),
                                uncertain=rng.choice([0, .2]), values=rng.choice([None, ["A", "B"]]))
        if case % 2:
            corrupt(rng, history)
        expected = reference_check(history)
        actual = check(history)
        assert expected["status"] in ("PASS", "FAIL"), expected
        assert actual["status"] == expected["status"], (case, expected, actual, history)
        counts[actual["status"]] += 1
    # Both answers must be common, or the comparison says little.
    assert counts["PASS"] > 5000 and counts["FAIL"] > 3000, counts


def test_known_violations_fail():
    put = entry(1, 1, "Put", "x", "A", 0, 1, "OK", None)
    stale_read = entry(2, 1, "Get", "x", None, 2, 3, "OK", None)
    assert check([put, stale_read])["status"] == "FAIL"
    changed_result = entry(1, 2, "Put", "x", "B", 2, 3, "OK", "Z")
    assert check([put, changed_result])["status"] == "FAIL"
    retry_other_result = entry(1, 1, "Put", "x", "A", 2, 3, "OK", "A")
    assert check([put, retry_other_result])["status"] == "FAIL"
    newer = entry(1, 2, "Put", "x", "B", 2, 3, "OK", "A")
    old_applied = entry(1, 1, "Put", "x", "A", 4, 5, "OK", "B")
    assert check([put, newer, old_applied])["status"] == "FAIL"
    failed = check([put, stale_read, entry(3, 1, "Put", "y", "C", 0, 1, "OK", None)])
    component = failed["failed_component"]
    assert (component["keys"], component["operation_count"]) == (["x"], 2), failed
    assert component["first_unplaced"]["operation"] == {"Get": {"key": "x"}}, failed


def test_the_memo_tells_apart_states_that_differ_only_in_sessions():
    # Two timed-out writes of the same value: either order leaves x == "A", but
    # each client's session remembers a different earlier value. The retries
    # show the order was 2 then 1, and the write of C rules out client 1's write
    # first taking effect at its retry. A memo that ignored sessions would see
    # "both writes placed, x == A" once and refuse the right order the second time.
    one = entry(1, 1, "Put", "x", "A", 0, 3, "TIMEOUT_UNKNOWN", None)
    two = entry(2, 1, "Put", "x", "A", 0, 3, "TIMEOUT_UNKNOWN", None)
    other = entry(3, 1, "Put", "x", "C", 3.2, 3.4, "OK", "A")
    retry_one = entry(1, 1, "Put", "x", "A", 4, 5, "OK", "A")
    retry_two = entry(2, 1, "Put", "x", "A", 4, 5, "OK", None)
    history = [one, two, other, retry_one, retry_two]
    assert reference_check(history)["status"] == "PASS"
    assert check(history)["status"] == "PASS"


def test_independent_writers_split_and_a_shared_writer_joins():
    a = entry(1, 1, "Put", "x", "A", 0, 1, "OK", None)
    b = entry(2, 1, "Put", "y", "B", 0, 1, "OK", None)
    reader = entry(3, 1, "Get", "x", None, 2, 3, "OK", "A")
    assert len(components([a, b, reader])) == 2
    joined = entry(1, 2, "Put", "y", "C", 2, 3, "OK", "B")
    assert len(components([a, b, reader, joined])) == 1
    assert check([a, b, reader, joined])["status"] == "PASS"


def test_ten_thousand_operations_pass_and_one_corruption_fails():
    rng = random.Random(2026)
    history = legal_history(rng, 10000, 5, 5, retry=.05, stale=.02, width=2.0)
    began = time.monotonic()
    result = check(history)
    elapsed = time.monotonic() - began
    assert result["status"] == "PASS", result
    assert result["operation_count"] == 10000 and elapsed < 60, (result, elapsed)
    reads = [h for h in history[4000:6000] if "Get" in h["operation"] and h["result"] is not None]
    reads[0]["result"] = "never-written"
    failed = check(history)
    assert failed["status"] == "FAIL", failed
