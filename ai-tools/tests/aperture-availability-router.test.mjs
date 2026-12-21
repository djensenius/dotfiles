import test from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  APERTURE_PROVIDER,
  COMMAND_NAME,
  FLAG_CONFIG,
  FLAG_ROLES,
  PREPARE_TOOL_NAME,
  VIRTUAL_MAIN_MODEL_ID,
  VIRTUAL_MAIN_QUALIFIED_ID,
  createApertureAvailabilityExtension,
  resolveOptInPolicy,
  validatePolicyObject,
} from "../aperture-availability/src/runtime.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../..");
const PI_BIN = process.env.APERTURE_TEST_PI_BIN?.trim() || "pi";
const INSTALLED_PI_SUBAGENTS =
  process.env.APERTURE_TEST_PI_SUBAGENTS_DIR?.trim() ||
  path.join(os.homedir(), ".pi", "agent", "npm", "node_modules", "pi-subagents");
const REQUIRE_NATIVE_PI_SMOKE = process.env.APERTURE_REQUIRE_NATIVE_PI_SMOKE === "1";

const BASE_APERTURE_MODELS = [
  {
    provider: APERTURE_PROVIDER,
    id: "openai/gpt-6.2-sol",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null },
    input: ["text", "image"],
    contextWindow: 1_050_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "openai/gpt-6.1-sol",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null },
    input: ["text", "image"],
    contextWindow: 1_050_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "openai/gpt-6-luna",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { minimal: null },
    input: ["text", "image"],
    contextWindow: 1_050_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "google/gemini-4-neon",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null },
    input: ["text", "image"],
    contextWindow: 1_048_576,
    maxTokens: 65_536,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "google/gemini-4-argon",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null },
    input: ["text", "image"],
    contextWindow: 1_048_576,
    maxTokens: 65_536,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "anthropic/claude-sonnet-5.6",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    compat: { forceAdaptiveThinking: true, supportsTemperature: false },
    input: ["text", "image"],
    contextWindow: 1_000_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "anthropic/claude-sonnet-5.5",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    compat: { forceAdaptiveThinking: true, supportsTemperature: false },
    input: ["text", "image"],
    contextWindow: 1_000_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "anthropic/claude-opus-5.5",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    input: ["text", "image"],
    contextWindow: 1_000_000,
    maxTokens: 128_000,
  },
  {
    provider: APERTURE_PROVIDER,
    id: "openai/gpt-6.2-astra",
    api: "anthropic-messages",
    baseUrl: "http://ai",
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null },
    input: ["text", "image"],
    contextWindow: 1_050_000,
    maxTokens: 128_000,
  },
];

function makeModelsJson(models = BASE_APERTURE_MODELS, overrides = {}) {
  return {
    providers: {
      [APERTURE_PROVIDER]: {
        baseUrl: "http://ai",
        api: "anthropic-messages",
        apiKey: "not-required",
        models: models.map(({ provider: _p, api: _a, baseUrl: _b, ...rest }) => ({
          ...rest,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        })),
        ...overrides,
      },
    },
  };
}

function makeCatalogResponse(ids, status = 200, extraHeaders = {}) {
  const body = JSON.stringify({ object: "list", data: ids.map((id) => ({ id, object: "model" })) });
  return new Response(body, {
    status,
    headers: { "content-type": "application/json", ...extraHeaders },
  });
}

function createQueueFetch(responses) {
  const calls = [];
  let idx = 0;
  const fetchFn = async (url, init) => {
    calls.push({ url, init });
    if (idx >= responses.length) {
      throw new Error(`Unexpected extra fetch call #${calls.length}`);
    }
    const next = responses[idx++];
    if (typeof next === "function") return next(url, init, calls.length);
    if (next instanceof Error) throw next;
    return next;
  };
  return { fetch: fetchFn, calls };
}

function makeTempAgentFixture({ modelsJson, settingsJson, authJson, subagentConfigJson, ownerRoot } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-router-test-"));
  const agentDir = path.join(root, "agent");
  const workDir = path.join(root, "work");
  fs.mkdirSync(agentDir, { recursive: true });
  fs.mkdirSync(workDir, { recursive: true });

  const resolvedOwner = ownerRoot ?? path.join(root, "fake-pi-subagents");
  const agentsDir = path.join(resolvedOwner, "agents");
  const bundleDir = path.join(resolvedOwner, "bundle");
  if (!ownerRoot) {
    fs.mkdirSync(agentsDir, { recursive: true });
    fs.mkdirSync(bundleDir, { recursive: true });
    fs.writeFileSync(path.join(resolvedOwner, "package.json"), JSON.stringify({ name: "pi-subagents", version: "0.91.0" }));
    fs.writeFileSync(path.join(bundleDir, "index.js"), "// stub");
    for (const role of ["worker", "researcher", "scout", "reviewer", "oracle"]) {
      fs.writeFileSync(
        path.join(agentsDir, `${role}.md`),
        `---\nname: ${role}\ndescription: Builtin ${role}\nthinking: ${role === "worker" ? "high" : "medium"}\n---\nPrompt\n`,
      );
    }
  }

  if (modelsJson !== undefined) {
    fs.writeFileSync(path.join(agentDir, "models.json"), typeof modelsJson === "string" ? modelsJson : JSON.stringify(modelsJson, null, 2));
  } else {
    fs.writeFileSync(path.join(agentDir, "models.json"), JSON.stringify(makeModelsJson(), null, 2));
  }
  if (settingsJson !== undefined) {
    fs.writeFileSync(path.join(agentDir, "settings.json"), typeof settingsJson === "string" ? settingsJson : JSON.stringify(settingsJson, null, 2));
  }
  if (authJson !== undefined) {
    fs.writeFileSync(path.join(agentDir, "auth.json"), typeof authJson === "string" ? authJson : JSON.stringify(authJson, null, 2));
  }
  if (subagentConfigJson !== undefined) {
    const subCfgDir = path.join(agentDir, "extensions", "subagent");
    fs.mkdirSync(subCfgDir, { recursive: true });
    fs.writeFileSync(
      path.join(subCfgDir, "config.json"),
      typeof subagentConfigJson === "string" ? subagentConfigJson : JSON.stringify(subagentConfigJson, null, 2),
    );
  }

  return {
    root,
    agentDir,
    workDir,
    ownerRoot: fs.realpathSync(resolvedOwner),
    subagentToolPath: fs.realpathSync(path.join(resolvedOwner, "bundle", "index.js")),
    cleanup: () => fs.rmSync(root, { recursive: true, force: true }),
  };
}

function createFakePiHost({
  flags = {},
  models = BASE_APERTURE_MODELS,
  availableModels,
  scopedModels = [],
  activeModel,
  thinkingLevel = "medium",
  projectTrusted = true,
  hasUI = true,
  mode = "tui",
  cwd,
  subagentToolPath,
  includeSubagentLaunch = true,
  registeredProviderConfig,
  providerObj,
} = {}) {
  const handlers = new Map();
  const virtualModels = new Map();
  const tools = new Map();
  const commands = new Map();
  const registeredFlags = new Map();
  const notifications = [];
  const statuses = [];
  let authResolverCalls = 0;

  if (subagentToolPath) {
    tools.set("subagent", {
      name: "subagent",
      sourceInfo: { path: subagentToolPath, source: "package", scope: "user", origin: "package" },
    });
  }
  if (includeSubagentLaunch) {
    tools.set("subagent_launch", {
      name: "subagent_launch",
      exposure: "deferred",
      sourceInfo: { path: subagentToolPath ?? "stub", source: "package", scope: "user", origin: "package" },
    });
  }

  const allModels = () => [
    ...models,
    ...[...virtualModels.values()].map((vm) => ({
      provider: vm.provider,
      id: vm.id,
      api: "pi-virtual",
      baseUrl: "",
      reasoning: true,
      input: vm.input ?? ["text", "image"],
    })),
  ];

  const modelRegistry = {
    getAll: () => allModels(),
    getAvailable: () => (availableModels ? [...availableModels] : allModels()),
    find: (provider, id) => allModels().find((m) => m.provider === provider && m.id === id),
    getProvider: (id) => (id === APERTURE_PROVIDER ? providerObj ?? { id: APERTURE_PROVIDER, baseUrl: "http://ai" } : undefined),
    getRegisteredProviderConfig: (id) => (id === APERTURE_PROVIDER ? registeredProviderConfig : undefined),
    getError: () => undefined,
    // Auth resolvers MUST NEVER be called by the availability router.
    getProviderAuth: () => {
      authResolverCalls += 1;
      throw new Error("FORBIDDEN: getProviderAuth must never be called");
    },
    getApiKeyForProvider: () => {
      authResolverCalls += 1;
      throw new Error("FORBIDDEN: getApiKeyForProvider must never be called");
    },
    getApiKeyAndHeaders: () => {
      authResolverCalls += 1;
      throw new Error("FORBIDDEN: getApiKeyAndHeaders must never be called");
    },
  };

  const pi = {
    registerFlag(name, spec) {
      registeredFlags.set(name, spec);
    },
    getFlag(name) {
      return flags[name];
    },
    registerVirtualModel(def) {
      virtualModels.set(`${def.provider}/${def.id}`, def);
    },
    unregisterVirtualModel(provider, id) {
      virtualModels.delete(`${provider}/${id}`);
    },
    registerTool(def) {
      tools.set(def.name, def);
    },
    getAllTools() {
      return [...tools.values()];
    },
    registerCommand(name, spec) {
      commands.set(name, spec);
    },
    getCommands() {
      return [...commands.keys()].map((name) => ({ name, source: "extension" }));
    },
    on(event, fn) {
      const list = handlers.get(event) ?? [];
      list.push(fn);
      handlers.set(event, list);
      return () => {
        const current = handlers.get(event) ?? [];
        const idx = current.indexOf(fn);
        if (idx >= 0) current.splice(idx, 1);
      };
    },
  };

  const ctx = {
    cwd: cwd ?? process.cwd(),
    mode,
    hasUI,
    model: activeModel ?? models[0],
    thinkingLevel,
    scopedModels,
    modelRegistry,
    isProjectTrusted: () => projectTrusted,
    sessionManager: {
      getSessionFile: () => null,
      getSessionId: () => "test-session-id",
      getLeafId: () => null,
    },
    ui: {
      notify(message, level) {
        notifications.push({ message, level });
      },
      setStatus(key, text) {
        statuses.push({ key, text });
      },
    },
  };

  async function emit(eventName, eventPayload = {}) {
    const list = handlers.get(eventName) ?? [];
    let last;
    for (const fn of list) {
      const res = await fn(eventPayload, ctx);
      if (res !== undefined) last = res;
    }
    return last;
  }

  return {
    pi,
    ctx,
    virtualModels,
    tools,
    commands,
    registeredFlags,
    notifications,
    statuses,
    emit,
    getAuthResolverCalls: () => authResolverCalls,
  };
}

