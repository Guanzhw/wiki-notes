import { tools, readReport, displayObject, liveIndex, fromMessage } from "../object_tools.mjs";
import { requestMemory } from "../node_bridge.mjs";

function format(result) {
  return typeof result === "string" ? result : JSON.stringify(result);
}

function fileParts(item) {
  if (item.page_png) {
    const [meta, png] = displayObject(item, true);
    return [meta, { type: "file", uri: `data:image/png;base64,${png.data}`, mime: "image/png",
      name: `${item.filename}-page-${item.part.page}.png` }];
  }
  if (item.representation !== "original" || typeof item.data !== "string") {
    return [{ type: "text", text: format(item) }];
  }
  const { data, ...meta } = item;
  if (!meta.media_type.startsWith("image/")) meta.representation = "file-returned-to-host";
  return [{ type: "text", text: JSON.stringify(meta) },
    { type: "file", uri: `data:${meta.media_type};base64,${data}`, mime: meta.media_type, name: meta.filename }];
}

function memory(python) {
  const sessions = new Map();
  return {
    forget: id => sessions.delete(id),
    async index(directory, id, parts) {
      const ctx = sessions.get(id) ?? {};
      ctx.parts = parts;
      sessions.set(id, ctx);
      const index = await liveIndex(ctx,
        op => requestMemory(directory, { ...op, session: `opencode:${id}` }, undefined, python), parts);
      return `<wiki-notes-project-index>\n${index}\n</wiki-notes-project-index>`;
    },
    async execute(directory, id, name, args, signal, fileSupport = false, scheduled = false) {
      const request = { op: name, ...(["create", "batch"].includes(name) ? fromMessage(args, sessions.get(id)?.parts) : args) };
      if (name === "list") request.format ??= "details";
      if (name === "read") request.delivery = fileSupport ? "host-files" : "text";

      if (name === "read" || (name === "search" && args.linked_chars)) request.default_session = `opencode:${id}`;
      const result = await requestMemory(directory, request, signal, python);
      // Code Mode exposes subcall status even when a script discards the returned object.
      // Give the scheduled worker the native error status and the agent the original conflict.
      if (scheduled && (result?.conflict || (name === "batch" && !result.ok))) throw new Error(format(result));
      if (name === "read" && args.format === "report") {
        const { content } = readReport(result, item => fileSupport ? fileParts(item) : []);
        return content.length === 1 ? content[0].text : content;
      }
      if (fileSupport && request.op === "read" && request.refs) return result.flatMap(fileParts);
      if (fileSupport && (result?.representation === "original" || result?.page_png)) return fileParts(result);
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
        const user = event.messages.findLast(message => message.role === "user");
        const index = await wiki.index(await directory(event.sessionID), event.sessionID, user?.content);
        event.system = event.system.filter(part => !/^<wiki-(?:notes|memory)-project-index>\n/.test(part.text ?? ""));
        event.system.push({ type: "text", text: index });
      });
      await host.tool.transform(editor => {
        for (const [name, description, input] of tools) {
          editor.add({
            name: `wiki_${name}`, description,
            input,
            async execute(input, ctx) {
              const session = await host.session.get({ sessionID: ctx.sessionID });
              return { content: await wiki.execute(session.location.directory, ctx.sessionID, name, input,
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
      function asSchema(field) {
        const z = tool.schema;
        if (field.oneOf) return z.union(field.oneOf.map(asSchema));
        if (field.enum) return z.enum(field.enum);
        if (field.type === "array") {
          let array = z.array(asSchema(field.items));
          if (field.minItems) array = array.min(field.minItems);
          if (field.maxItems) array = array.max(field.maxItems);
          return array;
        }
        if (field.type === "boolean") return z.boolean();
        if (field.type === "integer" || field.type === "number") {
          const n = field.type === "integer" ? z.number().int() : z.number();
          return field.minimum === undefined ? n : n.min(field.minimum);
        }
        if (field.type === "object" && !field.properties) return z.record(z.string(), asSchema(field.additionalProperties));
        if (field.type === "object") return z.object(argsFor(field)).strict();
        return z.string();
      }
      function argsFor(input) {
        return Object.fromEntries(Object.entries(input.properties).map(([key, field]) => {
          const schema = asSchema(field);
          const named = field.description ? schema.describe(field.description) : schema;
          return [key, input.required.includes(key) ? named : named.optional()];
        }));
      }
      const definitions = Object.fromEntries(tools.map(([name, description, input]) => [
        `wiki_${name}`, tool({
          description, args: argsFor(input),
          execute: (args, ctx) => wiki.execute(ctx.directory, ctx.sessionID, name, args, ctx.abort),
        }),
      ]));
      return {
        tool: definitions,
        event: async ({ event }) => {
          if (event.type === "session.deleted") wiki.forget(event.properties.info.id);
        },
        "experimental.chat.messages.transform": async (_input, output) => {
          const user = output.messages.findLast(message => message.info.role === "user");
          if (!user) return;
          const { sessionID, id } = user.info;
          const memoryID = `${id}-wiki-notes`;
          const parts = user.parts.filter(part => part.id !== memoryID && part.id !== `${id}-wiki-memory`);
          const index = await wiki.index(host.directory, sessionID, parts);
          // Replace the outbound array rather than mutate any persisted user part.
          user.parts = [{ type: "text", text: index, synthetic: true, id: memoryID, messageID: id, sessionID }, ...parts];
        },
      };
    },
  };
}
