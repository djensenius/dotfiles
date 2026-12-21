import assert from "node:assert/strict";
import { getEventListeners } from "node:events";
import { test } from "node:test";
import * as apertureAvailability from "../lib/aperture-availability.mjs";
import {
  APERTURE_BASE_URL,
  APERTURE_MODELS_PATH,
  APERTURE_MODELS_URL,
  APERTURE_PROVIDER,
  APPROVED_ROLE_CHAINS,
  APPROVED_ROLES,
  METADATA_LIMITS,
  fetchApertureModels,
  getApprovedChain,
  isApprovedRole,
  isValidModelId,
  resolveRoleModel,
  selectRoleModel,
  validateApertureBaseUrl,
  validateModelsPayload,
} from "../lib/aperture-availability.mjs";

const encoder = new TextEncoder();

function configuredEntries(ids, provider = APERTURE_PROVIDER) {
  return Object.freeze(ids.map((id) => Object.freeze({ provider, id })));
}

const FULL_CONFIGURED_REGISTRY = configuredEntries([
  "openai/gpt-6.2-sol",
  "openai/gpt-6.1-sol",
  "openai/gpt-6-luna",
  "google/gemini-4-neon",
  "google/gemini-4-argon",
  "anthropic/claude-sonnet-5.6",
  "anthropic/claude-sonnet-5.5",
  "anthropic/claude-opus-5.5",
  "openai/gpt-6.2-astra",
]);

function activeTimeoutCount() {
  return process.getActiveResourcesInfo().filter((name) => name === "Timeout").length;
}

function makeTrackedStream(chunks, { onPull } = {}) {
  let index = 0;
  let pulledChunks = 0;
  let cancelled = false;
  let cancelReason;
  const stream = new ReadableStream(
    {
      async pull(controller) {
        if (onPull) {
          await onPull(index, controller);
          if (cancelled) {
            return;
          }
        }
        if (index >= chunks.length) {
          controller.close();
          return;
        }
        const chunk = chunks[index];
        index += 1;
        pulledChunks += 1;
        controller.enqueue(typeof chunk === "string" ? encoder.encode(chunk) : chunk);
      },
      cancel(reason) {
        cancelled = true;
        cancelReason = reason;
      },
    },
    { highWaterMark: 0 },
  );
  return {
    stream,
    get pulledChunks() {
      return pulledChunks;
    },
    get cancelled() {
      return cancelled;
    },
    get cancelReason() {
      return cancelReason;
    },
  };
}

