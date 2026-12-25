"""Protocol integration: a deterministic local model, no network API expense."""
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from agent import Client, schema

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ClientRetryTest(unittest.TestCase):
    def test_invalid_focused_tool_encoding_retries_with_plain_json(self):
        client = Client({'model':'scripted','base_url':'http://localhost/v1'},Mock())
        invalid = json.dumps({'error':{'message':'Invalid arguments for submit_patch: '+('x'*3500),
                                       'type':'invalid_model_output'}}).encode()
        error = HTTPError('http://localhost/v1/chat/completions',502,'bad gateway',{},BytesIO(invalid))
        message = {'role':'assistant','content':'{"edits":[]}'}
        response = BytesIO(json.dumps({'choices':[{'message':message}]}).encode())
        tool = schema('submit_patch','Submit edits.',{'edits':{'type':'array'}},['edits'])
        with patch('agent.urllib.request.urlopen',side_effect=[error,response]) as send:
            self.assertEqual(client.query([{'role':'user','content':'edit'}],3,tools=[tool],
                                          allow_plain_patch=True), message)
        first, second = [json.loads(call.args[0].data) for call in send.call_args_list]
        self.assertIn('tools',first)
        self.assertNotIn('tools',second)
        self.assertIn('one plain JSON object',second['messages'][-1]['content'])

    def test_no_tool_edit_request_retries_parser_error_without_missing_tools_key(self):
        client = Client({'model': 'scripted', 'base_url': 'http://localhost/v1'}, Mock())
        parser_error = HTTPError(
            'http://localhost/v1/chat/completions', 502, 'bad gateway', {},
            BytesIO(b'{"error":"invalid_model_output"}'),
        )
        message = {'role': 'assistant', 'content': '{"edits":[]}'}
        response = BytesIO(json.dumps({'choices': [{'message': message}]}).encode())
        with patch('agent.urllib.request.urlopen', side_effect=[parser_error, response]) as send:
            with patch('agent.time.sleep'):
                self.assertEqual(client.query([{'role': 'user', 'content': 'edit'}], 3, tools=[]), message)
        self.assertEqual(send.call_count, 2)
        self.assertTrue(all('tools' not in json.loads(call.args[0].data) for call in send.call_args_list))


