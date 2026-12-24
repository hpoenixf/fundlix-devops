"""Synthetic independent readback regression; no host effects or new ledger."""
import copy
from datetime import datetime, timezone
import hashlib
import unittest

from protocol.deploy_protocol import Block, manifest, digest
from protocol.readback_progress import delivery_progress
from test_native_stage_receipt import record, BINDING
from native_stage_receipt import bound_projection, ReceiptError


def fixture_artifact(mark, repository='forge:0123'):
    return {'repositoryId': repository, 'revision': mark * 40,
            'digest': {'algorithm': 'sha256', 'value': hashlib.sha256(mark.encode()).hexdigest()}}


class ReadbackProgressTests(unittest.TestCase):
    """Independent observations from synthetic adapters, never dispatch a request."""

    def setUp(self):
        self.names = ('runtime', 'capabilities', 'evaluation', 'publication')
        self.target = {'schema': 'deploy-target@1', 'target': 'sample-blue', 'environment': 'preview',
                       'repositoryId': 'forge:0123', 'authorityRef': 'trusted-registration', 'adapterRef': 'fixture-host',
                       'acceptanceChecks': ['health', 'original-readback'], 'rollback': True}
        self.asset = fixture_artifact('b')
        self.plan = [
            dict(name=name, requestId=digest(['fixture-original', name]),
                 manifestDigest=manifest(self.target), artifact=self.asset,
                 maximumAgeSeconds=60 if name in ('runtime','capabilities') else None)
            for name in self.names
        ]
        self.readbacks = {step['name']: self.observation(step, 100) for step in self.plan}

    def observation(self, step, at, outcome='pass'):
        return dict(requestId=step['requestId'], manifestDigest=step['manifestDigest'],
                    artifact=step['artifact'], observedAt=at, outcome=outcome,
                    receiptSha256=digest(['fixture-readback',step['name'],at,outcome]))

    def project(self, now=150, rows=None, plan=None):
        return delivery_progress(self.plan if plan is None else plan,
                                          self.readbacks if rows is None else rows, now=now)

    def test_missing_or_stale_capability_does_not_erase_original_eval_or_publication(self):
        self.assertTrue(self.project()['allCurrentAndPassing'])
        self.readbacks['runtime'] = self.observation(self.plan[0], 180)
        before = copy.deepcopy(self.readbacks)
        view = self.project(now=200)
        self.assertEqual([r['state'] for r in view['steps']], ['pass','stale','pass','pass'])
        self.assertEqual(view['nextReadback'], {'name':'capabilities','action':'read-original-evidence'})
        self.assertFalse(view['allCurrentAndPassing'])
        self.assertEqual(view['steps'][2]['receiptSha256'], before['evaluation']['receiptSha256'])
        self.assertEqual(view['steps'][3]['observedAt'], before['publication']['observedAt'])
        self.assertEqual(self.readbacks,before)
        self.readbacks['capabilities'] = self.observation(self.plan[1], 199)
        fixed = self.project(now=200)
        self.assertTrue(fixed['allCurrentAndPassing'])
        self.assertIsNone(fixed['nextReadback'])
        self.assertEqual(view['steps'][2:],fixed['steps'][2:])  # No new Eval or publication.
        del self.readbacks['capabilities']
        missing = self.project(now=200)
        self.assertEqual(missing['steps'][1]['state'],'missing')
        self.assertEqual(missing['steps'][2:],fixed['steps'][2:])

    def test_mixed_request_revision_manifest_or_wrong_bytes_only_conflicts_that_readback(self):
        for key,value in [('requestId','c'*64), ('manifestDigest','d'*64),
                          ('artifact',fixture_artifact('e')),
                          ('artifact',{**self.asset,'revision':'e'*40})]:
            with self.subTest(key=key,value=value):
                start=copy.deepcopy(self.readbacks)
                start['runtime'][key]=value
                result=self.project(rows=start)
                self.assertEqual(result['steps'][0]['state'],'conflict')
                self.assertNotIn('receiptSha256',result['steps'][0])
                self.assertEqual([r['state'] for r in result['steps'][1:]],['pass']*3)
                self.assertFalse(result['allCurrentAndPassing'])

    def test_pending_unknown_failed_and_malformed_evidence_are_never_pass(self):
        for outcome,action in [('pending','read-original-evidence'),('unknown','read-original-evidence'),
                               ('fail','inspect-original-failure')]:
            start=copy.deepcopy(self.readbacks)
            start['runtime']=self.observation(self.plan[0],100,outcome)
            result=self.project(rows=start)
            self.assertEqual(result['steps'][0]['state'],outcome)
            self.assertEqual(result['nextReadback'],{'name':'runtime','action':action})
            self.assertFalse(result['allCurrentAndPassing'])
        for changed in ({'observedAt':151},{'observedAt':True},{'receiptSha256':'not-a-digest'},
                        {'outcome':'success'}, {'secret':'never print me'}):
            start=copy.deepcopy(self.readbacks)
            start['runtime'].update(changed)
            result=self.project(rows=start)
            self.assertEqual(result['steps'][0]['state'],'conflict')
            self.assertFalse(result['allCurrentAndPassing'])
            self.assertNotIn('never print me',str(result))

    def test_exact_native_stage_pair_is_observed_even_while_acceptance_pending(self):
        # The already existing native adapter has fixed independent issue/tag/
        # archive/registry registration. The fixture operator links that exact
        # registration to the known source revision and generic target manifest.
        # This sample never turns caller JSON into authority.
        asset = {'repositoryId':self.asset['repositoryId'], 'revision':self.asset['revision'],
                 'digest':{'algorithm':'sha256','value':BINDING['archive_sha256']}}
        stage_id = digest(['fixture-native-stage-issue','forge:example-operations',BINDING['issue']])
        steps = [
            dict(name=name, requestId=stage_id, manifestDigest=manifest(self.target),
                 artifact=asset, maximumAgeSeconds=60)
            for name in ('runtime','stage-acceptance')
        ] + self.plan[2:]
        original = record(False)
        normalized = bound_projection(original, **BINDING)
        observed_at = int(datetime.strptime(normalized['time'],'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp())
        rows = {
            step['name']: dict(requestId=step['requestId'], manifestDigest=step['manifestDigest'],
                artifact=step['artifact'], observedAt=observed_at, receiptSha256=digest(normalized),
                outcome='pass' if step['name']=='runtime' or normalized['stageAccepted'] else 'pending')
            for step in steps[:2]
        }
        rows.update({name:self.readbacks[name] for name in ('evaluation','publication')})
        pending = self.project(plan=steps,rows=rows,now=observed_at)
        self.assertEqual([r['state'] for r in pending['steps']],['pass','pending','pass','pass'])
        self.assertEqual(pending['nextReadback'],{'name':'stage-acceptance','action':'read-original-evidence'})
        self.assertNotIn('private fixture detail',str(pending))
        # Matching deployment identity is not functional acceptance. Refreshing
        # the original native receipt never resubmits either durable result.
        normalized = bound_projection(record(True), **BINDING)
        rows['stage-acceptance'].update(receiptSha256=digest(normalized),outcome='pass')
        complete = self.project(plan=steps,rows=rows,now=observed_at+60)
        self.assertTrue(complete['allCurrentAndPassing'])
        self.assertFalse(complete['authorizesMutation'])
        self.assertEqual(pending['steps'][2:],complete['steps'][2:])
        stale = self.project(plan=steps,rows=rows,now=observed_at+61)
        self.assertEqual([r['state'] for r in stale['steps']],['stale','stale','pass','pass'])
        wrong = record(True)
        wrong['stage']['actual']['worker']['archiveSha256']='e'*64
        with self.assertRaises(ReceiptError):
            bound_projection(wrong, **BINDING)

    def test_invalid_or_ambiguous_plan_rejected_and_no_implicit_pass(self):
        for plan in ([], self.plan+[self.plan[0]], [{**self.plan[0],'maximumAgeSeconds':0}],
                     [{**self.plan[0],'maximumAgeSeconds':True}],
                     [{**self.plan[0],'name':'arbitrary private URL'}],
                     [self.plan[0],{**self.plan[1],'artifact':fixture_artifact('e')}],
                     [self.plan[0],{**self.plan[1],'artifact':fixture_artifact('b','forge:wrong')}]
                     ):
            with self.assertRaisesRegex(Block,'PROGRESS_'):
                self.project(plan=plan)
        with self.assertRaisesRegex(Block,'PROGRESS_'):
            self.project(rows={**self.readbacks,'unexpected':self.readbacks['runtime']})
        with self.assertRaisesRegex(Block,'PROGRESS_'):
            self.project(now=True)
