// Bounded Aperture availability core for Task A (#582).
//
// Scope and honest boundaries:
// - Pure exact-ID model selection over the owner-approved same-provider
//   `aperture-anthropic` fallback chains (`main`, `worker`, `researcher`).
//   `selectRoleModel` is pure: callers own the freshness of `discoveredModels`
//   (or use `resolveRoleModel`, which performs a fresh metadata fetch per call).
// - Single-shot, uncached `GET http://ai/v1/models` metadata client with strict
//   endpoint, option, size, record, schema, deadline, and cancellation limits.
// - Caller responsibilities: Pi model-scope checks, thinking-level ceilings,
//   explicit per-call model pins, project trust, and Pi extension/hook wiring.
// - A point-in-time `GET /v1/models` listing cannot bind a subsequent
//   generation call to the same backend instance or prove generation quota or
//   access, and provides no guarantees for an unknown or untrusted runtime.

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

const REQUEST_HEADERS = Object.freeze({ Accept: "application/json" });
const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F-\u009F]/u;
const ALLOWED_FETCH_OPTIONS = new Set(["baseUrl", "signal", "deadlineMs", "fetch"]);
const ALLOWED_SELECT_OPTIONS = new Set(["role", "configuredModels", "discoveredModels", "provider", "configuredRoleModel"]);

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function hasOnlyAllowedKeys(obj, allowed) {
  return Reflect.ownKeys(obj).every((key) => typeof key === "string" && allowed.has(key));
}

function exceedsContentLengthLimit(headers) {
  const raw = typeof headers?.get === "function" ? headers.get("content-length") : null;
  if (raw === null || raw === undefined) return false;
  const limit = BigInt(METADATA_LIMITS.maxBodyBytes);
  return String(raw)
    .split(",")
    .some((part) => {
      const token = part.trim();
      return /^\d+$/u.test(token) && BigInt(token) > limit;
    });
}

function extractConfiguredModelSet(configuredModels) {
  if (!Array.isArray(configuredModels)) return null;
  const configuredSet = new Set();
  for (const entry of configuredModels) {
    if (
      entry === null ||
      typeof entry !== "object" ||
      Array.isArray(entry) ||
      !Object.hasOwn(entry, "provider") ||
      !Object.hasOwn(entry, "id") ||
      typeof entry.provider !== "string" ||
      typeof entry.id !== "string"
    ) {
      return null;
    }
    if (entry.provider === APERTURE_PROVIDER) {
      if (!isValidModelId(entry.id)) return null;
      configuredSet.add(entry.id);
    }
  }
  return configuredSet;
}

function extractDiscoveredModelSet(discoveredModels) {
  if (!Array.isArray(discoveredModels) || discoveredModels.length > METADATA_LIMITS.maxRecords) {
    return null;
  }
  const discoveredSet = new Set();
  for (const id of discoveredModels) {
    if (!isValidModelId(id) || discoveredSet.has(id)) return null;
    discoveredSet.add(id);
  }
  return discoveredSet;
}

function selectionResult(
  ok,
  reason,
  { role = null, selectedModel = null, preferredModel = null, fallbackUsed = false, approvedChain = null } = {},
) {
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
  if (provider !== APERTURE_PROVIDER) return { ok: false, result: selectionResult(false, "unsupported_provider") };
  if (!isApprovedRole(role)) return { ok: false, result: selectionResult(false, "role_not_routable") };
  const approvedChain = APPROVED_ROLE_CHAINS[role];
  const preferredModel = approvedChain[0];
  const meta = { role, preferredModel, approvedChain };
  const configuredSet = extractConfiguredModelSet(configuredModels);
  if (configuredSet === null) return { ok: false, result: selectionResult(false, "invalid_configured_registry", meta) };
  if ((configuredRoleModel !== undefined && configuredRoleModel !== preferredModel) || !configuredSet.has(preferredModel)) {
    return { ok: false, result: selectionResult(false, "configured_registry_drift", meta) };
  }
  return { ok: true, role, approvedChain, preferredModel, configuredSet };
}

function selectFromValidated({ role, approvedChain, preferredModel, configuredSet, discoveredSet }) {
  const meta = { role, preferredModel, approvedChain };
  if (discoveredSet.has(preferredModel)) {
    return selectionResult(true, "preferred_available", { ...meta, selectedModel: preferredModel });
  }
  let advertisedUnconfiguredFallback = false;
  for (let i = 1; i < approvedChain.length; i += 1) {
    const candidate = approvedChain[i];
    if (discoveredSet.has(candidate)) {
      if (configuredSet.has(candidate)) {
        return selectionResult(true, "fallback_available", { ...meta, selectedModel: candidate, fallbackUsed: true });
      }
      advertisedUnconfiguredFallback = true;
    }
  }
  return selectionResult(false, advertisedUnconfiguredFallback ? "fallback_not_configured" : "no_approved_model_advertised", meta);
}

