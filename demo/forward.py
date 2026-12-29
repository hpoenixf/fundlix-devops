"""Disposable, signed v2 receiver upgrades in one local environment."""
import json
import os
import secrets

from demo.local_delivery import SyntheticAuthority, synthetic_admission
from demo.receiver import HERE, ReceiverFixture, archive, bundle, intent_for
from host.delivery import Delivery, assess, reference, request_id
from host.executor import Executor
from protocol.deploy_protocol import canonical, digest, need


class ForwardFixture(ReceiverFixture):
    """Keep the launcher, issuer and database fixed across slot changes."""

    def __init__(self, home):
        self.issuer = SyntheticAuthority("executor")
        target = self.issuer.target
        target.update(operations=["deploy"], rollback=False, acceptanceChecks=["health", "capability"])
        series = secrets.randbelow(10000) + 1
        approved = {}
        for generation in range(3):
            metadata = dict(version=f"{series}.0.{generation}", tree=secrets.token_hex(20),
                            migrationSha256=digest("unchanged ledger"))
            approved[generation] = bundle(secrets.token_hex(20), release=metadata,
                                          repository_id=target["repositoryId"])
        super().__init__(home, registration=target, approved=approved)

    def make_receiver(self):
        return Delivery(self.ledger, self.target, self.issuer.authorize, clock=lambda: 150,
                        activation_reader=self.actual, admission_reader=synthetic_admission)

    def actual(self, question):
        return self.running(dict(question, readActivation=True), 5)

    def handoff(self, rid, slot, timeout, *, baseline=None):
        # The supervisor supplies the enrolled scope and its own process counter.
        # The worker independently measures the selected files, bindings and instance.
        boot = (str(HERE.parent), str(self.home), canonical(self.target), str(self.starts))
        if baseline is not None:
            # Only the initial synthetic worker needs its original enrollment
            # intent. Later workers have an original request in the ledger.
            boot += (canonical(baseline),)
        self.start(rid, slot, timeout, boot=boot, path=os.environ["PATH"])

    def candidate(self, generation, *, lose_ack=False):
        files, spec = self.approved[generation]
        data = archive(files)
        asset = dict(repositoryId=spec["repositoryId"], revision=spec["revision"],
                     digest=dict(algorithm="sha256", value=digest(files)))
        release = json.loads(files["rules.json"])
        del release["handler"]
        release.update(configSha256=spec["bindingsSha256"], releaseProofSha256=digest([spec, asset]))
        prior = self.ledger.checkpoint(self.target) if generation else None
        intent = intent_for(self.target, generation, asset, "executor", spec, data,
                            generation=prior["generation"] if prior else 0, settings=self.issuer.settings)
        intent["origin"]["eventId"] = f'{self.target["target"]}-{generation}'
        intent["plan"].update(release, schema="delivery-plan@2", rollbackSha256=digest("no rollback"),
                              expectedActivationSha256=digest(prior["activation"]) if prior else None)

        def handoff(*args):
            self.handoff(*args)
            if lose_ack:
                raise TimeoutError

        adapter = Executor(self.root, tuple(spec["components"]), idle=lambda: None,
                           compatible=lambda candidate, refs: any(candidate == s for _, s in self.approved.values()),
                           handoff=handoff, running=self.running, archive=data, review=spec, release=release)
        self.issuer.sign(intent)
        return intent, adapter

    def enroll(self):
        intent, adapter = self.candidate(0)
        rid = request_id(intent)
        authority = self.issuer.authorize(self.target, intent, rid)
        need(authority and adapter.verify(intent), "BASELINE_REFUSED")
        slot = intent["artifact"]["digest"]["value"]
        adapter.slots.install(self.approved[0][0], slot)
        adapter.slots._select(slot)
        self.handoff(rid, slot, intent["plan"]["policy"]["timeoutSeconds"], baseline=intent)
        challenge = secrets.token_hex(32)
        actual = self.receiver._actual(intent)
        proof = adapter.inspect(intent, challenge)
        checks = assess(self.target, intent, proof, challenge, activation=digest(actual))
        need(proof["matched"] and not proof["terminal"] and checks == {"health": "pass", "capability": "pass"},
             "BASELINE_ACCEPTANCE_REQUIRED")
        self.ledger.enroll_fixture(self.target, intent["artifact"], verified_baseline=True, baseline=intent,
                                   activation=actual, baseline_authorization=authority)
        return intent

    def upgrade(self, generation, *, lose_ack=False):
        intent, adapter = self.candidate(generation, lose_ack=lose_ack)
        packet = reference(intent)
        first = self.receive(intent, adapter, packet)
        need(first["disposition"] == "first-claim" and first["phase"] == ("observe-only" if lose_ack else "installed"),
             "HANDOFF_UNCONFIRMED")
        self.reopen()
        replay = self.receive(intent, adapter, packet)
        rid = request_id(intent)
        need(replay["disposition"] == "readback-only" and self.starts == generation + 1,
             "HANDOFF_REPEATED")
        need(self.receiver.collect(rid, adapter)["phase"] == "accepted", "UPGRADE_UNCONFIRMED")
        status = self.receiver.status(rid)
        actual = self.ledger.checkpoint(self.target)["activation"]
        evaluation = status["latestObservation"]["evaluation"]["state"]
        need(actual["generation"] == generation and evaluation == "not_configured"
             and status["measuredStages"]["execution"]["calls"] == 1 and status["releaseEligible"] is False,
             "UPGRADE_EVIDENCE_INVALID")
        return dict(requestId=rid, generation=generation, version=actual["version"],
                    artifactSha256=actual["artifact"]["digest"]["value"], instanceSha256=actual["instanceSha256"],
                    firstPhase=first["phase"], replay=replay["disposition"], evaluation=evaluation)
