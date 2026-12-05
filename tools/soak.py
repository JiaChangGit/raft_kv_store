#!/usr/bin/env python3
"""Soak test: a real three-node cluster under rotating faults, checked for
linearizability at the end (docs/LONG_RUN_CHECKS.md section 5).

    python -m tools.soak --duration 3600 --out artifacts/soak-s17

Five clients send Put, Get and Delete; a request without a definite answer is
sent again with the same client and sequence until it gets one, and the whole
chain is one operation in the history. Faults run one at a time, each kind once
per round in a seeded order, and every fault heals before the next one.
"""
import argparse
import json
import random
import threading
import time
from pathlib import Path

from tools.cluster import Cluster
from tools.kv_client import call, request
from tools.linearizability import check

DEFINITE = {"OK", "INVALID_ARGUMENT", "REQUEST_ID_REUSE"}
KINDS = ("isolate_leader", "isolate_follower", "partition", "kill_restart", "link_fault",
         "membership", "wipe_member")


class Recorder:
    """History of logical operations and a log of every attempt."""

    def __init__(self, directory):
        self.lock = threading.Lock()
        self.history = []
        self.attempts = (directory / "attempts.jsonl").open("w", encoding="utf-8")
        self.nemesis = (directory / "nemesis.jsonl").open("w", encoding="utf-8")
        self.started = time.monotonic()

    def attempt(self, **row):
        with self.lock:
            self.attempts.write(json.dumps(row) + "\n")

    def fault(self, **row):
        row["at"] = round(time.monotonic() - self.started, 3)
        with self.lock:
            self.nemesis.write(json.dumps(row) + "\n")
            self.nemesis.flush()

    def close(self):
        self.attempts.close()
        self.nemesis.close()


def client(cluster, recorder, client_id, keys, think, stop, finish_by, seed):
    """Send operations until `stop`; finish the one in progress by `finish_by`."""
    rng = random.Random(seed)
    sequence = 0
    nodes = list(cluster.ids)
    while not stop.is_set():
        kind = rng.choices(["Put", "Get", "Delete"], weights=[4, 4, 2])[0]
        if kind != "Get":
            sequence += 1
        key = f"k{rng.randrange(keys)}"
        payload = request(client_id, max(sequence, 1), kind, key, f"{client_id}-{sequence}" if kind == "Put" else None)
        first = time.monotonic()
        answer = {"status": "TIMEOUT_UNKNOWN", "result": None}
        hint = None
        while True:
            node = hint if hint in nodes else rng.choice(nodes)
            started = time.monotonic()
            try:
                answer = call(cluster.address(node), payload, timeout=1.0)
            except (OSError, EOFError, ValueError) as error:
                answer = {"status": "TIMEOUT_UNKNOWN", "result": None, "error": type(error).__name__}
            recorder.attempt(client=client_id, sequence=payload["sequence"], node=node, status=answer["status"],
                             start=started, end=time.monotonic())
            if answer["status"] in DEFINITE:
                break
            hint = answer.get("leader_hint")
            if time.monotonic() > finish_by[0]:
                break  # still unknown at the very end: recorded as such
            time.sleep(.02)
        with recorder.lock:
            recorder.history.append({**payload, "invocation_time": first, "response_time": time.monotonic(),
                                     "status": answer["status"] if answer["status"] in DEFINITE else "TIMEOUT_UNKNOWN",
                                     "result": answer.get("result")})
        time.sleep(think)


