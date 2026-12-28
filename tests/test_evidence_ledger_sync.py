"""
test_evidence_ledger_sync.py — Multi-Worker Persistence & Lookup Tests for EvidenceLedger
"""

import hashlib

from evidence_ledger import EvidenceLedger


def test_two_workers_append_synced_and_sync_from_disk(tmp_path):
    ledger_path = str(tmp_path / "evidence_ledger.json")
    worker_a = EvidenceLedger(persistence_path=ledger_path)
    worker_b = EvidenceLedger(persistence_path=ledger_path)

    trace_a = "2429f03a-c6da-49de-bc70-512a12241482"
    rec_a, snap_a = worker_a.append_synced(
        execution_id="exec-a-001",
        trace_id=trace_a,
        producer_identity="qiskit-aer-local",
        runtime_identity="HYBRID_RUNTIME_v1",
        governance_identity="QCG_GOVERNANCE",
        execution_status="LOCAL",
        runtime_hash=hashlib.sha256(b"res-a").hexdigest(),
        execution_hash=hashlib.sha256(b"exec-a").hexdigest(),
    )
    assert snap_a.sequence_length == 1
    assert rec_a.trace_id == trace_a

    # Worker B initially had 0 records in memory; sync_from_disk() brings Worker A's record
    assert len(worker_b._records) == 0
    assert worker_b.sync_from_disk() is True
    assert len(worker_b._records) == 1
    assert worker_b._records[0].trace_id == trace_a
    assert worker_b.verify_chain() is True

    # Worker B appends a second record without clobbering Worker A's record
    trace_b = "9911aabb-c6da-49de-bc70-512a12241482"
    rec_b, snap_b = worker_b.append_synced(
        execution_id="exec-b-002",
        trace_id=trace_b,
        producer_identity="qiskit-aer-local",
        runtime_identity="HYBRID_RUNTIME_v1",
        governance_identity="QCG_GOVERNANCE",
        execution_status="LOCAL",
        runtime_hash=hashlib.sha256(b"res-b").hexdigest(),
        execution_hash=hashlib.sha256(b"exec-b").hexdigest(),
    )
    assert snap_b.sequence_length == 2
    assert rec_b.execution_sequence == 2
    assert rec_b.previous_execution_hash == snap_a.latest_evidence_hash

    # Worker A syncs and sees both records with intact chain
    assert worker_a.sync_from_disk() is True
    assert len(worker_a._records) == 2
    assert [r.trace_id for r in worker_a._records] == [trace_a, trace_b]
    assert worker_a.verify_chain() is True


def test_reentrant_persistence_lock_does_not_deadlock_fcntl(tmp_path, monkeypatch):
    import evidence_ledger as el

    flock_state = {"locked": False, "ex_calls": 0}

    class FakeFcntl:
        LOCK_EX = 2
        LOCK_UN = 8

        @staticmethod
        def flock(fd, op):
            if op == FakeFcntl.LOCK_EX:
                if flock_state["locked"]:
                    raise RuntimeError("Deadlock: nested fcntl.flock(LOCK_EX) attempted!")
                flock_state["locked"] = True
                flock_state["ex_calls"] += 1
            elif op == FakeFcntl.LOCK_UN:
                flock_state["locked"] = False

    monkeypatch.setattr(el, "fcntl", FakeFcntl)
    ledger = el.EvidenceLedger(persistence_path=str(tmp_path / "evidence_ledger.json"))
    rec, snap = ledger.append_synced(
        execution_id="exec-fcntl-001",
        trace_id="11112222-3333-4444-5555-666677778888",
        producer_identity="qiskit-aer-local",
        runtime_identity="HYBRID_RUNTIME_v1",
        governance_identity="QCG_GOVERNANCE",
        execution_status="LOCAL",
        runtime_hash=hashlib.sha256(b"res").hexdigest(),
        execution_hash=hashlib.sha256(b"exec").hexdigest(),
    )
    assert snap.sequence_length == 1
    assert rec.execution_id == "exec-fcntl-001"
    assert flock_state["ex_calls"] == 1
    assert flock_state["locked"] is False
