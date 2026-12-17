#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const [command, ...args] = process.argv.slice(2);
const usage = "wiki-notes install <codex|opencode> [--project DIR]\nwiki-notes gardener --host <pi|codex|opencode> [options]\nwiki-notes doctor [--project DIR]\nwiki-notes migrate [--store DIR] [--check]\nPi installation: pi install npm:wiki-notes";
if (!command || command === "--help" || command === "-h") {
  console.log(usage);
  process.exit(0);
}
let script;
if (command === "install" && ["codex", "opencode"].includes(args[0])) {
  script = args.shift() + "/install.py";
} else if (["doctor", "gardener", "migrate"].includes(command)) {
  script = command + ".py";
} else {
  console.error(usage);
  process.exit(2);
}
const windows = process.platform === "win32";
const python = process.env.WIKI_NOTES_PYTHON || process.env.WIKI_MEMORY_PYTHON;
const flags = !python && windows ? ["-3"] : [];
const file = fileURLToPath(new URL("../integrations/" + script, import.meta.url));
const result = spawnSync(python || (windows ? "py" : "python3"), [...flags, "-B", file, ...args], {stdio: "inherit"});
if (result.error) console.error(result.error.message);
process.exitCode = result.status ?? 1;