class Nemesis:
    def __init__(self, cluster, recorder, rng, stop):
        self.c, self.recorder, self.rng, self.stop = cluster, recorder, rng, stop
        self.counts = {kind: 0 for kind in KINDS}
        self.failures = []
        self.wipes = 0

    def leader(self):
        return self.c.wait_leader(timeout=20)

    def members(self):
        return self.c.status(self.leader())["voters"]

    def hold(self):
        self.stop.wait(self.rng.uniform(1, 5))

    def run(self):
        while not self.stop.is_set():
            order = list(KINDS)
            self.rng.shuffle(order)
            for kind in order:
                if self.stop.wait(self.rng.uniform(3, 8)):
                    return
                try:
                    getattr(self, kind)()
                    self.counts[kind] += 1
                except Exception as error:  # a fault that could not run is reported, not fatal
                    self.failures.append({"kind": kind, "error": repr(error)})
                    self.recorder.fault(kind=kind, error=repr(error))
                finally:
                    self.c.proxy.heal()
                    for n in self.c.ids:
                        if self.c.processes.get(n) is None or self.c.processes[n].poll() is not None:
                            self.c.start_node(n)

    def isolate(self, node, kind):
        self.recorder.fault(kind=kind, node=node)
        self.c.proxy.isolate(node)
        self.hold()

    def isolate_leader(self):
        self.isolate(self.leader(), "isolate_leader")

    def isolate_follower(self):
        leader = self.leader()
        self.isolate(self.rng.choice([n for n in self.members() if n != leader]), "isolate_follower")

    def partition(self):
        nodes = list(self.c.ids)
        self.rng.shuffle(nodes)
        side = nodes[:self.rng.randint(1, len(nodes) - 1)]
        self.recorder.fault(kind="partition", side=sorted(side))
        for a in side:
            for b in nodes:
                if b not in side:
                    self.c.proxy.set_rule(a, b, "drop")
                    self.c.proxy.set_rule(b, a, "drop")
        self.hold()

    def kill_restart(self):
        node = self.rng.choice(list(self.c.ids))
        self.recorder.fault(kind="kill_restart", node=node)
        self.c.kill(node)
        self.hold()
        self.c.start_node(node)

    def link_fault(self):
        a, b = self.rng.sample(list(self.c.ids), 2)
        mode = self.rng.choice(["drop", "delay", "duplicate", "reorder"])
        self.recorder.fault(kind="link_fault", source=a, target=b, mode=mode)
        self.c.proxy.set_rule(a, b, mode, delay=.05)
        self.hold()

    def membership(self):
        kind = "Remove" if 4 in self.members() else "Add"
        answer = self.c.change(kind, 4)
        self.recorder.fault(kind="membership", change=kind, node=4, status=answer["status"])

    def wipe_member(self):
        """docs/CLUSTER_IDENTITY.md §7: wipe a follower, see it reported, remove and add it."""
        leader = self.leader()
        node = self.rng.choice([n for n in self.members() if n != leader])
        self.recorder.fault(kind="wipe_member", node=node)
        self.c.kill(node)
        self.wipes += 1
        old = self.c.directory / f"node-{node}"
        old.rename(self.c.directory / f"node-{node}.wiped-{self.wipes}")
        self.c.start_node(node)
        self.c.wait(lambda: node in self.c.status(self.c.wait_leader())["stale_members"], timeout=20)
        removed = self.c.change("Remove", node)
        added = self.c.change("Add", node)
        self.recorder.fault(kind="wipe_repaired", node=node, remove=removed["status"], add=added["status"])


def run(directory, duration, seed=17, clients=5, keys=5, think=.02, drain=60, binary=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    recorder = Recorder(directory)
    began = time.monotonic()
    report = {"command": "python -m tools.soak", "duration_seconds": duration, "seed": seed, "clients": clients,
              "keys": keys, "think_seconds": think}
    with Cluster(directory, nodes=3, capacity=4, snapshot_every=50, record_frames=False, binary=binary) as c:
        c.start_node(4)
        stop_clients, stop_faults = threading.Event(), threading.Event()
        finish_by = [float("inf")]
        workers = [threading.Thread(target=client, args=(c, recorder, 1000 + i, keys, think, stop_clients, finish_by,
                                                         seed * 100 + i), daemon=True) for i in range(clients)]
        nemesis = Nemesis(c, recorder, random.Random(seed), stop_faults)
        fault_thread = threading.Thread(target=nemesis.run, daemon=True)
        for thread in workers + [fault_thread]:
            thread.start()
        time.sleep(duration)
        stop_faults.set()
        fault_thread.join(timeout=120)
        stop_clients.set()
        finish_by[0] = time.monotonic() + drain
        for thread in workers:
            thread.join(timeout=drain + 30)
        status = {n: c.status(n) for n in c.ids if c.processes[n].poll() is None}
        restarts = {n: sum(1 for line in (directory / f"node-{n}.jsonl").open(encoding="utf-8")
                           if '"kind":"started"' in line) - 1 for n in c.ids}
    recorder.close()
    history = recorder.history
    (directory / "history.json").write_text(json.dumps(history))
    checked = time.monotonic()
    result = check(history, max_states=50_000_000)
    statuses = {}
    for h in history:
        statuses[h["status"]] = statuses.get(h["status"], 0) + 1
    report.update({"operation_count": len(history), "statuses": statuses, "faults": nemesis.counts,
                   "fault_errors": nemesis.failures, "restarts": restarts,
                   "check": result, "check_seconds": round(time.monotonic() - checked, 1),
                   "elapsed_seconds": round(time.monotonic() - began, 1),
                   "final_voters": {n: s["voters"] for n, s in status.items()},
                   "stale_replies": {n: s["stale_replies"] for n, s in status.items()},
                   "snapshots_installed": {n: s["snapshots_installed"] for n, s in status.items()}})
    (directory / "soak.json").write_text(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--duration", type=float, required=True, help="seconds of faults and traffic")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--binary", type=Path, help="another raft-node build, e.g. a planted mistake")
    args = parser.parse_args()
    report = run(args.out, args.duration, args.seed, binary=args.binary)
    print(json.dumps({k: report[k] for k in ("operation_count", "statuses", "faults", "fault_errors", "check",
                                             "check_seconds", "elapsed_seconds")}, indent=2))
    return 0 if report["check"]["status"] == "PASS" and not report["fault_errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