function makeRawResponse(text, { status = 200, headers = {}, chunks } = {}) {
  const tracked = makeTrackedStream(chunks ?? [text]);
  const response = new Response(tracked.stream, {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
  return { response, tracked };
}

function makeJsonResponse(payload, options = {}) {
  return makeRawResponse(JSON.stringify(payload), options);
}

test("deep-frozen approved role chains, policy constants, and stateless exports", () => {
  assert.equal(APERTURE_PROVIDER, "aperture-anthropic");
  assert.equal(APERTURE_BASE_URL, "http://ai");
  assert.equal(APERTURE_MODELS_PATH, "/v1/models");
  assert.equal(APERTURE_MODELS_URL, "http://ai/v1/models");
  assert.equal(Object.hasOwn(apertureAvailability, "createApertureAvailabilityClient"), false);
  assert.equal(typeof resolveRoleModel, "function");
  assert.deepEqual(METADATA_LIMITS, {
    deadlineMs: 2500,
    maxBodyBytes: 512 * 1024,
    maxRecords: 4096,
    maxModelIdLength: 256,
  });
  assert.deepEqual(APPROVED_ROLES, ["main", "worker", "researcher"]);
  assert.deepEqual(APPROVED_ROLE_CHAINS, {
    main: ["openai/gpt-6.2-sol", "openai/gpt-6.1-sol"],
    worker: ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
    researcher: ["google/gemini-4-neon", "google/gemini-4-argon"],
  });

  assert.equal(Object.isFrozen(APPROVED_ROLE_CHAINS), true);
  assert.equal(Object.isFrozen(APPROVED_ROLES), true);
  assert.equal(Object.isFrozen(METADATA_LIMITS), true);
  for (const role of APPROVED_ROLES) {
    assert.equal(Object.isFrozen(APPROVED_ROLE_CHAINS[role]), true);
    assert.equal(isApprovedRole(role), true);
    assert.equal(getApprovedChain(role), APPROVED_ROLE_CHAINS[role]);
  }

  assert.throws(() => {
    APPROVED_ROLE_CHAINS.worker = ["other"];
  }, TypeError);
  assert.throws(() => {
    APPROVED_ROLE_CHAINS.worker.push("extra");
  }, TypeError);

  for (const role of [
    "reviewer",
    "oracle",
    "scout",
    "council-claude",
    "council-gemini",
    "council-gpt",
    "unknown",
    "",
    "toString",
    "constructor",
    "__proto__",
    null,
    undefined,
    42,
  ]) {
    assert.equal(isApprovedRole(role), false);
    assert.equal(getApprovedChain(role), null);
  }
});

test("pure selection preserves exact approved order across main, worker, and researcher", () => {
  const cases = [
    { role: "main", preferred: "openai/gpt-6.2-sol", fallback: "openai/gpt-6.1-sol" },
    { role: "worker", preferred: "google/gemini-4-neon", fallback: "anthropic/claude-sonnet-5.6" },
    { role: "researcher", preferred: "google/gemini-4-neon", fallback: "google/gemini-4-argon" },
  ];

  for (const { role, preferred, fallback } of cases) {
    // Catalog lists fallback before preferred; selection must preserve approved chain order.
    const preferredHit = selectRoleModel({
      role,
      configuredModels: FULL_CONFIGURED_REGISTRY,
      discoveredModels: [fallback, preferred],
    });
    assert.equal(preferredHit.ok, true);
    assert.equal(preferredHit.reason, "preferred_available");
    assert.equal(preferredHit.role, role);
    assert.equal(preferredHit.provider, APERTURE_PROVIDER);
    assert.equal(preferredHit.selectedModel, preferred);
    assert.equal(preferredHit.qualifiedModel, `${APERTURE_PROVIDER}/${preferred}`);
    assert.equal(preferredHit.preferredModel, preferred);
    assert.equal(preferredHit.fallbackUsed, false);
    assert.deepEqual(preferredHit.approvedChain, [preferred, fallback]);

    // Valid fresh catalog omits preferred and advertises exact approved fallback.
    const fallbackHit = selectRoleModel({
      role,
      configuredModels: FULL_CONFIGURED_REGISTRY,
      discoveredModels: [fallback],
    });
    assert.equal(fallbackHit.ok, true);
    assert.equal(fallbackHit.reason, "fallback_available");
    assert.equal(fallbackHit.selectedModel, fallback);
    assert.equal(fallbackHit.qualifiedModel, `${APERTURE_PROVIDER}/${fallback}`);
    assert.equal(fallbackHit.preferredModel, preferred);
    assert.equal(fallbackHit.fallbackUsed, true);
  }

  // Accepts Pi-style { provider, id } objects (with extra fields) and intersects strictly within aperture-anthropic.
  const mixedRegistry = [
    { provider: "github-copilot", id: "openai/gpt-6.2-sol", name: "Copilot Sol" },
    { provider: APERTURE_PROVIDER, id: "google/gemini-4-neon", reasoning: true },
    { provider: APERTURE_PROVIDER, id: "anthropic/claude-sonnet-5.6", api: "anthropic-messages" },
    { provider: APERTURE_PROVIDER, id: "anthropic/claude-sonnet-5.5", api: "anthropic-messages" },
  ];
  const objectHit = selectRoleModel({
    role: "worker",
    configuredModels: mixedRegistry,
    discoveredModels: ["anthropic/claude-sonnet-5.5", "anthropic/claude-sonnet-5.6"],
  });
  assert.equal(objectHit.ok, true);
  assert.equal(objectHit.selectedModel, "anthropic/claude-sonnet-5.6");
  assert.equal(objectHit.fallbackUsed, true);
});

test("pure selection rejects unroutable roles, unsupported providers, empty catalogs, and non-exact candidates", () => {
  const fullDiscovered = FULL_CONFIGURED_REGISTRY.map((entry) => entry.id);

  for (const role of [
    "reviewer",
    "oracle",
    "scout",
    "council-claude",
    "council-gemini",
    "council-gpt",
    "custom",
    "",
    "__proto__",
    "toString",
    null,
  ]) {
    const res = selectRoleModel({
      role,
      configuredModels: FULL_CONFIGURED_REGISTRY,
      discoveredModels: fullDiscovered,
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "role_not_routable");
    assert.equal(res.role, null);
    assert.equal(res.selectedModel, null);
    assert.equal(res.qualifiedModel, null);
  }

  const badProvider = selectRoleModel({
    role: "worker",
    provider: "github-copilot",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: fullDiscovered,
  });
  assert.equal(badProvider.ok, false);
  assert.equal(badProvider.reason, "unsupported_provider");
  assert.equal(badProvider.selectedModel, null);

  const emptyCatalog = selectRoleModel({
    role: "main",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: [],
  });
  assert.equal(emptyCatalog.ok, false);
  assert.equal(emptyCatalog.reason, "no_approved_model_advertised");
  assert.equal(emptyCatalog.selectedModel, null);

  // Fast variants, prefixed aliases, short names, case variants, retained rollback models, and other-role models never match.
  const nonExact = selectRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: [
      "google/gemini-4-neon-fast",
      "aperture-anthropic/google/gemini-4-neon",
      "gemini-4-neon",
      "GOOGLE/GEMINI-4-NEON",
      "google/gemini-4-argon",
      "anthropic/claude-sonnet-5.5",
      "anthropic/claude-opus-5.5",
      "anthropic/claude-opus-5.6",
      "openai/gpt-6-luna",
    ],
  });
  assert.equal(nonExact.ok, false);
  assert.equal(nonExact.reason, "no_approved_model_advertised");
  assert.equal(nonExact.selectedModel, null);

  // Regression: when the 9-model catalog retains old Sonnet 5.5 and Neon + Sonnet 5.6 are absent,
  // advertising only old Sonnet 5.5 must NOT act as a third automatic worker fallback.
  const legacySonnetOnly = selectRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: ["anthropic/claude-sonnet-5.5"],
  });
  assert.equal(legacySonnetOnly.ok, false);
  assert.equal(legacySonnetOnly.reason, "no_approved_model_advertised");
  assert.equal(legacySonnetOnly.selectedModel, null);
  assert.equal(legacySonnetOnly.fallbackUsed, false);
});

