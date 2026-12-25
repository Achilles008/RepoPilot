import ast
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent import (AdaptiveBudget, Client, Journal, Runtime, digest, link_suite_evidence,
                   rank_candidate_snapshots, repository_baseline)
from release_reliability import (compile_fixture_failure, procedure_criterion,
                                 raw_native_fixture, suite_failed_files)


class RunnerPolicyTests(unittest.TestCase):
    def test_previous_clean_checkout_cannot_replace_a_logged_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, manifest in (
                ('pristine', {'f.py':{'sha256':'old'}}),
                ('modified', {'f.py':{'sha256':'new'}}),
            ):
                folder=root/name
                folder.mkdir()
                (folder/'manifest.json').write_text(json.dumps(manifest))
            def candidate(name, count):
                return {'snapshot':name,'verification_runs':[
                    {'accepted':True,'comparable':True,'suite':'pytest',
                     'passed_test_count':count,'test_count':count,'run_id':1}]}
            results = rank_candidate_snapshots(
                {'old':candidate('pristine',9),'new':candidate('modified',1)},
                {'f.py':{'sha256':'old'}},root,{},'pytest','old',reliable=True)
            self.assertEqual(results['selected'],'new')
            self.assertFalse(results['candidates']['old']['eligible'])

    def test_controller_binds_procedural_evidence_without_covering_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            repo,output=root/'repo',root/'output'
            repo.mkdir()
            output.mkdir()
            (repo/'f.py').write_text('value = 1\n')
            rt=Runtime(repo,output,Journal(output),10**12)
            rt.reliable=True
            rt.baseline={'command':'pytest'}
            rt.baseline_outcomes={'tests/test_one.py::test_original':'passed'}
            result=rt.execute('record_plan',{'plan':json.dumps({
                'steps':['change the value'],
                'requirements':[{'id':'R1','description':'Value is two','acceptance':[
                    'Reading value returns two','Existing interface returns the same type',
                    'Baseline command run once before edits (frozen)']}],
            })})
            self.assertTrue(result['saved'])
            self.assertEqual(len(result['criteria']['R1']),2)
            (repo/'f.py').write_text('value = 2\n')
            current=digest(repo)
            rt.verified=current
            check={'id':2,'regression_checked':True,'exit_code':0,'files_after':current,
                   'test_outcomes':dict(rt.baseline_outcomes),'output_file':'frozen.log'}
            link_suite_evidence(rt,check,current,set())
            record=rt.requirements['R1']['evidence']
            self.assertEqual([x['criterion_id'] for x in record[0]['criteria_evidence']],['R1.A2'])
            self.assertFalse(rt.execute('finish',{'summary':'needs behavior'})['accepted'])

    def test_discover_nested_tests_without_collecting_vendor_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'tests'/'nested').mkdir(parents=True)
            (root/'tests'/'nested'/'test_common.py').touch()
            (root/'benchdeps'/'pytest').mkdir(parents=True)
            (root/'benchdeps'/'test_vendor.py').touch()
            (root/'pytest.ini').write_text('[pytest]\n')
            command = repository_baseline(root,reliable=True)
            self.assertTrue(command.endswith(' tests'),command)
            self.assertIn('PYTEST_DISABLE_PLUGIN_AUTOLOAD=1',command)
            self.assertIn('PYTHONPATH=.:benchdeps',command)

    def test_test_administration_does_not_claim_behavior(self):
        self.assertTrue(procedure_criterion('C1: baseline command run once before edits (frozen)'))
        self.assertTrue(procedure_criterion('C2: same command with phase=verification passes after edits'))
        self.assertFalse(procedure_criterion('Tests pass for malformed arguments'))
        self.assertFalse(procedure_criterion('Existing API retains the same exceptions'))

    def test_native_repair_preserves_generated_escape(self):
        fixture = 'fixture = """\n#include <api.h>\nparse("{\\"x\\": 1}");\n"""\n'
        fixed = raw_native_fixture(fixture)
        self.assertNotEqual(fixed,fixture)
        self.assertIn(r'\"x\"',ast.parse(fixed).body[0].value.value)
        original = {'tests/test_old.py':'old'}
        report = {'output':'/tmp/t/main.c:3:4: error: expected bracket\n'
                           '  File "/workspace/repo/tests/test_new.py", line 2\n'
                           '  File "/workspace/repo/tests/test_old.py", line 3',
                  'files_after':{**original,'tests/test_new.py':'new'}}
        self.assertTrue(compile_fixture_failure(report))
        self.assertEqual(suite_failed_files(report,original),['tests/test_new.py'])

    def test_native_repair_quotes_nested_json_without_changing_fixture(self):
        bad = '#include <api.h>\nint main(void) { parse("{"x":null}"); }\n'
        source = 'fixture = '+repr(bad)+'\n'
        revised = ast.parse(raw_native_fixture(source)).body[0].value.value
        self.assertEqual(revised,bad.replace('{"x":null}',r'{\"x\":null}'))

    def test_v314_transient_transport_keeps_time_and_reduces_retry_size(self):
        client = Client({'model':'scripted','base_url':'http://localhost/v1','workflow_v314':True},Mock())
        message = {'content':'{}'}
        response = BytesIO(json.dumps({'choices':[{'message':message}]}).encode())
        with patch('agent.urllib.request.urlopen',side_effect=[TimeoutError(),response]) as send:
            with patch('agent.time.sleep'):
                self.assertEqual(client.query([{'role':'user','content':'task'}],100,2000,[]),message)
        first,second = send.call_args_list
        self.assertLess(first.kwargs['timeout'],100)
        payload = json.loads(second.args[0].data)
        self.assertLess(payload['max_tokens'],2000)

    def test_decode_time_budget_is_larger_than_mixed_token_throughput_guess(self):
        runtime = Mock(initial_manifest={'src.py':'x'},requirements={},discovered_tests=True,
                       baseline={'command':'pytest'},plan={},edit_count=1,consecutive_failures=0,
                       verified=None,successful_verifications=0)
        ordinary = AdaptiveBudget({},'test task',runtime)
        reliable = AdaptiveBudget({'workflow_v314':True},'test task',runtime)
        trace = {'tokens_per_second':220,'completion_tokens':2048,'seconds':100}
        reliable.observations = ordinary.observations = [trace]
        old=ordinary.allocate(runtime,0,4500,600)
        revised=reliable.allocate(runtime,0,4500,600)
        self.assertGreater(revised['timeout_seconds'],old['timeout_seconds'])
