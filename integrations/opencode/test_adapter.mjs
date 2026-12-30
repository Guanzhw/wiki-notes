import assert from "node:assert/strict";
import { mkdtemp, mkdir, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { createPlugin } from "./adapter.mjs";

const python = process.env.WIKI_MEMORY_PYTHON || (process.platform === "win32" ? "python" : "python3");

// The SDK contracts below isolate the precise view boundary. test_host.py additionally
// exercises the real 2.x server with a loopback protocol fixture.
async function host(version, directory) {
  const id = `test-${version}`;
  const tools = {};
  let index, execute, compact;
  if (version === 2) {
    const hooks = {};
    await createPlugin(python).setup({
      session: {
        get: async () => ({ location: { directory } }),
        hook: async (name, fn) => { hooks[name] = fn; },
      },
      event: { subscribe: async function* () {} },
      tool: { transform: async fn => fn({ add: tool => { tools[tool.name] = tool; } }) },
    });
    const event = { sessionID: id, messages: [{ role: "user", id: "m", content: [{ type: "text", text: "Which marker?" }] }], system: [] };
    index = async () => {
      await hooks.context(event);
      assert.equal(event.system.length, 1);
      return event.system[0].text;
    };
    execute = async (name, args) => (await tools[name].execute(args, { sessionID: id })).content;
    compact = () => hooks.compaction?.({ sessionID: id });
  } else {
    const schema = () => ({ optional: schema, int: schema, min: schema, max: schema, strict: schema, describe: schema });
    const tool = Object.assign(spec => spec, { schema: {
      object: schema, array: schema, number: schema, string: schema, record: schema, union: schema, enum: schema, boolean: schema,
    } });
    const hooks = await createPlugin(python, async () => tool).server({ directory });
    const message = { info: { sessionID: id, id: "m", role: "user" }, parts: [{ type: "text", text: "Which marker?" }] };
    index = async () => {
      await hooks["experimental.chat.messages.transform"]({}, { messages: [message] });
      assert.equal(message.parts.length, 2);
      return message.parts[0].text;
    };
    execute = (name, args) => hooks.tool[name].execute(args, { directory, sessionID: id });
    compact = () => hooks["experimental.session.compacting"]?.({ sessionID: id }, { context: [] });
  }
  return { index, execute, compact };
}

function bindStore(t, store) {
  const old = process.env.WIKI_NOTES_STORE;
  const oldProject = process.env.WIKI_NOTES_PROJECT;
  process.env.WIKI_NOTES_STORE = store;
  process.env.WIKI_NOTES_PROJECT = "";
  t.after(() => {
    if (old === undefined) delete process.env.WIKI_NOTES_STORE;
    else process.env.WIKI_NOTES_STORE = old;
    if (oldProject === undefined) delete process.env.WIKI_NOTES_PROJECT;
    else process.env.WIKI_NOTES_PROJECT = oldProject;
  });
}

test("OpenCode installers and current project reads", async t => {
  const root = await mkdtemp(join(tmpdir(), "wiki memory opencode "));
  bindStore(t, join(root, "store"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const installer = fileURLToPath(new URL("./install.py", import.meta.url));
  function install() {
    const proc = spawnSync(python, [installer, "--project", root], { encoding: "utf8" });
    assert.equal(proc.status, 0, proc.stderr);
    return proc.stdout.trim();
  }
  const first = await stat(install(), { bigint: true });
  const second = await stat(install(), { bigint: true });
  assert.equal(first.mtimeNs, second.mtimeNs);
  for (const version of [1, 2]) {
    const directory = join(root, `host-${version}`);
    await mkdir(directory);
    const git = spawnSync("git", ["init", "--quiet", directory], { encoding: "utf8" });
    assert.equal(git.status, 0, git.stderr);
    const api = await host(version, directory);
    const page = JSON.parse(await api.execute("wiki_create", {text:"port=1; url=:1"}));
    await api.execute("wiki_edit", {ref:page.ref, edits:[
      {before:"port=1", after:"port=2"}, {before:"url=:1", after:"url=:2"}]});
    assert.equal(JSON.parse(await api.execute("wiki_read", {ref:page.ref})).text, "port=2; url=:2");
    const preview = JSON.parse(await api.execute("wiki_batch", {
      operations: [{ op: "edit", ref: page.ref, before: "port", after: "host" }, { op: "create", text: "new" }],
      dry_run: true, expected_revision: { [page.ref]: 2 },
    }));
    assert.ok(preview.ok && !preview.committed);
    const groups = JSON.parse(await api.execute("wiki_search", { format:"grouped", queries:["port","url"], limit:1 }));
    assert.deepEqual(groups.groups.map(g => g.hits[0].ref), [page.ref, page.ref]);
    const ranked = JSON.parse(await api.execute("wiki_search", {query:"what port is used", match:"terms"}));
    assert.equal(ranked.groups[0].hits[0].match_ref, page.ref + "#L1");
    const pooled = JSON.parse(await api.execute("wiki_read", { refs: [page.ref, page.ref], total_chars: 5, format: "report" })).items;
    assert.deepEqual(pooled.map(r => r.text), ["por", "po"]);
    const jumped = JSON.parse(await api.execute("wiki_read", { ref:page.ref, char_offset:8, expected_revision:2 }));
    assert.equal(jumped.text, "url=:2");
    const short = JSON.parse(await api.execute("wiki_read", { ref:page.ref, max_title_chars:3 }));
    assert.equal(short.title, "Un…");
    assert.equal(short.text, "port=2; url=:2");
    const chunk = JSON.parse(await api.execute("wiki_read", { ref:page.ref, max_chars:4 }));
    assert.equal(chunk.text, "port");
    assert.ok(chunk.next_cursor);
    const note = "The synthetic marker is ORCHID-42.";
    assert.ok(!(await api.index()).includes(note));
    const stored = JSON.parse(await api.execute("wiki_create", { kind: "source", text: note }));
    assert.ok((await api.index()).includes(note));
    assert.equal(JSON.parse(await api.execute("wiki_search", { query: "ORCHID-42" }))[0].ref, stored.ref);
    await api.compact();
    assert.ok((await api.index()).includes(note));
    assert.ok((await api.execute("wiki_read", { ref: stored.source_path })).includes(note));
    assert.ok(JSON.parse(await api.execute("wiki_list", { format:"refs" })).includes(stored.source_path));
    const shared = JSON.parse(await api.execute("wiki_create", { project: "payments", kind: "source", text: "shared policy" }));
    assert.equal(await api.execute("wiki_read", { ref: shared.source_ref }), "shared policy");
    assert.ok(JSON.parse(await api.execute("wiki_list", { project: "payments", format:"refs" })).includes(shared.source_ref));
    const png = "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGN4ZyxIEmIY1TCqYfhqAACLizIQZbQGJAAAAABJRU5ErkJggg==";
    await writeFile(join(directory, "preview.png"), Buffer.from(png, "base64"));
    const media = JSON.parse(await api.execute("wiki_create", {attachment_path:"preview.png"}));
    const response = await api.execute("wiki_read", {ref:media.ref});
    if (version === 2) assert.equal(response[1].uri, "data:image/png;base64," + png);
    else assert.equal(JSON.parse(response).representation, "description");
    const listing = JSON.parse(await api.execute("wiki_list", {}));
    const firstPage = JSON.parse(await api.execute("wiki_list", {limit: 1}));
    const rest = JSON.parse(await api.execute("wiki_list", {cursor: firstPage.next_cursor}));
    assert.equal(rest.next_cursor, null);
    assert.deepEqual([...firstPage.items, ...rest.items], listing);
    assert.equal(listing.filter(row => row.kind === "index").length, 1);
    assert.equal(listing.find(row => row.ref === media.ref).title, "preview.png");
    const hits = JSON.parse(await api.execute("wiki_search", { queries: ["port", "url", "port"] }));
    assert.deepEqual(hits.find(row => row.ref === page.ref).matched_queries, ["port", "url"]);
    const best = await api.execute("wiki_search", { queries: ["ORCHID-42", "port", "url"], format: "refs", limit: 1 });
    assert.deepEqual(JSON.parse(best), [page.ref]);
    const report = await api.execute("wiki_read", {
      format:"report", refs:[{ref:page.ref, max_chars:4}, "objects/missing", media.ref]});
    const rows = JSON.parse(version === 2 ? report[0].text : report).items;
    assert.equal(rows[0].text, "port");
    assert.equal(rows[1].ok, false);
    if (version === 2) {
      assert.equal(rows[2].attachment_number, 1);
      assert.equal(report[1].uri, "data:image/png;base64," + png);
    }
    const batch = await api.execute("wiki_read", { refs: ["INDEX.md", "objects/missing", page.ref, media.ref] });
    const items = version === 2 ? batch.filter(part => part.type === "text").map(part => JSON.parse(part.text)) : JSON.parse(batch);
    assert.deepEqual(items[0].preview, listing.slice(1).reverse().map(row => row.title));
    const repeated = JSON.parse(await api.execute("wiki_create", {text:"# One\nx\n# Two\nx"}));
    await api.execute("wiki_edit", {ref:repeated.ref, edits:[{section:"Two", before:"x", after:"y"}]});
    assert.equal(JSON.parse(await api.execute("wiki_read", {ref:repeated.ref})).text, "# One\nx\n# Two\ny");
    assert.ok(items[1].error);
    assert.equal(items[2].text, "port=2; url=:2");
    if (version === 2) assert.equal(batch.at(-1).uri, "data:image/png;base64," + png);
    else assert.equal(items[3].representation, "description");
    await api.execute("wiki_edit", { ref: "INDEX.md", before: "", after: "Navigate $& here" });
    assert.equal((await api.index()).split("Navigate $& here").length, 2);
    const view = { index: await api.index() };
    assert.ok(view.index.includes(note));
  }
});

test("attachment position preserves bytes and filename across host representations", async () => {
  const {fromMessage} = await import("../object_tools.mjs");
  for (let n = 1; n <= 32; n++) {
    const bytes = Buffer.alloc(n, n);
    const base64 = bytes.toString("base64");
    const mime = n % 2 ? "audio/wav" : "video/mp4";
    const filename = "录制-" + n;
    for (const selected of [
      {type:"file", filename, url:"data:" + mime + ";base64," + base64},
      {type:"media", filename, media:{source:{type:"bytes", mediaType:mime, data:bytes}}},
      {type:"media", filename, media:{source:{type:"base64", mediaType:mime, data:base64}}},
      {type:"image", filename, mimeType:mime, data:base64},
    ]) {
      const parts = [{type:"file",url:"file:///unselected"}, {type:"text",text:"hi"}, selected];
      assert.deepEqual(fromMessage({attachment_number:2}, parts).attachment, {filename,media_type:mime,base64});
      const manifest = fromMessage({operations: [
        {op:"create", attachment_number:2}, {op:"create", attachment_number:3},
      ]}, parts);
      assert.deepEqual(manifest.operations[0].attachment, {filename,media_type:mime,base64});
      assert.ok(manifest.operations[1].attachment_error);
    }
  }
});

test("extensionless host files retain the same image, filename and MIME as inline attachments", async t => {
  const {fromMessage, displayObject} = await import("../object_tools.mjs");
  const {requestMemory} = await import("../node_bridge.mjs");
  const {pathToFileURL} = await import("node:url");
  const project = await mkdtemp(join(tmpdir(), "wiki-notes attachments "));
  bindStore(t, join(project, "library"));
  t.after(() => rm(project, {recursive:true, force:true}));
  for (const mime of ["image/png","image/jpeg"]) {
    const ext = mime.split("/")[1];
    const bytes = Buffer.from("fixture-" + ext);
    const filename = "图-" + ext + "." + ext;
    const path = join(project, "temporary-file");
    await writeFile(path, bytes);
    const parts = [
      {type:"file", filename, mime, url:pathToFileURL(path).href},
      {type:"file", filename, mime, url:"data:" + mime + ";base64," + bytes.toString("base64")},
    ];
    for (const part of parts) {
      const op = fromMessage({op:"create", attachment_number:1}, [part]);
      const asset = await requestMemory(project, op, undefined, python);
      assert.equal(asset.filename, filename);
      assert.equal(asset.media_type, mime);
      const read = await requestMemory(project, {op:"read", ref:asset.ref, delivery:"images"}, undefined, python);
      assert.deepEqual(displayObject(read, true)[1], {type:"image", mimeType:mime, data:bytes.toString("base64")});
    }
  }
});

test("both OpenCode adapters expose linked evidence and the reverse citation", async t => {
  const root = await mkdtemp(join(tmpdir(), "wiki-links-"));
  bindStore(t, join(root, "library"));
  t.after(() => rm(root, { recursive: true, force: true }));
  for (const version of [1, 2]) {
    const project = join(root, String(version));
    const git = spawnSync("git", ["init", "--quiet", project], { encoding: "utf8" });
    assert.equal(git.status, 0, git.stderr);
    const api = await host(version, project);
    const tool = async (name, args) => JSON.parse(await api.execute("wiki_" + name, args));
    const source = await tool("create", { kind:"source", text:"header\nlimit = 615" });
    const guide = await tool("create", { title:"guide", text:"[[" + source.ref + "#L2|source]]" });
    const note = await tool("read", { ref:guide.ref, linked_chars:30, link_depth:2 });
    assert.equal(note.linked[0].text, "limit = 615");
    const reverse = await tool("check", { ref:source.ref, backlinks_only:true });
    assert.equal(reverse.backlinks[0].match_ref, guide.ref + "#L1");
    const impact = await tool("check", {refs:[source.ref, guide.ref], impact_depth:2});
    assert.equal(impact.items[0].impacted[0].match_ref, guide.ref + "#L1");
    assert.deepEqual(impact.items[1].impacted, []);
    for (const options of [{}, {backlinks_only:true}, {impact_depth:1}]) {
      const refs = [source.ref, "objects/missing", source.ref];
      const checked = await tool("check", {refs, ...options});
      assert.deepEqual(checked.items.map(row => row.ok), [true, false, true]);
      assert.deepEqual(checked.items[0], checked.items[2]);
    }
    const hits = await tool("search", { query:"615", format:"grouped", snippet_chars:3 });
    assert.equal(hits.groups[0].hits[0].snippet, "615");
    const brief = await tool("search", { query:"615", format:"passages", snippet_chars:3 });
    assert.equal(brief.groups[0].hits[0].match_ref, hits.groups[0].hits[0].match_ref);
    const bill = await tool("create", { kind:"source", title:"Signed rule", text:"cost 41" });
    const price = await tool("create", { text:"price [[" + bill.ref + "#L1]]" });
    const nav = await tool("create", {text:"routing [[" + price.ref + "]]"});
    const chain = await tool("search", {ref:nav.ref, query:"routing", format:"passages", linked_chars:300, link_depth:2});
    assert.deepEqual(chain.groups[0].hits[0].linked.map(e=>e.depth), [1, 2]);
    assert.equal(chain.groups[0].hits[0].linked[1].text, "cost 41");
    const found = await tool("search", {ref:price.ref, query:"price", format:"grouped", linked_chars:100});
    assert.equal(found.groups[0].hits[0].linked[0].text, "cost 41");
    await tool("edit", {ref:bill.ref, before:"41", after:"45"});
    assert.match(await api.index(), /updated: Signed rule/);
    const stale = await tool("batch", {operations:[
      {op:"check_revision", ref:bill.ref, expected_revision:1},
      {op:"create", text:"outdated price"}]});
    assert.equal(stale.committed, false);
    assert.equal(stale.items[0].revision, 2);
    assert.equal(stale.items[1].error, "rolled_back");
    const commit = await tool("batch", {operations:[{op:"confirm_citation", ref:price.ref,
      target:bill.ref+"#L1", expected_revision:1, target_revision:2}]});
    assert.equal(commit.committed, true);
    assert.equal((await tool("read", {ref:price.ref, linked_chars:100})).linked[0].text, "cost 45");
  }
});

test("both OpenCode adapters use the actual question only for opted-in previews", async t => {
  const root = await mkdtemp(join(tmpdir(), "opencode task "));
  bindStore(t, join(root, "store"));
  t.after(() => rm(root, { recursive:true, force:true }));
  for (const version of [1, 2]) {
    const directory = join(root, String(version));
    await mkdir(directory);
    const api = await host(version, directory);
    await api.execute("wiki_create", {title:"Rule", text:"The marker is QZ47."});
    assert.doesNotMatch(await api.index(), /QZ47/);
    await writeFile(join(directory, ".wiki-notes.json"), JSON.stringify({focus_chars:400}));
    assert.match(await api.index(), /QZ47/);
  }
});