test("pure selection enforces strict registry/catalog shapes and rejects configured drift", () => {
  // Preferred missing from configured registry, even when fallback is configured & advertised.
  for (const discoveredModels of [
    ["anthropic/claude-sonnet-5.6"],
    ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
    [],
  ]) {
    const drifted = selectRoleModel({
      role: "worker",
      configuredModels: configuredEntries(["anthropic/claude-sonnet-5.6"]),
      discoveredModels,
    });
    assert.equal(drifted.ok, false);
    assert.equal(drifted.reason, "configured_registry_drift");
    assert.equal(drifted.selectedModel, null);
    assert.equal(drifted.fallbackUsed, false);
  }

  // Preferred present only under another provider is still drift for aperture-anthropic.
  const otherProviderOnly = selectRoleModel({
    role: "worker",
    configuredModels: [
      { provider: "other-provider", id: "google/gemini-4-neon" },
      { provider: APERTURE_PROVIDER, id: "anthropic/claude-sonnet-5.6" },
    ],
    discoveredModels: ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
  });
  assert.equal(otherProviderOnly.ok, false);
  assert.equal(otherProviderOnly.reason, "configured_registry_drift");

  // Prefixed alias in configuredModels does not satisfy exact physical ID check.
  const aliasConfigured = selectRoleModel({
    role: "worker",
    configuredModels: configuredEntries([
      "aperture-anthropic/google/gemini-4-neon",
      "aperture-anthropic/anthropic/claude-sonnet-5.6",
    ]),
    discoveredModels: ["google/gemini-4-neon"],
  });
  assert.equal(aliasConfigured.ok, false);
  assert.equal(aliasConfigured.reason, "configured_registry_drift");

  // Optional configuredRoleModel mismatch is rejected as drift.
  const roleDrift = selectRoleModel({
    role: "worker",
    configuredRoleModel: "anthropic/claude-sonnet-5.6",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
  });
  assert.equal(roleDrift.ok, false);
  assert.equal(roleDrift.reason, "configured_registry_drift");

  // Preferred configured, omitted from catalog, fallback advertised but NOT configured
  // (even when legacy Sonnet 5.5 is both configured and advertised, it is never a fallback).
  const fallbackNotConfigured = selectRoleModel({
    role: "worker",
    configuredModels: configuredEntries(["google/gemini-4-neon", "anthropic/claude-sonnet-5.5"]),
    discoveredModels: ["anthropic/claude-sonnet-5.6", "anthropic/claude-sonnet-5.5"],
  });
  assert.equal(fallbackNotConfigured.ok, false);
  assert.equal(fallbackNotConfigured.reason, "fallback_not_configured");
  assert.equal(fallbackNotConfigured.selectedModel, null);

  // Preferred configured & advertised even when fallback is absent from configuredModels.
  const preferredOnlyConfigured = selectRoleModel({
    role: "worker",
    configuredModels: configuredEntries(["google/gemini-4-neon"]),
    discoveredModels: ["google/gemini-4-neon"],
  });
  assert.equal(preferredOnlyConfigured.ok, true);
  assert.equal(preferredOnlyConfigured.selectedModel, "google/gemini-4-neon");
  assert.equal(preferredOnlyConfigured.fallbackUsed, false);

  // configuredModels requires an array of { provider, id } objects only (no bare strings or Sets).
  for (const badConfigured of [
    "openai/gpt-6.2-sol",
    ["openai/gpt-6.2-sol", "openai/gpt-6.1-sol"],
    new Set(FULL_CONFIGURED_REGISTRY),
    [{ id: "openai/gpt-6.2-sol" }],
    [{ provider: APERTURE_PROVIDER, id: "" }],
    [Object.create({ provider: APERTURE_PROVIDER, id: "openai/gpt-6.2-sol" })],
  ]) {
    assert.equal(
      selectRoleModel({
        role: "main",
        configuredModels: badConfigured,
        discoveredModels: ["openai/gpt-6.2-sol"],
      }).reason,
      "invalid_configured_registry",
    );
  }

  // discoveredModels requires a plain array of unique valid IDs only (no Sets or fetch-result objects).
  for (const badDiscovered of [
    new Set(["openai/gpt-6.2-sol"]),
    { ok: true, modelIds: ["openai/gpt-6.2-sol"] },
    { ok: false, reason: "timeout", modelIds: null },
    ["openai/gpt-6.2-sol", "openai/gpt-6.2-sol"],
    ["bad\nid"],
  ]) {
    assert.equal(
      selectRoleModel({
        role: "main",
        configuredModels: FULL_CONFIGURED_REGISTRY,
        discoveredModels: badDiscovered,
      }).reason,
      "invalid_discovered_catalog",
    );
  }

  assert.equal(
    selectRoleModel({
      role: "main",
      configuredModels: FULL_CONFIGURED_REGISTRY,
      discoveredModels: ["openai/gpt-6.2-sol"],
      extraOption: true,
    }).reason,
    "unsupported_option",
  );
});

test("metadata client sends GET only to canonical http://ai/v1/models, passes real Request init validation, and cleans up", async () => {
  for (const baseUrl of [undefined, "http://ai", "http://ai/"]) {
    const timersBefore = activeTimeoutCount();
    const callerController = new AbortController();
    const calls = [];
    const bodyText = JSON.stringify({
      object: "list",
      data: [{ id: "openai/gpt-6.2-sol" }, { id: "google/gemini-4-neon" }],
    });
    const tracked = makeTrackedStream([bodyText.slice(0, 20), bodyText.slice(20, 45), bodyText.slice(45)]);
    const response = {
      status: 200,
      url: APERTURE_MODELS_URL,
      redirected: false,
      type: "basic",
      headers: new Headers({ "content-type": "application/json" }),
      body: tracked.stream,
    };

    const result = await fetchApertureModels({
      ...(baseUrl === undefined ? {} : { baseUrl }),
      signal: callerController.signal,
      fetch: async (url, init) => {
        // Real undici Request constructor must accept the exact URL + init passed to fetch.
        const realReq = new Request(url, init);
        assert.equal(realReq.method, "GET");
        assert.equal(realReq.url, "http://ai/v1/models");
        assert.equal(realReq.credentials, "omit");
        assert.equal(realReq.redirect, "error");
        assert.equal(realReq.cache, "no-store");
        assert.equal(realReq.headers.get("accept"), "application/json");
        calls.push({ url, init });
        return response;
      },
    });

    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "http://ai/v1/models");
    assert.equal(calls[0].init.method, "GET");
    assert.deepEqual(calls[0].init.headers, { Accept: "application/json" });
    assert.deepEqual(Object.keys(calls[0].init.headers), ["Accept"]);
    assert.equal(calls[0].init.credentials, "omit");
    assert.equal(calls[0].init.redirect, "error");
    assert.equal(calls[0].init.cache, "no-store");
    assert.equal(calls[0].init.body, undefined);
    assert.ok(calls[0].init.signal instanceof AbortSignal);

    assert.equal(result.ok, true);
    assert.equal(result.reason, "ok");
    assert.equal(result.endpoint, "http://ai/v1/models");
    assert.equal(result.status, 200);
    assert.deepEqual(result.modelIds, ["openai/gpt-6.2-sol", "google/gemini-4-neon"]);
    assert.equal(Object.isFrozen(result.modelIds), true);
    assert.equal(result.observation.ok, true);
    assert.equal(result.observation.reason, "ok");
    assert.equal(result.observation.endpoint, "http://ai/v1/models");
    assert.equal(result.observation.status, 200);
    assert.equal(result.observation.recordCount, 2);
    assert.equal(result.observation.bytesRead, Buffer.byteLength(bodyText, "utf8"));
    assert.equal(typeof result.observation.durationMs, "number");
    assert.equal(result.observation.durationMs >= 0, true);
    assert.equal(Number.isNaN(Date.parse(result.observation.observedAt)), false);

    assert.equal(tracked.pulledChunks, 3);
    assert.equal(tracked.cancelled, false);
    assert.equal(activeTimeoutCount(), timersBefore);
    assert.equal(getEventListeners(callerController.signal, "abort").length, 0);
  }
});

