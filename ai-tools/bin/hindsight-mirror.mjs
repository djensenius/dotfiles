#!/usr/bin/env node
// One-way mirror of native assistant memory saves into the shared Hindsight
// memory. Invoked by harness hooks with the tool-call JSON on stdin:
//
//   hindsight-mirror copilot-hook   Copilot CLI postToolUse (store_memory)
//   hindsight-mirror claude-hook    Claude Code PostToolUse (auto memory files)
//   hindsight-mirror pi             Pi extension (memory_write long_term)
//
// Irrelevant calls and a missing or invalid configuration are quiet no-ops.
// The key, URL, host and memory content are never printed; messages are fixed
// strings. Hooks always exit 0; on a failed mirror they tell the agent through
// the harness's additionalContext. Pi mode exits 75 on a failed mirror.
import { createHash } from "node:crypto";
import { closeSync, constants, fstatSync, openSync, readFileSync, realpathSync } from "node:fs";
import { basename, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { privateFileProblem, validatedUrl } from "./hindsight-config.mjs";

export const MAX_CONTENT_CHARS = 8000;
const MAX_INPUT_BYTES = 4 * 1024 * 1024;
const MAX_SUBJECT_CHARS = 200;
const REQUEST_TIMEOUT_MS = 10_000;
export const PI_FAILURE_EXIT = 75;
export const FAILURE_MESSAGE =
  "Automatic Hindsight mirroring of this memory failed; retain the same fact to Hindsight manually if appropriate.";

// Any line matching one of these is dropped entirely, never partially kept.
// Prose such as "the password is stored in 1Password" names no value.
const NO_VALUE = "(?!(?:stored|kept|saved|managed|in|on|at|not|never|required|rotated|changed|set|the same)\\b)";
// Other secret labels: "pass" (not "bypass"), passcodes, Wi-Fi keys and PSKs,
// door and alarm codes, recovery codes and keys, and wallet seed phrases.
const CODE_WORD = "(?:alarm|door|garage|gate|lock|unlock|safe)[ _-]?code";
const EXTRA_WORD = `(?<![a-z])pass(?:code|key)?|(?:wi-?fi|wpa[23]?|wireless|network)[ _-]?key|(?<![a-z])psk|(?:recovery|backup)[ _-]?(?:codes?|key)|seed[ _-]?phrase|mnemonic|${CODE_WORD}`;
// Bounded context between a label and its colon ("password for wifi:",
// "password (router):"), then optional spaces. Spaces before the context
// belong to the context only, so long space runs stay linear.
const QUALIFIER = "(?:\\s+(?:for|of|on|to)\\s[^:=\\s][^:=\\n]{0,39}?|\\s*\\([^)\\n]{0,40}\\))?\\s*";
const SECRET_WORD = "(?:password|passphrase|passwd|passcode|pw|pwd|pin[ _-]?(?:code|number)|pin|(?:wi-?fi|wpa[23]?|wireless|network)[ _-]?key|psk|(?:recovery|backup)[ _-]?(?:codes?|key)|seed[ _-]?phrase|mnemonic|(?:alarm|door|garage|gate|lock|unlock|safe)[ _-]?code|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|(?:access|refresh|auth|api|personal access)?[ _-]?token|credentials?)";
// Label words match without a leading word boundary so compound names such as
// PGPASSWORD=, db_password: and X-Api-Key: are caught; an unanchored start keeps
// matching linear on long lines. "pin" alone must not follow a letter (Chopin).
const LABEL_WORD = `(?:password|passphrase|passwd|pw|pwd|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|token|credentials?|private[ _-]?key|(?<![a-z])pin(?:[ _-]?(?:code|number))?|${EXTRA_WORD})`;
// Closing quotes or Markdown emphasis between the label and its colon.
const LABEL_CLOSE = "\\b[\"'*_`]*";
// JWT-shaped "eyJ….eyJ….sig", checked per dot-separated segment so long
// runs stay linear (an equivalent single regex backtracks quadratically).
function hasJwt(line) {
  for (const run of line.match(/[A-Za-z0-9_.-]+/g) ?? []) {
    const parts = run.split(".");
    for (let i = 0; i + 2 < parts.length; i++) {
      if (/(?:^|[^A-Za-z0-9_])eyJ[A-Za-z0-9_-]{5,}$/.test(parts[i]) &&
        /^eyJ[A-Za-z0-9_-]{5,}$/.test(parts[i + 1]) &&
        /^[A-Za-z0-9_-]{5}/.test(parts[i + 2])) return true;
    }
  }
  return false;
}

// Key material without PEM markers: OpenSSH key bodies ("openssh-key-v1"),
// long DER base64 runs and age secret keys. A match starts a run that also
// drops the wrapped base64 continuation lines after it. PuTTY files and PEM
// blocks are handled by keyBlockAfter.
const HEADERLESS_KEY_PATTERNS = [
  /b3BlbnNzaC1rZXktdjE/,
  /\bMII[A-Za-z0-9+/]{60,}/,
  /\bAGE-SECRET-KEY-1[0-9A-Z]{50,}/i,
  // Single-line DER: Ed25519 PKCS#8 and SEC1 EC private keys.
  /\bMC4CAQAwBQYDK2Vw/,
  /\bMHcCAQEE/,
];
const BASE64_LINE = /^\s*[A-Za-z0-9+/_-]{16,}={0,2}\s*$/;
// A key's short last line: padded, or followed by a blank line or the end
// and containing a digit, "+" or "/" (so a plain word is not taken for one).
const BASE64_TAIL = /^\s*(?=[^\s]*[0-9+/])[A-Za-z0-9+/_-]+={0,2}\s*$/;
const BASE64_PADDED = /^\s*[A-Za-z0-9+/_-]+={1,2}\s*$/;

const SECRET_LINE_PATTERNS = [
  new RegExp(`(?:password|passphrase|passwd|pw|pwd|api[ _-]?key|access[ _-]?key|private[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|token|credentials?|${EXTRA_WORD})${LABEL_CLOSE}${QUALIFIER}[:=][*_\\s]*[^\\s*_]`, "i"),
  // "my token is X", "the password for wifi is X", "the API key was X".
  new RegExp(`\\b${SECRET_WORD}(?:\\s+(?:for|of|to)\\s+[^\\s:=]+(?:\\s+[^\\s:=]+){0,3}?)?\\s+(?:is|was|are|=)\\s+${NO_VALUE}\\S`, "i"),
  // "access token X", "api key X" followed directly by a token-like value.
  /\b(?:access|refresh|auth|api|bearer|personal access)[ _-]?(?:token|key)\s+[A-Za-z0-9._~+/=-]*[0-9][A-Za-z0-9._~+/=-]{7,}/i,
  // "PIN: 1234", "sim_pin=\"1234\"", "PIN #1234", "pin 4821".
  new RegExp(`(?:(?<![a-z])pin(?:[ _-]?(?:code|number))?|(?<![a-z])passcode|${CODE_WORD})\\b["'*_\`]*\\s*(?:[:=][*_\\s]*(?:["'\`]\\s*)?\\d|(?:#\\s*)?\\d{4,}\\b)`, "i"),
  /\bauthorization\s*:\s*\S/i,
  /\bbearer\s+[A-Za-z0-9._~+/=-]{12,}/i,
  /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}/,
  /\bgithub_pat_[A-Za-z0-9_]{20,}/,
  /\bsk-[A-Za-z0-9_-]{16,}/,
  /\bxox[a-z]-[A-Za-z0-9-]{10,}/,
  /\bfhmcp_[A-Za-z0-9_-]{8,}/,
  /\bglpat-[A-Za-z0-9_-]{20,}/,
  /\bhf_[A-Za-z0-9]{30,}/,
  /\bAIza[0-9A-Za-z_-]{35}/,
  { test: hasJwt },
  /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/,
  // Credentials in a URL; anchored on "://" so long hyphenated lines stay linear.
  /[a-z0-9+.-]:\/\/[^\s/@:]+:[^\s/@]+@/i,
];

