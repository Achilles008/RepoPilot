import importlib.util
import json
import shlex
from pathlib import Path
import tempfile
import time
import unittest

spec = importlib.util.spec_from_file_location('agent', Path(__file__).resolve().parents[1]/'agent.py')
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo, self.out = root/'repo', root/'out'
        self.repo.mkdir(); self.out.mkdir()
        (self.repo/'x.py').write_text('x = 1\n')
        self.rt = agent.Runtime(self.repo, self.out, agent.Journal(self.out), time.monotonic()+30)

    def test_restore_creation_deletion_and_content(self):
        self.rt.execute('edit', {'path':'x.py', 'old':'1', 'new':'2'})
        self.rt.execute('write_file', {'path':'new.py', 'content':'pass'})
        self.rt.execute('delete_file', {'path':'x.py'})
        self.rt.execute('restore', {'name':'initial'})
        self.assertEqual((self.repo/'x.py').read_text(), 'x = 1\n')
        self.assertFalse((self.repo/'new.py').exists())

    def test_path_and_ambiguous_edit(self):
        with self.assertRaises(ValueError):
            self.rt.execute('write_file', {'path':'../escape', 'content':'oops'})
        with self.assertRaises(ValueError):
            self.rt.execute('edit', {'path':'x.py', 'old':'missing', 'new':''})

    def test_finish_requires_current_verification(self):
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_x.py').write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertEqual(x.x, 3)\n def test_legacy(self): self.assertEqual(1, 1)\n')
        self.rt = agent.Runtime(self.repo, self.out, self.rt.log, time.monotonic()+30)
        plan = json.dumps({'requirements':[{'id':'R1','description':'x is three','acceptance':['x equals 3','legacy check remains green']}], 'steps':['set x']})
        self.rt.execute('record_plan', {'plan':plan})
        self.assertFalse(self.rt.execute('finish', {'summary':'done'})['accepted'])
        self.rt.execute('discover_tests', {})
        baseline = self.rt.execute('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'baseline'})
        self.assertEqual(baseline['test_count'], 2)
        self.assertNotEqual(baseline['exit_code'], 0)  # existing failure is frozen, not erased
        self.rt.execute('edit', {'path':'x.py','old':'1','new':'3'})
        result = self.rt.execute('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'verification'})
        self.assertEqual(result['exit_code'], 0)
        self.assertGreater(result['test_count'], 0)
        self.rt.execute('run_command', {'command':'echo fake test passed', 'phase':'verification'})
        self.assertIsNone(self.rt.verified)
        # Establish fresh actual test evidence after the forged command.
        result = self.rt.execute('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'verification'})
        repeat=self.rt.execute('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'baseline'})
        self.assertFalse(repeat['accepted'])
        passing=[name for name,state in result['test_outcomes'].items() if state=='passed']
        self.assertTrue(passing,result['output'])
        rejected=self.rt.execute('mark_requirement', {'requirement_id':'R1','test_run_id':result['id'],
            'criteria_evidence':[{'criterion_id':'R1.A1','test_names':['invented_test']}], 'note':'assertion'})
        self.assertFalse(rejected['verified'])
        first=self.rt.execute('mark_requirement', {'requirement_id':'R1','test_run_id':result['id'],
            'criteria_evidence':[{'criterion_id':'R1.A1','test_names':[next(n for n in passing if 'test_x' in n)]}],
            'note':'main behavior'})
        self.assertFalse(first['verified'])
        self.assertEqual(first['missing_criteria'],['R1.A2'])
        self.assertEqual(len(self.rt.requirements['R1']['evidence']),0)
        self.assertFalse(self.rt.execute('finish', {'summary':'premature'})['accepted'])
        complete_evidence=[
            {'criterion_id':'R1.A1','test_names':[next(n for n in passing if 'test_x' in n)]},
            {'criterion_id':'R1.A2','test_names':[next(n for n in passing if 'test_legacy' in n)]}]
        second=self.rt.execute('mark_requirement', {'requirement_id':'R1','test_run_id':result['id'],
            'criteria_evidence':complete_evidence,'note':'all acceptance criteria'})
        self.assertTrue(second['verified'])
        duplicate=self.rt.execute('mark_requirement', {'requirement_id':'R1','test_run_id':result['id'],
            'criteria_evidence':complete_evidence,'note':'duplicate evidence'})
        self.assertTrue(duplicate['already_recorded'])
        self.assertEqual(len(self.rt.requirements['R1']['evidence']),1)
        self.rt.execute('edit', {'path':'x.py', 'old':'3', 'new':'4'})
        self.assertFalse(self.rt.execute('finish', {'summary':'done'})['accepted'])

    def test_baseline_cannot_be_created_after_repository_changes(self):
        self.rt.execute('edit', {'path':'x.py','old':'1','new':'2'})
        result=self.rt.execute('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'baseline'})
        self.assertFalse(result['accepted'])

    def test_repeated_initial_baseline_is_idempotent(self):
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_x.py').write_text('import unittest\nclass T(unittest.TestCase):\n def test_x(self): self.assertTrue(True)\n')
        self.rt=agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        first=self.rt.execute('run_command',{'command':'python3 -m unittest discover -s tests -v','phase':'baseline'})
        count=len(self.rt.tests)
        repeated=self.rt.execute('run_command',{'command':'python3 -m unittest discover -s tests -v','phase':'baseline'})
        self.assertTrue(repeated['already_recorded'])
        self.assertEqual(len(self.rt.tests),count)
        self.assertEqual(repeated['report_id'],first['id'])

    def test_pipeline_preserves_test_runner_failure_exit_code(self):
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_fail.py').write_text('import unittest\nclass T(unittest.TestCase):\n def test_fail(self): self.fail("expected")\n')
        self.rt = agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        self.rt.execute('discover_tests', {})
        command='python3 -m unittest discover -s tests -v 2>&1 | tail -8'
        baseline=self.rt.execute('run_command', {'command':command,'phase':'baseline'})
        self.assertEqual(baseline['test_count'],1)
        failed=self.rt.execute('run_command', {'command':command,'phase':'verification'})
        self.assertNotEqual(failed['exit_code'],0)
        self.assertIsNone(self.rt.verified)
        self.assertEqual(self.rt.candidates,{})

    def test_failed_patch_trial_is_snapshotted_and_points_to_verified_restore(self):
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_x.py').write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertEqual(x.x, 2)\n')
        self.rt=agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+60)
        self.rt.execute('discover_tests',{})
        command='python3 -m unittest discover -s tests -v'
        self.rt.execute('run_command',{'command':command,'phase':'baseline'})
        (self.repo/'x.py').write_text('x = 2\n')
        passed=self.rt.execute('run_command',{'command':command,'phase':'verification'})
        self.assertTrue(passed['patch_trial']['accepted'])
        good_snapshot=passed['patch_trial']['snapshot']
        (self.repo/'x.py').write_text('x = 3\n')
        failed=self.rt.execute('run_command',{'command':command,'phase':'verification'})
        self.assertFalse(failed['patch_trial']['accepted'])
        self.assertEqual(failed['suggested_restore'],good_snapshot)
        self.assertTrue((self.out/'snapshots'/failed['patch_trial']['snapshot']/'manifest.json').is_file())
        trials=json.loads((self.out/'patch_trial_history.json').read_text())
        self.assertEqual([trial['accepted'] for trial in trials],[True,False])
        self.rt.execute('restore',{'name':failed['suggested_restore']})
        self.assertEqual((self.repo/'x.py').read_text(),'x = 2\n')

    def test_candidate_ranking_excludes_incomparable_runs_and_prefers_evidence(self):
        command='python3 -m pytest -q'
        initial=json.loads((self.out/'snapshots'/'initial'/'manifest.json').read_text())
        (self.repo/'x.py').write_text('x = 2\n')
        self.rt.checkpoint({'name':'candidate-small'})
        first=agent.digest(self.repo); first_fp=agent.state_fingerprint(first)
        (self.repo/'x.py').write_text('x = 3\n')
        (self.repo/'feature.py').write_text('feature = True\n')
        self.rt.checkpoint({'name':'candidate-evidenced'})
        second=agent.digest(self.repo); second_fp=agent.state_fingerprint(second)
        candidates={
            first_fp:{'snapshot':'candidate-small','tests':1,'verification_runs':[
                {'accepted':True,'comparable':True,'suite':command,'passed_test_count':1,'test_count':1}]},
            second_fp:{'snapshot':'candidate-evidenced','tests':3,'verification_runs':[
                {'accepted':True,'comparable':True,'suite':command,'passed_test_count':3,'test_count':3}]},
            'incomparable':{'snapshot':'candidate-evidenced','tests':99,'verification_runs':[
                {'accepted':True,'comparable':True,'suite':'other suite','passed_test_count':99,'test_count':99}]}}
        requirements={'R1':{'criteria':[{'id':'R1.A1'},{'id':'R1.A2'}],
            'evidence':[{'source_hash':second,'criteria_evidence':[{'criterion_id':'R1.A1'}]}]}}
        selection=agent.rank_candidate_snapshots(candidates,initial,self.out/'snapshots',requirements,command,first_fp)
        self.assertEqual(selection['selected'],second_fp)
        self.assertFalse(selection['candidates']['incomparable']['eligible'])
        self.assertNotIn('R1',selection['candidates'][second_fp]['requirements_covered'])
        requirements['R1']['evidence'][0]['criteria_evidence'].append({'criterion_id':'R1.A2'})
        selection=agent.rank_candidate_snapshots(candidates,initial,self.out/'snapshots',requirements,command,first_fp)
        self.assertIn('R1',selection['candidates'][second_fp]['requirements_covered'])

    def test_removed_baseline_test_blocks_verification(self):
        (self.repo/'tests').mkdir()
        testfile=self.repo/'tests'/'test_x.py'
        testfile.write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertEqual(x.x, 1)\n')
        self.rt = agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        self.rt.execute('discover_tests', {})
        command='python3 -m unittest discover -s tests -v'
        baseline=self.rt.execute('run_command', {'command':command,'phase':'baseline'})
        self.assertEqual(baseline['test_count'],1)
        testfile.unlink()
        missing=self.rt.execute('run_command', {'command':command,'phase':'verification'})
        self.assertTrue(missing['missing_baseline_tests'])
        self.assertIsNone(self.rt.verified)

    def test_modified_baseline_test_blocks_verification(self):
        (self.repo/'tests').mkdir()
        testfile=self.repo/'tests'/'test_x.py'
        testfile.write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertEqual(x.x, 1)\n')
        self.rt = agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        self.rt.execute('discover_tests', {})
        command='python3 -m unittest discover -s tests -v'
        self.rt.execute('run_command', {'command':command,'phase':'baseline'})
        testfile.write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertTrue(True)\n')
        result=self.rt.execute('run_command', {'command':command,'phase':'verification'})
        self.assertIn('tests/test_x.py',result['changed_baseline_test_files'])
        self.assertIsNone(self.rt.verified)

    def test_timeout(self):
        r = self.rt.execute('run_command', {'command':'sleep 5', 'phase':'verification', 'timeout':1})
        self.assertTrue(r['timeout'])
        self.assertFalse(self.rt.finished)

    def test_sandbox_hides_host_and_repository_credentials(self):
        secret=self.repo/'.env'
        secret.write_text('API_KEY=do-not-leak')
        # Listing and supported file operations omit secret paths.
        self.assertNotIn('.env', self.rt.execute('list_files', {}))
        with self.assertRaises(ValueError):
            self.rt.execute('read_file', {'path':'.env'})
        host_only = self.repo.parent / 'host-only-secret'
        host_only.write_text('fixture outside the sandbox')
        command = f'test ! -e {shlex.quote(str(host_only))} && test ! -s .env && echo isolated'
        result = self.rt.execute('run_command', {'command': command, 'phase': 'exploration'})
        self.assertEqual(result['exit_code'],0,result['output'])
        self.assertIn('isolated',result['output'])

    def test_false_baseline_and_requirement_evidence_are_rejected(self):
        self.rt.execute('discover_tests', {})
        self.rt.execute('record_plan', {'plan':json.dumps({'requirements':[{'id':'R1','description':'x','acceptance':['x is correct']}], 'steps':['check x']})})
        self.rt.execute('run_command', {'command':'echo baseline passed','phase':'baseline'})
        self.rt.execute('run_command', {'command':'echo 1 passed','phase':'verification'})
        self.assertEqual(self.rt.tests, [])
        rejected=self.rt.execute('finish', {'summary':'done'})
        self.assertFalse(rejected['accepted'])

    def test_plan_requires_atomic_acceptance_criteria(self):
        result=self.rt.execute('record_plan', {'plan':json.dumps({'requirements':[{'id':'R1','description':'x'}], 'steps':['do it']})})
        self.assertFalse(result['saved'])
        result=self.rt.execute('record_plan', {'plan':json.dumps({'requirements':[{'id':'R1','description':'x','acceptance':['x=1']},{'id':'R1','description':'duplicate','acceptance':['x=2']}], 'steps':['do it']})})
        self.assertFalse(result['saved'])

    def test_revised_plan_cannot_drop_or_weaken_requirements(self):
        original={'requirements':[{'id':'R1','description':'support empty input','acceptance':['empty returns None']}], 'steps':['implement']}
        self.assertTrue(self.rt.execute('record_plan',{'plan':json.dumps(original)})['saved'])
        dropped={'requirements':[{'id':'R2','description':'other','acceptance':['other']}], 'steps':['new plan']}
        weakened={'requirements':[{'id':'R1','description':'support empty input','acceptance':['returns a value']}], 'steps':['new plan']}
        self.assertFalse(self.rt.execute('record_plan',{'plan':json.dumps(dropped)})['saved'])
        self.assertFalse(self.rt.execute('record_plan',{'plan':json.dumps(weakened)})['saved'])
        reordered={'requirements':[{'id':'R1','description':'support empty input',
                                    'acceptance':['new criterion','empty returns None']}], 'steps':['new plan']}
        self.assertFalse(self.rt.execute('record_plan',{'plan':json.dumps(reordered)})['saved'])

    def test_adaptive_budget_scales_with_complexity_and_repair_state(self):
        simple=agent.AdaptiveBudget({'max_output_tokens':4000,'max_total_tokens':50000},'fix one small typo',self.rt)
        first=simple.allocate(self.rt,0,100,500)
        (self.repo/'large.cpp').write_text('int function() { return 1; }\n')
        (self.repo/'other.rs').write_text('pub fn other() {}\n')
        complex_runtime=agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        complex_task='Implement a new configurable subsystem across modules.\n'+'\n'.join(f'{i}. requirement' for i in range(12))
        complex_budget=agent.AdaptiveBudget({'max_output_tokens':4000,'max_total_tokens':50000},complex_task,complex_runtime)
        larger=complex_budget.allocate(complex_runtime,0,100,500)
        self.assertGreater(complex_budget.complexity,simple.complexity)
        self.assertGreater(larger['max_output_tokens'],first['max_output_tokens'])
        complex_runtime.consecutive_failures=2
        repair=complex_budget.allocate(complex_runtime,1000,100,500)
        self.assertEqual(repair['stage'],'repair')
        self.assertGreater(repair['max_output_tokens'],larger['max_output_tokens'])
        exhausted=complex_budget.allocate(complex_runtime,49000,100,500)
        self.assertIsNone(exhausted)

    def test_dependency_graph_finds_imports_references_and_tests(self):
        (self.repo/'pkg.py').write_text('def calculate(value):\n    return value + 1\n')
        (self.repo/'client.py').write_text('from pkg import calculate\nanswer = calculate(2)\n')
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_pkg.py').write_text('from pkg import calculate\ndef test_calculate(): assert calculate(1) == 2\n')
        graph=self.rt.execute('dependency_graph', {'path':'pkg.py'})
        self.assertIn('client.py', [r['file'] for r in graph['referencing_files']])
        self.assertIn('tests/test_pkg.py', graph['likely_tests'])
        imported=self.rt.execute('dependency_graph', {'path':'client.py'})
        self.assertIn('pkg.py', imported['imports'])

    def test_dependency_graph_exposes_cross_language_relationships(self):
        (self.repo/'src').mkdir()
        (self.repo/'src'/'cache.ts').write_text('export class CacheFactory {}\n')
        (self.repo/'src'/'client.ts').write_text("import { CacheFactory } from './cache';\nexport const cache = new CacheFactory();\n")
        graph=self.rt.execute('dependency_graph',{'path':'src/cache.ts'})
        self.assertTrue(graph['supported'])
        self.assertEqual(graph['language'],'.ts')
        self.assertEqual(graph['referencing_files'][0]['file'],'src/client.ts')

    def test_runtime_retrieval_uses_failure_feedback_and_impact_graph(self):
        (self.repo/'pkg.py').write_text('def calculate(value):\n    return value + 1\n')
        (self.repo/'client.py').write_text('from pkg import calculate\nanswer = calculate(2)\n')
        (self.repo/'tests').mkdir()
        (self.repo/'tests'/'test_pkg.py').write_text('import unittest\nfrom pkg import calculate\nclass T(unittest.TestCase):\n def test_calculate(self): self.assertEqual(calculate(1), 9)\n')
        self.rt=agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        self.rt.execute('discover_tests',{})
        self.rt.execute('run_command',{'command':'python3 -m unittest discover -s tests -v','phase':'baseline'})
        result=self.rt.execute('retrieve_context',{'query':'fix calculate result in package'})
        self.assertGreater(result['metrics']['feedback_tokens'],0)
        self.assertGreater(self.rt.retrieval_metrics['feedback_queries'],0)
        impact=self.rt.execute('impact_analysis',{'changed_paths':['pkg.py']})
        self.assertIn('client.py',impact['affected_files'])
        self.assertIn('tests/test_pkg.py',impact['related_tests'])
        self.assertIsNotNone(impact['frozen_baseline_command'])

    def test_history_compaction_keeps_complete_tool_pairs_and_task(self):
        log=self.rt.log
        messages=[{'role':'system','content':'system'}, {'role':'user','content':'original task'}]
        for n in range(8):
            messages.append({'role':'assistant','content':None,'tool_calls':[{'id':f'id{n}','type':'function','function':{'name':'search','arguments':'{}'}}]})
            messages.append({'role':'tool','tool_call_id':f'id{n}','content':('large output '*30)+str(n)})
        compact=agent.compact_history(messages,1200,log)
        self.assertLess(len(json.dumps(compact)),len(json.dumps(messages)))
        self.assertEqual(compact[1]['content'],'original task')
        ids={c['id'] for m in compact if m.get('tool_calls') for c in m['tool_calls']}
        returns={m['tool_call_id'] for m in compact if m.get('role')=='tool'}
        self.assertEqual(ids,returns)

    def test_symbols_supports_cpp_types_and_typescript_exports(self):
        (self.repo/'cache.hpp').write_text('class Cache {\n};\nstruct Entry { int id; };\n')
        (self.repo/'client.ts').write_text('export interface Client {\n}\nexport function connect() {}\nexport const API_VERSION = 1;\n')
        cpp=self.rt.execute('symbols', {'path':'cache.hpp'})
        ts=self.rt.execute('symbols', {'path':'client.ts'})
        self.assertEqual({x['name'] for x in cpp},{'Cache','Entry'})
        self.assertEqual({x['name'] for x in ts},{'Client','connect','API_VERSION'})

    def test_test_command_recognition_handles_shell_wrappers_but_not_echo(self):
        command='cd "$(pwd)" && python3 -m unittest discover -s tests -v 2>&1 | tail -8'
        self.assertTrue(agent.is_test_command(command))
        self.assertEqual(agent.normalize_test_command(command),'python3 -m unittest discover -s tests -v')
        self.assertFalse(agent.is_test_command("echo 'pytest 3 passed'"))
        self.assertEqual(agent.test_count("python3 -c \"print('3 passed')\"",'3 passed'),0)
        self.assertFalse(agent.test_output_has_failures('5 passed, 0 failed, 0 errors'))
        self.assertTrue(agent.test_output_has_failures('5 passed, 1 failed'))
        self.assertEqual(agent.test_count('ctest --output-on-failure','100% tests passed, 0 tests failed out of 5'),5)

    def test_persistent_snapshot_restores_added_modified_and_deleted_files(self):
        executable=self.repo/'script.sh'; executable.write_text('#!/bin/sh\n'); executable.chmod(0o751)
        self.rt.checkpoint({'name':'persistent'})
        self.rt.execute('edit', {'path':'x.py','old':'1','new':'2'})
        self.rt.execute('write_file', {'path':'added.py','content':'x=1'})
        self.rt.execute('delete_file', {'path':'script.sh'})
        # A fresh runtime loads snapshot metadata from the same output directory.
        fresh=agent.Runtime(self.repo,self.out,self.rt.log,time.monotonic()+30)
        fresh.restore({'name':'persistent'})
        self.assertEqual((self.repo/'x.py').read_text(),'x = 1\n')
        self.assertFalse((self.repo/'added.py').exists())
        self.assertTrue((self.repo/'script.sh').stat().st_mode & 0o001)

    def test_command_feedback_omits_repository_digests_without_losing_failures(self):
        result = agent.bounded_tool_feedback('run_command', {
            'exit_code': 1, 'files_before': {'secret.py': 'x'}, 'files_after': {},
            'test_outcomes': {'tests/test_demo.py::test_empty': 'failed'},
            'output': 'a' * 9000 + 'AssertionError: expected 0',
        })
        report = json.loads(result)
        self.assertNotIn('files_before', report)
        self.assertEqual(report['failed_tests'], ['tests/test_demo.py::test_empty'])
        self.assertTrue(report['output'].endswith('AssertionError: expected 0'))

    def test_evidence_selection_prioritizes_new_tests_in_large_suites(self):
        test = 'tests/test_stats.py::test_empty_cli'
        baseline = {f'tests/test_old.py::test_old_{index}': 'passed' for index in range(1000)}
        result = agent.evidence_test_names({**baseline, test: 'passed'}, baseline,
            {'R1': {'description': 'empty CLI', 'acceptance': ['empty output']}}, 300)
        self.assertEqual(result[0], test)
        self.assertLess(len(result), len(baseline))

    def test_pytest_outcomes_preserve_parametrized_names_and_skip_status(self):
        text = ('tests/test_stuff.py::test_basic[text with spaces] PASSED [ 50%]\n'
                'tests/test_stuff.py::test_pending XFAIL (future support) [100%]\n')
        self.assertEqual(agent.parse_test_outcomes(text), {
            'tests/test_stuff.py::test_basic[text with spaces]': 'passed',
            'tests/test_stuff.py::test_pending': 'skipped',
        })
        self.assertNotEqual(agent.normalize_test_command('python3 -m pytest tests/TestThing.py'),
                            agent.normalize_test_command('python3 -m pytest tests/testthing.py'))

    def test_explicit_baseline_accepts_one_literal_command(self):
        command = "PYTHONPATH=src:benchdeps python3 -m pytest -v tests -k 'test_utils or test_rc1'"
        self.assertEqual(agent.task_baseline_command('Baseline test command:\n' + command), command)
        self.assertIsNone(agent.task_baseline_command('Baseline test command:\n'+command+'; echo altered'))
        self.assertIsNone(agent.task_baseline_command('Baseline test command:\n'+command+
            '\nBaseline test command:\npython3 -m unittest'))

    def test_structured_edits_validate_batch_before_writing(self):
        valid = {'path':'x.py','old':'1','new':'2'}
        payload = json.dumps({'edits':[valid, {'path':'../outside','old':'','new':'bad'}]})
        with self.assertRaises(ValueError):
            agent.apply_structured_edits(self.rt,payload)
        self.assertEqual((self.repo/'x.py').read_text(),'x = 1\n')
        self.assertEqual(agent.apply_structured_edits(self.rt,json.dumps({'edits':[valid]})),['x.py'])
        self.assertEqual((self.repo/'x.py').read_text(),'x = 2\n')

    def test_structured_edit_with_identical_content_does_not_count_as_write(self):
        before = self.rt.edit_count
        payload = json.dumps({'edits': [{'path': 'x.py', 'old': '1', 'new': '1'}]})
        self.assertEqual(agent.apply_structured_edits(self.rt, payload), [])
        self.assertEqual(self.rt.edit_count, before)

    def test_new_file_may_omit_old_but_existing_file_may_not(self):
        new_file = json.dumps({'edits': [{'path': 'new.py', 'new': 'value = 2'}]})
        self.assertEqual(agent.apply_structured_edits(self.rt, new_file), ['new.py'])
        self.assertEqual((self.repo/'new.py').read_text(), 'value = 2')
        with self.assertRaises(ValueError):
            agent.apply_structured_edits(self.rt, new_file)

    def test_stale_anchor_repeated_on_same_file_revision_is_rejected(self):
        bad = {'path': 'x.py', 'old': 'x = 7', 'new': 'x = 8'}
        payload = json.dumps({'edits': [bad]})
        with self.assertRaisesRegex(ValueError, 'must match exactly once'):
            agent.apply_structured_edits(self.rt, payload)
        with self.assertRaisesRegex(ValueError, 'repeated rejected anchor'):
            self.rt.execute('edit', bad)
        self.assertEqual((self.repo/'x.py').read_text(), 'x = 1\n')
        self.rt.execute('write_file', {'path': 'x.py', 'content': 'x = 7\n'})
        self.assertEqual(agent.apply_structured_edits(self.rt, payload), ['x.py'])

    def test_explicit_env_wrapper_has_equivalent_baseline_identity(self):
        command = 'PYTHONPATH=src python3 -m pytest -v'
        self.assertEqual(agent.normalize_test_command('env ' + command), command)
        self.assertEqual(agent.task_baseline_command('Baseline test command: env ' + command),
                         'env ' + command)
        self.assertFalse(agent.is_test_command('env PYTHONPATH=src echo pytest'))

    def test_infer_pytest_only_from_repository_metadata(self):
        self.assertIsNone(agent.repository_baseline(self.repo))
        (self.repo/'pytest.ini').write_text('[pytest]\n')
        (self.repo/'tests').mkdir(exist_ok=True)
        (self.repo/'tests'/'test_smoke.py').write_text('def test_smoke(): pass\n')
        cmd=agent.repository_baseline(self.repo)
        self.assertIsNotNone(cmd)
        self.assertIn('python3 -m pytest', cmd)

    def test_repair_diagnostics_preserve_early_assertion_and_error_identity(self):
        report = {'exit_code': 1, 'test_outcomes': {'test_demo::test_item':'failed'},
                  'output': 'E   AssertionError: expected 4, got 3\n' + ('noise\n' * 400)}
        diagnostic = agent.repair_feedback(report)
        self.assertIn('E   AssertionError: expected 4, got 3', diagnostic['diagnostics'])
        self.assertEqual(diagnostic['failed_tests'], ['test_demo::test_item'])
        self.assertNotIn('expected', diagnostic['output_tail'])
        report['output'] += 'more noise'
        self.assertEqual(agent.repair_feedback(report)['signature'], diagnostic['signature'])

    def test_python_symbol_replacement_preserves_scope_and_neighbor(self):
        f=self.repo/'module.py'
        f.write_text('class Box:\n    @staticmethod\n    def item(value):\n        return value\n\n    def legacy(self):\n        return 7\n')
        changed=agent.replace_python_symbol(self.rt,'module.py','Box.item',
                                            'def item(value):\n    return value + 1')
        self.assertEqual(changed,['module.py'])
        self.assertIn('    @staticmethod\n    def item(value):',f.read_text())
        self.assertIn('    def legacy(self):\n        return 7',f.read_text())
        scope={}
        exec(f.read_text(),scope)
        self.assertEqual(scope['Box'].item(2),3)

    def test_python_symbol_replacement_rejects_signature_and_noop(self):
        f=self.repo/'module.py'
        source='def item(value):\n    return value\n'
        f.write_text(source)
        with self.assertRaisesRegex(ValueError,'signature'):
            agent.replace_python_symbol(self.rt,'module.py','item','def item(other):\n    return other + 1')
        with self.assertRaisesRegex(ValueError,'did not change'):
            agent.replace_python_symbol(self.rt,'module.py','item', source)
        self.assertEqual(f.read_text(),source)

    def test_python_changed_symbols_excludes_unchanged_neighbors(self):
        before='def a():\n    return 1\n\ndef b():\n    return 1\n'
        self.assertEqual(list(agent.changed_python_symbols(before,before.replace('return 1','return 2',1))),['a'])

    def test_c_header_prioritizes_same_directory_implementation(self):
        known = ['src/math.h', 'src/math.c', 'elsewhere/math.cpp']
        self.assertEqual(list(agent.source_companions(['src/math.h'], known)), ['src/math.c'])

    def test_symbol_context_includes_called_neighbor_first(self):
        source = ('class Sample:\n    def helper(self):\n        return 3\n'
                  '    def other(self):\n        return 1\n'
                  '    def entry(self):\n        return self.helper()\n')
        context = agent.python_repair_context(source, 'Sample.entry')
        self.assertEqual(context[0]['symbol'], 'Sample.helper')
        self.assertIn('return 3',context[0]['source'])

    def test_test_only_path_never_overwrites_and_respects_explicit_new_file(self):
        tests = self.repo/'tests'
        tests.mkdir(exist_ok=True)
        (tests/'test_repopilot_feature.py').write_text('existing')
        self.assertEqual(agent.new_python_test_path(self.repo,set()), 'tests/test_repopilot_feature_2.py')
        self.assertEqual(agent.new_python_test_path(self.repo,{'tests/test_requested.py'}),
                         'tests/test_requested.py')

    def test_new_test_literal_fix_preserves_input_and_assertion(self):
        f=self.repo/'test_feature.py'
        f.write_text('def test_value():\n    assert transform(1) == 2\n')
        with self.assertRaisesRegex(ValueError,'preserve inputs'):
            agent.replace_python_symbol(self.rt,'test_feature.py','test_value',
                'def test_value():\n    assert transform(3) == 2', test_expectation=True)
        with self.assertRaisesRegex(ValueError,'preserve inputs'):
            agent.replace_python_symbol(self.rt,'test_feature.py','test_value',
                'def test_value():\n    assert transform(1) is not None', test_expectation=True)
        self.assertEqual(agent.replace_python_symbol(self.rt,'test_feature.py','test_value',
            'def test_value():\n    assert transform(1) == 4', test_expectation=True), ['test_feature.py'])

    def test_text_patch_for_file_without_trailing_newline(self):
        patch = ''.join(agent.render_patch(['old'], ['new'], fromfile='a/x', tofile='b/x'))
        self.assertIn('-old\n\\ No newline at end of file\n+new\n', patch)
        self.assertTrue(patch.endswith('\\ No newline at end of file\n'))

if __name__ == '__main__':
    unittest.main()