function validateFetchOptions(options) {
  if (options !== undefined && !isPlainObject(options)) return { ok: false, reason: "unsupported_option" };
  const opts = options ?? {};
  if (!hasOnlyAllowedKeys(opts, ALLOWED_FETCH_OPTIONS)) return { ok: false, reason: "unsupported_option" };
  const baseCheck = validateApertureBaseUrl(opts.baseUrl);
  if (!baseCheck.ok) return { ok: false, reason: "invalid_endpoint" };
  const deadlineMs = opts.deadlineMs ?? METADATA_LIMITS.deadlineMs;
  if (typeof deadlineMs !== "number" || !Number.isFinite(deadlineMs) || deadlineMs <= 0 || deadlineMs > METADATA_LIMITS.deadlineMs) {
    return { ok: false, reason: "unsupported_option" };
  }
  if (opts.signal !== undefined && !(opts.signal instanceof AbortSignal)) return { ok: false, reason: "unsupported_option" };
  const fetchImpl = opts.fetch ?? globalThis.fetch;
  if (typeof fetchImpl !== "function") return { ok: false, reason: "unsupported_option" };
  return { ok: true, modelsUrl: baseCheck.modelsUrl, deadlineMs, signal: opts.signal, fetchImpl };
}

function cancelStreamResource(resource) {
  if (!resource || typeof resource.cancel !== "function") return;
  try {
    void Promise.resolve(resource.cancel()).catch(() => {});
  } catch {
    // Ignore uncooperative stream cancellation errors.
  }
}

function raceAbort(promise, sig) {
  if (sig.aborted) {
    promise.catch(() => {});
    return Promise.reject(new Error("aborted"));
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(new Error("aborted"));
    sig.addEventListener("abort", onAbort, { once: true });
    promise.then(
      (value) => {
        sig.removeEventListener("abort", onAbort);
        resolve(value);
      },
      (err) => {
        sig.removeEventListener("abort", onAbort);
        reject(err);
      },
    );
  });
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
  if (baseUrl !== APERTURE_BASE_URL && baseUrl !== `${APERTURE_BASE_URL}/`) {
    return Object.freeze({ ok: false, reason: "invalid_endpoint" });
  }
  return Object.freeze({ ok: true, baseUrl: APERTURE_BASE_URL, modelsUrl: APERTURE_MODELS_URL });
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
    if (!isPlainObject(row)) return Object.freeze({ ok: false, reason: "invalid_row" });
    if (!Object.hasOwn(row, "id") || !isValidModelId(row.id)) {
      return Object.freeze({ ok: false, reason: "invalid_model_id" });
    }
    if (seen.has(row.id)) return Object.freeze({ ok: false, reason: "duplicate_model_id" });
    seen.add(row.id);
    modelIds.push(row.id);
  }
  return Object.freeze({ ok: true, modelIds: Object.freeze(modelIds) });
}

export function selectRoleModel(input) {
  if (!isPlainObject(input) || !hasOnlyAllowedKeys(input, ALLOWED_SELECT_OPTIONS)) {
    return selectionResult(false, "unsupported_option");
  }
  const precheck = validateRoleAndRegistry(input);
  if (!precheck.ok) return precheck.result;
  const discoveredSet = extractDiscoveredModelSet(input.discoveredModels);
  if (discoveredSet === null) {
    return selectionResult(false, "invalid_discovered_catalog", {
      role: precheck.role,
      preferredModel: precheck.preferredModel,
      approvedChain: precheck.approvedChain,
    });
  }
  return selectFromValidated({ ...precheck, discoveredSet });
}

