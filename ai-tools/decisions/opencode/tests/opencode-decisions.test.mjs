import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  POLICY,
  QUESTIONS,
  ROLES,
  adviseDelegation,
  createDecisionModel,
  detectWorkSignals,
  parseCliArgs,
  resolveBaseURL,
  runCli,
  validateDecisionResponse,
} from "../cli.mjs";

const SUMMARY = "Inspect synthetic module boundaries and report relevant file paths before planning.";
const CLEAN_CWD = "/tmp/personal-dotfiles-test";

function makeTempHome() {
  return mkdtempSync(join(tmpdir(), "opencode-decisions-test-"));
}

function makeWireResponse({
  role = "scout",
  topProb = 0.94,
  confidence = 0.91,
  usefulProb = 0.96,
  model = "gpt-6-luna",
} = {}) {
  const rest = Number(((1 - topProb) / 3).toFixed(6));
  const adjustedTop = Number((1 - rest * 3).toFixed(6));
  return {
    model,
    answers: [
      {
        type: "choice",
        name: "route",
        choice: role,
        confidence,
        probabilities: ROLES.map((value) => ({
          value,
          probability: value === role ? adjustedTop : rest,
        })),
      },
      {
        type: "predicate",
        name: "delegation_useful",
        probability: usefulProb,
      },
    ],
    usage: { input_tokens: 38, output_tokens: 4, total_tokens: 42 },
  };
}

function getHeader(input, init, name) {
  const target = name.toLowerCase();
  const sources = [];
  if (init?.headers) sources.push(init.headers);
  if (input && typeof input === "object" && input.headers) sources.push(input.headers);
  for (const headers of sources) {
    if (headers instanceof Headers) {
      const v = headers.get(name);
      if (v !== null) return v;
    } else if (Array.isArray(headers)) {
      for (const [k, v] of headers) {
        if (String(k).toLowerCase() === target) return v;
      }
    } else if (typeof headers === "object") {
      for (const [k, v] of Object.entries(headers)) {
        if (k.toLowerCase() === target) return v;
      }
    }
  }
  return undefined;
}

async function startStubServer(handler) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  const baseURL = `http://127.0.0.1:${address.port}/v1`;
  const close = () => new Promise((resolve) => {
    server.closeAllConnections?.();
    server.close(() => resolve());
  });
  return { baseURL, close };
}

test("exact @opencode/ai 2.6.6 pin and static policy constants", () => {
  const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
  const sdkPkg = JSON.parse(readFileSync(new URL("../node_modules/@opencode/ai/package.json", import.meta.url), "utf8"));
  assert.equal(pkg.dependencies["@opencode/ai"], "2.6.6");
  assert.equal(sdkPkg.version, "2.6.6");
  assert.equal(pkg.engines.node, ">=22.19.0");
  const [major, minor, patch] = process.versions.node.split(".").map(Number);
  assert.equal(
    major > 22 || (major === 22 && (minor > 19 || (minor === 19 && patch >= 0))),
    true,
    `expected Node >= 22.19.0, got ${process.versions.node}`,
  );
  assert.equal(POLICY.baseURL, "http://ai/v1");
  assert.equal(POLICY.route, "POST http://ai/v1/decisions");
  assert.equal(POLICY.model, "gpt-6-luna");
  assert.equal(POLICY.sdk, "@opencode/ai@2.6.6");
  assert.equal(POLICY.maxSummaryBytes, 4096);
  assert.equal(POLICY.deadlineMs, 10_000);
  assert.equal(QUESTIONS.length, 2);
});

