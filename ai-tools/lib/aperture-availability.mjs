// Bounded Aperture availability core for Task A (#582).
//
// Scope and honest boundaries:
// - Pure exact-ID model selection over the owner-approved same-provider
//   `aperture-anthropic` fallback chains (`main`, `worker`, `researcher`).
// - Single-shot, uncached `GET http://ai/v1/models` metadata client with strict
//   endpoint, option, size, record, schema, deadline, and cancellation limits.
// - Caller responsibilities (not enforced here): Pi model-scope checks,
//   thinking-level ceilings, explicit per-call model pins, project trust, and
//   native Pi extension/hook wiring.
// - Does NOT assume public child virtual-model integration or dynamic
//   `subagent_launch` model propagation.
// - A point-in-time `GET /v1/models` listing cannot bind a subsequent
//   generation call to the same backend instance or prove generation quota or
//   access, and this module provides no security guarantees for an unknown or
//   untrusted runtime context.

export const APERTURE_PROVIDER = "aperture-anthropic";
export const APERTURE_BASE_URL = "http://ai";
export const APERTURE_MODELS_PATH = "/v1/models";
export const APERTURE_MODELS_URL = `${APERTURE_BASE_URL}${APERTURE_MODELS_PATH}`;

export const APPROVED_ROLE_CHAINS = Object.freeze({
  main: Object.freeze(["openai/gpt-6.2-sol", "openai/gpt-6.1-sol"]),
  worker: Object.freeze(["google/gemini-4-neon", "anthropic/claude-sonnet-5.5"]),
  researcher: Object.freeze(["google/gemini-4-neon", "google/gemini-4-argon"]),
});

export const APPROVED_ROLES = Object.freeze(Object.keys(APPROVED_ROLE_CHAINS));

export const METADATA_LIMITS = Object.freeze({
  deadlineMs: 2500,
  maxBodyBytes: 512 * 1024,
  maxRecords: 4096,
  maxModelIdLength: 256,
});

const REQUEST_HEADERS = Object.freeze({
  Accept: "application/json",
});

const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F-\u009F]/u;

const ALLOWED_FETCH_OPTIONS = new Set([
  "baseUrl",
  "signal",
  "deadlineMs",
  "fetch",
  "now",
  "setTimeout",
  "clearTimeout",
]);

const ALLOWED_CLIENT_DEFAULTS = new Set([
  "baseUrl",
  "deadlineMs",
  "fetch",
  "now",
  "setTimeout",
  "clearTimeout",
]);

const ALLOWED_SELECT_OPTIONS = new Set([
  "role",
  "configuredModels",
  "discoveredModels",
  "provider",
  "configuredRoleModel",
]);

const ALLOWED_RESOLVE_OPTIONS = new Set([
  "role",
  "configuredModels",
  "provider",
  "configuredRoleModel",
  ...ALLOWED_FETCH_OPTIONS,
]);

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function hasOnlyAllowedKeys(obj, allowed) {
  for (const key of Reflect.ownKeys(obj)) {
    if (typeof key !== "string" || !allowed.has(key)) {
      return false;
    }
  }
  return true;
}

function readClock(nowFn) {
  try {
    const value = nowFn();
    return Number.isFinite(value) ? value : 0;
  } catch {
    return 0;
  }
}

function makeObservation({ ok, reason, endpoint, status, recordCount, bytesRead, startedAt, nowFn }) {
  const finishedAt = readClock(nowFn);
  const durationMs = Math.max(0, Math.round(finishedAt - startedAt));
  return Object.freeze({
    ok,
    reason,
    endpoint,
    status,
    recordCount,
    bytesRead,
    durationMs,
    observedAt: new Date(finishedAt).toISOString(),
  });
}

