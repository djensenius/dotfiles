import test from "node:test";
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  COMPANION_DIR_NAME,
  COMPANION_MARKER_NAME,
  FLAG_SELECT_VIRTUAL_MAIN,
  planPiInvocation,
  provisionPrivateCompanion,
  resolveLauncherAgentDir,
  verifyInstalledPiSubagentsOwner,
} from "../bin/pi-aperture-availability.mjs";
import {
  APERTURE_PROVIDER,
  COMMAND_NAME,
  FLAG_CONFIG,
  FLAG_ROLES,
  PREPARE_TOOL_NAME,
  VIRTUAL_MAIN_MODEL_ID,
  VIRTUAL_MAIN_QUALIFIED_ID,
} from "../aperture-availability/src/runtime.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../..");
const LAUNCHER_BIN = path.join(REPO_ROOT, "ai-tools", "bin", "pi-aperture-availability");
const PI_BIN = process.env.APERTURE_TEST_PI_BIN?.trim() || "pi";
const INSTALLED_PI_SUBAGENTS =
  process.env.APERTURE_TEST_PI_SUBAGENTS_DIR?.trim() ||
  path.join(os.homedir(), ".pi", "agent", "npm", "node_modules", "pi-subagents");
const REQUIRE_NATIVE_PI_SMOKE = process.env.APERTURE_REQUIRE_NATIVE_PI_SMOKE === "1";

function cleanRootEnv(overrides = {}) {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (
      key.startsWith("PI_SUBAGENT") ||
      key.startsWith("ANTHROPIC_") ||
      key.startsWith("CLAUDE_CODE_USE_") ||
      key === "PI_CODING_AGENT_DIR" ||
      key === "PI_APERTURE_AVAILABILITY_PI_BIN"
    ) {
      delete env[key];
    }
  }
  return { ...env, ...overrides };
}

function createFakeOwnerTree(agentDir, { version = "0.91.0", name = "pi-subagents", omitPreflight = false, omitAgents = false } = {}) {
  const ownerDir = path.join(agentDir, "npm", "node_modules", "pi-subagents");
  fs.mkdirSync(path.join(ownerDir, "bundle"), { recursive: true });
  if (!omitAgents) {
    fs.mkdirSync(path.join(ownerDir, "agents"), { recursive: true });
    fs.writeFileSync(path.join(ownerDir, "agents", "worker.md"), "---\nname: worker\n---\n");
  }
  fs.writeFileSync(path.join(ownerDir, "bundle", "index.js"), "export default function() {}\n");
  if (!omitPreflight) {
    fs.writeFileSync(path.join(ownerDir, "bundle", "preflight.js"), "export async function resolveSubagentLaunchContract() { return { ok: true }; }\n");
  }
  const pkg = {
    name,
    version,
    type: "module",
    exports: omitPreflight
      ? { ".": { default: "./bundle/index.js" } }
      : {
          ".": { default: "./bundle/index.js" },
          "./preflight": { default: "./bundle/preflight.js" },
        },
  };
  fs.writeFileSync(path.join(ownerDir, "package.json"), JSON.stringify(pkg, null, 2));
  return ownerDir;
}

function createStubPi(binDir) {
  fs.mkdirSync(binDir, { recursive: true });
  const stubPath = path.join(binDir, "pi");
  fs.writeFileSync(
    stubPath,
    `#!/usr/bin/env node
const payload = {
  argv: process.argv.slice(2),
  piCodingAgentDir: process.env.PI_CODING_AGENT_DIR ?? null,
  home: process.env.HOME ?? null,
};
process.stdout.write("STUB_PI:" + JSON.stringify(payload) + "\\n");
`,
    { mode: 0o755 },
  );
  return stubPath;
}

function makeModelsJson() {
  const modelIds = [
    "openai/gpt-6.2-sol",
    "openai/gpt-6.1-sol",
    "openai/gpt-6-luna",
    "google/gemini-4-neon",
    "google/gemini-4-argon",
    "anthropic/claude-sonnet-5.6",
    "anthropic/claude-sonnet-5.5",
    "anthropic/claude-opus-5.5",
    "openai/gpt-6.2-astra",
  ];
  return {
    providers: {
      [APERTURE_PROVIDER]: {
        baseUrl: "http://ai",
        api: "anthropic-messages",
        apiKey: "not-required",
        models: modelIds.map((id) => ({
          id,
          name: id,
          reasoning: true,
          input: ["text", "image"],
          contextWindow: 1_000_000,
          maxTokens: 65_536,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        })),
      },
    },
  };
}