test("argument validation, consent gates, baseURL restrictions, and timeout cap perform zero calls", async () => {
  const home = makeTempHome();
  try {
    let calls = 0;
    const fetch = async () => { calls++; throw new Error("must not call fetch"); };
    const env = { HOME: home };

    for (const argv of [
      [],
      ["--personal", "--summary", SUMMARY],
      ["--send", "--summary", SUMMARY],
      ["--summary", SUMMARY],
    ]) {
      assert.deepEqual(parseCliArgs(argv), { ok: false, reason: "missing_consent" });
      const res = await runCli(argv, { env, cwd: CLEAN_CWD, fetch });
      assert.equal(res.exitCode, 1);
      assert.equal(res.output.ok, false);
      assert.equal(res.output.reason, "missing_consent");
    }

    for (const argv of [
      ["--personal", "--send"],
      ["--personal", "--send", "--summary"],
      ["--personal", "--send", "--summary", ""],
      ["--personal", "--send", "--summary", "   \n\t  "],
      ["--personal", "--send", "--summary", "a".repeat(4097)],
      ["--personal", "--send", "--summary", "🌱".repeat(1025)],
      ["--personal", "--send", "--summary", "--unknown"],
      ["--personal", "--personal", "--send", "--summary", SUMMARY],
      ["--personal", "--send", "--send", "--summary", SUMMARY],
      ["--personal", "--send", "--summary", "one", "--summary", "two"],
      ["--personal", "--send", "--summary", SUMMARY, "--base-url", "http://127.0.0.1:9999/v1"],
      ["--personal", "--send", "--summary", SUMMARY, "--api-key", "sk-synthetic"],
      ["--personal", "--send", "--summary", SUMMARY, "--model", "gpt-4o"],
      ["--personal", "--send", "--summary", SUMMARY, "positional"],
    ]) {
      assert.deepEqual(parseCliArgs(argv), { ok: false, reason: "invalid_input" });
      const res = await runCli(argv, { env, cwd: CLEAN_CWD, fetch });
      assert.equal(res.exitCode, 1);
      assert.equal(res.output.reason, "invalid_input");
    }

    for (const argv of [
      ["--work", "--summary", SUMMARY],
      ["--personal", "--send", "--work", "--summary", SUMMARY],
      ["--work=true", "--personal", "--send", "--summary", SUMMARY],
    ]) {
      assert.deepEqual(parseCliArgs(argv), { ok: false, reason: "work_context_refused" });
      const res = await runCli(argv, { env, cwd: CLEAN_CWD, fetch });
      assert.equal(res.exitCode, 1);
      assert.equal(res.output.reason, "work_context_refused");
    }

    // Exact 4096-byte boundary is accepted by parser.
    assert.equal(parseCliArgs(["--personal", "--send", "--summary", "a".repeat(4096)]).ok, true);

    // Non-loopback or malformed baseURL overrides are rejected.
    for (const badURL of [
      "https://api.openai.com/v1",
      "http://example.com/v1",
      "https://127.0.0.1:8080/v1",
      "http://127.0.0.1/v1",
      "http://127.0.0.1:8080/v2",
      "http://127.0.0.1:8080/v1?x=1",
      "http://127.0.0.1:8080/v1#frag",
      "http://user:pass@127.0.0.1:8080/v1",
      "http://localhost:8080/v1",
      "not-a-url",
    ]) {
      assert.equal(resolveBaseURL(badURL), null);
      assert.throws(() => createDecisionModel(badURL), /invalid_base_url/);
      const res = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env, cwd: CLEAN_CWD, baseURL: badURL, fetch,
      });
      assert.equal(res.ok, false);
      assert.equal(res.reason, "invalid_input");
    }
    assert.equal(resolveBaseURL(undefined), "http://ai/v1");
    assert.equal(resolveBaseURL("http://ai/v1"), "http://ai/v1");
    assert.equal(resolveBaseURL("http://127.0.0.1:43210/v1"), "http://127.0.0.1:43210/v1");

    // Timeouts cannot be raised above 10s or set invalid.
    for (const badDeadline of [0, -1, 10_001, Infinity, NaN, "10000"]) {
      const res = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env, cwd: CLEAN_CWD, deadlineMs: badDeadline, fetch,
      });
      assert.equal(res.ok, false);
      assert.equal(res.reason, "invalid_input");
    }

    // Pre-aborted signal performs zero calls.
    const aborted = new AbortController();
    aborted.abort(new Error("pre-aborted"));
    const abortedRes = await adviseDelegation({
      personal: true, send: true, summary: SUMMARY, env, cwd: CLEAN_CWD, signal: aborted.signal, fetch,
    });
    assert.equal(abortedRes.ok, false);
    assert.equal(abortedRes.reason, "timeout");

    assert.equal(calls, 0);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("best-effort work signals and ~/.pi/profiles/selection.json fail closed with zero calls", async () => {
  const baseHome = makeTempHome();
  try {
    let calls = 0;
    const fetch = async () => { calls++; throw new Error("must not call fetch"); };

    const workEnvs = [
      { HOME: baseHome, DOTFILES_PROFILE: "work" },
      { HOME: baseHome, AI_PROFILE: "enterprise" },
      { HOME: baseHome, PI_PROFILE: "corp" },
      { HOME: baseHome, OPENCODE_PROFILE: "work" },
      { HOME: baseHome, CODESPACES: "true" },
      { HOME: baseHome, WORK_CONTEXT: "1" },
      { HOME: baseHome, IS_WORK: "yes" },
      { HOME: baseHome, GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN: "app.github.dev" },
      { HOME: baseHome, PI_CODING_AGENT_DIR: "/Users/test/.pi/agent-work" },
      { HOME: baseHome, COPILOT_HOME: "/Users/test/.copilot-work" },
      { HOME: baseHome, CLAUDE_CONFIG_DIR: "/Users/test/work/claude" },
      { HOME: baseHome, OPENCODE_CONFIG_DIR: "/Users/test/opencode_work" },
      { HOME: baseHome, RAILS_ROOT: "/workspaces/github" },
    ];
    for (const env of workEnvs) {
      assert.equal(detectWorkSignals({ env, cwd: CLEAN_CWD }), true);
      const res = await adviseDelegation({ personal: true, send: true, summary: SUMMARY, env, cwd: CLEAN_CWD, fetch });
      assert.equal(res.ok, false);
      assert.equal(res.reason, "work_context_refused");
    }

    for (const workCwd of [
      "/workspaces",
      "/workspaces/repo",
      "/Users/test/workspaces/repo",
      "C:\\Workspaces\\repo",
      "/Users/test/work",
      "/Users/test/work/project",
      "/Users/test/pi-work",
      "/Users/test/pi-work/repo",
      "/Users/test/.pi-work",
      "/Users/test/.pi-work/repo",
      "C:\\Users\\test\\PI-WORK\\repo",
      "C:\\Users\\test\\.Pi-Work\\repo",
    ]) {
      assert.equal(detectWorkSignals({ env: { HOME: baseHome }, cwd: workCwd }), true, workCwd);
      const res = await adviseDelegation({ personal: true, send: true, summary: SUMMARY, env: { HOME: baseHome }, cwd: workCwd, fetch });
      assert.equal(res.ok, false, workCwd);
      assert.equal(res.reason, "work_context_refused", workCwd);
    }

    // Non-work personal paths and worktree/worker names must not false-positive.
    for (const nonWorkCwd of [
      "/Users/test/Developer/dotfiles-worktree",
      "/Users/test/Developer/worker-repo",
    ]) {
      assert.equal(detectWorkSignals({ env: { HOME: baseHome, DOTFILES_PROFILE: "personal" }, cwd: nonWorkCwd }), false, nonWorkCwd);
    }

    // ~/.pi/profiles/selection.json interop: personal allowed; work/malformed/unknown/symlink fail closed.
    const profilesDir = join(baseHome, ".pi", "profiles");
    mkdirSync(profilesDir, { recursive: true });
    const selectionPath = join(profilesDir, "selection.json");

    writeFileSync(selectionPath, JSON.stringify({ schemaVersion: 1, selectedProfile: "personal" }));
    assert.equal(detectWorkSignals({ env: { HOME: baseHome }, cwd: CLEAN_CWD }), false);

    for (const content of [
      JSON.stringify({ schemaVersion: 1, selectedProfile: "work" }),
      JSON.stringify({ schemaVersion: 1, selectedProfile: "other" }),
      JSON.stringify({ schemaVersion: 2, selectedProfile: "personal" }),
      JSON.stringify({ selectedProfile: "personal" }),
      "{broken-json",
      "[]",
    ]) {
      writeFileSync(selectionPath, content);
      assert.equal(detectWorkSignals({ env: { HOME: baseHome }, cwd: CLEAN_CWD }), true);
      const res = await adviseDelegation({ personal: true, send: true, summary: SUMMARY, env: { HOME: baseHome }, cwd: CLEAN_CWD, fetch });
      assert.equal(res.ok, false);
      assert.equal(res.reason, "work_context_refused");
    }

    // Symlinked selection.json fails closed.
    const realFile = join(baseHome, "target.json");
    writeFileSync(realFile, JSON.stringify({ schemaVersion: 1, selectedProfile: "personal" }));
    rmSync(selectionPath);
    symlinkSync(realFile, selectionPath);
    assert.equal(detectWorkSignals({ env: { HOME: baseHome }, cwd: CLEAN_CWD }), true);

    // Symlinked profiles directory fails closed.
    const symlinkHome = makeTempHome();
    try {
      mkdirSync(join(symlinkHome, ".pi"), { recursive: true });
      symlinkSync(profilesDir, join(symlinkHome, ".pi", "profiles"));
      assert.equal(detectWorkSignals({ env: { HOME: symlinkHome }, cwd: CLEAN_CWD }), true);
    } finally {
      rmSync(symlinkHome, { recursive: true, force: true });
    }

    assert.equal(calls, 0);
  } finally {
    rmSync(baseHome, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK offline injected-fetch: exact POST /v1/decisions, no Authorization, parsed probabilities", async () => {
  const home = makeTempHome();
  const prevKey = process.env.OPENAI_API_KEY;
  process.env.OPENAI_API_KEY = "sk-synthetic-must-never-be-sent";
  try {
    for (const role of ROLES) {
      let calls = 0;
      let captured;
      const wire = makeWireResponse({ role, topProb: 0.94, confidence: 0.89, usefulProb: 0.93 });
      const res = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: home },
        cwd: CLEAN_CWD,
        fetch: async (input, init) => {
          calls++;
          const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
          const method = init?.method ?? (typeof input === "object" ? input.method : undefined);
          const rawBody = init?.body ?? (input instanceof Request ? await input.text() : undefined);
          captured = {
            url,
            method,
            redirect: init?.redirect,
            auth: getHeader(input, init, "authorization"),
            body: JSON.parse(typeof rawBody === "string" ? rawBody : Buffer.from(rawBody).toString("utf8")),
          };
          return new Response(JSON.stringify(wire), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        },
      });

      assert.equal(calls, 1);
      assert.equal(captured.url, "http://ai/v1/decisions");
      assert.equal(captured.method, "POST");
      assert.equal(captured.redirect, "error");
      assert.equal(captured.auth, undefined);
      assert.deepEqual(Object.keys(captured.body).sort(), ["input", "model", "questions"]);
      assert.equal(captured.body.model, "gpt-6-luna");
      assert.deepEqual(captured.body.input, [{ role: "user", content: [{ type: "input_text", text: SUMMARY }] }]);
      assert.equal(captured.body.questions.length, 2);
      assert.equal(captured.body.questions[0].name, "route");
      assert.equal(captured.body.questions[0].type, "choice");
      assert.deepEqual(captured.body.questions[0].choices.map((c) => c.value), [...ROLES]);
      assert.equal(captured.body.questions[1].name, "delegation_useful");
      assert.equal(captured.body.questions[1].type, "predicate");

      assert.equal(res.ok, true);
      assert.equal(res.advisory, true);
      assert.equal(res.route, "POST http://ai/v1/decisions");
      assert.equal(res.model, "gpt-6-luna");
      assert.equal(res.sdk, "@opencode/ai@2.6.6");
      assert.equal(res.answers.route.choice, role);
      assert.equal(res.answers.route.confidence, 0.89);
      assert.equal(res.answers.route.probabilities[role], 0.94);
      assert.equal(res.answers.delegation_useful.probability, 0.93);

      const serialized = JSON.stringify(res);
      assert.equal(serialized.includes(SUMMARY), false);
      assert.equal(serialized.includes("sk-synthetic-must-never-be-sent"), false);
    }
  } finally {
    if (prevKey === undefined) delete process.env.OPENAI_API_KEY;
    else process.env.OPENAI_API_KEY = prevKey;
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK over 127.0.0.1 ephemeral stub (real fetch): single call, no auth, error no-retry, redirect/timeout fail closed", async () => {
  const home = makeTempHome();
  const prevKey = process.env.OPENAI_API_KEY;
  process.env.OPENAI_API_KEY = "sk-synthetic-loopback-never-sent";
  try {
    // 1) Happy path over real loopback HTTP.
    const received = [];
    const okStub = await startStubServer((req, res) => {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        received.push({
          method: req.method,
          url: req.url,
          authorization: req.headers.authorization,
          body: JSON.parse(Buffer.concat(chunks).toString("utf8")),
        });
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify(makeWireResponse({ role: "reviewer", topProb: 0.97, confidence: 0.95, usefulProb: 0.92 })));
      });
    });
    try {
      const result = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: home },
        cwd: CLEAN_CWD,
        baseURL: okStub.baseURL,
      });
      assert.equal(received.length, 1);
      assert.equal(received[0].method, "POST");
      assert.equal(received[0].url, "/v1/decisions");
      assert.equal(received[0].authorization, undefined);
      assert.deepEqual(Object.keys(received[0].body).sort(), ["input", "model", "questions"]);
      assert.equal(received[0].body.model, "gpt-6-luna");
      assert.deepEqual(received[0].body.input, [{ role: "user", content: [{ type: "input_text", text: SUMMARY }] }]);
      assert.equal(received[0].body.questions.length, 2);

      assert.equal(result.ok, true);
      assert.equal(result.route, "POST http://ai/v1/decisions");
      assert.equal(result.model, "gpt-6-luna");
      assert.equal(result.sdk, "@opencode/ai@2.6.6");
      assert.equal(result.answers.route.choice, "reviewer");
      assert.equal(result.answers.route.probabilities.reviewer, 0.97);
      assert.equal(result.answers.delegation_useful.probability, 0.92);
      assert.equal(JSON.stringify(result).includes("127.0.0.1"), false);
      assert.equal(JSON.stringify(result).includes(SUMMARY), false);
    } finally {
      await okStub.close();
    }

    // 2) HTTP 500 and HTTP 429 fail closed with NO retry and NO diagnostic leakage.
    for (const status of [500, 429]) {
      let count = 0;
      const errStub = await startStubServer((req, res) => {
        count++;
        req.resume();
        res.writeHead(status, { "content-type": "application/json", "retry-after": "0" });
        res.end(JSON.stringify({ error: { message: `PROVIDER_SECRET_DIAGNOSTIC_${status}` } }));
      });
      try {
        const result = await adviseDelegation({
          personal: true, send: true, summary: SUMMARY, env: { HOME: home }, cwd: CLEAN_CWD, baseURL: errStub.baseURL,
        });
        assert.equal(count, 1);
        assert.equal(result.ok, false);
        assert.equal(result.reason, "request_failed");
        assert.equal(JSON.stringify(result).includes("PROVIDER_SECRET_DIAGNOSTIC"), false);
      } finally {
        await errStub.close();
      }
    }

    // 3) HTTP 302 redirect is refused (redirect: "error") and never followed.
    let redirectCalls = 0;
    let targetCalls = 0;
    const redirStub = await startStubServer((req, res) => {
      req.resume();
      if (req.url === "/v1/decisions") {
        redirectCalls++;
        res.writeHead(302, { location: "/v1/other-endpoint" });
        res.end();
      } else {
        targetCalls++;
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify(makeWireResponse()));
      }
    });
    try {
      const result = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env: { HOME: home }, cwd: CLEAN_CWD, baseURL: redirStub.baseURL,
      });
      assert.equal(redirectCalls, 1);
      assert.equal(targetCalls, 0);
      assert.equal(result.ok, false);
      assert.equal(result.reason, "request_failed");
    } finally {
      await redirStub.close();
    }

    // 4) Malformed JSON and provider refusal fail closed without leaking provider diagnostics.
    let malformedCalls = 0;
    const malformedStub = await startStubServer((req, res) => {
      malformedCalls++;
      req.resume();
      res.writeHead(200, { "content-type": "application/json" });
      res.end("{not-valid-json");
    });
    try {
      const result = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env: { HOME: home }, cwd: CLEAN_CWD, baseURL: malformedStub.baseURL,
      });
      assert.equal(malformedCalls, 1);
      assert.equal(result.ok, false);
      assert.equal(result.reason, "invalid_response");
    } finally {
      await malformedStub.close();
    }

    let refusalCalls = 0;
    const refusalStub = await startStubServer((req, res) => {
      refusalCalls++;
      req.resume();
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({
        model: "gpt-6-luna",
        answers: [
          { type: "refusal", name: "route", message: "INTERNAL_REFUSAL_DIAGNOSTIC" },
          { type: "predicate", name: "delegation_useful", probability: 0.5 },
        ],
      }));
    });
    try {
      const result = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env: { HOME: home }, cwd: CLEAN_CWD, baseURL: refusalStub.baseURL,
      });
      assert.equal(refusalCalls, 1);
      assert.equal(result.ok, false);
      assert.equal(result.reason, "provider_refusal");
      assert.equal(JSON.stringify(result).includes("INTERNAL_REFUSAL_DIAGNOSTIC"), false);
    } finally {
      await refusalStub.close();
    }

    // 5) Stalled server hits bounded deadline with 1 request and no retry.
    let stalledCalls = 0;
    const stalledStub = await startStubServer((req) => {
      stalledCalls++;
      req.resume();
      // Intentionally never respond.
    });
    try {
      const result = await adviseDelegation({
        personal: true, send: true, summary: SUMMARY, env: { HOME: home }, cwd: CLEAN_CWD,
        baseURL: stalledStub.baseURL, deadlineMs: 100,
      });
      assert.equal(stalledCalls, 1);
      assert.equal(result.ok, false);
      assert.equal(result.reason, "timeout");
    } finally {
      await stalledStub.close();
    }
  } finally {
    if (prevKey === undefined) delete process.env.OPENAI_API_KEY;
    else process.env.OPENAI_API_KEY = prevKey;
    rmSync(home, { recursive: true, force: true });
  }
});

