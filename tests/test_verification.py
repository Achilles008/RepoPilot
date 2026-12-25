import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest


spec = importlib.util.spec_from_file_location('verification', Path(__file__).resolve().parents[1] / 'verification.py')
verification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verification)


class ProbeTests(unittest.TestCase):
    def test_hints_are_specific_to_input(self):
        self.assertIn('sequence', verification.edge_hints('stream a list lazily'))
        self.assertNotIn('numeric', verification.edge_hints('stream a list lazily'))

    def test_rejects_vacuous_assertion_and_bad_signature(self):
        for source in ('def check(): pass', 'def check(): assert True',
                       'def check(value): assert value == 1',
                       'def check(): assert _repopilot_error is None'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                verification.normalize_probe(source)

    def test_accepts_standalone_assertions(self):
        code = verification.normalize_probe('import example\nassert example.flag is True')
        self.assertIn('def check():\n    import example', code)
        scope = {}
        snippet = "text = '''first\nsecond'''\nfor line in [text]:\n    assert line == 'first\\nsecond'"
        exec(verification.normalize_probe(snippet), scope)
        scope['check']()

    def test_accepts_explicit_assertion_on_unexpected_return(self):
        code = verification.normalize_probe(
            "def check():\n    if list(range(0)) != []:\n        raise AssertionError('invalid')\n")
        self.assertIn("raise AssertionError", code)

    def test_harness_is_the_only_check_invoker(self):
        code = verification.normalize_probe('def check():\n    assert bool(1)\ncheck()\n')
        self.assertNotIn('\ncheck()\n', code)

    def test_only_missing_named_symbols_qualify_as_build_evidence(self):
        direct = "test.c:9:2: error: implicit declaration of function ‘demo_missing’ [-Werror]"
        report = {'status':'execution_error','diagnostic':direct}
        self.assertEqual(verification.missing_compile_symbols(report, {'demo_missing'}), ['demo_missing'])
        self.assertEqual(verification.missing_compile_symbols(report, {'other'}), [])
        report['diagnostic'] += '\n/usr/bin/ld: test.c: undefined reference to `existing_dependency\''
        self.assertEqual(verification.missing_compile_symbols(report, {'demo_missing'}), [])
        report['diagnostic'] = 'AttributeError: /tmp/test/libdemo.so: undefined symbol: demo_missing'
        self.assertEqual(verification.missing_compile_symbols(report, {'demo_missing'}), ['demo_missing'])

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bwrap'), 'Bubblewrap required')
    def test_distinguishes_assertion_from_import_and_execution_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'repo'
            repo.mkdir()
            module = repo / 'example.py'
            script = root / 'probe.py'
            output = root / 'probe.log'
            module.write_text("def broken():\n    raise AssertionError('implementation')\n")
            deadline = time.monotonic() + 30
            examples = {
                'passed': 'import example\ndef check(): assert callable(example.broken)',
                'assertion_failed': 'import example\ndef check(): assert hasattr(example, "missing")',
                'missing_api': 'import example\ndef check(): assert example.missing()',
                'execution_error': 'import nonexistent\ndef check(): assert hasattr(nonexistent, "missing")',
            }
            for expected, body in examples.items():
                script.write_text(body + '\n' + verification.HARNESS)
                result = verification.run_probe(repo, repo/'benchdeps', script, output, deadline)
                self.assertEqual(result['status'], expected, result)
            script.write_text('import example\ndef check(): assert example.broken()\n'+verification.HARNESS)
            self.assertEqual(verification.run_probe(repo, repo/'benchdeps', script, output, deadline)['status'],
                             'execution_error')
            script.write_text('def check():\n    from example import missing\n    assert missing()\n'
                              + verification.HARNESS)
            self.assertEqual(verification.run_probe(repo, repo/'benchdeps', script, output, deadline)['status'],
                             'missing_api')
            script.write_text('def check():\n    import json\n    assert json.missing()\n'
                              + verification.HARNESS)
            self.assertEqual(verification.run_probe(repo, repo/'benchdeps', script, output, deadline)['status'],
                             'execution_error')
            self.assertFalse((repo/'__pycache__').exists())

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bwrap'), 'Bubblewrap required')
    def test_frozen_snapshot_can_import_vendored_dependencies(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo, deps = root/'snapshot', root/'vendor'
            repo.mkdir()
            deps.mkdir()
            (deps/'probe_test_vendor.py').write_text('number = 9\n')
            script, output = root/'probe.py', root/'probe.log'
            script.write_text('from probe_test_vendor import number\ndef check(): assert number == 9\n'
                              + verification.HARNESS)
            result = verification.run_probe(repo, deps, script, output, time.monotonic()+30)
            self.assertEqual(result['status'], 'passed', result)
            self.assertFalse((repo/'benchdeps').exists())

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bwrap'), 'Bubblewrap required')
    def test_only_current_snapshot_can_use_qualified_probe(self):
        import hashlib
        import json
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snapshots = root/'out/snapshots'
            blobs = snapshots/'blobs'
            blobs.mkdir(parents=True)
            repo = root/'repo'
            repo.mkdir()
            current_fingerprint = ['revision1']
            def snapshot(name, source):
                raw = source.encode()
                digest = hashlib.sha256(raw).hexdigest()
                (blobs/digest).write_bytes(raw)
                manifest = snapshots/name/'manifest.json'
                manifest.parent.mkdir()
                manifest.write_text(json.dumps({'example.py':{'sha256':digest,'mode':0o644}}))
                return manifest
            original = snapshot('initial', 'result = 1\n')
            current = snapshot('current', 'result = 2\n')
            engine = verification.BehavioralVerification(
                repo, root/'out', time.monotonic()+30, original,
                lambda: current_fingerprint[0], required=True)
            checks = [
                {'criterion_id':'R1.A1','kind':'changed','source':'import example\nassert example.result == 2'},
                {'criterion_id':'R1.A2','kind':'changed','source':'import example\nassert example.result >= 1'},
            ]
            result = engine.verify(checks, {'R1.A1','R1.A2'}, 'revision1', current)
            self.assertTrue(result[0]['accepted'], result)
            self.assertFalse(result[1]['accepted'], result)
            self.assertEqual(list(engine.current('revision1')), ['behavioral-probe-001'])
            repeat = engine.verify(checks[:1] + [dict(checks[1], kind='preserved')],
                                   {'R1.A1','R1.A2'}, 'revision1', current)
            self.assertTrue(all(row['accepted'] for row in repeat))
            self.assertTrue(repeat[1]['reused'])
            self.assertEqual(len(engine.records),3)
            engine.task_attempt_limit = 4
            limited = engine.verify([
                dict(checks[0],source='import example\nassert example.result in (2,)'),
                dict(checks[0],source='import example\nassert example.result != 1'),
            ], {'R1.A1','R1.A2'}, 'revision1', current)
            self.assertEqual(len(limited),1)
            self.assertEqual(engine.remaining(),0)
            current_fingerprint[0] = 'revision2'
            self.assertEqual(engine.current('revision2'), {})


if __name__ == '__main__':
    unittest.main()
