import { tools, readReport, displayObject, liveIndex, fromMessage } from "../object_tools.mjs";
import { requestMemory as request } from "../node_bridge.mjs";

const memoryType = "wiki-notes-index";

function session(ctx) {
  return "pi:" + ctx.sessionManager.getSessionId();
}

export default function wikiMemory(pi) {
  const views = new Map();
  function state(ctx) {
    const key = JSON.stringify([ctx.cwd, session(ctx)]);
    if (!views.has(key)) views.set(key, {});
    return views.get(key);
  }
  pi.on("session_shutdown", (_event, ctx) => {
    views.delete(JSON.stringify([ctx.cwd, session(ctx)]));
  });
  pi.on("context", async (event, ctx) => {
    state(ctx).attachments = event.messages.findLast(m => m.role === "user")?.content;
    const index = await liveIndex(state(ctx),
      op => request(ctx.cwd, { ...op, session: session(ctx) }), state(ctx).attachments);
    // Pi applies this hook to a request copy. A view never enters the persistent transcript.
    const messages = event.messages.filter(m => m.role !== "custom" || (m.customType !== memoryType && m.customType !== "wiki-memory-index"));
    const memory = { role: "custom", customType: memoryType, content: index, display: false, timestamp: 0 };
    return { messages: [memory, ...messages] };
  });

  for (const [op, description, parameters] of tools) {
    pi.registerTool({
      name: "wiki_" + op, label: "wiki-notes · " + op, description, parameters,
      async execute(_id, args, signal, _onUpdate, ctx) {
        const operation = { op, ...(["create", "batch"].includes(op) ? fromMessage(args, state(ctx).attachments) : args) };
        if (op === "list") operation.format ??= "details";
        if (op === "read") operation.delivery = "images";

        if (op === "read" || (op === "search" && args.linked_chars)) operation.default_session = session(ctx);
        const result = await request(ctx.cwd, operation, signal);
        if (op === "read" && args.format === "report") {
          return readReport(result, item => displayObject(item, true) ?? []);
        }
        const items = op === "read" && operation.refs ? result : [result];
        const content = items.flatMap(item => displayObject(item, true) ??
          [{ type: "text", text: typeof item === "string" ? item : JSON.stringify(item) }]);
        const details = op === "read" ? { items: items.map(item => {
          if (typeof item === "string") return { ref: args.ref, text: item };
          const { data, page_png, ...row } = item;
          return row;
        }) } : Array.isArray(result) ? { items: result } : result;
        if (op === "list") {
          details.next_cursor ??= null;
          details.has_more = details.next_cursor !== null;
        }
        return { content, details };
      },
    });
  }
}
