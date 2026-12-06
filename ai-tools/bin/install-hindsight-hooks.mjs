#!/usr/bin/env node
// Installs the managed hindsight-mirror hook for one harness:
//
//   install-hindsight-hooks.mjs copilot <hooks/hindsight-mirror.json> <launcher> <key-file> <url-file>
//   install-hindsight-hooks.mjs claude  <settings.json> <launcher> <key-file> <url-file>
//
// The key and URL files are validated first (never printed); an unusable pair
// skips the hook (exit 3), since the mirror would only be a silent no-op.
// The Copilot hook file is owned by this installer and replaced as a whole.
// Claude Code's settings.json is merged: every other key and hook is kept and
// the managed PostToolUse entry is added once or updated in place. Symlinked,
// non-regular or unexpectedly shaped files are left unchanged (exit 3).
// Messages are fixed strings and never include file contents.
import { randomBytes } from "node:crypto";
import { closeSync, fchmodSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { hindsightFilesProblem } from "./hindsight-config.mjs";

const SKIPPED = 3;
const HOOK_TIMEOUT_SECONDS = 15;
const CLAUDE_MATCHER = "Write|Edit|MultiEdit";

function skip(message) {
  console.error(message);
  process.exit(SKIPPED);
}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

function shellQuote(value) {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

function writeAtomic(path, text, mode) {
  const directory = dirname(path);
  mkdirSync(directory, { recursive: true });
  const temp = join(directory, `.${basename(path)}.${process.pid}.${randomBytes(6).toString("hex")}.tmp`);
  const file = openSync(temp, "wx", mode);
  try {
    writeFileSync(file, text, "utf8");
    fchmodSync(file, mode);
    fsyncSync(file);
  } finally {
    closeSync(file);
  }
  renameSync(temp, path);
}

// Returns {text, mode} for a regular file, null when missing; skips otherwise.
function readRegular(path, label) {
  let stat;
  try {
    stat = lstatSync(path);
  } catch (error) {
    if (error?.code === "ENOENT") return null;
    skip(`${label} could not be inspected; left unchanged`);
  }
  if (!stat.isFile()) skip(`${label} is a symlink or not a regular file; left unchanged`);
  return { text: readFileSync(path, "utf8"), mode: stat.mode & 0o777 };
}

function finish(path, existing, nextText, defaultMode) {
  if (existing?.text === nextText) {
    console.log("is up to date");
    return;
  }
  writeAtomic(path, nextText, existing?.mode ?? defaultMode);
  console.log(existing ? "updated" : "created");
}

function installCopilot(path, launcher) {
  const label = "Copilot hindsight-mirror hook file";
  const existing = readRegular(path, label);
  const config = {
    version: 1,
    hooks: {
      postToolUse: [{
        type: "command",
        bash: `${shellQuote(launcher)} copilot-hook`,
        matcher: "store_memory",
        timeoutSec: HOOK_TIMEOUT_SECONDS,
      }],
    },
  };
  finish(path, existing, `${JSON.stringify(config, null, 2)}\n`, 0o644);
}

const isManagedClaudeHook = (hook) => isPlainObject(hook) &&
  typeof hook.command === "string" &&
  hook.command.includes("hindsight-mirror") &&
  /(^|\s)claude-hook(\s|$)/.test(hook.command);

function installClaude(path, launcher) {
  const label = "Claude Code settings.json";
  const existing = readRegular(path, label);
  let settings = {};
  if (existing) {
    try {
      settings = JSON.parse(existing.text);
    } catch {
      skip(`${label} is not valid JSON; left unchanged`);
    }
    if (!isPlainObject(settings)) skip(`${label} is not a JSON object; left unchanged`);
  }
  if (settings.hooks === undefined) settings.hooks = {};
  if (!isPlainObject(settings.hooks)) skip(`${label} hooks is not an object; left unchanged`);
  if (settings.hooks.PostToolUse === undefined) settings.hooks.PostToolUse = [];
  const groups = settings.hooks.PostToolUse;
  if (!Array.isArray(groups)) skip(`${label} hooks.PostToolUse is not an array; left unchanged`);

  const entry = {
    matcher: CLAUDE_MATCHER,
    hooks: [{ type: "command", command: `${shellQuote(launcher)} claude-hook`, timeout: HOOK_TIMEOUT_SECONDS }],
  };
  // A managed group holds exactly the one managed hook. A managed hook mixed
  // into another group was edited by hand, so it is not rewritten.
  const owned = [];
  groups.forEach((group, index) => {
    const hooks = isPlainObject(group) && Array.isArray(group.hooks) ? group.hooks : [];
    const managed = hooks.filter(isManagedClaudeHook).length;
    if (managed === 0) return;
    if (managed !== hooks.length || hooks.length !== 1) {
      skip(`${label} has a hand-edited hindsight-mirror hook; left unchanged`);
    }
    owned.push(index);
  });
  if (owned.length === 0) {
    groups.push(entry);
  } else {
    groups[owned[0]] = entry;
    for (const index of owned.slice(1).reverse()) groups.splice(index, 1);
  }
  finish(path, existing, `${JSON.stringify(settings, null, 2)}\n`, 0o600);
}

const [harness, target, launcher, keyPath, urlPath] = process.argv.slice(2);
if (!["copilot", "claude"].includes(harness) ||
  ![target, launcher, keyPath, urlPath].every((path) => path?.startsWith("/"))) {
  console.error("usage: install-hindsight-hooks.mjs copilot|claude <absolute-target> <absolute-launcher> <absolute-key-file> <absolute-url-file>");
  process.exit(64);
}
const problem = hindsightFilesProblem(keyPath, urlPath);
if (problem) skip(problem);
try {
  if (harness === "copilot") installCopilot(target, launcher);
  else installClaude(target, launcher);
} catch {
  console.error(`failed to write the ${harness === "copilot" ? "Copilot hook file" : "Claude Code settings.json"}`);
  process.exit(1);
}
