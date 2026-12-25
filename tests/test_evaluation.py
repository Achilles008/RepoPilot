import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('evaluation_runner', ROOT/'evaluation'/'runner.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class EvaluationTests(unittest.TestCase):
    def test_agent_runs_on_copy_and_external_checks_decide_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root/'source'; repo.mkdir()
            (repo/'original.py').write_text('value = 1\n')
            (repo/'noise.py').write_text('unrelated = True\n')
            task = root/'task.md'; task.write_text('Create feature marker')
            agent = [sys.executable, '-c',
                     "import json,pathlib,sys; r=pathlib.Path(sys.argv[1]); o=pathlib.Path(sys.argv[2]); (r/'feature.txt').write_text('ok'); (o/'events.jsonl').write_text(json.dumps({'event':'retrieval','metrics':{'retrieved_tokens_estimate':42},'top_files':['original.py','noise.py'],'top_symbols':['value','unrelatedSymbol']})+'\\n')",
                     '{repo_path}','{output_dir}']
            check = [sys.executable, '-c',
                     "import pathlib,sys; p=pathlib.Path(sys.argv[1]); assert (p/'feature.txt').read_text()=='ok'; assert (p/'original.py').exists()",
                     '{repo_path}']
            task_spec = {'id':'smoke','repo_path':str(repo),'task_file':str(task),
                         'agent_command':agent,'baseline_tests':[[sys.executable,'-c','pass']],
                         'target_tests':[check],'regression_tests':[check],
                         'expected_files':['original.py','feature.txt'],'expected_symbols':['value']}
            result = runner.evaluate_task(task_spec, root/'results')
            self.assertEqual(result['status'],'passed')
            self.assertFalse((repo/'feature.txt').exists())
            worktree = Path(result['output_dir'])/'repo'
            self.assertTrue((worktree/'feature.txt').exists())
            self.assertTrue((Path(result['output_dir'])/'evaluation.json').is_file())
            self.assertEqual(result['retrieval_metrics']['expected_file_recall'],1.0)
            self.assertAlmostEqual(result['retrieval_metrics']['expected_file_precision'],0.5)
            self.assertAlmostEqual(result['retrieval_metrics']['expected_file_f1'],2/3)
            self.assertEqual(result['retrieval_metrics']['expected_file_mrr'],1.0)
            self.assertEqual(result['retrieval_metrics']['expected_symbol_recall'],1.0)
            self.assertAlmostEqual(result['retrieval_metrics']['expected_symbol_precision'],0.5)
            self.assertAlmostEqual(result['retrieval_metrics']['expected_symbol_f1'],2/3)
            self.assertEqual(result['retrieval_metrics']['expected_files_absent_at_start'],['feature.txt'])
            self.assertEqual(result['retrieval_metrics']['retrieved_tokens_estimate'],42)

    def test_invalid_baseline_stops_before_agent(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); repo=root/'repo'; repo.mkdir()
            task=root/'task.md'; task.write_text('task')
            task_spec={'id':'bad-baseline','repo_path':str(repo),'task_file':str(task),
                       'agent_command':[sys.executable,'-c','raise SystemExit(88)'],
                       'baseline_tests':[[sys.executable,'-c','raise SystemExit(2)']],
                       'target_tests':[[sys.executable,'-c','pass']],
                       'regression_tests':[[sys.executable,'-c','pass']]}
            result=runner.evaluate_task(task_spec,root/'results')
            self.assertEqual(result['status'],'invalid_baseline')
            self.assertIsNone(result['agent'])

    def test_baseline_that_changes_source_is_invalid(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); repo=root/'repo'; repo.mkdir()
            task=root/'task.md'; task.write_text('task')
            task_spec={'id':'mutating-baseline','repo_path':str(repo),'task_file':str(task),
                       'agent_command':[sys.executable,'-c','raise SystemExit(88)'],
                       'baseline_tests':[[sys.executable,'-c',"from pathlib import Path; Path('bad.txt').write_text('changed')"]],
                       'target_tests':[[sys.executable,'-c','pass']],
                       'regression_tests':[[sys.executable,'-c','pass']]}
            result=runner.evaluate_task(task_spec,root/'results')
            self.assertEqual(result['status'],'invalid_baseline')
            self.assertFalse(result['baseline_unchanged'])

    def test_unsafe_task_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); repo=root/'repo'; repo.mkdir()
            task=root/'task.md'; task.write_text('task')
            task_spec={'id':'../escape','repo_path':str(repo),'task_file':str(task),
                       'agent_command':[sys.executable,'-c','pass'],
                       'baseline_tests':[[sys.executable,'-c','pass']],
                       'target_tests':[[sys.executable,'-c','pass']],
                       'regression_tests':[[sys.executable,'-c','pass']]}
            with self.assertRaisesRegex(ValueError,'safe path component'):
                runner.evaluate_task(task_spec,root/'results')


class ScoreComparisonTests(unittest.TestCase):
    def test_missing_metrics_and_unpaired_demo(self):
        from evaluation.compare import compare

        row = {'evaluation': 'failed', 'agent_seconds': 10, 'total_tokens': None}
        report = compare({'feature': row}, {
            'feature': dict(row, total_tokens=1024),
            'demo': {'evaluation': 'passed', 'agent_seconds': 5, 'total_tokens': 20},
        })
        self.assertEqual(report['paired_tasks'], ['feature'])
        self.assertEqual(report['candidate_only'], ['demo'])
        self.assertEqual(report['candidate']['evaluated'], 1)
        self.assertEqual(report['candidate']['passed'], 0)
        self.assertEqual(report['candidate']['api_reported_tokens'], 1024)
        self.assertIsNone(report['baseline']['api_reported_tokens'])


if __name__ == '__main__':
    unittest.main()
