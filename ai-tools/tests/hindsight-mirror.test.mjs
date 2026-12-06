// Tests ai-tools/bin/hindsight-mirror.mjs end to end against a stub Hindsight
// server on 127.0.0.1, using only temporary directories (never the real HOME).
// Run: node --test ai-tools/tests/hindsight-mirror.test.mjs
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { fileURLToPath } from "node:url";
import { editedLines, FAILURE_MESSAGE, MAX_CONTENT_CHARS, redact } from "../bin/hindsight-mirror.mjs";

const HELPER = join(dirname(fileURLToPath(import.meta.url)), "..", "bin", "hindsight-mirror.mjs");
const KEYS = { "copilot-hook": "copilot-key-0123-do-not-leak", "claude-hook": "claude-key-4567-do-not-leak", pi: "pi-key-89ab-do-not-leak" };
const KEY_FILES = { "copilot-hook": "copilot.key", "claude-hook": "claude.key", pi: "pi.key" };
const BANK = "personal";
const FACT = "The user prefers synthetic-fact-marker-42 for widget builds.";

const tmp = mkdtempSync(join(tmpdir(), "hindsight-mirror-test-"));
const home = join(tmp, "home");
const configDir = join(tmp, "hindsight");
const claudeDir = join(tmp, "claude");
const memoryDir = join(claudeDir, "projects", "-synthetic-project", "memory");
let server;
let port;
let requests = [];
let responseStatus = 200;

function privateFile(path, text) {
  writeFileSync(path, text);
  chmodSync(path, 0o600);
}

function writeConfig(url = `http://127.0.0.1:${port}/mcp/${BANK}/`) {
  rmSync(configDir, { recursive: true, force: true });
  mkdirSync(configDir, { recursive: true });
  for (const [mode, file] of Object.entries(KEY_FILES)) privateFile(join(configDir, file), `${KEYS[mode]}\n`);
  privateFile(join(configDir, "mcp-url"), `${url}\n`);
}

function runHelper(mode, payload, env = {}) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [HELPER, mode], {
      env: { PATH: process.env.PATH, HOME: home, HINDSIGHT_CONFIG_DIR: configDir, CLAUDE_CONFIG_DIR: claudeDir, ...env },
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("close", (code) => resolve({ code, stdout, stderr }));
    child.stdin.end(typeof payload === "string" ? payload : JSON.stringify(payload));
  });
}

function assertNoLeak(result, mode, ...secrets) {
  for (const text of [result.stdout, result.stderr]) {
    for (const secret of [KEYS[mode], FACT, `127.0.0.1:${port}`, ...secrets]) {
      assert.ok(!text.includes(secret), "output must not contain the key, URL or memory content");
    }
  }
}

const hash = (text) => createHash("sha256").update(text, "utf8").digest("hex").slice(0, 32);
const copilotPayload = (args, extra = {}) => ({
  sessionId: "s-1", timestamp: 1767225600000, cwd: tmp, toolName: "store_memory", toolArgs: args, ...extra,
});