function makeFetchFailure(reason, endpoint, status, bytesRead, startedAt, nowFn) {
  const observation = makeObservation({
    ok: false,
    reason,
    endpoint,
    status,
    recordCount: null,
    bytesRead,
    startedAt,
    nowFn,
  });
  return Object.freeze({
    ok: false,
    reason,
    endpoint,
    status,
    modelIds: null,
    observation,
  });
}

function exceedsContentLengthLimit(headers) {
  if (!headers || typeof headers.get !== "function") {
    return false;
  }
  const raw = headers.get("content-length");
  if (raw === null || raw === undefined) {
    return false;
  }
  const trimmed = String(raw).trim();
  if (trimmed.length === 0) {
    return false;
  }
  const limit = BigInt(METADATA_LIMITS.maxBodyBytes);
  for (const part of trimmed.split(",")) {
    const token = part.trim();
    if (/^\d+$/u.test(token) && BigInt(token) > limit) {
      return true;
    }
  }
  return false;
}

function extractConfiguredModelSet(configuredModels) {
  if (!Array.isArray(configuredModels) && !(configuredModels instanceof Set)) {
    return null;
  }
  const configuredSet = new Set();
  for (const entry of configuredModels) {
    if (typeof entry === "string") {
      if (!isValidModelId(entry)) {
        return null;
      }
      configuredSet.add(entry);
      continue;
    }
    if (entry !== null && typeof entry === "object" && !Array.isArray(entry)) {
      if (
        !Object.hasOwn(entry, "provider") ||
        !Object.hasOwn(entry, "id") ||
        typeof entry.provider !== "string" ||
        typeof entry.id !== "string"
      ) {
        return null;
      }
      if (entry.provider === APERTURE_PROVIDER) {
        if (!isValidModelId(entry.id)) {
          return null;
        }
        configuredSet.add(entry.id);
      }
      continue;
    }
    return null;
  }
  return configuredSet;
}

function extractDiscoveredModelSet(discoveredModels) {
  let source = discoveredModels;
  if (isPlainObject(discoveredModels) && typeof discoveredModels.ok === "boolean") {
    if (!discoveredModels.ok) {
      return { ok: false, reason: "discovery_unavailable" };
    }
    source = discoveredModels.modelIds;
  }
  if (!Array.isArray(source) && !(source instanceof Set)) {
    return { ok: false, reason: "invalid_discovered_catalog" };
  }
  const discoveredSet = new Set();
  let count = 0;
  for (const id of source) {
    count += 1;
    if (count > METADATA_LIMITS.maxRecords) {
      return { ok: false, reason: "invalid_discovered_catalog" };
    }
    if (!isValidModelId(id) || discoveredSet.has(id)) {
      return { ok: false, reason: "invalid_discovered_catalog" };
    }
    discoveredSet.add(id);
  }
  return { ok: true, discoveredSet };
}

function makeSelectionResult({
  ok,
  reason,
  role = null,
  selectedModel = null,
  preferredModel = null,
  fallbackUsed = false,
  approvedChain = null,
}) {
  return Object.freeze({
    ok,
    reason,
    role,
    provider: APERTURE_PROVIDER,
    selectedModel,
    qualifiedModel: selectedModel === null ? null : `${APERTURE_PROVIDER}/${selectedModel}`,
    preferredModel,
    fallbackUsed,
    approvedChain,
  });
}

