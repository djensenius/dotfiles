#!/usr/bin/env node
import { lstatSync, readFileSync, realpathSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { AI } from "@opencode/ai";
import { openai } from "@opencode/ai/providers";

export const POLICY = Object.freeze({
  baseURL: "http://ai/v1",
  route: "POST http://ai/v1/decisions",
  model: "gpt-6-luna",
  sdk: "@opencode/ai@2.6.6",
  maxSummaryBytes: 4096,
  deadlineMs: 10_000,
  sumTolerance: 1e-6,
  caveat: "Advisory only; manual @opencode/ai SDK helper (not an OpenCode host plugin). Best-effort personal/work checks are not an OS or DLP guarantee.",
});

export const ROLES = Object.freeze(["scout", "planner", "worker", "reviewer"]);

export const QUESTIONS = Object.freeze([
  Object.freeze({
    name: "route",
    type: "choice",
    instructions: "Choose the single most appropriate next delegated role for the task summary. Judge only the stated work and available research, plan, or diff.",
    choices: Object.freeze([
      Object.freeze({ value: "scout", description: "Read-only local reconnaissance to locate relevant code/tests and clarify facts before planning or implementation." }),
      Object.freeze({ value: "planner", description: "Turn researched requirements into a bounded ordered plan with testable acceptance criteria before implementation." }),
      Object.freeze({ value: "worker", description: "Implement a bounded authorized change after research and a plan are available." }),
      Object.freeze({ value: "reviewer", description: "Read-only review of an existing diff/branch against a stated specification and test evidence." }),
    ]),
  }),
  Object.freeze({
    name: "delegation_useful",
    type: "predicate",
    instructions: "Does this task summary warrant delegating meaningful scoped work to scout, planner, worker, or reviewer rather than handling a trivial lookup or question directly?",
    criteria: Object.freeze({
      true: "Meaningful bounded work clearly matching scout, planner, worker, or reviewer.",
      false: "Trivial lookup/question or work outside those four roles.",
    }),
  }),
]);

const PROFILE_ENV_VARS = Object.freeze(["DOTFILES_PROFILE", "AI_PROFILE", "PI_PROFILE", "OPENCODE_PROFILE"]);
const WORK_FLAG_ENV_VARS = Object.freeze(["WORK_CONTEXT", "IS_WORK", "CODESPACES"]);
const WORK_PATH_ENV_VARS = Object.freeze([
  "PI_CODING_AGENT_DIR", "COPILOT_HOME", "CLAUDE_CONFIG_DIR",
  "OPENCODE_CONFIG_DIR", "OPENCODE_HOME", "XDG_CONFIG_HOME", "RAILS_ROOT",
]);
const WORK_TOKEN_RE = /(?:^|[/\\._-])work(?:$|[/\\._-])/i;
const WORK_DIR_SEGMENTS = new Set(["work", "workspaces", "pi-work", ".pi-work"]);
const TRUTHY = new Set(["1", "true", "yes"]);
const PROFILE_SELECTION_MAX_BYTES = 64 * 1024;

const isRecord = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isUnit = (v) => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1;
const hasWorkDirSegment = (v) => v.split(/[/\\]+/u).some((segment) => WORK_DIR_SEGMENTS.has(segment.toLowerCase()));
const baseEnvelope = () => ({ advisory: true, route: POLICY.route, model: POLICY.model, sdk: POLICY.sdk, caveat: POLICY.caveat });
const fail = (reason) => ({ ok: false, reason, ...baseEnvelope() });

export function isValidSummary(summary) {
  return typeof summary === "string" && summary.trim().length > 0 &&
    Buffer.byteLength(summary, "utf8") <= POLICY.maxSummaryBytes;
}

export function resolveBaseURL(baseURL) {
  if (baseURL === undefined || baseURL === POLICY.baseURL) return POLICY.baseURL;
  if (typeof baseURL !== "string") return null;
  let parsed;
  try { parsed = new URL(baseURL); } catch { return null; }
  if (parsed.protocol !== "http:" || parsed.hostname !== "127.0.0.1" || !parsed.port ||
      parsed.pathname !== "/v1" || parsed.search || parsed.hash || parsed.username || parsed.password) {
    return null;
  }
  return `${parsed.origin}/v1`;
}

function hasBlockedProfileSelection(env) {
  const home = typeof env?.HOME === "string" ? env.HOME.trim() : "";
  if (home === "") return false;
  let realHome;
  try { realHome = realpathSync(home); }
  catch (error) { return error?.code !== "ENOENT"; }
  let homeStat;
  try { homeStat = lstatSync(realHome); }
  catch { return true; }
  if (!homeStat.isDirectory()) return true;
  for (const dir of [join(realHome, ".pi"), join(realHome, ".pi", "profiles")]) {
    let dirStat;
    try { dirStat = lstatSync(dir); }
    catch (error) { return error?.code !== "ENOENT"; }
    if (dirStat.isSymbolicLink() || !dirStat.isDirectory()) return true;
  }
  const selectionPath = join(realHome, ".pi", "profiles", "selection.json");
  let stat;
  try { stat = lstatSync(selectionPath); }
  catch (error) { return error?.code !== "ENOENT"; }
  if (stat.isSymbolicLink() || !stat.isFile() || stat.size > PROFILE_SELECTION_MAX_BYTES) return true;
  try {
    const parsed = JSON.parse(readFileSync(selectionPath, "utf8"));
    return !isRecord(parsed) || parsed.schemaVersion !== 1 || parsed.selectedProfile !== "personal";
  } catch { return true; }
}

// Best-effort refusal on known work signals; not an OS, sandbox, or DLP guarantee.
export function detectWorkSignals({ env = process.env, cwd = "" } = {}) {
  if (isRecord(env)) {
    for (const key of PROFILE_ENV_VARS) {
      const value = typeof env[key] === "string" ? env[key].trim().toLowerCase() : "";
      if (value !== "" && value !== "personal") return true;
    }
    for (const key of WORK_FLAG_ENV_VARS) {
      if (TRUTHY.has(typeof env[key] === "string" ? env[key].trim().toLowerCase() : "")) return true;
    }
    if (typeof env.GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN === "string" &&
        env.GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN.trim() !== "") return true;
    for (const key of WORK_PATH_ENV_VARS) {
      const value = typeof env[key] === "string" ? env[key].trim() : "";
      if (value !== "" && (WORK_TOKEN_RE.test(value) || hasWorkDirSegment(value))) return true;
    }
    if (hasBlockedProfileSelection(env)) return true;
  }
  const dir = typeof cwd === "string" ? cwd.trim() : "";
  return dir !== "" && hasWorkDirSegment(dir);
}

export function parseCliArgs(argv) {
  if (!Array.isArray(argv)) return { ok: false, reason: "invalid_input" };
  let personal = false;
  let send = false;
  let summary;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (typeof arg !== "string") return { ok: false, reason: "invalid_input" };
    if (arg === "--work" || arg.startsWith("--work=")) return { ok: false, reason: "work_context_refused" };
    if (arg === "--personal") {
      if (personal) return { ok: false, reason: "invalid_input" };
      personal = true;
    } else if (arg === "--send") {
      if (send) return { ok: false, reason: "invalid_input" };
      send = true;
    } else if (arg === "--summary") {
      if (summary !== undefined || i + 1 >= argv.length) return { ok: false, reason: "invalid_input" };
      const value = argv[++i];
      if (typeof value !== "string" || value.startsWith("--")) return { ok: false, reason: "invalid_input" };
      summary = value;
    } else {
      return { ok: false, reason: "invalid_input" };
    }
  }
  if (!personal || !send) return { ok: false, reason: "missing_consent" };
  if (!isValidSummary(summary)) return { ok: false, reason: "invalid_input" };
  return { ok: true, personal, send, summary };
}

