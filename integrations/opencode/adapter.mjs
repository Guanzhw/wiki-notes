import { properties, requiredFields, displayObject, liveIndex, fromMessage } from "../object_tools.mjs";
import { requestMemory } from "../node_bridge.mjs";

const tools = [
  ["create", "Create an editable page (default), archive verbatim text with kind=source, or save an attachment from attachment_path or attachment_number (1-based in latest user message). Optional title, description and project."],
  ["edit", "Edit one field atomically: supply before/after or edits (an array of before/after pairs). Each passage must match uniquely without overlap in the original field."],
  ["list", "List titles, descriptions and refs. Use format=refs for paths only."],
  ["delete", "Delete a page, attachment or archived source by ref; deleting the editable INDEX clears it.", "ref"],
  ["read", "Read one ref or an ordered array of refs. INDEX.md has editable text and an automatic directory.", "ref"],
  ["search", "Find literal text with query or queries. Queries rank any match by term coverage, one per ref. Optional limit and format: compact, details (snippets), refs.", "query"],
];

function snapshotFields(name) {
  return ["read", "search", "list"].includes(name) ? { session: { type: "string", description: "Optional target project snapshot." } } : {};
}

function textOf(parts) {
  return (parts || []).filter(part => part.type === "text").map(part => part.text).join("\n");
}

function format(result) {
  return typeof result === "string" ? result : JSON.stringify(result);
}

function fileParts(item) {
  if (item.representation !== "original" || typeof item.data !== "string") {
    return [{ type: "text", text: format(item) }];
  }
  const { data, ...meta } = item;
  if (!meta.media_type.startsWith("image/")) meta.representation = "file-returned-to-host";
  return [{ type: "text", text: JSON.stringify(meta) },
    { type: "file", uri: `data:${meta.media_type};base64,${data}`, mime: meta.media_type, name: meta.filename }];
}

// Keep one pinned view across the model's tool-driven continuations. A new human
// message or compaction starts a fresh view; other sessions keep their snapshots.
function memory(python) {
  const sessions = new Map();
  function prepare(directory, id, task, signal) {
    const old = sessions.get(id);
    const current = task ?? old?.task ?? { id: "", text: "" };
    if (old?.directory === directory && old.task.id === current.id && old.task.text === current.text && old.view) return old.view;
    const entry = { directory, task: current, pending: old?.pending };
    sessions.set(id, entry);
    entry.view = requestMemory(directory, { op: "prepare", session: `opencode:${id}`, prompt: current.text }, signal, python)
      .catch(error => { delete entry.view; throw error; });
    return entry.view;
  }
  return {
    forget: id => sessions.delete(id),
    refresh: id => { const stored = sessions.get(id); if (stored) delete stored.view; },
    async index(directory, id, task) {
      const view = await prepare(directory, id, task);
      const index = await liveIndex(view, sessions.get(id),
        op => requestMemory(directory, { ...op, session: `opencode:${id}` }, undefined, python));
      return `<wiki-notes-project-index>\n${index}\n</wiki-notes-project-index>`;
    },
    async execute(directory, id, name, field, args, signal, fileSupport = false, scheduled = false) {
      const request = { op: name, ...(name === "create" ? fromMessage(args, sessions.get(id)?.task.parts) : args) };
      if (name === "list") request.format ??= "details";
      if (name === "read") request.delivery = fileSupport ? "host-files" : "description";

      if (["read", "list", "search"].includes(name)) {
        await prepare(directory, id, undefined, signal);
        request.default_session = `opencode:${id}`;
      }
      const result = await requestMemory(directory, request, signal, python);
      // Code Mode exposes subcall status even when a script discards the returned object.
      // Give the scheduled worker the native error status and the agent the original conflict.
      if (scheduled && name === "edit" && result?.conflict) throw new Error(format(result));
      if (fileSupport && request.refs) return result.flatMap(fileParts);
      if (fileSupport && result?.representation === "original") return fileParts(result);
      return displayObject(result, false)?.[0].text ?? format(result);
    },
  };
}