function createFakePreflightResolver({ ownerRoot, overrides = {} } = {}) {
  const calls = [];
  const defaultModels = {
    worker: `${APERTURE_PROVIDER}/google/gemini-4-neon:high`,
    researcher: `${APERTURE_PROVIDER}/google/gemini-4-neon:medium`,
    scout: `${APERTURE_PROVIDER}/openai/gpt-6-luna:low`,
    reviewer: `${APERTURE_PROVIDER}/anthropic/claude-opus-5.5:high`,
    oracle: `${APERTURE_PROVIDER}/openai/gpt-6.2-astra:high`,
  };
  const aliases = {
    developer: "worker",
    coder: "worker",
    implementer: "worker",
    develop: "worker",
  };

  async function resolveSubagentLaunchContract(input) {
    calls.push(input);
    if (typeof overrides.handler === "function") {
      const custom = await overrides.handler(input, calls.length);
      if (custom !== undefined) return custom;
    }

    const canonical = aliases[input.agent] ?? input.agent;
    const roleOverride = overrides.roles?.[canonical] ?? {};
    if (roleOverride.error) {
      return { ok: false, code: roleOverride.error.code ?? "preflight_error", message: roleOverride.error.message ?? "denied", diagnostics: [] };
    }
    if (roleOverride.throwError) {
      throw new Error(roleOverride.throwError);
    }

    const source = roleOverride.source ?? "builtin";
    const filePath = roleOverride.filePath ?? path.join(ownerRoot, "agents", `${canonical}.md`);
    let resolvedModel;
    if (input.model !== undefined) {
      if (input.model === "inherit") {
        resolvedModel = input.parentModel ? `${input.parentModel.provider}/${input.parentModel.id}` : undefined;
      } else {
        resolvedModel = input.model;
      }
    } else if (Object.hasOwn(roleOverride, "model")) {
      resolvedModel = roleOverride.model;
    } else if (defaultModels[canonical]) {
      resolvedModel = defaultModels[canonical];
    } else {
      resolvedModel = input.parentModel ? `${input.parentModel.provider}/${input.parentModel.id}` : undefined;
    }

    // Apply modelScope/thinkingCeiling simulation if configured on fixture
    if (roleOverride.rejectModel && resolvedModel && resolvedModel.startsWith(roleOverride.rejectModel)) {
      return {
        ok: false,
        code: roleOverride.rejectCode ?? "model_scope",
        message: roleOverride.rejectMessage ?? `Model '${resolvedModel}' rejected by ${roleOverride.rejectCode ?? "model_scope"}.`,
        diagnostics: [],
      };
    }

    const thinking =
      input.thinking !== undefined
        ? input.thinking
        : roleOverride.thinking ?? (canonical === "worker" || canonical === "reviewer" || canonical === "oracle" ? "high" : "medium");

    return {
      ok: true,
      contract: {
        version: 3,
        runId: "preflight",
        agent: {
          name: canonical,
          source,
          filePath,
          definitionProjectionVersion: 1,
          definitionDigest: "stub-digest",
          shadowedCandidates: [],
        },
        context: input.context ?? "fresh",
        ...(resolvedModel !== undefined ? { model: resolvedModel } : {}),
        ...(thinking ? { thinking } : {}),
        diagnostics: [],
        launchContractDigest: "stub-launch",
        digest: "stub-contract",
      },
    };
  }

  return {
    calls,
    adapter: {
      ok: true,
      ownerRoot,
      ownerVersion: "0.91.0",
      resolveSubagentLaunchContract,
    },
  };
}

// ============================================================================
// PART 1: OFFLINE UNIT & HOOK FIXTURE TESTS (FAKE CONTEXT — NO REAL COMPLETIONS)
// ============================================================================

