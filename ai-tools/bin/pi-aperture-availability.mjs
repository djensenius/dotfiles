import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import {
  APPROVED_ROLES,
  FLAG_CONFIG,
  FLAG_ROLES,
  POLICY_SCHEMA_VERSION,
  VIRTUAL_MAIN_QUALIFIED_ID,
  isPlainObject,
  loadPolicyFromConfigFile,
  parseRolesCsv,
  validatePolicyObject,
} from "../aperture-availability/src/policy.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
export const DEFAULT_REPO_ROOT = path.resolve(__dirname, "../..");

export const COMPANION_DIR_NAME = "aperture-availability-companion";
export const COMPANION_MARKER_NAME = ".managed-companion.json";
export const COMPANION_MARKER_OWNER = "dotfiles/ai-tools/bin/pi-aperture-availability";
export const COMPANION_SCHEMA_VERSION = 1;
export const FLAG_SELECT_VIRTUAL_MAIN = "select-virtual-main";
export const FLAG_LAUNCHER_HELP = "aperture-availability-help";
export const SUPPORTED_PI_SUBAGENTS_VERSION_RE = /^0\.91\.\d+$/;

const MANAGED_LIB_FILES = Object.freeze(["aperture-availability.mjs"]);
const MANAGED_SRC_FILES = Object.freeze([
  "index.mjs",
  "main-router.mjs",
  "pi-subagents-preflight.mjs",
  "policy.mjs",
  "preflight-adapter.mjs",
  "runtime.mjs",
  "subagent-router.mjs",
]);

const PI_VALUE_FLAGS = new Set([
  "--provider",
  "--model",
  "--api-key",
  "--system-prompt",
  "--append-system-prompt",
  "--mode",
  "--session",
  "--session-id",
  "--fork",
  "--session-dir",
  "--agent-dir",
  "--name",
  "-n",
  "--models",
  "--tools",
  "-t",
  "--exclude-tools",
  "-xt",
  "--thinking",
  "--extension",
  "-e",
  "--skill",
  "--prompt-template",
  "--theme",
  "--use-theme",
  "--export",
]);

function fail(code, message) {
  return Object.freeze({ ok: false, code, message });
}

function safeLstat(filePath) {
  try {
    return fs.lstatSync(filePath);
  } catch (err) {
    if (err && err.code === "ENOENT") return null;
    throw err;
  }
}

function safeRealpath(filePath) {
  try {
    return fs.realpathSync(filePath);
  } catch {
    return null;
  }
}

