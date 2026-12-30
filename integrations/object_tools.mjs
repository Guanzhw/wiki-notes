import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const spec = JSON.parse(readFileSync(new URL("./tools.json", import.meta.url), "utf8"));
spec.create.properties.attachment_number = { type:"integer", minimum:1, description:"1-based attachment in the latest user message" };
spec.batch.properties.operations.items.properties.attachment_number = spec.create.properties.attachment_number;
export const tools = Object.entries(spec).map(([name, {description, properties, required}]) =>
  [name, description, {type:"object", properties, required, additionalProperties:false}]);

export function fromMessage(args, parts) {
  if (Array.isArray(args.operations)) {
    const operations = args.operations.map(item => {
      if (item?.op !== "create" || item.attachment_number === undefined) return item;
      try {
        return fromMessage(item, parts);
      } catch (error) {
        // Let the engine report this slot and apply the caller's atomic policy.
        return { op: "create", attachment_error: error.message };
      }
    });
    return { ...args, operations };
  }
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
  if (result?.page_png) {
    const { page_png, ...meta } = result;
    return [{ type: "text", text: JSON.stringify(meta) }, { type: "image", mimeType: "image/png", data: page_png }];
  }
  if (!result || result.representation !== "original" || typeof result.data !== "string") return null;
  const { data, ...meta } = result;
  if (images && meta.media_type.startsWith("image/")) {
    return [{ type: "text", text: JSON.stringify(meta) }, { type: "image", mimeType: meta.media_type, data }];
  }
  return [{ type: "text", text: JSON.stringify({ ...meta, representation: "description" }) }];
}

export async function liveIndex(ctx, send, parts) {
  if (ctx.pending?.length) await send({op:"ack", changes:ctx.pending});
  const prompt = typeof parts === "string" ? parts : Array.isArray(parts)
    ? parts.filter(p => p.type === "text" && !p.synthetic).map(p => p.text).join("\n") : "";
  const view = await send({ op: "prepare", prompt });
  ctx.pending = view.editable_index.changes;
  return [view.index, ...ctx.pending.map(c => `${c.change}: ${c.title} (${c.ref})`)].join("\n");
}

// Keep one parseable report, with native media in the same order as the rows.
export function readReport(result, parts) {
  const attachments = [];
  const items = result.items.map(item => {
    const { data, page_png, ...metadata } = item;
    if (data || page_png) {
      const media = parts(item).filter(part => part.type !== "text");
      if (media.length) metadata.attachment_number = attachments.length + 1;
      attachments.push(...media);
    }
    return metadata;
  });
  const details = { items };
  return { details, content: [{ type: "text", text: JSON.stringify(details) }, ...attachments] };
}