test("[offline fixture] disabled by default and PI_SUBAGENT_CHILD guard perform zero GETs and zero registrations", async () => {
  const fx = makeTempAgentFixture();
  try {
    const q = createQueueFetch([]);
    const host = createFakePiHost({ cwd: fx.workDir, subagentToolPath: fx.subagentToolPath });
    const preflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });

    const rt = createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      preflightAdapter: preflight.adapter,
    });
    await host.emit("session_start");

    assert.equal(rt.getPolicy().enabled, false);
    assert.equal(rt.isVirtualRegistered(), false);
    assert.equal(host.virtualModels.size, 0);
    assert.equal(rt.isPrepareToolRegistered(), false);
    assert.equal(host.tools.has(PREPARE_TOOL_NAME), false);

    const input = { agent: "worker", task: "do work" };
    const block = await host.emit("tool_call", { toolName: "subagent", input });
    assert.equal(block, undefined);
    assert.equal(input.model, undefined);
    assert.equal(q.calls.length, 0);
    assert.equal(preflight.calls.length, 0);

    // Child process guard: PI_SUBAGENT_CHILD=1 forces disabled even with explicit flags
    const childHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "main,worker,researcher" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
    });
    const childRt = createApertureAvailabilityExtension(childHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi", `--${FLAG_ROLES}`, "main,worker,researcher"],
      env: { PI_SUBAGENT_CHILD: "1" },
      fetch: q.fetch,
      preflightAdapter: preflight.adapter,
    });
    await childHost.emit("session_start");
    assert.equal(childRt.getPolicy().enabled, false);
    assert.equal(childRt.getPolicy().childProcessBlocked, true);
    assert.equal(childHost.virtualModels.size, 0);
    assert.equal(childHost.tools.has(PREPARE_TOOL_NAME), false);
    assert.equal(q.calls.length, 0);
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] policy validation accepts roles flag and JSON config and fails closed on conflicts/invalid inputs", async () => {
  const fx = makeTempAgentFixture();
  try {
    const validCfg = path.join(fx.root, "policy.json");
    fs.writeFileSync(validCfg, JSON.stringify({ version: 1, enabledRoles: ["main", "worker"], deadlineMs: 1200, baseUrl: "http://ai" }));
    const resCfg = resolveOptInPolicy({ argv: ["node", "pi", `--${FLAG_CONFIG}`, validCfg], env: {} });
    assert.equal(resCfg.ok, true);
    assert.deepEqual(resCfg.policy.enabledRoles, ["main", "worker"]);
    assert.equal(resCfg.policy.deadlineMs, 1200);

    // Conflicting sources fail closed
    const conflict = resolveOptInPolicy({
      argv: ["node", "pi", `--${FLAG_ROLES}`, "main", `--${FLAG_CONFIG}`, validCfg],
      env: {},
    });
    assert.equal(conflict.ok, false);
    assert.equal(conflict.reason, "conflicting_policy_sources");

    // Invalid role, bad version, extra key, non-canonical baseUrl all fail closed
    assert.equal(resolveOptInPolicy({ argv: ["node", "pi", `--${FLAG_ROLES}`, "reviewer"], env: {} }).ok, false);
    assert.equal(validatePolicyObject({ version: 2, enabledRoles: ["main"] }).ok, false);
    assert.equal(validatePolicyObject({ version: 1, enabledRoles: ["main"], extra: true }).ok, false);
    assert.equal(validatePolicyObject({ version: 1, enabledRoles: ["main"], baseUrl: "https://ai" }).ok, false);
    assert.equal(validatePolicyObject({ version: 1, enabledRoles: ["main"], deadlineMs: 99999 }).ok, false);

    // Physical default selection untouched even when main virtual model is enabled
    const q = createQueueFetch([]);
    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "main" },
      cwd: fx.workDir,
      activeModel: BASE_APERTURE_MODELS[0],
    });
    createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
    });
    await host.emit("session_start");
    assert.equal(host.ctx.model.id, "openai/gpt-6.2-sol");
    assert.equal(host.virtualModels.has(VIRTUAL_MAIN_QUALIFIED_ID), true);
    assert.equal(q.calls.length, 0);
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] main virtual model handles all four root reasons: user, continuation, retry, and direct", async () => {
  const fx = makeTempAgentFixture();
  try {
    const diagnostics = [];
    const q = createQueueFetch([
      // 1. user turn: preferred absent -> fallback to gpt-6.1-sol
      makeCatalogResponse(["openai/gpt-6.1-sol"]),
      // 2. user turn: preferred returns -> switches back to gpt-6.2-sol (same alias reflects fresh catalog)
      makeCatalogResponse(["openai/gpt-6.2-sol", "openai/gpt-6.1-sol"]),
      // 3. continuation: verifies previous gpt-6.1-sol still advertised
      makeCatalogResponse(["openai/gpt-6.2-sol", "openai/gpt-6.1-sol"]),
      // 4. continuation: previous gpt-6.1-sol disappeared -> MUST fail, never replace with gpt-6.2-sol
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      // 5. retry: failed.model verified fresh -> stays on failed.model + failed.thinkingLevel
      makeCatalogResponse(["openai/gpt-6.1-sol", "openai/gpt-6.2-sol"]),
      // 6. retry: failed.model disappeared -> MUST fail, never switch
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      // 7. direct: verifiable previous physical pin advertised -> allowed
      makeCatalogResponse(["openai/gpt-6.1-sol"]),
      // 8. direct: previous physical pin disappeared -> MUST fail
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
    ]);

    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "main" },
      cwd: fx.workDir,
      hasUI: false,
      mode: "print",
    });
    createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      onDiagnostic: (d) => diagnostics.push(d),
    });
    await host.emit("session_start");
    const vm = host.virtualModels.get(VIRTUAL_MAIN_QUALIFIED_ID);
    assert.ok(vm);

    const sol62 = BASE_APERTURE_MODELS[0];
    const sol61 = BASE_APERTURE_MODELS[1];

    // 1. user -> fallback
    const r1 = await vm.route({ reason: "user", thinkingLevel: "medium", messages: [{ role: "user", content: "secret prompt xyz" }] }, host.ctx);
    assert.equal(r1.model.id, "openai/gpt-6.1-sol");
    assert.equal(r1.thinkingLevel, "medium");
    assert.ok(diagnostics.some((d) => d.level === "warning" && d.message.includes("gpt-6.2-sol") && d.message.includes("gpt-6.1-sol")));
    // Verify no conversation content leaked into diagnostics
    assert.ok(diagnostics.every((d) => !d.message.includes("secret prompt xyz")));

    // 2. user -> fresh GET picks preferred again even though prior turn used gpt-6.1-sol
    const r2 = await vm.route({ reason: "user", thinkingLevel: "high", previous: { model: sol61, thinkingLevel: "medium" }, messages: [] }, host.ctx);
    assert.equal(r2.model.id, "openai/gpt-6.2-sol");
    assert.equal(r2.thinkingLevel, "high");
    assert.ok(diagnostics.some((d) => d.level === "info" && d.message.includes("switch")));

    // 3. continuation -> keeps previous physical pin + thinking level
    const r3 = await vm.route({ reason: "continuation", thinkingLevel: "high", previous: { model: sol61, thinkingLevel: "low" }, messages: [] }, host.ctx);
    assert.equal(r3.model.id, "openai/gpt-6.1-sol");
    assert.equal(r3.thinkingLevel, "low");

    // 4. continuation -> missing previous fails BEFORE GET
    const callsBeforeMissingCont = q.calls.length;
    await assert.rejects(() => vm.route({ reason: "continuation", thinkingLevel: "medium", messages: [] }, host.ctx), /provenance/i);
    assert.equal(q.calls.length, callsBeforeMissingCont);

    // 4b. continuation -> pinned model vanished fails, NEVER replaces with gpt-6.2-sol
    await assert.rejects(
      () => vm.route({ reason: "continuation", thinkingLevel: "medium", previous: { model: sol61, thinkingLevel: "medium" }, messages: [] }, host.ctx),
      /refusing to replace pin/i,
    );

    // 5. retry without failed (routing itself failed) MUST fail even when previous exists, with ZERO GET
    const callsBeforeRetryNoFailed = q.calls.length;
    await assert.rejects(
      () => vm.route({ reason: "retry", thinkingLevel: "medium", previous: { model: sol62, thinkingLevel: "medium" }, messages: [] }, host.ctx),
      /failed\.model/i,
    );
    assert.equal(q.calls.length, callsBeforeRetryNoFailed);

    // 5b. retry with failed.model succeeds when advertised and keeps failed.thinkingLevel
    const r5 = await vm.route(
      {
        reason: "retry",
        thinkingLevel: "high",
        previous: { model: sol62, thinkingLevel: "high" },
        failed: { model: sol61, thinkingLevel: "low", message: { stopReason: "error", errorMessage: "429" } },
        messages: [],
      },
      host.ctx,
    );
    assert.equal(r5.model.id, "openai/gpt-6.1-sol");
    assert.equal(r5.thinkingLevel, "low");

    // 6. retry when failed.model disappeared -> fails closed, no switch
    await assert.rejects(
      () =>
        vm.route(
          {
            reason: "retry",
            thinkingLevel: "medium",
            failed: { model: sol61, thinkingLevel: "medium", message: { stopReason: "error" } },
            messages: [],
          },
          host.ctx,
        ),
      /refusing to replace pin/i,
    );

    // 7. direct without provenance (e.g., compaction) -> fails closed BEFORE GET
    const callsBeforeDirectNoPrev = q.calls.length;
    await assert.rejects(() => vm.route({ reason: "direct", thinkingLevel: "medium", messages: [] }, host.ctx), /provenance/i);
    assert.equal(q.calls.length, callsBeforeDirectNoPrev);

    // 7b. direct with verifiable approved previous pin -> allowed
    const r7 = await vm.route({ reason: "direct", thinkingLevel: "medium", previous: { model: sol61, thinkingLevel: "low" }, messages: [] }, host.ctx);
    assert.equal(r7.model.id, "openai/gpt-6.1-sol");
    assert.equal(r7.thinkingLevel, "low");

    // 8. direct when previous pin vanished -> fails closed
    await assert.rejects(
      () => vm.route({ reason: "direct", thinkingLevel: "medium", previous: { model: sol61, thinkingLevel: "medium" }, messages: [] }, host.ctx),
      /refusing to replace pin/i,
    );
    assert.equal(q.calls.length, 8);
    assert.equal(host.getAuthResolverCalls(), 0);
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] main enforces physical-ID collision guard, capability/thinking/modality/scope compatibility, and no cache reuse on error", async () => {
  const fx = makeTempAgentFixture();
  try {
    // 1. Physical-ID collision guard prevents virtual model registration
    const collidingModels = [
      ...BASE_APERTURE_MODELS,
      {
        provider: APERTURE_PROVIDER,
        id: VIRTUAL_MAIN_MODEL_ID,
        api: "anthropic-messages",
        baseUrl: "http://ai",
        reasoning: true,
        input: ["text", "image"],
      },
    ];
    const fxCollision = makeTempAgentFixture({ modelsJson: makeModelsJson(collidingModels) });
    try {
      const hostCol = createFakePiHost({ flags: { [FLAG_ROLES]: "main" }, models: collidingModels, cwd: fxCollision.workDir });
      const rtCol = createApertureAvailabilityExtension(hostCol.pi, { agentDir: fxCollision.agentDir, argv: ["node", "pi"], env: {} });
      await hostCol.emit("session_start");
      assert.equal(rtCol.isVirtualRegistered(), false);
      assert.equal(hostCol.virtualModels.size, 0);
    } finally {
      fxCollision.cleanup();
    }

    // 2. Thinking incompatibility (no implicit clamp): off/xhigh rejected on gpt-6.2-sol
    const q = createQueueFetch([
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      // 5. Successful discovery followed by HTTP 500 -> cannot reuse prior observation!
      makeCatalogResponse(["openai/gpt-6.2-sol"]),
      new Response('{"error":"RAW_SECRET_PAYLOAD_SHOULD_NOT_LEAK"}', { status: 500 }),
    ]);

    // Text-only variant to test image modality rejection
    const textOnlyModels = BASE_APERTURE_MODELS.map((m) =>
      m.id === "openai/gpt-6.2-sol" ? { ...m, input: ["text"] } : m,
    );
    const diagnostics = [];
    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "main" },
      models: textOnlyModels,
      scopedModels: [{ model: textOnlyModels[0], thinkingLevel: "medium" }],
      cwd: fx.workDir,
    });
    const rt = createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      onDiagnostic: (d) => diagnostics.push(d),
    });
    await host.emit("session_start");
    const vm = host.virtualModels.get(VIRTUAL_MAIN_QUALIFIED_ID);

    // Thinking level 'off' disallowed by thinkingLevelMap { off: null }
    await assert.rejects(() => vm.route({ reason: "user", thinkingLevel: "off", messages: [] }, host.ctx), /does not support thinking level 'off'/i);
    // Thinking level 'xhigh' disallowed
    await assert.rejects(() => vm.route({ reason: "user", thinkingLevel: "xhigh", messages: [] }, host.ctx), /does not support thinking level 'xhigh'/i);
    // Image modality requested against text-only model
    await assert.rejects(
      () =>
        vm.route(
          { reason: "user", thinkingLevel: "medium", messages: [{ role: "user", content: [{ type: "image", data: "abc", mimeType: "image/png" }] }] },
          host.ctx,
        ),
      /image input/i,
    );
    // Scoped thinkingLevel mismatch (scoped requires 'medium', request asks 'high')
    await assert.rejects(
      () => vm.route({ reason: "user", thinkingLevel: "high", messages: [] }, host.ctx),
      /requires thinking level 'medium'/i,
    );
    // Compatible request succeeds
    const ok = await vm.route({ reason: "user", thinkingLevel: "medium", messages: [{ role: "user", content: "hi" }] }, host.ctx);
    assert.equal(ok.model.id, "openai/gpt-6.2-sol");
    assert.equal(rt.getLastObservation().selectedModel, "openai/gpt-6.2-sol");

    // Next request fails HTTP 500 -> MUST fail (no cache reuse) and NEVER leak raw response body
    await assert.rejects(() => vm.route({ reason: "user", thinkingLevel: "medium", messages: [] }, host.ctx), /discovery unavailable/i);
    assert.ok(diagnostics.every((d) => !d.message.includes("RAW_SECRET_PAYLOAD_SHOULD_NOT_LEAK")));
    assert.equal(rt.getLastObservation().outcome, "http_status");
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] transport preconditions reject auth commands/headers/auth.json/endpoint drift BEFORE fetch without executing commands", async () => {
  const sentinelRoot = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-auth-sentinel-"));
  const sentinel = path.join(sentinelRoot, "COMMAND_EXECUTED");
  try {
    const cases = [
      {
        name: "!command apiKey in models.json",
        fixtureOpts: { modelsJson: makeModelsJson(BASE_APERTURE_MODELS, { apiKey: `!touch ${sentinel}` }) },
        env: {},
        pattern: /managed placeholder/i,
      },
      {
        name: "custom headers in models.json",
        fixtureOpts: { modelsJson: makeModelsJson(BASE_APERTURE_MODELS, { headers: { Authorization: "Bearer secret" } }) },
        env: {},
        pattern: /custom headers/i,
      },
      {
        name: "authHeader: true in models.json",
        fixtureOpts: { modelsJson: makeModelsJson(BASE_APERTURE_MODELS, { authHeader: true }) },
        env: {},
        pattern: /authHeader/i,
      },
      {
        name: "endpoint drift in models.json",
        fixtureOpts: { modelsJson: makeModelsJson(BASE_APERTURE_MODELS, { baseUrl: "https://evil.example" }) },
        env: {},
        pattern: /canonical 'http:\/\/ai'/i,
      },
      {
        name: "auth.json override for aperture-anthropic",
        fixtureOpts: { authJson: { [APERTURE_PROVIDER]: { type: "api_key", key: "secret" } } },
        env: {},
        pattern: /auth\.json/i,
      },
      {
        name: "ANTHROPIC_API_KEY env override",
        fixtureOpts: {},
        env: { ANTHROPIC_API_KEY: "sk-ant-secret" },
        pattern: /ANTHROPIC_API_KEY/i,
      },
      {
        name: "not-required env override",
        fixtureOpts: {},
        env: { "not-required": "override-key" },
        pattern: /not-required/i,
      },
    ];

    for (const tc of cases) {
      const fx = makeTempAgentFixture(tc.fixtureOpts);
      try {
        const q = createQueueFetch([]);
        const host = createFakePiHost({ flags: { [FLAG_ROLES]: "main" }, cwd: fx.workDir });
        createApertureAvailabilityExtension(host.pi, {
          agentDir: fx.agentDir,
          argv: ["node", "pi"],
          env: tc.env,
          fetch: q.fetch,
          onDiagnostic: () => {},
        });
        await host.emit("session_start");
        const vm = host.virtualModels.get(VIRTUAL_MAIN_QUALIFIED_ID);
        await assert.rejects(() => vm.route({ reason: "user", thinkingLevel: "medium", messages: [] }, host.ctx), tc.pattern, tc.name);
        assert.equal(q.calls.length, 0, `${tc.name} must fail before fetch`);
        assert.equal(host.getAuthResolverCalls(), 0, `${tc.name} must never call auth resolvers`);
        assert.equal(fs.existsSync(sentinel), false, `${tc.name} must never execute !command`);
      } finally {
        fx.cleanup();
      }
    }
  } finally {
    fs.rmSync(sentinelRoot, { recursive: true, force: true });
  }
});