class LoopTest(unittest.TestCase):
    def test_failure_feedback_repair_and_finish(self):
        responses = [
            ('repo_map', {}),
            ('discover_tests', {}),
            ('retrieve_context', {'query':'Fix x to equal three'}),
            ('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'baseline'}),
            ('record_plan', {'plan':json.dumps({'requirements':[
                {'id':'R1','description':'x equals 3','acceptance':['test x equals 3']},
                {'id':'R2','description':'legacy test stays green','acceptance':['legacy test passes']}],
                'steps':['fix x','keep legacy behavior']})}),
            [('write_file', {'path':'x.py', 'content':'x = 2\n'}),
             ('write_file', {'path':'created.py','content':'value = 7\n'}),
             ('delete_file', {'path':'obsolete.py'})],
            ('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'verification'}),
            ('edit', {'path':'x.py', 'old':'2', 'new':'3'}),
            ('run_command', {'command':"python3 -m unittest discover -s tests -v", 'phase':'verification'}),
            ('verify_probes', {'checks':[{'criterion_id':'R1.A1', 'kind':'changed',
                'source':'import x\ndef check():\n    assert x.x == 3\n'}]}),
            [('mark_requirement', {'requirement_id':'R1','test_run_id':3,
                                   'criteria_evidence':[{'criterion_id':'R1.A1','test_names':['behavioral-probe-001']}],
                                   'note':'x unit test'}),
             ('mark_requirement', {'requirement_id':'R2','test_run_id':3,
                                   'criteria_evidence':[{'criterion_id':'R2.A1','test_names':['test_legacy (test_x.T)']}],
                                   'note':'legacy unit test'})],
        ]
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(body)
                response=responses[len(requests)-1]
                calls=response if isinstance(response,list) else [response]
                tool_calls=[{'id':f'call{len(requests)}_{index}','type':'function',
                             'function':{'name':name,'arguments':json.dumps(args)}}
                            for index,(name,args) in enumerate(calls)]
                data = json.dumps({'choices':[{'finish_reason':'tool_calls','message':{
                    'role':'assistant','content':None,'tool_calls':tool_calls}}],
                    'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}).encode()
                self.send_response(200); self.send_header('Content-Type','application/json')
                self.end_headers(); self.wfile.write(data)
            def log_message(self, *args):
                pass
        server = HTTPServer(('127.0.0.1',0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                p = Path(folder); (p/'repo').mkdir(); (p/'task.md').write_text('Fix x')
                (p/'repo'/'x.py').write_text('x = 1\n')
                (p/'repo'/'obsolete.py').write_text('unused = True\n')
                (p/'repo'/'tests').mkdir()
                (p/'repo'/'tests'/'test_x.py').write_text('import unittest, x\nclass T(unittest.TestCase):\n def test_x(self): self.assertEqual(x.x, 3)\n def test_legacy(self): self.assertTrue(True)\n')
                (p/'config.json').write_text(json.dumps({'base_url':f'http://127.0.0.1:{server.server_port}', 'model':'scripted'}))
                completed = subprocess.run([str(ROOT/'run_agent.sh'), '--repo-path',str(p/'repo'),
                    '--task-file',str(p/'task.md'),'--output-dir',str(p/'out')],
                    env={**os.environ,'REPOPILOT_CONFIG':str(p/'config.json'),
                         'REPOPILOT_BASE_URL':f'http://127.0.0.1:{server.server_port}/v1',
                         'REPOPILOT_MODEL':'scripted'}, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(completed.returncode,0,completed.stderr+'\n'+completed.stdout+'\n'+((p/'out/events.jsonl').read_text()[-5000:] if (p/'out/events.jsonl').exists() else 'no events'))
                tests = json.loads((p/'out/test_results.json').read_text())
                self.assertNotEqual(tests[1]['exit_code'],0)
                successful = [t for t in tests if t['phase']=='verification' and t['exit_code']==0]
                self.assertTrue(successful)
                self.assertEqual((p/'repo/x.py').read_text(),'x = 3\n')
                self.assertEqual((p/'repo/created.py').read_text(),'value = 7\n')
                self.assertFalse((p/'repo/obsolete.py').exists())
                self.assertTrue((p/'out/agent.log').is_file())
                patch_text=(p/'out/final.patch').read_text()
                self.assertIn('+++ b/created.py',patch_text)
                self.assertIn('--- a/obsolete.py',patch_text)
                self.assertTrue(any('AssertionError' in m.get('content','') for m in requests[7]['messages'] if m['role']=='tool'))
                self.assertIn('verify the user task',requests[9]['messages'][0]['content'])
                self.assertEqual([tool['function']['name'] for tool in requests[9]['tools']],
                                 ['verify_probes','mark_requirement','finish'])
                summary = json.loads((p/'out/summary.json').read_text())
                self.assertEqual(len(requests),11)
                self.assertTrue(summary['behavioral_probes'][0]['accepted'])
                requirement_state=json.loads((p/'out/requirements.json').read_text())
                self.assertEqual(set(requirement_state),{'R1','R2'})
                self.assertTrue(all(item['status']=='verified' and len(item['evidence'])==1
                                    for item in requirement_state.values()))
                self.assertTrue(any(e['event']=='finalizer_auto_finish' for e in
                                    map(json.loads,(p/'out/events.jsonl').read_text().splitlines())))
                self.assertGreater(summary['retrieval_metrics']['queries'],0)
                output_budgets={request['max_tokens'] for request in requests}
                self.assertGreater(len(output_budgets),1)
                self.assertTrue(summary['budget_history'])
                self.assertEqual(summary['usage']['total_tokens'],len(requests)*15)
        finally:
            server.shutdown(); server.server_close(); thread.join()

if __name__ == '__main__':
    unittest.main()
