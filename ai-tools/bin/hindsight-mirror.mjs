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
import { readFileSync, realpathSync } from "node:fs";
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

const PRIVATE_KEY_BEGIN = /-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----/;
const PRIVATE_KEY_END = /-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----/;
// Any line matching one of these is dropped entirely, never partially kept.
// Prose such as "the password is stored in 1Password" names no value.
const NO_VALUE = "(?!(?:stored|kept|saved|managed|in|on|at|not|never|required|rotated|changed|set|the same)\\b)";
const SECRET_WORD = "(?:password|passphrase|passwd|pw|pwd|pin|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|(?:access|refresh|auth|api|personal access)?[ _-]?token|credentials?)";
const SECRET_LINE_PATTERNS = [
  /\b(?:[a-z0-9]+[_-])*(?:password|passphrase|passwd|pw|pwd|api[ _-]?key|access[ _-]?key|secret(?:[ _-]?key)?|client[ _-]?secret|token|credentials?)\b["']?\s*[:=]\s*\S/i,
  // "my token is X", "the password for wifi is X", "the API key was X".
  new RegExp(`\\b${SECRET_WORD}(?:\\s+(?:for|of|to)\\s+[^\\s:=]+(?:\\s+[^\\s:=]+){0,3}?)?\\s+(?:is|was|are|=)\\s+${NO_VALUE}\\S`, "i"),
  // "access token X", "api key X" followed directly by a token-like value.
  /\b(?:access|refresh|auth|api|bearer|personal access)[ _-]?(?:token|key)\s+[A-Za-z0-9._~+/=-]*[0-9][A-Za-z0-9._~+/=-]{7,}/i,
  /\bpin(?:[ _-]?(?:code|number))?\b["']?\s*[:=]\s*\d/i,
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
  /\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}/,
  /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/,
  /\b[a-z][a-z0-9+.-]*:\/\/[^\s/@:]+:[^\s/@]+@/i,
];

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

// Drops private key blocks and credential-shaped lines.
export function redact(text) {
  if (typeof text !== "string") return "";
  const kept = [];
  let inPrivateKey = false;
  for (const line of text.replace(/\r\n?/g, "\n").split("\n")) {
    if (inPrivateKey) {
      if (PRIVATE_KEY_END.test(line)) inPrivateKey = false;
      continue;
    }
    if (PRIVATE_KEY_BEGIN.test(line)) {
      inPrivateKey = !PRIVATE_KEY_END.test(line);
      continue;
    }
    if (SECRET_LINE_PATTERNS.some((pattern) => pattern.test(line))) continue;
    kept.push(line);
  }
  return kept.join("\n").trim();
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
// "password:") is outside the fragment, so each fragment is widened to the
// full lines it occupies in the edited file before redaction. A fragment that
// cannot be located is dropped rather than sent without its context.
export function editedLines(fileText, fragments) {
  const text = fileText.replace(/\r\n?/g, "\n");
  const out = [];
  for (const fragment of fragments) {
    const needle = fragment.replace(/\r\n?/g, "\n");
    const at = text.indexOf(needle);
    if (at < 0) continue;
    const start = text.lastIndexOf("\n", at - 1) + 1;
    const newline = text.indexOf("\n", at + needle.length);
    const end = newline < 0 ? text.length : newline;
    out.push(text.slice(start, end));
  }
  return out.join("\n\n");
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
      fragments = [input.new_string];
      break;
    case "MultiEdit":
      fragments = Array.isArray(input.edits)
        ? input.edits.map((edit) => (isObject(edit) ? edit.new_string : undefined))
        : [];
      break;
    default:
      return null;
  }
  const real = claudeMemoryFile(input.file_path, payload.cwd, env);
  if (!real) return null;
  // MEMORY.md is the index of topic files, not a memory itself.
  const file = basename(input.file_path);
  if (file.toLowerCase() === "memory.md") return null;
  if (fragments) {
    fragments = fragments.filter((text) => typeof text === "string" && text.trim());
    if (!fragments.length) return null;
    try {
      content = editedLines(readFileSync(real, "utf8"), fragments);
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