function isPathInside(rootDir, targetPath) {
  const rel = path.relative(rootDir, targetPath);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function isExecutableFile(candidate) {
  if (typeof candidate !== "string" || !candidate.trim()) return false;
  try {
    const st = fs.statSync(candidate);
    if (!st.isFile()) return false;
    fs.accessSync(candidate, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

export function formatLauncherHelp() {
  return [
    "Usage: pi-aperture-availability [launcher/opt-in flags] [pi options] [--] [pi args...]",
    "",
    "Explicit root-only opt-in launcher for Aperture availability routing in Pi.",
    "Disabled by default: running with no role flags launches Pi with existing physical defaults and zero discovery.",
    "",
    "Opt-in flags (mutually exclusive):",
    `  --${FLAG_ROLES} <csv>       Roles to enable: subset of ${APPROVED_ROLES.join(",")} (or none/off)`,
    `  --${FLAG_CONFIG} <path>     Validated JSON policy file (version ${POLICY_SCHEMA_VERSION})`,
    `  --${FLAG_SELECT_VIRTUAL_MAIN}           Select ${VIRTUAL_MAIN_QUALIFIED_ID} (requires main enabled; conflicts with --model/--provider)`,
    `  --${FLAG_LAUNCHER_HELP}    Show this help message`,
    "",
    "Environment:",
    "  PI_CODING_AGENT_DIR              Pi agent directory (overridden by --agent-dir)",
    "  PI_APERTURE_AVAILABILITY_PI_BIN  Explicit Pi executable path override",
  ].join("\n");
}

export function parseLauncherArgs(argv) {
  if (!Array.isArray(argv)) {
    return fail("invalid_args", "Launcher arguments must be an array.");
  }

  if (argv.length === 1 && (argv[0] === "--help" || argv[0] === "-h" || argv[0] === `--${FLAG_LAUNCHER_HELP}`)) {
    return Object.freeze({ ok: true, help: true });
  }

  const rolesLong = `--${FLAG_ROLES}`;
  const configLong = `--${FLAG_CONFIG}`;
  const selectVirtualLong = `--${FLAG_SELECT_VIRTUAL_MAIN}`;
  const helpLong = `--${FLAG_LAUNCHER_HELP}`;

  let rolesFlag;
  let configFlag;
  let agentDirFlag;
  let selectVirtualMain = false;
  let hasExplicitModel = false;
  let hasExplicitProvider = false;

  const forwardedArgs = [];
  const disabledForwardedArgs = [];

  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === "--") {
      forwardedArgs.push(...argv.slice(i));
      disabledForwardedArgs.push(...argv.slice(i));
      break;
    }

    if (token === helpLong) {
      return Object.freeze({ ok: true, help: true });
    }

    if (token === selectVirtualLong) {
      selectVirtualMain = true;
      continue;
    }

    if (token === rolesLong || token.startsWith(`${rolesLong}=`)) {
      if (rolesFlag !== undefined) {
        return fail("invalid_policy", `Duplicate ${rolesLong} flag.`);
      }
      if (token.startsWith(`${rolesLong}=`)) {
        rolesFlag = token.slice(rolesLong.length + 1);
      } else {
        if (i + 1 >= argv.length) {
          return fail("invalid_policy", `Missing value for ${rolesLong}.`);
        }
        rolesFlag = argv[++i];
      }
      forwardedArgs.push(rolesLong, rolesFlag);
      continue;
    }

    if (token === configLong || token.startsWith(`${configLong}=`)) {
      if (configFlag !== undefined) {
        return fail("invalid_policy", `Duplicate ${configLong} flag.`);
      }
      if (token.startsWith(`${configLong}=`)) {
        configFlag = token.slice(configLong.length + 1);
      } else {
        if (i + 1 >= argv.length) {
          return fail("invalid_policy", `Missing value for ${configLong}.`);
        }
        configFlag = argv[++i];
      }
      if (!configFlag.trim()) {
        return fail("invalid_policy", `${configLong} path must be non-empty.`);
      }
      const resolvedConfig = path.resolve(configFlag.trim());
      forwardedArgs.push(configLong, resolvedConfig);
      continue;
    }

    if (token === "--agent-dir" || token.startsWith("--agent-dir=")) {
      if (agentDirFlag !== undefined) {
        return fail("invalid_args", "Duplicate --agent-dir flag.");
      }
      let value;
      if (token.startsWith("--agent-dir=")) {
        value = token.slice("--agent-dir=".length);
        forwardedArgs.push(token);
        disabledForwardedArgs.push(token);
      } else {
        if (i + 1 >= argv.length) {
          return fail("invalid_args", "Missing value for --agent-dir.");
        }
        value = argv[++i];
        forwardedArgs.push("--agent-dir", value);
        disabledForwardedArgs.push("--agent-dir", value);
      }
      if (!value.trim()) {
        return fail("invalid_args", "--agent-dir value must be non-empty.");
      }
      agentDirFlag = value.trim();
      continue;
    }

    if (token === "--model" || token.startsWith("--model=")) {
      hasExplicitModel = true;
      if (token === "--model") {
        if (i + 1 >= argv.length) {
          return fail("invalid_args", "Missing value for --model.");
        }
        const val = argv[++i];
        forwardedArgs.push(token, val);
        disabledForwardedArgs.push(token, val);
      } else {
        forwardedArgs.push(token);
        disabledForwardedArgs.push(token);
      }
      continue;
    }

    if (token === "--provider" || token.startsWith("--provider=")) {
      hasExplicitProvider = true;
      if (token === "--provider") {
        if (i + 1 >= argv.length) {
          return fail("invalid_args", "Missing value for --provider.");
        }
        const val = argv[++i];
        forwardedArgs.push(token, val);
        disabledForwardedArgs.push(token, val);
      } else {
        forwardedArgs.push(token);
        disabledForwardedArgs.push(token);
      }
      continue;
    }

    if (PI_VALUE_FLAGS.has(token)) {
      forwardedArgs.push(token);
      disabledForwardedArgs.push(token);
      if (i + 1 < argv.length) {
        const val = argv[++i];
        forwardedArgs.push(val);
        disabledForwardedArgs.push(val);
      }
      continue;
    }

    forwardedArgs.push(token);
    disabledForwardedArgs.push(token);
  }

  return Object.freeze({
    ok: true,
    help: false,
    rolesFlag,
    configFlag,
    agentDirFlag,
    selectVirtualMain,
    hasExplicitModel,
    hasExplicitProvider,
    forwardedArgs,
    disabledForwardedArgs,
  });
}

export function resolveLauncherAgentDir({ agentDirFlag, env = process.env } = {}) {
  if (typeof agentDirFlag === "string" && agentDirFlag.trim()) {
    return path.resolve(agentDirFlag.trim());
  }
  if (typeof env?.PI_CODING_AGENT_DIR === "string" && env.PI_CODING_AGENT_DIR.trim()) {
    return path.resolve(env.PI_CODING_AGENT_DIR.trim());
  }
  const home = typeof env?.HOME === "string" && env.HOME.trim() ? env.HOME.trim() : os.homedir();
  return path.join(path.resolve(home), ".pi", "agent");
}

function resolvePreflightExportRelPath(pkg) {
  const exportsField = pkg?.exports;
  if (!isPlainObject(exportsField)) return null;
  const entry = exportsField["./preflight"];
  if (typeof entry === "string") return entry;
  if (isPlainObject(entry)) {
    if (typeof entry.import === "string") return entry.import;
    if (typeof entry.default === "string") return entry.default;
  }
  return null;
}

export function verifyInstalledPiSubagentsOwner(agentDir) {
  if (typeof agentDir !== "string" || !agentDir.trim()) {
    return fail("invalid_agent_dir", "Pi agent directory path must be non-empty.");
  }

  const resolvedAgentDir = path.resolve(agentDir);
  const agentStat = safeLstat(resolvedAgentDir);
  if (!agentStat) {
    return fail(
      "agent_dir_missing",
      `Pi agent directory '${resolvedAgentDir}' does not exist; install Pi and pi-subagents 0.91.x first.`,
    );
  }
  if (agentStat.isSymbolicLink()) {
    return fail(
      "untrusted_symlink_path",
      `Refusing symlinked Pi agent directory '${resolvedAgentDir}'.`,
    );
  }
  if (!agentStat.isDirectory()) {
    return fail("invalid_agent_dir", `Pi agent path '${resolvedAgentDir}' is not a directory.`);
  }

  const realAgentDir = safeRealpath(resolvedAgentDir);
  if (!realAgentDir) {
    return fail("invalid_agent_dir", `Unable to resolve Pi agent directory '${resolvedAgentDir}'.`);
  }

  const npmDir = path.join(realAgentDir, "npm");
  const nodeModulesDir = path.join(npmDir, "node_modules");
  const ownerDir = path.join(nodeModulesDir, "pi-subagents");

  for (const [label, dirPath] of [
    ["npm directory", npmDir],
    ["npm/node_modules directory", nodeModulesDir],
    ["managed pi-subagents directory", ownerDir],
  ]) {
    const st = safeLstat(dirPath);
    if (!st) {
      return fail(
        "owner_missing",
        `Managed 'pi-subagents' 0.91.x is not installed at '${ownerDir}' (missing ${label}). Install it via 'pi install npm:pi-subagents' first.`,
      );
    }
    if (st.isSymbolicLink()) {
      return fail(
        "untrusted_symlink_path",
        `Refusing symlinked ${label} at '${dirPath}'.`,
      );
    }
    if (!st.isDirectory()) {
      return fail(
        "owner_conflict",
        `Expected ${label} at '${dirPath}' to be a directory.`,
      );
    }
  }

  const realNodeModules = safeRealpath(nodeModulesDir);
  const ownerReal = safeRealpath(ownerDir);
  if (!realNodeModules || !ownerReal || !isPathInside(realNodeModules, ownerReal)) {
    return fail(
      "untrusted_symlink_path",
      `Managed 'pi-subagents' path '${ownerDir}' resolves outside '${nodeModulesDir}'.`,
    );
  }

  const pkgPath = path.join(ownerReal, "package.json");
  const pkgStat = safeLstat(pkgPath);
  if (!pkgStat || pkgStat.isSymbolicLink() || !pkgStat.isFile()) {
    return fail(
      "invalid_owner",
      `Managed 'pi-subagents' package.json is missing or not a regular file at '${pkgPath}'.`,
    );
  }

  let pkg;
  try {
    pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8"));
  } catch {
    return fail("invalid_owner", `Failed to parse '${pkgPath}'.`);
  }

  if (!isPlainObject(pkg) || pkg.name !== "pi-subagents" || typeof pkg.version !== "string") {
    return fail("invalid_owner", `Package at '${ownerReal}' is not a valid 'pi-subagents' installation.`);
  }

  if (!SUPPORTED_PI_SUBAGENTS_VERSION_RE.test(pkg.version)) {
    return fail(
      "unsupported_owner_version",
      `Installed 'pi-subagents' version '${pkg.version}' is unsupported; expected exact 0.91.x range (~0.91.0).`,
    );
  }

  const preflightRel = resolvePreflightExportRelPath(pkg);
  if (!preflightRel) {
    return fail(
      "invalid_owner",
      `Installed 'pi-subagents' ${pkg.version} does not export './preflight'.`,
    );
  }

  const preflightPath = path.resolve(ownerReal, preflightRel);
  if (!isPathInside(ownerReal, preflightPath)) {
    return fail(
      "untrusted_symlink_path",
      `Installed 'pi-subagents' './preflight' export escapes package root.`,
    );
  }
  const preflightStat = safeLstat(preflightPath);
  const preflightReal = safeRealpath(preflightPath);
  if (
    !preflightStat ||
    preflightStat.isSymbolicLink() ||
    !preflightStat.isFile() ||
    !preflightReal ||
    !isPathInside(ownerReal, preflightReal)
  ) {
    return fail(
      "invalid_owner",
      `Installed 'pi-subagents' preflight module is missing or untrusted at '${preflightPath}'.`,
    );
  }

  const agentsDir = path.join(ownerReal, "agents");
  const agentsStat = safeLstat(agentsDir);
  if (!agentsStat || agentsStat.isSymbolicLink() || !agentsStat.isDirectory()) {
    return fail(
      "invalid_owner",
      `Installed 'pi-subagents' builtin agents directory is missing or untrusted at '${agentsDir}'.`,
    );
  }

  return Object.freeze({
    ok: true,
    agentDir: realAgentDir,
    ownerRoot: ownerReal,
    ownerVersion: pkg.version,
  });
}

function ensureRealDirectory(dirPath, label) {
  const st = safeLstat(dirPath);
  if (!st) {
    fs.mkdirSync(dirPath, { mode: 0o755 });
    return { ok: true };
  }
  if (st.isSymbolicLink()) {
    return fail("untrusted_symlink_path", `Refusing symlinked ${label} at '${dirPath}'.`);
  }
  if (!st.isDirectory()) {
    return fail("companion_conflict", `Conflicting non-directory at ${label} '${dirPath}'; refusing to overwrite.`);
  }
  return { ok: true };
}

function syncManagedRegularFile(srcPath, dstPath, label) {
  const srcBytes = fs.readFileSync(srcPath);
  const dstStat = safeLstat(dstPath);
  if (dstStat) {
    if (dstStat.isSymbolicLink()) {
      return fail("untrusted_symlink_path", `Refusing symlinked ${label} at '${dstPath}'; refusing to overwrite.`);
    }
    if (!dstStat.isFile()) {
      return fail("companion_conflict", `Conflicting non-file at ${label} '${dstPath}'; refusing to overwrite.`);
    }
    const existingBytes = fs.readFileSync(dstPath);
    if (existingBytes.equals(srcBytes)) {
      return { ok: true, changed: false };
    }
  }

  const tmpPath = path.join(
    path.dirname(dstPath),
    `.tmp-${path.basename(dstPath)}-${process.pid}-${Date.now()}`,
  );
  try {
    fs.writeFileSync(tmpPath, srcBytes, { mode: 0o644, flag: "wx" });
    fs.renameSync(tmpPath, dstPath);
  } catch (err) {
    try {
      fs.unlinkSync(tmpPath);
    } catch {
      // Ignore cleanup failure.
    }
    return fail("companion_write_failed", `Failed to write ${label} at '${dstPath}': ${err?.message ?? err}`);
  }
  return { ok: true, changed: true };
}

function rejectUnexpectedEntries(dirPath, allowedNames, label) {
  const entries = fs.readdirSync(dirPath);
  for (const name of entries) {
    if (!allowedNames.has(name)) {
      return fail(
        "companion_conflict",
        `Unexpected entry '${name}' inside managed ${label} '${dirPath}'; refusing to overwrite or remove.`,
      );
    }
  }
  return { ok: true };
}

export function provisionPrivateCompanion({ agentDir, repoRoot = DEFAULT_REPO_ROOT } = {}) {
  const owner = verifyInstalledPiSubagentsOwner(agentDir);
  if (!owner.ok) return owner;

  const srcLibDir = path.join(repoRoot, "ai-tools", "lib");
  const srcPkgDir = path.join(repoRoot, "ai-tools", "aperture-availability");
  const srcSrcDir = path.join(srcPkgDir, "src");

  for (const file of MANAGED_LIB_FILES) {
    if (!fs.existsSync(path.join(srcLibDir, file))) {
      return fail("missing_repo_source", `Missing repository source file 'ai-tools/lib/${file}'.`);
    }
  }
  if (!fs.existsSync(path.join(srcPkgDir, "package.json"))) {
    return fail("missing_repo_source", "Missing repository source file 'ai-tools/aperture-availability/package.json'.");
  }
  for (const file of MANAGED_SRC_FILES) {
    if (!fs.existsSync(path.join(srcSrcDir, file))) {
      return fail("missing_repo_source", `Missing repository source file 'ai-tools/aperture-availability/src/${file}'.`);
    }
  }

  const companionRoot = path.join(owner.agentDir, COMPANION_DIR_NAME);
  const markerPath = path.join(companionRoot, COMPANION_MARKER_NAME);
  const rootStat = safeLstat(companionRoot);

  if (rootStat) {
    if (rootStat.isSymbolicLink()) {
      return fail(
        "untrusted_symlink_path",
        `Refusing symlinked private companion directory at '${companionRoot}'.`,
      );
    }
    if (!rootStat.isDirectory()) {
      return fail(
        "companion_conflict",
        `Conflicting file exists at '${companionRoot}'; refusing to overwrite.`,
      );
    }
    const markerStat = safeLstat(markerPath);
    if (!markerStat || markerStat.isSymbolicLink() || !markerStat.isFile()) {
      return fail(
        "companion_conflict",
        `Existing directory '${companionRoot}' is not owned by pi-aperture-availability (missing valid ${COMPANION_MARKER_NAME}); refusing to overwrite.`,
      );
    }
    let marker;
    try {
      marker = JSON.parse(fs.readFileSync(markerPath, "utf8"));
    } catch {
      return fail(
        "companion_conflict",
        `Existing marker '${markerPath}' is invalid JSON; refusing to overwrite.`,
      );
    }
    if (
      !isPlainObject(marker) ||
      marker.managedBy !== COMPANION_MARKER_OWNER ||
      marker.schemaVersion !== COMPANION_SCHEMA_VERSION
    ) {
      return fail(
        "companion_conflict",
        `Existing directory '${companionRoot}' has unrecognized ownership marker; refusing to overwrite.`,
      );
    }
  } else {
    fs.mkdirSync(companionRoot, { mode: 0o755 });
    fs.writeFileSync(
      markerPath,
      `${JSON.stringify({ managedBy: COMPANION_MARKER_OWNER, schemaVersion: COMPANION_SCHEMA_VERSION }, null, 2)}\n`,
      { mode: 0o644, flag: "wx" },
    );
  }

  const dstLibDir = path.join(companionRoot, "lib");
  const dstPkgDir = path.join(companionRoot, "aperture-availability");
  const dstSrcDir = path.join(dstPkgDir, "src");
  const dstNmDir = path.join(dstPkgDir, "node_modules");

  for (const [label, dirPath] of [
    ["companion lib directory", dstLibDir],
    ["companion package directory", dstPkgDir],
    ["companion src directory", dstSrcDir],
    ["companion node_modules directory", dstNmDir],
  ]) {
    const dirCheck = ensureRealDirectory(dirPath, label);
    if (!dirCheck.ok) return dirCheck;
  }

  const rootUnexpected = rejectUnexpectedEntries(
    companionRoot,
    new Set([COMPANION_MARKER_NAME, "lib", "aperture-availability"]),
    "companion root",
  );
  if (!rootUnexpected.ok) return rootUnexpected;

  const libUnexpected = rejectUnexpectedEntries(dstLibDir, new Set(MANAGED_LIB_FILES), "companion lib");
  if (!libUnexpected.ok) return libUnexpected;

  const pkgUnexpected = rejectUnexpectedEntries(
    dstPkgDir,
    new Set(["package.json", "src", "node_modules"]),
    "companion package",
  );
  if (!pkgUnexpected.ok) return pkgUnexpected;

  const srcUnexpected = rejectUnexpectedEntries(dstSrcDir, new Set(MANAGED_SRC_FILES), "companion src");
  if (!srcUnexpected.ok) return srcUnexpected;

  const nmUnexpected = rejectUnexpectedEntries(dstNmDir, new Set(["pi-subagents"]), "companion node_modules");
  if (!nmUnexpected.ok) return nmUnexpected;

  // Validate or create the node_modules/pi-subagents symlink BEFORE syncing files so a conflict fails early.
  const linkPath = path.join(dstNmDir, "pi-subagents");
  const linkStat = safeLstat(linkPath);
  if (linkStat) {
    if (!linkStat.isSymbolicLink()) {
      return fail(
        "link_conflict",
        `Existing non-symlink at '${linkPath}'; refusing to overwrite.`,
      );
    }
    const rawTarget = fs.readlinkSync(linkPath);
    const resolvedTarget = safeRealpath(linkPath);
    if (!resolvedTarget || resolvedTarget !== owner.ownerRoot) {
      return fail(
        "link_conflict",
        `Existing symlink '${linkPath}' points to '${rawTarget}' instead of verified owner '${owner.ownerRoot}'; refusing to overwrite.`,
      );
    }
  } else {
    fs.symlinkSync(owner.ownerRoot, linkPath, "dir");
  }

  for (const file of MANAGED_LIB_FILES) {
    const synced = syncManagedRegularFile(
      path.join(srcLibDir, file),
      path.join(dstLibDir, file),
      `companion lib/${file}`,
    );
    if (!synced.ok) return synced;
  }

  const pkgSynced = syncManagedRegularFile(
    path.join(srcPkgDir, "package.json"),
    path.join(dstPkgDir, "package.json"),
    "companion package.json",
  );
  if (!pkgSynced.ok) return pkgSynced;

  for (const file of MANAGED_SRC_FILES) {
    const synced = syncManagedRegularFile(
      path.join(srcSrcDir, file),
      path.join(dstSrcDir, file),
      `companion src/${file}`,
    );
    if (!synced.ok) return synced;
  }

  const entryPath = path.join(dstSrcDir, "index.mjs");
  return Object.freeze({
    ok: true,
    companionRoot,
    entryPath,
    linkPath,
    ownerRoot: owner.ownerRoot,
    ownerVersion: owner.ownerVersion,
  });
}

export function resolvePiExecutable({ env = process.env, repoRoot = DEFAULT_REPO_ROOT } = {}) {
  const explicit = env?.PI_APERTURE_AVAILABILITY_PI_BIN;
  if (explicit !== undefined && explicit !== "") {
    const resolved = path.resolve(explicit);
    if (!isExecutableFile(resolved)) {
      return fail(
        "pi_not_found",
        `PI_APERTURE_AVAILABILITY_PI_BIN '${explicit}' is not an executable file.`,
      );
    }
    return Object.freeze({ ok: true, piBin: resolved, source: "env" });
  }

  const pathEnv = typeof env?.PATH === "string" ? env.PATH : "";
  for (const dir of pathEnv.split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, "pi");
    if (isExecutableFile(candidate)) {
      return Object.freeze({ ok: true, piBin: candidate, source: "path" });
    }
  }

  const miseCandidates = [];
  for (const dir of pathEnv.split(path.delimiter)) {
    if (!dir) continue;
    const candidate = path.join(dir, "mise");
    if (isExecutableFile(candidate)) miseCandidates.push(candidate);
  }
  const home = typeof env?.HOME === "string" && env.HOME.trim() ? env.HOME.trim() : os.homedir();
  for (const fallback of [
    path.join(home, ".local", "bin", "mise"),
    "/opt/homebrew/bin/mise",
    "/usr/local/bin/mise",
  ]) {
    if (isExecutableFile(fallback)) miseCandidates.push(fallback);
  }

  for (const miseBin of miseCandidates) {
    const probe = spawnSync(miseBin, ["-C", repoRoot, "which", "--tool", "pi", "pi"], {
      encoding: "utf8",
      env: {
        ...env,
        MISE_AUTO_INSTALL: "false",
        MISE_EXEC_AUTO_INSTALL: "false",
        MISE_OFFLINE: "true",
      },
      timeout: 5_000,
    });
    if (probe.status === 0) {
      const piBin = probe.stdout.trim();
      if (path.isAbsolute(piBin) && isExecutableFile(piBin)) {
        return Object.freeze({ ok: true, piBin, source: "mise" });
      }
    }
  }

  return fail(
    "pi_not_found",
    "Unable to locate executable 'pi' on PATH or via offline mise. Install Pi or set PI_APERTURE_AVAILABILITY_PI_BIN.",
  );
}

export function planPiInvocation({ argv, env = process.env, repoRoot = DEFAULT_REPO_ROOT } = {}) {
  if (env?.PI_SUBAGENT_CHILD === "1") {
    return fail(
      "child_process_blocked",
      "pi-aperture-availability is a root-only launcher and cannot run inside a subagent child (PI_SUBAGENT_CHILD=1).",
    );
  }

  const parsed = parseLauncherArgs(argv);
  if (!parsed.ok) return parsed;
  if (parsed.help) return Object.freeze({ ok: true, help: true });

  if (parsed.rolesFlag !== undefined && parsed.configFlag !== undefined) {
    return fail(
      "conflicting_policy_sources",
      `Specify at most one of --${FLAG_ROLES} or --${FLAG_CONFIG}.`,
    );
  }

  let policy;
  if (parsed.rolesFlag !== undefined) {
    const rolesParsed = parseRolesCsv(parsed.rolesFlag);
    if (!rolesParsed.ok) return fail(rolesParsed.reason, rolesParsed.message);
    const validated = validatePolicyObject(
      { version: POLICY_SCHEMA_VERSION, enabledRoles: [...rolesParsed.enabledRoles] },
      "flag-roles",
    );
    if (!validated.ok) return fail(validated.reason, validated.message);
    policy = validated.policy;
  } else if (parsed.configFlag !== undefined) {
    const loaded = loadPolicyFromConfigFile(parsed.configFlag);
    if (!loaded.ok) return fail(loaded.reason, loaded.message);
    policy = loaded.policy;
  } else {
    policy = Object.freeze({ enabled: false, enabledRoles: Object.freeze([]), enabledRoleSet: new Set() });
  }

  if (parsed.selectVirtualMain) {
    if (!policy.enabledRoleSet.has("main")) {
      return fail(
        "invalid_virtual_selection",
        `--${FLAG_SELECT_VIRTUAL_MAIN} requires 'main' to be enabled via --${FLAG_ROLES} or --${FLAG_CONFIG}.`,
      );
    }
    if (parsed.hasExplicitModel || parsed.hasExplicitProvider) {
      return fail(
        "conflicting_model_selection",
        `Cannot combine --${FLAG_SELECT_VIRTUAL_MAIN} with an explicit --model or --provider flag.`,
      );
    }
  }

  const piResolved = resolvePiExecutable({ env, repoRoot });
  if (!piResolved.ok) return piResolved;

  if (!policy.enabled) {
    return Object.freeze({
      ok: true,
      help: false,
      enabled: false,
      piBin: piResolved.piBin,
      piArgs: parsed.disabledForwardedArgs,
      companion: null,
    });
  }

  const agentDir = resolveLauncherAgentDir({ agentDirFlag: parsed.agentDirFlag, env });
  const companion = provisionPrivateCompanion({ agentDir, repoRoot });
  if (!companion.ok) return companion;

  const piArgs = ["-e", companion.entryPath];
  if (parsed.selectVirtualMain) {
    piArgs.push("--model", VIRTUAL_MAIN_QUALIFIED_ID);
  }
  piArgs.push(...parsed.forwardedArgs);

  return Object.freeze({
    ok: true,
    help: false,
    enabled: true,
    piBin: piResolved.piBin,
    piArgs,
    agentDir,
    companion,
    policy,
  });
}

export function main(argv = process.argv.slice(2), env = process.env) {
  const plan = planPiInvocation({ argv, env, repoRoot: DEFAULT_REPO_ROOT });
  if (!plan.ok) {
    process.stderr.write(`pi-aperture-availability: error (${plan.code}): ${plan.message}\n`);
    return 1;
  }
  if (plan.help) {
    process.stdout.write(`${formatLauncherHelp()}\n`);
    return 0;
  }
  const result = spawnSync(plan.piBin, plan.piArgs, {
    stdio: "inherit",
    env,
  });
  if (result.error) {
    process.stderr.write(`pi-aperture-availability: failed to execute '${plan.piBin}': ${result.error.message}\n`);
    return 1;
  }
  if (typeof result.status === "number") return result.status;
  return 1;
}

const isDirectEntry = (() => {
  if (!process.argv[1]) return false;
  const selfReal = safeRealpath(__filename);
  const argReal = safeRealpath(process.argv[1]);
  return Boolean(selfReal && argReal && selfReal === argReal);
})();

if (isDirectEntry) {
  process.exit(main());
}
