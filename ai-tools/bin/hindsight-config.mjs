// Shared validation for the owner-only Hindsight key and MCP URL files.
// Results never include file contents, so callers can report them safely.
import { lstatSync, readFileSync } from "node:fs";

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

// Returns null for a private, non-empty regular file owned by the current
// user, otherwise one of: "missing", "not-regular", "owner", "mode", "empty".
export function privateFileProblem(path) {
  let stat;
  try {
    stat = lstatSync(path);
  } catch {
    return "missing";
  }
  if (!stat.isFile()) return "not-regular";
  if (typeof process.getuid === "function" && stat.uid !== process.getuid()) return "owner";
  if ((stat.mode & 0o077) !== 0) return "mode";
  if (stat.size === 0) return "empty";
  return null;
}

// Returns the normalised MCP URL from the first line of the URL file, or null
// unless it is https (http only on loopback) without credentials, query or
// fragment and with a /mcp/<bank>/ path.
export function validatedUrl(text) {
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

// Returns null when the key and URL files are both usable, otherwise a fixed
// message (never containing either file's contents) for installer warnings.
export function hindsightFilesProblem(keyPath, urlPath) {
  for (const [path, name] of [[keyPath, "key"], [urlPath, "URL"]]) {
    if (privateFileProblem(path)) {
      return `Hindsight ${name} file must be a non-empty regular file owned by you with mode 600`;
    }
  }
  try {
    const key = readFileSync(keyPath, "utf8").split(/\r?\n/, 1)[0].trim();
    if (!/^[\x21-\x7e]+$/.test(key)) return "Hindsight key file must hold one printable ASCII token";
    if (!validatedUrl(readFileSync(urlPath, "utf8"))) {
      return "Hindsight URL is invalid: use https (http only on localhost), no credentials, query or fragment, and a /mcp/<bank>/ path";
    }
  } catch {
    return "Hindsight key or URL file could not be read";
  }
  return null;
}
