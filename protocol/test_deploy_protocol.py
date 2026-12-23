import concurrent.futures
import copy
import hashlib
from pathlib import Path
import tempfile
import sqlite3
import threading
import unittest

from deploy_protocol import Block, Ledger, manifest


def fixture_artifact(mark, repository='forge:0123'):
    return {'repositoryId': repository, 'revision': mark * 40,
            'digest': {'algorithm': 'sha256', 'value': hashlib.sha256(mark.encode()).hexdigest()}}


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        # Local exclusive test directory, never the system temp area.
        owned = tempfile.TemporaryDirectory(prefix='fixture-', dir=Path(__file__).parent)
        self.addCleanup(owned.cleanup)
        self.path = Path(owned.name, 'synthetic.sqlite3')
        self.db = Ledger(self.path)
        self.addCleanup(lambda: self.db.close())
        self.target = {'schema': 'deploy-target@1', 'target': 'sample-blue', 'environment': 'preview',
                       'repositoryId': 'forge:0123', 'authorityRef': 'trusted-registration', 'adapterRef': 'fixture-host',
                       'acceptanceChecks': ['health', 'original-readback'], 'rollback': True}
        self.previous, self.next = fixture_artifact('a'), fixture_artifact('b')
        self.profile = self.db.enroll_fixture(self.target, self.previous, verified_baseline=True)
        self.allowed_intents, self.allowed_receipts = [], []

    def intent(self, change='first', asset=None, operation='deploy', generation=0):
        return dict(target=self.target['target'], manifestDigest=self.profile, operation=operation,
                    origin=dict(issuer='trusted-forge', repositoryId='forge:ops', eventId=change),
                    artifact=asset or self.next, generation=generation, issuedAt=100, expiresAt=200)

    def claim(self, record=None, *, engine=None, now=150):
        request = self.intent() if record is None else record
        return (engine or self.db).claim(self.target, request, now=now,
                    authority_check=lambda policy, candidate, _: policy == self.target and candidate in self.allowed_intents)

    def row(self, request_id, phase, receipt_id=None, asset=None, checks=None):
        values = {'installed':'install-observed','switched':'active-observed','accepted':'checks-passed',
                  'observe-only':'unconfirmed','blocked':'confirmed-no-continuation'}
        return dict(receiptId=receipt_id or phase, requestId=request_id, manifestDigest=self.profile,
                    artifact=asset or self.next, phase=phase, outcome=values[phase], checks=checks or {})

    def observe(self, row):
        return self.db.observe(self.target, row, receipt_check=lambda policy, observed, _: policy == self.target and observed in self.allowed_receipts)

    def settle(self, request_id):
        for phase in ('installed', 'switched', 'accepted'):
            row = self.row(request_id, phase, checks={k:'pass' for k in self.target['acceptanceChecks']} if phase == 'accepted' else {})
            self.allowed_receipts.append(row)
            self.assertEqual(self.observe(row)['phase'], phase)

    def test_source_repository_and_target_manifest_are_bound(self):
        self.allowed_intents.append(self.intent(asset=fixture_artifact('f', 'forge:another')))
        with self.assertRaisesRegex(Block, 'SOURCE_UNAUTHORIZED'):
            self.claim(self.allowed_intents[0])
        wrong = self.intent()
        wrong['manifestDigest'] = '0' * 64
        with self.assertRaisesRegex(Block, 'TARGET_BINDING_CHANGED'):
            self.claim(wrong)
        with self.assertRaisesRegex(Block, 'MANIFEST_INVALID'):
            manifest({**self.target, 'shell': 'irrelevant'})

    def test_approval_not_embedded_in_payload_and_expiry_is_not_replay(self):
        request = self.intent()
        with self.assertRaisesRegex(Block, 'TRUSTED_APPROVAL_REQUIRED'):
            self.claim(request)
        self.allowed_intents.append(request)
        with self.assertRaisesRegex(Block, 'INTENT_EXPIRED'):
            self.claim(request, now=200)
        first = self.claim(request)
        self.assertEqual(first['disposition'], 'first-claim')
        self.assertEqual(self.claim(request, now=300)['disposition'], 'readback-only')
        self.allowed_intents.clear()
        with self.assertRaisesRegex(Block, 'TRUSTED_APPROVAL_REQUIRED'):
            self.claim(request)

    def test_same_original_event_cannot_change_artifact(self):
        a, b = self.intent(), self.intent(asset=fixture_artifact('d'))
        self.allowed_intents.extend([a,b])
        self.claim(a)
        with self.assertRaisesRegex(Block, 'ORIGINAL_INTENT_CHANGED'):
            self.claim(b)

    def test_two_concurrent_sqlite_conns_only_one_first_claim(self):
        request = self.intent()
        self.allowed_intents.append(request)
        barrier = threading.Barrier(2)
        def attempt():
            one = Ledger(self.path)
            try:
                barrier.wait(timeout=1)
                return self.claim(request, engine=one)['disposition']
            finally:
                one.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as threads:
            futures = [threads.submit(attempt) for _ in range(2)]
            self.assertCountEqual([f.result(timeout=3) for f in futures], ['first-claim','readback-only'])

    def test_unknown_retains_single_target_claim_across_cold_reopen(self):
        plan, later = self.intent(), self.intent('another-event')
        self.allowed_intents.extend([plan,later])
        original = self.claim(plan)['requestId']
        proof = self.row(original, 'observe-only')
        self.allowed_receipts.append(proof)
        self.observe(proof)
        self.db.close()
        self.db = Ledger(self.path)
        self.assertEqual(self.claim(plan), dict(requestId=original, phase='observe-only', outcome='unconfirmed', disposition='readback-only'))
        with self.assertRaisesRegex(Block, 'ACTIVE_REQUEST_REQUIRES_READBACK'):
            self.claim(later)
        self.settle(original)
        self.assertEqual(self.db.lookup(original)['phase'], 'accepted')

    def test_install_and_switch_do_not_prove_async_acceptance(self):
        request = self.intent()
        self.allowed_intents.append(request)
        original = self.claim(request)['requestId']
        fake = self.row(original, 'installed')
        with self.assertRaisesRegex(Block, 'TRUSTED_OBSERVATION_REQUIRED'):
            self.observe(fake)
        for phase in ('installed','switched'):
            evidence = self.row(original, phase)
            self.allowed_receipts.append(evidence)
            self.observe(evidence)
            self.assertEqual(self.db.lookup(original)['phase'], phase)
        incomplete = self.row(original, 'accepted', checks={'health':'pass'})
        self.allowed_receipts.append(incomplete)
        with self.assertRaisesRegex(Block, 'ACCEPTANCE_UNPROVEN'):
            self.observe(incomplete)
        passing = self.row(original, 'accepted', checks={k:'pass' for k in self.target['acceptanceChecks']})
        self.allowed_receipts.append(passing)
        self.assertEqual(self.observe(passing)['phase'],'accepted')
        self.assertEqual(self.observe(passing)['phase'],'accepted')

    def test_other_digest_or_conflicting_receipt_cannot_advance(self):
        request = self.intent()
        self.allowed_intents.append(request)
        original = self.claim(request)['requestId']
        other = self.row(original, 'installed', asset=fixture_artifact('f'))
        self.allowed_receipts.append(other)
        with self.assertRaisesRegex(Block, 'RECEIPT_IDENTITY_CHANGED'):
            self.observe(other)
        known = self.row(original, 'installed', 'same-id')
        changed = self.row(original, 'observe-only', 'same-id')
        self.allowed_receipts.extend([known,changed])
        self.observe(known)
        with self.assertRaisesRegex(Block, 'CONFLICTING_RECEIPT'):
            self.observe(changed)

    def test_failed_active_candidate_cannot_become_an_eligible_rollback_point(self):
        forward = self.intent()
        self.allowed_intents.append(forward)
        original = self.claim(forward)['requestId']
        for phase in ('installed', 'switched', 'blocked'):
            row = self.row(original, phase)
            self.allowed_receipts.append(row)
            self.observe(row)
        later = self.intent('forward-after-failed-acceptance', fixture_artifact('c'), generation=1)
        self.allowed_intents.append(later)
        with self.assertRaisesRegex(Block, 'ACTIVE_ACCEPTANCE_UNPROVEN'):
            self.claim(later)
        rollback = self.intent('authorized-return', self.previous, 'rollback', generation=1)
        self.allowed_intents.append(rollback)
        recovered = self.claim(rollback)['requestId']
        for phase in ('installed', 'switched', 'accepted'):
            row = self.row(recovered, phase, receipt_id='recovery-' + phase, asset=self.previous,
                           checks={k:'pass' for k in self.target['acceptanceChecks']} if phase == 'accepted' else {})
            self.allowed_receipts.append(row)
            self.observe(row)
        wrong_return = self.intent('wrong-return-to-failed-candidate', self.next, 'rollback', generation=2)
        self.allowed_intents.append(wrong_return)
        with self.assertRaisesRegex(Block, 'PREVIOUS_RELEASE_UNVERIFIED'):
            self.claim(wrong_return)

    def test_unknown_claim_needs_exact_installed_receipt_before_activation(self):
        request = self.intent()
        self.allowed_intents.append(request)
        original = self.claim(request)['requestId']
        pending, switched, installed = [self.row(original, phase) for phase in ('observe-only','switched','installed')]
        self.allowed_receipts.extend([pending, switched, installed])
        self.observe(pending)
        with self.assertRaisesRegex(Block, 'EXACT_INSTALLATION_OBSERVATION_REQUIRED'):
            self.observe(switched)
        self.assertEqual(self.db.lookup(original)['phase'], 'observe-only')
        self.observe(installed)
        self.assertEqual(self.observe(switched)['phase'], 'switched')

    def test_legacy_ledger_or_unverified_initial_baseline_do_not_infer_acceptance(self):
        old_path = self.path.parent / 'legacy.sqlite3'
        with sqlite3.connect(old_path) as old:
            old.execute('CREATE TABLE targets (value TEXT)')
        with self.assertRaisesRegex(Block, 'FRESH_OR_VERSIONED_FIXTURE_LEDGER_REQUIRED'):
            Ledger(old_path)
        with sqlite3.connect(old_path) as old:
            self.assertEqual(old.execute('PRAGMA user_version').fetchone()[0], 0)
        with self.assertRaisesRegex(Block, 'BASELINE_ACCEPTANCE_REQUIRED'):
            self.db.enroll_fixture({**self.target, 'target':'unverified-fixture'}, self.previous)

    def test_rollback_is_separate_and_exact_previous_observed_forward_only(self):
        request = self.intent()
        self.allowed_intents.append(request)
        original = self.claim(request)['requestId']
        self.settle(original)
        stale = self.intent('rollback-stale', self.previous, 'rollback', generation=0)
        arbitrary = self.intent('rollback-other', fixture_artifact('c'), 'rollback', generation=1)
        already = self.intent('same-package', self.next, generation=1)
        wrong_alias = self.intent('same-bytes-new-revision', {**self.next, 'revision': 'd' * 40}, generation=1)
        correct = self.intent('rollback-exact', self.previous, 'rollback', generation=1)
        self.allowed_intents.extend([stale,arbitrary,already,wrong_alias,correct])
        for case,code in [(stale,'TARGET_BINDING_CHANGED'),(arbitrary,'PREVIOUS_RELEASE_UNVERIFIED'),(already,'ALREADY_CURRENT_NO_DISPATCH'),(wrong_alias,'SAME_BYTES_DIFFERENT_REVISION')]:
            with self.assertRaisesRegex(Block, code):
                self.claim(case)
        rolled = self.claim(correct)['requestId']
        for phase in ('installed','switched','accepted'):
            row = self.row(rolled, phase, receipt_id='rollback-' + phase, asset=self.previous,
                           checks={k:'pass' for k in self.target['acceptanceChecks']} if phase == 'accepted' else {})
            self.allowed_receipts.append(row)
            self.observe(row)
        re_roll = self.intent('reverse-rollback', self.next, 'rollback', generation=2)
        self.allowed_intents.append(re_roll)
        with self.assertRaisesRegex(Block, 'PREVIOUS_RELEASE_UNVERIFIED'):
            self.claim(re_roll)


if __name__ == '__main__':
    unittest.main()
