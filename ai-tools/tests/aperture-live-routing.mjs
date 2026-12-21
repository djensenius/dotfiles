#!/usr/bin/env node
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { lstatSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";
import assert from "node:assert/strict";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const scratch = join(root, `.aperture-live-${process.pid}-${randomBytes(6).toString("hex")}`);
const available = (name) => {
  const result = spawnSync("which", [name], { encoding: "utf8" });
  return result.status === 0 ? result.stdout.trim() : null;
};
const clients = { pi: available("pi"), claude: available("claude") };
for (const [name, path] of Object.entries(clients)) {
  if (!path) console.log(`SKIP: ${name} executable not installed; request routing not verified`);
}

if (Object.values(clients).some(Boolean)) {
  mkdirSync(scratch, { mode: 0o700 });
  const scratchIdentity = lstatSync(scratch);
  const env = {
    HOME: scratch,
    TMPDIR: scratch,
    TMP: scratch,
    TEMP: scratch,
    PATH: process.env.PATH,
    PI_CODING_AGENT_DIR: join(scratch, ".pi/agent"),
    CLAUDE_CONFIG_DIR: join(scratch, ".claude"),
    XDG_CONFIG_HOME: join(scratch, ".config"),
    XDG_CACHE_HOME: join(scratch, ".cache"),
    XDG_DATA_HOME: join(scratch, ".local/share"),
    GIT_CEILING_DIRECTORIES: root,
    PI_OFFLINE: "1",
    PI_TELEMETRY: "0",
    NO_PROXY: "127.0.0.1,localhost",
    DISABLE_TELEMETRY: "1",
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  };
  const requests = [];
  const server = createServer((req, res) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(chunk));
    req.on("end", () => {
      try {
        const body = JSON.parse(Buffer.concat(chunks).toString());
        requests.push({ path: req.url, headers: req.headers, body });
        const message = { id: "msg_stub", type: "message", role: "assistant", model: "stub", content: [], stop_reason: null, stop_sequence: null, usage: { input_tokens: 1, output_tokens: 1 } };
        if (!body.stream) {
          res.writeHead(200, { "content-type": "application/json" });
          res.end(JSON.stringify({ ...message, content: [{ type: "text", text: "stub response" }], stop_reason: "end_turn" }));
          return;
        }
        const events = [
          ["message_start", { type: "message_start", message }],
          ["content_block_start", { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } }],
          ["content_block_delta", { type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "stub response" } }],
          ["content_block_stop", { type: "content_block_stop", index: 0 }],
          ["message_delta", { type: "message_delta", delta: { stop_reason: "end_turn", stop_sequence: null }, usage: { output_tokens: 1 } }],
          ["message_stop", { type: "message_stop" }],
        ];
        res.writeHead(200, { "content-type": "text/event-stream" });
        res.end(events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join(""));
      } catch {
        res.writeHead(400).end();
      }
    });
  });
  try {
    await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
    const url = `http://127.0.0.1:${server.address().port}`;
    Object.assign(env, { HTTP_PROXY: url, HTTPS_PROXY: url, http_proxy: url, https_proxy: url, no_proxy: env.NO_PROXY });
    const configured = spawnSync(process.execPath, [join(root, "ai-tools/bin/aperture-config.mjs"), "apply"], { env, encoding: "utf8" });
    assert.equal(configured.status, 0, configured.stderr);
    for (const [file, edit] of [
      [join(env.PI_CODING_AGENT_DIR, "models.json"), (v) => { v.providers["aperture-anthropic"].baseUrl = url; }],
      [join(env.CLAUDE_CONFIG_DIR, "settings.json"), (v) => { v.env.ANTHROPIC_BASE_URL = url; }],
    ]) {
      const value = JSON.parse(readFileSync(file, "utf8"));
      edit(value);
      writeFileSync(file, JSON.stringify(value));
    }
    async function run(name, args, model, thinking = "medium") {
      requests.length = 0;
      const child = spawn(clients[name], args, { cwd: scratch, env, stdio: ["ignore", "pipe", "pipe"] });
      let output = "";
      child.stdout.on("data", (chunk) => { output += chunk; });
      child.stderr.on("data", (chunk) => { output += chunk; });
      const timer = setTimeout(() => child.kill("SIGKILL"), 45000);
      const status = await new Promise((ok, reject) => {
        child.on("error", reject);
        child.on("close", ok);
      }).finally(() => clearTimeout(timer));
      assert.equal(status, 0, `${name} failed: ${output.slice(-3000)}`);
      const request = requests.find((entry) => entry.path?.startsWith("/v1/messages") && entry.body.model === model);
      assert.ok(request, `${name} did not send model ${model} to the loopback Messages API`);
      if (name === "pi") {
        assert.equal(request.headers["x-api-key"], "not-required");
        if (thinking === "off") {
          assert.equal(request.body.thinking?.type, "disabled");
          assert.equal(request.body.output_config?.effort, undefined);
        } else if (model.startsWith("anthropic/")) {
          assert.equal(request.body.thinking?.type, "adaptive");
          assert.equal(request.body.output_config?.effort, thinking);
        } else {
          assert.equal(request.body.thinking?.type, "enabled");
          assert.ok(request.body.thinking.budget_tokens > 0);
          assert.equal(request.body.output_config?.effort, undefined);
        }
      }
      else assert.equal(request.headers.authorization, "Bearer -");
      assert.match(output, /stub response/);
      console.log(`PASS: ${name} sent ${model}${name === "pi" ? ` (${thinking})` : ""} to loopback Messages API`);
    }
    if (clients.pi) {
      const piArgs = ["--no-session", "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-context-files", "--no-tools", "--offline"];
      for (const model of [
        "openai/gpt-6.2-sol", "openai/gpt-6.1-sol", "openai/gpt-6-luna", "google/gemini-4-neon", "google/gemini-4-argon",
        "anthropic/claude-sonnet-5.6", "anthropic/claude-sonnet-5.5", "anthropic/claude-opus-5.5", "openai/gpt-6.2-astra",
      ]) {
        await run("pi", [...piArgs, "--model", `aperture-anthropic/${model}`, "--thinking", "medium", "-p", "Say hello"], model);
      }
      await run("pi", [...piArgs, "--model", "aperture-anthropic/anthropic/claude-sonnet-5.6", "--thinking", "xhigh", "-p", "Say hello"], "anthropic/claude-sonnet-5.6", "xhigh");
      await run("pi", [...piArgs, "--model", "aperture-anthropic/anthropic/claude-opus-5.5", "--thinking", "xhigh", "-p", "Say hello"], "anthropic/claude-opus-5.5", "xhigh");
      await run("pi", [...piArgs, "--model", "aperture-anthropic/openai/gpt-6-luna", "--thinking", "off", "-p", "Say hello"], "openai/gpt-6-luna", "off");
    }
    if (clients.claude) {
      const claudeArgs = ["--setting-sources", "user", "--strict-mcp-config", "--tools", "", "--no-session-persistence", "--print", "Say hello"];
      await run("claude", claudeArgs, "anthropic/claude-opus-5.5");
      await run("claude", ["--model", "opus", ...claudeArgs], "anthropic/claude-opus-5.5");
      await run("claude", ["--model", "sonnet", ...claudeArgs], "anthropic/claude-sonnet-5.6");
    }
  } finally {
    await new Promise((ok) => server.close(ok));
    const current = lstatSync(scratch, { throwIfNoEntry: false });
    if (current && current.dev === scratchIdentity.dev && current.ino === scratchIdentity.ino) {
      rmSync(scratch, { recursive: true });
    } else if (current) {
      console.error(`Not removing replaced test directory: ${scratch}`);
    }
  }
}