// A secret label with its value on the following line(s), such as
// "password:", "**Password:**" or a YAML block scalar "private_key: |2 # pem".
const SECRET_LABEL_ONLY = new RegExp(`${LABEL_WORD}${LABEL_CLOSE}${QUALIFIER}[:=][*_]*\\s*(?:[|>][-+0-9]*\\s*)?(?:#.*)?$`, "i");

// Private-key block state after a line. PEM and PuTTY blocks are tracked
// separately ({pem: Set of open labels, putty: boolean}); markers apply in
// order, and a PEM block closes only on an END with the same, case-sensitive
// label, a PuTTY block only on its Private-MAC line. open.pem is updated in
// place so many open labels stay linear.
function keyBlockAfter(line, open) {
  const { pem } = open;
  let { putty } = open;
  let marked = false;
  if (/^\s*PuTTY-User-Key-File-\d/.test(line)) {
    marked = true;
    putty = true;
  } else if (/^\s*Private-MAC:/.test(line)) {
    marked = true;
    putty = false;
  }
  for (const match of line.matchAll(/-----(BEGIN|END) ([A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?)-----/gi)) {
    marked = true;
    if (match[1].toUpperCase() === "BEGIN") pem.add(match[2]);
    else pem.delete(match[2]);
  }
  return { pem, putty, marked };
}

// Indent width with tabs expanded to the next multiple of 8 columns.
const indentOf = (line) => {
  let width = 0;
  for (const char of line.match(/^[ \t]*/)[0]) width = char === "\t" ? width + 8 - (width % 8) : width + 1;
  return width;
};

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

// For each line, whether it survives redaction. Private key blocks,
// credential-shaped lines, and values placed on the line(s) after a bare secret
// label are dropped; lines are dropped whole, never partially kept.
export function survivingLines(lines) {
  const keep = lines.map(() => true);
  let keyBlock = { pem: new Set(), putty: false };
  let headerlessKey = false;
  // After a bare label, the value is the next non-blank line at the same or a
  // deeper indent, plus any further lines indented deeper than the label.
  let pending = null;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let drop = false;
    let inBlock = false;
    if (pending) {
      if (!line.trim()) {
        drop = pending.block;
      } else {
        const indent = indentOf(line);
        if (pending.block ? indent > pending.indent : indent >= pending.indent) {
          drop = true;
          inBlock = pending.block || indent > pending.indent;
          pending = inBlock ? { indent: pending.indent, block: true } : null;
        } else {
          pending = null;
        }
      }
    }
    // Every line is still checked by every rule, even when already dropped.
    const inKey = keyBlock.pem.size > 0 || keyBlock.putty;
    const { pem, putty, marked } = keyBlockAfter(line, keyBlock);
    if (inKey || marked) {
      // Markers apply in order, so "…END… …BEGIN…" on one line still hides
      // the next key's body.
      drop = true;
      keyBlock = { pem, putty };
      headerlessKey = false;
    } else {
      const next = lines[i + 1];
      if (headerlessKey && !line.trim()) {
        // A blank line inside a pasted key does not end its run.
      } else if (headerlessKey && (BASE64_LINE.test(line) || BASE64_PADDED.test(line) ||
        (BASE64_TAIL.test(line) && lines[i - 1].trim() && (next === undefined || !next.trim())))) {
        drop = true;
      } else {
        headerlessKey = HEADERLESS_KEY_PATTERNS.some((pattern) => pattern.test(line));
        if (headerlessKey) drop = true;
      }
      if (SECRET_LINE_PATTERNS.some((pattern) => pattern.test(line))) drop = true;
      // Checked separately: "password: |" also matches a line pattern above.
      if (SECRET_LABEL_ONLY.test(line)) {
        drop = true;
        // An enclosing value block already covers anything indented under it.
        if (!inBlock) pending = { indent: indentOf(line), block: false };
      }
    }
    keep[i] = !drop;
  }
  return keep;
}

