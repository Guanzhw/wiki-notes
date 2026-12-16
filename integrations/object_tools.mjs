// Object fields shared by the two JavaScript host adapters.
import { fileURLToPath } from "node:url";
export const extraFields = {
  create: ["title", "text", "kind", "description", "attachment_path"],
  edit: ["ref", "before", "after", "field"],
  search: ["kind", "media_type", "format"],
  read: ["part"],
  list: ["format"],
};
export const requiredFields = { create: [], edit: ["ref"], search: [], read: [] };
export function properties(op) {
  const fields = Object.fromEntries((extraFields[op] ?? []).map(name => [name, { type: "string" }]));
  if (op === "list") fields.format.description = "details (default) or refs";
  if (op === "read") fields.refs = { type: "array", items: { type: "string" } };
  if (op === "search") {
    fields.queries = { type: "array", items: { type: "string" } };
    fields.format.description = "compact (titles, refs and matched terms), details (with snippets), or refs. Compact by default for queries.";
    fields.limit = { type: "integer", minimum: 1, description: "Optional number of top matches. Omit for all." };
  }
  if (op === "create") fields.attachment_number = {type:"integer", minimum:1, description:"1-based attachment in the latest user message"};
  if (op === "edit") fields.edits = {type:"array", minItems:1, items:{type:"object",
    properties:{before:{type:"string"}, after:{type:"string"}}, required:["before","after"], additionalProperties:false}};
  return fields;
}
export function fromMessage(args, parts) {
  if (args.attachment_number === undefined) return args;
  if (args.attachment_path !== undefined || args.attachment !== undefined) throw new Error("Select one attachment source");
  const items = Array.isArray(parts) ? parts.filter(p => p.type === "image" || p.type === "file" || p.type === "media") : [];
  const item = items[args.attachment_number - 1];
  if (!item) throw new Error("No such attachment in the latest user message");
  const {attachment_number, ...request} = args;
  const source = item.media?.source;
  const uri = item.uri ?? item.url ?? source?.url ?? "";
  const match = /^data:([^;,]+);base64,([\s\S]*)$/.exec(uri);
  const mime = item.mimeType || item.mime || source?.mediaType || match?.[1];
  if (uri.startsWith("file:")) return {...request, attachment_path:fileURLToPath(uri),
    attachment_filename:item.filename || item.name, media_type:mime};
  const data = item.data ?? (source?.type === "bytes" ? Buffer.from(source.data).toString("base64") : source?.data) ?? match?.[2];
  if (!mime || typeof data !== "string") throw new Error("Host did not provide attachment bytes or a file");
  return {...request, attachment: {filename:item.filename || item.name || "attachment-" + attachment_number,
    media_type:mime, base64:data}};
}
export function displayObject(result, images) {
  if (!result || result.representation !== "original" || typeof result.data !== "string") return null;
  const { data, ...meta } = result;
  if (images && meta.media_type.startsWith("image/")) {
    return [{ type: "text", text: JSON.stringify(meta) }, { type: "image", mimeType: meta.media_type, data }];
  }
  return [{ type: "text", text: JSON.stringify({ ...meta, representation: "description" }) }];
}

export async function liveIndex(view, ctx, send) {
  if (ctx.pending?.length) {
    await send({ op: "ack", changes: ctx.pending });
    ctx.pending = [];
  }
  const current = await send({ op: "context", include_navigation: true });
  const body = view.index.replace(view.editable_index.navigation, () => current.navigation);
  ctx.pending = current.changes;
  const notices = current.changes.map(c => `${c.change}: ${c.title} (${c.ref})`);
  return [body, ...notices].join("\n");
}