function validateRoleAndRegistry({ role, configuredModels, provider = APERTURE_PROVIDER, configuredRoleModel }) {
  if (provider !== APERTURE_PROVIDER) {
    return {
      ok: false,
      result: makeSelectionResult({ ok: false, reason: "unsupported_provider" }),
    };
  }
  if (!isApprovedRole(role)) {
    return {
      ok: false,
      result: makeSelectionResult({ ok: false, reason: "role_not_routable" }),
    };
  }
  const approvedChain = APPROVED_ROLE_CHAINS[role];
  const preferredModel = approvedChain[0];
  const configuredSet = extractConfiguredModelSet(configuredModels);
  if (configuredSet === null) {
    return {
      ok: false,
      result: makeSelectionResult({
        ok: false,
        reason: "invalid_configured_registry",
        role,
        preferredModel,
        approvedChain,
      }),
    };
  }
  if (configuredRoleModel !== undefined && configuredRoleModel !== preferredModel) {
    return {
      ok: false,
      result: makeSelectionResult({
        ok: false,
        reason: "configured_registry_drift",
        role,
        preferredModel,
        approvedChain,
      }),
    };
  }
  if (!configuredSet.has(preferredModel)) {
    return {
      ok: false,
      result: makeSelectionResult({
        ok: false,
        reason: "configured_registry_drift",
        role,
        preferredModel,
        approvedChain,
      }),
    };
  }
  return { ok: true, role, approvedChain, preferredModel, configuredSet };
}

function selectFromValidatedInputs({ role, approvedChain, preferredModel, configuredSet, discoveredSet }) {
  if (discoveredSet.has(preferredModel)) {
    return makeSelectionResult({
      ok: true,
      reason: "preferred_available",
      role,
      selectedModel: preferredModel,
      preferredModel,
      fallbackUsed: false,
      approvedChain,
    });
  }

  let advertisedUnconfiguredFallback = false;
  for (let i = 1; i < approvedChain.length; i += 1) {
    const candidate = approvedChain[i];
    if (discoveredSet.has(candidate)) {
      if (configuredSet.has(candidate)) {
        return makeSelectionResult({
          ok: true,
          reason: "fallback_available",
          role,
          selectedModel: candidate,
          preferredModel,
          fallbackUsed: true,
          approvedChain,
        });
      }
      advertisedUnconfiguredFallback = true;
    }
  }

  return makeSelectionResult({
    ok: false,
    reason: advertisedUnconfiguredFallback ? "fallback_not_configured" : "no_approved_model_advertised",
    role,
    preferredModel,
    approvedChain,
  });
}

function validateFetchOptions(options) {
  if (options !== undefined && !isPlainObject(options)) {
    return { ok: false, reason: "unsupported_option" };
  }
  const opts = options ?? {};
  if (!hasOnlyAllowedKeys(opts, ALLOWED_FETCH_OPTIONS)) {
    return { ok: false, reason: "unsupported_option" };
  }

  const nowFn = opts.now ?? Date.now;
  if (typeof nowFn !== "function") {
    return { ok: false, reason: "unsupported_option" };
  }

  const baseCheck = validateApertureBaseUrl(opts.baseUrl);
  if (!baseCheck.ok) {
    return { ok: false, reason: "invalid_endpoint", nowFn };
  }

  const deadlineMs = opts.deadlineMs ?? METADATA_LIMITS.deadlineMs;
  if (
    typeof deadlineMs !== "number" ||
    !Number.isFinite(deadlineMs) ||
    deadlineMs <= 0 ||
    deadlineMs > METADATA_LIMITS.deadlineMs
  ) {
    return { ok: false, reason: "unsupported_option", nowFn };
  }

  const signal = opts.signal;
  if (signal !== undefined && !(signal instanceof AbortSignal)) {
    return { ok: false, reason: "unsupported_option", nowFn };
  }

  const hasSetTimeout = opts.setTimeout !== undefined;
  const hasClearTimeout = opts.clearTimeout !== undefined;
  if (hasSetTimeout !== hasClearTimeout) {
    return { ok: false, reason: "unsupported_option", nowFn };
  }
  const setTimeoutFn = opts.setTimeout ?? globalThis.setTimeout;
  const clearTimeoutFn = opts.clearTimeout ?? globalThis.clearTimeout;
  if (typeof setTimeoutFn !== "function" || typeof clearTimeoutFn !== "function") {
    return { ok: false, reason: "unsupported_option", nowFn };
  }

  const fetchImpl = opts.fetch ?? globalThis.fetch;
  if (typeof fetchImpl !== "function") {
    return { ok: false, reason: "unsupported_option", nowFn };
  }

  return {
    ok: true,
    modelsUrl: baseCheck.modelsUrl,
    deadlineMs,
    signal,
    fetchImpl,
    nowFn,
    setTimeoutFn,
    clearTimeoutFn,
  };
}