test("validateDecisionResponse rejects malformed or inconsistent answer shapes atomically", () => {
  const valid = () => ({
    native: { openai: { model: "gpt-6-luna" } },
    answers: [
      {
        name: "route",
        type: "choice",
        choice: "worker",
        confidence: 0.85,
        probabilities: [
          { value: "scout", probability: 0.05 },
          { value: "planner", probability: 0.05 },
          { value: "worker", probability: 0.85 },
          { value: "reviewer", probability: 0.05 },
        ],
      },
      { name: "delegation_useful", type: "predicate", probability: 0.9 },
    ],
  });
  assert.equal(validateDecisionResponse(valid()).ok, true);
  assert.equal(
    validateDecisionResponse({
      ...valid(),
      native: { openai: { model: "gpt-6-luna", usage: { input_tokens: 38, output_tokens: 4, total_tokens: 42 } } },
    }).ok,
    true,
  );

  const mutations = [
    (v) => { delete v.native; },
    (v) => { v.native = null; },
    (v) => { v.native = []; },
    (v) => { delete v.native.openai; },
    (v) => { v.native.openai = null; },
    (v) => { v.native.openai = "gpt-6-luna"; },
    (v) => { delete v.native.openai.model; },
    (v) => { v.native.openai.model = null; },
    (v) => { v.native.openai.model = 123; },
    (v) => { v.native.openai.model = ""; },
    (v) => { v.native.openai.model = "   "; },
    (v) => { v.native.openai.model = "SECRET_MISMATCHED_MODEL"; },
    (v) => { v.native.openai.model = "gpt-6-luna-2026-01-01"; },
    (v) => { v.native.openai.model = "openai/gpt-6-luna"; },
    (v) => { v.native.openai.model = "GPT-6-LUNA"; },
    (v) => { v.native.openai.model = " gpt-6-luna "; },
    (v) => { delete v.native; v.model = "gpt-6-luna"; },
    (v) => { v.native = { anthropic: { model: "gpt-6-luna" } }; },
    (v) => { v.native.openai = Object.create({ model: "gpt-6-luna" }); },
    (v) => { v.native = Object.create({ openai: { model: "gpt-6-luna" } }); },
    (v) => { v.native.openai.model = "gpt-5"; v.answers[0] = { name: "route", type: "error", reason: "refusal" }; },
    (v) => { v.answers.pop(); },
    (v) => { v.answers[0].choice = "shell"; },
    (v) => { v.answers[0].choice = "scout"; }, // not max probability
    (v) => { v.answers[0].confidence = 1.5; },
    (v) => { v.answers[0].confidence = NaN; },
    (v) => { v.answers[0].probabilities[0].probability = 0.5; }, // sum != 1
    (v) => { v.answers[0].probabilities[0].probability = -0.1; },
    (v) => { v.answers[0].probabilities.pop(); },
    (v) => { v.answers[0].probabilities[0].value = "worker"; }, // duplicate
    (v) => { v.answers[1].type = "choice"; },
    (v) => { v.answers[1].probability = 1.1; },
    (v) => { v.answers[1].probability = Infinity; },
  ];
  for (const mutate of mutations) {
    const candidate = valid();
    mutate(candidate);
    const result = validateDecisionResponse(candidate);
    assert.equal(result.ok, false);
    assert.equal(result.reason, "invalid_response");
    assert.equal(result.answers, undefined);
    assert.equal(JSON.stringify(result).includes("SECRET_MISMATCHED_MODEL"), false);
  }
  for (const bad of [null, undefined, [], "string", {}]) {
    assert.equal(validateDecisionResponse(bad).reason, "invalid_response");
  }
});

