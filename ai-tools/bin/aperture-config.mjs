#!/usr/bin/env node
import { lstatSync, statSync, readFileSync, mkdirSync, openSync, writeFileSync, closeSync, fchmodSync, fsyncSync, renameSync, unlinkSync } from "node:fs";
import { dirname, resolve, join, basename } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";
import { isDeepStrictEqual } from "node:util";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const pi = resolve(process.env.PI_CODING_AGENT_DIR || join(process.env.HOME, ".pi/agent"));
const claude = resolve(process.env.CLAUDE_CONFIG_DIR || join(process.env.HOME, ".claude"));
const settingsPath = join(pi, "settings.json");
const modelsPath = join(pi, "models.json");
const claudePath = join(claude, "settings.json");
const provider = "aperture-anthropic";
const defaultModelId = "openai/gpt-6.2-sol";
const assignments = {
  scout: "openai/gpt-6-luna",
  researcher: "google/gemini-4-neon",
  worker: "google/gemini-4-neon",
  reviewer: "anthropic/claude-opus-5.5",
  oracle: "openai/gpt-6.2-astra",
};
const councilAssignments = {
  "council-claude": "anthropic/claude-opus-5.5",
  "council-gemini": "google/gemini-4-argon",
  "council-gpt": defaultModelId,
};
// Exact routes written or recommended by earlier versions of this script.
// They are migrated to the current targets; any other value stays a conflict.
const previouslyManagedDefaultModel = "openai/gpt-6.1-sol";
const previouslyManagedRoles = {
  researcher: "google/gemini-4-argon",
  worker: "anthropic/claude-sonnet-5.5",
  "council-gpt": "openai/gpt-6.1-sol",
};
const defaults = JSON.parse(readFileSync(join(root, "ai-tools/settings.json"), "utf8"));
// Curated Pi catalog. openai/gpt-6.1-sol and anthropic/claude-sonnet-5.5 stay
// selectable for rollback; Neon-fast is excluded and Opus 5.6 is not advertised.
const ids = [
  defaultModelId,
  "openai/gpt-6.1-sol",
  "openai/gpt-6-luna",
  "google/gemini-4-neon",
  "google/gemini-4-argon",
  "anthropic/claude-sonnet-5.6",
  "anthropic/claude-sonnet-5.5",
  "anthropic/claude-opus-5.5",
  "openai/gpt-6.2-astra",
];
// Locally curated metadata for models absent from linux/pi-aperture-models.json
// (which stays unchanged). Context, maxTokens, input/output pricing, and mandatory
// efforts for anthropic/claude-sonnet-5.6 were verified against GET http://ai/v1/models
// on 2026-12-21; image input, cacheRead (0.1), cacheWrite (2.5 for 5-min TTL;
// upstream 1-hour TTL is $4/MTok), and adaptive/temperature compat flags come from
// primary Anthropic documentation and are not reported by the gateway.
const curatedModels = {
  "anthropic/claude-sonnet-5.6": {
    id: "anthropic/claude-sonnet-5.6",
    input: ["text", "image"],
    cost: { input: 2, output: 10, cacheRead: 0.1, cacheWrite: 2.5 },
    contextWindow: 1000000,
    maxTokens: 128000,
  },
};
// Fields verified against GET /v1/models on 2026-12-19, applied over the shared
// linux catalog (which stays unchanged). The endpoint reports no image-input or
// cache-price fields; those catalog values are retained and are not live-verified.
const liveMetadata = {
  "google/gemini-4-argon": { contextWindow: 1048576, maxTokens: 65536 },
  "google/gemini-4-neon": { contextWindow: 1048576, maxTokens: 65536 },
};
// Reasoning is mandatory for every model except GPT-6 Luna. Hiding off/minimal leaves
// low..high; Gemini's live maximum is high, so xhigh/max stay unmapped (unavailable).
// xhigh/max are mapped only for Claude, whose Messages thinking is native.
const reasoningMetadata = {
  "openai/gpt-6.2-sol": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
  "openai/gpt-6.1-sol": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
  "openai/gpt-6-luna": { reasoning: true, thinkingLevelMap: { minimal: null } },
  "google/gemini-4-neon": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
  "google/gemini-4-argon": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
  "anthropic/claude-sonnet-5.6": {
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    compat: { forceAdaptiveThinking: true, supportsTemperature: false },
  },
  "anthropic/claude-sonnet-5.5": {
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    compat: { forceAdaptiveThinking: true, supportsTemperature: false },
  },
  "anthropic/claude-opus-5.5": {
    reasoning: true,
    thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
    compat: { forceAdaptiveThinking: true, supportsTemperature: false },
  },
  "openai/gpt-6.2-astra": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
};
const wantedEnv = {
  ANTHROPIC_BASE_URL: "http://ai",
  ANTHROPIC_AUTH_TOKEN: "-",
  ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
  ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
};
const previouslyManagedClaudeEnv = {
  ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.5",
};
const wantedClaudeModel = "anthropic/claude-opus-5.5";
const snapshots = new Map();

