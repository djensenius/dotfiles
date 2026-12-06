#!/usr/bin/env node
// Registers the shared Hindsight MCP server for Copilot CLI or Claude Code:
//
//   register-hindsight-mcp.mjs copilot <mcp-config.json> <key-file> <url-file>
//   register-hindsight-mcp.mjs claude  <.claude.json>    <key-file> <url-file>
//
// Ensures mcpServers.hindsight = {"type":"http","url":<url>,"headers":
// {"Authorization":"Bearer <key>"}}, the same shape as docker-images
// hindsight/install-clients.py. The key is read here from its owner-only file,
// never taken from argv, and neither the key nor the URL is ever printed.
//
// An identical entry is left alone; a different one is never replaced. Every
// other key is preserved. The file is replaced atomically, only if it did not
// change meanwhile, and kept at mode 600. Exit 0 prints "added" or
// "is up to date"; exit 3 means skipped and unchanged (fixed message on
// stderr); exit 1 means a write failed.
import { randomBytes } from "node:crypto";
import { chmodSync, closeSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { hindsightFilesProblem } from "./hindsight-config.mjs";

const SKIPPED = 3;
const CLIENTS = {
  copilot: { label: "Copilot CLI mcp-config.json", createIfMissing: true },
  claude: { label: "Claude Code .claude.json", createIfMissing: false },
};

class Skip extends Error {}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

function deepEqual(a, b) {
  if (a === b) return true;
  if (Array.isArray(a) || Array.isArray(b)) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length &&
      a.every((value, index) => deepEqual(value, b[index]));
  }
  if (!isPlainObject(a) || !isPlainObject(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length &&
    keys.every((key) => Object.hasOwn(b, key) && deepEqual(a[key], b[key]));
}

// Returns the file's bytes, or null when it does not exist; skips for
// symlinks and other non-regular paths.
function readRegular(path, label) {
  let stat;
  try {
    stat = lstatSync(path);
  } catch (error) {
    if (error?.code === "ENOENT") return null;
    throw new Skip(`${label} could not be inspected; left unchanged`);
  }
  if (!stat.isFile()) throw new Skip(`${label} is a symlink or not a regular file; left unchanged`);
  return readFileSync(path);
}

function readServer(keyPath, urlPath) {
  const problem = hindsightFilesProblem(keyPath, urlPath);
  if (problem) throw new Skip(`${problem}; skipped`);
  const key = readFileSync(keyPath, "utf8").split(/\r?\n/, 1)[0].trim();
  const url = readFileSync(urlPath, "utf8").split(/\r?\n/, 1)[0].trim();
  return { type: "http", url, headers: { Authorization: `Bearer ${key}` } };
}

// Writes a temp file in the same directory, then renames it over the target
// only if the target still holds the bytes it was read with.
function replaceIfUnchanged(path, before, text, label) {
  const directory = dirname(path);
  mkdirSync(directory, { recursive: true });
  const temp = join(directory, `.${basename(path)}.${process.pid}.${randomBytes(6).toString("hex")}.tmp`);
  const file = openSync(temp, "wx", 0o600);
  try {
    try {
      writeFileSync(file, text, "utf8");
      fsyncSync(file);
    } finally {
      closeSync(file);
    }
    chmodSync(temp, 0o600);
    const current = readRegular(path, label);
    const unchanged = before === null ? current === null : current !== null && current.equals(before);
    if (!unchanged) throw new Skip(`${label} changed during installation; left unchanged, re-run the installer`);
    renameSync(temp, path);
  } finally {
    rmSync(temp, { force: true });
  }
}

function register(client, target, keyPath, urlPath) {
  const { label, createIfMissing } = CLIENTS[client];
  const before = readRegular(target, label);
  if (before === null && !createIfMissing) {
    throw new Skip("Claude Code is not initialised (no .claude.json); start Claude Code once, then re-run the installer");
  }
  const server = readServer(keyPath, urlPath);

  let config = {};
  if (before !== null) {
    try {
      config = JSON.parse(before.toString("utf8"));
    } catch {
      throw new Skip(`${label} is not valid JSON; left unchanged`);
    }
    if (!isPlainObject(config)) throw new Skip(`${label} is not a JSON object; left unchanged`);
  }
  if (config.mcpServers === undefined) config.mcpServers = {};
  if (!isPlainObject(config.mcpServers)) throw new Skip(`${label} mcpServers is not an object; left unchanged`);

  const existing = config.mcpServers.hindsight;
  if (existing !== undefined) {
    if (!deepEqual(existing, server)) {
      throw new Skip(`${label} already has a different hindsight registration; left unchanged`);
    }
    if ((lstatSync(target).mode & 0o077) !== 0) chmodSync(target, 0o600);
    return "is up to date";
  }
  config.mcpServers.hindsight = server;
  replaceIfUnchanged(target, before, `${JSON.stringify(config, null, 2)}\n`, label);
  return "added";
}

const [client, target, keyPath, urlPath] = process.argv.slice(2);
if (!Object.hasOwn(CLIENTS, client ?? "") || ![target, keyPath, urlPath].every((path) => path?.startsWith("/"))) {
  console.error("usage: register-hindsight-mcp.mjs copilot|claude <absolute-config> <absolute-key-file> <absolute-url-file>");
  process.exit(64);
}
try {
  console.log(register(client, target, keyPath, urlPath));
} catch (error) {
  if (error instanceof Skip) {
    console.error(error.message);
    process.exit(SKIPPED);
  }
  console.error(`failed to write the ${CLIENTS[client].label}; left unchanged`);
  process.exit(1);
}
