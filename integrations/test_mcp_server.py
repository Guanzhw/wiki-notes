import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


BRIDGE = Path(__file__).with_name("bridge.py").resolve()
TOOLS = {"wiki_batch", "wiki_check", "wiki_create","wiki_edit","wiki_delete", "wiki_list", "wiki_read", "wiki_search"}


def frame(number, method, **params):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if number is not None:
        message["id"] = number
    return json.dumps(message, ensure_ascii=False).encode() + b"\n"


def initialization(version):
    return frame(1, "initialize", protocolVersion=version, capabilities={},
                 clientInfo={"name": "test", "version": "1"})


class StdioTests(unittest.TestCase):
    def test_public_entrypoint_framing_and_tool_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, WIKI_NOTES_STORE=str(Path(tmp) / "store"), WIKI_NOTES_PROJECT="")
            project = Path(tmp) / "explicit project"
            project.mkdir()
            process = subprocess.run(
                [sys.executable, "-B", str(BRIDGE), "mcp", "--project-dir", str(project)], cwd=tmp, env=env,
                input=b"".join([
                    b"{\xff}\n", frame("early", "tools/list"), initialization("future-version"),
                    frame(None, "notifications/initialized"), frame(2, "ping"), frame(3, "tools/list"),
                    frame(4, "tools/call", name="other"), frame(5, "tools/call", name="wiki_read", arguments={}),
                    frame(6, "tools/call", name="wiki_create", arguments={"kind":"source","text": "茶", "project": "other"}),
                    frame(7, "tools/call", name="wiki_create", arguments={"kind":"source","text": "茶杯标为蓝色。"}),
                    frame(8, "tools/call", name="wiki_search", arguments={"query": "蓝色"}),
                    frame(9, "tools/call", name="wiki_search", arguments={"query": 2}),
                ]), capture_output=True, check=True, timeout=15)
            responses = [json.loads(line) for line in process.stdout.splitlines()]
            self.assertEqual([r["id"] for r in responses], [None, "early", 1, 2, 3, 4, 5, 6, 7, 8, 9])
            by_id = {r["id"]: r for r in responses}
            self.assertEqual(by_id[None]["error"]["code"], -32700)
            self.assertIn("error", by_id["early"])
            self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-11-25")
            self.assertEqual(by_id[2]["result"], {})
            self.assertEqual({t["name"] for t in by_id[3]["result"]["tools"]}, TOOLS)
            self.assertEqual(by_id[4]["error"]["code"], -32602)
            self.assertIn("wiki://other/", by_id[6]["result"]["content"][0]["text"])
            for number in (5, 9):
                self.assertTrue(by_id[number]["result"]["isError"])
            self.assertFalse(by_id[7]["result"]["isError"])
            self.assertIn("茶杯标为蓝色。", by_id[8]["result"]["content"][0]["text"])
            self.assertNotIn(str(tmp), str(responses))


@unittest.skipIf(ClientSession is None, "optional MCP Python SDK is unavailable")
class SDKTests(unittest.IsolatedAsyncioTestCase):
    async def test_multiple_clients_live_reads_and_separate_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bindings = {"WIKI_NOTES_STORE": str(root / "private store"), "WIKI_NOTES_PROJECT": ""}
            project = root / "shared"
            unrelated = root / "unrelated"
            for directory in (project, unrelated):
                subprocess.run(["git", "init", "-q", str(directory)], check=True)

            async with AsyncExitStack() as stack:
                async def connect(directory, explicit=True):
                    args = ["-B", str(BRIDGE), "mcp"]
                    if explicit:
                        args += ["--project-dir", str(directory)]
                    server = StdioServerParameters(command=sys.executable, cwd=directory, args=args,
                                                    env=bindings)
                    streams = await stack.enter_async_context(stdio_client(server))
                    client = await stack.enter_async_context(ClientSession(*streams))
                    result = await client.initialize()
                    self.assertEqual(result.model_dump(by_alias=True)["serverInfo"]["name"], "wiki-notes")
                    return client

                first = await connect(project)
                second = await connect(project, explicit=False)
                other = await connect(unrelated)
                self.assertEqual({t.name for t in (await first.list_tools()).tools}, TOOLS)

                async def call(client, name, **args):
                    result = await client.call_tool("wiki_" + name, args)
                    self.assertFalse(result.model_dump(by_alias=True)["isError"], result.content)
                    text = result.content[0].text
                    self.assertNotIn(str(root), text)
                    return text if name == "read" else json.loads(text)

                for size in (1, 2, 4):
                    peer = f"library-{size}"
                    refs = [(await call(first, "create", project=peer, text=str(i), title="sample"))["ref"]
                            for i in range(7)]
                    page = await call(first, "list", project=peer, limit=size)
                    self.assertEqual(page["items"][0]["kind"], "index")
                    if size > 1:
                        await call(second, "delete", ref=refs[size-2])
                    await call(second, "edit", ref=refs[size-1], field="title", before="sample", after="new")
                    rest = []
                    while page["next_cursor"] is not None:
                        page = await call(first, "list", project=peer, limit=size, cursor=page["next_cursor"])
                        rest.extend(page["items"])
                    self.assertEqual(rest[0]["title"], "new")
                    self.assertEqual([r["ref"] for r in rest], refs[size-1:])

                saved = await call(first, "create", kind="source", text="Use port 8317.")
                def host_prepare(session, prompt):
                    req = {"op":"prepare", "session":session, "prompt":prompt}
                    proc = subprocess.run([sys.executable, str(BRIDGE), "--project-dir", str(project)],
                                          input=json.dumps(req), text=True, capture_output=True, check=True,
                                          env={**os.environ, **bindings})
                    return json.loads(proc.stdout)["result"]
                view = host_prepare("reader", "Which port?")
                self.assertIn("8317", view["index"])
                snapshot = view["session"]
                self.assertEqual(await call(second, "read", ref=saved["source_path"], session=snapshot),
                                 "Use port 8317.")

                outputs = await asyncio.gather(call(first, "create", kind="source", text="茶杯改成蓝色。"),
                                               call(second, "create", kind="source", text="Tag: red notebook."))
                self.assertNotEqual(outputs[0]["source_path"], outputs[1]["source_path"])
                self.assertIn("蓝色", str(await call(first, "search", query="蓝色")))
                self.assertIn("red notebook", str(await call(second, "search", query="red notebook")))
                self.assertTrue(await call(first, "search", query="蓝色", session=snapshot))
                self.assertEqual(await call(other, "search", query="8317"), [])
                self.assertIn(saved["source_path"], await call(second, "list", format="refs"))
                independent = host_prepare("another-reader", "Latest?")
                self.assertNotEqual(snapshot, independent["session"])
                self.assertTrue((await call(first, "delete", ref=saved["source_path"]))["deleted"])
                self.assertEqual(await call(second, "search", query="8317"), [])
                self.assertTrue((await second.call_tool("wiki_read", {"ref":saved["source_path"], "session":snapshot})).isError)


if __name__ == "__main__":
    unittest.main()
