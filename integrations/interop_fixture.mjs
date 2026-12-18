// Only host registration and the synthetic user turn are fixtures. The registered
// callbacks, Python subprocesses, archive, links, and pinned views are production code.
import { readFileSync } from "node:fs";
import { createPlugin } from "./opencode/adapter.mjs";
import piExtension from "./pi/index.js";

const input = JSON.parse(readFileSync(0, "utf8"));
const cwd = process.cwd();

async function openCode() {
  const hooks = new Map();
  const tools = new Map();
  const sessionID = input.action === "ingest" ? "writer" : "new-reader";
  await createPlugin(process.env.WIKI_MEMORY_PYTHON).setup({
    event: { subscribe: async function* () {} },
    session: {
      get: async () => ({ location: { directory: cwd } }),
      hook: async (name, handler) => hooks.set(name, handler),
    },
    tool: { transform: async register => register({ add: spec => tools.set(spec.name, spec) }) },
  });
  if (input.action === "ingest") {
    const tool = tools.get("wiki_create");
    return JSON.parse((await tool.execute({ kind: "source", text: input.source }, { sessionID })).content);
  }
  if (["read", "search"].includes(input.action)) {
    return (await tools.get("wiki_" + input.action).execute(input.args, { sessionID })).content;
  }
  const context = {
    sessionID, system: [],
    messages: [{ id: "question", role: "user", content: [{ type: "text", text: input.prompt }] }],
  };
  await hooks.get("context")(context);
  const index = context.system.map(block => block.text).join("\n");
  return input.action === "index_only" ? { index } : index;
}

async function pi() {
  const hooks = new Map();
  const tools = new Map();
  piExtension({
    on: (name, handler) => hooks.set(name, handler),
    registerTool: spec => tools.set(spec.name, spec),
  });
  const ctx = { cwd, sessionManager: { getSessionId: () => "transfer" } };
  if (["read", "search"].includes(input.action)) {
    return (await tools.get("wiki_" + input.action).execute(input.action, input.args, undefined, undefined, ctx)).content;
  }
  const prompt = input.prompt ?? "核对工作台告警阈值，记录复核结果。";
  await hooks.get("before_agent_start")?.({ prompt }, ctx);
  const { messages } = await hooks.get("context")({ messages: [{ role: "user", content: prompt }] }, ctx);
  const index = messages.find(m => m.role === "custom" && m.customType === "wiki-notes-index").content;
  if (input.action === "index_only") return { index };
  async function execute(name, args) {
    const result = await tools.get(name).execute("test-call", args, undefined, undefined, ctx);
    return result.content[0].text;
  }
  const original = await execute("wiki_read", { ref: input.ref });
  const receipt = JSON.parse(await execute("wiki_create", { kind: "source", text: input.source }));
  return { index, original, receipt };
}

console.log(JSON.stringify(await (input.host === "pi" ? pi() : openCode())));
