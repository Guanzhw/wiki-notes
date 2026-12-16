import { properties, requiredFields, displayObject, liveIndex, fromMessage } from "../object_tools.mjs";
import { requestMemory as request } from "../node_bridge.mjs";

const memoryType = "wiki-notes-index";

function session(ctx) {
  return "pi:" + ctx.sessionManager.getSessionId();
}

function latestPrompt(messages) {
  const entry = messages.findLast(message => message.role === "user");
  if (typeof entry?.content === "string") return entry.content;
  return (entry?.content || []).filter(block => block.type === "text").map(block => block.text).join("\n");
}

export default function wikiMemory(pi) {
  const views = new Map();
  function state(ctx) {
    const key = JSON.stringify([ctx.cwd, session(ctx)]);
    if (!views.has(key)) views.set(key, { prompt: undefined, view: undefined });
    return views.get(key);
  }
  function prepare(ctx, messages = []) {
    const current = state(ctx);
    if (!current.view) {
      const prompt = current.prompt ?? latestPrompt(messages);
      current.view = request(ctx.cwd, { op: "prepare", session: session(ctx), prompt }).catch(error => {
        current.view = undefined;
        throw error;
      });
    }
    return current.view;
  }

  pi.on("before_agent_start", (event, ctx) => {
    const current = state(ctx);
    current.prompt = event.prompt;
    current.view = undefined;
  });
  pi.on("session_compact", (_event, ctx) => { state(ctx).view = undefined; });
  pi.on("session_shutdown", (_event, ctx) => {
    views.delete(JSON.stringify([ctx.cwd, session(ctx)]));
  });
  pi.on("context", async (event, ctx) => {
    state(ctx).attachments = event.messages.findLast(m => m.role === "user")?.content;
    const index = await liveIndex(await prepare(ctx, event.messages), state(ctx),
      op => request(ctx.cwd, { ...op, session: session(ctx) }));
    // Pi applies this hook to a request copy. A view never enters the persistent transcript.
    const messages = event.messages.filter(m => m.role !== "custom" || (m.customType !== memoryType && m.customType !== "wiki-memory-index"));
    const memory = { role: "custom", customType: memoryType, content: index, display: false, timestamp: 0 };
    return { messages: [memory, ...messages] };
  });

  const tools = [
    ["create", "Create an editable page (default), archive verbatim text with kind=source, or save an attachment from attachment_path or attachment_number (1-based in latest user message). Optional title, description and project."],
    ["edit", "Edit one field atomically: supply before/after or edits (an array of before/after pairs). Each passage must match uniquely without overlap in the original field."],
    ["search", "Find literal text. Use queries for ranked matches (any term, one hit per ref), or query for a single term.", "query", "Literal search text."],
    ["delete", "Delete a page, attachment or archived source by ref; deleting the editable INDEX clears it.", "ref", "Original source reference."],
    ["read", "Read one ref or an ordered array of refs. INDEX.md has editable text and an automatic directory.", "ref", "Logical link or relative page name."],
    ["list", "List titles, descriptions and refs. Use format=refs for paths only."],
  ];
  for (const [op, description, field, fieldDescription] of tools) {
    pi.registerTool({
      name: "wiki_" + op,
      label: "wiki-notes · " + op,
      description,
      parameters: {
        type: "object", additionalProperties: false,
        properties: {
          ...properties(op),
          project: { type: "string", description: "Optional target project; defaults to current." },
          ...(["list", "read", "search"].includes(op) ? { session: { type: "string", description: "Optional target project snapshot." } } : {}),
          ...(field ? { [field]: { type: "string", description: fieldDescription } } : {}),
        },
        required: requiredFields[op] ?? (field ? [field] : []),
      },
      async execute(_id, args, signal, _onUpdate, ctx) {
        const operation = { op, ...(op === "create" ? fromMessage(args, state(ctx).attachments) : args) };
        if (op === "list") operation.format ??= "details";
        if (op === "read") operation.delivery = "images";

        if (["read", "list", "search"].includes(op)) {
          await prepare(ctx);
          operation.default_session = session(ctx);
        }
        const result = await request(ctx.cwd, operation, signal);
        const items = operation.refs ? result : [result];
        const content = items.flatMap(item => displayObject(item, true) ??
          [{ type: "text", text: typeof item === "string" ? item : JSON.stringify(item) }]);
        return { content, details: {} };
      },
    });
  }
}