export function isApprovedRole(role) {
  return typeof role === "string" && Object.hasOwn(APPROVED_ROLE_CHAINS, role);
}

export function getApprovedChain(role) {
  return isApprovedRole(role) ? APPROVED_ROLE_CHAINS[role] : null;
}

export function isValidModelId(id) {
  return (
    typeof id === "string" &&
    id.length > 0 &&
    id.length <= METADATA_LIMITS.maxModelIdLength &&
    id.trim().length > 0 &&
    !CONTROL_CHAR_RE.test(id)
  );
}

export function validateApertureBaseUrl(baseUrl = APERTURE_BASE_URL) {
  if (typeof baseUrl !== "string") {
    return Object.freeze({ ok: false, reason: "invalid_endpoint" });
  }
  if (baseUrl !== APERTURE_BASE_URL && baseUrl !== `${APERTURE_BASE_URL}/`) {
    return Object.freeze({ ok: false, reason: "invalid_endpoint" });
  }
  const parsed = new URL(baseUrl);
  if (
    parsed.protocol !== "http:" ||
    parsed.hostname !== "ai" ||
    parsed.port !== "" ||
    parsed.username !== "" ||
    parsed.password !== "" ||
    parsed.pathname !== "/" ||
    parsed.search !== "" ||
    parsed.hash !== ""
  ) {
    return Object.freeze({ ok: false, reason: "invalid_endpoint" });
  }
  return Object.freeze({
    ok: true,
    baseUrl: APERTURE_BASE_URL,
    modelsUrl: APERTURE_MODELS_URL,
  });
}

export function validateModelsPayload(payload) {
  if (!isPlainObject(payload) || !Array.isArray(payload.data)) {
    return Object.freeze({ ok: false, reason: "invalid_schema" });
  }
  if (payload.data.length > METADATA_LIMITS.maxRecords) {
    return Object.freeze({ ok: false, reason: "too_many_records" });
  }

  const seen = new Set();
  const modelIds = [];
  for (const row of payload.data) {
    if (!isPlainObject(row)) {
      return Object.freeze({ ok: false, reason: "invalid_row" });
    }
    if (!Object.hasOwn(row, "id") || !isValidModelId(row.id)) {
      return Object.freeze({ ok: false, reason: "invalid_model_id" });
    }
    if (seen.has(row.id)) {
      return Object.freeze({ ok: false, reason: "duplicate_model_id" });
    }
    seen.add(row.id);
    modelIds.push(row.id);
  }

  return Object.freeze({
    ok: true,
    modelIds: Object.freeze(modelIds),
  });
}

export function selectRoleModel(input) {
  if (!isPlainObject(input) || !hasOnlyAllowedKeys(input, ALLOWED_SELECT_OPTIONS)) {
    return makeSelectionResult({ ok: false, reason: "unsupported_option" });
  }
  const precheck = validateRoleAndRegistry(input);
  if (!precheck.ok) {
    return precheck.result;
  }
  const discovered = extractDiscoveredModelSet(input.discoveredModels);
  if (!discovered.ok) {
    return makeSelectionResult({
      ok: false,
      reason: discovered.reason,
      role: precheck.role,
      preferredModel: precheck.preferredModel,
      approvedChain: precheck.approvedChain,
    });
  }
  return selectFromValidatedInputs({
    ...precheck,
    discoveredSet: discovered.discoveredSet,
  });
}