function copyPiSubagentsWithDeps(ownerDir, dstNodeModulesDir) {
  const srcNodeModulesDir = path.dirname(ownerDir);
  fs.mkdirSync(dstNodeModulesDir, { recursive: true });
  const seen = new Set();
  const queue = ["pi-subagents"];
  while (queue.length > 0) {
    const pkgName = queue.shift();
    if (seen.has(pkgName)) continue;
    seen.add(pkgName);
    const srcPkgDir = path.join(srcNodeModulesDir, pkgName);
    const pkgJsonPath = path.join(srcPkgDir, "package.json");
    if (!fs.existsSync(pkgJsonPath)) continue;
    const dstPkgDir = path.join(dstNodeModulesDir, pkgName);
    fs.mkdirSync(path.dirname(dstPkgDir), { recursive: true });
    fs.cpSync(srcPkgDir, dstPkgDir, { recursive: true });
    const pkgData = JSON.parse(fs.readFileSync(pkgJsonPath, "utf8"));
    for (const dep of Object.keys(pkgData.dependencies ?? {})) {
      queue.push(dep);
    }
  }
}

function runLauncher(args, env) {
  return spawnSync(LAUNCHER_BIN, args, {
    encoding: "utf8",
    env,
    timeout: 20_000,
  });
}

function parseStubOutput(result) {
  assert.equal(result.status, 0, `Launcher failed (${result.status}):\nstdout=${result.stdout}\nstderr=${result.stderr}`);
  const line = result.stdout
    .trim()
    .split("\n")
    .find((l) => l.startsWith("STUB_PI:"));
  assert.ok(line, `Expected STUB_PI output, got:\n${result.stdout}`);
  return JSON.parse(line.slice("STUB_PI:".length));
}

// ============================================================================
// PART 1: STUB PI LAUNCHER & PROVISIONING TESTS
// ============================================================================

