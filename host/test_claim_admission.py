"""C: native SQLite transaction competition, cold readback and synthetic proof.

No remote accounts, paid calls, host load or billing API. The authority test
key is ephemeral; actual billing and capacity projections are fictional.
"""
import base64
import concurrent.futures
import copy
import hashlib
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from demo.receiver import DEFAULT_POLICY
from host.delivery import request_id
from demo.local_delivery import KEYPAIR, SIGN_WITH, VERIFY, node, synthetic_admission
from protocol import claim_admission as c
from protocol.deploy_protocol import Block, Ledger, canonical, digest, manifest

ROOT=Path(__file__).resolve().parents[1]


def package(label):
    return dict(repositoryId="fixture:repo",revision=hashlib.sha1(label.encode()).hexdigest(),
                digest=dict(algorithm="sha256",value=digest(label)))


class ClaimTests(unittest.TestCase):
    def setUp(self):
        owned=tempfile.TemporaryDirectory(dir=ROOT); self.addCleanup(owned.cleanup)
        self.path=Path(owned.name).resolve()/"ledger.sqlite3"
        self.db=Ledger(self.path); self.addCleanup(lambda:self.db.close())
        self.key=node(KEYPAIR,{})
        self.key_sha=hashlib.sha256(self.key["publicKey"].encode()).hexdigest()
        self.approvals={}
        self.policy=dict(DEFAULT_POLICY,schema="delivery-policy@2",optionalChecks=[],
                         evaluation=dict(mode="off",location="none",providerRef=None,planSha256=None,expectedTotal=None))

    def target(self,label,resource=None,kind="application",env="example"):
        t=dict(schema="deploy-target@2",target=label,environment=env,repositoryId="fixture:repo",
               authorityRef="fixture-control",authorityKeySha256=self.key_sha,adapterRef="fixture-adapter",
               capacityRef="fixture-capacity",costScopeRef="fixture-billing",kind=kind,
               resourceRefs=[resource or label],providerRefs=[],operations=["deploy","rollback","configure","restart"],
               acceptanceChecks=["health"],rollback=True)
        old=self.intent(t,"baseline-"+label,package("baseline-"+label),None)
        self.sign(old)
        self.db.enroll_fixture(t,old["artifact"],verified_baseline=True,baseline=old,
                              activation=self.activation(t,old,0),baseline_authorization=self.auth(t,old,request_id(old)))
        return t

    def intent(self,t,origin,asset,checkpoint,now=150):
        return dict(target=t["target"],manifestDigest=manifest(t),operation="deploy",
                    origin=dict(issuer="fixture-owner",repositoryId="fixture:control",eventId=origin),
                    artifact=asset,generation=checkpoint["generation"] if checkpoint else 0,
                    issuedAt=now-10,expiresAt=now+90,
                    plan=dict(schema="delivery-plan@2",kind=t["kind"],version="fixture-"+asset["revision"][:12],
                              tree=asset["revision"],reviewSha256=digest(asset),transportSha256=digest(["transport",asset]),
                              releaseProofSha256=digest(["reviewed-release",asset]),configSha256=digest("config"),
                              migrationSha256=digest("migration"),rollbackSha256=digest("rollback"),
                              expectedActivationSha256=digest(checkpoint["activation"]) if checkpoint else None,
                              policy=copy.deepcopy(self.policy)))

    def wanted(self,t,label,asset=None,now=150):
        i=self.intent(t,label,asset or package("future"),self.db.checkpoint(t),now)
        self.sign(i); return i

    def activation(self,t,i,generation):
        p=i["plan"]
        return dict(schema="deploy-activation@1",target=t["target"],manifestDigest=manifest(t),
                    environment=t["environment"],kind=t["kind"],generation=generation,artifact=i["artifact"],
                    version=p["version"],tree=p["tree"],configSha256=p["configSha256"],
                    migrationSha256=p["migrationSha256"],instanceSha256=digest([t["target"],generation,secrets.token_hex(8)]))

    def sign(self,i):
        self.approvals[request_id(i)]=node(SIGN_WITH,{"message":canonical(i),"privateKey":self.key["privateKey"]})

    def auth(self,t,i,rid):
        signature=self.approvals.get(rid)
        if not signature or not node(VERIFY,{"message":canonical(i),"signature":signature,"publicKey":self.key["publicKey"]}):
            return False
        return dict(schema="deploy-authorization@1",authorityRef=t["authorityRef"],keySha256=self.key_sha,
                    intentSha256=digest(i),statementSha256=digest(i),
                    signatureSha256=hashlib.sha256(base64.b64decode(signature)).hexdigest(),
                    signatureVerified=True,namespace="synthetic-fixture")

    def cost(self,t,i,*,now=150,period="period-one",start=100,end=200,worst=10,cap=10,
             settled=0,release_settled=0,account_ids=(),release_ids=(),revision=1):
        release=c.release_key(i)
        policy=dict(scope=t["costScopeRef"],period=period,periodStart=start,periodEnd=end,currency="unit",
                    revision=revision,release=release,accountCap=cap,releaseCap=cap,
                    bucketCaps={t["environment"]:cap},billingMaxAge=20)
        billing=dict(scope=t["costScopeRef"],period=period,release=release,policyRevision=revision,
                     at=now,trusted=True,reconciled=True,unknownUnbounded=False,providerHeadroom=cap,
                     accountSettledGross=settled,releaseSettledGross={t["environment"]:release_settled},
                     accountBillingIds=list(account_ids),releaseBillingIds=list(release_ids),evidenceSha256=digest("bill snapshot"))
        return dict(kind="paid",proofSha256=digest("authorized worst cost"),worstMicros=worst,policy=policy,billing=billing)

    def claim(self,t,i,*,engine=None,now=150,cost=None,reader=None):
        db=engine or self.db
        if reader is None:
            reader=lambda a,b,q:synthetic_admission(a,b,q,now=now,cost=cost)
        return db.claim(t,i,now=now,authority_check=self.auth,predecessor_observation=db.checkpoint(t)["activation"],
                        admission_reader=reader)

    def observe(self,t,i,phase,actual=None):
        outcomes=dict(installed="install-observed",switched="active-observed",accepted="checks-passed",
                      **{"observe-only":"unconfirmed","blocked":"confirmed-no-continuation"})
        row=dict(receiptId=request_id(i)+"."+phase,requestId=request_id(i),manifestDigest=manifest(t),artifact=i["artifact"],
                 phase=phase,outcome=outcomes[phase],checks={"health":"pass"} if phase=="accepted" else {},
                 activation=actual,evaluation=dict(state="not_configured",evidenceSha256=None,observedAt=None,releaseEligible=False)
                 if phase=="accepted" else None)
        return self.db.observe(t,row,receipt_check=lambda a,b,old:a==t and b==row and old==i)

    def finish(self,t,i):
        actual=self.activation(t,i,i["generation"]+1)
        self.observe(t,i,"installed")
        self.observe(t,i,"switched",actual)
        self.observe(t,i,"accepted",actual)

    def reopen(self):
        self.db.close(); self.db=Ledger(self.path)

    def test_last_budget_two_real_connections_only_one_atomic_claim(self):
        a,b=self.target("one"),self.target("two")
        i,j=self.wanted(a,"first"),self.wanted(b,"second")
        gate=threading.Barrier(2)
        def go(t,r):
            db=Ledger(self.path)
            try:
                gate.wait(timeout=5)
                return self.claim(t,r,engine=db,cost=self.cost(t,r))["disposition"]
            except Block as e:
                return str(e)
            finally:
                db.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f,g=ex.submit(go,a,i),ex.submit(go,b,j)
            self.assertEqual(sorted((f.result(),g.result())),["BUDGET_EXHAUSTED","first-claim"])
        for table in ("requests","effect_claims","resource_claims","cost_reservations","phase_outbox"):
            self.assertEqual(self.db.db.execute("SELECT count(*) FROM "+table).fetchone()[0],1)

    def test_unknown_conflict_across_kinds_and_effect_identity(self):
        a=self.target("app",resource="shared-host")
        b=self.target("executor",resource="shared-host",kind="executor")
        i,j=self.wanted(a,"first"),self.wanted(b,"second")
        self.claim(a,i,cost=self.cost(a,i))
        self.observe(a,i,"observe-only")
        self.reopen()
        same=copy.deepcopy(i)
        same["origin"]["eventId"]="third"
        same["issuedAt"]=145; same["expiresAt"]=222
        same["plan"]["policy"]["budgetMicros"]+=1
        self.assertEqual(c.effect_key(a,i),c.effect_key(a,same))
        with self.assertRaisesRegex(Block,"CONFLICT_RESOURCE_UNRESOLVED"):
            self.claim(b,j)
        reader=Mock(side_effect=AssertionError("no re-admission"))
        self.assertEqual(self.claim(a,i,reader=reader)["disposition"],"readback-only")
        reader.assert_not_called()
        with self.assertRaisesRegex(Block,"UNRESOLVED_EFFECT_RESERVATION"):
            self.db.settle_reservation(a,request_id(i),{},receipt_check=lambda *_: True)
        self.assertEqual(self.db.reservation(a,request_id(i))["reservedMicros"],10)
        self.observe(a,i,"blocked")  # authenticated terminal, no continuation
        self.sign(same)
        with self.assertRaisesRegex(Block,"EFFECT_ALREADY_CLAIMED"):
            self.claim(a,same)
        self.assertIsNone(self.db.lookup(request_id(j)))

    def test_unknown_cross_period_and_cap_decrease(self):
        a,b=self.target("one"),self.target("two")
        i,j=self.wanted(a,"first"),self.wanted(b,"second",now=250)
        self.claim(a,i,cost=self.cost(a,i))
        self.observe(a,i,"observe-only"); self.reopen()
        # New disjoint period cannot discard possible prior charge.
        next_cost=self.cost(b,j,now=250,period="period-two",start=200,end=400,cap=10)
        with self.assertRaisesRegex(Block,"BUDGET_EXHAUSTED"):
            self.claim(b,j,now=250,cost=next_cost)
        self.assertEqual(self.db.reservation(a,request_id(i))["reservedMicros"],10)
        self.assertIsNone(self.db.lookup(request_id(j)))
        # Fake overlapping label is not a new budget.
        overlap=copy.deepcopy(next_cost); overlap["policy"]["periodStart"]=150
        with self.assertRaisesRegex(Block,"BUDGET_PERIOD_OVERLAP"):
            self.claim(b,j,now=250,cost=overlap)

    def test_final_actual_cost_once_and_reconciled_snapshot(self):
        a,b=self.target("one"),self.target("two")
        i,j=self.wanted(a,"first"),self.wanted(b,"second")
        self.claim(a,i,cost=self.cost(a,i)); self.finish(a,i)
        rid=request_id(i)
        self.assertEqual(self.db.reservation(a,rid)["reservedMicros"],10)
        receipt=dict(schema="delivery-cost-settlement@1",requestId=rid,scope=a["costScopeRef"],billingId="bill-one",
                     billingPeriod="period-one",billedMicros=4,evidenceSha256=digest("actual final bill"),
                     namespace="synthetic-fixture",final=True,currency="unit")
        with self.assertRaisesRegex(Block,"BILLING_SETTLEMENT_UNPROVEN"):
            self.db.settle_reservation(a,rid,receipt,receipt_check=lambda *_:False)
        settled=self.db.settle_reservation(a,rid,receipt,receipt_check=lambda *_:True)
        self.assertEqual((settled["reservedMicros"],settled["billedMicros"]),(0,4))
        self.reopen()
        self.assertEqual(self.db.settle_reservation(a,rid,receipt,receipt_check=lambda *_:True),settled)
        with self.assertRaisesRegex(Block,"BILLING_SETTLEMENT_CHANGED"):
            self.db.settle_reservation(a,rid,dict(receipt,billedMicros=3),receipt_check=lambda *_:True)
        invalid=self.cost(b,j,worst=6,settled=4,release_settled=4)
        with self.assertRaisesRegex(Block,"BILLING_RECONCILIATION_REQUIRED"):
            self.claim(b,j,cost=invalid)
        correct=self.cost(b,j,worst=6,settled=4,release_settled=4,account_ids=["bill-one"],release_ids=["bill-one"])
        self.assertEqual(self.claim(b,j,cost=correct)["disposition"],"first-claim")
        self.assertEqual(self.db.reservation(b,request_id(j))["reservedMicros"],6)

    def test_wrong_executor_launch_stays_unknown_with_one_budget_reservation(self):
        from demo.forward import ForwardFixture

        with tempfile.TemporaryDirectory() as folder:
            op = ForwardFixture(Path(folder).resolve())
            try:
                op.target["costScopeRef"] = "fixture-billing"
                op.enroll()
                baseline = op.ledger.checkpoint(op.target)
                intent, adapter = op.candidate(1)
                rid = request_id(intent)
                calls = []

                def admission(target, request, question):
                    calls.append(request_id(request))
                    return synthetic_admission(target, request, question, cost=self.cost(target, request))

                op.receiver.admission_reader = admission
                # Correct signed bytes and active slot, but a different launch request.
                adapter.handoff = lambda _, slot, timeout: op.handoff("0"*64, slot, timeout)
                self.assertEqual(op.receive(intent, adapter)["phase"], "installed")
                self.assertEqual(op.receiver.collect(rid, adapter)["phase"], "observe-only")
                op.reopen()
                self.assertEqual(op.receive(intent, adapter)["disposition"], "readback-only")
                self.assertEqual(op.receiver.collect(rid, adapter)["phase"], "observe-only")
                self.assertEqual(op.ledger.checkpoint(op.target), baseline)
                self.assertEqual(op.ledger.reservation(op.target, rid)["reservedMicros"], 10)
                self.assertEqual((calls, op.starts), ([rid], 2))
                self.assertFalse((op.home / "site").exists())
            finally:
                op.close()

    def test_paid_supervisor_lost_startup_ack_holds_original_reservation(self):
        from contextlib import closing
        from demo.capsule import CapsuleFixture

        with tempfile.TemporaryDirectory() as folder, closing(CapsuleFixture(Path(folder).resolve())) as op:
            op.target["costScopeRef"] = "fixture-billing"
            op.enroll()
            baseline = op.ledger.checkpoint(op.target)
            capsule = op.build(1)
            packet = op.approve(capsule)
            rid = packet["requestId"]
            admission = Mock(side_effect=lambda t, i, q: synthetic_admission(t, i, q, cost=self.cost(t, i)))
            op.receiver.admission_reader = admission
            self.assertEqual(op.selector.submit(packet)["phase"], "installed")
            self.assertEqual(op.selector._loaded.origin, rid)
            self.assertEqual(op.selector.slots.current(), capsule.slot)

            # Losing the live confirmation leaves selected bytes, not proof of a successful startup.
            op.reopen()
            op.receiver.admission_reader = admission
            with patch.object(op.selector, "_load", wraps=op.selector._load) as boot:
                self.assertEqual(op.selector.collect(rid)["phase"], "observe-only")
                with self.assertRaisesRegex(Block, "SUPERVISOR_ON_HOLD"):
                    op.measure()
                changes = op.ledger.db.total_changes
                self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
                self.assertEqual(op.ledger.db.total_changes, changes)
                boot.assert_not_called()
            status = op.receiver.status(rid)
            self.assertEqual(status["phase"], "observe-only")
            self.assertEqual(status["measuredStages"]["execution"]["calls"], 1)
            self.assertEqual(status["costReservation"]["reservedMicros"], 10)
            self.assertEqual(status["costReservation"]["state"], "unsettled")
            self.assertEqual([e["event"]["phase"] for e in status["phaseOutbox"]],
                             ["claimed", "installed", "observe-only"])
            self.assertEqual(op.ledger.checkpoint(op.target), baseline)
            self.assertIsNone(op.selector._loaded)
            admission.assert_called_once()
            self.assertEqual(len(op.fetches), 2)
            self.assertFalse((op.home / "site").exists())

    def test_phase_outbox_lost_ack_and_independent_reconciliation(self):
        a=self.target("one"); i=self.wanted(a,"first")
        self.claim(a,i)
        rid=request_id(i); original=self.db.outbox(a,rid)[0]
        eid=original["eventId"]
        self.assertEqual(self.db.reserve_outbox(a,rid,eid),"first-reservation")
        self.reopen()
        self.assertEqual(self.db.reserve_outbox(a,rid,eid),"readback-only")
        self.assertEqual(self.db.outbox(a,rid)[0]["delivery"],"unknown")
        ack=dict(schema="delivery-outbox-ack@1",eventId=eid,eventSha256=digest(original["event"]),
                 evidenceSha256=digest("original receipt"),namespace="synthetic-fixture")
        for bad in (dict(ack,eventSha256="0"*64),dict(ack,eventId="0"*64)):
            with self.assertRaisesRegex(Block,"OUTBOX_ACK_UNPROVEN"):
                self.db.confirm_outbox(a,rid,eid,bad,receipt_check=lambda *_: True)
        self.assertEqual(self.db.confirm_outbox(a,rid,eid,ack,receipt_check=lambda *_:True),"confirmed")
        self.finish(a,i); self.reopen()
        events=self.db.outbox(a,rid)
        self.assertEqual([x["event"]["phase"] for x in events],["claimed","installed","switched","accepted"])
        self.assertEqual([x["delivery"] for x in events],["confirmed","pending","pending","pending"])
        self.assertEqual(len(self.db.db.execute("SELECT * FROM resource_claims").fetchall()),0)
        self.assertIsNone(self.db.reservation(a,rid))

    def test_unknown_capacity_billing_and_rollback_atomicity(self):
        a=self.target("one"); i=self.wanted(a,"first")
        good=synthetic_admission(a,i,c.admission_binding(a,i,request_id(i)),cost=self.cost(a,i))
        for field,value in (("at",110),("availableInodes",199),("ioBusyPermille",501),("trusted",False)):
            bad=copy.deepcopy(good); bad["capacity"]["sample"][field]=value
            with self.assertRaisesRegex(Block,"CAPACITY_UNCONFIRMED"):
                self.claim(a,i,reader=lambda *_:bad)
        for field in ("trusted","reconciled","unknownUnbounded","providerHeadroom"):
            bad=copy.deepcopy(good); bad["cost"]["billing"][field]=True if field=="unknownUnbounded" else False
            with self.assertRaisesRegex(Block,"BILLING_UNKNOWN"):
                self.claim(a,i,reader=lambda *_:bad)
        with patch("protocol.claim_admission.phase_event",side_effect=RuntimeError("crash before commit")):
            with self.assertRaisesRegex(RuntimeError,"crash before commit"):
                self.claim(a,i,reader=lambda *_:good)
        self.reopen()
        for table in ("requests","effect_claims","resource_claims","cost_reservations","phase_outbox"):
            self.assertEqual(self.db.db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        self.assertEqual(self.claim(a,i,reader=lambda *_:good)["disposition"],"first-claim")

    def test_signed_effect_cap_and_first_claim_time(self):
        a=self.target("one"); i=self.wanted(a,"first")
        i["plan"]["policy"]["budgetMicros"]=9
        self.sign(i)
        with self.assertRaisesRegex(Block,"SIGNED_EFFECT_BUDGET_EXHAUSTED"):
            self.claim(a,i,cost=self.cost(a,i,worst=10))
        self.assertIsNone(self.db.lookup(request_id(i)))
        i["plan"]["policy"]["budgetMicros"]=10;self.sign(i)
        def reader(t,intent,question):
            return synthetic_admission(t,intent,question,cost=self.cost(t,intent))
        with self.assertRaisesRegex(Block,"CAPACITY_UNCONFIRMED"):
            self.db.claim(a,i,now=150,authority_check=self.auth,predecessor_observation=self.db.checkpoint(a)["activation"],
                          admission_reader=reader,admission_clock=lambda: 171)
        self.assertIsNone(self.db.lookup(request_id(i)))
        self.assertEqual(self.claim(a,i,cost=self.cost(a,i))["disposition"],"first-claim")

    def test_contended_claim_rechecks_clock_inside_write_lock(self):
        a=self.target("race-expiry"); i=self.wanted(a,"first")
        ready=threading.Event(); start=threading.Event(); waiting=threading.Event()
        clock={"now":150}

        def claimant():
            db=Ledger(self.path)
            try:
                # Observe the real second connection attempting BEGIN IMMEDIATE,
                # not a mock of the ledger transaction or its lock.
                db.db.set_trace_callback(lambda sql: waiting.set()
                                         if sql == "BEGIN IMMEDIATE" else None)
                ready.set()
                self.assertTrue(start.wait(5))
                return db.claim(a,i,now=150,authority_check=self.auth,
                    predecessor_observation=db.checkpoint(a)["activation"],
                    admission_reader=lambda t,r,q:synthetic_admission(t,r,q,now=150,cost=self.cost(t,r)),
                    admission_clock=lambda:clock["now"])
            finally:
                db.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            future=ex.submit(claimant)
            self.assertTrue(ready.wait(5))
            with self.db.write():
                start.set()
                self.assertTrue(waiting.wait(5))
                clock["now"]=171  # Both independent observations aged beyond 20 seconds.
                self.assertIsNone(self.db.lookup(request_id(i)))
            with self.assertRaisesRegex(Block,"CAPACITY_UNCONFIRMED"):
                future.result(timeout=5)
        self.reopen()
        for table in ("requests","effect_claims","resource_claims","cost_reservations","phase_outbox"):
            self.assertEqual(self.db.db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)

        self.assertEqual(self.claim(a,i,cost=self.cost(a,i))["disposition"],"first-claim")
        reader=Mock(side_effect=AssertionError("no re-admission"))
        replay_clock=Mock(side_effect=AssertionError("no replay admission clock"))
        self.assertEqual(self.db.claim(a,i,now=150,authority_check=self.auth,
            admission_reader=reader,admission_clock=replay_clock)["disposition"],"readback-only")
        reader.assert_not_called(); replay_clock.assert_not_called()

    def test_same_package_readback_does_not_request_cost_or_capacity(self):
        a=self.target("one"); i=self.wanted(a,"first")
        self.claim(a,i); self.finish(a,i)
        same=self.wanted(a,"same",asset=i["artifact"])
        reader=Mock(side_effect=AssertionError("read-only must not reserve"))
        self.assertEqual(self.claim(a,same,reader=reader)["disposition"],"first-claim")
        self.assertIsNone(self.db.admission(a,request_id(same)))
        self.assertIsNone(self.db.reservation(a,request_id(same)))
        reader.assert_not_called()

    def test_dynamic_rounding_no_assumed_rate(self):
        self.assertEqual(c.estimate_job(61,"example-sku",True,{"example-sku":7}),14)
        self.assertEqual(c.estimate_job(None,"example-sku",False,{}),0)
        self.assertIsNone(c.estimate_job(0,"absent",True,{}))
        self.assertIsNone(c.estimate_job(60,"example-sku",True,{"example-sku":True}))


if __name__=="__main__":
    unittest.main()
