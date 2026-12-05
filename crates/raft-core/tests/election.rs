use raft_core::*;
use raft_protocol::*;

/// Node n has the storage ID 100 + n, as in the unit tests.
fn sid(id: NodeId) -> u64 {
    100 + u64::from(id)
}
fn sids_of(voters: &[NodeId]) -> Vec<u64> {
    voters.iter().map(|id| sid(*id)).collect()
}
/// A core that already knows its cluster (UID 7), as the node program sets it.
fn test_core(id: NodeId, state: DurableState) -> Result<Core, String> {
    let mut core = Core::new(id, sid(id), state)?;
    core.set_cluster_uid(7);
    Ok(core)
}
use std::collections::{BTreeMap, VecDeque};

fn envelope(from: u8, to: u8, rpc_id: u64, body: Rpc) -> Envelope {
    Envelope {
        version: 1,
        cluster_id: CLUSTER.into(),
        cluster_uid: 7,
        storage_id: sid(from),
        from,
        to,
        rpc_id,
        body,
    }
}
/// Nodes 1, 2 and 3 configured at index 1, term 1. A node without any
/// configuration never campaigns (docs/MEMBERSHIP.md §9.2).
fn three_nodes() -> DurableState {
    DurableState::new(
        1,
        None,
        vec![LogEntry {
            index: 1,
            term: 1,
            command: Command::Config {
                voters: vec![1, 2, 3],
                storage_ids: sids_of(&[1, 2, 3]),
            },
        }],
    )
}
fn execute(core: &mut Core, effects: Vec<Effect>) -> Vec<Envelope> {
    let mut output = vec![];
    for e in effects {
        match e {
            Effect::Persist { barrier_id, .. } => {
                assert!(core.persisted(barrier_id).is_empty());
            }
            Effect::Send(m) => output.push(m),
            _ => {}
        }
    }
    output
}
#[test]
fn single_leader_per_term() {
    for seed in 0..100u64 {
        let mut random = seed.wrapping_add(0x9e3779b97f4a7c15);
        let mut choose = |length: usize| {
            random ^= random << 13;
            random ^= random >> 7;
            random ^= random << 17;
            random as usize % length
        };
        let mut nodes: Vec<_> = [1, 2, 3]
            .into_iter()
            .map(|id| test_core(id, three_nodes()).unwrap())
            .collect();
        let mut messages = VecDeque::new();
        for offset in 0..3 {
            let i = (seed as usize + offset) % 3;
            let generation = nodes[i].election_generation;
            let fx = nodes[i].step(Event::ElectionTimeout { generation });
            messages.extend(execute(&mut nodes[i], fx));
        }
        while !messages.is_empty() {
            let m = messages.remove(choose(messages.len())).unwrap();
            let i = (m.to - 1) as usize;
            let fx = nodes[i].step(Event::Message(m));
            messages.extend(execute(&mut nodes[i], fx));
        }
        assert!(nodes.iter().all(|n| n.role != Role::Leader));
        let i = choose(3);
        let generation = nodes[i].election_generation;
        let fx = nodes[i].step(Event::ElectionTimeout { generation });
        messages.extend(execute(&mut nodes[i], fx));
        let mut winners = BTreeMap::new();
        for _ in 0..100 {
            if messages.is_empty() {
                break;
            }
            let m = messages.remove(choose(messages.len())).unwrap();
            let i = (m.to - 1) as usize;
            let fx = nodes[i].step(Event::Message(m));
            messages.extend(execute(&mut nodes[i], fx));
            for n in &nodes {
                if n.role == Role::Leader {
                    assert_eq!(*winners.entry(n.state.term).or_insert(n.id), n.id);
                }
            }
        }
        assert_eq!(winners.len(), 1);
    }
}
#[test]
fn stale_candidate_rejected() {
    let state = DurableState::new(
        4,
        None,
        vec![LogEntry {
            index: 1,
            term: 3,
            command: Command::NoOp,
        }],
    );
    let mut n = test_core(1, state).unwrap();
    let fx = n.step(Event::Message(envelope(
        2,
        1,
        9,
        Rpc::RequestVote {
            term: 4,
            candidate_id: 2,
            last_log_index: 200,
            last_log_term: 2,
        },
    )));
    assert!(
        execute(&mut n, fx)
            .iter()
            .any(|m| matches!(m.body, Rpc::VoteResponse { granted: false, .. }))
    );
    assert_eq!(n.state.voted_for, None);
    let fx = n.step(Event::Message(envelope(
        2,
        1,
        10,
        Rpc::RequestVote {
            term: 4,
            candidate_id: 2,
            last_log_index: 1,
            last_log_term: 3,
        },
    )));
    assert!(matches!(fx.first(), Some(Effect::Persist { .. })));
    execute(&mut n, fx);
    let fx = n.step(Event::Message(envelope(
        3,
        1,
        11,
        Rpc::RequestVote {
            term: 4,
            candidate_id: 3,
            last_log_index: 1,
            last_log_term: 3,
        },
    )));
    assert!(
        execute(&mut n, fx)
            .iter()
            .any(|m| matches!(m.body, Rpc::VoteResponse { granted: false, .. }))
    );
    assert_eq!(n.state.voted_for, Some(2));
}
#[test]
fn vote_persist_intent_before_reply() {
    let mut n = test_core(1, three_nodes()).unwrap();
    let fx = n.step(Event::ElectionTimeout { generation: 0 });
    let barrier = match fx.first().unwrap() {
        Effect::Persist { barrier_id, delta } => {
            assert_eq!(delta.term, 2);
            assert_eq!(delta.voted_for, Some(1));
            *barrier_id
        }
        _ => panic!("vote messages lack leading durability barrier"),
    };
    assert_eq!(
        fx.iter().filter(|e| matches!(e, Effect::Send(_))).count(),
        2
    );
    assert!(
        n.step(Event::ElectionTimeout {
            generation: n.election_generation
        })
        .is_empty()
    );
    assert_eq!(n.state.term, 2);
    assert!(n.persisted(barrier + 1).is_empty());
    assert!(
        n.step(Event::ElectionTimeout {
            generation: n.election_generation
        })
        .is_empty()
    );
    n.storage_failed();
    assert!(n.persisted(barrier).is_empty());
    assert!(n.failed());
    let mut follower = test_core(2, DurableState::default()).unwrap();
    let fx = follower.step(Event::Message(envelope(
        1,
        2,
        1,
        Rpc::RequestVote {
            term: 1,
            candidate_id: 1,
            last_log_index: 0,
            last_log_term: 0,
        },
    )));
    assert!(matches!(fx.first(), Some(Effect::Persist { .. })));
    assert!(matches!(
        fx.last(),
        Some(Effect::Send(Envelope {
            body: Rpc::VoteResponse { granted: true, .. },
            ..
        }))
    ));
}
