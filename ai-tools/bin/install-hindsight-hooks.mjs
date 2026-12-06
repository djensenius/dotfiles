#!/usr/bin/env node
// Installs the managed hindsight-mirror hook for one harness:
//
//   install-hindsight-hooks.mjs copilot <hooks/hindsight-mirror.json> <launcher> <key-file> <url-file> [config-dir]
//   install-hindsight-hooks.mjs claude  <settings.json> <launcher> <key-file> <url-file> [config-dir]
//   install-hindsight-hooks.mjs pi      <hindsight-mirror.json> <launcher> <key-file> <url-file> [config-dir]
//   install-hindsight-hooks.mjs --unvalidated copilot|claude|pi <target> <launcher> <key-file> <url-file> <config-dir>
//
// The key and URL files are validated first (never printed); an unusable pair
// skips the hook (exit 3), since the mirror would only be a silent no-op.
// A config-dir is given only for a non-default HINDSIGHT_CONFIG_DIR: the hook
// commands then set it for the launcher, and for Pi it is recorded in the
// agent's hindsight-mirror.json, which the extension reads. Without one, Pi's
// hindsight-mirror.json is removed if present (no validation is needed).
// --unvalidated is for a selected custom directory that lacks the harness's
// key or mcp-url: nothing is validated, an existing Copilot or Claude Code
// hook is repointed at that directory (none is added), and Pi's record is
// written. No harness then falls back to the default directory (a different
// bank); mirroring stays off until the files exist.
// The Copilot hook file is owned by this installer and replaced as a whole.
// Claude Code's settings.json is merged: every other key and hook is kept and
// the managed PostToolUse entry is added once or updated in place. Symlinked,
// non-regular or unexpectedly shaped files are left unchanged (exit 3).
// Messages are fixed strings and never include file contents.
import { randomBytes } from "node:crypto";
import { closeSync, fchmodSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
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

// The current text of path, null when missing, undefined when it is not a
// regular file or cannot be read.
function currentText(path) {
  try {
    if (!lstatSync(path).isFile()) return undefined;
    return readFileSync(path, "utf8");
  } catch (error) {
    return error?.code === "ENOENT" ? null : undefined;
  }
}

// Writes a temp file in the same directory, then renames it over the target
// only if the target still holds the text it was read with, so a concurrent
// edit (for example by a running client) is not overwritten.
function writeAtomic(path, text, mode, before, label) {
  const directory = dirname(path);
  mkdirSync(directory, { recursive: true });
  const temp = join(directory, `.${basename(path)}.${process.pid}.${randomBytes(6).toString("hex")}.tmp`);
  let changed = false;
  try {
    const file = openSync(temp, "wx", mode);
    try {
      writeFileSync(file, text, "utf8");
      fchmodSync(file, mode);
      fsyncSync(file);
    } finally {
      closeSync(file);
    }
    changed = currentText(path) !== before;
    if (!changed) renameSync(temp, path);
  } finally {
    try {
      unlinkSync(temp);
    } catch {
      // Already renamed into place.
    }
  }
  if (changed) skip(`${label} changed during installation; left unchanged, re-run the installer`);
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

function finish(path, existing, nextText, defaultMode, label) {
  if (existing?.text === nextText) {
    console.log("is up to date");
    return;
  }
  writeAtomic(path, nextText, existing?.mode ?? defaultMode, existing?.text ?? null, label);
  console.log(existing ? "updated" : "created");
}

function hookCommand(launcher, mode, configDir) {
  const command = `${shellQuote(launcher)} ${mode}`;
  return configDir ? `HINDSIGHT_CONFIG_DIR=${shellQuote(configDir)} ${command}` : command;
}

function installCopilot(path, launcher, configDir, onlyExisting) {
  const label = "Copilot hindsight-mirror hook file";
  const existing = readRegular(path, label);
  if (onlyExisting && !existing) {
    console.log("not present");
    return;
  }
  const config = {
    version: 1,
    hooks: {
      postToolUse: [{
        type: "command",
        bash: hookCommand(launcher, "copilot-hook", configDir),
        matcher: "store_memory",
        timeoutSec: HOOK_TIMEOUT_SECONDS,
      }],
    },
  };
  finish(path, existing, `${JSON.stringify(config, null, 2)}\n`, 0o644, label);
}

const isManagedClaudeHook = (hook) => isPlainObject(hook) &&
  typeof hook.command === "string" &&
  hook.command.includes("hindsight-mirror") &&
  /(^|\s)claude-hook(\s|$)/.test(hook.command);

function installClaude(path, launcher, configDir, onlyExisting) {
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
    hooks: [{ type: "command", command: hookCommand(launcher, "claude-hook", configDir), timeout: HOOK_TIMEOUT_SECONDS }],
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
  if (owned.length === 0 && onlyExisting) {
    console.log("not present");
    return;
  }
  if (owned.length === 0) {
    groups.push(entry);
  } else {
    groups[owned[0]] = entry;
    for (const index of owned.slice(1).reverse()) groups.splice(index, 1);
  }
  finish(path, existing, `${JSON.stringify(settings, null, 2)}\n`, 0o600, label);
}

// Records a non-default config directory for the Pi extension.
function installPi(path, configDir) {
  const label = "Pi hindsight-mirror.json";
  const existing = readRegular(path, label);
  finish(path, existing, `${JSON.stringify({ hindsightConfigDir: configDir }, null, 2)}\n`, 0o600, label);
}

// The default config directory needs no Pi file; remove a stale one.
function removePi(path) {
  const existing = readRegular(path, "Pi hindsight-mirror.json");
  if (!existing) {
    console.log("is up to date");
    return;
  }
  unlinkSync(path);
  console.log("removed");
}

const LABELS = { copilot: "Copilot hook file", claude: "Claude Code settings.json", pi: "Pi hindsight-mirror.json" };
const args = process.argv.slice(2);
const unvalidated = args[0] === "--unvalidated";
if (unvalidated) args.shift();
const [harness, target, launcher, keyPath, urlPath, configDir] = args;
if (!Object.hasOwn(LABELS, harness) ||
  ![target, launcher, keyPath, urlPath].every((path) => path?.startsWith("/")) ||
  (configDir !== undefined && !configDir.startsWith("/")) ||
  (unvalidated && !configDir)) {
  console.error("usage: install-hindsight-hooks.mjs [--unvalidated] copilot|claude|pi <absolute-target> <absolute-launcher> <absolute-key-file> <absolute-url-file> [absolute-config-dir]");
  process.exit(64);
}
if (!unvalidated && (harness !== "pi" || configDir)) {
  const problem = hindsightFilesProblem(keyPath, urlPath);
  if (problem) skip(problem);
}
try {
  if (harness === "copilot") installCopilot(target, launcher, configDir, unvalidated);
  else if (harness === "claude") installClaude(target, launcher, configDir, unvalidated);
  else if (configDir) installPi(target, configDir);
  else removePi(target);
} catch {
  console.error(`failed to write the ${LABELS[harness]}`);
  process.exit(1);
}
