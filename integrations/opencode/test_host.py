"""Optional end-to-end test for OpenCode v2 (no credentials or inference).

python3 integrations/opencode/test_host.py --binary /path/to/opencode
"""

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from image_fixture import check_read, sample_png
FIRST = 'The laboratory marker is TITANIUM-783.'
SECOND = 'The second marker is MANGANESE-329.'


def system_text(request):
    return '\n'.join(m['content'] for m in request['messages'] if m['role'] == 'system')


class FixtureHandler(BaseHTTPRequestHandler):
    """Native provider protocol fixture. Only emits constant text and named tool calls."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append(data)
        message = data['messages'][-1]
        tools = {t['function']['name'] for t in data.get('tools', [])}
        calls = {
            'fixture-write': ('wiki_create', {'kind':'source', 'text': FIRST}),
            'fixture-upload': ('wiki_create', {'attachment_number':1}),
            'fixture-save-image': ('wiki_create', {'attachment_path':'sample.png'}),
            'fixture-read-image': ('wiki_read', {'ref': getattr(self.server, 'image_ref', '')}),
            'fixture-find': ('wiki_search', {'query': 'TITANIUM-783'}),
            'fixture-batch': ('wiki_batch', {'dry_run': True, 'expected_revision': {'INDEX.md': 1},
                'operations': [{'op': 'create', 'text': 'guide', 'alias': 'g'},
                               {'op': 'edit', 'ref': 'INDEX.md', 'before': '', 'after': '[[{{ref:g}}]]'}]}),
            'fixture-scoped': ('wiki_search', {'query': 'TITANIUM-783', 'format':'grouped',
                                               'refs': ['INDEX.md', 'objects/missing']}),
            'fixture-grouped': ('wiki_search', {'format': 'grouped', 'queries': ['TITANIUM', '783'], 'limit': 1}),
            'fixture-compact': ('wiki_list', {}),
            'fixture-changes': ('wiki_list', {'format':'changes'}),
        }
        content = message['content']
        if isinstance(content, list):
            content = next((p['text'] for p in content if p.get('type') == 'text' and p['text'] in calls), '')
        scheduled = message['role'] == 'user' and content.startswith('Run the scheduled wiki-notes gardener')
        tool = ('wiki_search', {'query': 'TITANIUM-783'}) if scheduled else (
            calls.get(content) if message['role'] == 'user' else None)
        if tool and 'execute' in tools:
            if message['content'] == 'fixture-compact':
                # While this real model step is in flight, queue an actual compaction.
                if not self.server.paused.is_set():
                    self.server.paused.set()
                    assert self.server.release.wait(timeout=15), 'compaction was not queued'
                else:
                    tool = None
        else:
            tool = None
        if tool:
            operation, arguments = tool
            name = 'execute'
            code = f'return await tools.{operation}({json.dumps(arguments)})'
            if scheduled and self.server.simulate_conflict:
                code = ('await tools.wiki_search({query:"TITANIUM-783"}); '
                        'try { await tools.wiki_edit({ref:"objects/index",before:"missing",after:"new"}) } '
                        'catch (_) {} return "done"')
            args = {'code': code}
            call = {'index': 0, 'id': 'call_fixture', 'type': 'function',
                    'function': {'name': name, 'arguments': json.dumps(args)}}
            delta, finish = {'role': 'assistant', 'tool_calls': [call]}, 'tool_calls'
        else:
            response = 'Fixture completed.'
            if message['role'] == 'user' and '<template>' in str(message.get('content', '')):
                # Give the real host a valid checkpoint so it actually discards its old window.
                response = ('## Objective\n- Continue the fixture.\n\n## Requirements\n- (none)\n\n'
                            '## Decisions\n- (none)\n\n## Work State\n### Completed\n- Search.\n'
                            '### Active\n- List.\n### Blocked\n- (none)\n\n## Next Move\n1. Finish.\n\n'
                            '## Relevant Files\n- (none)\n\n## Important Context\n- (none)')
            delta, finish = {'role': 'assistant', 'content': response}, 'stop'
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for part, reason in [(delta, None), ({}, finish)]:
            event = {'id': 'fixture', 'object': 'chat.completion.chunk', 'created': 1,
                     'model': 'fixture', 'choices': [{'index': 0, 'delta': part, 'finish_reason': reason}]}
            self.wfile.write(b'data: ' + json.dumps(event).encode() + b'\n\n')
        self.wfile.write(b'data: [DONE]\n\n')


def verify(binary):
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as cleanup:
        root = Path(tmp)
        project = root / 'project with spaces'
        project.mkdir()
        env = {'HOME': str(root), 'PATH': os.defpath, 'WIKI_MEMORY_PYTHON': sys.executable,
               'WIKI_MEMORY_STORE': str(root / 'wiki'), 'OPENCODE_PASSWORD': 'offline-test',
               'OPENCODE_DISABLE_AUTOUPDATE': 'true'}
        for directory in ['DATA', 'CONFIG', 'CACHE', 'STATE']:
            env['XDG_' + directory + '_HOME'] = str(root / directory.lower())
        for name, value in [('HTTP_PROXY', 'http://127.0.0.1:1'), ('HTTPS_PROXY', 'http://127.0.0.1:1'),
                            ('NO_PROXY', '127.0.0.1,localhost')]:
            env[name] = env[name.lower()] = value
        env['XDG_RUNTIME_DIR'] = str(root / 'runtime')
        (root / 'runtime').mkdir(mode=0o700)
        stub = ThreadingHTTPServer(('127.0.0.1', 0), FixtureHandler)
        stub.requests = []
        stub.paused = threading.Event()
        stub.release = threading.Event()
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        cleanup.callback(stub.server_close)
        cleanup.callback(stub.shutdown)
        cleanup.callback(stub.release.set)

        endpoint = f'http://127.0.0.1:{stub.server_port}/v1'
        provider = {'package': '@opencode/ai/providers/openai-compatible', 'name': 'Fixture',
                    'settings': {'baseURL': endpoint, 'apiKey': 'offline-test'}, 'models': {'replay': {}}}
        (project / 'opencode.json').write_text(json.dumps({'model': 'fixture/replay', 'providers': {'fixture': provider}}))
        subprocess.run([sys.executable, str(HERE / 'install.py'), '--project', str(project)], check=True, capture_output=True)
        server = subprocess.Popen([binary, 'serve', '--hostname', '127.0.0.1', '--port', '0'], cwd=project,
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop():
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
            server.stdout.close()

        cleanup.callback(stop)
        line = server.stdout.readline()
        assert line.startswith('server listening on http://127.0.0.1:'), 'server did not bind loopback'
        cli = [binary, '--server', line.split()[-1]]

        def invoke(*args):
            return subprocess.run([*cli, *args], cwd=project, env=env, capture_output=True,
                                  text=True, timeout=20, check=True).stdout

        run = ['run', '--auto', '--title', 'Fixture', '--format', 'json', '--model', 'fixture/replay']

        def session(output):
            rows = [json.loads(line) for line in output.splitlines() if line.startswith('{')]
            assert rows and rows[-1]['type'] == 'step_finish', rows
            return rows[0]['sessionID']

        writer = session(invoke(*run, 'fixture-write'))
        offset = len(stub.requests)
        reader = session(invoke(*run, 'fixture-find'))
        assert writer != reader
        assert FIRST in system_text(stub.requests[offset]), 'first dispatch of second session omitted stored source'
        assert any(FIRST in m['content'] for q in stub.requests[offset:] for m in q['messages'] if m['role'] == 'tool')
        print('PASS real tool write, new-session index and literal search')

        for name, keys in (('fixture-batch', ('committed', 'diff')), ('fixture-grouped', ('groups', 'line_range'))):
            offset = len(stub.requests)
            session(invoke(*run, name))
            outputs = [m['content'] for q in stub.requests[offset:] for m in q['messages'] if m['role'] == 'tool']
            assert all(key in str(outputs) for key in keys), outputs
        offset = len(stub.requests)
        session(invoke(*run, 'fixture-scoped'))
        outputs = [m['content'] for q in stub.requests[offset:] for m in q['messages'] if m['role'] == 'tool']
        assert 'groups' in str(outputs) and 'match_ref' not in str(outputs), outputs
        print('PASS batch preview, grouped and scoped search in Code Mode')

        # Use the installed project's ordinary Code Mode, including a script that hides its editor result.
        worker = [sys.executable, '-B', str(HERE.parent/'gardener.py'), '--project', str(project),
                  '--host', 'opencode', '--executable', str(binary), '--model', 'fixture/replay']
        # Keep this test on the existing loopback OpenCode server.
        worker_env = {**env, 'OPENCODE_SERVER': line.split()[-1]}
        stub.simulate_conflict = True
        failed = subprocess.run(worker, cwd=project, env=worker_env, capture_output=True, text=True, timeout=30)
        assert failed.returncode and 'unresolved write' in failed.stderr, (failed.stdout, failed.stderr)
        stub.simulate_conflict = False
        done = subprocess.run(worker, cwd=project, env=worker_env, capture_output=True, text=True, timeout=30)
        assert done.returncode == 0 and 'review completed' in done.stdout, (done.stdout, done.stderr)
        offset = len(stub.requests)
        assert 'unchanged' in subprocess.check_output(worker, cwd=project, env=worker_env, text=True, timeout=30)
        assert len(stub.requests) == offset
        print('PASS scheduled OpenCode Code Mode, hidden conflict, successful retry and unchanged tick')

        for seed in (7, 31):
            original_png = sample_png(seed)
            path = project / "sample.png"
            path.write_bytes(original_png)
            start = len(stub.requests)
            image_writer = session(invoke(*run, '--file', str(path), 'fixture-upload') if seed == 31
                                   else invoke(*run, 'fixture-save-image'))
            tools = [m['content'] for req in stub.requests[start:] for m in req['messages'] if m['role'] == 'tool']
            refs = set(re.findall(r'wiki://[^/" ]+/objects/[a-f0-9]{32}', str(tools)))
            assert len(refs) == 1, tools
            stub.image_ref, = refs
            path.unlink()
            start = len(stub.requests)
            image_reader = session(invoke(*run, 'fixture-read-image'))
            assert image_writer != image_reader
            check_read(stub.requests[start:], original_png)
        print("PASS two cross-session PNGs reached the OpenCode provider as native images")
        offset = len(stub.requests)
        session(invoke(*run, "fixture-changes"))
        changes = [m["content"] for req in stub.requests[offset:] for m in req["messages"]
                   if m["role"] == "tool"]
        assert all(k in str(changes) for k in ("review_version", "added", stub.image_ref))
        assert "unreviewed" not in str(changes)
        print("PASS OpenCode found post-review attachments")

        for filename in ("tone.wav","red.mp4"):
            proc = subprocess.run([sys.executable, str(HERE.parent/"bridge.py"), "--project-dir", str(project)],
                input=json.dumps({"op":"create","attachment_path":str(HERE.parent/"fixtures"/filename)}),
                text=True,env=env,capture_output=True,check=True)
            stub.image_ref = json.loads(proc.stdout)["result"]["ref"]
            start = len(stub.requests)
            session(invoke(*run, "fixture-read-image"))
            observed = stub.requests[start:]
            assert len(observed) == 2, (filename,len(observed))
            tool_text = [m["content"] for m in observed[1]["messages"] if m["role"]=="tool"]
            assert "file-returned-to-host" in str(tool_text)
            assert filename in str(tool_text)
        active = subprocess.Popen([*cli, *run, '--session', reader, 'fixture-compact'], cwd=project,
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            assert stub.paused.wait(timeout=15), 'fixture did not reach primary dispatch'
            assert SECOND not in system_text(stub.requests[-1])
            update = json.dumps({'op': 'ingest', 'source': SECOND}) + '\n'
            receipt = subprocess.run([sys.executable, str(HERE.parent / 'bridge.py'), '--project-dir', str(project)],
                                     env=env, input=update, text=True, capture_output=True, check=True)
            assert json.loads(receipt.stdout)['ok']
            invoke('api', 'session.compact', '--param', 'sessionID=' + reader, '--data', '{}')
            offset = len(stub.requests)
            stub.release.set()
            out, _ = active.communicate(timeout=20)
            assert active.returncode == 0 and session(out) == reader
        finally:
            stub.release.set()
            if active.poll() is None:
                active.kill()
            active.communicate()
        invoke('api', 'experimental.session.wait', '--param', 'sessionID=' + reader)
        after = stub.requests[offset:]
        assert any('<template>' in str(q['messages'][-1].get('content', '')) for q in after), 'compaction request missing'
        restored = after[-1]
        assert '<conversation-checkpoint>' in str(restored['messages'][1]['content']), 'checkpoint was not restored'
        assert SECOND in system_text(restored), 'same-turn post-compaction refresh missing'
        print('PASS concurrent observation becomes visible after compaction, in the same turn')
        proc = subprocess.run([sys.executable, str(HERE.parent / "bridge.py"), "--project-dir", str(project)],
            input=json.dumps(dict(op="create", title="Transport", text="Find fixture ID QZ47.")),
            text=True, env=env, capture_output=True, check=True)
        ref = json.loads(proc.stdout)["result"]["ref"].split("/")[-1]
        (project / ".wiki-notes.json").write_text(json.dumps(dict(focus_chars=600, max_title_chars=5)))
        start = len(stub.requests)
        session(invoke(*run, 'fixture-find'))
        entry = system_text(stub.requests[start])
        assert "QZ47" in entry and ref+"#L1" in entry
        assert "Tran…" in entry and "Transport" not in entry
        print("PASS OpenCode provider received bounded task evidence and line reference")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True, type=Path)
    verify(parser.parse_args().binary.resolve())