function hasExpectedOpenAIModel(response) {
  return isRecord(response) &&
    Object.hasOwn(response, "native") &&
    isRecord(response.native) &&
    Object.hasOwn(response.native, "openai") &&
    isRecord(response.native.openai) &&
    Object.hasOwn(response.native.openai, "model") &&
    response.native.openai.model === POLICY.model;
}

export function validateDecisionResponse(response) {
  if (!hasExpectedOpenAIModel(response) || !Array.isArray(response.answers) || response.answers.length !== 2) {
    return fail("invalid_response");
  }
  const route = response.answers.find((item) => isRecord(item) && item.name === "route");
  const useful = response.answers.find((item) => isRecord(item) && item.name === "delegation_useful");
  if (!route || !useful) return fail("invalid_response");
  if (route.type === "error" || useful.type === "error") return fail("provider_refusal");
  if (route.type !== "choice" || !ROLES.includes(route.choice) || !isUnit(route.confidence) ||
      !Array.isArray(route.probabilities) || route.probabilities.length !== ROLES.length) {
    return fail("invalid_response");
  }
  const probabilities = {};
  let sum = 0;
  for (const entry of route.probabilities) {
    if (!isRecord(entry) || !ROLES.includes(entry.value) || Object.hasOwn(probabilities, entry.value) || !isUnit(entry.probability)) {
      return fail("invalid_response");
    }
    probabilities[entry.value] = entry.probability;
    sum += entry.probability;
  }
  if (Object.keys(probabilities).length !== ROLES.length || Math.abs(sum - 1) > POLICY.sumTolerance ||
      !ROLES.every((role) => probabilities[role] <= probabilities[route.choice])) {
    return fail("invalid_response");
  }
  if (useful.type !== "predicate" || !isUnit(useful.probability)) return fail("invalid_response");
  return {
    ok: true,
    ...baseEnvelope(),
    answers: {
      route: { choice: route.choice, confidence: route.confidence, probabilities },
      delegation_useful: { probability: useful.probability },
    },
  };
}

