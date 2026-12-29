"""Exercise new application releases inside the selected synthetic executor."""
from contextlib import closing
import sys

from demo.local_delivery import Fixture
from host.delivery import reference, request_id
from protocol import activation_contract
from protocol.deploy_protocol import Ledger, canonical, need, release_source


def exercise_products(home, target, activation, origin, *, baseline=None):
    """Use one ledger and one running executor for every application operation."""
    ledger = home / "ledger.sqlite3"
    slot = activation["artifact"]["digest"]["value"]
    need(ledger.is_file(), "ORIGINAL_EXECUTOR_REQUIRED")
    # The worker measured its loaded bundle. Compare with the original ledger
    # before creating the site, then close the read transaction before writing.
    with closing(Ledger(ledger, read_only=True)) as reader:
        selected = reader.checkpoint(target)
        generation = selected["generation"]
        need(selected["accepted"] and generation == activation["generation"]
             and canonical(selected["activation"]) == canonical(activation)
             and selected["active"] == activation["artifact"]
             and reader.activation_origin(target, generation) == origin
             and str((home / "slots/current").readlink()) == slot, "SELECTED_EXECUTOR_MISMATCH")
        if generation == 0:
            # enroll_fixture records the verified authorization and release
            # directly. It never creates an upgrade request for the baseline.
            need(baseline is not None and reader.lookup(origin) is None, "SELECTED_EXECUTOR_MISMATCH")
            intent = baseline
        else:
            original = reader.original(target, origin)
            need(baseline is None and original["phase"] == "accepted", "SELECTED_EXECUTOR_MISMATCH")
            intent = original["intent"]
        need(request_id(intent) == origin, "SELECTED_EXECUTOR_MISMATCH")
        activation_contract.authority(target, intent, reader.authorization(origin))
        observed = activation_contract.activation(target, intent, activation, generation)
        need(reader.release_binding(target, generation) ==
             dict(kind="executor", activation=observed, source=release_source(intent)),
             "SELECTED_EXECUTOR_MISMATCH")
    site = home / "site"
    site.mkdir(mode=0o700)
    receipts = []
    calls = 0

    def forbidden(_):
        nonlocal calls
        calls += 1
        raise AssertionError("no evaluation reader in this exercise")

    with closing(Fixture(site, ledger_path=ledger)) as op:
        op.receiver.evidence_reader = forbidden

        def deliver(intent):
            rid = request_id(intent)
            need(op.launch(intent)["disposition"] == "first-claim", "PRODUCT_CLAIM_REQUIRED")
            replay = op.receiver.receive(reference(intent), intent, op)
            need(replay["disposition"] == "readback-only", "DUPLICATE_PRODUCT_DISPATCH")
            need(op.receiver.collect(rid, op)["phase"] == "accepted", "PRODUCT_UNCONFIRMED")
            status = op.receiver.status(rid)
            observation = status["latestObservation"]
            actual = observation["activation"]
            evaluation = observation["evaluation"]["state"]
            http = op.http_readback(intent)
            need(http["matched"] and status["selectionState"] == "current"
                 and actual["generation"] == len(receipts) + 1
                 and actual == op.checkpoint()["activation"], "PRODUCT_ACTIVATION_UNPROVEN")
            need(evaluation == "not_configured" and status["costReservation"] is None
                 and status["releaseEligible"] is False, "PRODUCT_POLICY_CHANGED")
            receipts.append(dict(executorSha256=slot, requestId=rid, operation=status["operation"],
                                 generation=actual["generation"], version=actual["version"],
                                 artifactSha256=actual["artifact"]["digest"]["value"],
                                 configSha256=actual["configSha256"], instanceSha256=actual["instanceSha256"],
                                 http=http, evaluation=evaluation))
            return intent

        first = deliver(op.candidate(101, op.checkpoint()))
        second = deliver(op.candidate(102, op.checkpoint()))
        configured = deliver(op.candidate(103, op.checkpoint(), old=second, configure=True))
        deliver(op.candidate(104, op.checkpoint(), old=configured, restart=True))
        back = op.candidate(105, op.checkpoint(), old=first)
        back["operation"] = "rollback"
        op.review_rollback(back)
        deliver(back)

        b, c, config, restart, restored = receipts
        need(b["http"] != c["http"] == config["http"] == restart["http"]
             and c["configSha256"] != config["configSha256"] == restart["configSha256"]
             and all(restored[k] == b[k] for k in ("artifactSha256", "version", "configSha256", "http"))
             and len({r["instanceSha256"] for r in receipts}) == 5
             and op.starts == 6 and op.installs == 3, "PRODUCT_RECOVERY_UNPROVEN")

    loaded = "protocol.acceptance_evidence" in sys.modules
    need(op.child is None and not loaded and not calls, "PRODUCT_SHUTDOWN_OR_EVAL_UNCONFIRMED")
    return dict(target=op.target, receipts=receipts, starts=op.starts, installedSlots=op.installs,
                evaluationModuleLoaded=loaded, liveProcessesAtExit=0)