export function redact(text) {
  if (typeof text !== "string") return "";
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const keep = survivingLines(lines);
  return lines.filter((_, i) => keep[i]).join("\n").trim();
}

function cap(text, limit) {
  if (text.length <= limit) return text;
  let end = limit;
  const code = text.charCodeAt(end - 1);
  if (code >= 0xd800 && code <= 0xdbff) end--;
  return text.slice(0, end).trimEnd();
}

function isoTimestamp(value) {
  const date = typeof value === "number" || typeof value === "string" ? new Date(value) : null;
  return date && Number.isFinite(date.getTime()) ? date.toISOString() : new Date().toISOString();
}

function parseArgs(value) {
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      return null;
    }
  }
  return isObject(value) ? value : null;
}

// Copilot CLI postToolUse payload (camelCase). toolArgs may be a JSON string.
export function extractCopilot(payload) {
  if (payload.toolName !== "store_memory") return null;
  const result = payload.toolResult;
  if (isObject(result) && result.resultType !== undefined && result.resultType !== "success") return null;
  const args = parseArgs(payload.toolArgs);
  if (!args || typeof args.fact !== "string") return null;
  const scope = args.scope === "repository" ? "repository" : "user";
  const metadata = { source: "copilot-cli", scope };
  if (typeof args.subject === "string") {
    const subject = args.subject.trim();
    if (subject && !subject.includes("\n") && redact(subject) === subject) {
      metadata.subject = cap(subject, MAX_SUBJECT_CHARS);
    }
  }
  return {
    source: "copilot-cli",
    content: args.fact,
    context: "copilot-cli native memory",
    tags: ["source:copilot-cli", "mirror:native-memory", `scope:${scope}`],
    metadata,
    timestamp: isoTimestamp(payload.timestamp),
  };
}