export function createPlugin(python, loadV1Tool) {
  return {
    id: "wiki-notes",
    async setup(host) {
      const wiki = memory(python);
      const directory = async id => (await host.session.get({ sessionID: id })).location.directory;
      await host.session.hook("context", async event => {
        const users = event.messages.filter(message => message.role === "user");
        const user = users.at(-1);
        const task = user && { id: user.id || String(users.length), text: textOf(user.content), parts:user.content };
        const index = await wiki.index(await directory(event.sessionID), event.sessionID, task);
        event.system = event.system.filter(part => !/^<wiki-(?:notes|memory)-project-index>\n/.test(part.text ?? ""));
        event.system.push({ type: "text", text: index });
      });
      await host.session.hook("compaction", event => { wiki.refresh(event.sessionID); });
      await host.tool.transform(editor => {
        for (const [name, description, field] of tools) {
          editor.add({
            name: `wiki_${name}`, description,
            input: { type: "object", properties: { ...properties(name), project: { type: "string", description: "Optional target project; defaults to current." }, ...snapshotFields(name), ...(field ? { [field]: { type: "string" } } : {}) }, required: requiredFields[name] ?? (field ? [field] : []), additionalProperties: false },
            async execute(input, ctx) {
              const session = await host.session.get({ sessionID: ctx.sessionID });
              return { content: await wiki.execute(session.location.directory, ctx.sessionID, name, field, input,
                ctx.signal, true, session.title === "wiki-notes://guides/gardener") };
            },
          });
        }
      });
      const events = new AbortController();
      void (async () => {
        try {
          for await (const event of host.event.subscribe({ types: ["session.deleted"], signal: events.signal })) {
            wiki.forget(event.data.sessionID);
          }
        } catch (error) {
          if (!events.signal.aborted) console.warn("wiki-notes session cleanup stream ended", error.name);
        }
      })();
      return () => events.abort();
    },
    async server(host) {
      const tool = await loadV1Tool();
      const wiki = memory(python);
      // V1's message transform contains the exact outgoing conversation, including
      // the latest user prompt after resuming a session. Add context to its draft.
      const definitions = Object.fromEntries(tools.map(([name, description, field]) => [
        `wiki_${name}`, tool({
          description, args: { ...Object.fromEntries(Object.keys(properties(name)).map(k =>
            [k, k === "edits" ? tool.schema.array(tool.schema.object({before:tool.schema.string(), after:tool.schema.string()})).optional()
                : ["refs", "queries"].includes(k) ? tool.schema.array(tool.schema.string()).optional()
                : ["attachment_number", "limit"].includes(k) ? tool.schema.number().int().positive().optional() : requiredFields[name]?.includes(k) ? tool.schema.string() : tool.schema.string().optional()])), project: tool.schema.string().optional(), ...Object.fromEntries(
            Object.keys(snapshotFields(name)).map(k => [k, tool.schema.string().optional()])),
            ...(field ? { [field]: requiredFields[name]?.length === 0 ? tool.schema.string().optional() : tool.schema.string() } : {}) },
          execute: (input, ctx) => wiki.execute(ctx.directory, ctx.sessionID, name, field, input, ctx.abort),
        }),
      ]));
      return {
        tool: definitions,
        event: async ({ event }) => {
          if (event.type === "session.deleted") wiki.forget(event.properties.info.id);
        },
        "experimental.session.compacting": async ({ sessionID }) => { wiki.refresh(sessionID); },
        "experimental.chat.messages.transform": async (_input, output) => {
          const user = output.messages.findLast(message => message.info.role === "user");
          if (!user) return;
          const { sessionID, id } = user.info;
          const memoryID = `${id}-wiki-notes`;
          const parts = user.parts.filter(part => part.id !== memoryID && part.id !== `${id}-wiki-memory`);
          const index = await wiki.index(host.directory, sessionID, { id, text: textOf(parts), parts });
          // Replace the outbound array rather than mutate any persisted user part.
          user.parts = [{ type: "text", text: index, synthetic: true, id: memoryID, messageID: id, sessionID }, ...parts];
        },
      };
    },
  };
}
