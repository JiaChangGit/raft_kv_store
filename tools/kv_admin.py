#!/usr/bin/env python3
"""Cluster membership administration (docs/MEMBERSHIP.md §10).

    tools/kv_admin.py --config cluster.toml status
    tools/kv_admin.py --config cluster.toml add 4
    tools/kv_admin.py --config cluster.toml remove 2

Reads the address book from the cluster's TOML file, finds the leader and asks
it to add or remove one node. Bootstrap exactly one node, once
(raft-node --bootstrap); start every other node with an empty data directory
and add it here. To replace a failed node, add the new one first, then remove
the old one (dissertation §4.4). Stop a node only after it has been removed.

Since S17 (docs/CLUSTER_IDENTITY.md §6, §7) the leader ignores a member whose
data directory was wiped; `status` lists it under stale_members, and removing
it and adding it again makes it a member with its new directory. A node that
was bootstrapped into another cluster cannot be added: wipe its data
directory, restart it without --bootstrap, then add it.
"""
import argparse
import json
from pathlib import Path
import sys
import time
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.kv_client import call  # noqa: E402

RETRY = ("NOT_LEADER", "CHANGE_IN_PROGRESS")


def address_book(path):
    config = tomllib.loads(Path(path).read_text())
    return {node["id"]: node["client_addr"] for node in config["nodes"]}


def statuses(book):
    found = {}
    for node, address in sorted(book.items()):
        try:
            found[node] = call(address, {"status": True}, timeout=.5)
        except (OSError, EOFError, ValueError):
            found[node] = None
    return found


def main_cluster(found):
    """The cluster UID most answering nodes report (docs/CLUSTER_IDENTITY.md §6).
    A node bootstrapped on its own reports another one and may lead it."""
    uids = [s["cluster_uid"] for s in found.values() if s and s.get("cluster_uid") is not None]
    return max(sorted(set(uids)), key=uids.count) if uids else None


def leader(book, found=None):
    """The node of the main cluster reporting itself leader with the highest term, if any."""
    found = found if found is not None else statuses(book)
    main = main_cluster(found)
    leaders = [(s["term"], n) for n, s in found.items()
               if s and s["role"] == "Leader" and s.get("cluster_uid") == main]
    return max(leaders)[1] if leaders else None


def change(book, kind, node, timeout=60.0):
    deadline = time.monotonic() + timeout
    answer = {"status": "NOT_LEADER", "result": None}
    while time.monotonic() < deadline:
        target = leader(book)
        if target is not None:
            try:
                answer = call(book[target], {"version": 1, "membership": {kind: node}}, timeout=17)
            except (OSError, EOFError, ValueError):
                answer = {"status": "TIMEOUT_UNKNOWN", "result": None}
            if answer["status"] == "TIMEOUT_UNKNOWN":
                # Unknown outcome: asking again answers OK at once if it took effect.
                continue
            if answer["status"] not in RETRY:
                return answer
        time.sleep(.2)
    return answer


def explain_failed_add(book, node):
    """A node of another cluster drops the leader's messages, so catching it up
    fails; say so when its status shows another cluster UID."""
    found = statuses(book)
    target = leader(book, found)
    ours = found[target]["cluster_uid"] if target is not None else None
    theirs = found[node]["cluster_uid"] if found.get(node) else None
    if ours is not None and theirs is not None and theirs != ours:
        print(f"node {node} belongs to another cluster (UID {theirs}, this one is {ours}); it was bootstrapped "
              f"on its own. Stop it, wipe its data directory, restart it without --bootstrap, then add it.",
              file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, help="the cluster TOML file (address book)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="print the leader's view of the configuration")
    for name in ("add", "remove"):
        sub.add_parser(name).add_argument("node", type=int, choices=range(1, 8))
    args = parser.parse_args()
    book = address_book(args.config)
    if args.command == "status":
        found = statuses(book)
        target = leader(book, found)
        if target is None:
            print(json.dumps({"leader": None}))
            return 1
        s = found[target]
        others = [n for n, other in found.items()
                  if other and other.get("cluster_uid") not in (None, s["cluster_uid"])]
        for node in others:
            print(f"warning: node {node} belongs to another cluster (UID {found[node]['cluster_uid']})",
                  file=sys.stderr)
        print(json.dumps({"leader": target, "term": s["term"], "voters": s["voters"],
                          "config_index": s["config_index"], "config_committed": s["config_committed"],
                          "catching_up": s["catching_up"], "cluster_uid": s["cluster_uid"],
                          "stale_members": s["stale_members"]}))
        for node in s["stale_members"]:
            print(f"warning: node {node}'s data directory was replaced since it was added; its votes and "
                  f"acknowledgements do not count. Run: remove {node}, then add {node}", file=sys.stderr)
        return 0
    answer = change(book, "Add" if args.command == "add" else "Remove", args.node)
    print(json.dumps(answer))
    if answer["status"] == "CATCH_UP_FAILED" and args.command == "add":
        explain_failed_add(book, args.node)
    if answer["status"] != "OK":
        return 1
    size = len(answer["result"].split(","))
    if size < 3:
        print(f"warning: the configuration has {size} node(s) and cannot tolerate a failure", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