test("successive catalogs for the same role alias reflect each fresh response without caching", async () => {
  const catalogs = [
    ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
    ["anthropic/claude-sonnet-5.6"],
    ["google/gemini-4-neon", "anthropic/claude-sonnet-5.6"],
    ["anthropic/claude-sonnet-5.5"],
    [],
  ];
  let fetchCalls = 0;
  const fakeFetch = async (url, init) => {
    assert.equal(url, "http://ai/v1/models");
    assert.equal(init.method, "GET");
    const ids = catalogs[fetchCalls];
    fetchCalls += 1;
    return makeJsonResponse({ data: ids.map((id) => ({ id })) }).response;
  };

  const first = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(first.ok, true);
  assert.equal(first.selectedModel, "google/gemini-4-neon");
  assert.equal(first.fallbackUsed, false);
  assert.equal(first.observation.recordCount, 2);
  assert.equal(Object.hasOwn(first.observation, "modelIds"), false);

  const second = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(second.ok, true);
  assert.equal(second.selectedModel, "anthropic/claude-sonnet-5.6");
  assert.equal(second.fallbackUsed, true);
  assert.equal(second.observation.recordCount, 1);

  const third = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(third.ok, true);
  assert.equal(third.selectedModel, "google/gemini-4-neon");
  assert.equal(third.fallbackUsed, false);

  const fourth = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(fourth.ok, false);
  assert.equal(fourth.reason, "no_approved_model_advertised");
  assert.equal(fourth.selectedModel, null);
  assert.equal(fourth.fallbackUsed, false);
  assert.equal(fourth.observation.recordCount, 1);

  const fifth = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(fifth.ok, false);
  assert.equal(fifth.reason, "no_approved_model_advertised");
  assert.equal(fifth.selectedModel, null);
  assert.equal(fifth.observation.recordCount, 0);

  assert.equal(fetchCalls, 5);
});

