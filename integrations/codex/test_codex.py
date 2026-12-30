"""Exercise the installer and real Codex app-server with a loopback reply fixture."""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from uuid import uuid4

HERE = Path(__file__).resolve().parent
INSTALL = [sys.executable, '-B', str(HERE / 'install.py'), '--project']


class AppServer:
    def __init__(self, process):
        self.process = process
        self.events = queue.Queue()
        self.seq = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.events.put(json.loads(line))

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + '\n')
        self.process.stdin.flush()

    def request(self, method, params):
        self.seq += 1
        self.send({'id': self.seq, 'method': method, 'params': params})
        while True:
            event = self.events.get(timeout=15)
            if event.get('id') == self.seq:
                if 'error' in event:
                    raise AssertionError(event['error'])
                return event['result']

    def wait_for_turn(self, expected_tool=None):
        while True:
            event = self.events.get(timeout=15)
            if 'id' in event and 'method' in event:
                p = event.get('params', {})
                if event['method'] != 'mcpServer/elicitation/request' or expected_tool is None:
                    raise AssertionError(event['method'])
                thread, name, args = expected_tool
                matches = (p['threadId'] == thread and p['serverName'] == 'wiki_notes'
                           and p['_meta']['codex_approval_kind'] == 'mcp_tool_call'
                           and p['_meta']['tool_params'] == args and f'"{name}"' in p['message'])
                if not matches:
                    raise AssertionError('Unexpected tool approval in the fixture')
                self.send({'id': event['id'], 'result': {'action': 'accept', 'content': {}}})
            if event.get('method') == 'turn/completed':
                if event['params']['turn']['status'] != 'completed':
                    raise AssertionError(event['params']['turn'])
                return

    def tool(self, thread, name, **arguments):
        result = self.request('mcpServer/tool/call', {'threadId': thread, 'server': 'wiki_notes',
                              'tool': name, 'arguments': arguments})
        if result.get('isError'):
            raise AssertionError(result)
        text = result['content'][0]['text']
        return text if name == 'wiki_read' else json.loads(text)

    def turn(self, thread, prompt='Continue.', expected_tool=None):
        self.request('turn/start', {'threadId': thread, 'input': [{'type': 'text', 'text': prompt}]})
        self.wait_for_turn(expected_tool)


def reply_server():
    prompts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *unused):
            pass

        def do_POST(self):
            if self.path != '/v1/responses':
                self.send_error(404)
                return
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            prompts.append([part['text'] for msg in request['input'] if msg.get('role') == 'developer'
                            for part in msg['content'] if part.get('text', '').startswith('Project notes (wiki-notes)')])
            msg = {'id': 'msg_local', 'type': 'message', 'role': 'assistant', 'status': 'completed',
                   'content': [{'type': 'output_text', 'text': 'Local fixture response.'}]}
            if self.server.trace_turn:
                self.server.turn_requests.append(request)
            if self.server.next_call is not None:
                msg = self.server.next_call
                self.server.next_call = None
            added = {**msg, 'content': []} if msg['type'] == 'message' else {**msg, 'arguments': ''}
            events = [
                {'type': 'response.created', 'response': {'id': 'resp_local', 'status': 'in_progress', 'output': []}},
                {'type': 'response.output_item.added', 'output_index': 0, 'item': added},
                {'type': 'response.output_item.done', 'output_index': 0, 'item': msg},
                {'type': 'response.completed', 'response': {'id': 'resp_local', 'status': 'completed', 'output': [msg]}},
            ]
            body = ''.join('data: ' + json.dumps(e) + '\n\n' for e in events).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.trace_turn = False
    server.turn_requests = []
    server.next_call = None
    return server, prompts


def provider_tool_turn(app, server, thread, tool, arguments, raw=False):
    # Only the ordinary turn is driven via app-server. The provider supplies a tool
    # call, and Codex must invoke MCP and send its correlated output back to us.
    call_id = 'call_' + uuid4().hex
    server.turn_requests.clear()
    server.trace_turn = True
    server.next_call = {'id': 'fc_' + uuid4().hex, 'type': 'function_call',
                        'namespace': 'mcp__wiki_notes', 'name': tool, 'call_id': call_id,
                        'arguments': json.dumps(arguments), 'status': 'completed'}
    app.turn(thread, 'Run the memory integration check.', (thread, tool, arguments))
    server.trace_turn = False
    initial, followup = server.turn_requests
    advertised = next(item for item in initial['tools'] if item.get('name') == 'mcp__wiki_notes')
    assert tool in [item['name'] for item in advertised['tools']]
    output, = [item['output'] for item in followup['input']
               if item.get('type') == 'function_call_output' and item.get('call_id') == call_id]
    if raw:
        return output
    # Some Codex versions prefix string results with provider timing information.
    if isinstance(output, str) and output.startswith("Wall time: ") and "\nOutput:\n" in output:
        return output.split("\nOutput:\n", 1)[1]
    return output if isinstance(output, str) else output[-1]['text']