export async function fetchApertureModels(options = {}) {
  const startedAt = Date.now();
  const validated = validateFetchOptions(options);
  const endpoint = validated.ok ? validated.modelsUrl : null;
  let status = null;
  let bytesRead = 0;
  let internal = null;

  const observe = (ok, reason, recordCount = null) => {
    const finishedAt = Date.now();
    return Object.freeze({
      ok,
      reason,
      endpoint,
      status,
      recordCount,
      bytesRead,
      durationMs: Math.max(0, Math.round(finishedAt - startedAt)),
      observedAt: new Date(finishedAt).toISOString(),
    });
  };

  const fail = (reason, abort = false) => {
    if (abort && internal && !internal.signal.aborted) internal.abort();
    return Object.freeze({ ok: false, reason, endpoint, status, modelIds: null, observation: observe(false, reason) });
  };

  if (!validated.ok) return fail(validated.reason);
  const { modelsUrl, deadlineMs, signal, fetchImpl } = validated;
  if (signal?.aborted) return fail("aborted");

  internal = new AbortController();
  const sig = signal ? AbortSignal.any([internal.signal, signal]) : internal.signal;
  let timedOut = false;
  const timer = setTimeout(() => {
    if (!sig.aborted) {
      timedOut = true;
      internal.abort();
    }
  }, deadlineMs);

  const abortReason = () => (timedOut ? "timeout" : signal?.aborted ? "aborted" : null);
  let settled = false;
  let responseBody = null;
  let lateBody = null;
  let reader = null;
  let streamConsumed = false;

  try {
    let fetchPromise;
    try {
      fetchPromise = Promise.resolve(
        fetchImpl(modelsUrl, {
          method: "GET",
          headers: REQUEST_HEADERS,
          credentials: "omit",
          redirect: "error",
          cache: "no-store",
          signal: sig,
        }),
      );
    } catch (err) {
      fetchPromise = Promise.reject(err);
    }
    fetchPromise
      .then(
        (res) => {
          const body = res && typeof res === "object" ? res.body ?? null : null;
          if (!body) return;
          if (settled && !streamConsumed && !responseBody) cancelStreamResource(body);
          else if (!responseBody) lateBody = body;
        },
        () => {},
      )
      .catch(() => {});

    const response = await raceAbort(fetchPromise, sig);
    responseBody = response && typeof response === "object" ? response.body ?? null : null;
    if (abortReason()) return fail(abortReason());
    if (!response || typeof response !== "object" || typeof response.status !== "number") {
      return fail("invalid_response", true);
    }

    status = response.status;
    // Per Fetch spec, synthetic Response objects have response.url === ""; real HTTP responses report their final URL.
    const urlMismatch = response.url !== undefined && response.url !== "" && response.url !== modelsUrl;
    if (response.type === "opaqueredirect" || response.redirected === true || urlMismatch || (status >= 300 && status < 400)) {
      if (status === 0) status = null;
      return fail("redirect_blocked", true);
    }
    if (status !== 200) return fail("http_status", true);
    if (exceedsContentLengthLimit(response.headers)) return fail("body_too_large", true);
    if (!responseBody) return fail("invalid_json", true);
    if (typeof responseBody.getReader !== "function") return fail("body_read_error", true);
    try {
      reader = responseBody.getReader();
    } catch {
      return fail("body_read_error", true);
    }

    const chunks = [];
    while (true) {
      if (abortReason()) return fail(abortReason());
      let step;
      try {
        step = await raceAbort(Promise.resolve().then(() => reader.read()), sig);
      } catch {
        const cause = abortReason();
        return fail(cause ?? "body_read_error", !cause);
      }
      if (abortReason()) return fail(abortReason());
      if (!step || typeof step !== "object") return fail("body_read_error", true);
      if (step.done) {
        streamConsumed = true;
        break;
      }
      const chunk = step.value;
      if (!(chunk instanceof Uint8Array)) return fail("body_read_error", true);
      if (bytesRead + chunk.byteLength > METADATA_LIMITS.maxBodyBytes) return fail("body_too_large", true);
      bytesRead += chunk.byteLength;
      chunks.push(chunk);
    }

    let payload;
    try {
      payload = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks, bytesRead)));
    } catch {
      return fail("invalid_json");
    }

    const payloadCheck = validateModelsPayload(payload);
    if (!payloadCheck.ok) return fail(payloadCheck.reason);

    return Object.freeze({
      ok: true,
      reason: "ok",
      endpoint: modelsUrl,
      status: 200,
      modelIds: payloadCheck.modelIds,
      observation: observe(true, "ok", payloadCheck.modelIds.length),
    });
  } catch {
    const cause = abortReason();
    return fail(cause ?? "network_error", !cause);
  } finally {
    settled = true;
    clearTimeout(timer);
    if (streamConsumed && reader) {
      try {
        reader.releaseLock();
      } catch {
        // Ignore lock release errors.
      }
    } else if (reader) {
      cancelStreamResource(reader);
    } else {
      cancelStreamResource(responseBody ?? lateBody);
    }
  }
}

export async function resolveRoleModel(input) {
  const wrap = (sel, discoveryReason = null, observation = null) =>
    Object.freeze({ ...sel, discoveryReason, observation });

  if (!isPlainObject(input)) return wrap(selectionResult(false, "unsupported_option"));

  const fetchOptions = {};
  for (const key of Reflect.ownKeys(input)) {
    if (typeof key !== "string") return wrap(selectionResult(false, "unsupported_option"));
    if (ALLOWED_FETCH_OPTIONS.has(key)) fetchOptions[key] = input[key];
    else if (!ALLOWED_SELECT_OPTIONS.has(key) || key === "discoveredModels") {
      return wrap(selectionResult(false, "unsupported_option"));
    }
  }

  const precheck = validateRoleAndRegistry(input);
  if (!precheck.ok) return wrap(precheck.result);

  const fresh = await fetchApertureModels(fetchOptions);
  if (!fresh.ok) {
    const reason =
      fresh.reason === "unsupported_option" || fresh.reason === "invalid_endpoint"
        ? fresh.reason
        : "discovery_unavailable";
    return wrap(
      selectionResult(false, reason, {
        role: precheck.role,
        preferredModel: precheck.preferredModel,
        approvedChain: precheck.approvedChain,
      }),
      fresh.reason,
      fresh.observation,
    );
  }

  const selection = selectFromValidated({ ...precheck, discoveredSet: new Set(fresh.modelIds) });
  return wrap(selection, fresh.reason, fresh.observation);
}