export function createDecisionModel(baseURL = POLICY.baseURL) {
  const resolved = resolveBaseURL(baseURL);
  if (resolved === null) throw new Error("invalid_base_url");
  // apiKey: false suppresses ambient OPENAI_API_KEY and sends no Authorization header.
  return openai({ baseURL: resolved, apiKey: false }).decision(POLICY.model);
}

function resolveDefaultCwd() {
  try { return process.cwd(); } catch { return null; }
}

export async function adviseDelegation({
  personal = false, send = false, summary,
  env = process.env, cwd,
  baseURL, fetch: fetchImpl, signal, deadlineMs = POLICY.deadlineMs,
} = {}) {
  const effectiveCwd = cwd === undefined ? resolveDefaultCwd() : cwd;
  if (effectiveCwd === null || detectWorkSignals({ env, cwd: effectiveCwd })) return fail("work_context_refused");
  if (personal !== true || send !== true) return fail("missing_consent");
  if (!isValidSummary(summary)) return fail("invalid_input");
  const resolvedBaseURL = resolveBaseURL(baseURL);
  if (resolvedBaseURL === null || typeof deadlineMs !== "number" ||
      !Number.isFinite(deadlineMs) || deadlineMs <= 0 || deadlineMs > POLICY.deadlineMs) {
    return fail("invalid_input");
  }
  if (signal?.aborted) return fail("timeout");

  const baseFetch = fetchImpl ?? globalThis.fetch;
  const safeFetch = (input, init) => baseFetch(input, { ...init, redirect: "error" });
  const client = AI.make({ fetch: safeFetch });
  const controller = new AbortController();
  const onAbort = () => controller.abort(signal.reason);
  signal?.addEventListener("abort", onAbort, { once: true });
  if (signal?.aborted) controller.abort(signal.reason);
  const timer = setTimeout(() => controller.abort(new Error("timeout")), deadlineMs);

  try {
    const response = await client.decision.generate({
      model: createDecisionModel(resolvedBaseURL),
      input: [{ type: "text", text: summary }],
      questions: QUESTIONS,
      http: { timeout: deadlineMs },
    }, { signal: controller.signal });
    return validateDecisionResponse(response);
  } catch (error) {
    if (controller.signal.aborted || error?.reason?._tag === "Timeout") return fail("timeout");
    if (error?.reason?._tag === "InvalidOutput") return fail("invalid_response");
    return fail("request_failed");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
    await client.dispose().catch(() => {});
  }
}

export async function runCli(argv, options = {}) {
  const parsed = parseCliArgs(argv);
  if (!parsed.ok) return { exitCode: 1, output: fail(parsed.reason) };
  const output = await adviseDelegation({ ...options, ...parsed });
  return { exitCode: output.ok ? 0 : 1, output };
}

let executable = false;
try {
  executable = process.argv[1] !== undefined && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url);
} catch { /* Importing needs no executable path. */ }

if (executable) {
  const { exitCode, output } = await runCli(process.argv.slice(2));
  process.stdout.write(`${JSON.stringify(output)}\n`);
  process.exitCode = exitCode;
}