test("[offline fixture] managed Claude/Aperture ANTHROPIC_* env allowlist accepts exact alias pair and rejects wrong/empty/custom/prior overrides before fetch without leaking values", async () => {
  const sentinelRoot = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-env-sentinel-"));
  const sentinel = path.join(sentinelRoot, "ENV_COMMAND_EXECUTED");
  try {
    const allowedEnvs = [
      {
        name: "exact alias pair alone",
        env: {
          ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
          ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
        },
      },
      {
        name: "full Claude Code managed env (wantedEnv)",
        env: {
          ANTHROPIC_BASE_URL: "http://ai",
          ANTHROPIC_AUTH_TOKEN: "-",
          ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
          ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
        },
      },
      {
        name: "full Claude Code managed env plus exact ANTHROPIC_MODEL Opus 5.5",
        env: {
          ANTHROPIC_BASE_URL: "http://ai",
          ANTHROPIC_AUTH_TOKEN: "-",
          ANTHROPIC_MODEL: "anthropic/claude-opus-5.5",
          ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
          ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
        },
      },
      {
        name: "explicitly undefined alias keys treated as unset",
        env: {
          ANTHROPIC_DEFAULT_OPUS_MODEL: undefined,
          ANTHROPIC_DEFAULT_SONNET_MODEL: undefined,
        },
      },
    ];

    for (const tc of allowedEnvs) {
      const fx = makeTempAgentFixture();
      try {
        const q = createQueueFetch([
          makeCatalogResponse(["openai/gpt-6.2-sol"]),
          makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
        ]);
        const host = createFakePiHost({
          flags: { [FLAG_ROLES]: "main,worker" },
          cwd: fx.workDir,
          subagentToolPath: fx.subagentToolPath,
        });
        const preflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });
        createApertureAvailabilityExtension(host.pi, {
          agentDir: fx.agentDir,
          argv: ["node", "pi"],
          env: tc.env,
          fetch: q.fetch,
          preflightAdapter: preflight.adapter,
          onDiagnostic: () => {},
        });
        await host.emit("session_start");

        // Main virtual routing succeeds
        const vm = host.virtualModels.get(VIRTUAL_MAIN_QUALIFIED_ID);
        const mainRes = await vm.route({ reason: "user", thinkingLevel: "medium", messages: [] }, host.ctx);
        assert.equal(mainRes.model.id, "openai/gpt-6.2-sol", `${tc.name}: main route`);

        // Worker fallback resolves Neon -> Sonnet 5.6
        const workerInput = { agent: "worker", task: "implement" };
        assert.equal(await host.emit("tool_call", { toolName: "subagent", input: workerInput }), undefined, `${tc.name}: worker fallback`);
        assert.equal(workerInput.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`, `${tc.name}: worker fallback model`);

        // Explicit Sonnet 5.5 pin stays untouched with zero extra fetches
        const pinned55 = {
          agent: "worker",
          task: "explicit rollback pin",
          model: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5`,
        };
        assert.equal(await host.emit("tool_call", { toolName: "subagent", input: pinned55 }), undefined, `${tc.name}: explicit 5.5 pin`);
        assert.equal(pinned55.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5`, `${tc.name}: explicit 5.5 pin preserved`);
        assert.equal(q.calls.length, 2, `${tc.name}: exactly 2 fetches (main + worker fallback, 0 for explicit 5.5 pin)`);
      } finally {
        fx.cleanup();
      }
    }

    const deniedCases = [
      {
        name: "prior Sonnet 5.5 default alias",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.5" },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
        secret: "claude-sonnet-5.5",
      },
      {
        name: "pending Opus 5.6 default alias",
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.6" },
        keyPattern: /ANTHROPIC_DEFAULT_OPUS_MODEL/,
        secret: "claude-opus-5.6",
      },
      {
        name: "empty ANTHROPIC_DEFAULT_SONNET_MODEL",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "" },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
      },
      {
        name: "empty ANTHROPIC_DEFAULT_OPUS_MODEL",
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "" },
        keyPattern: /ANTHROPIC_DEFAULT_OPUS_MODEL/,
      },
      {
        name: "whitespace-only ANTHROPIC_DEFAULT_SONNET_MODEL",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "   " },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
      },
      {
        name: "trailing-space ANTHROPIC_DEFAULT_SONNET_MODEL",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6 " },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
      },
      {
        name: "empty ANTHROPIC_BASE_URL",
        env: { ANTHROPIC_BASE_URL: "" },
        keyPattern: /ANTHROPIC_BASE_URL/,
      },
      {
        name: "empty ANTHROPIC_AUTH_TOKEN",
        env: { ANTHROPIC_AUTH_TOKEN: "" },
        keyPattern: /ANTHROPIC_AUTH_TOKEN/,
      },
      {
        name: "empty ANTHROPIC_MODEL",
        env: { ANTHROPIC_MODEL: "" },
        keyPattern: /ANTHROPIC_MODEL/,
      },
      {
        name: "empty ANTHROPIC_API_KEY",
        env: { ANTHROPIC_API_KEY: "" },
        keyPattern: /ANTHROPIC_API_KEY/,
      },
      {
        name: "custom secret ANTHROPIC_DEFAULT_SONNET_MODEL",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "secret-custom-sonnet-val" },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
        secret: "secret-custom-sonnet-val",
      },
      {
        name: "custom secret ANTHROPIC_DEFAULT_OPUS_MODEL",
        env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "secret-custom-opus-val" },
        keyPattern: /ANTHROPIC_DEFAULT_OPUS_MODEL/,
        secret: "secret-custom-opus-val",
      },
      {
        name: "command string in ANTHROPIC_DEFAULT_SONNET_MODEL",
        env: { ANTHROPIC_DEFAULT_SONNET_MODEL: `!touch ${sentinel}` },
        keyPattern: /ANTHROPIC_DEFAULT_SONNET_MODEL/,
        secret: sentinel,
      },
      {
        name: "unmanaged ANTHROPIC_DEFAULT_HAIKU_MODEL",
        env: { ANTHROPIC_DEFAULT_HAIKU_MODEL: "anthropic/claude-haiku-5.5" },
        keyPattern: /ANTHROPIC_DEFAULT_HAIKU_MODEL/,
        secret: "claude-haiku-5.5",
      },
      {
        name: "wrong ANTHROPIC_MODEL (Opus 5.6)",
        env: { ANTHROPIC_MODEL: "anthropic/claude-opus-5.6" },
        keyPattern: /ANTHROPIC_MODEL/,
        secret: "claude-opus-5.6",
      },
      {
        name: "wrong ANTHROPIC_BASE_URL with secret path",
        env: { ANTHROPIC_BASE_URL: "https://evil.example/secret-endpoint" },
        keyPattern: /ANTHROPIC_BASE_URL/,
        secret: "secret-endpoint",
      },
      {
        name: "wrong ANTHROPIC_AUTH_TOKEN with secret credential",
        env: { ANTHROPIC_AUTH_TOKEN: "sk-ant-secret-token-value" },
        keyPattern: /ANTHROPIC_AUTH_TOKEN/,
        secret: "sk-ant-secret-token-value",
      },
      {
        name: "ANTHROPIC_API_KEY secret credential",
        env: { ANTHROPIC_API_KEY: "sk-ant-secret-api-key" },
        keyPattern: /ANTHROPIC_API_KEY/,
        secret: "sk-ant-secret-api-key",
      },
      {
        name: "other ANTHROPIC_* prefix key with secret",
        env: { ANTHROPIC_CUSTOM_HEADERS: "x-api-key: secret-header-val" },
        keyPattern: /ANTHROPIC_CUSTOM_HEADERS/,
        secret: "secret-header-val",
      },
      {
        name: "CLAUDE_CODE_USE_BEDROCK override",
        env: { CLAUDE_CODE_USE_BEDROCK: "1" },
        keyPattern: /CLAUDE_CODE_USE_BEDROCK/,
      },
      {
        name: "empty CLAUDE_CODE_USE_VERTEX override",
        env: { CLAUDE_CODE_USE_VERTEX: "" },
        keyPattern: /CLAUDE_CODE_USE_VERTEX/,
      },
    ];

    for (const tc of deniedCases) {
      const fx = makeTempAgentFixture();
      try {
        const q = createQueueFetch([]);
        const diagnostics = [];
        const host = createFakePiHost({
          flags: { [FLAG_ROLES]: "main,worker" },
          cwd: fx.workDir,
          subagentToolPath: fx.subagentToolPath,
        });
        const preflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });
        createApertureAvailabilityExtension(host.pi, {
          agentDir: fx.agentDir,
          argv: ["node", "pi"],
          env: tc.env,
          fetch: q.fetch,
          preflightAdapter: preflight.adapter,
          onDiagnostic: (d) => diagnostics.push(d),
        });
        await host.emit("session_start");

        // Main virtual route rejects before fetch and does not leak secret value
        const vm = host.virtualModels.get(VIRTUAL_MAIN_QUALIFIED_ID);
        let mainErr;
        try {
          await vm.route({ reason: "user", thinkingLevel: "medium", messages: [] }, host.ctx);
        } catch (err) {
          mainErr = err;
        }
        assert.ok(mainErr, `${tc.name}: main route must reject`);
        assert.match(mainErr.message, tc.keyPattern, `${tc.name}: main error identifies key`);

        // Worker subagent route also blocks before fetch and leaves input unmutated
        const workerInput = { agent: "worker", task: "blocked-by-env" };
        const blockRes = await host.emit("tool_call", { toolName: "subagent", input: workerInput });
        assert.equal(blockRes?.block, true, `${tc.name}: worker route must block`);
        assert.match(blockRes.reason, tc.keyPattern, `${tc.name}: worker block identifies key`);
        assert.equal("model" in workerInput, false, `${tc.name}: worker input must stay unmutated`);

        assert.equal(q.calls.length, 0, `${tc.name}: must perform 0 fetches`);
        assert.equal(host.getAuthResolverCalls(), 0, `${tc.name}: must perform 0 auth resolver calls`);
        assert.equal(fs.existsSync(sentinel), false, `${tc.name}: must never execute !command`);

        if (tc.secret) {
          assert.equal(mainErr.message.includes(tc.secret), false, `${tc.name}: main error must not leak env value`);
          assert.equal(blockRes.reason.includes(tc.secret), false, `${tc.name}: worker block must not leak env value`);
          assert.ok(
            diagnostics.every((d) => !d.message.includes(tc.secret)),
            `${tc.name}: diagnostics must not leak env value`,
          );
        }
      } finally {
        fx.cleanup();
      }
    }
  } finally {
    fs.rmSync(sentinelRoot, { recursive: true, force: true });
  }
});

test("[offline fixture] direct subagent single/tasks/chain routing: fallback, same-alias catalog changes, protected roles, explicit pins, and all-or-nothing batches", async () => {
  const fx = makeTempAgentFixture({
    subagentConfigJson: { disabledFeatures: ["workflow-scripts"] },
  });
  try {
    const q = createQueueFetch([
      // 1. single worker -> fallback to claude-sonnet-5.6
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
      // 2. single worker next call -> preferred gemini-4-neon returns (same alias reflects fresh catalog!)
      makeCatalogResponse(["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"]),
      // 2c. single worker when catalog advertises ONLY old Sonnet 5.5 (Neon & Sonnet 5.6 absent) -> BLOCKED (no third fallback)
      makeCatalogResponse(["anthropic/claude-sonnet-5.5"]),
      // 3. mixed tasks[] batch -> worker gets fallback, reviewer untouched, explicit researcher untouched
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
      // 4. all-or-nothing batch failure: first leaf succeeds, second leaf fails discovery -> ZERO mutations
      makeCatalogResponse(["google/gemini-4-neon"]),
      makeCatalogResponse([]),
      // 5. options.chain (sequential + parallel) with workflow-scripts disabled
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
      makeCatalogResponse(["google/gemini-4-argon"]),
    ]);

    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker,researcher" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
    });
    const preflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });
    createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      preflightAdapter: preflight.adapter,
      onDiagnostic: () => {},
    });
    await host.emit("session_start");

    // 1. Single worker fallback — ONLY model mutated; original agent/task/label untouched
    const single1 = { agent: "worker", task: "implement feature", label: "impl" };
    const b1 = await host.emit("tool_call", { toolName: "subagent", input: single1 });
    assert.equal(b1, undefined);
    assert.deepEqual(single1, {
      agent: "worker",
      task: "implement feature",
      label: "impl",
      model: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`,
    });

    // 2. Single worker next call — preferred back -> picks gemini-4-neon
    const single2 = { agent: "worker", task: "next task" };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: single2 }), undefined);
    assert.equal(single2.model, `${APERTURE_PROVIDER}/google/gemini-4-neon`);

    // 2b. Protected role (reviewer) & explicit physical models (including retained Sonnet 5.5 pin) -> UNTOUCHED, zero GET!
    const callsBeforeUntouched = q.calls.length;
    const revInput = { agent: "reviewer", task: "review" };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: revInput }), undefined);
    assert.equal(revInput.model, undefined);

    const explicitInput = { agent: "worker", task: "pinned", model: `${APERTURE_PROVIDER}/openai/gpt-6-luna` };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: explicitInput }), undefined);
    assert.equal(explicitInput.model, `${APERTURE_PROVIDER}/openai/gpt-6-luna`);

    // Explicit per-run Sonnet 5.5 pin must remain unchanged (never rewritten to Sonnet 5.6)
    const explicitLegacySonnet = { agent: "worker", task: "pinned-legacy", model: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5` };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: explicitLegacySonnet }), undefined);
    assert.equal(explicitLegacySonnet.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5`);

    // subagent_resume & options.reuseFrom -> untouched, zero GET!
    assert.equal(await host.emit("tool_call", { toolName: "subagent_resume", input: { id: "abc", message: "continue" } }), undefined);
    const reuseInput = { tasks: [{ agent: "worker", task: "a" }], options: { reuseFrom: "old-run-id" } };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: reuseInput }), undefined);
    assert.equal(reuseInput.tasks[0].model, undefined);
    assert.equal(q.calls.length, callsBeforeUntouched);

    // 2c. Regression: catalog advertises ONLY old Sonnet 5.5 while Neon & Sonnet 5.6 are absent -> BLOCKED, no mutation
    const legacyOnlyInput = { agent: "worker", task: "no-legacy-fallback" };
    const legacyOnlyBlk = await host.emit("tool_call", { toolName: "subagent", input: legacyOnlyInput });
    assert.equal(legacyOnlyBlk?.block, true);
    assert.match(legacyOnlyBlk.reason, /no_approved_model_advertised/i);
    assert.equal(legacyOnlyInput.model, undefined);

    // 3. Mixed tasks[] batch
    const mixedBatch = {
      tasks: [
        { agent: "worker", task: "w1" },
        { agent: "reviewer", task: "r1" },
        { agent: "researcher", task: "res1", model: `${APERTURE_PROVIDER}/google/gemini-4-argon` },
      ],
    };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: mixedBatch }), undefined);
    assert.equal(mixedBatch.tasks[0].model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`);
    assert.equal(mixedBatch.tasks[1].model, undefined);
    assert.equal(mixedBatch.tasks[2].model, `${APERTURE_PROVIDER}/google/gemini-4-argon`);

    // 4. All-or-nothing batch failure: first leaf succeeds, second fails -> ZERO mutation on tasks[0]!
    const failingBatch = {
      tasks: [
        { agent: "worker", task: "w1" },
        { agent: "researcher", task: "r2" },
      ],
    };
    const batchBlock = await host.emit("tool_call", { toolName: "subagent", input: failingBatch });
    assert.equal(batchBlock?.block, true);
    assert.equal(failingBatch.tasks[0].model, undefined);
    assert.equal(failingBatch.tasks[1].model, undefined);

    // 5. options.chain (sequential + parallel group) when workflow-scripts disabled and subagent_launch present
    const chainInput = {
      options: {
        chain: [
          { agent: "worker", task: "step 1" },
          {
            parallel: [
              { agent: "researcher", task: "step 2a" },
              { agent: "reviewer", task: "step 2b" },
            ],
          },
        ],
      },
    };
    assert.equal(await host.emit("tool_call", { toolName: "subagent", input: chainInput }), undefined);
    assert.equal(chainInput.options.chain[0].model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`);
    assert.equal(chainInput.options.chain[1].parallel[0].model, `${APERTURE_PROVIDER}/google/gemini-4-argon`);
    assert.equal(chainInput.options.chain[1].parallel[1].model, undefined);
    assert.equal(q.calls.length, 8);
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] direct subagent guards: project shadow, higher pin, placement/runner, scope/ceiling denial, virtual child inheritance, chain without workflow-scripts/offer", async () => {
  const fx = makeTempAgentFixture({
    settingsJson: {
      subagents: {
        agentOverrides: {
          researcher: { machine: "workmac" },
        },
      },
    },
  });
  try {
    const q = createQueueFetch([
      // Used only for scope-denial test where fallback sonnet is rejected by second preflight
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
    ]);

    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "main,worker,researcher" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
      activeModel: { provider: APERTURE_PROVIDER, id: VIRTUAL_MAIN_MODEL_ID, api: "pi-virtual" },
    });
    const preflight = createFakePreflightResolver({
      ownerRoot: fx.ownerRoot,
      overrides: {
        roles: {
          // Scope rejection on fallback candidate
          worker: {
            rejectModel: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`,
            rejectCode: "model_scope",
          },
        },
      },
    });
    createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      preflightAdapter: preflight.adapter,
      onDiagnostic: () => {},
    });
    await host.emit("session_start");

    // 1. Root virtual model blocked as explicit, abbreviated, thinking-suffixed, and inherited child selection
    for (const badModel of [
      VIRTUAL_MAIN_QUALIFIED_ID,
      VIRTUAL_MAIN_MODEL_ID,
      `${VIRTUAL_MAIN_QUALIFIED_ID}:high`,
      "inherit",
    ]) {
      const inp = { agent: "reviewer", task: "x", model: badModel };
      const blk = await host.emit("tool_call", { toolName: "subagent", input: inp });
      assert.equal(blk?.block, true, `must block virtual child model ${badModel}`);
    }

    // Inherited virtual model (custom agent inheriting parent virtual model) -> BLOCKED
    const inheritPreflight = createFakePreflightResolver({
      ownerRoot: fx.ownerRoot,
      overrides: { roles: { delegate: { model: VIRTUAL_MAIN_QUALIFIED_ID } } },
    });
    const inheritHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "main,worker" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
      activeModel: { provider: APERTURE_PROVIDER, id: VIRTUAL_MAIN_MODEL_ID, api: "pi-virtual" },
    });
    createApertureAvailabilityExtension(inheritHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: createQueueFetch([]).fetch,
      preflightAdapter: inheritPreflight.adapter,
      onDiagnostic: () => {},
    });
    await inheritHost.emit("session_start");
    const inheritBlk = await inheritHost.emit("tool_call", { toolName: "subagent", input: { agent: "delegate", task: "hi" } });
    assert.equal(inheritBlk?.block, true);

    // 2. Machine placement via options.machine and settings.json agentOverrides.researcher.machine -> BLOCKED before GET
    const m1 = await host.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "x", options: { machine: "local" } } });
    assert.equal(m1?.block, true);
    assert.match(m1.reason, /options\.machine/i);

    const m2 = await host.emit("tool_call", { toolName: "subagent", input: { agent: "researcher", task: "x" } });
    assert.equal(m2?.block, true);
    assert.match(m2.reason, /machine placement/i);

    // 3. options.chain refused when workflow-scripts is NOT disabled
    const chainRefused = await host.emit("tool_call", {
      toolName: "subagent",
      input: { options: { chain: [{ agent: "worker", task: "a" }] } },
    });
    assert.equal(chainRefused?.block, true);
    assert.match(chainRefused.reason, /workflow-scripts/i);

    // 4. Fallback rejected by second preflight (model_scope) -> BLOCKED and input.model NOT mutated
    const scopeInput = { agent: "worker", task: "scoped" };
    const scopeBlk = await host.emit("tool_call", { toolName: "subagent", input: scopeInput });
    assert.equal(scopeBlk?.block, true);
    assert.match(scopeBlk.reason, /model_scope/i);
    assert.equal(scopeInput.model, undefined);
    assert.equal(q.calls.length, 1);

    // 5. Project shadow & higher-precedence pin & external runner
    const shadowFetch = createQueueFetch([]);
    const shadowHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker,researcher" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
    });
    const shadowPreflight = createFakePreflightResolver({
      ownerRoot: fx.ownerRoot,
      overrides: {
        roles: {
          // Project shadow for worker
          worker: { source: "project", filePath: path.join(fx.workDir, ".pi", "agents", "worker.md") },
          // Higher-precedence non-Aperture pin for researcher
          researcher: { source: "builtin", model: "github-copilot/gemini-4-argon:medium" },
        },
      },
    });
    const fxClean = makeTempAgentFixture();
    try {
      createApertureAvailabilityExtension(shadowHost.pi, {
        agentDir: fxClean.agentDir,
        argv: ["node", "pi"],
        env: {},
        fetch: shadowFetch.fetch,
        preflightAdapter: shadowPreflight.adapter,
        onDiagnostic: () => {},
      });
      await shadowHost.emit("session_start");

      const wShadow = { agent: "worker", task: "custom project worker" };
      assert.equal(await shadowHost.emit("tool_call", { toolName: "subagent", input: wShadow }), undefined);
      assert.equal(wShadow.model, undefined);

      const rHigher = { agent: "researcher", task: "higher pin" };
      assert.equal(await shadowHost.emit("tool_call", { toolName: "subagent", input: rHigher }), undefined);
      assert.equal(rHigher.model, undefined);
      assert.equal(shadowFetch.calls.length, 0);
    } finally {
      fxClean.cleanup();
    }

    // 6. Delayed multi-step options.chain declined when subagent_launch offer is unavailable
    const fxChainNoOffer = makeTempAgentFixture({ subagentConfigJson: { disabledFeatures: ["workflow-scripts"] } });
    try {
      const noOfferFetch = createQueueFetch([makeCatalogResponse(["google/gemini-4-neon"])]);
      const noOfferHost = createFakePiHost({
        flags: { [FLAG_ROLES]: "worker" },
        cwd: fxChainNoOffer.workDir,
        subagentToolPath: fxChainNoOffer.subagentToolPath,
        includeSubagentLaunch: false,
      });
      const noOfferPreflight = createFakePreflightResolver({ ownerRoot: fxChainNoOffer.ownerRoot });
      createApertureAvailabilityExtension(noOfferHost.pi, {
        agentDir: fxChainNoOffer.agentDir,
        argv: ["node", "pi"],
        env: {},
        fetch: noOfferFetch.fetch,
        preflightAdapter: noOfferPreflight.adapter,
        onDiagnostic: () => {},
      });
      await noOfferHost.emit("session_start");
      const delayedChain = {
        options: {
          chain: [
            { agent: "worker", task: "step 1" },
            { agent: "worker", task: "step 2" },
          ],
        },
      };
      const noOfferBlk = await noOfferHost.emit("tool_call", { toolName: "subagent", input: delayedChain });
      assert.equal(noOfferBlk?.block, true);
      assert.match(noOfferBlk.reason, /subagent_launch.*unavailable/i);
      assert.equal(delayedChain.options.chain[0].model, undefined);
      assert.equal(delayedChain.options.chain[1].model, undefined);
    } finally {
      fxChainNoOffer.cleanup();
    }
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] dynamic workflow: prepare tool advice, subagent_launch admission, no ignored mutation, and delayed pin disappearance", async () => {
  const fx = makeTempAgentFixture();
  try {
    const q = createQueueFetch([
      // 1. prepare tool: preferred absent -> recommends fallback sonnet 5.6 (advice only, no launch)
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
      // 1b. prepare tool: catalog advertises ONLY old Sonnet 5.5 -> error (no third automatic fallback)
      makeCatalogResponse(["anthropic/claude-sonnet-5.5"]),
      // 2. subagent_launch with explicit prepared pin still advertised -> permitted, untouched
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
      // 3. subagent_launch with delayed pin disappearance -> BLOCKED, never reselected
      makeCatalogResponse(["google/gemini-4-neon"]),
      // 4. subagent_launch with NO explicit model & preferred advertised -> permitted, untouched
      makeCatalogResponse(["google/gemini-4-neon"]),
      // 5. subagent_launch with NO explicit model & preferred absent -> BLOCKED with prepare-and-pin instruction, ZERO mutation
      makeCatalogResponse(["anthropic/claude-sonnet-5.6"]),
    ]);

    const host = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker,researcher" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
    });
    const preflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });
    createApertureAvailabilityExtension(host.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: q.fetch,
      preflightAdapter: preflight.adapter,
      onDiagnostic: () => {},
    });
    await host.emit("session_start");

    // 1. Prepare tool (metadata-only, returns physical recommendation)
    const prepTool = host.tools.get(PREPARE_TOOL_NAME);
    assert.ok(prepTool);
    const prepRes = await prepTool.execute("tc-1", { role: "worker", cwd: fx.workDir }, undefined, undefined, host.ctx);
    assert.equal(prepRes.isError, false);
    assert.equal(prepRes.details.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`);
    assert.equal(prepRes.details.fallbackUsed, true);
    assert.equal(prepRes.details.adviceOnly, true);

    // 1b. Prepare tool regression: catalog advertises ONLY old Sonnet 5.5 -> error, never recommends 5.5
    const prepLegacyOnly = await prepTool.execute("tc-1b", { role: "worker", cwd: fx.workDir }, undefined, undefined, host.ctx);
    assert.equal(prepLegacyOnly.isError, true);
    assert.equal(prepLegacyOnly.details.code, "no_approved_model_advertised");

    // 2. subagent_launch with explicit prepared pin still advertised -> allowed, zero mutation
    const launchExplicitOk = {
      workflowRunId: "wf-1",
      key: "step1",
      agent: "worker",
      task: "work",
      cwd: fx.workDir,
      model: prepRes.details.model,
    };
    assert.equal(await host.emit("tool_call", { toolName: "subagent_launch", input: launchExplicitOk }), undefined);
    assert.equal(launchExplicitOk.model, prepRes.details.model);
    assert.equal(launchExplicitOk.agent, "worker");

    // 2b. subagent_launch with explicit per-run Sonnet 5.5 pin -> preserved unchanged (not rewritten to 5.6)
    const callsBeforeLegacyPin = q.calls.length;
    const launchExplicitLegacySonnet = {
      workflowRunId: "wf-1",
      key: "step1b",
      agent: "worker",
      task: "work-legacy",
      cwd: fx.workDir,
      model: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5`,
    };
    assert.equal(await host.emit("tool_call", { toolName: "subagent_launch", input: launchExplicitLegacySonnet }), undefined);
    assert.equal(launchExplicitLegacySonnet.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.5`);
    assert.equal(q.calls.length, callsBeforeLegacyPin);

    // 3. subagent_launch when prepared/staged pin disappeared at delayed admission -> BLOCKED, never silently reselected!
    const launchPinGone = {
      workflowRunId: "wf-1",
      key: "step2",
      agent: "worker",
      task: "work",
      cwd: fx.workDir,
      model: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`,
    };
    const pinGoneBlk = await host.emit("tool_call", { toolName: "subagent_launch", input: launchPinGone });
    assert.equal(pinGoneBlk?.block, true);
    assert.match(pinGoneBlk.reason, /no longer advertised at admission/i);
    assert.equal(launchPinGone.model, `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`);

    // 4. subagent_launch with no explicit model when preferred IS freshly advertised -> allowed, zero mutation
    const launchNoModelOk = {
      workflowRunId: "wf-2",
      key: "step1",
      agent: "worker",
      task: "work",
      cwd: fx.workDir,
    };
    assert.equal(await host.emit("tool_call", { toolName: "subagent_launch", input: launchNoModelOk }), undefined);
    assert.equal(launchNoModelOk.model, undefined);
    assert.equal(launchNoModelOk.agent, "worker");

    // 5. subagent_launch with no explicit model when preferred is NOT advertised -> BLOCKED with prepare instruction, ZERO mutation
    const launchNoModelBlkInput = {
      workflowRunId: "wf-2",
      key: "step2",
      agent: "worker",
      task: "work",
      cwd: fx.workDir,
    };
    const noModelBlk = await host.emit("tool_call", { toolName: "subagent_launch", input: launchNoModelBlkInput });
    assert.equal(noModelBlk?.block, true);
    assert.match(noModelBlk.reason, new RegExp(PREPARE_TOOL_NAME));
    assert.equal(launchNoModelBlkInput.model, undefined);
    assert.equal(launchNoModelBlkInput.agent, "worker");
    assert.equal(launchNoModelBlkInput.task, "work");

    // 6. subagent_launch retained resume & missing cwd
    const callsBeforeExtra = q.calls.length;
    assert.equal(
      await host.emit("tool_call", {
        toolName: "subagent_launch",
        input: { workflowRunId: "wf-2", key: "step3", resume: "previous", task: "more" },
      }),
      undefined,
    );
    const missingCwdBlk = await host.emit("tool_call", {
      toolName: "subagent_launch",
      input: { workflowRunId: "wf-2", key: "step4", agent: "worker", task: "work" },
    });
    assert.equal(missingCwdBlk?.block, true);
    assert.match(missingCwdBlk.reason, /omitted cwd/i);
    assert.equal(q.calls.length, callsBeforeExtra);
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] project trust placement, external runner, unverified tool owner, thinking ceiling denial, and prepare tool negative errors", async () => {
  const fx = makeTempAgentFixture();
  try {
    // 1. Project .pi/settings.json machine placement honored when trusted, ignored when untrusted
    fs.mkdirSync(path.join(fx.workDir, ".pi"), { recursive: true });
    fs.writeFileSync(
      path.join(fx.workDir, ".pi", "settings.json"),
      JSON.stringify({ subagents: { agentOverrides: { worker: { machine: "remote-mac" } } } }),
    );
    const qTrust = createQueueFetch([makeCatalogResponse(["google/gemini-4-neon"])]);
    const preflightTrust = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });

    const trustedHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      projectTrusted: true,
      subagentToolPath: fx.subagentToolPath,
    });
    createApertureAvailabilityExtension(trustedHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: qTrust.fetch,
      preflightAdapter: preflightTrust.adapter,
      onDiagnostic: () => {},
    });
    await trustedHost.emit("session_start");
    const trustedBlk = await trustedHost.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "x" } });
    assert.equal(trustedBlk?.block, true);
    assert.match(trustedBlk.reason, /machine placement 'remote-mac'/i);
    assert.equal(qTrust.calls.length, 0);

    const untrustedHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      projectTrusted: false,
      subagentToolPath: fx.subagentToolPath,
    });
    createApertureAvailabilityExtension(untrustedHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: qTrust.fetch,
      preflightAdapter: preflightTrust.adapter,
      onDiagnostic: () => {},
    });
    await untrustedHost.emit("session_start");
    const untrustedInput = { agent: "worker", task: "x" };
    assert.equal(await untrustedHost.emit("tool_call", { toolName: "subagent", input: untrustedInput }), undefined);
    assert.equal(untrustedInput.model, `${APERTURE_PROVIDER}/google/gemini-4-neon`);
    assert.equal(qTrust.calls.length, 1);

    // 2. External runner (contract.model undefined) -> BLOCKED before GET
    const qExt = createQueueFetch([]);
    const extHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      projectTrusted: false,
      subagentToolPath: fx.subagentToolPath,
    });
    const extPreflight = createFakePreflightResolver({
      ownerRoot: fx.ownerRoot,
      overrides: { roles: { worker: { model: undefined } } },
    });
    createApertureAvailabilityExtension(extHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: qExt.fetch,
      preflightAdapter: extPreflight.adapter,
      onDiagnostic: () => {},
    });
    await extHost.emit("session_start");
    const extBlk = await extHost.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "x" } });
    assert.equal(extBlk?.block, true);
    assert.match(extBlk.reason, /external runner/i);
    assert.equal(qExt.calls.length, 0);

    // 3. Unverified subagent tool owner (path outside ownerRoot) -> BLOCKED before GET
    const roguePath = path.join(fx.root, "rogue-subagent.js");
    fs.writeFileSync(roguePath, "// rogue");
    const rogueHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      projectTrusted: false,
      subagentToolPath: roguePath,
    });
    createApertureAvailabilityExtension(rogueHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: qExt.fetch,
      preflightAdapter: preflightTrust.adapter,
      onDiagnostic: () => {},
    });
    await rogueHost.emit("session_start");
    const rogueBlk = await rogueHost.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "x" } });
    assert.equal(rogueBlk?.block, true);
    assert.match(rogueBlk.reason, /does not belong to the verified 'pi-subagents'/i);
    assert.equal(qExt.calls.length, 0);

    // 4. Thinking ceiling denial on fallback -> BLOCKED and input.model untouched
    const qCeil = createQueueFetch([makeCatalogResponse(["anthropic/claude-sonnet-5.6"])]);
    const ceilHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      projectTrusted: false,
      subagentToolPath: fx.subagentToolPath,
    });
    const ceilPreflight = createFakePreflightResolver({
      ownerRoot: fx.ownerRoot,
      overrides: {
        roles: {
          worker: {
            rejectModel: `${APERTURE_PROVIDER}/anthropic/claude-sonnet-5.6`,
            rejectCode: "thinking_ceiling",
          },
        },
      },
    });
    createApertureAvailabilityExtension(ceilHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      fetch: qCeil.fetch,
      preflightAdapter: ceilPreflight.adapter,
      onDiagnostic: () => {},
    });
    await ceilHost.emit("session_start");
    const ceilInput = { agent: "worker", task: "ceil" };
    const ceilBlk = await ceilHost.emit("tool_call", { toolName: "subagent", input: ceilInput });
    assert.equal(ceilBlk?.block, true);
    assert.match(ceilBlk.reason, /thinking_ceiling/i);
    assert.equal(ceilInput.model, undefined);

    // 5. Prepare tool negative errors: disabled role, unapproved role, placed role, discovery failure
    const prepTool = trustedHost.tools.get(PREPARE_TOOL_NAME);
    assert.ok(prepTool);
    const badRole = await prepTool.execute("t1", { role: "reviewer" }, undefined, undefined, trustedHost.ctx);
    assert.equal(badRole.isError, true);
    assert.equal(badRole.details.code, "role_not_routable");

    const disabledRole = await prepTool.execute("t2", { role: "researcher" }, undefined, undefined, trustedHost.ctx);
    assert.equal(disabledRole.isError, true);
    assert.equal(disabledRole.details.code, "role_not_enabled");

    const placedPrep = await prepTool.execute("t3", { role: "worker", cwd: fx.workDir }, undefined, undefined, trustedHost.ctx);
    assert.equal(placedPrep.isError, true);
    assert.equal(placedPrep.details.code, "placement_unsupported");
  } finally {
    fx.cleanup();
  }
});

test("[offline fixture] B1 hardening: session_start flag-only, unexpected tool_call error block, independent collision scan, launcher/runner/provider-override placement, main-only subagent_launch guard", async () => {
  // 1. session_start uses preferGetFlagOnly: true (does NOT reparse shared process.argv when pi.getFlag returns undefined)
  const fx = makeTempAgentFixture();
  try {
    const argvOnlyHost = createFakePiHost({ flags: {}, cwd: fx.workDir, subagentToolPath: fx.subagentToolPath });
    const argvOnlyRt = createApertureAvailabilityExtension(argvOnlyHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi", `--${FLAG_ROLES}`, "main,worker"],
      env: {},
    });
    assert.equal(argvOnlyRt.getPolicy().enabled, true, "Load-time argv parse enables before session flags exist");
    await argvOnlyHost.emit("session_start");
    assert.equal(argvOnlyRt.getPolicy().enabled, false, "session_start must trust pi.getFlag() rather than reparsing shared argv");
    assert.equal(argvOnlyRt.isVirtualRegistered(), false);

    // 2. Unexpected error thrown inside an enabled tool_call handler returns an explicit block (never silently continues)
    const errHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "worker" },
      cwd: fx.workDir,
      subagentToolPath: fx.subagentToolPath,
    });
    errHost.ctx.modelRegistry.getAll = () => {
      throw new Error("simulated unexpected host registry crash");
    };
    const errPreflight = createFakePreflightResolver({ ownerRoot: fx.ownerRoot });
    const errDiagnostics = [];
    createApertureAvailabilityExtension(errHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      preflightAdapter: errPreflight.adapter,
      onDiagnostic: (d) => errDiagnostics.push(d),
    });
    await errHost.emit("session_start");
    const errRes = await errHost.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "boom" } });
    assert.equal(errRes?.block, true);
    assert.match(errRes.reason, /internal error blocked subagent/i);
    assert.ok(errDiagnostics.some((d) => d.level === "error" && /simulated unexpected host registry crash/.test(d.message)));

    // 3. Independent physical-ID collision scan blocks virtual registration even when auth.json has an override
    const collidingModels = [
      ...BASE_APERTURE_MODELS,
      {
        provider: APERTURE_PROVIDER,
        id: VIRTUAL_MAIN_MODEL_ID,
        api: "anthropic-messages",
        baseUrl: "http://ai",
        reasoning: true,
        input: ["text", "image"],
      },
    ];
    const fxAuthCol = makeTempAgentFixture({
      modelsJson: makeModelsJson(collidingModels),
      authJson: { [APERTURE_PROVIDER]: { apiKey: "secret-should-not-mask-collision" } },
    });
    try {
      const colHost = createFakePiHost({
        flags: { [FLAG_ROLES]: "main" },
        models: BASE_APERTURE_MODELS,
        cwd: fxAuthCol.workDir,
      });
      const colRt = createApertureAvailabilityExtension(colHost.pi, {
        agentDir: fxAuthCol.agentDir,
        argv: ["node", "pi"],
        env: {},
        onDiagnostic: () => {},
      });
      await colHost.emit("session_start");
      assert.equal(colRt.isVirtualRegistered(), false, "Collision scan must run independently of auth.json errors");
      assert.equal(colHost.virtualModels.size, 0);
    } finally {
      fxAuthCol.cleanup();
    }

    // 4. Frontmatter launcher & runner refusal
    const fxFm = makeTempAgentFixture();
    try {
      fs.writeFileSync(
        path.join(fxFm.ownerRoot, "agents", "worker.md"),
        "---\nname: worker\ndescription: Builtin worker\nlauncher: sandbox-net\nthinking: high\n---\nPrompt\n",
      );
      fs.writeFileSync(
        path.join(fxFm.ownerRoot, "agents", "researcher.md"),
        "---\nname: researcher\ndescription: Builtin researcher\nrunner:\n  type: external-cli\n  command: /bin/true\n---\nPrompt\n",
      );
      const fmQ = createQueueFetch([]);
      const fmHost = createFakePiHost({
        flags: { [FLAG_ROLES]: "worker,researcher" },
        cwd: fxFm.workDir,
        subagentToolPath: fxFm.subagentToolPath,
      });
      const fmPreflight = createFakePreflightResolver({ ownerRoot: fxFm.ownerRoot });
      createApertureAvailabilityExtension(fmHost.pi, {
        agentDir: fxFm.agentDir,
        argv: ["node", "pi"],
        env: {},
        fetch: fmQ.fetch,
        preflightAdapter: fmPreflight.adapter,
        onDiagnostic: () => {},
      });
      await fmHost.emit("session_start");
      const fmLauncherBlk = await fmHost.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: "t" } });
      assert.equal(fmLauncherBlk?.block, true);
      assert.match(fmLauncherBlk.reason, /launcher/i);
      const fmRunnerBlk = await fmHost.emit("tool_call", { toolName: "subagent", input: { agent: "researcher", task: "t" } });
      assert.equal(fmRunnerBlk?.block, true);
      assert.match(fmRunnerBlk.reason, /runner/i);
      assert.equal(fmQ.calls.length, 0);
    } finally {
      fxFm.cleanup();
    }

    // 5. Settings runner, settings launcher, and agentOverridesByProvider placement refusals
    for (const [label, settingsJson, pattern] of [
      [
        "settings launcher",
        { subagents: { agentOverrides: { worker: { launcher: "docker" } } } },
        /launcher/i,
      ],
      [
        "settings runner",
        { subagents: { agentOverrides: { worker: { runner: { type: "external-cli" } } } } },
        /runner/i,
      ],
      [
        "agentOverridesByProvider machine",
        { subagents: { agentOverridesByProvider: { [APERTURE_PROVIDER]: { worker: { machine: "gpu-box" } } } } },
        /machine placement 'gpu-box'/i,
      ],
    ]) {
      const fxSet = makeTempAgentFixture({ settingsJson });
      try {
        const qSet = createQueueFetch([]);
        const hSet = createFakePiHost({
          flags: { [FLAG_ROLES]: "worker" },
          cwd: fxSet.workDir,
          subagentToolPath: fxSet.subagentToolPath,
        });
        const pSet = createFakePreflightResolver({ ownerRoot: fxSet.ownerRoot });
        createApertureAvailabilityExtension(hSet.pi, {
          agentDir: fxSet.agentDir,
          argv: ["node", "pi"],
          env: {},
          fetch: qSet.fetch,
          preflightAdapter: pSet.adapter,
          onDiagnostic: () => {},
        });
        await hSet.emit("session_start");
        const blk = await hSet.emit("tool_call", { toolName: "subagent", input: { agent: "worker", task: label } });
        assert.equal(blk?.block, true, `Expected block for ${label}`);
        assert.match(blk.reason, pattern);
        assert.equal(qSet.calls.length, 0);
      } finally {
        fxSet.cleanup();
      }
    }

    // 6. main-only virtual guard on subagent_launch with explicit virtual model or 'inherit'
    const mainOnlyHost = createFakePiHost({
      flags: { [FLAG_ROLES]: "main" },
      cwd: fx.workDir,
      activeModel: { provider: APERTURE_PROVIDER, id: VIRTUAL_MAIN_MODEL_ID, api: "pi-virtual" },
      subagentToolPath: fx.subagentToolPath,
    });
    createApertureAvailabilityExtension(mainOnlyHost.pi, {
      agentDir: fx.agentDir,
      argv: ["node", "pi"],
      env: {},
      onDiagnostic: () => {},
    });
    await mainOnlyHost.emit("session_start");
    const launchExplicitVirtual = await mainOnlyHost.emit("tool_call", {
      toolName: "subagent_launch",
      input: { key: "w1", agent: "worker", cwd: fx.workDir, model: VIRTUAL_MAIN_QUALIFIED_ID },
    });
    assert.equal(launchExplicitVirtual?.block, true);
    assert.match(launchExplicitVirtual.reason, /root virtual model/i);

    const launchInheritVirtual = await mainOnlyHost.emit("tool_call", {
      toolName: "subagent_launch",
      input: { key: "w2", agent: "worker", cwd: fx.workDir, model: "inherit" },
    });
    assert.equal(launchInheritVirtual?.block, true);
    assert.match(launchInheritVirtual.reason, /root virtual model/i);

    const launchExplicitPhysical = await mainOnlyHost.emit("tool_call", {
      toolName: "subagent_launch",
      input: { key: "w3", agent: "worker", cwd: fx.workDir, model: `${APERTURE_PROVIDER}/google/gemini-4-neon` },
    });
    assert.equal(launchExplicitPhysical, undefined);
  } finally {
    fx.cleanup();
  }
});

// ============================================================================
// PART 2: NATIVE PI 1.10.0 HOST LOADER SMOKE TESTS (REAL PI BINARY + REAL pi-subagents 0.91.x)
// ============================================================================

const nativePiProbe = (() => {
  const probe = spawnSync(PI_BIN, ["--version"], { encoding: "utf8", timeout: 5000 });
  const piOk = probe.status === 0;
  const ownerOk = fs.existsSync(path.join(INSTALLED_PI_SUBAGENTS, "package.json"));
  return { piOk, ownerOk, ready: piOk && ownerOk };
})();

test(
  "[native Pi host smoke] symlinked companion package loads real pi-subagents/preflight, verifies live registry transport preconditions, preserves physical default, and enforces collision guard",
  { skip: !REQUIRE_NATIVE_PI_SMOKE && !nativePiProbe.ready },
  () => {
    assert.equal(
      nativePiProbe.piOk,
      true,
      `Native Pi binary '${PI_BIN}' is unavailable (APERTURE_REQUIRE_NATIVE_PI_SMOKE=1)`,
    );
    assert.equal(
      nativePiProbe.ownerOk,
      true,
      `Installed pi-subagents package missing at '${INSTALLED_PI_SUBAGENTS}' (APERTURE_REQUIRE_NATIVE_PI_SMOKE=1)`,
    );

    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "pi-aperture-native-smoke-"));
    try {
      // Build isolated companion package mirror in /tmp (linking node_modules/pi-subagents ONLY outside repo)
      const tmpAiTools = path.join(tmp, "repo", "ai-tools");
      const tmpPkg = path.join(tmpAiTools, "aperture-availability");
      fs.mkdirSync(path.join(tmpPkg, "node_modules"), { recursive: true });
      fs.cpSync(path.join(REPO_ROOT, "ai-tools", "lib"), path.join(tmpAiTools, "lib"), { recursive: true });
      fs.cpSync(path.join(REPO_ROOT, "ai-tools", "aperture-availability"), tmpPkg, { recursive: true });
      fs.symlinkSync(INSTALLED_PI_SUBAGENTS, path.join(tmpPkg, "node_modules", "pi-subagents"), "dir");

      // Symlink the companion package directory to prove symlinked package resolution works end-to-end
      const symlinkedPkg = path.join(tmp, "installed-aperture-availability");
      fs.symlinkSync(tmpPkg, symlinkedPkg, "dir");
      const entry = path.join(symlinkedPkg, "src", "index.mjs");

      const agentDir = path.join(tmp, "agent");
      fs.mkdirSync(agentDir, { recursive: true });
      fs.writeFileSync(path.join(agentDir, "models.json"), JSON.stringify(makeModelsJson(), null, 2));
      fs.writeFileSync(
        path.join(agentDir, "settings.json"),
        JSON.stringify(
          {
            defaultProvider: APERTURE_PROVIDER,
            defaultModel: "openai/gpt-6.2-sol",
            subagents: {
              agentOverrides: {
                worker: { model: `${APERTURE_PROVIDER}/google/gemini-4-neon` },
                researcher: { model: `${APERTURE_PROVIDER}/google/gemini-4-neon` },
              },
            },
          },
          null,
          2,
        ),
      );

      // Strip inherited PI_SUBAGENT_* and ANTHROPIC_* env vars so isolated pi acts as a clean root session
      const cleanEnv = { ...process.env };
      for (const k of Object.keys(cleanEnv)) {
        if (k.startsWith("PI_SUBAGENT") || k.startsWith("ANTHROPIC_") || k.startsWith("CLAUDE_CODE_USE_")) {
          delete cleanEnv[k];
        }
      }

      // 1. Disabled by default: virtual model NOT listed
      const disabledList = spawnSync(PI_BIN, ["--no-extensions", "--agent-dir", agentDir, "-e", entry, "--list-models", VIRTUAL_MAIN_MODEL_ID], {
        encoding: "utf8",
        env: cleanEnv,
        timeout: 15_000,
      });
      assert.equal(disabledList.status, 0);
      assert.match(disabledList.stdout, /No models matching/i);

      // 2. Opt-in via --aperture-availability-roles main: virtual model listed before generation
      const enabledList = spawnSync(
        PI_BIN,
        ["--no-extensions", "--agent-dir", agentDir, "-e", entry, `--${FLAG_ROLES}`, "main", "--list-models", VIRTUAL_MAIN_MODEL_ID],
        { encoding: "utf8", env: cleanEnv, timeout: 15_000 },
      );
      assert.equal(enabledList.status, 0);
      assert.match(enabledList.stdout, new RegExp(`${APERTURE_PROVIDER}\\s+${VIRTUAL_MAIN_MODEL_ID}`));

      // 2b. Native RPC get_state with --aperture-availability-roles main and NO --model proves physical default unchanged
      const noModelRpc = spawnSync(
        PI_BIN,
        [
          "--no-extensions",
          "--no-session",
          "--agent-dir",
          agentDir,
          "-e",
          entry,
          `--${FLAG_ROLES}`,
          "main",
          "--mode",
          "rpc",
        ],
        {
          input: `{"type":"get_state"}\n`,
          encoding: "utf8",
          env: cleanEnv,
          timeout: 15_000,
        },
      );
      assert.equal(noModelRpc.status, 0, noModelRpc.stderr);
      const noModelState = noModelRpc.stdout
        .trim()
        .split("\n")
        .filter(Boolean)
        .map((l) => JSON.parse(l))
        .find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(noModelState?.success, true);
      assert.equal(noModelState.data.model.provider, APERTURE_PROVIDER);
      assert.equal(noModelState.data.model.id, "openai/gpt-6.2-sol");
      assert.equal(noModelState.data.model.api, "anthropic-messages", "Physical default must stay non-virtual when --model is omitted");

      // 3. Opt-in via validated --aperture-availability-config JSON file
      const policyPath = path.join(tmp, "policy.json");
      fs.writeFileSync(policyPath, JSON.stringify({ version: 1, enabledRoles: ["main", "worker", "researcher"] }));

      const probeExt = path.join(tmp, "native-probe.mjs");
      fs.writeFileSync(
        probeExt,
        `
        import { getDeclaredPreflightAdapter } from ${JSON.stringify(path.join(symlinkedPkg, "src", "pi-subagents-preflight.mjs"))};
        import { verifyActiveSubagentToolOwnership, verifyBuiltinAgentFile } from ${JSON.stringify(path.join(symlinkedPkg, "src", "preflight-adapter.mjs"))};
        import { validateApertureTransportPreconditions } from ${JSON.stringify(path.join(symlinkedPkg, "src", "policy.mjs"))};
        export default function(pi) {
          pi.on("session_start", async (_ev, ctx) => {
            const adapter = getDeclaredPreflightAdapter();
            const ownership = adapter.ok ? verifyActiveSubagentToolOwnership(pi, adapter.ownerRoot) : null;
            const preflightRes = adapter.ok
              ? await adapter.resolveSubagentLaunchContract({
                  agent: "worker",
                  cwd: ctx.cwd,
                  projectTrusted: ctx.isProjectTrusted(),
                  availableModels: ctx.modelRegistry.getAvailable().map((m) => ({
                    provider: m.provider,
                    id: m.id,
                    fullId: m.provider + "/" + m.id,
                    reasoning: m.reasoning,
                  })),
                  knownProviders: () => ctx.modelRegistry.getAll().map((m) => m.provider),
                  parentModel: ctx.model ? { provider: ctx.model.provider, id: ctx.model.id } : undefined,
                })
              : null;
            const builtinCheck = adapter.ok && preflightRes?.ok
              ? verifyBuiltinAgentFile(preflightRes.contract, adapter.ownerRoot)
              : null;
            const solTransport = validateApertureTransportPreconditions({
              modelRegistry: ctx.modelRegistry,
              agentDir: ${JSON.stringify(agentDir)},
              env: process.env,
              targetModelId: "openai/gpt-6.2-sol",
            });
            const neonTransport = validateApertureTransportPreconditions({
              modelRegistry: ctx.modelRegistry,
              agentDir: ${JSON.stringify(agentDir)},
              env: process.env,
              targetModelId: "google/gemini-4-neon",
            });
            const sonnet56Transport = validateApertureTransportPreconditions({
              modelRegistry: ctx.modelRegistry,
              agentDir: ${JSON.stringify(agentDir)},
              env: process.env,
              targetModelId: "anthropic/claude-sonnet-5.6",
            });
            const sonnet55Transport = validateApertureTransportPreconditions({
              modelRegistry: ctx.modelRegistry,
              agentDir: ${JSON.stringify(agentDir)},
              env: process.env,
              targetModelId: "anthropic/claude-sonnet-5.5",
            });
            const tools = pi.getAllTools().map((t) => t.name);
            const commands = pi.getCommands().map((c) => c.name);
            console.error("NATIVE_PROBE:" + JSON.stringify({
              adapterOk: adapter.ok,
              ownerVersion: adapter.ownerVersion ?? null,
              ownershipOk: ownership?.ok ?? false,
              preflightOk: preflightRes?.ok ?? false,
              preflightAgentName: preflightRes?.ok ? preflightRes.contract.agent.name : null,
              preflightAgentSource: preflightRes?.ok ? preflightRes.contract.agent.source : null,
              preflightModel: preflightRes?.ok ? preflightRes.contract.model : null,
              builtinCheckOk: builtinCheck?.ok ?? false,
              solTransportOk: solTransport.ok,
              solTransportReason: solTransport.reason ?? null,
              neonTransportOk: neonTransport.ok,
              neonTransportReason: neonTransport.reason ?? null,
              sonnet56TransportOk: sonnet56Transport.ok,
              sonnet56TransportReason: sonnet56Transport.reason ?? null,
              sonnet55TransportOk: sonnet55Transport.ok,
              sonnet55TransportReason: sonnet55Transport.reason ?? null,
              hasPrepareTool: tools.includes(${JSON.stringify(PREPARE_TOOL_NAME)}),
              hasSubagentTool: tools.includes("subagent"),
              hasSubagentLaunch: tools.includes("subagent_launch"),
              hasCommand: commands.includes(${JSON.stringify(COMMAND_NAME)}),
              activeModel: ctx.model ? ctx.model.provider + "/" + ctx.model.id : null,
              activeModelApi: ctx.model?.api ?? null,
            }));
          });
        }
        `,
      );

      // Run native Pi in RPC mode: verify get_state, get_commands, and slash command /aperture-availability (zero generation!)
      const rpc = spawnSync(
        PI_BIN,
        [
          "--no-extensions",
          "--no-session",
          "--agent-dir",
          agentDir,
          "-e",
          path.join(INSTALLED_PI_SUBAGENTS, "bundle", "index.js"),
          "-e",
          entry,
          "-e",
          probeExt,
          `--${FLAG_CONFIG}`,
          policyPath,
          "--model",
          VIRTUAL_MAIN_QUALIFIED_ID,
          "--mode",
          "rpc",
        ],
        {
          input: `{"type":"get_state"}\n{"type":"get_commands"}\n{"type":"prompt","message":"/${COMMAND_NAME}"}\n`,
          encoding: "utf8",
          env: cleanEnv,
          timeout: 20_000,
        },
      );
      assert.equal(rpc.status, 0, rpc.stderr);

      const probeLine = rpc.stderr
        .split("\n")
        .find((line) => line.startsWith("NATIVE_PROBE:"));
      assert.ok(probeLine, `Expected NATIVE_PROBE output, got stderr:\n${rpc.stderr}`);
      const probeData = JSON.parse(probeLine.slice("NATIVE_PROBE:".length));
      assert.equal(probeData.adapterOk, true);
      assert.match(probeData.ownerVersion, /^0\.91\.\d+$/);
      assert.equal(probeData.ownershipOk, true);
      assert.equal(probeData.preflightOk, true);
      assert.equal(probeData.preflightAgentName, "worker");
      assert.equal(probeData.preflightAgentSource, "builtin");
      assert.equal(probeData.preflightModel, `${APERTURE_PROVIDER}/google/gemini-4-neon:high`);
      assert.equal(probeData.builtinCheckOk, true, "verifyBuiltinAgentFile must pass against real pi-subagents contract");
      assert.equal(probeData.solTransportOk, true, `Sol transport preconditions failed: ${probeData.solTransportReason}`);
      assert.equal(probeData.neonTransportOk, true, `Neon transport preconditions failed: ${probeData.neonTransportReason}`);
      assert.equal(probeData.sonnet56TransportOk, true, `Sonnet 5.6 transport preconditions failed: ${probeData.sonnet56TransportReason}`);
      assert.equal(probeData.sonnet55TransportOk, true, `Sonnet 5.5 transport preconditions failed: ${probeData.sonnet55TransportReason}`);
      assert.equal(probeData.hasPrepareTool, true);
      assert.equal(probeData.hasSubagentTool, true);
      assert.equal(probeData.hasSubagentLaunch, true);
      assert.equal(probeData.hasCommand, true);
      assert.equal(probeData.activeModel, VIRTUAL_MAIN_QUALIFIED_ID);
      assert.equal(probeData.activeModelApi, "pi-virtual");

      const rpcEvents = rpc.stdout
        .trim()
        .split("\n")
        .filter(Boolean)
        .map((line) => JSON.parse(line));
      const stateResp = rpcEvents.find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(stateResp?.success, true);
      assert.equal(stateResp.data.model.id, VIRTUAL_MAIN_MODEL_ID);
      assert.equal(stateResp.data.model.api, "pi-virtual");

      const cmdResp = rpcEvents.find((e) => e.type === "response" && e.command === "get_commands");
      assert.equal(cmdResp?.success, true);
      assert.ok(cmdResp.data.commands.some((c) => c.name === COMMAND_NAME));

      const notifyEvt = rpcEvents.find((e) => e.type === "extension_ui_request" && e.method === "notify");
      assert.ok(notifyEvt, "Expected /aperture-availability slash command to emit notify event");
      assert.match(notifyEvt.message, /enabledRoles: main, worker, researcher/);
      assert.match(notifyEvt.message, /virtualMainModel: aperture-anthropic\/aperture-availability\/main \(registered\)/);
      assert.match(notifyEvt.message, /zero requests performed/);

      // 4. Physical-ID collision guard in native Pi: physical model with same ID prevents virtual registration
      const colAgentDir = path.join(tmp, "agent-collision");
      fs.mkdirSync(colAgentDir, { recursive: true });
      const colModels = [
        ...BASE_APERTURE_MODELS,
        {
          provider: APERTURE_PROVIDER,
          id: VIRTUAL_MAIN_MODEL_ID,
          api: "anthropic-messages",
          baseUrl: "http://ai",
          reasoning: true,
          input: ["text", "image"],
          contextWindow: 100_000,
          maxTokens: 16_000,
        },
      ];
      fs.writeFileSync(path.join(colAgentDir, "models.json"), JSON.stringify(makeModelsJson(colModels), null, 2));
      const colRpc = spawnSync(
        PI_BIN,
        [
          "--no-extensions",
          "--no-session",
          "--agent-dir",
          colAgentDir,
          "-e",
          entry,
          `--${FLAG_ROLES}`,
          "main",
          "--model",
          VIRTUAL_MAIN_QUALIFIED_ID,
          "--mode",
          "rpc",
        ],
        {
          input: `{"type":"get_state"}\n`,
          encoding: "utf8",
          env: cleanEnv,
          timeout: 15_000,
        },
      );
      assert.equal(colRpc.status, 0);
      const colState = colRpc.stdout
        .trim()
        .split("\n")
        .filter(Boolean)
        .map((l) => JSON.parse(l))
        .find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(colState?.success, true);
      assert.equal(colState.data.model.api, "anthropic-messages", "Physical model must NOT be shadowed by virtual model on collision");
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  },
);
