"""Serve the bound wiki-notes project over MCP's UTF-8, newline-delimited stdio transport."""
import json
from pathlib import Path
import sqlite3
import sys

from integrations.bridge import run_request


PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SESSION = "Optional host-provided snapshot key. Omit to read the latest project state."


def tool(name, description, fields, required=()):
    return {
        "name": "wiki_" + name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {k: {"type": "string", "description": v} for k, v in {**fields, "project": "Optional project name. Defaults to the current project."}.items()},
            "required": list(required),
            "additionalProperties": False,
        },
    }


TOOLS = {t["name"]: t for t in (
    tool("create", "Create an editable page (default), archive verbatim text with kind=source, or save an attachment.", {
        "text":"Page body", "title":"Display title", "description":"Description", "kind":"page or source",
        "attachment_path":"Attachment file path on the MCP host, relative to project directory or absolute",
        "attachment":"Inline attachment"}),
    tool("edit", "Edit one field atomically: supply before/after or edits (an array of before/after pairs). Each passage must match uniquely without overlap in the original field.",
         {"ref":"Object or editable INDEX ref","before":"Old passage","after":"Replacement","field":"text, title or description"},
         ["ref"]),
    tool("delete", "Delete a page, attachment or archived source by ref; deleting the editable INDEX clears it.",
         {"ref": "Original source path or wiki link."}, ["ref"]),
    tool("list", "List titles, descriptions and refs. Read INDEX.md for project navigation.", {"format":"details (default) or refs", "session": SESSION}),
    tool("read", "Read one ref or an ordered array of refs. INDEX.md has editable text and an automatic directory.",
         {"part":"Media locator", "ref": "Logical path or [[wiki link]] from the index or search results.", "session": SESSION}),
    tool("search", "Find literal text. Use queries for ranked matches (any term, one hit per ref), or query for a single term.",
         {"query": "Text to find.", "kind":"index, page or source", "media_type":"MIME pattern", "session": SESSION,
          "format": "compact (titles, refs and matched terms), details (with snippets), or refs. Compact by default for queries."}),
)}


for name, field in (("wiki_read", "refs"), ("wiki_search", "queries")):
    TOOLS[name]["inputSchema"]["properties"][field] = {"type": "array", "items": {"type": "string"}}

TOOLS["wiki_search"]["inputSchema"]["properties"]["limit"] = {
    "type": "integer", "minimum": 1, "description": "Optional number of top matches. Omit for all."}

TOOLS["wiki_edit"]["inputSchema"]["properties"]["edits"] = {
    "type": "array", "minItems": 1, "items": {"type": "object", "required": ["before", "after"],
    "properties": {"before": {"type": "string"}, "after": {"type": "string"}}, "additionalProperties": False}}
TOOLS["wiki_create"]["inputSchema"]["properties"]["attachment"] = {
    "type": "object", "properties": {k: {"type": "string"} for k in ("base64","filename","media_type")},
    "required": ["base64", "filename"]}
TOOLS["wiki_read"]["inputSchema"]["properties"]["part"] = {"type": ["string","object"]}


def tool_result(value, error=False):
    if isinstance(value, dict) and value.get("representation") == "original" and "data" in value:
        meta = dict(value)
        data = meta.pop("data")
        mime = meta["media_type"]
        if mime.startswith(("image/", "audio/")):
            payload = {"type": mime.split("/")[0], "mimeType": mime, "data": data}
        else:
            payload = {"type":"resource", "resource":{"uri":meta["ref"], "mimeType":mime, "blob":data}}
        return {"content":[{"type":"text","text":json.dumps(meta,ensure_ascii=False)}, payload], "isError":False}
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": error}


def call_tool(project_dir, name, arguments, *, image_only=False):
    schema = TOOLS[name]["inputSchema"]
    for field in schema["required"]:
        if field not in arguments:
            return tool_result(f"Missing argument: {field}", error=True)
    for key, value in arguments.items():
        if key not in schema["properties"]:
            return tool_result(f"Unknown argument: {key}", error=True)
        field_type = schema["properties"][key]["type"]
        if field_type == "integer":
            if type(value) is not int:
                return tool_result(f"Expected an integer for {key}", error=True)
            continue
        if field_type == "array":
            if not isinstance(value, list):
                return tool_result(f"Expected an array for {key}", error=True)
            continue
        if not isinstance(value, str) and not (key in ("part", "attachment") and isinstance(value, dict)):
            return tool_result(f"Expected a string for {key}", error=True)

    op = name[len("wiki_"):]
    request = {"op": op, **arguments}
    if op == "list":
        request.setdefault("format", "details")
    if op == "read" and image_only:
        request["delivery"] = "images"
    try:
        result = run_request(project_dir, request)
    except OSError as exc:
        return tool_result(exc.strerror or type(exc).__name__, error=True)
    except (KeyError, ValueError, TypeError, sqlite3.Error) as exc:
        return tool_result(str(exc), error=True)
    if op == "read" and "refs" in request:
        return {"content": [block for row in result for block in tool_result(row)["content"]],
                "isError": all("error" in row for row in result)}
    return tool_result(result)


def rpc_error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class Connection:
    def __init__(self, project_dir, image_only=False):
        self.image_only = image_only
        self.project_dir = project_dir
        self.initialized = False

    def reply(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return rpc_error(None, -32600, "Invalid JSON-RPC request")
        if "id" not in message:
            return None  # MCP notifications, including initialized and cancelled, receive no reply.
        request_id = message["id"]
        if type(request_id) not in (int, str):
            return rpc_error(None, -32600, "Expected a string or integer request id")
        method = message["method"]
        params = message.get("params", {})
        if not isinstance(params, dict):
            return rpc_error(request_id, -32602, "Expected an object for params")
        if method == "initialize":
            offered = params.get("protocolVersion")
            if not isinstance(offered, str) or not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
                return rpc_error(request_id, -32602, "Expected protocolVersion, capabilities and clientInfo")
            self.initialized = True
            result = {
                "protocolVersion": offered if offered in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "wiki-notes", "version": "r07"},
            }
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return rpc_error(request_id, -32002, "Initialize the MCP session first")
        elif method == "tools/list":
            result = {"tools": list(TOOLS.values())}
        elif method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments", {})
            if not isinstance(name, str) or name not in TOOLS:
                return rpc_error(request_id, -32602, "Unknown tool")
            if not isinstance(arguments, dict):
                return rpc_error(request_id, -32602, "Expected an object for tool arguments")
            result = call_tool(self.project_dir, name, arguments, image_only=self.image_only)
        else:
            return rpc_error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(project_dir=None, *, image_only=False):
    connection = Connection(Path.cwd() if project_dir is None else Path(project_dir), image_only=image_only)
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            response = rpc_error(None, -32700, "Invalid JSON or UTF-8")
        else:
            try:
                response = connection.reply(message)
            except Exception:
                # Keep the transport available after an unexpected engine error. A traceback
                # may contain the host's physical store paths and does not belong on stdout.
                request_id = message.get("id") if isinstance(message, dict) else None
                response = rpc_error(request_id, -32603, "Internal server error")
        if response is not None:
            encoded = json.dumps(response, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            sys.stdout.buffer.write(encoded + b"\n")
            sys.stdout.buffer.flush()