function claudeConfigDir(env) {
  const dir = env.CLAUDE_CONFIG_DIR || (env.HOME ? join(env.HOME, ".claude") : "");
  return dir && isAbsolute(dir) ? dir : null;
}

// Real path of filePath when (after resolving symlinks) it is a .md file inside
// <claude config dir>/projects/<project>/memory/, otherwise null.
export function claudeMemoryFile(filePath, cwd, env) {
  const configDir = claudeConfigDir(env);
  if (!configDir || typeof filePath !== "string" || !filePath) return null;
  const base = typeof cwd === "string" && isAbsolute(cwd) ? cwd : null;
  if (!isAbsolute(filePath) && !base) return null;
  let real;
  let projects;
  try {
    real = realpathSync(resolve(base ?? "/", filePath));
    projects = realpathSync(join(configDir, "projects"));
  } catch {
    return null;
  }
  const rel = relative(projects, real);
  if (!rel || isAbsolute(rel)) return null;
  const parts = rel.split(sep);
  const ok = parts.length >= 3 &&
    !parts.includes("..") &&
    parts[1] === "memory" &&
    parts[parts.length - 1].toLowerCase().endsWith(".md");
  return ok ? real : null;
}

// An edit fragment may hold only a value whose label (for example
// "password:" on the same or previous line) or private-key markers are outside
// the fragment. Redaction therefore runs over the whole edited file, and only
// the surviving lines each fragment occupies are returned. Fragments that
// cannot be located are dropped rather than sent without their context.
// Each fragment is a string or {text, replaceAll}.
export function editedLines(fileText, fragments) {
  const text = fileText.replace(/\r\n?/g, "\n");
  const lines = text.split("\n");
  const keep = survivingLines(lines);
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text[i] === "\n") starts.push(i + 1);
  const lineAt = (pos) => {
    let lo = 0;
    let hi = starts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (starts[mid] <= pos) lo = mid; else hi = mid - 1;
    }
    return lo;
  };
  const touched = new Set();
  for (const fragment of fragments) {
    const replaceAll = isObject(fragment) && fragment.replaceAll === true;
    const needle = (isObject(fragment) ? fragment.text : fragment).replace(/\r\n?/g, "\n");
    if (!needle.trim()) continue;
    // A fragment that is credential-shaped on its own is never sent, even if
    // its full line would pass (for example one starting mid-word).
    if (redact(needle) !== needle.trim()) continue;
    // Without replace_all the first occurrence is used; if identical text
    // appears earlier, that line is mirrored instead (it was still redacted).
    // A trailing newline ends the fragment's last line; it does not touch the next.
    const span = needle.replace(/\n+$/, "").length || 1;
    for (let at = text.indexOf(needle); at >= 0; at = replaceAll ? text.indexOf(needle, at + needle.length) : -1) {
      for (let line = lineAt(at); line <= lineAt(at + span - 1); line++) touched.add(line);
    }
  }
  const groups = [];
  let previous = -2;
  for (const line of [...touched].sort((a, b) => a - b)) {
    if (!keep[line]) continue;
    if (line !== previous + 1) groups.push([]);
    groups[groups.length - 1].push(lines[line]);
    previous = line;
  }
  return groups.map((group) => group.join("\n")).join("\n\n").trim();
}