test("CLI subprocess fails closed cleanly on missing consent/work/invalid args and import is side-effect free", () => {
  const cliPath = new URL("../cli.mjs", import.meta.url);
  const home = makeTempHome();
  try {
    const run = (args, extraEnv = {}) => spawnSync(process.execPath, [cliPath.pathname, ...args], {
      encoding: "utf8",
      cwd: home,
      env: { PATH: process.env.PATH, HOME: home, OPENAI_API_KEY: "sk-synthetic-secret", ...extraEnv },
      timeout: 3000,
    });

    const missing = run(["--summary", SUMMARY]);
    assert.equal(missing.status, 1);
    assert.equal(missing.stderr, "");
    const missingJson = JSON.parse(missing.stdout);
    assert.equal(missingJson.ok, false);
    assert.equal(missingJson.reason, "missing_consent");
    assert.equal(missing.stdout.includes(SUMMARY), false);
    assert.equal(missing.stdout.includes("sk-synthetic-secret"), false);

    const workFlag = run(["--work", "--personal", "--send", "--summary", SUMMARY]);
    assert.equal(workFlag.status, 1);
    assert.equal(workFlag.stderr, "");
    assert.equal(JSON.parse(workFlag.stdout).reason, "work_context_refused");

    const workEnv = run(["--personal", "--send", "--summary", SUMMARY], { DOTFILES_PROFILE: "work" });
    assert.equal(workEnv.status, 1);
    assert.equal(workEnv.stderr, "");
    assert.equal(JSON.parse(workEnv.stdout).reason, "work_context_refused");

    const unknown = run(["--personal", "--send", "--summary", SUMMARY, "--extra"]);
    assert.equal(unknown.status, 1);
    assert.equal(unknown.stderr, "");
    assert.equal(JSON.parse(unknown.stdout).reason, "invalid_input");

    const imported = spawnSync(process.execPath, [
      "--input-type=module",
      "-e",
      `globalThis.fetch = () => { throw new Error("unexpected fetch"); }; await import(${JSON.stringify(cliPath.href)});`,
    ], { encoding: "utf8", cwd: home, env: { PATH: process.env.PATH, HOME: home }, timeout: 3000 });
    assert.equal(imported.status, 0);
    assert.equal(imported.stdout, "");
    assert.equal(imported.stderr, "");
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK request root body has exact keys model, input, questions", async () => {
  const home = makeTempHome();
  try {
    let capturedBody;
    const res = await adviseDelegation({
      personal: true,
      send: true,
      summary: SUMMARY,
      env: { HOME: home },
      cwd: CLEAN_CWD,
      fetch: async (input, init) => {
        const rawBody = init?.body ?? (input instanceof Request ? await input.text() : undefined);
        capturedBody = JSON.parse(typeof rawBody === "string" ? rawBody : Buffer.from(rawBody).toString("utf8"));
        return new Response(JSON.stringify(makeWireResponse({ role: "worker" })), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
    });
    assert.equal(res.ok, true);
    assert.deepEqual(Object.keys(capturedBody).sort(), ["input", "model", "questions"]);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
});

test("CLI subprocess fails closed with sanitized JSON when process.cwd() is deleted", () => {
  const cliPath = new URL("../cli.mjs", import.meta.url);
  const home = makeTempHome();
  const ephemeralCwd = makeTempHome();
  try {
    const res = spawnSync("/bin/sh", [
      "-c",
      'cd "$1" && rmdir "$1" && exec "$2" "$3" --personal --send --summary "$4"',
      "--",
      ephemeralCwd,
      process.execPath,
      cliPath.pathname,
      SUMMARY,
    ], {
      encoding: "utf8",
      env: { PATH: process.env.PATH, HOME: home, OPENAI_API_KEY: "sk-synthetic-secret" },
      timeout: 3000,
    });
    assert.equal(res.status, 1);
    assert.equal(res.stderr, "");
    const output = JSON.parse(res.stdout);
    assert.equal(output.ok, false);
    assert.equal(output.reason, "work_context_refused");
    assert.equal(res.stdout.includes(SUMMARY), false);
    assert.equal(res.stdout.includes("sk-synthetic-secret"), false);
  } finally {
    rmSync(ephemeralCwd, { recursive: true, force: true });
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK injected-fetch fails closed on mismatched, suffixed/aliased, or missing response model with zero retries or fallback", async () => {
  const home = makeTempHome();
  const prevKey = process.env.OPENAI_API_KEY;
  process.env.OPENAI_API_KEY = "sk-synthetic-mismatch-never-sent";
  try {
    const cases = [
      { label: "different-model", wire: makeWireResponse({ model: "gpt-5" }), leaked: "gpt-5" },
      { label: "secret-model", wire: makeWireResponse({ model: "SECRET_UPSTREAM_MODEL_ID" }), leaked: "SECRET_UPSTREAM_MODEL_ID" },
      { label: "suffixed-snapshot", wire: makeWireResponse({ model: "gpt-6-luna-2026-01-01" }), leaked: "gpt-6-luna-2026-01-01" },
      { label: "aliased-prefix", wire: makeWireResponse({ model: "openai/gpt-6-luna" }), leaked: "openai/gpt-6-luna" },
      { label: "case-variant", wire: makeWireResponse({ model: "GPT-6-LUNA" }), leaked: "GPT-6-LUNA" },
      { label: "whitespace-padded", wire: makeWireResponse({ model: " gpt-6-luna " }), leaked: " gpt-6-luna " },
      { label: "empty-model", wire: makeWireResponse({ model: "" }), leaked: null },
      { label: "missing-model", wire: (() => { const w = makeWireResponse(); delete w.model; return w; })(), leaked: null },
      { label: "null-model", wire: makeWireResponse({ model: null }), leaked: null },
      { label: "numeric-model", wire: makeWireResponse({ model: 42 }), leaked: null },
      {
        label: "mismatched-refusal",
        wire: {
          model: "SECRET_REFUSAL_MODEL",
          answers: [
            { type: "refusal", name: "route", message: "INTERNAL_MISMATCH_REFUSAL_DIAGNOSTIC" },
            { type: "predicate", name: "delegation_useful", probability: 0.5 },
          ],
        },
        leaked: "SECRET_REFUSAL_MODEL",
      },
    ];

    for (const item of cases) {
      let calls = 0;
      let captured;
      const res = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: home },
        cwd: CLEAN_CWD,
        fetch: async (input, init) => {
          calls++;
          const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
          const method = init?.method ?? (typeof input === "object" ? input.method : undefined);
          const rawBody = init?.body ?? (input instanceof Request ? await input.text() : undefined);
          captured = {
            url,
            method,
            redirect: init?.redirect,
            auth: getHeader(input, init, "authorization"),
            body: JSON.parse(typeof rawBody === "string" ? rawBody : Buffer.from(rawBody).toString("utf8")),
          };
          return new Response(JSON.stringify(item.wire), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        },
      });

      assert.equal(calls, 1, `${item.label}: expected single POST with no retry/fallback`);
      assert.equal(captured.url, "http://ai/v1/decisions", `${item.label}: unexpected URL`);
      assert.equal(captured.method, "POST", `${item.label}: unexpected method`);
      assert.equal(captured.redirect, "error", `${item.label}: expected redirect error`);
      assert.equal(captured.auth, undefined, `${item.label}: must not send Authorization`);
      assert.equal(captured.body.model, "gpt-6-luna", `${item.label}: request must stay pinned to gpt-6-luna`);

      assert.deepEqual(res, {
        ok: false,
        reason: "invalid_response",
        advisory: true,
        route: POLICY.route,
        model: POLICY.model,
        sdk: POLICY.sdk,
        caveat: POLICY.caveat,
      }, `${item.label}: expected sanitized invalid_response envelope`);
      assert.equal(res.answers, undefined);

      const serialized = JSON.stringify(res);
      assert.equal(serialized.includes(SUMMARY), false);
      assert.equal(serialized.includes("sk-synthetic-mismatch-never-sent"), false);
      assert.equal(serialized.includes("INTERNAL_MISMATCH_REFUSAL_DIAGNOSTIC"), false);
      if (item.leaked !== null) {
        assert.equal(serialized.includes(item.leaked), false, `${item.label}: leaked reported model`);
      }
    }
  } finally {
    if (prevKey === undefined) delete process.env.OPENAI_API_KEY;
    else process.env.OPENAI_API_KEY = prevKey;
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK over 127.0.0.1 loopback fails closed on mismatched or missing response model with single POST and sanitized output", async () => {
  const home = makeTempHome();
  const prevKey = process.env.OPENAI_API_KEY;
  process.env.OPENAI_API_KEY = "sk-synthetic-loopback-mismatch-never-sent";
  try {
    const cases = [
      { label: "loopback-different-model", wire: makeWireResponse({ model: "SECRET_LOOPBACK_MODEL" }), leaked: "SECRET_LOOPBACK_MODEL" },
      { label: "loopback-suffixed-model", wire: makeWireResponse({ model: "gpt-6-luna-2026-01-01" }), leaked: "gpt-6-luna-2026-01-01" },
      { label: "loopback-aliased-model", wire: makeWireResponse({ model: "openai/gpt-6-luna" }), leaked: "openai/gpt-6-luna" },
      { label: "loopback-empty-model", wire: makeWireResponse({ model: "" }), leaked: null },
      { label: "loopback-missing-model", wire: (() => { const w = makeWireResponse(); delete w.model; return w; })(), leaked: null },
      { label: "loopback-null-model", wire: makeWireResponse({ model: null }), leaked: null },
      {
        label: "loopback-mismatched-refusal",
        wire: {
          model: "SECRET_LOOPBACK_REFUSAL_MODEL",
          answers: [
            { type: "refusal", name: "route", message: "INTERNAL_LOOPBACK_REFUSAL_DIAGNOSTIC" },
            { type: "predicate", name: "delegation_useful", probability: 0.5 },
          ],
        },
        leaked: "SECRET_LOOPBACK_REFUSAL_MODEL",
      },
    ];

    for (const item of cases) {
      const received = [];
      const stub = await startStubServer((req, res) => {
        const chunks = [];
        req.on("data", (c) => chunks.push(c));
        req.on("end", () => {
          received.push({
            method: req.method,
            url: req.url,
            authorization: req.headers.authorization,
            body: JSON.parse(Buffer.concat(chunks).toString("utf8")),
          });
          res.writeHead(200, { "content-type": "application/json" });
          res.end(JSON.stringify(item.wire));
        });
      });
      try {
        const result = await adviseDelegation({
          personal: true,
          send: true,
          summary: SUMMARY,
          env: { HOME: home },
          cwd: CLEAN_CWD,
          baseURL: stub.baseURL,
        });

        assert.equal(received.length, 1, `${item.label}: expected single loopback POST with no retry/fallback`);
        assert.equal(received[0].method, "POST");
        assert.equal(received[0].url, "/v1/decisions");
        assert.equal(received[0].authorization, undefined);
        assert.deepEqual(Object.keys(received[0].body).sort(), ["input", "model", "questions"]);
        assert.equal(received[0].body.model, "gpt-6-luna");

        assert.deepEqual(result, {
          ok: false,
          reason: "invalid_response",
          advisory: true,
          route: POLICY.route,
          model: POLICY.model,
          sdk: POLICY.sdk,
          caveat: POLICY.caveat,
        }, `${item.label}: expected sanitized invalid_response envelope`);
        assert.equal(result.answers, undefined);

        const serialized = JSON.stringify(result);
        assert.equal(serialized.includes("127.0.0.1"), false);
        assert.equal(serialized.includes(SUMMARY), false);
        assert.equal(serialized.includes("sk-synthetic-loopback-mismatch-never-sent"), false);
        assert.equal(serialized.includes("INTERNAL_LOOPBACK_REFUSAL_DIAGNOSTIC"), false);
        if (item.leaked !== null) {
          assert.equal(serialized.includes(item.leaked), false, `${item.label}: leaked reported model`);
        }
      } finally {
        await stub.close();
      }
    }
  } finally {
    if (prevKey === undefined) delete process.env.OPENAI_API_KEY;
    else process.env.OPENAI_API_KEY = prevKey;
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK refuses pi-work, .pi-work, work, and workspaces cwd segments with zero requests while dotfiles-worktree and worker-repo succeed", async () => {
  const home = makeTempHome();
  const cliPath = new URL("../cli.mjs", import.meta.url);
  const received = [];
  const stub = await startStubServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      received.push({
        method: req.method,
        url: req.url,
        authorization: req.headers.authorization,
        body: JSON.parse(Buffer.concat(chunks).toString("utf8")),
      });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify(makeWireResponse({ role: "scout", topProb: 0.95, confidence: 0.92, usefulProb: 0.94 })));
    });
  });

  try {
    // 1. Real SDK loopback refusal with clean env (no profile env vars, no selection.json).
    for (const workCwd of [
      "/Users/test/work/repo",
      "/Users/test/workspaces/repo",
      "/Users/test/pi-work/repo",
      "/Users/test/.pi-work/repo",
      "C:\\Users\\test\\PI-WORK\\repo",
      "C:\\Users\\test\\.Pi-Work\\repo",
      "C:\\Workspaces\\repo",
    ]) {
      const result = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: home },
        cwd: workCwd,
        baseURL: stub.baseURL,
      });
      assert.equal(received.length, 0, `${workCwd}: must refuse with zero HTTP requests`);
      assert.equal(result.ok, false, workCwd);
      assert.equal(result.reason, "work_context_refused", workCwd);
      assert.equal(JSON.stringify(result).includes(SUMMARY), false, workCwd);
    }

    // 2. CLI subprocess from actual pi-work/repo and .pi-work/repo directories with no profile env or selection marker.
    for (const subdir of [join("pi-work", "repo"), join(".pi-work", "repo"), join("workspaces", "repo")]) {
      const dir = join(home, subdir);
      mkdirSync(dir, { recursive: true });
      const res = spawnSync(process.execPath, [cliPath.pathname, "--personal", "--send", "--summary", SUMMARY], {
        encoding: "utf8",
        cwd: dir,
        env: { PATH: process.env.PATH, HOME: home },
        timeout: 3000,
      });
      assert.equal(res.status, 1, subdir);
      assert.equal(res.stderr, "", subdir);
      const output = JSON.parse(res.stdout);
      assert.equal(output.ok, false, subdir);
      assert.equal(output.reason, "work_context_refused", subdir);
      assert.equal(res.stdout.includes(SUMMARY), false, subdir);
    }
    assert.equal(received.length, 0);

    // 3. Non-work controls ("dotfiles-worktree" and "worker-repo") succeed over real loopback.
    for (const [index, controlCwd] of [
      "/Users/test/Developer/dotfiles-worktree",
      "/Users/test/Developer/worker-repo",
    ].entries()) {
      const result = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: home },
        cwd: controlCwd,
        baseURL: stub.baseURL,
      });
      assert.equal(received.length, index + 1, controlCwd);
      assert.equal(result.ok, true, controlCwd);
      assert.equal(result.answers.route.choice, "scout", controlCwd);
    }
  } finally {
    await stub.close();
    rmSync(home, { recursive: true, force: true });
  }
});

