#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { randomBytes } from "node:crypto";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const scratch = join(root, `.aperture-config-test-${process.pid}-${randomBytes(6).toString("hex")}`);
mkdirSync(scratch, { mode: 0o700 });
const identity = lstatSync(scratch);
const script = join(root, "ai-tools/bin/aperture-config.mjs");
const injector = join(scratch, "inject.mjs");
writeFileSync(injector, `
import fs from "node:fs";
import { syncBuiltinESMExports } from "node:module";
const rename = fs.renameSync;
let writes = 0;
fs.renameSync = function(from, to) {
  if (++writes === Number(process.env.INJECT_AT || 3)) {
    if (process.env.INJECT_CONCURRENT === "1") {
      fs.writeFileSync(process.env.TEST_MODELS, "external models\\n");
      fs.writeFileSync(process.env.TEST_CLAUDE, "external claude\\n");
    }
    throw new Error("injected late rename failure");
  }
  return rename(from, to);
};
syncBuiltinESMExports();
`);

function fixture(name, initialSettings = {}) {
  const home = join(scratch, name);
  const pi = join(home, "pi");
  const claude = join(home, "claude");
  mkdirSync(pi, { recursive: true });
  mkdirSync(claude);
  const paths = { settings: join(pi, "settings.json"), models: join(pi, "models.json"), claude: join(claude, "settings.json") };
  writeFileSync(paths.settings, JSON.stringify(initialSettings));
  writeFileSync(paths.models, '{"providers":{"other":{"keep":true}}}\n', { mode: 0o640 });
  writeFileSync(paths.claude, '{"hooks":{"keep":true}}\n', { mode: 0o600 });
  const env = { HOME: home, PATH: process.env.PATH, PI_CODING_AGENT_DIR: pi, CLAUDE_CONFIG_DIR: claude };
  const run = (command, extra = {}) => spawnSync(process.execPath, [...(extra.inject ? ["--import", injector] : []), script, command], {
    env: { ...env, ...extra.env, TEST_MODELS: paths.models, TEST_CLAUDE: paths.claude, INJECT_CONCURRENT: extra.concurrent ? "1" : "0", INJECT_AT: String(extra.injectAt ?? 3) },
    encoding: "utf8",
  });
  return { paths, run, env };
}
const json = (path) => JSON.parse(readFileSync(path, "utf8"));
const contents = (paths) => Object.fromEntries(Object.entries(paths).map(([key, path]) => [key, readFileSync(path, "utf8")]));
const TARGET_IDS = [
  "openai/gpt-6.2-sol", "openai/gpt-6.1-sol", "openai/gpt-6-luna", "google/gemini-4-neon",
  "google/gemini-4-argon", "anthropic/claude-sonnet-5.6", "anthropic/claude-sonnet-5.5",
  "anthropic/claude-opus-5.5", "openai/gpt-6.2-astra",
];
const TARGET_CLAUDE_ENV = {
  ANTHROPIC_BASE_URL: "http://ai",
  ANTHROPIC_AUTH_TOKEN: "-",
  ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
  ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
};
const TARGET_ROLES = {
  scout: "openai/gpt-6-luna",
  researcher: "google/gemini-4-neon",
  worker: "google/gemini-4-neon",
  reviewer: "anthropic/claude-opus-5.5",
  oracle: "openai/gpt-6.2-astra",
  "council-claude": "anthropic/claude-opus-5.5",
  "council-gemini": "google/gemini-4-argon",
  "council-gpt": "openai/gpt-6.2-sol",
};
const legacyBlocks = () => json(join(root, "ai-tools/aperture-legacy-pi-provider.json")).providerBlocks;
// Settings as left by earlier versions: six-model routing plus user-owned customisations.
const legacySettings = () => ({
  defaultProvider: "aperture-anthropic",
  defaultModel: "openai/gpt-6.1-sol",
  theme: "custom",
  local: { nested: true },
  subagents: {
    agentOverrides: {
      scout: { model: "aperture-anthropic/openai/gpt-6-luna" },
      researcher: { model: "aperture-anthropic/google/gemini-4-argon" },
      worker: { model: "aperture-anthropic/anthropic/claude-sonnet-5.5", custom: true },
      reviewer: { model: "aperture-anthropic/anthropic/claude-opus-5.5" },
      oracle: { model: "aperture-anthropic/openai/gpt-6.2-astra" },
      "council-gpt": { model: "aperture-anthropic/openai/gpt-6.1-sol", thinking: "xhigh" },
    },
    agentOverridesByProvider: {
      "aperture-anthropic": {
        "council-gpt": { model: "aperture-anthropic/openai/gpt-6.1-sol" },
        researcher: { model: "aperture-anthropic/google/gemini-4-argon", thinking: "low" },
        worker: { model: "aperture-anthropic/anthropic/claude-sonnet-5.5", thinking: "high" },
      },
      "github-copilot": { worker: { model: "github-copilot/example" } },
    },
  },
});
const withSubagents = (subagents) => ({ ...legacySettings(), subagents });
const noScratchFiles = (path) => assert.deepEqual(readdirSync(dirname(path)).filter((name) => name.endsWith(".tmp")), []);

