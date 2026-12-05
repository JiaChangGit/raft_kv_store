"""S17 real-process tests: a wiped member and a second bootstrap (docs/CLUSTER_IDENTITY.md §9)."""
import json
import subprocess
import sys
from tools.cluster import Cluster, ROOT
from tools.kv_client import request
from tools.linearizability import check


def admin(c, *args):
    return subprocess.run([sys.executable, str(ROOT / "tools/kv_admin.py"), "--config", str(c.config), *args],
                          capture_output=True, text=True, timeout=120)


def wipe(c, n):
    """Stop node n and give it an empty data directory; the old one is kept as evidence."""
    c.kill(n)
    old = c.directory / f"node-{n}"
    old.rename(c.directory / f"node-{n}.wiped-{len(list(c.directory.glob(f'node-{n}.wiped-*')))}")


def test_a_wiped_member_counts_for_nothing_until_removed_and_added_again(tmp_path):
    with Cluster(tmp_path) as c:
        assert c.invoke(request(601, 1, "Put", "x", "before"))["status"] == "OK"
        leader = c.wait_leader()
        victim = next(n for n in (1, 2, 3) if n != leader)
        old_id = c.status(victim)["storage_id"]
        wipe(c, victim)
        c.start_node(victim)
        c.wait(lambda: c.status(c.wait_leader())["stale_members"] == [victim])
        restarted = c.status(victim)
        assert restarted["storage_id"] != old_id and restarted["member"] is False, restarted
        # The other two still form a majority.
        assert c.invoke(request(601, 2, "Put", "x", "during"))["status"] == "OK"
        assert c.invoke(request(601, 3, "Get", "x"))["result"] == "during"
        status = admin(c, "status")
        assert json.loads(status.stdout)["stale_members"] == [victim], status
        assert f"remove {victim}, then add {victim}" in status.stderr, status.stderr
        assert c.change("Remove", victim)["status"] == "OK"
        assert c.change("Add", victim)["status"] == "OK"
        c.wait(lambda: c.status(victim)["member"] and not c.status(c.wait_leader())["stale_members"])
        # The re-added node counts again: with the third node stopped, it and
        # the leader still commit a write.
        leader = c.wait_leader()
        third = next(n for n in (1, 2, 3) if n not in (victim, leader))
        c.kill(third)
        assert c.invoke(request(601, 4, "Put", "x", "after"), node=leader)["status"] == "OK"
        assert c.invoke(request(601, 5, "Get", "x"), node=leader)["result"] == "after"
        result = check(c.history)
        (c.directory / "checker.json").write_text(json.dumps(result, indent=2))
        assert result["status"] == "PASS", result


def test_a_node_bootstrapped_on_its_own_cannot_be_added(tmp_path):
    with Cluster(tmp_path, nodes=3, capacity=4) as c:
        assert c.invoke(request(611, 1, "Put", "y", "ours"))["status"] == "OK"
        ours = c.status(c.wait_leader())["cluster_uid"]
        c.start_node(4, bootstrap=True)
        c.wait(lambda: c.status(4)["role"] == "Leader")
        theirs = c.status(4)["cluster_uid"]
        assert theirs not in (None, ours)
        added = admin(c, "add", "4")
        assert json.loads(added.stdout.splitlines()[0])["status"] == "CATCH_UP_FAILED", added
        assert "belongs to another cluster" in added.stderr, added.stderr
        assert c.status(4)["foreign_cluster_messages"] > 0
        leader = c.wait_leader(exclude=[4])
        assert c.status(leader)["voters"] == [1, 2, 3]
        assert c.invoke(request(611, 2, "Get", "y"), node=leader)["result"] == "ours"
        # The repair: wipe it, restart it empty, add it.
        wipe(c, 4)
        c.start_node(4)
        assert c.change("Add", 4)["status"] == "OK"
        c.wait(lambda: c.status(4)["member"] and c.status(4)["cluster_uid"] == ours)
        assert c.invoke(request(611, 3, "Get", "y"), node=c.wait_leader())["result"] == "ours"
