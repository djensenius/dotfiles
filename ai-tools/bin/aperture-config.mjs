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
  safePath(path);
  let text;
  try { text = readFileSync(path, "utf8"); }
  catch (error) {
    if (error.code === "ENOENT") { snapshots.set(path, null); return {}; }
    throw error;
  }
  snapshots.set(path, text);
  let value;
  try { value = JSON.parse(text); }
  catch { throw new Error(`Invalid JSON in ${path}; resolve it manually`); }
  if (!object(value)) throw new Error(`Expected an object in ${path}`);
  checkDuplicateKeys(text, path);
  return value;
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
    safePath(path);
    let current;
    try { current = readFileSync(path, "utf8"); }
    catch (error) { if (error.code === "ENOENT") current = null; else throw error; }
    if (current !== original) throw new Error(`${path} changed during configuration; retry`);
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
    if (object(value) && object(base[key])) merge(base[key], value);
    else base[key] = structuredClone(value);
  }
  return base;
}
function write(path, value) {
  verifySnapshots();
  safePath(path);
  const text = `${JSON.stringify(value, null, 2)}\n`;
  try { if (readFileSync(path, "utf8") === text) return; }
  catch (error) { if (error.code !== "ENOENT") throw error; }
  mkdirSync(dirname(path), { recursive: true });
  const mode = (() => { try { return lstatSync(path).mode & 0o777; } catch (e) { if (e.code === "ENOENT") return 0o600; throw e; } })();
  const scratch = join(dirname(path), `.${basename(path)}.${randomBytes(8).toString("hex")}.tmp`);
  let fd;
  try {
    fd = openSync(scratch, "wx", mode);
    writeFileSync(fd, text);
    fchmodSync(fd, mode);
    fsyncSync(fd);
    closeSync(fd);
    fd = undefined;
    renameSync(scratch, path);
    snapshots.set(path, text);
  } finally {
    if (fd !== undefined) closeSync(fd);
    try { unlinkSync(scratch); } catch (e) { if (e.code !== "ENOENT") throw e; }
  }
}
function plan() {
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
    write(settingsPath, value);
    console.log("Aperture Pi routing preserved");
  } else if (command === "check") {
    plan();
  } else if (command === "apply") {
    for (const [path, value] of plan()) write(path, value);
    console.log("Aperture routing configured for Pi and Claude Code");
  } else {
    throw new Error("usage: aperture-config.mjs check|apply|active|refresh");
  }
} catch (error) {
  console.error(`Aperture: ${error.message}`);
  process.exitCode = 1;
}
