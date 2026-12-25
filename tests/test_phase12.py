import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'evaluation'))
from phase12_campaign import aggregate
from runner import evaluate_task, replay_changes, tree_digest
from agent import link_suite_evidence, only_reused_probes
from types import SimpleNamespace


class PhaseTests(unittest.TestCase):
    def test_repetition_requires_an_entire_turn_with_no_new_probe_or_mark(self):
        reused = ('verify_probes', {'probes':[{'reused':True}]})
        self.assertTrue(only_reused_probes([reused]))
        self.assertFalse(only_reused_probes([reused,('mark_requirement', {})]))
        self.assertFalse(only_reused_probes([reused,('verify_probes', {'probes':[{'accepted':True}]})]))
        self.assertFalse(only_reused_probes([]))

    def test_suite_evidence_only_covers_explicit_test_contracts(self):
        original = {'tests/test_original.py':'1'}
        current = dict(original, **{'tests/test_new.py':'2', 'product.py':'3'})
        requirements = {'R3':{'criteria':[
            {'id':'R3.A1','description':'new tests pass under the scoped command'},
            {'id':'R3.A2','description':'existing baseline tests still pass'},
            {'id':'R3.A3','description':'perform the new conversion on all inputs'},
        ],'evidence':[]}}
        runtime = SimpleNamespace(verified=current, initial_manifest=original,
                                  baseline_outcomes={'tests/test_original.py::test_before':'passed'},
                                  requirements=requirements)
        report = {'regression_checked':True,'files_after':current,'exit_code':0,'id':4,
                  'test_outcomes':{'tests/test_original.py::test_before':'passed',
                                   'tests/test_new.py::test_new_behavior':'passed'}}
        link_suite_evidence(runtime,report,current,{'tests/test_requested.py'})
        self.assertEqual([item['criterion_id'] for item in requirements['R3']['evidence'][0]['criteria_evidence']],
                         ['R3.A2'])
        link_suite_evidence(runtime,report,current,{'tests/test_new.py'})
        self.assertEqual([item['criterion_id'] for item in requirements['R3']['evidence'][1]['criteria_evidence']],
                         ['R3.A1'])
        self.assertEqual(requirements['R3']['status'],'partial')

    def test_partial_measurement_reports_token_coverage(self):
        result = aggregate([
            {'status':'passed','functional':True,'compatibility':True,'seconds':3.5,'tokens':50},
            {'status':'failed','functional':True,'compatibility':True,'seconds':4,'tokens':None},
            {'status':'invalid_baseline'},
        ])
        self.assertEqual(result['completed'], 2)
        self.assertEqual(result['success_rate'], 0.5)
        self.assertEqual(result['functional'], 2)
        self.assertEqual(result['reported_token_cases'], 1)
        self.assertIsNone(result['tokens_per_success'])

    def test_replay_supports_mode_change_and_file_replacing_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original, edited, replay = (root / entry for entry in ('original','edited','replay'))
            (original/'replace').mkdir(parents=True)
            (original/'replace/removed').write_text('original')
            (original/'script').write_text('data')
            edited.mkdir()
            (edited/'replace').write_text('replacement')
            (edited/'script').write_text('data')
            (edited/'script').chmod(0o700)
            before, after = tree_digest(original), tree_digest(edited)
            changes = [name for name in before.keys() | after.keys() if before.get(name) != after.get(name)]
            if os.name == 'posix':
                self.assertIn('script', changes)
            replay_changes(original, edited, replay, before, after, changes)
            self.assertEqual(tree_digest(replay), after)

    @unittest.skipUnless(os.name=='posix' and shutil.which('bwrap'),'Bubblewrap required')
    def test_independent_replay_checks_private_target_and_records_failed_agent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root/'source'
            repo.mkdir()
            (repo/'value').write_text('1')
            task = root/'task.md'
            task.write_text('Set value to two.')
            oracle = root/'oracle.py'
            oracle.write_text("from pathlib import Path\nassert Path('value').read_text() == '2'\n")
            agent = root/'agent.py'
            agent.write_text(
                "from pathlib import Path\nimport sys\n"
                "Path(sys.argv[1], 'value').write_text('2')\nraise SystemExit(1)\n"
            )
            test = ['/usr/bin/python3','-c',"from pathlib import Path; assert Path('value').is_file()"]
            result = evaluate_task({
                'id':'strict','repo_path':str(repo),'task_file':str(task),'strict':True,
                'agent_command':[sys.executable,str(agent),'{repo_path}'],
                'baseline_tests':[test],'regression_tests':[test],
                'target_tests':[['/usr/bin/python3',str(oracle)]], 'fixtures':[str(oracle)],
                'require_changes':True,
            }, root/'results')
            self.assertTrue(result['functional'], result)
            self.assertTrue(result['compatible'], result)
            self.assertEqual(result['status'],'failed')
            self.assertEqual((repo/'value').read_text(),'1')
            self.assertEqual((root/'results/strict/replay/value').read_text(),'2')


if __name__ == '__main__':
    unittest.main()