export async function fetchApertureModels(options = {}) {
  const validated = validateFetchOptions(options);
  if (!validated.ok) {
    const nowFn = validated.nowFn ?? Date.now;
    const startedAt = readClock(nowFn);
    return makeFetchFailure(validated.reason, null, null, 0, startedAt, nowFn);
  }

  const { modelsUrl, deadlineMs, signal, fetchImpl, nowFn, setTimeoutFn, clearTimeoutFn } = validated;
  const startedAt = readClock(nowFn);

  if (signal?.aborted) {
    return makeFetchFailure("aborted", modelsUrl, null, 0, startedAt, nowFn);
  }

  const controller = new AbortController();
  let abortKind = null;
  let settled = false;
  let responseBody = null;
  let reader = null;
  let streamConsumed = false;
  let cancelCalled = false;

  const cancelStream = () => {
    if (cancelCalled || streamConsumed) {
      return;
    }
    cancelCalled = true;
    if (reader) {
      try {
        void Promise.resolve(reader.cancel()).catch(() => {});
      } catch {
        // Ignore uncooperative stream cancellation errors.
      }
      return;
    }
    if (responseBody && typeof responseBody.cancel === "function") {
      try {
        void Promise.resolve(responseBody.cancel()).catch(() => {});
      } catch {
        // Ignore uncooperative stream cancellation errors.
      }
    }
  };

  const abortInternal = () => {
    if (abortKind === null) {
      abortKind = "internal";
    }
    cancelStream();
    if (!controller.signal.aborted) {
      controller.abort();
    }
  };

  let rejectAbort;
  const abortPromise = new Promise((_, reject) => {
    rejectAbort = reject;
  });
  abortPromise.catch(() => {});

  const onControllerAbort = () => {
    rejectAbort(new Error(abortKind || "aborted"));
    cancelStream();
  };
  controller.signal.addEventListener("abort", onControllerAbort, { once: true });

  const onCallerAbort = () => {
    if (abortKind === null) {
      abortKind = "aborted";
    }
    if (!controller.signal.aborted) {
      controller.abort();
    }
  };
  if (signal) {
    signal.addEventListener("abort", onCallerAbort, { once: true });
  }

  const timerId = setTimeoutFn(() => {
    if (abortKind === null) {
      abortKind = "timeout";
    }
    if (!controller.signal.aborted) {
      controller.abort();
    }
  }, deadlineMs);

  let status = null;
  let bytesRead = 0;

  try {
    const fetchPromise = Promise.resolve().then(() =>
      fetchImpl(modelsUrl, {
        method: "GET",
        headers: REQUEST_HEADERS,
        credentials: "omit",
        redirect: "error",
        cache: "no-store",
        signal: controller.signal,
      }),
    );
    fetchPromise.then(
      (lateResponse) => {
        if (settled && lateResponse && typeof lateResponse === "object") {
          const lateBody = lateResponse.body;
          if (lateBody && typeof lateBody.cancel === "function") {
            try {
              void Promise.resolve(lateBody.cancel()).catch(() => {});
            } catch {
              // Ignore late cancellation errors.
            }
          }
        }
      },
      () => {},
    );

    const response = await Promise.race([fetchPromise, abortPromise]);

    if (controller.signal.aborted) {
      responseBody = response && typeof response === "object" ? response.body ?? null : null;
      cancelStream();
      return makeFetchFailure(
        abortKind === "timeout" ? "timeout" : "aborted",
        modelsUrl,
        null,
        0,
        startedAt,
        nowFn,
      );
    }

    if (!response || typeof response !== "object" || typeof response.status !== "number") {
      abortInternal();
      return makeFetchFailure("invalid_response", modelsUrl, null, 0, startedAt, nowFn);
    }

    status = response.status;
    responseBody = response.body ?? null;

    if (
      response.type === "opaqueredirect" ||
      response.redirected === true ||
      (status >= 300 && status < 400)
    ) {
      abortInternal();
      return makeFetchFailure("redirect_blocked", modelsUrl, status || null, 0, startedAt, nowFn);
    }

    if (status !== 200) {
      abortInternal();
      return makeFetchFailure("http_status", modelsUrl, status, 0, startedAt, nowFn);
    }

    if (exceedsContentLengthLimit(response.headers)) {
      abortInternal();
      return makeFetchFailure("body_too_large", modelsUrl, status, 0, startedAt, nowFn);
    }

    if (!responseBody) {
      abortInternal();
      return makeFetchFailure("invalid_json", modelsUrl, status, 0, startedAt, nowFn);
    }

    if (typeof responseBody.getReader !== "function") {
      abortInternal();
      return makeFetchFailure("body_read_error", modelsUrl, status, 0, startedAt, nowFn);
    }

    try {
      reader = responseBody.getReader();
    } catch {
      abortInternal();
      return makeFetchFailure("body_read_error", modelsUrl, status, 0, startedAt, nowFn);
    }

    const chunks = [];
    while (true) {
      if (controller.signal.aborted) {
        return makeFetchFailure(
          abortKind === "timeout" ? "timeout" : "aborted",
          modelsUrl,
          status,
          bytesRead,
          startedAt,
          nowFn,
        );
      }

      const readPromise = Promise.resolve().then(() => reader.read());
      readPromise.catch(() => {});

      let step;
      try {
        step = await Promise.race([readPromise, abortPromise]);
      } catch {
        if (abortKind === "timeout") {
          return makeFetchFailure("timeout", modelsUrl, status, bytesRead, startedAt, nowFn);
        }
        if (abortKind === "aborted") {
          return makeFetchFailure("aborted", modelsUrl, status, bytesRead, startedAt, nowFn);
        }
        abortInternal();
        return makeFetchFailure("body_read_error", modelsUrl, status, bytesRead, startedAt, nowFn);
      }

      if (controller.signal.aborted) {
        return makeFetchFailure(
          abortKind === "timeout" ? "timeout" : "aborted",
          modelsUrl,
          status,
          bytesRead,
          startedAt,
          nowFn,
        );
      }

      if (!step || typeof step !== "object") {
        abortInternal();
        return makeFetchFailure("body_read_error", modelsUrl, status, bytesRead, startedAt, nowFn);
      }

      if (step.done) {
        streamConsumed = true;
        break;
      }

      const chunk = step.value;
      if (!(chunk instanceof Uint8Array)) {
        abortInternal();
        return makeFetchFailure("body_read_error", modelsUrl, status, bytesRead, startedAt, nowFn);
      }

      if (bytesRead + chunk.byteLength > METADATA_LIMITS.maxBodyBytes) {
        abortInternal();
        return makeFetchFailure("body_too_large", modelsUrl, status, bytesRead, startedAt, nowFn);
      }

      bytesRead += chunk.byteLength;
      chunks.push(chunk);
    }

    const combined = new Uint8Array(bytesRead);
    let offset = 0;
    for (const part of chunks) {
      combined.set(part, offset);
      offset += part.byteLength;
    }

    let payload;
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(combined);
      payload = JSON.parse(text);
    } catch {
      return makeFetchFailure("invalid_json", modelsUrl, status, bytesRead, startedAt, nowFn);
    }

    const payloadCheck = validateModelsPayload(payload);
    if (!payloadCheck.ok) {
      return makeFetchFailure(payloadCheck.reason, modelsUrl, status, bytesRead, startedAt, nowFn);
    }

    const observation = makeObservation({
      ok: true,
      reason: "ok",
      endpoint: modelsUrl,
      status: 200,
      recordCount: payloadCheck.modelIds.length,
      bytesRead,
      startedAt,
      nowFn,
    });
    return Object.freeze({
      ok: true,
      reason: "ok",
      endpoint: modelsUrl,
      status: 200,
      modelIds: payloadCheck.modelIds,
      observation,
    });
  } catch {
    if (abortKind === "timeout") {
      return makeFetchFailure("timeout", modelsUrl, status, bytesRead, startedAt, nowFn);
    }
    if (abortKind === "aborted") {
      return makeFetchFailure("aborted", modelsUrl, status, bytesRead, startedAt, nowFn);
    }
    abortInternal();
    return makeFetchFailure("network_error", modelsUrl, status, bytesRead, startedAt, nowFn);
  } finally {
    settled = true;
    clearTimeoutFn(timerId);
    if (signal) {
      signal.removeEventListener("abort", onCallerAbort);
    }
    controller.signal.removeEventListener("abort", onControllerAbort);
    if (streamConsumed && reader) {
      try {
        reader.releaseLock();
      } catch {
        // Ignore lock release errors.
      }
    } else {
      cancelStream();
    }
  }
}

