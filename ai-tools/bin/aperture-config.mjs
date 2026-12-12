#!/usr/bin/env node
import { lstatSync, readFileSync, mkdirSync, openSync, writeFileSync, closeSync, fchmodSync, fsyncSync, renameSync, unlinkSync } from "node:fs";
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
const assignments = {
  scout: "openai/gpt-6-luna",
  researcher: "google/gemini-4-argon",
  worker: "anthropic/claude-sonnet-5.5",
  reviewer: "anthropic/claude-opus-5.5",
  oracle: "openai/gpt-6.2-astra",
};
const councilAssignments = {
  "council-claude": "anthropic/claude-opus-5.5",
  "council-gemini": "google/gemini-4-argon",
  "council-gpt": "openai/gpt-6.1-sol",
};
const defaults = JSON.parse(readFileSync(join(root, "ai-tools/settings.json"), "utf8"));
const ids = ["openai/gpt-6.1-sol", ...Object.values(assignments)];
const reasoningMetadata = {
  "openai/gpt-6.1-sol": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
  "openai/gpt-6-luna": { reasoning: true, thinkingLevelMap: { minimal: null } },
  "google/gemini-4-argon": { reasoning: true, thinkingLevelMap: { off: null, minimal: null } },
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
const wantedEnv = { ANTHROPIC_BASE_URL: "http://ai", ANTHROPIC_AUTH_TOKEN: "-" };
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
    const override = ordinary[name];
    if (override !== undefined && !object(override)) throw new Error(`Conflicting Pi agent ${name} override`);
    if (name in councilAssignments && override && "model" in override && override.model !== expected) {
      throw new Error(`Conflicting Pi agentOverrides.${name}.model; resolve it manually`);
    }
    const scoped = byProvider[provider];
    if (scoped !== undefined && !object(scoped)) throw new Error(`Conflicting Pi agentOverridesByProvider.${provider}`);
    const entry = scoped?.[name];
    if (entry !== undefined && !object(entry)) throw new Error(`Conflicting Pi provider override for ${name}`);
    if (entry && "model" in entry && entry.model !== expected) {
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
function plan() {
  if (settingsPath === claudePath) throw new Error("Pi and Claude settings paths must be different");
  const catalog = JSON.parse(readFileSync(join(root, "linux/pi-aperture-models.json"), "utf8"));
  const sourceModels = catalog.providers[provider].models;
  const previousModels = ids.map((id) => {
    const source = sourceModels.find((model) => model.id === id) ||
      (id === "anthropic/claude-opus-5.5" && sourceModels.find((model) => model.id === "anthropic/claude-opus-5-5"));
    if (!source) throw new Error(`Missing model metadata for ${id}`);
    return { ...source, id };
  });
  const models = previousModels.map((model) => ({ ...model, ...reasoningMetadata[model.id] }));
  const wantedProvider = { baseUrl: "http://ai", api: "anthropic-messages", apiKey: "not-required", models };
  const previousProvider = { ...wantedProvider, models: previousModels };
  if (process.env["not-required"]) throw new Error("Environment overrides the Pi Aperture API key placeholder");
  for (const [key, value] of Object.entries(process.env)) {
    if (!value) continue;
    if (key in wantedEnv && value === wantedEnv[key]) continue;
    if (key === "ANTHROPIC_MODEL" && value === wantedClaudeModel) continue;
    if (key.startsWith("ANTHROPIC_") || /^CLAUDE_CODE_USE_(BEDROCK|VERTEX|FOUNDRY|MANTLE)$/.test(key)) {
      throw new Error(`Environment variable ${key} can override Aperture routing or credentials; unset it`);
    }
  }
  const piSettings = read(settingsPath);
  const piModels = read(modelsPath);
  const piAuth = read(join(pi, "auth.json"));
  const claudeSettings = read(claudePath);
  if ("enabledModels" in piSettings &&
      (!Array.isArray(piSettings.enabledModels) || piSettings.enabledModels.length > 0)) {
    throw new Error("Pi enabledModels may restrict Aperture models; resolve it manually");
  }
  if (provider in piAuth) throw new Error("Pi Aperture auth.json credentials override the configured provider");
  if ("subagents" in piSettings && !object(piSettings.subagents)) throw new Error("Conflicting Pi subagents");
  checkSubagentRouting(piSettings.subagents ?? {});
  const providers = ensureObject(piModels, "providers", "Pi models providers");
  assign(providers, provider, wantedProvider, [previousProvider, wantedProvider], `Pi provider ${provider}`);
  assign(piSettings, "defaultProvider", provider, ["github-copilot", provider], "Pi defaultProvider");
  assign(piSettings, "defaultModel", ids[0], [defaults.defaultModel, ids[0]], "Pi defaultModel");
  const agents = ensureObject(ensureObject(piSettings, "subagents", "Pi subagents"), "agentOverrides", "Pi agentOverrides");
  for (const [agent, id] of Object.entries(assignments)) {
    const config = ensureObject(agents, agent, `Pi agent ${agent}`);
    const old = defaults.subagents.agentOverrides[agent].model;
    assign(config, "model", `${provider}/${id}`, [old, `${provider}/${id}`], `Pi ${agent} model`);
  }
  if ("apiKeyHelper" in claudeSettings) throw new Error("Claude apiKeyHelper may override Aperture authentication; back up and remove it from Claude settings before retrying");
  const env = ensureObject(claudeSettings, "env", "Claude env");
  for (const key of Object.keys(env)) {
    if (key in wantedEnv) continue;
    if (key.startsWith("ANTHROPIC_") || /^CLAUDE_CODE_USE_(BEDROCK|VERTEX|FOUNDRY|MANTLE)$/.test(key)) {
      throw new Error(`Claude env ${key} can override Aperture routing or credentials; back up and remove it from Claude settings before retrying`);
    }
  }
  for (const [key, value] of Object.entries(wantedEnv)) assign(env, key, value, [value], `Claude env ${key} (back up and remove the old value before retrying)`);
  assign(claudeSettings, "model", wantedClaudeModel, [wantedClaudeModel], "Claude model (back up and remove the old value before retrying)");
  const normal = structuredClone(defaults);
  delete normal.defaultProvider;
  delete normal.defaultModel;
  delete normal.subagents;
  merge(piSettings, normal);
  return [[modelsPath, piModels], [claudePath, claudeSettings], [settingsPath, piSettings]];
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
  } else {
    throw new Error("usage: aperture-config.mjs check|apply|active|refresh");
  }
} catch (error) {
  console.error(`Aperture: ${error.message}`);
  process.exitCode = 1;
}