before(async () => {
  server = createServer((request, response) => {
    let body = "";
    request.on("data", (chunk) => { body += chunk; });
    request.on("end", () => {
      requests.push({ method: request.method, url: request.url, headers: request.headers, body: JSON.parse(body) });
      response.writeHead(responseStatus, { "Content-Type": "application/json" });
      response.end("{}");
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  port = server.address().port;
  mkdirSync(home, { recursive: true });
  mkdirSync(memoryDir, { recursive: true });
});

after(() => {
  server.close();
  rmSync(tmp, { recursive: true, force: true });
});

beforeEach(() => {
  requests = [];
  responseStatus = 200;
  writeConfig();
});

test("copilot store_memory is retained with auth, tags and deterministic document id", async () => {
  for (const args of [
    { subject: "widget builds", fact: FACT, citations: "User input", reason: "durable", scope: "user" },
    JSON.stringify({ subject: "widget builds", fact: FACT, citations: "x", reason: "y", scope: "repository" }),
  ]) {
    requests = [];
    const result = await runHelper("copilot-hook", copilotPayload(args));
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
    assert.equal(requests.length, 1);
    const [request] = requests;
    assert.equal(request.method, "POST");
    assert.equal(request.url, `/v1/default/banks/${BANK}/memories`);
    assert.equal(request.headers.authorization, `Bearer ${KEYS["copilot-hook"]}`);
    assert.match(request.headers["content-type"], /^application\/json/);
    assert.equal(request.body.async, true);
    assert.equal(request.body.items.length, 1);
    const [item] = request.body.items;
    const scope = typeof args === "string" ? "repository" : "user";
    assert.equal(item.content, FACT);
    assert.equal(item.context, "copilot-cli native memory");
    assert.equal(item.document_id, `copilot-cli-mirror-${hash(FACT)}`);
    assert.deepEqual(item.tags, ["source:copilot-cli", "mirror:native-memory", `scope:${scope}`]);
    assert.equal(item.metadata.subject, "widget builds");
    for (const value of Object.values(item.metadata)) assert.equal(typeof value, "string");
    assert.equal(item.timestamp, "2026-01-01T00:00:00.000Z");
  }
});

test("copilot ignores other tools, failed calls and malformed input", async () => {
  for (const payload of [
    copilotPayload({ fact: FACT }, { toolName: "bash" }),
    copilotPayload({ fact: FACT }, { toolResult: { resultType: "failure" } }),
    copilotPayload("{not json"),
    copilotPayload({ subject: "no fact" }),
    "not json at all",
    "[]",
  ]) {
    const result = await runHelper("copilot-hook", payload);
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  }
  assert.equal(requests.length, 0);
});

test("claude writes inside auto memory are retained; other paths are ignored", async () => {
  const memoryFile = join(memoryDir, "user_preferences.md");
  writeFileSync(memoryFile, FACT);
  const payloads = [
    { tool_name: "Write", tool_input: { file_path: memoryFile, content: FACT } },
    // Relative file_path resolved against the payload cwd.
    { tool_name: "Edit", cwd: memoryDir, tool_input: { file_path: "user_preferences.md", old_string: "a", new_string: FACT } },
    { tool_name: "Write", cwd: claudeDir, tool_input: { file_path: "projects/-synthetic-project/memory/user_preferences.md", content: FACT } },
    { tool_name: "MultiEdit", tool_input: { file_path: memoryFile, edits: [{ old_string: "a", new_string: FACT }] } },
  ];
  for (const payload of payloads) {
    requests = [];
    const result = await runHelper("claude-hook", { session_id: "s", cwd: tmp, ...payload });
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
    assert.equal(requests.length, 1, `${payload.tool_name} ${payload.tool_input.file_path}`);
    const [item] = requests[0].body.items;
    assert.equal(requests[0].headers.authorization, `Bearer ${KEYS["claude-hook"]}`);
    assert.equal(item.content, FACT);
    assert.equal(item.context, "claude-code auto memory: user_preferences.md");
    assert.equal(item.document_id, `claude-code-mirror-${hash(FACT)}`);
    assert.deepEqual(item.tags, ["source:claude-code", "mirror:native-memory"]);
    assert.equal(item.metadata.file, "user_preferences.md");
  }

  requests = [];
  const index = join(memoryDir, "MEMORY.md");
  writeFileSync(index, FACT);
  const outside = join(tmp, "notes.md");
  const notMarkdown = join(memoryDir, "notes.txt");
  const settings = join(claudeDir, "settings.md");
  const escape = join(memoryDir, "escape.md");
  for (const path of [outside, notMarkdown, settings]) writeFileSync(path, FACT);
  symlinkSync(outside, escape);
  for (const payload of [
    { tool_name: "Write", tool_input: { file_path: index, content: FACT } },
    { tool_name: "Edit", cwd: memoryDir, tool_input: { file_path: "MEMORY.md", new_string: FACT } },
    { tool_name: "Write", cwd: tmp, tool_input: { file_path: "user_preferences.md", content: FACT } },
    { tool_name: "Write", tool_input: { file_path: "user_preferences.md", content: FACT } },
    { tool_name: "Write", tool_input: { file_path: outside, content: FACT } },
    { tool_name: "Write", tool_input: { file_path: notMarkdown, content: FACT } },
    { tool_name: "Write", tool_input: { file_path: settings, content: FACT } },
    { tool_name: "Write", tool_input: { file_path: escape, content: FACT } },
    { tool_name: "Write", tool_input: { file_path: join(memoryDir, "missing.md"), content: FACT } },
    { tool_name: "Read", tool_input: { file_path: memoryFile } },
    { tool_name: "Bash", tool_input: { command: `echo ${FACT} >> ${memoryFile}` } },
  ]) {
    const result = await runHelper("claude-hook", { session_id: "s", cwd: tmp, ...payload });
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  }
  assert.equal(requests.length, 0);
});

test("claude edit fragments are widened to full lines before redaction", async () => {
  const memoryFile = join(memoryDir, "wifi.md");
  writeFileSync(memoryFile, `${FACT}\npassword: hunter9-synthetic\nPIN: 5150\n`);
  for (const payload of [
    { tool_name: "Edit", tool_input: { file_path: memoryFile, old_string: "old", new_string: "hunter9-synthetic" } },
    { tool_name: "MultiEdit", tool_input: { file_path: memoryFile, edits: [{ old_string: "a", new_string: "5150" }, { old_string: "b", new_string: "hunter9" }] } },
    // A fragment missing from the file is not sent without its context.
    { tool_name: "Edit", tool_input: { file_path: memoryFile, old_string: "old", new_string: "not-in-file-synthetic" } },
  ]) {
    const result = await runHelper("claude-hook", { session_id: "s", cwd: tmp, ...payload });
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  }
  assert.equal(requests.length, 0);

  const result = await runHelper("claude-hook", {
    session_id: "s", cwd: tmp,
    tool_name: "MultiEdit",
    tool_input: { file_path: memoryFile, edits: [{ old_string: "a", new_string: "synthetic-fact-marker-42" }, { old_string: "b", new_string: "hunter9" }] },
  });
  assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].body.items[0].content, FACT);
});

test("redaction stays linear on long single lines", () => {
  const alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_";
  let base64url = "";
  for (let i = 0; i < 256 * 1024; i++) base64url += alphabet[(i * 7919) % 64];
  const spaces = " ".repeat(256 * 1024);
  for (const line of [
    base64url, "a-".repeat(128 * 1024), "a_".repeat(128 * 1024), "eyJ-".repeat(64 * 1024),
    `password:${spaces}x`, `pin${spaces}x`, `pin:${spaces}x`,
    `password for${spaces}x`, `password for x${spaces}y`, `door code${spaces}x`,
    Array.from({ length: 20000 }, (_, i) => `-----BEGIN K${i} PRIVATE KEY-----`).join("\n"),
  ]) {
    const started = Date.now();
    redact(line);
    assert.ok(Date.now() - started < 1000, "long input took over 1 s");
  }
});

test("editedLines judges fragments in whole-file context", () => {
  const file = [
    "fact one",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "AAAABBBBCCCC",
    "-----END OPENSSH PRIVATE KEY-----",
    "password:",
    "  hunter9",
    "fact two\r",
    "x 5150",
    "5150 again",
  ].join("\n");
  assert.equal(editedLines(file, ["AAAABBBBCCCC"]), "");
  assert.equal(editedLines("fact\npassword: |\n  hunter9\nnext", ["hunter9"]), "");
  // Base fragment redaction still applies when the full line would pass.
  assert.equal(editedLines("dbpassword: hunter9", ["password: hunter9"]), "");
  assert.equal(editedLines("Private key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nKEYBODY1\n-----END OPENSSH PRIVATE KEY-----", ["KEYBODY1"]), "");
  assert.equal(editedLines(file, ["hunter9"]), "");
  assert.equal(editedLines(file, ["fact one\n"]), "fact one");
  assert.equal(editedLines(file, ["two\r\nx 51"]), "fact two\nx 5150");
  assert.equal(editedLines(file, ["5150"]), "x 5150");
  assert.equal(editedLines(file, [{ text: "5150", replaceAll: true }]), "x 5150\n5150 again");
  assert.equal(editedLines(file, ["fact", "fact one"]), "fact one");
  assert.equal(editedLines(file, ["again"]), "5150 again");
  assert.equal(editedLines(file, ["missing", "", "fact two"]), "fact two");
});

test("claude edits of a link to the MEMORY.md index are ignored", async () => {
  writeFileSync(join(memoryDir, "MEMORY.md"), FACT);
  const link = join(memoryDir, "index-link.md");
  symlinkSync(join(memoryDir, "MEMORY.md"), link);
  const result = await runHelper("claude-hook", {
    session_id: "s", cwd: tmp, tool_name: "Edit", tool_input: { file_path: link, old_string: "a", new_string: FACT },
  });
  assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  assert.equal(requests.length, 0);
});

test("pi mirrors long-term memory_write only", async () => {
  let result = await runHelper("pi", { toolName: "memory_write", args: { target: "long_term", content: FACT, mode: "append" } });
  assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  assert.equal(requests.length, 1);
  const [item] = requests[0].body.items;
  assert.equal(requests[0].headers.authorization, `Bearer ${KEYS.pi}`);
  assert.equal(item.context, "pi long-term memory");
  assert.equal(item.document_id, `pi-mirror-${hash(FACT)}`);
  assert.deepEqual(item.tags, ["source:pi", "mirror:native-memory"]);

  requests = [];
  for (const payload of [
    { toolName: "memory_write", args: { target: "daily", content: FACT } },
    { toolName: "memory_write", args: { target: "long_term", content: FACT, mode: "overwrite" } },
    { toolName: "memory_write", args: { target: "long_term", content: FACT, mode: "bogus" } },
    { toolName: "scratchpad", args: { target: "long_term", content: FACT } },
  ]) {
    result = await runHelper("pi", payload);
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  }
  assert.equal(requests.length, 0);
});

test("credential-shaped lines are redacted and content is capped", async () => {
  const secrets = [
    "password = hunter2-synthetic",
    "API_KEY: synthetic-api-key-value",
    "my passphrase is correct-horse-synthetic",
    "token=abc123synthetic",
    "ghp_" + "a".repeat(36),
    "github_pat_" + "b".repeat(30),
    "sk-" + "c".repeat(24),
    "xoxb-" + "1234567890-abcdef",
    "fhmcp_" + "d".repeat(20),
    "AKIA" + "ABCDEFGHIJKLMNOP",
    "my token is synthetictokenvalue",
    "The password for wifi is correct-horse-synthetic",
    "the password for the home wifi network is hunter3",
    "pw: synthetic-pw",
    "PIN: 4821",
    "door pin = 9731",
    'pin: "2468"',
    '"pin": "1357"',
    "sim_pin: 8642",
    "WPS_PIN=12345670",
    "the pin code is 7531",
    "PIN #9182",
    "garage PIN 7364",
    "password for wifi: hunter4",
    "Password (router): hunter5",
    "DB_PASS=hunter6",
    "user/pass: admin/hunter7",
    "passcode: 2580",
    "WPA key: hunter8",
    "psk=hunter9",
    "door code is 1470",
    "garage code 3690",
    "PIN: `8520`",
    "recovery key: synthetic-recovery",
    "seed phrase: synthetic words",
    "Use access token synthetic0access0token",
    "glpat-" + "e".repeat(20),
    "hf_" + "f".repeat(34),
    "AIza" + "g".repeat(35),
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzeW50aGV0aWMifQ.c3ludGhldGljLXNpZ25hdHVyZQ",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "synthetic-private-key-body",
    "-----END OPENSSH PRIVATE KEY-----",
  ];
  const content = [FACT, ...secrets, "Second safe line."].join("\n");
  const result = await runHelper("copilot-hook", copilotPayload({ fact: content, scope: "user" }));
  assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  const [item] = requests[0].body.items;
  assert.equal(item.content, `${FACT}\nSecond safe line.`);
  assert.equal(item.document_id, `copilot-cli-mirror-${hash(item.content)}`);
  for (const secret of secrets) assert.ok(!JSON.stringify(requests[0].body).includes(secret));

  requests = [];
  const onlySecrets = await runHelper("copilot-hook", copilotPayload({ fact: secrets.join("\n") }));
  assert.deepEqual([onlySecrets.code, onlySecrets.stdout], [0, ""]);
  assert.equal(requests.length, 0);

  assert.equal(redact("password: x\nkeep"), "keep");
  // A bare label hides the value on the next line or the indented block after it.
  assert.equal(redact("a\npassword:\n  hunter9\nb"), "a\nb");
  assert.equal(redact("password:\nhunter9\nkeep"), "keep");
  assert.equal(redact("private_key: |\n  AAAA\n  BBBB\nnext: 1"), "next: 1");
  assert.equal(redact("Private key:\n-----BEGIN OPENSSH PRIVATE KEY-----\nKEYBODY1\n-----END OPENSSH PRIVATE KEY-----\nafter"), "after");
  assert.equal(redact("password:\ntoken:\nsupersecretvalue123\nkeep"), "keep");
  assert.equal(redact("secret:\n  a:\n  b\n  c\nkeep"), "keep");
  // A less-indented next line means the label had no value.
  assert.equal(redact("  password:\nnext_section:\n  foo: 1"), "next_section:\n  foo: 1");
  assert.equal(redact("password: |\n  hunter9\n  hunter10\nkeep"), "keep");
  assert.equal(redact("token: >-\n  synthetic-token\nkeep"), "keep");
  assert.equal(redact("  password:\n\thunter9\nkeep"), "keep");
  assert.equal(redact("PGPASSWORD=hunter9\nkeep"), "keep");
  // The last marker on a line decides; an inline key's body is never kept.
  assert.equal(redact("-----BEGIN OPENSSH PRIVATE KEY----- KEYBODY1 -----END OPENSSH PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("x -----END RSA PRIVATE KEY----- -----BEGIN RSA PRIVATE KEY-----\nKEYBODY2\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact(`b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ\nMII${"E".repeat(64)}\nAGE-SECRET-KEY-1${"Q".repeat(58)}\nkeep`), "keep");
  assert.equal(redact("PuTTY-User-Key-File-3: ssh-ed25519\nPrivate-Lines: 1\nPUTTYBODY1\nPrivate-MAC: abc\nkeep"), "keep");
  // Wrapped continuation lines of a headerless key are dropped with it.
  const wrapped = "QyNTUxOQAAACBzeW50aGV0aWMta2V5LWJvZHktZm9yLXRlc3Rz";
  assert.equal(redact(`b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ\n${wrapped}\n  ${wrapped}==\nkeep\n${wrapped}`), `keep\n${wrapped}`);
  assert.equal(redact(`MII${"E".repeat(64)}\n${wrapped}\nkeep`), "keep");
  assert.equal(redact(`MII${"E".repeat(64)}\n\n${wrapped}\nAAAAEC1zeW5==\nkeep`), "keep");
  assert.equal(redact(`MII${"E".repeat(64)}\n${wrapped}\nAAAAEC1z\n\nkeep`), "keep");
  assert.equal(redact("MC4CAQAwBQYDK2VwBCIEIsynthetic\nMHcCAQEEIsynthetic\nkeep"), "keep");
  assert.equal(redact(`MII${"E".repeat(64)}\n${wrapped}==\n${wrapped}\nkeep`), "keep");
  assert.equal(redact("[Interface]\nPrivateKey = yAnz5TF+lXXJte14tji3zlMNq+hd2rYUIgJBgB3fBmk=\nprivate_key: c2VjcmV0\nkeep"), "[Interface]\nkeep");
  assert.equal(redact("-----begin openssh private key-----\nKEYBODY3\n-----end openssh private key-----\nkeep"), "keep");
  // A key block closes only on its own end marker.
  assert.equal(redact("Private-MAC: y -----BEGIN RSA PRIVATE KEY-----\nKEYBODY4\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("-----BEGIN RSA PRIVATE KEY-----\nPrivate-MAC: x\nKEYBODY5\n-----END EC PRIVATE KEY-----\nKEYBODY6\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("  PuTTY-User-Key-File-3: ssh-ed25519\n  PUTTYBODY2\n  Private-MAC: abc\nkeep"), "keep");
  assert.equal(redact("-----BEGIN RSA PRIVATE KEY-----\n-----end rsa private key-----\nKEYBODY7\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("PuTTY-User-Key-File-3: x-----BEGIN RSA PRIVATE KEY-----\nPrivate-MAC: y\nKEYBODY8\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("-----begin rsa private key----------BEGIN RSA PRIVATE KEY----------end rsa private key-----\nKEYBODY9\n-----END RSA PRIVATE KEY-----\nkeep"), "keep");
  assert.equal(redact("connectionstringforproductionpostgresql://user:pass@host\nkeep"), "keep");
  assert.equal(redact("password: |2\n  hunter9\nkeep"), "keep");
  assert.equal(redact("password: | # pem\n  hunter9\nkeep"), "keep");
  assert.equal(redact("**Password:**\nhunter9\nkeep"), "keep");
  assert.equal(redact("**Password**: hunter9\nkeep"), "keep");
  assert.equal(redact("password:\n\nhunter9\nkeep"), "keep");
  // Words that merely end in "pin" are not labels.
  assert.equal(redact("Chopin:\n  - Nocturnes"), "Chopin:\n  - Nocturnes");
  // Prose about credentials without a value is kept.
  for (const prose of [
    "The user keeps every password in 1Password.",
    "The password is stored in 1Password.",
    "The user rotates API tokens monthly.",
    "The wifi password is not shared with guests.",
    "The user bypassed the cache.",
    "compass: north",
    "The passkey is stored on the iPhone.",
  ]) assert.equal(redact(prose), prose);
  requests = [];
  await runHelper("pi", { toolName: "memory_write", args: { target: "long_term", content: "x".repeat(MAX_CONTENT_CHARS + 500) } });
  assert.equal(requests[0].body.items[0].content.length, MAX_CONTENT_CHARS);
});

test("HTTP failure tells the agent through additionalContext and exits 0 (pi exits 75)", async () => {
  responseStatus = 500;
  const copilot = await runHelper("copilot-hook", copilotPayload({ fact: FACT }));
  assert.equal(copilot.code, 0);
  assert.deepEqual(JSON.parse(copilot.stdout), { additionalContext: FAILURE_MESSAGE });
  assertNoLeak(copilot, "copilot-hook");

  const memoryFile = join(memoryDir, "user_preferences.md");
  writeFileSync(memoryFile, FACT);
  const claude = await runHelper("claude-hook", { tool_name: "Write", tool_input: { file_path: memoryFile, content: FACT } });
  assert.equal(claude.code, 0);
  assert.deepEqual(JSON.parse(claude.stdout), {
    hookSpecificOutput: { hookEventName: "PostToolUse", additionalContext: FAILURE_MESSAGE },
  });
  assertNoLeak(claude, "claude-hook");

  const pi = await runHelper("pi", { toolName: "memory_write", args: { target: "long_term", content: FACT } });
  assert.deepEqual([pi.code, pi.stdout, pi.stderr], [75, "", ""]);
});

test("unreachable server is a reported failure, not a crash", async () => {
  writeConfig("http://127.0.0.1:1/mcp/personal/");
  const result = await runHelper("copilot-hook", copilotPayload({ fact: FACT }));
  assert.equal(result.code, 0);
  assert.deepEqual(JSON.parse(result.stdout), { additionalContext: FAILURE_MESSAGE });
  assertNoLeak(result, "copilot-hook");
});

test("missing or invalid configuration is a silent no-op", async () => {
  const cases = [
    () => rmSync(join(configDir, "copilot.key")),
    () => rmSync(join(configDir, "mcp-url")),
    () => chmodSync(join(configDir, "copilot.key"), 0o644),
    () => privateFile(join(configDir, "mcp-url"), `http://memory.example.test/mcp/${BANK}/\n`),
    () => privateFile(join(configDir, "mcp-url"), `https://user:pw@memory.example.test/mcp/${BANK}/\n`),
    () => {
      rmSync(join(configDir, "copilot.key"));
      privateFile(join(tmp, "real.key"), "k\n");
      symlinkSync(join(tmp, "real.key"), join(configDir, "copilot.key"));
    },
  ];
  for (const breakConfig of cases) {
    writeConfig();
    rmSync(join(tmp, "real.key"), { force: true });
    breakConfig();
    const result = await runHelper("copilot-hook", copilotPayload({ fact: FACT }));
    assert.deepEqual([result.code, result.stdout, result.stderr], [0, "", ""]);
  }
  const unset = await runHelper("copilot-hook", copilotPayload({ fact: FACT }), { HINDSIGHT_CONFIG_DIR: "" });
  assert.deepEqual([unset.code, unset.stdout, unset.stderr], [0, "", ""]);
  const unknownMode = await runHelper("bogus", copilotPayload({ fact: FACT }));
  assert.deepEqual([unknownMode.code, unknownMode.stdout, unknownMode.stderr], [0, "", ""]);
  assert.equal(requests.length, 0);
});