function object(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function safePath(path) {
  for (let current = resolve(path); ; current = dirname(current)) {
    try {
      const st = lstatSync(current);
      if (st.isSymbolicLink()) throw new Error(`Symlink is not supported: ${current}`);
      if (current !== path && !st.isDirectory()) throw new Error(`Not a directory: ${current}`);
      if (current === path && !st.isFile()) throw new Error(`Not a regular file: ${current}`);
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
    if (dirname(current) === current) break;
  }
}
function read(path) {
  const snapshot = capture(path);
  snapshots.set(path, snapshot);
  if (snapshot === null) return {};
  const text = snapshot.text;
  let value;
  try { value = JSON.parse(text); }
  catch { throw new Error(`Invalid JSON in ${path}; resolve it manually`); }
  if (!object(value)) throw new Error(`Expected an object in ${path}`);
  checkDuplicateKeys(text, path);
  return value;
}
function capture(path) {
  safePath(path);
  try {
    const stat = lstatSync(path);
    return { text: readFileSync(path, "utf8"), dev: stat.dev, ino: stat.ino, mode: stat.mode & 0o777 };
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}
function checkDuplicateKeys(text, path) {
  let i = 0;
  const space = () => { while (/\s/.test(text[i] || "") && i < text.length) i++; };
  function string() {
    const start = i++;
    while (i < text.length) {
      if (text[i] === "\\") { i += 2; continue; }
      if (text[i++] === '"') return JSON.parse(text.slice(start, i));
    }
  }
  function value() {
    space();
    if (text[i] === "{") {
      i++;
      const keys = new Set();
      space();
      while (text[i] !== "}") {
        space();
        const key = string();
        if (keys.has(key)) throw new Error(`Duplicate JSON key in ${path}; resolve it manually`);
        keys.add(key);
        space(); i++; value(); space();
        if (text[i] === ",") i++;
        else break;
      }
      i++;
    } else if (text[i] === "[") {
      i++; space();
      while (text[i] !== "]") {
        value(); space();
        if (text[i] === ",") i++;
        else break;
      }
      i++;
    } else if (text[i] === '"') {
      string();
    } else {
      while (i < text.length && !/[\s,\]}]/.test(text[i])) i++;
    }
  }
  value();
}
function verifySnapshots() {
  for (const [path, original] of snapshots) {
    if (!isDeepStrictEqual(capture(path), original)) throw new Error(`${path} changed during configuration; retry`);
  }
}
function ensureObject(parent, key, path) {
  if (!(key in parent)) parent[key] = {};
  if (!object(parent[key])) throw new Error(`Conflicting ${path}`);
  return parent[key];
}
function assign(parent, key, desired, allowed, label) {
  if (key in parent && !allowed.some((value) => isDeepStrictEqual(parent[key], value))) {
    throw new Error(`Conflicting ${label}; resolve it manually`);
  }
  parent[key] = desired;
}
function merge(base, overlay) {
  for (const [key, value] of Object.entries(overlay)) {
    if (!(key in base)) base[key] = structuredClone(value);
    else if (object(value) && object(base[key])) merge(base[key], value);
  }
  return base;
}

function checkSubagentRouting(subagents) {
  const targets = { ...assignments, ...councilAssignments };
  const ordinary = subagents.agentOverrides === undefined ? {} : subagents.agentOverrides;
  const byProvider = subagents.agentOverridesByProvider === undefined ? {} : subagents.agentOverridesByProvider;
  if (!object(ordinary) || !object(byProvider)) throw new Error("Conflicting Pi subagent overrides");
  for (const [name, id] of Object.entries(targets)) {
    const expected = `${provider}/${id}`;
    const accepted = [expected, ...(name in previouslyManagedRoles ? [`${provider}/${previouslyManagedRoles[name]}`] : [])];
    const override = ordinary[name];
    if (override !== undefined && !object(override)) throw new Error(`Conflicting Pi agent ${name} override`);
    if (name in councilAssignments && override && "model" in override && !accepted.includes(override.model)) {
      throw new Error(`Conflicting Pi agentOverrides.${name}.model; resolve it manually`);
    }
    const scoped = byProvider[provider];
    if (scoped !== undefined && !object(scoped)) throw new Error(`Conflicting Pi agentOverridesByProvider.${provider}`);
    const entry = scoped?.[name];
    if (entry !== undefined && !object(entry)) throw new Error(`Conflicting Pi provider override for ${name}`);
    if (entry && "model" in entry && !accepted.includes(entry.model)) {
      throw new Error(`Conflicting Pi agentOverridesByProvider.${provider}.${name}.model; resolve it manually`);
    }
  }

  const scope = subagents.modelScope;
  if (scope === undefined) return;
  const validateRule = (rule, label) => {
    if (!object(rule)) throw new Error(`Invalid Pi ${label}`);
    for (const key of ["enforce", "strict"]) {
      if (key in rule && typeof rule[key] !== "boolean") throw new Error(`Invalid Pi ${label}.${key}`);
    }
    if ("allow" in rule && (!Array.isArray(rule.allow) || rule.allow.some((p) => typeof p !== "string") || !rule.allow.some((p) => p.trim()))) {
      throw new Error(`Invalid Pi ${label}.allow`);
    }
  };
  validateRule(scope, "modelScope");
  if ("agents" in scope && !object(scope.agents)) throw new Error("Invalid Pi modelScope.agents");
  const agentRules = new Map();
  for (const [name, rule] of Object.entries(scope.agents ?? {})) {
    if (!name.trim() || (object(rule) && "agents" in rule)) throw new Error("Invalid Pi modelScope.agents");
    validateRule(rule, `modelScope.agents.${name}`);
    agentRules.set(name.trim(), rule);
  }
  if (scope.enforce === true && !scope.allow && ![...agentRules.values()].some((rule) => rule.allow)) {
    throw new Error("Invalid Pi modelScope: enforcement requires an allow list");
  }
  // Match pi-subagents' scope glob rules; reserved patterns depend on the live session.
  const permits = (rule, model) => rule.allow.some((pattern) => {
    const trimmed = pattern.trim();
    if (!trimmed || trimmed === "inherit" || trimmed === "scoped") return false;
    const escaped = trimmed.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
    return new RegExp(`^${escaped}$`, "i").test(model);
  });
  for (const [name, id] of Object.entries(targets)) {
    const model = `${provider}/${id}`;
    const agentRule = agentRules.get(name);
    for (const [rule, label, enforce, strict] of [
      [scope, "modelScope", scope.enforce, scope.strict],
      [agentRule, `modelScope.agents.${name}`, agentRule?.enforce ?? scope.enforce, agentRule?.strict ?? scope.strict],
    ]) {
      if (rule?.allow && enforce === true && strict === true && !permits(rule, model)) {
        throw new Error(`Pi ${label} may reject the Aperture model for ${name}; resolve it manually`);
      }
    }
  }
}
function stage(path, text, mode) {
  mkdirSync(dirname(path), { recursive: true });
  const scratch = join(dirname(path), `.${basename(path)}.${randomBytes(8).toString("hex")}.tmp`);
  let fd;
  let created = false;
  try {
    fd = openSync(scratch, "wx", mode);
    created = true;
    writeFileSync(fd, text);
    fchmodSync(fd, mode);
    fsyncSync(fd);
    closeSync(fd);
    fd = undefined;
    return scratch;
  } catch (error) {
    if (fd !== undefined) closeSync(fd);
    if (created) {
      try { unlinkSync(scratch); } catch (e) { if (e.code !== "ENOENT") throw e; }
    }
    throw error;
  }
}
function writeAll(entries) {
  const staged = [];
  const applied = [];
  const retained = new Set();
  try {
    for (const [path, value] of entries) {
      const original = snapshots.get(path);
      const text = `${JSON.stringify(value, null, 2)}\n`;
      if (original?.text === text) continue;
      safePath(path);
      const item = { path, original, output: null, backup: null };
      staged.push(item);
      item.output = stage(path, text, original?.mode ?? 0o600);
      item.outputSnapshot = capture(item.output);
      if (original) {
        item.backup = stage(path, original.text, original.mode);
        item.backupSnapshot = capture(item.backup);
      }
    }
    verifySnapshots();
    for (const item of staged) {
      if (!isDeepStrictEqual(capture(item.output), item.outputSnapshot) ||
          (item.backup && !isDeepStrictEqual(capture(item.backup), item.backupSnapshot))) {
        throw new Error(`Staged files for ${item.path} changed during configuration; retry`);
      }
    }
    for (const item of staged) {
      verifySnapshots();
      if (!isDeepStrictEqual(capture(item.output), item.outputSnapshot)) {
        throw new Error(`${item.output} changed during configuration; retry`);
      }
      renameSync(item.output, item.path);
      item.output = null;
      item.expected = item.outputSnapshot;
      applied.push(item);
      snapshots.set(item.path, item.expected);
    }
  } catch (error) {
    const recovery = [];
    for (const item of applied.reverse()) {
      try {
        if (!isDeepStrictEqual(capture(item.path), item.expected)) {
          throw new Error("changed after installation");
        }
        if (item.backup) {
          if (!isDeepStrictEqual(capture(item.backup), item.backupSnapshot)) {
            throw new Error(`backup changed: ${item.backup}`);
          }
          renameSync(item.backup, item.path);
          item.backup = null;
        } else unlinkSync(item.path);
      } catch (rollbackError) {
        if (item.backup) retained.add(item.backup);
        recovery.push(`${item.path} (${rollbackError.message}${item.backup ? `; backup to inspect: ${item.backup}` : "; originally absent"})`);
      }
    }
    if (recovery.length) {
      throw new Error(`${error.message}; manual recovery required for: ${recovery.join("; ")}`);
    }
    throw error;
  } finally {
    for (const item of staged) {
      for (const path of [item.output, item.backup]) {
        if (!path || retained.has(path)) continue;
        try { unlinkSync(path); } catch (error) { if (error.code !== "ENOENT") console.error(`Aperture: could not remove staged file ${path}: ${error.message}`); }
      }
    }
  }
}
function desiredProvider() {
  const catalog = JSON.parse(readFileSync(join(root, "linux/pi-aperture-models.json"), "utf8"));
  const sourceModels = catalog.providers[provider].models;
  const models = ids.map((id) => {
    const source = sourceModels.find((model) => model.id === id) ||
      (id === "anthropic/claude-opus-5.5" && sourceModels.find((model) => model.id === "anthropic/claude-opus-5-5")) ||
      curatedModels[id];
    if (!source) throw new Error(`Missing model metadata for ${id}`);
    return { ...source, id, ...liveMetadata[id], ...reasoningMetadata[id] };
  });
  return { baseUrl: "http://ai", api: "anthropic-messages", apiKey: "not-required", models };
}
function legacyProviders() {
  return JSON.parse(readFileSync(join(root, "ai-tools/aperture-legacy-pi-provider.json"), "utf8")).providerBlocks;
}
function checkEnvironment() {
  if (process.env["not-required"]) throw new Error("Environment overrides the Pi Aperture API key placeholder");
  for (const [key, value] of Object.entries(process.env)) {
    if (!value) continue;
    if (key in wantedEnv && value === wantedEnv[key]) continue;
    if (key === "ANTHROPIC_MODEL" && value === wantedClaudeModel) continue;
    if (key.startsWith("ANTHROPIC_") || /^CLAUDE_CODE_USE_(BEDROCK|VERTEX|FOUNDRY|MANTLE)$/.test(key)) {
      throw new Error(`Environment variable ${key} can override Aperture routing or credentials; unset it`);
    }
  }
}
function sameDirectory(a, b) {
  try {
    const statA = statSync(a, { bigint: true });
    const statB = statSync(b, { bigint: true });
    return statA.dev === statB.dev && statA.ino === statB.ino;
  } catch {
    return false;
  }
}
function checkDistinctSettingsPaths() {
  if (settingsPath === claudePath || sameDirectory(pi, claude)) {
    throw new Error("Pi and Claude settings paths must be different");
  }
}
// Reads and plans only Pi's settings.json and models.json (plus auth.json for the conflict check).
function planPi({ requireActive = false } = {}) {
  checkDistinctSettingsPaths();
  const wantedProvider = desiredProvider();
  checkEnvironment();
  const piSettings = read(settingsPath);
  const piModels = read(modelsPath);
  const piAuth = read(join(pi, "auth.json"));
  if (requireActive && piSettings.defaultProvider !== provider) {
    throw new Error("Aperture is not active for Pi; run the full opt-in install first");
  }
  if ("enabledModels" in piSettings &&
      (!Array.isArray(piSettings.enabledModels) || piSettings.enabledModels.length > 0)) {
    throw new Error("Pi enabledModels may restrict Aperture models; resolve it manually");
  }
  if (provider in piAuth) throw new Error("Pi Aperture auth.json credentials override the configured provider");
  if ("subagents" in piSettings && !object(piSettings.subagents)) throw new Error("Conflicting Pi subagents");
  checkSubagentRouting(piSettings.subagents ?? {});
  const providers = ensureObject(piModels, "providers", "Pi models providers");
  assign(providers, provider, wantedProvider, [...legacyProviders(), wantedProvider], `Pi provider ${provider}`);
  assign(piSettings, "defaultProvider", provider, ["github-copilot", provider], "Pi defaultProvider");
  assign(piSettings, "defaultModel", defaultModelId, [defaults.defaultModel, previouslyManagedDefaultModel, defaultModelId], "Pi defaultModel");
  const subagents = ensureObject(piSettings, "subagents", "Pi subagents");
  const agents = ensureObject(subagents, "agentOverrides", "Pi agentOverrides");
  for (const [agent, id] of Object.entries(assignments)) {
    const config = ensureObject(agents, agent, `Pi agent ${agent}`);
    const allowed = [defaults.subagents.agentOverrides[agent].model, `${provider}/${id}`];
    if (agent in previouslyManagedRoles) allowed.push(`${provider}/${previouslyManagedRoles[agent]}`);
    assign(config, "model", `${provider}/${id}`, allowed, `Pi ${agent} model`);
  }
  // Council profile files may still name an earlier model until their symlink target is updated,
  // and agentOverrides win over profile frontmatter, so pin the target explicitly.
  for (const [agent, id] of Object.entries(councilAssignments)) {
    const config = ensureObject(agents, agent, `Pi agent ${agent}`);
    const allowed = [`${provider}/${id}`];
    if (agent in previouslyManagedRoles) allowed.push(`${provider}/${previouslyManagedRoles[agent]}`);
    assign(config, "model", `${provider}/${id}`, allowed, `Pi ${agent} model`);
  }
  // A provider-scoped pin to a previously managed route would mask the migrated target.
  const scoped = subagents.agentOverridesByProvider?.[provider];
  for (const [agent, id] of Object.entries({ ...assignments, ...councilAssignments })) {
    const entry = scoped?.[agent];
    if (entry && agent in previouslyManagedRoles && entry.model === `${provider}/${previouslyManagedRoles[agent]}`) {
      entry.model = `${provider}/${id}`;
    }
  }
  const normal = structuredClone(defaults);
  delete normal.defaultProvider;
  delete normal.defaultModel;
  delete normal.subagents;
  merge(piSettings, normal);
  return [[modelsPath, piModels], [settingsPath, piSettings]];
}
function planClaude() {
  const claudeSettings = read(claudePath);
  if ("apiKeyHelper" in claudeSettings) throw new Error("Claude apiKeyHelper may override Aperture authentication; back up and remove it from Claude settings before retrying");
  const env = ensureObject(claudeSettings, "env", "Claude env");
  for (const key of Object.keys(env)) {
    if (key in wantedEnv) continue;
    if (key.startsWith("ANTHROPIC_") || /^CLAUDE_CODE_USE_(BEDROCK|VERTEX|FOUNDRY|MANTLE)$/.test(key)) {
      throw new Error(`Claude env ${key} can override Aperture routing or credentials; back up and remove it from Claude settings before retrying`);
    }
  }
  for (const [key, value] of Object.entries(wantedEnv)) {
    const allowed = [value];
    if (key in previouslyManagedClaudeEnv) allowed.push(previouslyManagedClaudeEnv[key]);
    assign(env, key, value, allowed, `Claude env ${key} (back up and remove the old value before retrying)`);
  }
  assign(claudeSettings, "model", wantedClaudeModel, [wantedClaudeModel], "Claude model (back up and remove the old value before retrying)");
  return claudeSettings;
}
function plan() {
  const [models, settings] = planPi();
  return [models, [claudePath, planClaude()], settings];
}
function describe(entries) {
  return entries.map(([path, value]) => {
    const unchanged = snapshots.get(path)?.text === `${JSON.stringify(value, null, 2)}\n`;
    return `${basename(path)}: ${unchanged ? "unchanged" : "would change"}`;
  });
}

try {
  const command = process.argv[2];
  if (command === "active") {
    try {
      const value = JSON.parse(readFileSync(settingsPath, "utf8"));
      console.log(value?.defaultProvider === provider ? "yes" : "no");
    } catch { console.log("no"); }
  } else if (command === "refresh") {
    const value = read(settingsPath);
    const normal = structuredClone(defaults);
    delete normal.defaultProvider;
    delete normal.defaultModel;
    delete normal.subagents;
    merge(value, normal);
    writeAll([[settingsPath, value]]);
    console.log("Aperture Pi routing preserved");
  } else if (command === "check") {
    plan();
  } else if (command === "apply") {
    writeAll(plan());
    console.log("Aperture routing configured for Pi and Claude Code");
  } else if (command === "check-pi") {
    console.log(describe(planPi({ requireActive: true })).join("\n"));
  } else if (command === "apply-pi") {
    writeAll(planPi({ requireActive: true }));
    console.log("Aperture routing configured for Pi only; Claude Code was not read or changed");
  } else {
    throw new Error("usage: aperture-config.mjs check|apply|check-pi|apply-pi|active|refresh");
  }
} catch (error) {
  console.error(`Aperture: ${error.message}`);
  process.exitCode = 1;
}