export function createApertureAvailabilityClient(defaults = {}) {
  const defaultsValid = isPlainObject(defaults) && hasOnlyAllowedKeys(defaults, ALLOWED_CLIENT_DEFAULTS);
  const frozenDefaults = defaultsValid ? Object.freeze({ ...defaults }) : null;
  let lastObservation = null;

  async function fetchModels(options = {}) {
    if (!defaultsValid || !isPlainObject(options) || !hasOnlyAllowedKeys(options, ALLOWED_FETCH_OPTIONS)) {
      const nowFn = typeof options?.now === "function"
        ? options.now
        : typeof frozenDefaults?.now === "function"
          ? frozenDefaults.now
          : Date.now;
      const startedAt = readClock(nowFn);
      const result = makeFetchFailure("unsupported_option", null, null, 0, startedAt, nowFn);
      lastObservation = result.observation;
      return result;
    }

    const merged = { ...frozenDefaults };
    for (const [key, value] of Object.entries(options)) {
      if (value !== undefined) {
        merged[key] = value;
      }
    }
    const result = await fetchApertureModels(merged);
    // Diagnostic history only: observation omits model IDs and never authorizes
    // subsequent decisions or acts as a TTL cache.
    lastObservation = result.observation;
    return result;
  }

  async function resolveRoleModel(input) {
    if (!defaultsValid || !isPlainObject(input) || !hasOnlyAllowedKeys(input, ALLOWED_RESOLVE_OPTIONS)) {
      return Object.freeze({
        ...makeSelectionResult({ ok: false, reason: "unsupported_option" }),
        discoveryReason: null,
        observation: null,
      });
    }

    const precheck = validateRoleAndRegistry(input);
    if (!precheck.ok) {
      return Object.freeze({
        ...precheck.result,
        discoveryReason: null,
        observation: null,
      });
    }

    const fetchOptions = {};
    for (const key of ALLOWED_FETCH_OPTIONS) {
      if (Object.hasOwn(input, key)) {
        fetchOptions[key] = input[key];
      }
    }

    const fresh = await fetchModels(fetchOptions);
    if (!fresh.ok) {
      const topReason =
        fresh.reason === "unsupported_option" || fresh.reason === "invalid_endpoint"
          ? fresh.reason
          : "discovery_unavailable";
      return Object.freeze({
        ...makeSelectionResult({
          ok: false,
          reason: topReason,
          role: precheck.role,
          preferredModel: precheck.preferredModel,
          approvedChain: precheck.approvedChain,
        }),
        discoveryReason: fresh.reason,
        observation: fresh.observation,
      });
    }

    const selection = selectFromValidatedInputs({
      ...precheck,
      discoveredSet: new Set(fresh.modelIds),
    });
    return Object.freeze({
      ...selection,
      discoveryReason: fresh.reason,
      observation: fresh.observation,
    });
  }

  return Object.freeze({
    fetchModels,
    resolveRoleModel,
    getLastObservation() {
      return lastObservation;
    },
    clearLastObservation() {
      lastObservation = null;
    },
  });
}