try {
  {
    const { paths, run } = fixture("fresh");
    assert.equal(run("apply").status, 0);
    assert.equal(json(paths.settings).theme, "system");
    assert.equal(json(paths.settings).defaultThinkingLevel, "medium");
    console.log("PASS: missing Pi preferences receive repository defaults");
  }
  {
    const { paths, run } = fixture("defaults", {
      theme: "custom", defaultThinkingLevel: "high", tuiMode: "inline", local: { nested: true },
      subagents: { agentOverrides: { worker: { custom: true } } },
    });
    const before = contents(paths);
    assert.equal(run("check").status, 0);
    assert.deepEqual(contents(paths), before);
    assert.equal(run("apply").status, 0);
    let settings = json(paths.settings);
    assert.equal(settings.theme, "custom");
    assert.equal(settings.defaultThinkingLevel, "high");
    assert.equal(settings.tuiMode, "inline");
    assert.equal(settings.quietStartup, "header");
    assert.equal(settings.defaultProvider, "aperture-anthropic");
    assert.equal(settings.subagents.agentOverrides.worker.model, "aperture-anthropic/google/gemini-4-neon");
    assert.equal(settings.subagents.agentOverrides.worker.custom, true);
    assert.deepEqual(settings.local, { nested: true });
    assert.deepEqual(json(paths.claude).hooks, { keep: true });
    assert.deepEqual(json(paths.models).providers.other, { keep: true });
    delete settings.quietStartup;
    settings.theme = "changed";
    writeFileSync(paths.settings, JSON.stringify(settings));
    assert.equal(run("refresh").status, 0);
    settings = json(paths.settings);
    assert.equal(settings.theme, "changed");
    assert.equal(settings.defaultThinkingLevel, "high");
    assert.equal(settings.quietStartup, "header");
    assert.equal(settings.defaultProvider, "aperture-anthropic");
    assert.equal(run("apply").status, 0);
    assert.equal(json(paths.settings).theme, "changed");
    console.log("PASS: opt-in and refresh preserve existing values and fill missing defaults");
  }
  {
    const { paths } = fixture("same-directory");
    const before = contents(paths);
    const result = spawnSync(process.execPath, [script, "apply"], {
      env: { HOME: scratch, PATH: process.env.PATH, PI_CODING_AGENT_DIR: dirname(paths.settings), CLAUDE_CONFIG_DIR: dirname(paths.settings) },
      encoding: "utf8",
    });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /paths must be different/);
    assert.deepEqual(contents(paths), before);
    console.log("PASS: overlapping Pi and Claude settings are rejected");
  }
  {
    const { paths, run } = fixture("conflict", { defaultProvider: "custom" });
    const before = contents(paths);
    assert.notEqual(run("apply").status, 0);
    assert.deepEqual(contents(paths), before);
    noScratchFiles(paths.models);
    noScratchFiles(paths.claude);
    console.log("PASS: conflicting routing fails before changing files");
  }
  {
    const conflicts = [
      { agentOverridesByProvider: { "aperture-anthropic": { worker: { model: "github-copilot/claude-sonnet-5.5" } } } },
      { agentOverridesByProvider: { "aperture-anthropic": { "council-gpt": { model: false } } } },
      { agentOverrides: { worker: { model: "aperture-anthropic/anthropic/claude-opus-5.5" } } },
      { agentOverridesByProvider: { "aperture-anthropic": { worker: { model: "aperture-anthropic/anthropic/claude-opus-5.5" } } } },
      { agentOverridesByProvider: { "aperture-anthropic": { worker: { model: "aperture-anthropic/anthropic/claude-sonnet-5.5-extra" } } } },
      { agentOverrides: { "council-claude": { model: "github-copilot/claude-opus-5.5" } } },
      { modelScope: { enforce: true, strict: true, allow: ["github-copilot/*"] } },
      { modelScope: { enforce: true, strict: true, allow: ["aperture-anthropic/*"], agents: { worker: { allow: ["github-copilot/*"] } } } },
      { modelScope: { enforce: true, strict: true, agents: { worker: { allow: ["aperture-anthropic/*"] }, " worker ": { allow: ["github-copilot/*"] } } } },
      { modelScope: { enforce: true, strict: false, agents: { "council-gpt": { strict: true, allow: ["github-copilot/*"] } } } },
      { modelScope: { enforce: true, strict: true, allow: ["inherit", "scoped"] } },
      { modelScope: { enforce: true, allow: [] } },
    ];
    for (const [index, subagents] of conflicts.entries()) {
      const { paths, run } = fixture(`routing-conflict-${index}`, { subagents });
      const before = contents(paths);
      for (const command of ["check", "apply"]) {
        const result = run(command);
        assert.notEqual(result.status, 0, `${command}: ${index}`);
        assert.match(result.stderr, /Pi/);
        assert.deepEqual(contents(paths), before);
        for (const path of Object.values(paths)) noScratchFiles(path);
      }
    }
    console.log("PASS: conflicting role overrides and enforced scopes fail without writes");
  }
  {
    const compatible = [
      { agentOverridesByProvider: { "github-copilot": { worker: { model: "github-copilot/example" } }, "aperture-anthropic": { worker: { model: "aperture-anthropic/google/gemini-4-neon", thinking: "high" } } } },
      { agentOverrides: { "council-gpt": { model: "aperture-anthropic/openai/gpt-6.1-sol" } } },
      { modelScope: { enforce: true, strict: true, allow: ["APERTURE-ANTHROPIC/*"], agents: { worker: { allow: ["aperture-anthropic/google/gemini-*"] } } } },
      { modelScope: { enforce: true, strict: false, allow: ["github-copilot/*"] } },
      { modelScope: { enforce: true, strict: true, agents: { unrelated: { allow: ["github-copilot/*"] }, worker: { enforce: false, allow: ["github-copilot/*"] } } } },
      { modelScope: { enforce: true, strict: true, allow: ["scoped", "aperture-anthropic/*"] } },
    ];
    for (const [index, subagents] of compatible.entries()) {
      const { paths, run } = fixture(`routing-compatible-${index}`, { subagents });
      const before = contents(paths);
      assert.equal(run("check").status, 0, `check: ${index}`);
      assert.deepEqual(contents(paths), before);
      assert.equal(run("apply").status, 0, `apply: ${index}`);
      const result = json(paths.settings).subagents;
      if (subagents.modelScope) assert.deepEqual(result.modelScope, subagents.modelScope);
      if (subagents.agentOverridesByProvider) assert.deepEqual(result.agentOverridesByProvider, subagents.agentOverridesByProvider);
    }
    console.log("PASS: compatible overrides and supported scopes are preserved");
  }
  {
    const { paths, run } = fixture("rollback");
    const before = contents(paths);
    const result = run("apply", { inject: true });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /injected late rename failure/);
    assert.deepEqual(contents(paths), before);
    assert.equal(lstatSync(paths.models).mode & 0o777, 0o640);
    noScratchFiles(paths.models);
    noScratchFiles(paths.claude);
    console.log("PASS: late write failure restores all earlier files and modes");
  }
  {
    const { paths, run } = fixture("absent");
    unlinkSync(paths.models);
    unlinkSync(paths.claude);
    assert.notEqual(run("apply", { inject: true }).status, 0);
    assert.equal(existsSync(paths.models), false);
    assert.equal(existsSync(paths.claude), false);
    noScratchFiles(paths.models);
    noScratchFiles(paths.claude);
    console.log("PASS: rollback removes newly created files");
  }
  {
    const { paths, run } = fixture("concurrent");
    const before = contents(paths);
    const result = run("apply", { inject: true, concurrent: true });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /manual recovery required/);
    for (const [key, external] of [["models", "external models\n"], ["claude", "external claude\n"]]) {
      assert.equal(readFileSync(paths[key], "utf8"), external);
      assert.ok(result.stderr.includes(paths[key]));
      const backup = readdirSync(dirname(paths[key])).filter((name) => name.endsWith(".tmp"));
      assert.equal(backup.length, 1);
      const backupPath = join(dirname(paths[key]), backup[0]);
      assert.ok(result.stderr.includes(backupPath));
      assert.equal(readFileSync(backupPath, "utf8"), before[key]);
    }
    assert.equal(readFileSync(paths.settings, "utf8"), before.settings);
    console.log("PASS: concurrent edits are preserved and every recovery path is reported");
  }
  {
    const { paths, run } = fixture("target-metadata");
    assert.equal(run("apply").status, 0);
    const catalog = json(join(root, "linux/pi-aperture-models.json")).providers["aperture-anthropic"].models;
    const block = json(paths.models).providers["aperture-anthropic"];
    assert.deepEqual([block.baseUrl, block.api, block.apiKey], ["http://ai", "anthropic-messages", "not-required"]);
    assert.deepEqual(block.models.map((m) => m.id), TARGET_IDS);
    assert.equal(block.models.length, 9);
    assert.equal(block.models.some((m) => m.id.endsWith("-fast")), false);
    assert.equal(block.models.some((m) => m.id === "anthropic/claude-opus-5.6"), false);
    const byId = Object.fromEntries(block.models.map((m) => [m.id, m]));
    for (const id of ["google/gemini-4-neon", "google/gemini-4-argon"]) {
      assert.equal(byId[id].contextWindow, 1048576, id);
      assert.equal(byId[id].maxTokens, 65536, id);
      assert.equal(byId[id].reasoning, true);
      // Live efforts are low/medium/high only: off/minimal hidden, xhigh/max never offered.
      assert.deepEqual(byId[id].thinkingLevelMap, { off: null, minimal: null });
      assert.equal(byId[id].compat, undefined);
    }
    // Cost, input and cache values keep the shared catalog provenance (not live-verified).
    const neon = catalog.find((m) => m.id === "google/gemini-4-neon");
    assert.deepEqual(byId["google/gemini-4-neon"].cost, neon.cost);
    assert.deepEqual(byId["google/gemini-4-neon"].input, neon.input);
    assert.equal(byId["google/gemini-4-neon"].cost.input, 3);
    assert.equal(byId["google/gemini-4-neon"].cost.output, 15);
    assert.deepEqual(byId["openai/gpt-6.2-sol"].thinkingLevelMap, byId["openai/gpt-6.1-sol"].thinkingLevelMap);
    assert.equal(byId["openai/gpt-6.2-sol"].maxTokens, 128000);
    assert.equal(byId["openai/gpt-6.2-sol"].contextWindow, 1050000);
    // Sonnet 5.6 is locally curated (absent from shared Linux catalog): context, maxTokens,
    // input/output pricing, and mandatory efforts are gateway-verified; image input, cache
    // pricing (5-min write), and adaptive/temperature compat flags come from Anthropic docs.
    assert.deepEqual(byId["anthropic/claude-sonnet-5.6"], {
      id: "anthropic/claude-sonnet-5.6",
      input: ["text", "image"],
      cost: { input: 2, output: 10, cacheRead: 0.1, cacheWrite: 2.5 },
      contextWindow: 1000000,
      maxTokens: 128000,
      reasoning: true,
      thinkingLevelMap: { off: null, minimal: null, xhigh: "xhigh", max: "max" },
      compat: { forceAdaptiveThinking: true, supportsTemperature: false },
    });
    assert.deepEqual(byId["anthropic/claude-sonnet-5.5"].thinkingLevelMap, { off: null, minimal: null, xhigh: "xhigh", max: "max" });
    assert.deepEqual(byId["anthropic/claude-sonnet-5.5"].compat, { forceAdaptiveThinking: true, supportsTemperature: false });
    assert.deepEqual(byId["anthropic/claude-opus-5.5"].thinkingLevelMap, { off: null, minimal: null, xhigh: "xhigh", max: "max" });
    assert.deepEqual(byId["anthropic/claude-opus-5.5"].compat, { forceAdaptiveThinking: true, supportsTemperature: false });
    assert.equal(catalog.some((m) => m.id === "anthropic/claude-sonnet-5.6"), false);
    assert.equal(catalog.find((m) => m.id === "google/gemini-4-neon").maxTokens, 1000000);
    console.log("PASS: target catalog has 9 curated models including Sonnet 5.6, live limits and reasoning caps");
  }
  {
    const { paths, run } = fixture("roles");
    assert.equal(run("apply").status, 0);
    const settings = json(paths.settings);
    const models = new Set(json(paths.models).providers["aperture-anthropic"].models.map((m) => m.id));
    assert.equal(settings.defaultProvider, "aperture-anthropic");
    assert.equal(settings.defaultModel, "openai/gpt-6.2-sol");
    assert.equal(settings.defaultThinkingLevel, "medium");
    for (const [role, id] of Object.entries(TARGET_ROLES)) {
      assert.equal(settings.subagents.agentOverrides[role].model, `aperture-anthropic/${id}`, role);
      assert.ok(models.has(id), `${role}: ${id} missing from the provider catalog`);
    }
    assert.ok(models.has(settings.defaultModel));
    // Role thinking is not written; pi-subagents built-in defaults and profile frontmatter apply.
    for (const config of Object.values(settings.subagents.agentOverrides)) assert.equal("thinking" in config, false);
    // Profile frontmatter: council-gpt stays on 6.1 Sol (present in old and new catalogs) because
    // profiles are symlinked from the checkout; the migrated explicit override (6.2 Sol) wins.
    const profileModels = { claude: "anthropic/claude-opus-5.5", gemini: "google/gemini-4-argon", gpt: "openai/gpt-6.1-sol" };
    for (const [name, profileModel] of Object.entries(profileModels)) {
      const frontmatter = readFileSync(join(root, `ai-tools/profiles-aperture/council-${name}.md`), "utf8").split("---")[1];
      assert.match(frontmatter, new RegExp(`^model: aperture-anthropic/${profileModel}$`, "m"));
      assert.match(frontmatter, /^thinking: high$/m);
      assert.ok(models.has(profileModel), `${name} profile model missing from migrated catalog`);
      // Old (unmigrated) hosts that pulled the profiles can still resolve every profile model.
      for (const [index, block] of legacyBlocks().entries()) {
        assert.ok(block.models.some((m) => m.id === profileModel), `${name} profile model missing from legacy block ${index}`);
      }
    }
    assert.equal(settings.subagents.agentOverrides["council-gpt"].model, "aperture-anthropic/openai/gpt-6.2-sol");
    console.log("PASS: every role, council and default resolves to a curated model; profiles stay resolvable on legacy catalogs");
  }
  {
    const legacy = legacyBlocks();
    assert.equal(legacy.length, 3);
    for (const [index, block] of legacy.entries()) {
      for (const via of ["check-pi/apply-pi", "apply"]) {
        const { paths, run } = fixture(`legacy-${index}-${via.replace("/", "-")}`, legacySettings());
        writeFileSync(paths.models, `${JSON.stringify({ providers: { other: { keep: true }, "aperture-anthropic": block } })}\n`, { mode: 0o640 });
        if (via === "apply") {
          assert.equal(run("apply").status, 0, via);
          const claudeSettings = json(paths.claude);
          assert.equal(claudeSettings.model, "anthropic/claude-opus-5.5");
          assert.deepEqual(claudeSettings.env, TARGET_CLAUDE_ENV);
          assert.deepEqual(claudeSettings.hooks, { keep: true });
        } else {
          writeFileSync(paths.claude, "{ not json");
          const before = contents(paths);
          const claudeStat = lstatSync(paths.claude);
          const checked = run("check-pi");
          assert.equal(checked.status, 0, checked.stderr);
          assert.match(checked.stdout, /models\.json: would change/);
          assert.match(checked.stdout, /settings\.json: would change/);
          assert.deepEqual(contents(paths), before);
          assert.equal(run("apply-pi").status, 0);
          assert.equal(readFileSync(paths.claude, "utf8"), "{ not json");
          assert.equal(lstatSync(paths.claude).mtimeMs, claudeStat.mtimeMs);
        }
        const settings = json(paths.settings);
        const providerBlock = json(paths.models).providers["aperture-anthropic"];
        assert.deepEqual(providerBlock.models.map((m) => m.id), TARGET_IDS);
        assert.deepEqual(json(paths.models).providers.other, { keep: true });
        assert.equal(lstatSync(paths.models).mode & 0o777, 0o640);
        assert.equal(settings.defaultModel, "openai/gpt-6.2-sol");
        for (const [role, id] of Object.entries(TARGET_ROLES)) assert.equal(settings.subagents.agentOverrides[role].model, `aperture-anthropic/${id}`, role);
        // Fields beside the migrated model and unrelated overrides survive.
        assert.deepEqual(settings.subagents.agentOverrides["council-gpt"].thinking, "xhigh");
        assert.equal(settings.subagents.agentOverrides.worker.custom, true);
        assert.equal(settings.subagents.agentOverridesByProvider["aperture-anthropic"]["council-gpt"].model, "aperture-anthropic/openai/gpt-6.2-sol");
        assert.equal(settings.subagents.agentOverridesByProvider["aperture-anthropic"].researcher.model, "aperture-anthropic/google/gemini-4-neon");
        assert.equal(settings.subagents.agentOverridesByProvider["aperture-anthropic"].researcher.thinking, "low");
        assert.deepEqual(settings.subagents.agentOverridesByProvider["aperture-anthropic"].worker, { model: "aperture-anthropic/google/gemini-4-neon", thinking: "high" });
        assert.equal(settings.subagents.agentOverridesByProvider["github-copilot"].worker.model, "github-copilot/example");
        assert.equal(settings.theme, "custom");
        assert.deepEqual(settings.local, { nested: true });
        const after = contents(paths);
        if (via !== "apply") {
          const repeated = run("check-pi");
          assert.match(repeated.stdout, /models\.json: unchanged/);
          assert.match(repeated.stdout, /settings\.json: unchanged/);
          assert.equal(run("apply-pi").status, 0);
        } else assert.equal(run("apply").status, 0);
        assert.deepEqual(contents(paths), after);
        for (const path of Object.values(paths)) noScratchFiles(path);
      }
    }
    console.log("PASS: exact 6- and 8-model legacy catalogs and routes migrate to 9 models once, idempotently, preserving unrelated settings");
  }
  {
    // Already-migrated 8-model catalog with current target routes upgrades only models.json on Pi-only
    // and adds Claude aliases on combined apply, both idempotently.
    const seed = fixture("target-settings-seed");
    assert.equal(seed.run("apply").status, 0);
    const currentSettingsText = readFileSync(seed.paths.settings, "utf8");
    const priorEightBlock = legacyBlocks()[2];
    assert.equal(priorEightBlock.models.length, 8);
    for (const via of ["check-pi/apply-pi", "apply"]) {
      const { paths, run } = fixture(`legacy-8-current-routes-${via.replace("/", "-")}`);
      writeFileSync(paths.settings, currentSettingsText);
      writeFileSync(paths.models, `${JSON.stringify({ providers: { other: { keep: true }, "aperture-anthropic": priorEightBlock } }, null, 2)}\n`, { mode: 0o640 });
      writeFileSync(paths.claude, `${JSON.stringify({ hooks: { keep: true }, model: "anthropic/claude-opus-5.5", env: { ANTHROPIC_BASE_URL: "http://ai", ANTHROPIC_AUTH_TOKEN: "-", OTHER: "keep" } }, null, 2)}\n`, { mode: 0o600 });
      if (via === "check-pi/apply-pi") {
        const claudeBefore = readFileSync(paths.claude, "utf8");
        const checked = run("check-pi");
        assert.equal(checked.status, 0, checked.stderr);
        assert.match(checked.stdout, /models\.json: would change/);
        assert.match(checked.stdout, /settings\.json: unchanged/);
        assert.equal(run("apply-pi").status, 0);
        assert.equal(readFileSync(paths.settings, "utf8"), currentSettingsText);
        assert.equal(readFileSync(paths.claude, "utf8"), claudeBefore);
      } else {
        assert.equal(run("check").status, 0);
        assert.equal(run("apply").status, 0);
        assert.equal(readFileSync(paths.settings, "utf8"), currentSettingsText);
        const claudeSettings = json(paths.claude);
        assert.equal(claudeSettings.model, "anthropic/claude-opus-5.5");
        assert.deepEqual(claudeSettings.env, { ...TARGET_CLAUDE_ENV, OTHER: "keep" });
        assert.deepEqual(claudeSettings.hooks, { keep: true });
      }
      assert.deepEqual(json(paths.models).providers["aperture-anthropic"].models.map((m) => m.id), TARGET_IDS);
      assert.deepEqual(json(paths.models).providers.other, { keep: true });
      const after = contents(paths);
      assert.equal(run(via === "apply" ? "apply" : "apply-pi").status, 0);
      assert.deepEqual(contents(paths), after);
    }
    console.log("PASS: exact 8-model catalog with current routes upgrades to 9 models idempotently (Pi-only and combined)");
  }
  {
    // Already-installed nine-model provider with the exact previous Sonnet worker routes.
    const seed = fixture("current-catalog-seed");
    assert.equal(seed.run("apply").status, 0);
    const { paths, run } = fixture("current-catalog-worker");
    const current = json(seed.paths.settings);
    current.subagents.agentOverrides.worker = { model: "aperture-anthropic/anthropic/claude-sonnet-5.5", thinking: "low", custom: true };
    current.subagents.agentOverridesByProvider = {
      "aperture-anthropic": { worker: { model: "aperture-anthropic/anthropic/claude-sonnet-5.5", thinking: "high" } },
      "github-copilot": { worker: { model: "github-copilot/example" } },
    };
    writeFileSync(paths.settings, `${JSON.stringify(current)}\n`);
    writeFileSync(paths.models, readFileSync(seed.paths.models), { mode: 0o640 });
    const modelsBefore = readFileSync(paths.models, "utf8");
    const checked = run("check-pi");
    assert.equal(checked.status, 0, checked.stderr);
    assert.match(checked.stdout, /models\.json: unchanged/);
    assert.match(checked.stdout, /settings\.json: would change/);
    assert.equal(readFileSync(paths.settings, "utf8"), `${JSON.stringify(current)}\n`);
    assert.equal(run("apply-pi").status, 0);
    const settings = json(paths.settings);
    assert.equal(readFileSync(paths.models, "utf8"), modelsBefore, "nine-model provider bytes changed");
    assert.deepEqual(json(paths.models).providers["aperture-anthropic"].models.map((m) => m.id), TARGET_IDS);
    assert.deepEqual(settings.subagents.agentOverrides.worker, { model: "aperture-anthropic/google/gemini-4-neon", thinking: "low", custom: true });
    assert.deepEqual(settings.subagents.agentOverridesByProvider, {
      "aperture-anthropic": { worker: { model: "aperture-anthropic/google/gemini-4-neon", thinking: "high" } },
      "github-copilot": { worker: { model: "github-copilot/example" } },
    });
    for (const [role, id] of Object.entries(TARGET_ROLES)) assert.equal(settings.subagents.agentOverrides[role].model, `aperture-anthropic/${id}`, role);
    const after = contents(paths);
    const repeated = run("check-pi");
    assert.match(repeated.stdout, /models\.json: unchanged/);
    assert.match(repeated.stdout, /settings\.json: unchanged/);
    assert.equal(run("apply-pi").status, 0);
    assert.deepEqual(contents(paths), after);
    for (const path of Object.values(paths)) noScratchFiles(path);
    console.log("PASS: installed nine-model catalog keeps its bytes while the exact previous Sonnet worker routes migrate to Neon");
  }
  {
    // Combined Claude alias management, exact prior Sonnet 5.5 migration, custom conflict rejection,
    // and process environment guard.
    const { paths: freshPaths, run: runFresh } = fixture("claude-aliases-fresh");
    writeFileSync(freshPaths.claude, JSON.stringify({ hooks: { keep: true }, env: { OTHER: "keep" }, local: "keep" }));
    assert.equal(runFresh("check").status, 0);
    assert.equal(runFresh("apply").status, 0);
    const freshClaude = json(freshPaths.claude);
    assert.equal(freshClaude.model, "anthropic/claude-opus-5.5");
    assert.deepEqual(freshClaude.env, { OTHER: "keep", ...TARGET_CLAUDE_ENV });
    assert.equal("ANTHROPIC_DEFAULT_HAIKU_MODEL" in freshClaude.env, false);
    assert.equal("ANTHROPIC_API_KEY" in freshClaude.env, false);
    assert.deepEqual(freshClaude.hooks, { keep: true });
    assert.equal(freshClaude.local, "keep");
    const freshAfter = contents(freshPaths);
    assert.equal(runFresh("apply").status, 0);
    assert.deepEqual(contents(freshPaths), freshAfter);

    const { paths: priorPaths, run: runPrior } = fixture("claude-aliases-prior-sonnet-55");
    writeFileSync(priorPaths.claude, JSON.stringify({
      hooks: { keep: true },
      model: "anthropic/claude-opus-5.5",
      env: {
        ANTHROPIC_BASE_URL: "http://ai",
        ANTHROPIC_AUTH_TOKEN: "-",
        ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
        ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.5",
        OTHER: "keep",
      },
    }));
    assert.equal(runPrior("check").status, 0);
    assert.equal(runPrior("apply").status, 0);
    assert.deepEqual(json(priorPaths.claude), {
      hooks: { keep: true },
      model: "anthropic/claude-opus-5.5",
      env: {
        ANTHROPIC_BASE_URL: "http://ai",
        ANTHROPIC_AUTH_TOKEN: "-",
        ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
        ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
        OTHER: "keep",
      },
    });
    const priorAfter = contents(priorPaths);
    assert.equal(runPrior("apply").status, 0);
    assert.deepEqual(contents(priorPaths), priorAfter);

    const claudeConflicts = [
      ["sonnet-custom", { env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "claude-sonnet-4-6" } }, /Conflicting Claude env ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["sonnet-suffix", { env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.5-extra" } }, /Conflicting Claude env ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["sonnet-empty", { env: { ANTHROPIC_DEFAULT_SONNET_MODEL: "" } }, /Conflicting Claude env ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["sonnet-null", { env: { ANTHROPIC_DEFAULT_SONNET_MODEL: null } }, /Conflicting Claude env ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["opus-56", { env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.6" } }, /Conflicting Claude env ANTHROPIC_DEFAULT_OPUS_MODEL/],
      ["opus-custom", { env: { ANTHROPIC_DEFAULT_OPUS_MODEL: "claude-opus-4-6" } }, /Conflicting Claude env ANTHROPIC_DEFAULT_OPUS_MODEL/],
      ["haiku-unmanaged", { env: { ANTHROPIC_DEFAULT_HAIKU_MODEL: "anthropic/claude-haiku-5.5" } }, /Claude env ANTHROPIC_DEFAULT_HAIKU_MODEL can override/],
      ["api-key", { env: { ANTHROPIC_API_KEY: "secret-key" } }, /Claude env ANTHROPIC_API_KEY can override/],
      ["env-model", { env: { ANTHROPIC_MODEL: "anthropic/claude-opus-5.5" } }, /Claude env ANTHROPIC_MODEL can override/],
      ["model-56", { model: "anthropic/claude-opus-5.6" }, /Conflicting Claude model/],
      ["api-key-helper", { apiKeyHelper: "secret-helper" }, /Claude apiKeyHelper/],
    ];
    for (const [name, claudeConfig, pattern] of claudeConflicts) {
      const { paths, run } = fixture(`claude-conflict-${name}`);
      writeFileSync(paths.claude, `${JSON.stringify({ hooks: { keep: true }, ...claudeConfig })}\n`, { mode: 0o600 });
      const before = contents(paths);
      for (const command of ["check", "apply"]) {
        const result = run(command);
        assert.notEqual(result.status, 0, `${name}: ${command}`);
        assert.match(result.stderr, pattern, `${name}: ${command}`);
        assert.match(result.stderr, /back up and remove/, `${name}: ${command}`);
        assert.equal(result.stderr.includes("secret"), false, `${name}: ${command} leaked value`);
        assert.deepEqual(contents(paths), before, `${name}: ${command}`);
        for (const path of Object.values(paths)) noScratchFiles(path);
      }
    }

    // Environment conflict guard: only exact managed defaults are allowed in process.env.
    const { paths: envOkPaths, run: runEnvOk } = fixture("claude-env-allowed");
    const exactManagedEnv = {
      ...TARGET_CLAUDE_ENV,
      ANTHROPIC_MODEL: "anthropic/claude-opus-5.5",
    };
    assert.equal(runEnvOk("check", { env: exactManagedEnv }).status, 0);
    assert.equal(runEnvOk("apply", { env: exactManagedEnv }).status, 0);
    assert.equal(runEnvOk("check-pi", { env: exactManagedEnv }).status, 0);
    assert.equal(runEnvOk("apply-pi", { env: exactManagedEnv }).status, 0);

    const envConflicts = [
      ["sonnet-prior-55", { ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.5" }, /ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["sonnet-custom", { ANTHROPIC_DEFAULT_SONNET_MODEL: "secret-sonnet" }, /ANTHROPIC_DEFAULT_SONNET_MODEL/],
      ["opus-56", { ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.6" }, /ANTHROPIC_DEFAULT_OPUS_MODEL/],
      ["haiku", { ANTHROPIC_DEFAULT_HAIKU_MODEL: "anthropic/claude-haiku-5.5" }, /ANTHROPIC_DEFAULT_HAIKU_MODEL/],
      ["api-key", { ANTHROPIC_API_KEY: "secret-key" }, /ANTHROPIC_API_KEY/],
    ];
    for (const [name, extraEnv, pattern] of envConflicts) {
      const { paths, run } = fixture(`env-conflict-${name}`);
      const before = contents(paths);
      for (const command of ["check", "apply"]) {
        const result = run(command, { env: extraEnv });
        assert.notEqual(result.status, 0, `${name}: ${command}`);
        assert.match(result.stderr, pattern, `${name}: ${command}`);
        assert.equal(result.stderr.includes("secret"), false, `${name}: ${command} leaked env value`);
        assert.deepEqual(contents(paths), before, `${name}: ${command}`);
      }
    }
    console.log("PASS: combined Claude aliases migrate/preserve cleanly and reject custom aliases or non-exact env overrides");
  }
  {
    const legacy = legacyBlocks()[1];
    const legacyEight = legacyBlocks()[2];
    const edited = structuredClone(legacy);
    edited.models.find((m) => m.id === "google/gemini-4-argon").maxTokens = 123;
    const editedEight = structuredClone(legacyEight);
    editedEight.models.find((m) => m.id === "anthropic/claude-sonnet-5.5").maxTokens = 123;
    const extraModel = structuredClone(legacy);
    extraModel.models.push({ id: "custom/model" });
    const extraModelEight = structuredClone(legacyEight);
    extraModelEight.models.push({ id: "custom/model" });
    const otherUrl = { ...structuredClone(legacy), baseUrl: "http://other" };
    const withHeaders = { ...structuredClone(legacy), headers: { "x-custom": "1" } };
    const conflicts = [
      ["edited-metadata", { models: { providers: { "aperture-anthropic": edited } } }, /Conflicting Pi provider/],
      ["edited-metadata-8", { models: { providers: { "aperture-anthropic": editedEight } } }, /Conflicting Pi provider/],
      ["extra-model", { models: { providers: { "aperture-anthropic": extraModel } } }, /Conflicting Pi provider/],
      ["extra-model-8", { models: { providers: { "aperture-anthropic": extraModelEight } } }, /Conflicting Pi provider/],
      ["base-url", { models: { providers: { "aperture-anthropic": otherUrl } } }, /Conflicting Pi provider/],
      ["headers", { models: { providers: { "aperture-anthropic": withHeaders } } }, /Conflicting Pi provider/],
      ["default-model", { settings: { ...legacySettings(), defaultModel: "custom/model" } }, /Conflicting Pi defaultModel/],
      ["researcher", { settings: withSubagents({ agentOverrides: { researcher: { model: "aperture-anthropic/google/gemini-4-carbon" } } }) }, /Conflicting Pi researcher model/],
      ["council-ordinary", { settings: withSubagents({ agentOverrides: { "council-gpt": { model: "aperture-anthropic/openai/gpt-6-luna" } } }) }, /Conflicting Pi agent council-gpt|Conflicting Pi agentOverrides\.council-gpt/],
      ["council-scoped", { settings: withSubagents({ agentOverridesByProvider: { "aperture-anthropic": { "council-gpt": { model: "aperture-anthropic/openai/gpt-6.1-sol-fast" } } } }) }, /Conflicting Pi agentOverridesByProvider/],
      ["researcher-scoped", { settings: withSubagents({ agentOverridesByProvider: { "aperture-anthropic": { researcher: { model: "github-copilot/gemini-4-argon" } } } }) }, /Conflicting Pi agentOverridesByProvider/],
      ["credentials", { auth: { "aperture-anthropic": { type: "api_key", key: "secret" } } }, /auth\.json credentials/],
      ["not-active", { settings: { defaultProvider: "github-copilot", defaultModel: "gpt-6.1-sol" } }, /not active/],
    ];
    for (const [name, change, message] of conflicts) {
      const { paths, run } = fixture(`pi-conflict-${name}`, change.settings ?? legacySettings());
      writeFileSync(paths.models, `${JSON.stringify(change.models ?? { providers: { "aperture-anthropic": legacy } })}\n`, { mode: 0o640 });
      if (change.auth) writeFileSync(join(dirname(paths.settings), "auth.json"), JSON.stringify(change.auth), { mode: 0o600 });
      const authPath = join(dirname(paths.settings), "auth.json");
      const files = existsSync(authPath) ? { ...paths, auth: authPath } : paths;
      const before = contents(files);
      for (const command of ["check-pi", "apply-pi"]) {
        const result = run(command);
        assert.notEqual(result.status, 0, `${name}: ${command}`);
        assert.match(result.stderr, message, `${name}: ${command}`);
        assert.deepEqual(contents(files), before, `${name}: ${command}`);
        for (const path of Object.values(files)) noScratchFiles(path);
      }
    }
    console.log("PASS: custom providers, models and overrides are never overwritten by Pi-only commands");
  }
  {
    const claudeStates = {
      invalid: (paths) => writeFileSync(paths.claude, "{ not json"),
      helper: (paths) => writeFileSync(paths.claude, '{"apiKeyHelper":"x","env":{"ANTHROPIC_AUTH_TOKEN":"secret"}}\n'),
      aliases: (paths) => writeFileSync(paths.claude, '{"env":{"ANTHROPIC_DEFAULT_OPUS_MODEL":"custom-opus","ANTHROPIC_DEFAULT_SONNET_MODEL":"custom-sonnet"}}\n'),
      symlink: (paths) => { unlinkSync(paths.claude); symlinkSync(paths.settings, paths.claude); },
      absent: (paths) => unlinkSync(paths.claude),
    };
    for (const [name, prepare] of Object.entries(claudeStates)) {
      const { paths, run } = fixture(`pi-only-${name}`, legacySettings());
      writeFileSync(paths.models, `${JSON.stringify({ providers: { "aperture-anthropic": legacyBlocks()[1] } })}\n`);
      prepare(paths);
      const claudeBefore = lstatSync(paths.claude, { throwIfNoEntry: false });
      const claudeText = claudeBefore?.isFile() ? readFileSync(paths.claude, "utf8") : null;
      assert.equal(run("check-pi").status, 0, name);
      const applied = run("apply-pi");
      assert.equal(applied.status, 0, `${name}: ${applied.stderr}`);
      const claudeAfter = lstatSync(paths.claude, { throwIfNoEntry: false });
      assert.equal(claudeAfter?.ino, claudeBefore?.ino, name);
      assert.equal(claudeAfter?.mtimeMs, claudeBefore?.mtimeMs, name);
      if (claudeText !== null) assert.equal(readFileSync(paths.claude, "utf8"), claudeText);
      if (name !== "absent") assert.notEqual(run("check").status, 0, `combined check still rejects ${name}`);
    }
    // A Claude configuration directory that does not exist is never created.
    const { paths, run } = fixture("pi-only-no-claude-dir", legacySettings());
    writeFileSync(paths.models, `${JSON.stringify({ providers: { "aperture-anthropic": legacyBlocks()[1] } })}\n`);
    const missing = join(dirname(dirname(paths.claude)), "never-created", "claude");
    assert.equal(run("apply-pi", { env: { CLAUDE_CONFIG_DIR: missing } }).status, 0);
    assert.equal(existsSync(dirname(missing)), false);
    console.log("PASS: Pi-only check/apply never read, validate, create or write Claude configuration");
  }
  {
    const { paths, run } = fixture("pi-only-rollback", legacySettings());
    writeFileSync(paths.models, `${JSON.stringify({ providers: { "aperture-anthropic": legacyBlocks()[1] } })}\n`, { mode: 0o640 });
    const before = contents(paths);
    const result = run("apply-pi", { inject: true, injectAt: 2 });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /injected late rename failure/);
    assert.deepEqual(contents(paths), before);
    assert.equal(lstatSync(paths.models).mode & 0o777, 0o640);
    for (const path of [paths.models, paths.settings]) noScratchFiles(path);
    console.log("PASS: Pi-only late write failure restores both Pi files");
  }
  {
    const { paths, run } = fixture("pi-symlink", legacySettings());
    writeFileSync(paths.models, `${JSON.stringify({ providers: { "aperture-anthropic": legacyBlocks()[1] } })}\n`);
    const target = join(dirname(paths.models), "target-models.json");
    writeFileSync(target, readFileSync(paths.models));
    unlinkSync(paths.models);
    symlinkSync(target, paths.models);
    const before = readFileSync(target, "utf8");
    for (const command of ["check-pi", "apply-pi"]) {
      const result = run(command);
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, /Symlink is not supported/);
    }
    assert.equal(readFileSync(target, "utf8"), before);
    console.log("PASS: Pi-only commands reject symlinked Pi files");
  }
  {
    // Active Aperture fixture proving all check/apply paths reject overlapping Pi and Claude
    // settings locations before reading or writing any file (plain, normalized .., parent
    // symlink alias, and case-insensitive directory alias when supported by the filesystem).
    const home = join(scratch, "overlap-active");
    const shared = join(home, "shared");
    const separateClaude = join(home, "separate-claude");
    const sharedLink = join(home, "shared-link");
    mkdirSync(shared, { recursive: true });
    mkdirSync(separateClaude);
    symlinkSync(shared, sharedLink);
    const sharedSettings = join(shared, "settings.json");
    const sharedModels = join(shared, "models.json");
    const sentinel = `${JSON.stringify({ ...legacySettings(), hooks: { sentinel: true } })}\n`;
    writeFileSync(sharedSettings, sentinel, { mode: 0o600 });

    const runWith = (command, piDir, claudeDir) => spawnSync(process.execPath, [script, command], {
      env: { HOME: home, PATH: process.env.PATH, PI_CODING_AGENT_DIR: piDir, CLAUDE_CONFIG_DIR: claudeDir },
      encoding: "utf8",
    });

    // Control check: with a separate Claude dir, this active Aperture fixture is valid and eligible
    // for Pi-only check, proving overlap rejections below are not false positives from other guards.
    const control = runWith("check-pi", shared, separateClaude);
    assert.equal(control.status, 0, control.stderr);
    assert.match(control.stdout, /models\.json: would change/);
    assert.match(control.stdout, /settings\.json: would change/);
    assert.equal(existsSync(sharedModels), false);
    assert.equal(readFileSync(sharedSettings, "utf8"), sentinel);

    const cases = [
      ["plain", shared, shared],
      ["dotdot-claude", shared, `${shared}/../shared`],
      ["dotdot-pi", `${shared}/nested/..`, shared],
      ["symlinked-claude-dir", shared, sharedLink],
      ["symlinked-pi-dir", sharedLink, shared],
    ];
    const sharedStat = statSync(shared, { bigint: true });
    const upperDir = join(home, "SHARED");
    const upperStat = statSync(upperDir, { bigint: true, throwIfNoEntry: false });
    const caseInsensitiveFs = Boolean(upperStat && upperStat.dev === sharedStat.dev && upperStat.ino === sharedStat.ino);
    if (caseInsensitiveFs) {
      cases.push(["case-alias-claude", shared, upperDir], ["case-alias-pi", upperDir, shared]);
    } else {
      // On case-sensitive filesystems, an absent uppercase sibling is a distinct location.
      assert.equal(runWith("check-pi", shared, upperDir).status, 0);
    }

    for (const [name, piDir, claudeDir] of cases) {
      for (const command of ["check-pi", "apply-pi", "check", "apply"]) {
        const beforeStat = lstatSync(sharedSettings, { bigint: true });
        const beforeBytes = readFileSync(sharedSettings);
        const result = runWith(command, piDir, claudeDir);
        assert.notEqual(result.status, 0, `${name}: ${command}`);
        assert.equal(result.stdout, "", `${name}: ${command}`);
        assert.equal(result.stderr, "Aperture: Pi and Claude settings paths must be different\n", `${name}: ${command}`);
        const afterStat = lstatSync(sharedSettings, { bigint: true });
        assert.equal(afterStat.dev, beforeStat.dev, `${name}: ${command}`);
        assert.equal(afterStat.ino, beforeStat.ino, `${name}: ${command}`);
        assert.equal(afterStat.mtimeNs, beforeStat.mtimeNs, `${name}: ${command}`);
        assert.equal(Buffer.compare(readFileSync(sharedSettings), beforeBytes), 0, `${name}: ${command}`);
        assert.equal(existsSync(sharedModels), false, `${name}: ${command} must not create models.json`);
        noScratchFiles(sharedSettings);
      }
    }
    console.log(`PASS: check-pi/apply-pi and check/apply reject overlapping settings paths without writes (case-alias ${caseInsensitiveFs ? "verified on case-insensitive FS" : "not applicable on case-sensitive FS"})`);
  }
} finally {
  const current = lstatSync(scratch, { throwIfNoEntry: false });
  if (current && current.dev === identity.dev && current.ino === identity.ino) rmSync(scratch, { recursive: true });
}