test("successful discovery followed by fetch error cannot reuse prior observation or cache", async () => {
  let fetchCalls = 0;
  const fakeFetch = async () => {
    fetchCalls += 1;
    if (fetchCalls === 1) {
      return makeJsonResponse({ data: [{ id: "openai/gpt-6.2-sol" }] }).response;
    }
    if (fetchCalls === 2) {
      throw new Error("gateway unreachable");
    }
    return makeRawResponse("server failure", { status: 500 }).response;
  };

  const okRes = await resolveRoleModel({
    role: "main",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(okRes.ok, true);
  assert.equal(okRes.selectedModel, "openai/gpt-6.2-sol");
  assert.equal(okRes.observation.ok, true);

  const netErr = await resolveRoleModel({
    role: "main",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(netErr.ok, false);
  assert.equal(netErr.reason, "discovery_unavailable");
  assert.equal(netErr.discoveryReason, "network_error");
  assert.equal(netErr.selectedModel, null);
  assert.equal(netErr.observation.ok, false);
  assert.equal(netErr.observation.reason, "network_error");

  const statusErr = await resolveRoleModel({
    role: "main",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(statusErr.ok, false);
  assert.equal(statusErr.reason, "discovery_unavailable");
  assert.equal(statusErr.discoveryReason, "http_status");
  assert.equal(statusErr.observation.status, 500);
  assert.equal(statusErr.selectedModel, null);
  assert.equal(fetchCalls, 3);

  // Unroutable roles, config drift, and pre-supplied discoveredModels reject before touching fetch.
  const unroutable = await resolveRoleModel({
    role: "reviewer",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: fakeFetch,
  });
  assert.equal(unroutable.ok, false);
  assert.equal(unroutable.reason, "role_not_routable");
  assert.equal(unroutable.observation, null);

  const drift = await resolveRoleModel({
    role: "worker",
    configuredModels: configuredEntries(["anthropic/claude-sonnet-5.6"]),
    fetch: fakeFetch,
  });
  assert.equal(drift.ok, false);
  assert.equal(drift.reason, "configured_registry_drift");
  assert.equal(drift.observation, null);

  const staleAttempt = await resolveRoleModel({
    role: "main",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    discoveredModels: ["openai/gpt-6.2-sol"],
    fetch: fakeFetch,
  });
  assert.equal(staleAttempt.ok, false);
  assert.equal(staleAttempt.reason, "unsupported_option");
  assert.equal(staleAttempt.observation, null);

  assert.equal(fetchCalls, 3);
});

test("abort before fetch, during pending fetch (both late-body orders), and during streaming body read", async () => {
  // 1. Aborted before fetch starts: zero fetches and zero timers.
  {
    const timersBefore = activeTimeoutCount();
    let fetchCalls = 0;
    const res = await fetchApertureModels({
      signal: AbortSignal.abort(),
      fetch: async () => {
        fetchCalls += 1;
        return makeJsonResponse({ data: [] }).response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "aborted");
    assert.equal(fetchCalls, 0);
    assert.equal(activeTimeoutCount(), timersBefore);
  }

  // 2a. Caller aborts during pending fetch, and fetch resolves late AFTER abort settles.
  {
    const timersBefore = activeTimeoutCount();
    const caller = new AbortController();
    let seenSignal;
    let resolveLate;
    const lateTracked = makeTrackedStream(['{"data":[]}']);

    const promise = fetchApertureModels({
      signal: caller.signal,
      fetch: (_url, init) => {
        seenSignal = init.signal;
        return new Promise((resolve) => {
          resolveLate = resolve;
        });
      },
    });

    await new Promise((resolve) => setTimeout(resolve, 5));
    caller.abort();
    const res = await promise;
    assert.equal(res.ok, false);
    assert.equal(res.reason, "aborted");
    assert.equal(seenSignal.aborted, true);
    assert.equal(activeTimeoutCount(), timersBefore);
    assert.equal(getEventListeners(caller.signal, "abort").length, 0);

    // Late resolution cancels its unconsumed body cleanly.
    resolveLate(new Response(lateTracked.stream, { status: 200 }));
    await new Promise((resolve) => setTimeout(resolve, 5));
    assert.equal(lateTracked.cancelled, true);
  }

  // 2b. Fetch resolves right BEFORE synchronous caller.abort() in the same turn (Order C / B).
  {
    const timersBefore = activeTimeoutCount();
    const caller = new AbortController();
    let seenSignal;
    let resolveFetch;
    const raceTracked = makeTrackedStream(['{"data":[]}']);

    const promise = fetchApertureModels({
      signal: caller.signal,
      fetch: (_url, init) => {
        seenSignal = init.signal;
        return new Promise((resolve) => {
          resolveFetch = resolve;
        });
      },
    });

    await new Promise((resolve) => setTimeout(resolve, 5));
    resolveFetch(new Response(raceTracked.stream, { status: 200 }));
    caller.abort();

    const res = await promise;
    assert.equal(res.ok, false);
    assert.equal(res.reason, "aborted");
    assert.equal(seenSignal.aborted, true);
    assert.equal(raceTracked.cancelled, true);
    assert.equal(activeTimeoutCount(), timersBefore);
    assert.equal(getEventListeners(caller.signal, "abort").length, 0);
  }

  // 2c. Fetch aborts caller synchronously inside fetch and still returns a response.
  {
    const timersBefore = activeTimeoutCount();
    const caller = new AbortController();
    const syncTracked = makeTrackedStream(['{"data":[]}']);

    const res = await fetchApertureModels({
      signal: caller.signal,
      fetch: async () => {
        caller.abort();
        return new Response(syncTracked.stream, { status: 200 });
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "aborted");
    assert.equal(syncTracked.cancelled, true);
    assert.equal(activeTimeoutCount(), timersBefore);
    assert.equal(getEventListeners(caller.signal, "abort").length, 0);
  }

  // 3. Caller aborts during streaming body read.
  {
    const timersBefore = activeTimeoutCount();
    const caller = new AbortController();
    let seenSignal;
    let pullCount = 0;
    let cancelled = false;
    let firstChunkDelivered;
    const firstChunkPromise = new Promise((resolve) => {
      firstChunkDelivered = resolve;
    });

    const stream = new ReadableStream({
      pull(controller) {
        pullCount += 1;
        if (pullCount === 1) {
          controller.enqueue(encoder.encode('{"data":['));
          firstChunkDelivered();
          return;
        }
        return new Promise(() => {});
      },
      cancel() {
        cancelled = true;
      },
    });

    const promise = fetchApertureModels({
      signal: caller.signal,
      fetch: async (_url, init) => {
        seenSignal = init.signal;
        return new Response(stream, { status: 200 });
      },
    });

    await firstChunkPromise;
    await new Promise((resolve) => setTimeout(resolve, 5));
    caller.abort();
    const res = await promise;

    assert.equal(res.ok, false);
    assert.equal(res.reason, "aborted");
    assert.equal(res.status, 200);
    assert.equal(seenSignal.aborted, true);
    assert.equal(cancelled, true);
    assert.equal(activeTimeoutCount(), timersBefore);
    assert.equal(getEventListeners(caller.signal, "abort").length, 0);
  }
});

test("total deadline enforces timeout on hanging fetch and trickled body with real timers", async () => {
  // 1. Hanging fetch exceeds deadline.
  {
    const timersBefore = activeTimeoutCount();
    let seenSignal;
    let fetchCalls = 0;
    const res = await fetchApertureModels({
      deadlineMs: 25,
      fetch: (_url, init) => {
        fetchCalls += 1;
        seenSignal = init.signal;
        return new Promise(() => {});
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "timeout");
    assert.equal(res.status, null);
    assert.equal(fetchCalls, 1);
    assert.equal(seenSignal.aborted, true);
    assert.equal(activeTimeoutCount(), timersBefore);
  }

  // 2. Trickled body exceeds total deadline (deadline is NOT reset per chunk).
  {
    const timersBefore = activeTimeoutCount();
    let seenSignal;
    let cancelled = false;
    let chunkTimers = [];
    const chunks = ['{"da', 'ta":', '[{"id":', '"openai/gpt-6.2-sol"', "}]}", ""];
    let index = 0;
    const stream = new ReadableStream({
      pull(controller) {
        return new Promise((resolve) => {
          const id = setTimeout(() => {
            if (cancelled) {
              resolve();
              return;
            }
            if (index >= chunks.length) {
              controller.close();
            } else {
              controller.enqueue(encoder.encode(chunks[index]));
              index += 1;
            }
            resolve();
          }, 15);
          chunkTimers.push(id);
        });
      },
      cancel() {
        cancelled = true;
        for (const id of chunkTimers) {
          clearTimeout(id);
        }
        chunkTimers = [];
      },
    });

    const res = await fetchApertureModels({
      deadlineMs: 35,
      fetch: async (_url, init) => {
        seenSignal = init.signal;
        return new Response(stream, { status: 200 });
      },
    });

    assert.equal(res.ok, false);
    assert.equal(res.reason, "timeout");
    assert.equal(res.status, 200);
    assert.equal(seenSignal.aborted, true);
    assert.equal(cancelled, true);
    assert.equal(activeTimeoutCount(), timersBefore);
  }

  // 3. Deadline cannot be raised above 2500ms or set to invalid values.
  for (const deadlineMs of [2501, 10_000, Infinity, 0, -1, NaN, "1000"]) {
    let fetchCalls = 0;
    const res = await fetchApertureModels({
      deadlineMs,
      fetch: async () => {
        fetchCalls += 1;
        return makeJsonResponse({ data: [] }).response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "unsupported_option");
    assert.equal(fetchCalls, 0);
  }
});

test("enforces 512 KiB declared Content-Length and decoded streamed body caps", async () => {
  const limit = METADATA_LIMITS.maxBodyBytes;
  assert.equal(limit, 512 * 1024);

  // 1. Oversized declared Content-Length cancels stream before reading any chunk.
  for (const headerValue of [String(limit + 1), "999999999999999999999999"]) {
    let seenSignal;
    const { response, tracked } = makeRawResponse('{"data":[]}', {
      headers: { "content-length": headerValue },
    });
    const res = await fetchApertureModels({
      fetch: async (_url, init) => {
        seenSignal = init.signal;
        return response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "body_too_large");
    assert.equal(res.status, 200);
    assert.equal(tracked.pulledChunks, 0);
    assert.equal(tracked.cancelled, true);
    assert.equal(seenSignal.aborted, true);
  }

  // 2. Exact 512 KiB valid JSON succeeds.
  {
    const prefix = '{"data":[{"id":"openai/gpt-6.2-sol"}]}';
    const exactBody = prefix + " ".repeat(limit - Buffer.byteLength(prefix, "utf8"));
    assert.equal(Buffer.byteLength(exactBody, "utf8"), limit);
    const { response, tracked } = makeRawResponse(exactBody, {
      headers: { "content-length": String(limit) },
      chunks: [exactBody.slice(0, 100_000), exactBody.slice(100_000)],
    });
    const res = await fetchApertureModels({ fetch: async () => response });
    assert.equal(res.ok, true);
    assert.equal(res.observation.bytesRead, limit);
    assert.deepEqual(res.modelIds, ["openai/gpt-6.2-sol"]);
    assert.equal(tracked.cancelled, false);
  }

  // 3. Oversized streamed body (even with small/missing Content-Length) cancels immediately.
  {
    let seenSignal;
    const chunkA = new Uint8Array(300 * 1024).fill(0x20);
    const chunkB = new Uint8Array(300 * 1024).fill(0x20);
    const chunkC = new Uint8Array(1024).fill(0x20);
    const tracked = makeTrackedStream([chunkA, chunkB, chunkC]);
    const response = new Response(tracked.stream, {
      status: 200,
      headers: { "content-length": "100" },
    });
    const res = await fetchApertureModels({
      fetch: async (_url, init) => {
        seenSignal = init.signal;
        return response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "body_too_large");
    assert.equal(res.status, 200);
    assert.equal(tracked.pulledChunks, 2);
    assert.equal(tracked.cancelled, true);
    assert.equal(seenSignal.aborted, true);
  }
});

test("rejects invalid JSON, invalid UTF-8, invalid schema, bad rows, invalid IDs, duplicates, and >4096 records", async () => {
  // Invalid JSON and invalid UTF-8.
  for (const chunks of [["{not-json"], [""], [new Uint8Array([0xff, 0xfe])]]) {
    const tracked = makeTrackedStream(chunks);
    const res = await fetchApertureModels({
      fetch: async () => new Response(tracked.stream, { status: 200 }),
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "invalid_json");
    assert.equal(res.status, 200);
  }

  // Invalid top-level schema.
  for (const payload of [null, [], "ok", 42, {}, { data: null }, { data: {} }, { data: "x" }]) {
    assert.equal(validateModelsPayload(payload).reason, "invalid_schema");
    const res = await fetchApertureModels({
      fetch: async () => makeJsonResponse(payload).response,
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "invalid_schema");
  }

  // Invalid rows.
  for (const row of [null, "openai/gpt-6.2-sol", 123, []]) {
    const res = await fetchApertureModels({
      fetch: async () => makeJsonResponse({ data: [row] }).response,
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "invalid_row");
  }

  // Invalid model IDs (and valid 256-char boundary).
  const id256 = "a".repeat(256);
  const id257 = "a".repeat(257);
  assert.equal(isValidModelId(id256), true);
  assert.equal(isValidModelId(id257), false);

  const ok256 = await fetchApertureModels({
    fetch: async () => makeJsonResponse({ data: [{ id: id256 }] }).response,
  });
  assert.equal(ok256.ok, true);
  assert.deepEqual(ok256.modelIds, [id256]);

  for (const badRow of [
    {},
    { id: null },
    { id: 123 },
    { id: "" },
    { id: "   " },
    { id: id257 },
    { id: "bad\u0000id" },
    { id: "bad\nid" },
    { id: "bad\rid" },
    { id: "bad\tid" },
    { id: "bad\u001bid" },
    { id: "bad\u007fid" },
    { id: "bad\u0085id" },
    { id: "bad\u009fid" },
  ]) {
    const res = await fetchApertureModels({
      fetch: async () => makeJsonResponse({ data: [badRow] }).response,
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "invalid_model_id");
  }

  // Non-plain object with inherited id is rejected as invalid_row; null-proto row without id is invalid_model_id.
  const protoRow = Object.create({ id: "openai/gpt-6.2-sol" });
  assert.equal(validateModelsPayload({ data: [protoRow] }).reason, "invalid_row");
  const nullProtoRow = Object.assign(Object.create(null), { other: "x" });
  assert.equal(validateModelsPayload({ data: [nullProtoRow] }).reason, "invalid_model_id");

  // Duplicate IDs rejected atomically.
  const dup = await fetchApertureModels({
    fetch: async () =>
      makeJsonResponse({
        data: [{ id: "openai/gpt-6.2-sol" }, { id: "google/gemini-4-neon" }, { id: "openai/gpt-6.2-sol" }],
      }).response,
  });
  assert.equal(dup.ok, false);
  assert.equal(dup.reason, "duplicate_model_id");
  assert.equal(dup.modelIds, null);

  // Record count boundary: 4096 allowed, 4097 rejected.
  const records4096 = Array.from({ length: 4096 }, (_, i) => ({ id: `m/${i}` }));
  const ok4096 = await fetchApertureModels({
    fetch: async () => makeJsonResponse({ data: records4096 }).response,
  });
  assert.equal(ok4096.ok, true);
  assert.equal(ok4096.modelIds.length, 4096);
  assert.equal(ok4096.observation.recordCount, 4096);

  const records4097 = [...records4096, { id: "m/4096" }];
  const tooMany = await fetchApertureModels({
    fetch: async () => makeJsonResponse({ data: records4097 }).response,
  });
  assert.equal(tooMany.ok, false);
  assert.equal(tooMany.reason, "too_many_records");
  assert.equal(tooMany.modelIds, null);
});

test("rejects redirects, mismatched response.url, and non-200 HTTP statuses without reading body or retrying", async () => {
  // Redirect status codes.
  for (const status of [301, 302, 303, 307, 308]) {
    let fetchCalls = 0;
    let seenSignal;
    const { response, tracked } = makeRawResponse("redirect body", {
      status,
      headers: { location: "http://evil.example/v1/models" },
    });
    const res = await fetchApertureModels({
      fetch: async (_url, init) => {
        fetchCalls += 1;
        seenSignal = init.signal;
        return response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "redirect_blocked");
    assert.equal(res.status, status);
    assert.equal(fetchCalls, 1);
    assert.equal(tracked.pulledChunks, 0);
    assert.equal(tracked.cancelled, true);
    assert.equal(seenSignal.aborted, true);
  }

  // Mismatched response.url (even with status 200 and redirected: false).
  for (const badResponseUrl of [
    "http://evil.example/v1/models",
    "http://ai/v1/models?x",
    "http://ai/v1/models#frag",
    "https://ai/v1/models",
    "http://ai/other",
    123,
  ]) {
    let fetchCalls = 0;
    let seenSignal;
    const tracked = makeTrackedStream(['{"data":[{"id":"openai/gpt-6.2-sol"}]}']);
    const fakeMismatch = {
      status: 200,
      url: badResponseUrl,
      redirected: false,
      type: "basic",
      headers: new Headers(),
      body: tracked.stream,
    };
    const res = await fetchApertureModels({
      fetch: async (_url, init) => {
        fetchCalls += 1;
        seenSignal = init.signal;
        return fakeMismatch;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "redirect_blocked");
    assert.equal(res.status, 200);
    assert.equal(fetchCalls, 1);
    assert.equal(tracked.pulledChunks, 0);
    assert.equal(tracked.cancelled, true);
    assert.equal(seenSignal.aborted, true);
  }

  {
    const tracked = makeTrackedStream(['{"data":[]}']);
    const fakeRedirected = {
      status: 200,
      redirected: true,
      type: "basic",
      headers: new Headers(),
      body: tracked.stream,
    };
    const res = await fetchApertureModels({ fetch: async () => fakeRedirected });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "redirect_blocked");
    assert.equal(tracked.pulledChunks, 0);
    assert.equal(tracked.cancelled, true);
  }

  {
    const tracked = makeTrackedStream(['{"data":[]}']);
    const fakeOpaqueRedirect = {
      status: 0,
      redirected: false,
      type: "opaqueredirect",
      headers: new Headers(),
      body: tracked.stream,
    };
    const res = await fetchApertureModels({ fetch: async () => fakeOpaqueRedirect });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "redirect_blocked");
    assert.equal(res.status, null);
    assert.equal(tracked.pulledChunks, 0);
    assert.equal(tracked.cancelled, true);
  }

  // Non-200 HTTP statuses (including auth/rate-limit/server/other 2xx) rejected without retry.
  for (const status of [201, 204, 401, 403, 404, 429, 500, 502, 503]) {
    let fetchCalls = 0;
    let seenSignal;
    const tracked = makeTrackedStream(["error payload"]);
    const response =
      status === 204
        ? new Response(null, { status: 204 })
        : new Response(tracked.stream, { status });
    const res = await fetchApertureModels({
      fetch: async (_url, init) => {
        fetchCalls += 1;
        seenSignal = init.signal;
        return response;
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "http_status");
    assert.equal(res.status, status);
    assert.equal(fetchCalls, 1);
    assert.equal(seenSignal.aborted, true);
    if (status !== 204) {
      assert.equal(tracked.pulledChunks, 0);
      assert.equal(tracked.cancelled, true);
    }
  }
});

test("rejects disallowed endpoints, injected timers/clocks, and unsupported auth or policy options before calling fetch", async () => {
  const disallowedUrls = [
    "http://user:pass@ai",
    "http://user@ai",
    "http://@ai",
    "http://ai?foo=1",
    "http://ai?",
    "http://ai/?foo=1",
    "http://ai#frag",
    "http://ai#",
    "http://ai/v1",
    "http://ai/v1/models",
    "http://ai//",
    "http://ai/other",
    "https://ai",
    "http://ai:80",
    "http://ai:8080",
    "http://ai.",
    "http://ai.local",
    "http://localhost",
    "http://127.0.0.1",
    "http://evil.example",
    " http://ai",
    "http://ai ",
    "HTTP://AI",
    "",
    null,
    123,
  ];

  for (const baseUrl of disallowedUrls) {
    assert.equal(validateApertureBaseUrl(baseUrl).ok, false);
    let fetchCalls = 0;
    const spyFetch = async () => {
      fetchCalls += 1;
      return makeJsonResponse({ data: [] }).response;
    };
    const res = await fetchApertureModels({ baseUrl, fetch: spyFetch });
    assert.equal(res.ok, false);
    assert.equal(res.reason, "invalid_endpoint");
    assert.equal(res.endpoint, null);
    assert.equal(fetchCalls, 0);

    const viaResolve = await resolveRoleModel({
      role: "worker",
      configuredModels: FULL_CONFIGURED_REGISTRY,
      baseUrl,
      fetch: spyFetch,
    });
    assert.equal(viaResolve.ok, false);
    assert.equal(viaResolve.reason, "invalid_endpoint");
    assert.equal(viaResolve.discoveryReason, "invalid_endpoint");
    assert.equal(fetchCalls, 0);
  }

  const unsupportedOptions = [
    { headers: { Authorization: "Bearer secret" } },
    { apiKey: "secret" },
    { keyResolver: () => "secret" },
    { token: "secret" },
    { cookie: "session=abc" },
    { cookies: "session=abc" },
    { credentials: "include" },
    { method: "POST" },
    { body: '{"prompt":"hi"}' },
    { redirect: "follow" },
    { cache: "force-cache" },
    { retries: 2 },
    { cacheTtlMs: 5000 },
    { fallbackEndpoints: ["http://backup"] },
    { signal: { aborted: false } },
    // Injected timers and clocks are strictly rejected so callers cannot disable deadlines or crash Date.
    { setTimeout: () => 0, clearTimeout: () => {} },
    { setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout },
    { setTimeout: globalThis.setTimeout },
    { clearTimeout: globalThis.clearTimeout },
    { now: () => 1e20 },
    { now: Date.now },
    { now: "not-a-function" },
  ];

  for (const badOpts of unsupportedOptions) {
    let fetchCalls = 0;
    const spyFetch = async () => {
      fetchCalls += 1;
      return makeJsonResponse({ data: [] }).response;
    };
    const direct = await fetchApertureModels({ ...badOpts, fetch: spyFetch });
    assert.equal(direct.ok, false);
    assert.equal(direct.reason, "unsupported_option");
    assert.equal(fetchCalls, 0);

    const viaResolve = await resolveRoleModel({
      role: "worker",
      configuredModels: FULL_CONFIGURED_REGISTRY,
      ...badOpts,
      fetch: spyFetch,
    });
    assert.equal(viaResolve.ok, false);
    assert.equal(viaResolve.reason, "unsupported_option");
    assert.equal(fetchCalls, 0);
  }
});

test("diagnostics and observations never leak raw response bodies, headers, errors, credentials, URLs, or remote IDs", async () => {
  const sentinels = [
    "SECRET_BODY_500",
    "SECRET_HEADER_500",
    "SECRET_AUTH_401",
    "SECRET_LOC_302",
    "SECRET_RESP_URL",
    "SECRET_BAD_JSON",
    "SECRET_BAD_ID",
    "SECRET_NET_ERR",
    "SECRET_URL_PASS",
    "SECRET_QUERY_TOK",
    "SECRET_FRAG_TOK",
    "private/SECRET_REMOTE_MODEL_XYZ",
  ];

  const assertNoSecrets = (value) => {
    const serialized = JSON.stringify(value);
    for (const secret of sentinels) {
      assert.equal(serialized.includes(secret), false, `leaked ${secret} in ${serialized}`);
    }
  };

  // 500 with secret body & header.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () =>
        makeRawResponse("SECRET_BODY_500", {
          status: 500,
          headers: { "x-debug": "SECRET_HEADER_500" },
        }).response,
    }),
  );

  // 401 with secret WWW-Authenticate & body.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () =>
        makeRawResponse("SECRET_AUTH_401", {
          status: 401,
          headers: { "www-authenticate": "Bearer SECRET_AUTH_401" },
        }).response,
    }),
  );

  // 302 with secret Location header.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () =>
        makeRawResponse("", {
          status: 302,
          headers: { location: "http://evil.example/?tok=SECRET_LOC_302" },
        }).response,
    }),
  );

  // Mismatched response.url containing secret.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () => ({
        status: 200,
        url: "http://evil.example/v1/models?tok=SECRET_RESP_URL",
        redirected: false,
        type: "basic",
        headers: new Headers(),
        body: makeTrackedStream(['{"data":[]}']).stream,
      }),
    }),
  );

  // Malformed JSON containing secret.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () => makeRawResponse("{SECRET_BAD_JSON").response,
    }),
  );

  // Invalid model ID containing secret.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () => makeJsonResponse({ data: [{ id: "SECRET_BAD_ID\n" }] }).response,
    }),
  );

  // Thrown network error (async and synchronous) containing secret.
  assertNoSecrets(
    await fetchApertureModels({
      fetch: async () => {
        throw new Error("connect failed: SECRET_NET_ERR");
      },
    }),
  );
  {
    const timersBefore = activeTimeoutCount();
    const syncThrow = await fetchApertureModels({
      fetch: () => {
        throw new Error("sync failure: SECRET_NET_ERR");
      },
    });
    assert.equal(syncThrow.ok, false);
    assert.equal(syncThrow.reason, "network_error");
    assert.equal(activeTimeoutCount(), timersBefore);
    assertNoSecrets(syncThrow);
  }
  {
    const badResp = await fetchApertureModels({ fetch: async () => null });
    assert.equal(badResp.ok, false);
    assert.equal(badResp.reason, "invalid_response");
  }

  // Mid-stream read error aborts, cleans timers, and never leaks stream error text.
  {
    const timersBefore = activeTimeoutCount();
    let seenSignal;
    let pullCount = 0;
    const failingStream = new ReadableStream(
      {
        pull(controller) {
          pullCount += 1;
          if (pullCount === 1) {
            controller.enqueue(encoder.encode('{"data":'));
            return;
          }
          controller.error(new Error("stream reset: SECRET_NET_ERR"));
        },
      },
      { highWaterMark: 0 },
    );
    const streamErr = await fetchApertureModels({
      fetch: async (_url, init) => {
        seenSignal = init.signal;
        return new Response(failingStream, { status: 200 });
      },
    });
    assert.equal(streamErr.ok, false);
    assert.equal(streamErr.reason, "body_read_error");
    assert.equal(streamErr.status, 200);
    assert.equal(seenSignal.aborted, true);
    assert.equal(activeTimeoutCount(), timersBefore);
    assertNoSecrets(streamErr);
  }

  // Disallowed URL containing credentials/query/fragment secrets.
  assertNoSecrets(
    await fetchApertureModels({
      baseUrl: "http://user:SECRET_URL_PASS@evil.example/?tok=SECRET_QUERY_TOK#SECRET_FRAG_TOK",
      fetch: async () => makeJsonResponse({ data: [] }).response,
    }),
  );

  // Successful 200 catalog with private remote ID: observation and role selection must not leak it.
  const resolved = await resolveRoleModel({
    role: "worker",
    configuredModels: FULL_CONFIGURED_REGISTRY,
    fetch: async () =>
      makeJsonResponse({
        data: [
          { id: "private/SECRET_REMOTE_MODEL_XYZ" },
          { id: "google/gemini-4-neon" },
        ],
      }).response,
  });
  assert.equal(resolved.ok, true);
  assert.equal(resolved.selectedModel, "google/gemini-4-neon");
  assertNoSecrets(resolved);
  assertNoSecrets(resolved.observation);
});