const MAX_MEMORY_FILE_BYTES = 1024 * 1024;

// Reads a regular file without following a symlink swapped in after realpath
// and without blocking on a FIFO.
function readMemoryFile(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || stat.size > MAX_MEMORY_FILE_BYTES) return null;
    return readFileSync(fd, "utf8");
  } finally {
    closeSync(fd);
  }
}

// Claude Code PostToolUse payload (snake_case) for Write, Edit and MultiEdit.
export function extractClaude(payload, env) {
  const input = payload.tool_input;
  if (!isObject(input)) return null;
  let content;
  let fragments;
  switch (payload.tool_name) {
    case "Write":
      content = input.content;
      break;
    case "Edit":
      fragments = [{ text: input.new_string, replaceAll: input.replace_all === true }];
      break;
    case "MultiEdit":
      fragments = Array.isArray(input.edits)
        ? input.edits.filter(isObject).map((edit) => ({ text: edit.new_string, replaceAll: edit.replace_all === true }))
        : [];
      break;
    default:
      return null;
  }
  const real = claudeMemoryFile(input.file_path, payload.cwd, env);
  if (!real) return null;
  // MEMORY.md is the index of topic files, not a memory itself.
  const file = basename(input.file_path);
  if (file.toLowerCase() === "memory.md" || basename(real).toLowerCase() === "memory.md") return null;
  if (fragments) {
    fragments = fragments.filter(({ text }) => typeof text === "string" && text.trim());
    if (!fragments.length) return null;
    try {
      const fileText = readMemoryFile(real);
      if (fileText === null) return null;
      content = editedLines(fileText, fragments);
    } catch {
      return null;
    }
  }
  if (typeof content !== "string" || !content.trim()) return null;
  return {
    source: "claude-code",
    content,
    context: `claude-code auto memory: ${file}`,
    tags: ["source:claude-code", "mirror:native-memory"],
    metadata: { source: "claude-code", file },
    timestamp: new Date().toISOString(),
  };
}

// Pi extension payload: {"toolName":"memory_write","args":{target,content,mode}}.
// Only appends (the default mode) are new facts; an overwrite replaces the
// whole of MEMORY.md, so it is not mirrored as new content.
export function extractPi(payload) {
  if (payload.toolName !== "memory_write") return null;
  const args = parseArgs(payload.args);
  if (!args || args.target !== "long_term" || typeof args.content !== "string") return null;
  if (args.mode !== undefined && args.mode !== "append") return null;
  return {
    source: "pi",
    content: args.content,
    context: "pi long-term memory",
    tags: ["source:pi", "mirror:native-memory"],
    metadata: { source: "pi" },
    timestamp: new Date().toISOString(),
  };
}

export const MODES = {
  "copilot-hook": { keyFile: "copilot.key", extract: extractCopilot },
  "claude-hook": { keyFile: "claude.key", extract: extractClaude },
  pi: { keyFile: "pi.key", extract: extractPi },
};

export function documentId(source, content) {
  return `${source}-mirror-${createHash("sha256").update(content, "utf8").digest("hex").slice(0, 32)}`;
}

