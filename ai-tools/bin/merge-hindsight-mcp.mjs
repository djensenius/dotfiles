#!/usr/bin/env node
// Registers the managed `hindsight` server in Pi's user mcp.json from two
// owner-only local files. The key is never written, printed, or passed as an
// argument: Pi reads it from the key file at connect time through a `!command`
// header. Messages never include the URL or key. Any existing `hindsight`
// entry is replaced by the managed shape; other servers are preserved.
import { chmodSync, closeSync, fchmodSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { randomBytes } from "node:crypto";

const SKIPPED = 3;
const DESCRIPTION = "Shared personal long-term memory (Hindsight): recall and retain durable facts about the user across assistants.";
const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

function skip(message) {
  console.error(message);
  process.exit(SKIPPED);
}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

function requirePrivateFile(path, label) {
  let stat;
  try {
    stat = lstatSync(path);
  } catch {
    skip(`Hindsight ${label} file is missing or unreadable`);
  }
  if (!stat.isFile()) skip(`Hindsight ${label} file must be a regular file, not a symlink`);
  if (typeof process.getuid === "function" && stat.uid !== process.getuid()) {
    skip(`Hindsight ${label} file must be owned by the current user`);
  }
  if ((stat.mode & 0o077) !== 0) {
    skip(`Hindsight ${label} file must not be accessible by group or others (chmod 600)`);
  }
  if (stat.size === 0) skip(`Hindsight ${label} file is empty`);
}

function validatedUrl(text) {
  const raw = text.split(/\r?\n/, 1)[0].trim();
  let url;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  const secure = url.protocol === "https:" ||
    (url.protocol === "http:" && LOOPBACK_HOSTS.has(url.hostname));
  if (!secure) return null;
  if (url.username || url.password) return null;
  if (url.search || url.hash || raw.includes("?") || raw.includes("#")) return null;
  if (!/^\/mcp\/[A-Za-z0-9_.-]+\/$/.test(url.pathname)) return null;
  if (url.pathname === "/mcp/./" || url.pathname === "/mcp/../") return null;
  return url.href;
}

function shellQuote(value) {
  return `'${value.replaceAll("'", "'\\''")}'`;
}

// Prefer a $HOME-relative path so the config does not embed the account name.
// Pi runs header commands with /bin/sh and its own environment.
function keyPathExpression(keyPath) {
  const home = process.env.HOME;
  if (home && home.startsWith("/") && keyPath.startsWith(`${home.replace(/\/+$/, "")}/`)) {
    const relative = keyPath.slice(home.replace(/\/+$/, "").length + 1);
    if (/^[A-Za-z0-9._/-]+$/.test(relative)) return `"$HOME/${relative}"`;
  }
  return shellQuote(keyPath);
}

function writeAtomic(path, text, mode) {
  const directory = dirname(path);
  mkdirSync(directory, { recursive: true });

  const temp = join(
    directory,
    `.${basename(path)}.${process.pid}.${randomBytes(6).toString("hex")}.tmp`,
  );
  const file = openSync(temp, "wx", mode);
  try {
    writeFileSync(file, text, "utf8");
    fchmodSync(file, mode);
    fsyncSync(file);
  } finally {
    closeSync(file);
  }

  renameSync(temp, path);
  try {
    const dir = openSync(directory, "r");
    try {
      fsyncSync(dir);
    } finally {
      closeSync(dir);
    }
  } catch (error) {
    if (error?.code !== "EINVAL" && error?.code !== "EISDIR") throw error;
  }
}

const [target, keyPath, urlPath] = process.argv.slice(2);
if (!target || !keyPath?.startsWith("/") || !urlPath?.startsWith("/")) {
  console.error("usage: merge-hindsight-mcp.mjs <mcp-json> <absolute-key-file> <absolute-url-file>");
  process.exit(64);
}

requirePrivateFile(keyPath, "key");
requirePrivateFile(urlPath, "URL");

let url;
try {
  url = validatedUrl(readFileSync(urlPath, "utf8"));
} catch {
  url = null;
}
if (!url) {
  skip("Hindsight URL is invalid: use https (http only on localhost), no credentials, query or fragment, and a /mcp/<bank>/ path");
}

const server = {
  description: DESCRIPTION,
  url,
  headers: {
    Authorization: `!{ printf 'Bearer '; head -n 1 ${keyPathExpression(keyPath)}; }`,
  },
};

// Like the Copilot settings preflight, never replace a symlinked (possibly
// dangling) or otherwise non-regular config with a regular file.
let targetStat = null;
try {
  targetStat = lstatSync(target);
} catch (error) {
  if (error?.code !== "ENOENT") skip("Pi mcp.json could not be inspected; left unchanged");
}
if (targetStat && !targetStat.isFile()) {
  skip("Pi mcp.json is a symlink or not a regular file; left unchanged");
}

try {
  const existingText = targetStat ? readFileSync(target, "utf8") : null;
  let config = {};
  if (existingText !== null) {
    try {
      config = JSON.parse(existingText);
    } catch {
      throw new Error("existing Pi mcp.json is not valid JSON; left unchanged");
    }
    if (!isPlainObject(config)) throw new Error("existing Pi mcp.json is not a JSON object; left unchanged");
  }
  if (config.mcpServers === undefined) config.mcpServers = {};
  if (!isPlainObject(config.mcpServers)) {
    throw new Error("existing Pi mcp.json mcpServers is not an object; left unchanged");
  }
  config.mcpServers.hindsight = server;

  const nextText = `${JSON.stringify(config, null, 2)}\n`;
  if (existingText === nextText) {
    if ((statSync(target).mode & 0o077) !== 0) chmodSync(target, 0o600);
    console.log("is up to date");
    process.exit(0);
  }
  // mcp.json can hold other secrets, so it is always kept owner-only.
  writeAtomic(target, nextText, 0o600);
  console.log(existingText === null ? "created" : "updated");
} catch (error) {
  console.error(error instanceof Error && error.message.includes("left unchanged")
    ? error.message
    : "failed to write Pi mcp.json");
  process.exit(1);
}
