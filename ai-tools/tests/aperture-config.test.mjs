#!/usr/bin/env node
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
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
  if (++writes === 3) {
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
    env: { ...env, TEST_MODELS: paths.models, TEST_CLAUDE: paths.claude, INJECT_CONCURRENT: extra.concurrent ? "1" : "0" },
    encoding: "utf8",
  });
  return { paths, run };
}
const json = (path) => JSON.parse(readFileSync(path, "utf8"));
const contents = (paths) => Object.fromEntries(Object.entries(paths).map(([key, path]) => [key, readFileSync(path, "utf8")]));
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
    assert.equal(settings.subagents.agentOverrides.worker.model, "aperture-anthropic/anthropic/claude-sonnet-5.5");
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
      { agentOverridesByProvider: { "github-copilot": { worker: { model: "github-copilot/example" } }, "aperture-anthropic": { worker: { model: "aperture-anthropic/anthropic/claude-sonnet-5.5", thinking: "high" } } } },
      { agentOverrides: { "council-gpt": { model: "aperture-anthropic/openai/gpt-6.1-sol" } } },
      { modelScope: { enforce: true, strict: true, allow: ["APERTURE-ANTHROPIC/*"], agents: { worker: { allow: ["aperture-anthropic/anthropic/claude-*.5"] } } } },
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
} finally {
  const current = lstatSync(scratch, { throwIfNoEntry: false });
  if (current && current.dev === identity.dev && current.ino === identity.ino) rmSync(scratch, { recursive: true });
}
