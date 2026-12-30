// Exercise the installed package with the real Pi CLI, ExtensionRunner and message converter.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

if (!process.argv[2]) throw new Error("Usage: node test-pi.mjs <directory containing a Pi SDK installation>");
const sdkFile = path.resolve(process.argv[2], "node_modules", "@earendil-works", "pi-coding-agent", "dist", "index.js");
const cli = path.join(path.dirname(sdkFile), "bundle", "cli.js");
const extensionDir = fileURLToPath(new URL(".", import.meta.url));
const temp = await mkdtemp(path.join(tmpdir(), "wiki-pi "));
try {
  const agentDir = path.join(temp, "pi settings");
  process.env.PI_CODING_AGENT_DIR = agentDir;
  process.env.WIKI_NOTES_STORE = path.join(temp, "memory");
  process.env.WIKI_NOTES_PROJECT = "";
  process.env.PI_OFFLINE = "1";
  const projects = [path.join(temp, "project A"), path.join(temp, "project B")];
  for (const project of projects) {
    await mkdir(project);
    execFileSync("git", ["init", "-q", project]);
  }
  const { DefaultResourceLoader, ExtensionRunner, SessionManager, SettingsManager, convertToLlm, wrapRegisteredTools } =
    await import(pathToFileURL(sdkFile));
  function install(cwd, configDir, flags = []) {
    execFileSync(process.execPath, [cli, "install", ...flags, extensionDir], {
      cwd,
      env: { PATH: process.env.PATH, HOME: temp, PI_CODING_AGENT_DIR: configDir, PI_OFFLINE: "1" },
    });
  }
  install(projects[0], agentDir);

  async function open(project, prompt) {
    const loader = new DefaultResourceLoader({ cwd: project, agentDir });
    await loader.reload();
    const { extensions, runtime, errors } = loader.getExtensions();
    assert.deepEqual(errors, []);
    const session = SessionManager.inMemory(project);
    const runner = new ExtensionRunner(extensions, runtime, project, session, undefined);
    const errorsSeen = [];
    runner.onError(error => errorsSeen.push(error));
    await runner.emit({ type: "session_start", reason: "startup" });
    await runner.emitBeforeAgentStart({ messageType: "user", prompt }, { cwd: project });
    session.appendMessage({ role: "user", content: prompt, timestamp: Date.now() });
    const tools = wrapRegisteredTools(runner.getAllRegisteredTools(), runner);
    const names = tools.map(tool => tool.name).filter(name => name.startsWith("wiki_")).sort();
    assert.deepEqual(names, ["wiki_batch", "wiki_check", "wiki_create", "wiki_delete", "wiki_edit", "wiki_list", "wiki_read", "wiki_search"]);
    return {
      runner, session,
      rawTool: (name, args) => tools.find(tool => tool.name === name).execute("test-call", args),
      async tool(name, args = {}) {
        const result = await tools.find(tool => tool.name === name).execute("test-call", args);
        return result.content[0].text;
      },
      async view() {
        const messages = await runner.emitContext(session.buildSessionContext().messages);
        assert.deepEqual(errorsSeen, []);
        const copies = messages.filter(m => m.role === "custom" && m.customType === "wiki-notes-index");
        assert.equal(copies.length, 1);
        assert.equal((await runner.emitContext(messages)).filter(m => m.customType === "wiki-notes-index").length, 1);
        assert.equal(session.getEntries().some(e => e.message?.customType === "wiki-notes-index"), false);
        const sent = convertToLlm(messages).find(m =>
          m.role === "user" && Array.isArray(m.content) && m.content.some(b => b.text === copies[0].content));
        assert.ok(sent, "Pi includes the index in the actual model message representation");
        assert.ok(!copies[0].content.includes(process.env.WIKI_NOTES_STORE));
        return copies[0].content;
      },
    };
  }

  const question = "Which markers are recorded?";
  const author = await open(projects[0], question);
  const page = JSON.parse(await author.tool("wiki_create", {text:"alpha beta"}));
  await author.tool("wiki_edit", {ref:page.ref, edits:[
    {before:"alpha", after:"beta"}, {before:"beta", after:"alpha"}]});
  assert.equal(JSON.parse(await author.tool("wiki_read", {ref:page.ref})).text, "beta alpha");
  const write = await author.rawTool("wiki_batch", {
    expected_revision: { [page.ref]: 2 }, dry_run: true,
    operations: [{ op: "edit", ref: page.ref, before: "beta", after: "other" }, { op: "create", text: "New" }],
  });
  assert.equal(write.details.ok, true);
  assert.equal(write.details.committed, false);
  assert.match(write.details.items[0].diff, /other/);
  const grouped = await author.rawTool("wiki_search", { format:"grouped", queries:["beta","alpha"], limit:1 });
  assert.deepEqual(grouped.details.groups.map(g => g.hits[0].ref), [page.ref, page.ref]);
  const brief = await author.rawTool("wiki_search", { format:"passages", queries:["beta","alpha"], limit:1 });
  assert.deepEqual(brief.details.groups.map(g => g.hits[0].match_ref),
    grouped.details.groups.map(g => g.hits[0].match_ref));
  const ranked = await author.rawTool("wiki_search", {query:"where is alpha", match:"terms"});
  assert.equal(ranked.details.groups[0].hits[0].match_ref, page.ref + "#L1");
  const pooled = await author.rawTool("wiki_read", { refs: [page.ref, page.ref], total_chars: 5, format: "report" });
  assert.deepEqual(pooled.details.items.map(r => r.text), ["bet", "be"]);
  const jumped = await author.rawTool("wiki_read", { ref:page.ref, char_offset:5, expected_revision:2 });
  assert.equal(jumped.details.items[0].text, "alpha");
  const short = await author.rawTool("wiki_read", { ref:page.ref, max_title_chars:3 });
  assert.equal(short.details.items[0].title, "Un…");
  assert.equal(short.details.items[0].text, "beta alpha");
  const window = await author.rawTool("wiki_read", { ref:page.ref, max_chars:4 });
  assert.equal(window.details.items[0].text, "beta");
  assert.ok(window.details.items[0].next_cursor);
  const source = "The original 标记 is marble-8317.";
  const receipt = JSON.parse(await author.tool("wiki_create", { kind: "source", text: source }));
  const reader = await open(projects[0], question);
  assert.notEqual(author.session.getSessionId(), reader.session.getSessionId());
  assert.match(await reader.view(), /marble-8317/);
  assert.equal(await reader.tool("wiki_read", { ref: receipt.source_path }), source);
  assert.ok(JSON.parse(await reader.tool("wiki_list", {format:"refs"})).includes(receipt.source_path));
  assert.match(await reader.tool("wiki_search", { query: "标记" }), /marble-8317/);

  const png = "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGN4ZyxIEmIY1TCqYfhqAACLizIQZbQGJAAAAABJRU5ErkJggg==";
  await writeFile(path.join(projects[0], "preview.png"), Buffer.from(png, "base64"));
  const media = JSON.parse(await author.tool("wiki_create", {attachment_path:"preview.png"}));
  const imageRead = await reader.rawTool("wiki_read", {ref:media.ref});
  assert.deepEqual(imageRead.content[1], {type:"image", mimeType:"image/png", data:png});
  const directory = JSON.parse(await reader.tool("wiki_list"));
  const firstPage = JSON.parse(await reader.tool("wiki_list", {limit: 1}));
  const rest = JSON.parse(await reader.tool("wiki_list", {cursor: firstPage.next_cursor}));
  assert.equal(rest.next_cursor, null);
  assert.deepEqual([...firstPage.items, ...rest.items], directory);
  assert.equal(directory.find(row => row.ref === media.ref).title, "preview.png");
  const hits = JSON.parse(await reader.tool("wiki_search", {queries:["beta", "alpha"]}));
  assert.deepEqual(hits.find(hit => hit.ref === page.ref).matched_queries, ["beta", "alpha"]);
  const best = await reader.tool("wiki_search", {queries:["marble-8317", "beta", "alpha"], format:"refs", limit:1});
  assert.deepEqual(JSON.parse(best), [page.ref]);
  const report = await reader.rawTool("wiki_read", {
    format:"report", refs:[{ref:page.ref, max_chars:4}, "objects/missing", media.ref]});
  assert.deepEqual(JSON.parse(report.content[0].text), report.details);
  assert.equal(report.details.items[0].text, "beta");
  assert.equal(report.details.items[1].ok, false);
  assert.equal(report.details.items[2].attachment_number, 1);
  assert.deepEqual(report.content[1], imageRead.content[1]);
  const batch = await reader.rawTool("wiki_read", {refs:["INDEX.md", page.ref, media.ref]});
  assert.deepEqual(JSON.parse(batch.content[0].text).preview, directory.slice(1).reverse().map(row => row.title));
  assert.equal(JSON.parse(batch.content[1].text).text, "beta alpha");
  assert.deepEqual(batch.content.at(-1), imageRead.content[1]);
  await author.tool("wiki_edit", {ref:media.ref, field:"description", before:"", after:"diagram"});
  assert.ok((await reader.view()).includes("updated: preview.png"));

  await author.tool("wiki_create", { kind: "source", text: "The secondary marker is coral-9428." });
  assert.match(await reader.view(), /coral-9428/);
  const id = reader.session.appendCompaction("Synthetic summary", null, 1500);
  await reader.runner.emit({ type: "session_compact", compactionEntry: reader.session.getEntry(id),
    reason: "manual", fromExtension: false, willRetry: false });
  assert.match(await reader.view(), /coral-9428/);

  await author.tool("wiki_create", { kind: "source", text: "The final marker is cobalt-5307." });
  assert.match(await (await open(projects[0], question)).view(), /cobalt-5307/);

  const bill = JSON.parse(await author.tool("wiki_create", { kind:"source", title:"Signed rule", text:"cost 41" }));
  const rule = JSON.parse(await author.tool("wiki_create", { text:"price [[" + bill.ref + "#L1]]" }));
  const impact = await reader.rawTool("wiki_check", {refs:[bill.ref, rule.ref], impact_depth:2});
  assert.equal(impact.details.items[0].impacted[0].ref, rule.ref);
  assert.deepEqual(impact.details.items[1].impacted, []);
  for (const options of [{}, {backlinks_only:true}, {impact_depth:1}]) {
    const refs = [bill.ref, "objects/missing", bill.ref];
    const checked = await reader.rawTool("wiki_check", {refs, ...options});
    assert.deepEqual(checked.details.items.map(row => row.ok), [true, false, true]);
    assert.deepEqual(JSON.parse(checked.content[0].text), checked.details);
  }
  const nav = JSON.parse(await author.tool("wiki_create", {text:"routing [[" + rule.ref + "]]"}));
  const chain = await reader.rawTool("wiki_search", {ref:nav.ref, query:"routing", format:"passages", linked_chars:300, link_depth:2});
  assert.deepEqual(chain.details.groups[0].hits[0].linked.map(e=>e.depth), [1, 2]);
  assert.equal(chain.details.groups[0].hits[0].linked[1].text, "cost 41");
  const price = await reader.rawTool("wiki_search", { query:"price", ref:rule.ref, format:"grouped", linked_chars:100 });
  assert.equal(price.details.groups[0].hits[0].linked[0].text, "cost 41");
  await author.tool("wiki_edit", {ref:bill.ref, before:"41", after:"45"});
  assert.match(await reader.view(), /updated: Signed rule/);
  const stale = await reader.rawTool("wiki_batch", {operations:[
    {op:"check_revision", ref:bill.ref, expected_revision:1},
    {op:"create", text:"outdated price"}]});
  assert.equal(stale.details.committed, false);
  assert.equal(stale.details.items[0].revision, 2);
  assert.equal(stale.details.items[1].error, "rolled_back");
  const confirmed = await reader.rawTool("wiki_batch", {operations:[{op:"confirm_citation", ref:rule.ref,
    target:bill.ref+"#L1", expected_revision:1, target_revision:2}]});
  assert.equal(confirmed.details.committed, true);
  assert.equal(JSON.parse(await reader.tool("wiki_read", {ref:rule.ref, linked_chars:100})).linked[0].text, "cost 45");

  const shared = JSON.parse(await author.tool("wiki_create", { project: "payments", kind: "source", text: "refund-key-551" }));
  await writeFile(path.join(projects[1], ".wiki-memory.json"), JSON.stringify({ shared_projects: { payments: "Refund protocol" } }));
  const isolated = await open(projects[1], question);
  assert.doesNotMatch(await isolated.view(), /marble-8317|coral-9428|cobalt-5307/);
  assert.deepEqual(JSON.parse(await isolated.tool("wiki_search", { query: "标记" })), []);
  assert.match(await isolated.view(), /Refund protocol/);
  assert.doesNotMatch(await isolated.view(), /refund-key-551/);
  assert.match(await isolated.tool("wiki_search", { project: "payments", query: "refund-key-551" }), /wiki:\/\/payments/);
  assert.equal(await isolated.tool("wiki_read", { ref: shared.source_ref }), "refund-key-551");
  const repeated = JSON.parse(await author.tool("wiki_create", {text:"# One\nx\n# Two\nx"}));
  await author.tool("wiki_edit", {ref:repeated.ref, edits:[{section:"Two", before:"x", after:"y"}]});
  assert.equal(JSON.parse(await author.tool("wiki_read", {ref:repeated.ref})).text, "# One\nx\n# Two\ny");
  await author.tool("wiki_create", {title:"Rule", text:"The selected trigger is QZ47."});
  const fresh = await open(projects[0], "Which trigger?");
  assert.doesNotMatch(await fresh.view(), /QZ47/);
  await writeFile(path.join(projects[0], ".wiki-notes.json"), JSON.stringify({focus_chars:400}));
  assert.match(await fresh.view(), /QZ47/);
  await rm(path.join(projects[0], ".wiki-notes.json"));
  const localConfig = path.join(temp, "pi local install");
  install(projects[1], localConfig, ["--local"]);
  const localSettings = JSON.parse(await readFile(path.join(projects[1], ".pi", "settings.json"), "utf8"));
  assert.equal(localSettings.packages.length, 1);
  for (const [project, trusted] of [[projects[1], true], [projects[1], false], [projects[0], true]]) {
    const settingsManager = SettingsManager.create(project, localConfig, { projectTrusted: trusted });
    const loader = new DefaultResourceLoader({ cwd: project, agentDir: localConfig, settingsManager });
    await loader.reload();
    const { extensions, errors } = loader.getExtensions();
    assert.deepEqual(errors, []);
    assert.equal(extensions.some(ext => ext.tools.has("wiki_read")), project === projects[1] && trusted);
  }
  console.log("Personal and project Pi CLI installs, SDK load, eight tools, cross-session recall, ephemeral index, compaction refresh and project isolation passed.");
} finally {
  await rm(temp, { recursive: true, force: true });
}