// Returns {endpoint, key} or null when mirroring is not (validly) configured.
export function loadConfig(env, keyFile) {
  const dir = env.HINDSIGHT_CONFIG_DIR || (env.HOME ? join(env.HOME, ".config", "hindsight") : "");
  if (!dir || !isAbsolute(dir)) return null;
  const keyPath = join(dir, keyFile);
  const urlPath = join(dir, "mcp-url");
  if (privateFileProblem(keyPath) || privateFileProblem(urlPath)) return null;
  try {
    const key = readFileSync(keyPath, "utf8").split(/\r?\n/, 1)[0].trim();
    if (!/^[\x21-\x7e]+$/.test(key)) return null;
    const href = validatedUrl(readFileSync(urlPath, "utf8"));
    if (!href) return null;
    const url = new URL(href);
    const bank = url.pathname.split("/")[2];
    return { endpoint: `${url.origin}/v1/default/banks/${encodeURIComponent(bank)}/memories`, key };
  } catch {
    return null;
  }
}

export function buildItem(save) {
  const content = cap(redact(save.content), MAX_CONTENT_CHARS);
  if (!content) return null;
  return {
    content,
    context: save.context,
    document_id: documentId(save.source, content),
    tags: save.tags,
    metadata: save.metadata,
    timestamp: save.timestamp,
  };
}

async function retain(config, item, fetchImpl, timeoutMs) {
  try {
    const response = await fetchImpl(config.endpoint, {
      method: "POST",
      redirect: "error",
      headers: { Authorization: `Bearer ${config.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ items: [item], async: true }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    try {
      await response.body?.cancel();
    } catch { /* The response body is not needed. */ }
    return response.status >= 200 && response.status < 300;
  } catch {
    return false;
  }
}

function failureResult(mode) {
  if (mode === "copilot-hook") {
    return { stdout: `${JSON.stringify({ additionalContext: FAILURE_MESSAGE })}\n`, exitCode: 0 };
  }
  if (mode === "claude-hook") {
    return {
      stdout: `${JSON.stringify({
        hookSpecificOutput: { hookEventName: "PostToolUse", additionalContext: FAILURE_MESSAGE },
      })}\n`,
      exitCode: 0,
    };
  }
  return { stdout: "", exitCode: PI_FAILURE_EXIT };
}

// Pure entry point for tests: returns what the process should print and exit.
export async function run(mode, inputText, options = {}) {
  const quiet = { stdout: "", exitCode: 0 };
  const env = options.env ?? process.env;
  const definition = Object.hasOwn(MODES, mode) ? MODES[mode] : null;
  if (!definition || typeof inputText !== "string") return quiet;
  let payload;
  try {
    payload = JSON.parse(inputText);
  } catch {
    return quiet;
  }
  if (!isObject(payload)) return quiet;
  let item;
  let config;
  try {
    const save = definition.extract(payload, env);
    item = save ? buildItem(save) : null;
    if (!item) return quiet;
    config = loadConfig(env, definition.keyFile);
    if (!config) return quiet;
  } catch {
    return quiet;
  }
  const ok = await retain(config, item, options.fetch ?? fetch, options.timeoutMs ?? REQUEST_TIMEOUT_MS);
  return ok ? quiet : failureResult(mode);
}

async function readStdin() {
  const chunks = [];
  let size = 0;
  for await (const chunk of process.stdin) {
    size += chunk.length;
    if (size > MAX_INPUT_BYTES) return null;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

async function main() {
  const mode = process.argv[2];
  let result;
  try {
    result = await run(mode, await readStdin());
  } catch {
    result = { stdout: "", exitCode: 0 };
  }
  if (result.stdout) process.stdout.write(result.stdout);
  process.exitCode = result.exitCode;
}

// realpath permits invoking the installed symlink, without running on import.
let executable = false;
try {
  executable = process.argv[1] !== undefined &&
    realpathSync(process.argv[1]) === fileURLToPath(import.meta.url);
} catch { /* Importing needs no executable path. */ }
if (executable) await main();