test("REAL native @opencode/ai SDK refuses symlinked .pi/.pi/profiles/selection.json, non-directory, and unreadable metadata states with zero requests while symlinked HOME ancestor with real subdirectories succeeds", async () => {
  const root = makeTempHome();
  const cliPath = new URL("../cli.mjs", import.meta.url);
  const restoreModes = [];
  const validPersonal = JSON.stringify({ schemaVersion: 1, selectedProfile: "personal", profiles: {} });
  const received = [];
  const stub = await startStubServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      received.push({
        method: req.method,
        url: req.url,
        authorization: req.headers.authorization,
        body: JSON.parse(Buffer.concat(chunks).toString("utf8")),
      });
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify(makeWireResponse({ role: "scout", topProb: 0.95, confidence: 0.92, usefulProb: 0.94 })));
    });
  });

  try {
    // External targets containing an otherwise-valid personal selection marker.
    const extPi = join(root, "ext-pi");
    mkdirSync(join(extPi, "profiles"), { recursive: true });
    writeFileSync(join(extPi, "profiles", "selection.json"), validPersonal);

    const extProfiles = join(root, "ext-profiles");
    mkdirSync(extProfiles, { recursive: true });
    writeFileSync(join(extProfiles, "selection.json"), validPersonal);

    const extMarker = join(root, "ext-selection.json");
    writeFileSync(extMarker, validPersonal);

    const refusedHomes = [];

    // 1. Symlinked .pi directory pointing to external dir with valid personal marker.
    const piLinkHome = join(root, "pi-link-home");
    mkdirSync(piLinkHome, { recursive: true });
    symlinkSync(extPi, join(piLinkHome, ".pi"));
    refusedHomes.push({ label: "symlink-.pi", home: piLinkHome, checkCli: true });

    // 2. Symlinked .pi/profiles directory pointing to external dir with valid personal marker.
    const profilesLinkHome = join(root, "profiles-link-home");
    mkdirSync(join(profilesLinkHome, ".pi"), { recursive: true });
    symlinkSync(extProfiles, join(profilesLinkHome, ".pi", "profiles"));
    refusedHomes.push({ label: "symlink-.pi-profiles", home: profilesLinkHome, checkCli: true });

    // 3. Dangling .pi and .pi/profiles symlinks.
    const danglingPiHome = join(root, "dangling-pi-home");
    mkdirSync(danglingPiHome, { recursive: true });
    symlinkSync(join(root, "missing-target"), join(danglingPiHome, ".pi"));
    refusedHomes.push({ label: "dangling-.pi", home: danglingPiHome });

    const danglingProfilesHome = join(root, "dangling-profiles-home");
    mkdirSync(join(danglingProfilesHome, ".pi"), { recursive: true });
    symlinkSync(join(root, "missing-target"), join(danglingProfilesHome, ".pi", "profiles"));
    refusedHomes.push({ label: "dangling-.pi-profiles", home: danglingProfilesHome });

    // 4. Non-directory .pi (regular file) and non-directory .pi/profiles (regular file).
    const filePiHome = join(root, "file-pi-home");
    mkdirSync(filePiHome, { recursive: true });
    writeFileSync(join(filePiHome, ".pi"), "not-a-directory");
    refusedHomes.push({ label: "file-.pi", home: filePiHome, checkCli: true });

    const fileProfilesHome = join(root, "file-profiles-home");
    mkdirSync(join(fileProfilesHome, ".pi"), { recursive: true });
    writeFileSync(join(fileProfilesHome, ".pi", "profiles"), "not-a-directory");
    refusedHomes.push({ label: "file-.pi-profiles", home: fileProfilesHome, checkCli: true });

    // 5. Unchanged final-file symlink, directory selection.json, and unknown selectedProfile/schemaVersion.
    const fileLinkHome = join(root, "file-link-home");
    mkdirSync(join(fileLinkHome, ".pi", "profiles"), { recursive: true });
    symlinkSync(extMarker, join(fileLinkHome, ".pi", "profiles", "selection.json"));
    refusedHomes.push({ label: "symlink-selection.json", home: fileLinkHome, checkCli: true });

    const dirMarkerHome = join(root, "dir-marker-home");
    mkdirSync(join(dirMarkerHome, ".pi", "profiles", "selection.json"), { recursive: true });
    refusedHomes.push({ label: "dir-selection.json", home: dirMarkerHome });

    const unknownValHome = join(root, "unknown-val-home");
    mkdirSync(join(unknownValHome, ".pi", "profiles"), { recursive: true });
    writeFileSync(join(unknownValHome, ".pi", "profiles", "selection.json"), JSON.stringify({ schemaVersion: 1, selectedProfile: "staging" }));
    refusedHomes.push({ label: "unknown-selectedProfile", home: unknownValHome });

    // 6. Unexpected HOME states: regular file, path under regular file (ENOTDIR), symlink loop (ELOOP).
    const fileHome = join(root, "home-is-file");
    writeFileSync(fileHome, "not-a-directory");
    refusedHomes.push({ label: "home-is-file", home: fileHome });
    refusedHomes.push({ label: "home-under-file", home: join(fileHome, "child") });

    const loopHome = join(root, "home-loop");
    symlinkSync(loopHome, loopHome);
    refusedHomes.push({ label: "home-loop", home: loopHome });

    // 7. Symlinked HOME ancestor containing a symlinked .pi/profiles still refuses.
    const realAncestor = join(root, "real-ancestor");
    const ancestorLink = join(root, "ancestor-link");
    mkdirSync(realAncestor, { recursive: true });
    symlinkSync(realAncestor, ancestorLink);

    const badAncestorHome = join(realAncestor, "bad-home");
    mkdirSync(join(badAncestorHome, ".pi"), { recursive: true });
    symlinkSync(extProfiles, join(badAncestorHome, ".pi", "profiles"));
    refusedHomes.push({ label: "symlinked-HOME-ancestor-bad-profiles", home: join(ancestorLink, "bad-home"), checkCli: true });

    // 8. Unreadable owned directories and marker file fail closed (non-root hosts/CI).
    if (typeof process.getuid === "function" && process.getuid() !== 0) {
      const unreadablePiHome = join(root, "unreadable-pi-home");
      const unreadablePi = join(unreadablePiHome, ".pi");
      mkdirSync(join(unreadablePi, "profiles"), { recursive: true });
      writeFileSync(join(unreadablePi, "profiles", "selection.json"), validPersonal);
      chmodSync(unreadablePi, 0o000);
      restoreModes.push({ path: unreadablePi, mode: 0o700 });
      refusedHomes.push({ label: "unreadable-.pi", home: unreadablePiHome });

      const unreadableProfilesHome = join(root, "unreadable-profiles-home");
      const unreadableProfiles = join(unreadableProfilesHome, ".pi", "profiles");
      mkdirSync(unreadableProfiles, { recursive: true });
      writeFileSync(join(unreadableProfiles, "selection.json"), validPersonal);
      chmodSync(unreadableProfiles, 0o000);
      restoreModes.push({ path: unreadableProfiles, mode: 0o700 });
      refusedHomes.push({ label: "unreadable-.pi-profiles", home: unreadableProfilesHome });

      const unreadableMarkerHome = join(root, "unreadable-marker-home");
      const unreadableMarker = join(unreadableMarkerHome, ".pi", "profiles", "selection.json");
      mkdirSync(join(unreadableMarkerHome, ".pi", "profiles"), { recursive: true });
      writeFileSync(unreadableMarker, validPersonal);
      chmodSync(unreadableMarker, 0o000);
      restoreModes.push({ path: unreadableMarker, mode: 0o600 });
      refusedHomes.push({ label: "unreadable-selection.json", home: unreadableMarkerHome });
    }

    for (const item of refusedHomes) {
      assert.equal(detectWorkSignals({ env: { HOME: item.home }, cwd: CLEAN_CWD }), true, item.label);
      const res = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: { HOME: item.home },
        cwd: CLEAN_CWD,
        baseURL: stub.baseURL,
      });
      assert.equal(received.length, 0, `${item.label}: must refuse with zero HTTP requests`);
      assert.equal(res.ok, false, item.label);
      assert.equal(res.reason, "work_context_refused", item.label);
      assert.equal(JSON.stringify(res).includes(SUMMARY), false, item.label);

      if (item.checkCli) {
        const cliRes = spawnSync(process.execPath, [cliPath.pathname, "--personal", "--send", "--summary", SUMMARY], {
          encoding: "utf8",
          cwd: root,
          env: { PATH: process.env.PATH, HOME: item.home },
          timeout: 3000,
        });
        assert.equal(cliRes.status, 1, `cli/${item.label}`);
        assert.equal(cliRes.stderr, "", `cli/${item.label}`);
        const cliOut = JSON.parse(cliRes.stdout);
        assert.equal(cliOut.ok, false, `cli/${item.label}`);
        assert.equal(cliOut.reason, "work_context_refused", `cli/${item.label}`);
        assert.equal(cliRes.stdout.includes(SUMMARY), false, `cli/${item.label}`);
      }
    }

    // Positive controls over real SDK + real loopback stub:
    // A. Symlinked HOME ancestor (OS /var -> /private/var style) with REAL owned subdirectories succeeds.
    const validAncestorHome = join(realAncestor, "valid-home");
    mkdirSync(join(validAncestorHome, ".pi", "profiles"), { recursive: true });
    writeFileSync(join(validAncestorHome, ".pi", "profiles", "selection.json"), validPersonal);

    const directHomeLink = join(root, "direct-home-link");
    symlinkSync(validAncestorHome, directHomeLink);

    // B. Symlinked HOME ancestor with absent metadata succeeds without creating .pi.
    const absentAncestorHome = join(realAncestor, "absent-home");
    mkdirSync(absentAncestorHome, { recursive: true });

    // C. Real valid metadata, absent metadata, partial dirs, nonexistent HOME, and missing/empty HOME controls.
    const realValidHome = join(root, "real-valid-home");
    mkdirSync(join(realValidHome, ".pi", "profiles"), { recursive: true });
    writeFileSync(join(realValidHome, ".pi", "profiles", "selection.json"), validPersonal);

    const realAbsentHome = join(root, "real-absent-home");
    mkdirSync(realAbsentHome, { recursive: true });

    const piOnlyHome = join(root, "pi-only-home");
    mkdirSync(join(piOnlyHome, ".pi"), { recursive: true });

    const profilesOnlyHome = join(root, "profiles-only-home");
    mkdirSync(join(profilesOnlyHome, ".pi", "profiles"), { recursive: true });

    const nonexistentHome = join(root, "does-not-exist-home");

    const allowedControls = [
      { label: "symlinked-HOME-ancestor-valid", env: { HOME: join(ancestorLink, "valid-home") } },
      { label: "direct-symlinked-HOME-valid", env: { HOME: directHomeLink } },
      { label: "symlinked-HOME-ancestor-absent", env: { HOME: join(ancestorLink, "absent-home") }, expectAbsent: join(absentAncestorHome, ".pi") },
      { label: "real-valid-metadata", env: { HOME: realValidHome } },
      { label: "real-absent-metadata", env: { HOME: realAbsentHome }, expectAbsent: join(realAbsentHome, ".pi") },
      { label: "pi-only-absent-profiles", env: { HOME: piOnlyHome }, expectAbsent: join(piOnlyHome, ".pi", "profiles") },
      { label: "profiles-only-absent-file", env: { HOME: profilesOnlyHome } },
      { label: "nonexistent-HOME", env: { HOME: nonexistentHome }, expectAbsent: nonexistentHome },
      { label: "missing-HOME", env: {} },
      { label: "empty-HOME", env: { HOME: "   " } },
    ];

    for (const [index, control] of allowedControls.entries()) {
      assert.equal(detectWorkSignals({ env: control.env, cwd: CLEAN_CWD }), false, control.label);
      const res = await adviseDelegation({
        personal: true,
        send: true,
        summary: SUMMARY,
        env: control.env,
        cwd: CLEAN_CWD,
        baseURL: stub.baseURL,
      });
      assert.equal(received.length, index + 1, control.label);
      assert.equal(res.ok, true, control.label);
      assert.equal(res.answers.route.choice, "scout", control.label);
      if (control.expectAbsent) {
        assert.equal(existsSync(control.expectAbsent), false, `${control.label}: must not create ${control.expectAbsent}`);
      }
    }
  } finally {
    for (const item of restoreModes) {
      try { chmodSync(item.path, item.mode); } catch { /* ignore cleanup error */ }
    }
    await stub.close();
    rmSync(root, { recursive: true, force: true });
  }
});