class CodexIntegration(unittest.TestCase):
    def test_install_preserves_config_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / 'Project 书'
            config = project / '.codex' / 'config.toml'
            config.parent.mkdir(parents=True)
            original = b'\xef\xbb\xbf# my project\r\n[mcp_servers.other]\r\ncommand = "example"'
            config.write_bytes(original)
            for _ in range(2):
                subprocess.run(INSTALL + [str(project)], check=True, capture_output=True)
                raw = config.read_bytes()
                self.assertTrue(raw.startswith(original))
                parsed = tomllib.loads(raw.decode('utf-8-sig'))
                self.assertEqual(len(parsed['hooks']['SessionStart']), 1)
                self.assertNotIn(str(project.resolve()), raw.decode('utf-8-sig'))
            subprocess.run(INSTALL + [str(project), '--remove'], check=True, capture_output=True)
            self.assertEqual(config.read_bytes(), original)

    @unittest.skipUnless(shutil.which('codex'), 'Codex CLI is required for the host test')
    def test_copied_install_binds_thread_checkout_and_shares_worktrees(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            a, b, tree, profile = (root / name for name in ('first', 'clone', 'worktree', 'profile'))
            subprocess.run(['git', 'init', '-q', str(a)], check=True)
            subprocess.run(INSTALL + [str(a)], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(a), 'add', '.codex/config.toml'], check=True)
            subprocess.run(['git', '-C', str(a), '-c', 'user.name=fixture', '-c',
                            'user.email=fixture@example.invalid', 'commit', '-qm', 'portable config'], check=True)
            subprocess.run(['git', 'clone', '-q', str(a), str(b)], check=True)
            subprocess.run(['git', '-C', str(a), 'worktree', 'add', '-q', '--detach', str(tree)], check=True)
            profile.mkdir()
            http, prompts = reply_server()
            threading.Thread(target=http.serve_forever, daemon=True).start()
            stack.callback(http.server_close)
            stack.callback(http.shutdown)
            (profile / 'config.toml').write_text(
                'model="gpt-5.1"\nmodel_provider="fixture"\n[model_providers.fixture]\nname="fixture"\n'
                f'base_url="http://127.0.0.1:{http.server_port}/v1"\nwire_api="responses"\n'
                'request_max_retries=0\nstream_max_retries=0\n' + ''.join(
                f'[projects.{json.dumps(str(path))}]\ntrust_level="trusted"\n' for path in (a, b, tree)))
            env = dict(os.environ, CODEX_HOME=str(profile), WIKI_NOTES_STORE=str(root / 'store'),
                       WIKI_NOTES_PROJECT='')
            proc = stack.enter_context(subprocess.Popen(['codex', '--no-daemon', 'app-server', '--stdio'],
                cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8'))
            stack.callback(proc.kill)
            app = AppServer(proc)
            app.request('initialize', {'clientInfo': {'name':'wiki_test','version':'1'},
                                       'capabilities':{'experimentalApi':True}})
            app.send({'method':'initialized'})
            settings = app.request('hooks/list', {'cwds':[str(path) for path in (a, b, tree)]})['data']
            trusted = {h['key']: {'trusted_hash': h['currentHash']} for checkout in settings for h in checkout['hooks']}
            app.request('config/batchWrite', {'edits':[{'keyPath':'hooks.state','mergeStrategy':'upsert',
                        'value':trusted}], 'reloadUserConfig':True})
            threads = []
            for checkout in (a, b, tree):
                nested = checkout / 'nested'
                nested.mkdir()
                threads.append(app.request('thread/start', {'cwd':str(nested)})['thread']['id'])
            for thread, title in zip(threads, ('only-first','only-clone','shared-worktree')):
                app.tool(thread, 'wiki_create', title=title, text=title)
                app.tool(thread, 'wiki_create', kind='source', text='source-' + title)
            for thread, expected in zip(threads, ({'only-first','shared-worktree'}, {'only-clone'},
                                                   {'only-first','shared-worktree'})):
                hits = app.tool(thread, 'wiki_search', kind='page')
                self.assertEqual({r['title'] for r in hits}, expected)
                checkout = (a, b, tree)[threads.index(thread)]
                fresh = app.request('thread/start', {'cwd':str(checkout / 'nested')})['thread']['id']
                app.turn(fresh)
                index, = prompts[-1]
                self.assertEqual({title for title in ('only-first','only-clone','shared-worktree')
                                  if 'source-' + title in index}, expected)

    @unittest.skipUnless(shutil.which('codex'), 'Codex CLI is required for the host test')
    def test_real_host_write_start_and_compact(self):
        with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
            root = Path(d)
            project, home = root / 'Project 书', root / 'codex-profile'
            project.mkdir()
            home.mkdir()
            subprocess.run(['git', 'init', '-q', str(project)], check=True)
            subprocess.run(INSTALL + [str(project)], check=True, capture_output=True)
            http, prompts = reply_server()
            threading.Thread(target=http.serve_forever, daemon=True).start()
            stack.callback(http.server_close)
            stack.callback(http.shutdown)
            (home / 'config.toml').write_text(
                'model="gpt-5.1"\nmodel_provider="fixture"\n[model_providers.fixture]\nname="fixture"\n'
                f'base_url="http://127.0.0.1:{http.server_port}/v1"\nwire_api="responses"\n'
                'request_max_retries=0\nstream_max_retries=0\n'
                f'[projects.{json.dumps(str(project.resolve()), ensure_ascii=False)}]\ntrust_level="trusted"\n', encoding='utf-8')
            env = {k: os.environ[k] for k in ('PATH','SHELL','SYSTEMROOT','COMSPEC','TMP','TEMP') if k in os.environ}
            env.update({'HOME': d, 'USERPROFILE': d, 'CODEX_HOME': str(home), 'LANG':'C.UTF-8',
                        'WIKI_MEMORY_STORE': str(root / 'memories'), 'WIKI_MEMORY_PROJECT':'local fixture'})
            process = stack.enter_context(subprocess.Popen(['codex', '--no-daemon', 'app-server', '--stdio'],
                         cwd=project, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding='utf-8'))
            stack.callback(process.kill)
            app = AppServer(process)
            app.request('initialize', {'clientInfo': {'name': 'wiki_test','version':'1'},
                                       'capabilities': {'experimentalApi': True}})
            app.send({'method':'initialized'})
            hooks = app.request('hooks/list', {'cwds':[str(project)]})['data'][0]['hooks']
            trusted = {h['key']: {'trusted_hash': h['currentHash']} for h in hooks
                       if h['statusMessage'] in ('Reading project notes', 'Checking project note changes')}
            self.assertEqual(len(trusted), 3)
            # Trust only our fixture handler in this disposable test profile, as the /hooks UI does.
            app.request('config/batchWrite', {'edits':[{'keyPath':'hooks.state','mergeStrategy':'upsert',
                        'value':trusted}], 'reloadUserConfig':True})
            writer = app.request('thread/start', {'cwd':str(project)})['thread']['id']
            old = 'Bench sensor AMBER-419 is ready.'
            new = 'Copper relay B711 was replaced.'
            (project / '.wiki-memory.json').write_text(json.dumps({'shared_projects': {
                'payments': {'description': 'Refund protocol', 'mode': 'index'}}}))
            shared = app.tool(writer, 'wiki_create', project='payments', kind='source', text='shared refund policy')
            self.assertEqual('shared refund policy', app.tool(writer, 'wiki_read', ref=shared['source_ref']))
            receipt = app.tool(writer, 'wiki_create', kind="source", text=old)
            reader = app.request('thread/start', {'cwd':str(project)})['thread']['id']
            self.assertNotEqual(writer, reader)
            png = 'iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGN4ZyxIEmIY1TCqYfhqAACLizIQZbQGJAAAAABJRU5ErkJggg=='
            image = app.tool(writer, 'wiki_create', attachment={'filename':'preview.png', 'media_type':'image/png', 'base64':png})
            returned = app.request('mcpServer/tool/call', {'threadId': reader, 'server': 'wiki_notes',
                                   'tool': 'wiki_read', 'arguments': {'ref': image['ref']}})
            self.assertEqual(returned['content'][1]['data'], png)
            self.assertEqual(returned['content'][1]['type'], 'image')
            app.turn(reader)
            index, = prompts[-1]
            self.assertIn("shared refund policy", index)
            self.assertIn("wiki://payments/", index)
            self.assertIn(old, index)
            self.assertNotIn(new, index)
            session = 'codex:' + reader
            self.assertIn("current project state", index)
            self.assertNotIn("snapshot", index)
            self.assertIn(shared['source_ref'], app.tool(reader, 'wiki_list', project='payments', format='refs'))
            self.assertTrue(app.tool(reader, 'wiki_search', project='payments', query='refund'))
            blocks = provider_tool_turn(app, http, reader, 'wiki_read', {'ref': image['ref']}, raw=True)
            self.assertTrue(any(b.get('type') == 'input_image' and b.get('image_url') == 'data:image/png;base64,' + png
                                for b in blocks), blocks)
            # Verify what the model receives, including a cross-project citation after
            # the local input has gone away. The mock provider never opens the store.
            (project / 'evidence.csv').write_text('heading\n藏青,832', encoding='utf-8')
            csv = app.tool(writer, 'wiki_create', attachment_path='evidence.csv')
            (project / 'evidence.csv').unlink()
            answer = provider_tool_turn(app, http, reader, 'wiki_read', {'ref': csv['ref'] + '#L2'})
            self.assertEqual(answer, '藏青,832')
            if shutil.which('pdftotext') and shutil.which('pdftoppm'):
                shutil.copy(HERE.parent / 'fixtures' / 'pages.pdf', project / '报告.pdf')
                doc = app.tool(writer, 'wiki_create', project='payments', attachment_path='报告.pdf')
                (project / '报告.pdf').unlink()
                for n in (14, 2):
                    ref = doc['ref'] + f'#page={n}'
                    blocks = provider_tool_turn(app, http, reader, 'wiki_read', {'ref': ref}, raw=True)
                    texts = '\n'.join(b['text'] for b in blocks if b['type'] == 'input_text')
                    self.assertIn(doc['ref'], texts)
                    self.assertNotIn('WIKI-PROBE-PAGE-01', texts)
                    self.assertEqual('WIKI-PROBE-PAGE-14' in texts, n == 14)
                    img, = [b for b in blocks if b['type'] == 'input_image']
                    self.assertTrue(img['image_url'].startswith('data:image/png;base64,iVBOR'))
                    self.assertNotIn('iVBOR', texts)
                if find_spec("pymupdf"):
                    shutil.copy(HERE.parent / "fixtures" / "missing-tounicode.pdf", project / "依据.pdf")
                    saved = app.tool(writer, "wiki_create", project="payments", attachment_path="依据.pdf")
                    (project / "依据.pdf").unlink()
                    hit, = json.loads(provider_tool_turn(app, http, reader, "wiki_search",
                                                         {"project": "payments", "query": "幂等键"}))
                    self.assertEqual(hit["match_ref"], saved["ref"] + "#page=1")
                    blocks = provider_tool_turn(app, http, reader, "wiki_read", {"ref": hit["match_ref"]}, raw=True)
                    self.assertTrue(any("退款重试必须复用同一个幂等键" in b.get("text", "") for b in blocks))
                    self.assertTrue(any(b["type"] == "input_image" for b in blocks))
            # Probe the exact outgoing Responses representation for non-image media.
            for mime, filename in [('audio/wav','tone.wav'), ('video/mp4','red.mp4')]:
                import base64
                payload = base64.b64encode((Path(__file__).resolve().parents[1] / 'fixtures' / filename).read_bytes()).decode()
                asset = app.tool(writer, 'wiki_create', attachment={'filename':filename, 'media_type':mime, 'base64':payload})
                content = provider_tool_turn(app, http, reader, 'wiki_read', {'ref':asset['ref']}, raw=True)
                self.assertTrue(all(part['type']=='input_text' for part in content))
                self.assertIn('"representation": "description"', content[-1]['text'])
                self.assertNotIn(payload, str(content))
            other = app.request('thread/start', {'cwd':str(project)})['thread']['id']
            app.turn(other)
            def context_count(thread, needle):
                http.turn_requests.clear()
                http.trace_turn = True
                app.turn(thread)
                http.trace_turn = False
                return json.dumps(http.turn_requests[-1]['input']).count(needle)

            title = "search-proof-" + uuid4().hex
            bill = app.tool(writer, "wiki_create", kind="source", title=title, text="cost 41")
            rule = app.tool(writer, "wiki_create", text="price [[" + bill["ref"] + "#L1]]")
            answer = provider_tool_turn(app, http, reader, "wiki_search",
                                       {"query":"price", "ref":rule["ref"], "format":"grouped", "linked_chars":80})
            self.assertEqual(json.loads(answer)["groups"][0]["hits"][0]["linked"][0]["text"], "cost 41")
            app.tool(writer, "wiki_edit", ref=bill["ref"], before="41", after="45")
            self.assertEqual(context_count(reader, "updated: " + title), 1)
            self.assertEqual(context_count(other, "updated: " + title), 0)
            confirm = dict(op="confirm_citation", ref=rule["ref"], target=bill["ref"]+"#L1",
                           expected_revision=1, target_revision=2)
            self.assertTrue(app.tool(reader, "wiki_batch", operations=[confirm])["committed"])

            for kind, n in (('source', 2), ('page', 2), ('page', 4)):
                title = 'panel-' + uuid4().hex
                before = app.tool(writer, 'wiki_create', kind=kind, title=title, text='0')
                provider_tool_turn(app, http, reader, 'wiki_read', {'ref': before['ref']})
                for revision in range(n):
                    app.tool(writer, 'wiki_edit', ref=before['ref'], before=str(revision), after=str(revision+1))
                self.assertEqual(context_count(reader, "updated: " + title), 1)
                self.assertEqual(context_count(other, "updated: " + title), 0)
                # Provider may replay the preceding turn's notice in history. No second copy.
                self.assertLessEqual(context_count(reader, "updated: " + title), 1)
            pages = [app.tool(writer, 'wiki_create', title=uuid4().hex, text='batch alpha beta')
                     for _ in range(2)]
            listing = app.tool(reader, 'wiki_list')
            pending = app.tool(reader, 'wiki_list', format='changes')
            self.assertIsNone(pending['review_version'])
            self.assertEqual([r['ref'] for r in pending['items']], [r['ref'] for r in listing])
            self.assertTrue(all(r['change']=='unreviewed' for r in pending['items']))
            start = app.tool(reader, 'wiki_list', limit=1)
            rest = app.tool(reader, 'wiki_list', cursor=start['next_cursor'])
            self.assertIsNone(rest['next_cursor'])
            self.assertEqual(start['items'] + rest['items'], listing)
            self.assertTrue({p['title'] for p in pages}.issubset(row['title'] for row in listing))
            hits = provider_tool_turn(app, http, reader, 'wiki_search', {'queries': ['alpha', 'beta']})
            self.assertEqual([hit['matched_queries'] for hit in json.loads(hits)], [['alpha', 'beta']] * 2)
            best = provider_tool_turn(app, http, reader, 'wiki_search',
                                      {'queries': ['alpha', pages[1]['title']], 'format': 'refs', 'limit': 1})
            self.assertEqual(json.loads(best), [pages[1]['ref']])
            only = provider_tool_turn(app, http, reader, 'wiki_search',
                                      {'query': 'alpha', 'refs': ['INDEX.md', pages[1]['ref']], 'format': 'refs'})
            self.assertEqual(json.loads(only), [pages[1]['ref']])
            provider_tool_turn(app, http, reader, 'wiki_read', {'refs': [p['ref'] for p in pages]})
            for page in pages:
                app.tool(writer, 'wiki_edit', ref=page['ref'], before='alpha', after='gamma')
            for page in pages:
                self.assertEqual(context_count(reader, 'updated: ' + page['title']), 1)
                self.assertEqual(context_count(other, 'updated: ' + page['title']), 0)
            headline = 'index change ' + uuid4().hex
            app.tool(writer, 'wiki_edit', ref='objects/index', before='', after=headline)
            for thread in (other, reader):
                self.assertEqual(context_count(thread, headline), 1)
                self.assertLessEqual(context_count(thread, headline), 1)
            page = app.tool(writer, 'wiki_create', text='alpha beta')
            batch = provider_tool_turn(app, http, reader, 'wiki_edit', {'ref':page['ref'], 'edits':[
                {'before':'alpha','after':'beta'}, {'before':'beta','after':'alpha'}]})
            self.assertEqual(json.loads(batch)['revision'], 2)
            self.assertEqual(json.loads(app.tool(writer,'wiki_read',ref=page['ref']))['text'], 'beta alpha')
            # Probe new object-shaped contracts through the actual host tool boundary.
            manifest = {"operations": [
                {"op": "create", "text": "Preview only"},
                {"op": "edit", "ref": page["ref"], "before": "beta", "after": "other"},
            ], "dry_run": True, "expected_revision": {page["ref"]: 2}}
            preview = app.tool(writer, "wiki_batch", **manifest)
            self.assertTrue(preview["ok"])
            self.assertFalse(preview["committed"])
            self.assertIn("+other", preview["items"][1]["diff"])
            grouped = app.tool(reader, "wiki_search", queries=["beta", "alpha"], format="grouped", limit=1)
            self.assertEqual([len(group["hits"]) for group in grouped["groups"]], [1, 1])
            brief = app.tool(reader, "wiki_search", queries=["beta", "alpha"], format="passages", limit=1)
            self.assertEqual([g["hits"][0]["match_ref"] for g in brief["groups"]],
                             [g["hits"][0]["match_ref"] for g in grouped["groups"]])
            chunk = json.loads(app.tool(reader, "wiki_read", ref=page["ref"], max_chars=4))
            self.assertEqual(chunk["text"], "beta")
            self.assertTrue(chunk["next_cursor"])
            hit = app.tool(reader, 'wiki_search', query='AMBER-419', session=session)
            self.assertTrue(hit)
            self.assertIn(old, app.tool(reader, 'wiki_read', ref=receipt['source_path'], session=session))
            app.tool(writer, 'wiki_create', kind="source", text=new)
            self.assertTrue(app.tool(reader, 'wiki_search', query='B711', session=session))
            app.tool(writer, 'wiki_create', project='payments', kind='source', text='Shared revision V82.')
            app.request('thread/compact/start', {'threadId':reader})
            app.wait_for_turn()
            app.turn(reader)
            self.assertIn(new, prompts[-1][-1])
            self.assertIn("Shared revision V82.", prompts[-1][-1])
            self.assertTrue(app.tool(reader, 'wiki_search', query='B711', session=session))

            marker = 'Turn-level marker: ' + uuid4().hex
            write_thread = app.request('thread/start', {'cwd': str(project)})['thread']['id']
            written = provider_tool_turn(app, http, write_thread, 'wiki_create', {'kind':'source', 'text': marker})
            self.assertNotIn(marker, json.dumps(http.turn_requests[0]['input']))
            receipt = json.loads(written)
            self.assertTrue(receipt['created'])

            read_thread = app.request('thread/start', {'cwd': str(project)})['thread']['id']
            self.assertNotEqual(write_thread, read_thread)
            read = provider_tool_turn(app, http, read_thread, 'wiki_read', {'ref': receipt['source_path']})
            opening = http.turn_requests[0]['input']
            self.assertTrue(any(marker in part.get('text', '') for item in opening
                                if item.get('role') == 'developer' for part in item['content']))
            self.assertFalse(any(item.get('type') == 'function_call_output' for item in opening))
            self.assertEqual(read, marker)

            # Inspect the actual provider input. The auto-preview has only the title.
            proof = app.tool(writer, 'wiki_create', title='Transport', text='Quartz dispatch ID is QZ47.')
            (project / '.wiki-notes.json').write_text(json.dumps({'focus_chars': 600, 'max_title_chars': 5}))
            question_thread = app.request('thread/start', {'cwd': str(project)})['thread']['id']
            http.turn_requests.clear()
            http.trace_turn = True
            app.turn(question_thread, 'Which ID applies to Quartz dispatch?')
            http.trace_turn = False
            delivered = [p['text'] for m in http.turn_requests[-1]['input'] if m.get('role') == 'developer'
                         for p in m['content'] if 'QZ47' in p.get('text','')]
            self.assertEqual(len(delivered), 1)
            self.assertIn(proof['ref'].split('/')[-1]+'#L1', delivered[0])
            self.assertIn('Tran…', delivered[0])
            self.assertNotIn('Transport', delivered[0])


if __name__ == '__main__':
    unittest.main()