test("[stub pi launcher] default launch (no role flags / none / off / empty config) preserves physical session, performs zero provisioning, and leaves user files untouched", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-launcher-default-"));
  try {
    const homeDir = path.join(tmp, "home");
    const agentDir = path.join(homeDir, ".pi", "agent");
    fs.mkdirSync(agentDir, { recursive: true });
    const settingsPath = path.join(agentDir, "settings.json");
    const originalSettings = JSON.stringify({ defaultProvider: APERTURE_PROVIDER, defaultModel: "openai/gpt-6.2-sol" }, null, 2);
    fs.writeFileSync(settingsPath, originalSettings);

    const stubPi = createStubPi(path.join(tmp, "bin"));
    const env = cleanRootEnv({ HOME: homeDir, PI_APERTURE_AVAILABILITY_PI_BIN: stubPi });

    // 1. Default launch with no flags at all (even without pi-subagents installed!)
    const def = parseStubOutput(runLauncher(["--no-session", "--mode", "rpc"], env));
    assert.deepEqual(def.argv, ["--no-session", "--mode", "rpc"]);
    assert.equal(fs.existsSync(path.join(agentDir, COMPANION_DIR_NAME)), false);
    assert.equal(fs.readFileSync(settingsPath, "utf8"), originalSettings);

    // 2. Explicit --aperture-availability-roles off / none
    for (const disabledVal of ["off", "none"]) {
      const offRes = parseStubOutput(runLauncher([`--${FLAG_ROLES}`, disabledVal, "--no-session"], env));
      assert.deepEqual(offRes.argv, ["--no-session"]);
      assert.equal(fs.existsSync(path.join(agentDir, COMPANION_DIR_NAME)), false);
    }

    // 3. Valid config with empty enabledRoles: []
    const emptyCfg = path.join(tmp, "empty-policy.json");
    fs.writeFileSync(emptyCfg, JSON.stringify({ version: 1, enabledRoles: [] }));
    const emptyRes = parseStubOutput(runLauncher([`--${FLAG_CONFIG}`, emptyCfg, "--no-session"], env));
    assert.deepEqual(emptyRes.argv, ["--no-session"]);
    assert.equal(fs.existsSync(path.join(agentDir, COMPANION_DIR_NAME)), false);
    assert.equal(fs.readFileSync(settingsPath, "utf8"), originalSettings);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("[stub pi launcher] explicit role opt-in, main virtual selection vs explicit physical --model, non-standard agentDir precedence, and idempotency", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-launcher-optin-"));
  try {
    const homeDir = path.join(tmp, "home");
    const envAgentDir = path.join(tmp, "env-agent");
    const flagAgentDir = path.join(tmp, "flag-agent");
    fs.mkdirSync(homeDir, { recursive: true });
    fs.mkdirSync(envAgentDir, { recursive: true });
    fs.mkdirSync(flagAgentDir, { recursive: true });

    const envOwner = createFakeOwnerTree(envAgentDir, { version: "0.91.0" });
    const flagOwner = createFakeOwnerTree(flagAgentDir, { version: "0.91.3" });

    const envSettingsPath = path.join(envAgentDir, "settings.json");
    const envSettingsContent = JSON.stringify({ defaultProvider: APERTURE_PROVIDER, defaultModel: "openai/gpt-6.2-sol", localKey: "keep" });
    fs.writeFileSync(envSettingsPath, envSettingsContent);

    const stubPi = createStubPi(path.join(tmp, "bin"));
    const env = cleanRootEnv({
      HOME: homeDir,
      PI_CODING_AGENT_DIR: envAgentDir,
      PI_APERTURE_AVAILABILITY_PI_BIN: stubPi,
    });

    // 1. Main role opt-in WITHOUT --select-virtual-main does NOT inject --model
    const mainOnly = parseStubOutput(runLauncher([`--${FLAG_ROLES}`, "main", "--no-session"], env));
    const expectedEnvEntry = path.join(fs.realpathSync(envAgentDir), COMPANION_DIR_NAME, "aperture-availability", "src", "index.mjs");
    assert.deepEqual(mainOnly.argv, ["-e", expectedEnvEntry, `--${FLAG_ROLES}`, "main", "--no-session"]);
    assert.equal(mainOnly.argv.includes("--model"), false);
    const linkTarget = fs.realpathSync(path.join(envAgentDir, COMPANION_DIR_NAME, "aperture-availability", "node_modules", "pi-subagents"));
    assert.equal(linkTarget, fs.realpathSync(envOwner));
    assert.equal(fs.existsSync(path.join(envAgentDir, "extensions")), false, "Must never install into ambient extensions/");
    assert.equal(fs.existsSync(path.join(REPO_ROOT, "ai-tools", "aperture-availability", "node_modules")), false, "Must never write node_modules into repo");
    assert.equal(fs.readFileSync(envSettingsPath, "utf8"), envSettingsContent);

    // 2. Main role opt-in WITH --select-virtual-main injects --model BEFORE forwarded args and BEFORE '--'
    const mainVirtual = parseStubOutput(
      runLauncher([`--${FLAG_ROLES}`, "main", `--${FLAG_SELECT_VIRTUAL_MAIN}`, "--no-session", "--", "- literal prompt"], env),
    );
    assert.deepEqual(mainVirtual.argv, [
      "-e",
      expectedEnvEntry,
      "--model",
      VIRTUAL_MAIN_QUALIFIED_ID,
      `--${FLAG_ROLES}`,
      "main",
      "--no-session",
      "--",
      "- literal prompt",
    ]);

    // 3. Explicit physical --model is preserved untouched alongside main/worker/researcher opt-in
    const physicalPin = parseStubOutput(
      runLauncher(
        [`--${FLAG_ROLES}`, "main,worker,researcher", "--model", `${APERTURE_PROVIDER}/openai/gpt-6.1-sol`, "--no-session"],
        env,
      ),
    );
    assert.deepEqual(physicalPin.argv, [
      "-e",
      expectedEnvEntry,
      `--${FLAG_ROLES}`,
      "main,worker,researcher",
      "--model",
      `${APERTURE_PROVIDER}/openai/gpt-6.1-sol`,
      "--no-session",
    ]);

    // 4. --agent-dir overrides PI_CODING_AGENT_DIR and HOME; idempotent second run succeeds
    const cfgPath = path.join(tmp, "policy.json");
    fs.writeFileSync(cfgPath, JSON.stringify({ version: 1, enabledRoles: ["worker", "researcher"] }));
    const flagRes1 = parseStubOutput(runLauncher(["--agent-dir", flagAgentDir, `--${FLAG_CONFIG}`, cfgPath], env));
    const flagRes2 = parseStubOutput(runLauncher(["--agent-dir", flagAgentDir, `--${FLAG_CONFIG}`, cfgPath], env));
    const expectedFlagEntry = path.join(fs.realpathSync(flagAgentDir), COMPANION_DIR_NAME, "aperture-availability", "src", "index.mjs");
    assert.deepEqual(flagRes1.argv, ["-e", expectedFlagEntry, "--agent-dir", flagAgentDir, `--${FLAG_CONFIG}`, cfgPath]);
    assert.deepEqual(flagRes2.argv, flagRes1.argv);
    assert.equal(
      fs.realpathSync(path.join(flagAgentDir, COMPANION_DIR_NAME, "aperture-availability", "node_modules", "pi-subagents")),
      fs.realpathSync(flagOwner),
    );

    // 5. Agent directory resolution helper respects exact precedence: --agent-dir > PI_CODING_AGENT_DIR > HOME
    assert.equal(resolveLauncherAgentDir({ agentDirFlag: flagAgentDir, env }), path.resolve(flagAgentDir));
    assert.equal(resolveLauncherAgentDir({ env }), path.resolve(envAgentDir));
    assert.equal(resolveLauncherAgentDir({ env: { HOME: homeDir } }), path.join(path.resolve(homeDir), ".pi", "agent"));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("[stub pi launcher] fails closed with clear errors and zero overwrites on bad flags, child env, missing/wrong owners, conflicts, and untrusted symlinks", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aperture-launcher-errors-"));
  try {
    const stubPi = createStubPi(path.join(tmp, "bin"));
    const goodAgent = path.join(tmp, "good-agent");
    fs.mkdirSync(goodAgent, { recursive: true });
    createFakeOwnerTree(goodAgent, { version: "0.91.0" });
    const baseEnv = cleanRootEnv({
      HOME: path.join(tmp, "home"),
      PI_CODING_AGENT_DIR: goodAgent,
      PI_APERTURE_AVAILABILITY_PI_BIN: stubPi,
    });

    // 1. Flag & policy rejections
    const cfgPath = path.join(tmp, "policy.json");
    fs.writeFileSync(cfgPath, JSON.stringify({ version: 1, enabledRoles: ["worker"] }));

    // --select-virtual-main without main enabled
    let res = runLauncher([`--${FLAG_ROLES}`, "worker", `--${FLAG_SELECT_VIRTUAL_MAIN}`], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /requires 'main' to be enabled/i);

    // --select-virtual-main combined with explicit --model or --provider
    res = runLauncher([`--${FLAG_ROLES}`, "main", `--${FLAG_SELECT_VIRTUAL_MAIN}`, "--model", "openai/gpt-6.2-sol"], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /Cannot combine --select-virtual-main/i);

    res = runLauncher([`--${FLAG_ROLES}`, "main", `--${FLAG_SELECT_VIRTUAL_MAIN}`, "--provider", APERTURE_PROVIDER], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /Cannot combine --select-virtual-main/i);

    // Both --aperture-availability-roles and --aperture-availability-config
    res = runLauncher([`--${FLAG_ROLES}`, "main", `--${FLAG_CONFIG}`, cfgPath], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /Specify at most one/i);

    // Unapproved role
    res = runLauncher([`--${FLAG_ROLES}`, "reviewer"], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /Unsupported Aperture availability role/i);

    // Empty config path
    res = runLauncher([`--${FLAG_CONFIG}`, ""], baseEnv);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /non-empty/i);

    // PI_SUBAGENT_CHILD=1 blocked
    res = runLauncher([`--${FLAG_ROLES}`, "main"], { ...baseEnv, PI_SUBAGENT_CHILD: "1" });
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /PI_SUBAGENT_CHILD=1/i);

    // Missing/non-executable pi binary
    res = runLauncher([`--${FLAG_ROLES}`, "main"], { ...baseEnv, PI_APERTURE_AVAILABILITY_PI_BIN: path.join(tmp, "no-such-pi") });
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /not an executable file/i);

    // 2. Missing agentDir & symlinked agentDir
    const missingAgent = path.join(tmp, "does-not-exist-agent");
    assert.equal(verifyInstalledPiSubagentsOwner(missingAgent).code, "agent_dir_missing");
    assert.equal(fs.existsSync(missingAgent), false);

    const symlinkAgent = path.join(tmp, "symlink-agent");
    fs.symlinkSync(goodAgent, symlinkAgent, "dir");
    assert.equal(verifyInstalledPiSubagentsOwner(symlinkAgent).code, "untrusted_symlink_path");

    // 3. Missing owner & wrong owner versions (0.90.9, 0.92.0, 0.91.0-alpha.1) & missing preflight/agents
    const emptyAgent = path.join(tmp, "empty-agent");
    fs.mkdirSync(emptyAgent, { recursive: true });
    assert.equal(verifyInstalledPiSubagentsOwner(emptyAgent).code, "owner_missing");

    for (const badVer of ["0.90.9", "0.92.0", "1.0.0", "0.91.0-alpha.1"]) {
      const badVerAgent = path.join(tmp, `bad-ver-${badVer}`);
      fs.mkdirSync(badVerAgent, { recursive: true });
      createFakeOwnerTree(badVerAgent, { version: badVer });
      const chk = verifyInstalledPiSubagentsOwner(badVerAgent);
      assert.equal(chk.ok, false, `Expected failure for version ${badVer}`);
      assert.equal(chk.code, "unsupported_owner_version");
      assert.equal(fs.existsSync(path.join(badVerAgent, COMPANION_DIR_NAME)), false);
    }

    const noPreflightAgent = path.join(tmp, "no-preflight");
    fs.mkdirSync(noPreflightAgent, { recursive: true });
    createFakeOwnerTree(noPreflightAgent, { omitPreflight: true });
    assert.equal(verifyInstalledPiSubagentsOwner(noPreflightAgent).code, "invalid_owner");

    // 4. Untrusted symlink along npm/node_modules/pi-subagents
    const evilOwner = path.join(tmp, "evil-owner");
    fs.mkdirSync(path.join(evilOwner, "bundle"), { recursive: true });
    fs.mkdirSync(path.join(evilOwner, "agents"), { recursive: true });
    fs.writeFileSync(path.join(evilOwner, "bundle", "preflight.js"), "");
    fs.writeFileSync(
      path.join(evilOwner, "package.json"),
      JSON.stringify({ name: "pi-subagents", version: "0.91.0", exports: { "./preflight": "./bundle/preflight.js" } }),
    );
    const symlinkOwnerAgent = path.join(tmp, "symlink-owner-agent");
    fs.mkdirSync(path.join(symlinkOwnerAgent, "npm", "node_modules"), { recursive: true });
    fs.symlinkSync(evilOwner, path.join(symlinkOwnerAgent, "npm", "node_modules", "pi-subagents"), "dir");
    assert.equal(verifyInstalledPiSubagentsOwner(symlinkOwnerAgent).code, "untrusted_symlink_path");

    // 5. Unowned companion directory conflict -> fails clear, preserves user file untouched
    const unownedAgent = path.join(tmp, "unowned-agent");
    fs.mkdirSync(unownedAgent, { recursive: true });
    createFakeOwnerTree(unownedAgent, { version: "0.91.0" });
    const unownedDir = path.join(unownedAgent, COMPANION_DIR_NAME);
    fs.mkdirSync(unownedDir, { recursive: true });
    const userNote = path.join(unownedDir, "user-file.txt");
    fs.writeFileSync(userNote, "do not overwrite");
    const unownedRes = provisionPrivateCompanion({ agentDir: unownedAgent });
    assert.equal(unownedRes.ok, false);
    assert.equal(unownedRes.code, "companion_conflict");
    assert.equal(fs.readFileSync(userNote, "utf8"), "do not overwrite");
    assert.equal(fs.existsSync(path.join(unownedDir, COMPANION_MARKER_NAME)), false);

    // 6. Symlinked companion root -> fails clear, no overwrite
    const symCompAgent = path.join(tmp, "sym-comp-agent");
    fs.mkdirSync(symCompAgent, { recursive: true });
    createFakeOwnerTree(symCompAgent, { version: "0.91.0" });
    const outsideTarget = path.join(tmp, "outside-target");
    fs.mkdirSync(outsideTarget, { recursive: true });
    fs.symlinkSync(outsideTarget, path.join(symCompAgent, COMPANION_DIR_NAME), "dir");
    assert.equal(provisionPrivateCompanion({ agentDir: symCompAgent }).code, "untrusted_symlink_path");
    assert.deepEqual(fs.readdirSync(outsideTarget), []);

    // 7. Link conflict at node_modules/pi-subagents (wrong symlink target AND real directory) -> fails clear, no overwrite
    const linkConflictAgent = path.join(tmp, "link-conflict-agent");
    fs.mkdirSync(linkConflictAgent, { recursive: true });
    createFakeOwnerTree(linkConflictAgent, { version: "0.91.0" });
    const firstProv = provisionPrivateCompanion({ agentDir: linkConflictAgent });
    assert.equal(firstProv.ok, true);

    // Replace symlink with wrong target
    fs.unlinkSync(firstProv.linkPath);
    fs.symlinkSync(evilOwner, firstProv.linkPath, "dir");
    const wrongLink = provisionPrivateCompanion({ agentDir: linkConflictAgent });
    assert.equal(wrongLink.ok, false);
    assert.equal(wrongLink.code, "link_conflict");
    assert.equal(fs.readlinkSync(firstProv.linkPath), evilOwner, "Conflicting symlink must NOT be overwritten");

    // Replace symlink with real directory containing user data
    fs.unlinkSync(firstProv.linkPath);
    fs.mkdirSync(firstProv.linkPath, { recursive: true });
    fs.writeFileSync(path.join(firstProv.linkPath, "keep.txt"), "keep-me");
    const realDirConflict = provisionPrivateCompanion({ agentDir: linkConflictAgent });
    assert.equal(realDirConflict.ok, false);
    assert.equal(realDirConflict.code, "link_conflict");
    assert.equal(fs.readFileSync(path.join(firstProv.linkPath, "keep.txt"), "utf8"), "keep-me");

    // 8. Symlink conflict on a managed src file -> fails clear, no overwrite
    const srcSymAgent = path.join(tmp, "src-sym-agent");
    fs.mkdirSync(srcSymAgent, { recursive: true });
    createFakeOwnerTree(srcSymAgent, { version: "0.91.0" });
    const srcProv = provisionPrivateCompanion({ agentDir: srcSymAgent });
    assert.equal(srcProv.ok, true);
    const victimFile = path.join(tmp, "victim.txt");
    fs.writeFileSync(victimFile, "victim-intact");
    fs.unlinkSync(srcProv.entryPath);
    fs.symlinkSync(victimFile, srcProv.entryPath, "file");
    const symFileRes = provisionPrivateCompanion({ agentDir: srcSymAgent });
    assert.equal(symFileRes.ok, false);
    assert.equal(symFileRes.code, "untrusted_symlink_path");
    assert.equal(fs.readFileSync(victimFile, "utf8"), "victim-intact");

    // 9. planPiInvocation works without mutating goodAgent when disabled
    const disabledPlan = planPiInvocation({ argv: ["--version"], env: baseEnv });
    assert.equal(disabledPlan.ok, true);
    assert.equal(disabledPlan.enabled, false);
    assert.equal(fs.existsSync(path.join(goodAgent, COMPANION_DIR_NAME)), false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// ============================================================================
// PART 2: NATIVE PI LAUNCHER INTEGRATION TESTS (REAL PI BINARY + REAL pi-subagents 0.91.x)
// ============================================================================

const nativePiReady = (() => {
  const probe = spawnSync(PI_BIN, ["--version"], { encoding: "utf8", timeout: 5000 });
  const piOk = probe.status === 0;
  const ownerOk = fs.existsSync(path.join(INSTALLED_PI_SUBAGENTS, "package.json"));
  return { piOk, ownerOk, ready: piOk && ownerOk };
})();

test(
  "[native Pi launcher integration] production launcher preserves physical default by default, enables virtual main only when requested, respects explicit physical --model, and keeps companion non-ambient (zero generation)",
  { skip: !REQUIRE_NATIVE_PI_SMOKE && !nativePiReady.ready },
  () => {
    assert.equal(
      nativePiReady.piOk,
      true,
      `Native Pi binary '${PI_BIN}' is unavailable (APERTURE_REQUIRE_NATIVE_PI_SMOKE=1)`,
    );
    assert.equal(
      nativePiReady.ownerOk,
      true,
      `Installed pi-subagents package missing at '${INSTALLED_PI_SUBAGENTS}' (APERTURE_REQUIRE_NATIVE_PI_SMOKE=1)`,
    );

    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "pi-aperture-launcher-native-"));
    try {
      const homeDir = path.join(tmp, "home");
      const agentDir = path.join(tmp, "agent");
      fs.mkdirSync(homeDir, { recursive: true });
      fs.mkdirSync(agentDir, { recursive: true });

      // Copy verified pi-subagents + runtime deps into isolated temp agentDir/npm/node_modules (never touching ~/.pi)
      copyPiSubagentsWithDeps(INSTALLED_PI_SUBAGENTS, path.join(agentDir, "npm", "node_modules"));
      const subagentsExtPath = path.join(agentDir, "npm", "node_modules", "pi-subagents", "bundle", "index.js");

      const modelsContent = JSON.stringify(makeModelsJson(), null, 2);
      const settingsContent = JSON.stringify(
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
      );
      fs.writeFileSync(path.join(agentDir, "models.json"), modelsContent);
      fs.writeFileSync(path.join(agentDir, "settings.json"), settingsContent);

      const resolvedPiBin = path.isAbsolute(PI_BIN)
        ? PI_BIN
        : spawnSync("which", [PI_BIN], { encoding: "utf8" }).stdout.trim() || PI_BIN;
      const env = cleanRootEnv({
        HOME: homeDir,
        PI_CODING_AGENT_DIR: agentDir,
        PI_APERTURE_AVAILABILITY_PI_BIN: resolvedPiBin,
      });

      const runRpc = (args, inputLines) => {
        const res = spawnSync(LAUNCHER_BIN, args, {
          input: `${inputLines.join("\n")}\n`,
          encoding: "utf8",
          env,
          timeout: 20_000,
        });
        assert.equal(res.status, 0, `Launcher RPC failed (${res.status}):\nstdout=${res.stdout}\nstderr=${res.stderr}`);
        return {
          res,
          events: res.stdout
            .trim()
            .split("\n")
            .filter(Boolean)
            .map((line) => JSON.parse(line)),
        };
      };

      // 1. Default launch (NO role flags): physical default preserved, zero companion dir created, zero virtual model
      const defRpc = runRpc(["--no-extensions", "--no-session", "--mode", "rpc"], ['{"type":"get_state"}', '{"type":"get_commands"}']);
      const defState = defRpc.events.find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(defState?.success, true);
      assert.equal(defState.data.model.provider, APERTURE_PROVIDER);
      assert.equal(defState.data.model.id, "openai/gpt-6.2-sol");
      assert.equal(defState.data.model.api, "anthropic-messages");
      const defCmds = defRpc.events.find((e) => e.type === "response" && e.command === "get_commands");
      assert.equal(defCmds.data.commands.some((c) => c.name === COMMAND_NAME), false);
      assert.equal(fs.existsSync(path.join(agentDir, COMPANION_DIR_NAME)), false);

      // 2. Main role opted in WITHOUT --select-virtual-main: physical default STILL unchanged, virtual listed on demand
      const mainPhysicalRpc = runRpc(
        [`--${FLAG_ROLES}`, "main", "--no-extensions", "--no-session", "--mode", "rpc"],
        ['{"type":"get_state"}'],
      );
      const mainPhysicalState = mainPhysicalRpc.events.find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(mainPhysicalState?.success, true);
      assert.equal(mainPhysicalState.data.model.provider, APERTURE_PROVIDER);
      assert.equal(mainPhysicalState.data.model.id, "openai/gpt-6.2-sol");
      assert.equal(mainPhysicalState.data.model.api, "anthropic-messages");

      const listVirtual = runLauncher([`--${FLAG_ROLES}`, "main", "--no-extensions", "--list-models", VIRTUAL_MAIN_MODEL_ID], env);
      assert.equal(listVirtual.status, 0, listVirtual.stderr);
      assert.match(listVirtual.stdout, new RegExp(`${APERTURE_PROVIDER}\\s+${VIRTUAL_MAIN_MODEL_ID}`));

      // 3. Explicit --select-virtual-main + worker,researcher: selects virtual main, registers /aperture-availability & prepare tool, zero generation
      const virtualRpc = runRpc(
        [
          `--${FLAG_ROLES}`,
          "main,worker,researcher",
          `--${FLAG_SELECT_VIRTUAL_MAIN}`,
          "--no-extensions",
          "--no-session",
          "-e",
          subagentsExtPath,
          "--mode",
          "rpc",
        ],
        ['{"type":"get_state"}', `{"type":"prompt","message":"/${COMMAND_NAME}"}`],
      );
      const virtualState = virtualRpc.events.find((e) => e.type === "response" && e.command === "get_state");
      assert.equal(virtualState?.success, true);
      assert.equal(virtualState.data.model.provider, APERTURE_PROVIDER);
      assert.equal(virtualState.data.model.id, VIRTUAL_MAIN_MODEL_ID);
      assert.equal(virtualState.data.model.api, "pi-virtual");

      const notifyEvt = virtualRpc.events.find((e) => e.type === "extension_ui_request" && e.method === "notify");
      assert.ok(notifyEvt, "Expected /aperture-availability notify output");
      assert.match(notifyEvt.message, /enabledRoles: main, worker, researcher/);
      assert.match(notifyEvt.message, /zero requests performed/);

      // 4. Explicit physical --model respected even with main,worker enabled (including retained Sonnet 5.5 pin)
      for (const pinnedId of ["openai/gpt-6.1-sol", "anthropic/claude-sonnet-5.5"]) {
        const explicitPinRpc = runRpc(
          [
            `--${FLAG_ROLES}`,
            "main,worker",
            "--model",
            `${APERTURE_PROVIDER}/${pinnedId}`,
            "--no-extensions",
            "--no-session",
            "--mode",
            "rpc",
          ],
          ['{"type":"get_state"}'],
        );
        const explicitPinState = explicitPinRpc.events.find((e) => e.type === "response" && e.command === "get_state");
        assert.equal(explicitPinState?.success, true);
        assert.equal(explicitPinState.data.model.id, pinnedId);
        assert.equal(explicitPinState.data.model.api, "anthropic-messages");
      }

      // 5. Config file opt-in verifies prepare tool registration and preserves user files & non-ambient layout
      const policyPath = path.join(tmp, "policy.json");
      fs.writeFileSync(policyPath, JSON.stringify({ version: 1, enabledRoles: ["worker", "researcher"] }));
      const toolProbePath = path.join(tmp, "tool-probe.mjs");
      fs.writeFileSync(
        toolProbePath,
        `export default function(pi) {
          pi.on("session_start", () => {
            const names = pi.getAllTools().map((t) => t.name);
            console.error("LAUNCHER_PROBE:" + JSON.stringify({
              hasPrepareTool: names.includes(${JSON.stringify(PREPARE_TOOL_NAME)}),
              hasSubagent: names.includes("subagent"),
            }));
          });
        }\n`,
      );
      const cfgRpc = runRpc(
        [
          `--${FLAG_CONFIG}`,
          policyPath,
          "--no-extensions",
          "--no-session",
          "-e",
          subagentsExtPath,
          "-e",
          toolProbePath,
          "--mode",
          "rpc",
        ],
        ['{"type":"get_state"}'],
      );
      const probeLine = cfgRpc.res.stderr
        .split("\n")
        .find((l) => l.startsWith("LAUNCHER_PROBE:"));
      assert.ok(probeLine, `Expected LAUNCHER_PROBE output, got stderr:\n${cfgRpc.res.stderr}`);
      const probe = JSON.parse(probeLine.slice("LAUNCHER_PROBE:".length));
      assert.equal(probe.hasPrepareTool, true);
      assert.equal(probe.hasSubagent, true);

      // User files and ambient extensions/ remain completely untouched
      assert.equal(fs.readFileSync(path.join(agentDir, "models.json"), "utf8"), modelsContent);
      assert.equal(fs.readFileSync(path.join(agentDir, "settings.json"), "utf8"), settingsContent);
      assert.equal(fs.existsSync(path.join(agentDir, "extensions")), false, "Companion must stay non-ambient");
      assert.equal(fs.existsSync(path.join(REPO_ROOT, "ai-tools", "aperture-availability", "node_modules")), false);
    } finally {
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  },
);
