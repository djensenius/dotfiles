import * as fs from "node:fs";
import { createRequire } from "node:module";
import * as os from "node:os";
import * as path from "node:path";
import {
  APERTURE_PROVIDER,
  isPlainObject,
  sanitizeDiagnosticText,
} from "./policy.mjs";

const SUPPORTED_PI_SUBAGENTS_VERSION_RE = /^0\.91\.\d+$/;
const FRONTMATTER_RE = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/;

function isPathInside(rootDir, targetPath) {
  const rel = path.relative(rootDir, targetPath);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function safeRealpath(filePath) {
  try {
    return fs.realpathSync(filePath);
  } catch {
    return null;
  }
}

function findEnclosingPackageJson(startFile) {
  let current = path.dirname(path.resolve(startFile));
  for (let depth = 0; depth < 6; depth += 1) {
    const candidate = path.join(current, "package.json");
    if (fs.existsSync(candidate)) {
      return candidate;
    }
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return null;
}

export function verifyDeclaredPiSubagentsOwner(anchorUrl = import.meta.url) {
  const req = createRequire(anchorUrl);
  let resolvedPreflight;
  try {
    resolvedPreflight = req.resolve("pi-subagents/preflight");
  } catch {
    return {
      ok: false,
      code: "preflight_unavailable",
      message: "Declared runtime dependency 'pi-subagents/preflight' could not be resolved from the companion package.",
    };
  }
  const realPreflight = safeRealpath(resolvedPreflight);
  if (!realPreflight) {
    return {
      ok: false,
      code: "preflight_unavailable",
      message: "Resolved 'pi-subagents/preflight' entry is unreadable.",
    };
  }
  const pkgJsonPath = findEnclosingPackageJson(realPreflight);
  if (!pkgJsonPath) {
    return {
      ok: false,
      code: "invalid_owner",
      message: "Unable to locate enclosing package.json for resolved 'pi-subagents/preflight'.",
    };
  }
  const ownerRoot = safeRealpath(path.dirname(pkgJsonPath));
  if (!ownerRoot || !isPathInside(ownerRoot, realPreflight)) {
    return {
      ok: false,
      code: "preflight_unavailable",
      message: "Resolved 'pi-subagents' package directory is unreadable.",
    };
  }
  let pkg;
  try {
    pkg = JSON.parse(fs.readFileSync(pkgJsonPath, "utf8"));
  } catch {
    return {
      ok: false,
      code: "invalid_owner",
      message: "Failed to parse resolved 'pi-subagents/package.json'.",
    };
  }
  if (!isPlainObject(pkg) || pkg.name !== "pi-subagents" || typeof pkg.version !== "string") {
    return {
      ok: false,
      code: "invalid_owner",
      message: "Resolved package is not a valid 'pi-subagents' installation.",
    };
  }
  if (!SUPPORTED_PI_SUBAGENTS_VERSION_RE.test(pkg.version)) {
    return {
      ok: false,
      code: "unsupported_owner_version",
      message: `Unsupported 'pi-subagents' version '${sanitizeDiagnosticText(pkg.version, 32)}'; expected 0.91.x.`,
    };
  }

  return {
    ok: true,
    ownerRoot,
    ownerVersion: pkg.version,
  };
}

export function verifyActiveSubagentToolOwnership(pi, ownerRoot) {
  if (!pi || typeof pi.getAllTools !== "function") {
    return { ok: false, code: "missing_subagent_tool", message: "Pi tool registry is unavailable to verify 'subagent' ownership." };
  }
  const allTools = pi.getAllTools();
  if (!Array.isArray(allTools)) {
    return { ok: false, code: "missing_subagent_tool", message: "Pi tool registry returned invalid tool metadata." };
  }
  const subagentTool = allTools.find((tool) => tool && tool.name === "subagent");
  if (!subagentTool) {
    return { ok: false, code: "missing_subagent_tool", message: "Active 'subagent' tool is not registered in this session." };
  }
  const toolPath = subagentTool.sourceInfo?.path;
  if (typeof toolPath !== "string" || !toolPath.trim()) {
    return {
      ok: false,
      code: "unverified_subagent_owner",
      message: "Active 'subagent' tool has no verifiable sourceInfo.path.",
    };
  }
  const realToolPath = safeRealpath(toolPath);
  if (!realToolPath || !isPathInside(ownerRoot, realToolPath)) {
    return {
      ok: false,
      code: "unverified_subagent_owner",
      message: "Active 'subagent' tool does not belong to the verified 'pi-subagents' companion dependency installation.",
    };
  }
  return { ok: true, toolPath: realToolPath };
}

export function hasNestedLaunchOffer(pi) {
  if (!pi || typeof pi.getAllTools !== "function") return false;
  const allTools = pi.getAllTools();
  return Array.isArray(allTools) && allTools.some((tool) => tool && tool.name === "subagent_launch");
}

export function readSubagentExtensionConfig(agentDir) {
  if (!agentDir) return { ok: true, workflowScriptsDisabled: false, config: {} };
  const configPath = path.join(agentDir, "extensions", "subagent", "config.json");
  if (!fs.existsSync(configPath)) {
    return { ok: true, workflowScriptsDisabled: false, config: {} };
  }
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(configPath, "utf8"));
  } catch {
    return {
      ok: false,
      code: "invalid_subagent_config",
      message: "Invalid JSON in subagent extension config.json.",
    };
  }
  if (!isPlainObject(parsed)) {
    return {
      ok: false,
      code: "invalid_subagent_config",
      message: "Subagent extension config.json must be a JSON object.",
    };
  }
  let workflowScriptsDisabled = false;
  if (parsed.disabledFeatures !== undefined) {
    if (!Array.isArray(parsed.disabledFeatures) || parsed.disabledFeatures.some((item) => typeof item !== "string")) {
      return {
        ok: false,
        code: "invalid_subagent_config",
        message: "Subagent extension config.json has invalid 'disabledFeatures'.",
      };
    }
    workflowScriptsDisabled = parsed.disabledFeatures.includes("workflow-scripts");
  }
  return { ok: true, workflowScriptsDisabled, config: parsed };
}

function readOptionalSettingsJson(filePath) {
  if (!filePath || !fs.existsSync(filePath)) return { ok: true, exists: false, data: null };
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return { ok: false, code: "invalid_settings", message: `Invalid JSON in settings file '${path.basename(filePath)}'.` };
  }
  if (!isPlainObject(parsed)) {
    return { ok: false, code: "invalid_settings", message: `Settings file '${path.basename(filePath)}' must be a JSON object.` };
  }
  return { ok: true, exists: true, data: parsed };
}

function findNearestGitRoot(startDir, homeReal) {
  let current = path.resolve(startDir);
  while (true) {
    const currentReal = safeRealpath(current) ?? current;
    if (homeReal && currentReal === homeReal) return null;
    if (fs.existsSync(path.join(current, ".git"))) return current;
    const parent = path.dirname(current);
    if (parent === current) return null;
    current = parent;
  }
}

function findProjectSettingsPath(cwd, env = process.env) {
  const home = typeof env?.HOME === "string" && env.HOME.trim() ? env.HOME.trim() : os.homedir();
  const homeReal = safeRealpath(home) ?? path.resolve(home);
  let nearestDir = null;
  let current = path.resolve(cwd);
  while (true) {
    const currentReal = safeRealpath(current) ?? current;
    if (currentReal === homeReal) break;
    if (fs.existsSync(path.join(current, ".pi")) || fs.existsSync(path.join(current, ".agents"))) {
      nearestDir = current;
      break;
    }
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }

  const gitRoot = findNearestGitRoot(cwd, homeReal);
  const gitSettingsPath = gitRoot ? path.join(gitRoot, ".pi", "settings.json") : null;
  if (gitSettingsPath && fs.existsSync(gitSettingsPath)) {
    const gitSettings = readOptionalSettingsJson(gitSettingsPath);
    if (!gitSettings.ok) return { ok: false, code: gitSettings.code, message: gitSettings.message };
    const resolution = gitSettings.data?.subagents?.projectRootResolution;
    if (resolution !== undefined && resolution !== "nearest" && resolution !== "git-root") {
      return {
        ok: false,
        code: "invalid_settings",
        message: "Invalid subagents.projectRootResolution in git-root .pi/settings.json.",
      };
    }
    if (resolution === "git-root") {
      // Check if nearest nested project opted back into "nearest".
      const nearestSettingsPath = nearestDir ? path.join(nearestDir, ".pi", "settings.json") : null;
      if (nearestSettingsPath && nearestSettingsPath !== gitSettingsPath && fs.existsSync(nearestSettingsPath)) {
        const nearestSettings = readOptionalSettingsJson(nearestSettingsPath);
        if (!nearestSettings.ok) return { ok: false, code: nearestSettings.code, message: nearestSettings.message };
        const nestedRes = nearestSettings.data?.subagents?.projectRootResolution;
        if (nestedRes !== undefined && nestedRes !== "nearest" && nestedRes !== "git-root") {
          return {
            ok: false,
            code: "invalid_settings",
            message: "Invalid subagents.projectRootResolution in nested .pi/settings.json.",
          };
        }
        if (nestedRes === "nearest") return { ok: true, settingsPath: nearestSettingsPath };
      }
      return { ok: true, settingsPath: gitSettingsPath };
    }
  }

  if (!nearestDir) return { ok: true, settingsPath: null };
  const candidate = path.join(nearestDir, ".pi", "settings.json");
  return { ok: true, settingsPath: fs.existsSync(candidate) ? candidate : null };
}

export function inspectAgentFrontmatterPlacement(filePath) {
  if (typeof filePath !== "string" || !filePath.trim()) {
    return { ok: false, code: "unverified_definition", message: "Resolved agent has no filePath." };
  }
  let text;
  try {
    text = fs.readFileSync(filePath, "utf8");
  } catch {
    return { ok: false, code: "unverified_definition", message: "Unable to read resolved agent definition file." };
  }
  const match = FRONTMATTER_RE.exec(text);
  if (!match) return { ok: true };
  const lines = match[1].split(/\r?\n/);
  for (const rawLine of lines) {
    // Only inspect top-level YAML keys (no leading whitespace).
    if (!rawLine || /^\s/.test(rawLine) || rawLine.trimStart().startsWith("#")) continue;
    const colonIdx = rawLine.indexOf(":");
    if (colonIdx <= 0) continue;
    const key = rawLine.slice(0, colonIdx).trim();
    const val = rawLine.slice(colonIdx + 1).trim();
    if (key === "machine") {
      if (val && val !== "false" && val !== "null" && val !== "~" && val !== '""' && val !== "''") {
        return {
          ok: false,
          code: "placement_unsupported",
          message: `Agent definition sets machine placement ('${sanitizeDiagnosticText(val, 64)}'), which Aperture availability routing refuses.`,
        };
      }
    } else if (key === "launcher") {
      if (val && val !== "false" && val !== "null" && val !== "~" && val !== '""' && val !== "''") {
        return {
          ok: false,
          code: "launcher_unsupported",
          message: `Agent definition sets runner launcher ('${sanitizeDiagnosticText(val, 64)}'), which Aperture availability routing refuses.`,
        };
      }
    } else if (key === "runner") {
      return {
        ok: false,
        code: "external_runner_unsupported",
        message: "Agent definition configures a custom/external runner, which Aperture availability routing refuses.",
      };
    }
  }
  return { ok: true };
}

function inspectSettingsPlacementLayer(settingsData, role, effectiveProvider, state, scopeLabel) {
  if (!settingsData || !Object.hasOwn(settingsData, "subagents")) return { ok: true };
  const subagents = settingsData.subagents;
  if (!isPlainObject(subagents)) {
    return { ok: false, code: "invalid_settings", message: `Invalid 'subagents' block in ${scopeLabel} settings.` };
  }
  if (subagents.projectRootResolution !== undefined && subagents.projectRootResolution !== "nearest" && subagents.projectRootResolution !== "git-root") {
    return { ok: false, code: "invalid_settings", message: `Invalid 'subagents.projectRootResolution' in ${scopeLabel} settings.` };
  }

  const applyEntry = (entry, entryLabel) => {
    if (entry === undefined) return { ok: true };
    if (!isPlainObject(entry)) {
      return { ok: false, code: "invalid_settings", message: `Invalid '${entryLabel}' in ${scopeLabel} settings.` };
    }
    if (Object.hasOwn(entry, "machine")) {
      if (entry.machine === false) {
        state.machine = undefined;
      } else if (typeof entry.machine === "string" && entry.machine.trim().length > 0) {
        state.machine = entry.machine.trim();
      } else {
        return { ok: false, code: "placement_unsupported", message: `Invalid machine placement override in '${entryLabel}'.` };
      }
    }
    if (Object.hasOwn(entry, "launcher") && entry.launcher !== false && entry.launcher !== undefined) {
      return { ok: false, code: "launcher_unsupported", message: `Unsupported launcher override in '${entryLabel}'.` };
    }
    if (Object.hasOwn(entry, "runner") && entry.runner !== undefined) {
      return { ok: false, code: "external_runner_unsupported", message: `Unsupported runner override in '${entryLabel}'.` };
    }
    return { ok: true };
  };

  if (subagents.agentOverrides !== undefined) {
    if (!isPlainObject(subagents.agentOverrides)) {
      return { ok: false, code: "invalid_settings", message: `Invalid 'subagents.agentOverrides' in ${scopeLabel} settings.` };
    }
    const check = applyEntry(subagents.agentOverrides[role], `subagents.agentOverrides.${role}`);
    if (!check.ok) return check;
  }

  if (subagents.agentOverridesByProvider !== undefined) {
    if (!isPlainObject(subagents.agentOverridesByProvider)) {
      return { ok: false, code: "invalid_settings", message: `Invalid 'subagents.agentOverridesByProvider' in ${scopeLabel} settings.` };
    }
    const providerKeys = new Set([effectiveProvider, APERTURE_PROVIDER].filter((v) => typeof v === "string" && v.length > 0));
    for (const [provKey, provMap] of Object.entries(subagents.agentOverridesByProvider)) {
      if (!isPlainObject(provMap)) {
        return { ok: false, code: "invalid_settings", message: `Invalid 'subagents.agentOverridesByProvider.${provKey}' in ${scopeLabel} settings.` };
      }
      if (!providerKeys.has(provKey)) continue;
      const check = applyEntry(provMap[role], `subagents.agentOverridesByProvider.${provKey}.${role}`);
      if (!check.ok) return check;
    }
  }
  return { ok: true };
}

export function inspectIndependentPlacement({
  role,
  cwd,
  agentDir,
  projectTrusted,
  parentProvider,
  callOptions,
  agentFilePath,
  env = process.env,
}) {
  if (callOptions && isPlainObject(callOptions)) {
    if (callOptions.machine !== undefined) {
      return {
        ok: false,
        code: "placement_unsupported",
        message: `Call specifies options.machine ('${sanitizeDiagnosticText(callOptions.machine, 64)}'); Aperture availability routing only supports local native Pi children.`,
      };
    }
    if (callOptions.requireLauncher !== undefined) {
      return {
        ok: false,
        code: "launcher_unsupported",
        message: "Call specifies options.requireLauncher; Aperture availability routing refuses launcher-placed launches.",
      };
    }
    if (callOptions.reuseFrom !== undefined) {
      return {
        ok: false,
        code: "reuse_unsupported",
        message: "Call specifies options.reuseFrom; Aperture availability routing does not route resumed/reused workflows.",
      };
    }
  }

  if (agentFilePath) {
    const fmCheck = inspectAgentFrontmatterPlacement(agentFilePath);
    if (!fmCheck.ok) return fmCheck;
  }

  const state = { machine: undefined };
  if (agentDir) {
    const userSettings = readOptionalSettingsJson(path.join(agentDir, "settings.json"));
    if (!userSettings.ok) return userSettings;
    if (userSettings.exists) {
      const check = inspectSettingsPlacementLayer(userSettings.data, role, parentProvider, state, "user");
      if (!check.ok) return check;
    }
  }

  if (projectTrusted !== false && cwd) {
    const projectPathResult = findProjectSettingsPath(cwd, env);
    if (!projectPathResult.ok) return projectPathResult;
    if (projectPathResult.settingsPath) {
      const projectSettings = readOptionalSettingsJson(projectPathResult.settingsPath);
      if (!projectSettings.ok) return projectSettings;
      if (projectSettings.exists) {
        const check = inspectSettingsPlacementLayer(projectSettings.data, role, parentProvider, state, "project");
        if (!check.ok) return check;
      }
    }
  }

  if (state.machine !== undefined) {
    return {
      ok: false,
      code: "placement_unsupported",
      message: `Role '${role}' resolves to machine placement '${sanitizeDiagnosticText(state.machine, 64)}'; 0.91 preflight does not model placement so Aperture availability routing refuses this launch.`,
    };
  }

  return { ok: true };
}

export function verifyBuiltinAgentFile(contract, ownerRoot) {
  if (contract?.agent?.source !== "builtin") {
    return { ok: false, shadowed: true, reason: `Agent '${contract?.agent?.name ?? "unknown"}' is resolved from '${contract?.agent?.source ?? "unknown"}', not managed builtin.` };
  }
  if (ownerRoot) {
    const agentsDir = path.join(ownerRoot, "agents");
    const realFile = safeRealpath(contract.agent.filePath);
    if (!realFile || !isPathInside(agentsDir, realFile)) {
      return {
        ok: false,
        shadowed: true,
        reason: `Builtin agent '${contract.agent.name}' file path is outside verified 'pi-subagents' agents directory.`,
      };
    }
  }
  return { ok: true, shadowed: false };
}

export function buildPreflightSnapshot({ pi, ctx, agent, task, cwd, model, options = {}, context, output, skill, outputMode, outputSchema, fast, thinking }) {
  const allModels = typeof ctx?.modelRegistry?.getAll === "function" ? ctx.modelRegistry.getAll() : [];
  const availableRaw =
    typeof ctx?.modelRegistry?.getAvailable === "function" ? ctx.modelRegistry.getAvailable() : allModels;
  const availableModels = Array.isArray(availableRaw)
    ? availableRaw
        .filter((m) => m && typeof m.provider === "string" && typeof m.id === "string")
        .map((m) => ({
          provider: m.provider,
          id: m.id,
          fullId: `${m.provider}/${m.id}`,
          ...(typeof m.reasoning === "boolean" ? { reasoning: m.reasoning } : {}),
        }))
    : [];
  const knownProviderList = Array.isArray(allModels)
    ? [...new Set(allModels.filter((m) => m && typeof m.provider === "string").map((m) => m.provider))]
    : [];
  const knownProviders = () => knownProviderList;
  const parentModel =
    ctx?.model && typeof ctx.model.provider === "string" && typeof ctx.model.id === "string"
      ? { provider: ctx.model.provider, id: ctx.model.id }
      : undefined;
  const scopedModelIds = Array.isArray(ctx?.scopedModels)
    ? ctx.scopedModels
        .filter((entry) => entry?.model && typeof entry.model.provider === "string" && typeof entry.model.id === "string")
        .map((entry) => `${entry.model.provider}/${entry.model.id}`)
    : [];
  const projectTrusted = typeof ctx?.isProjectTrusted === "function" ? ctx.isProjectTrusted() : true;
  const parentSessionFile =
    typeof ctx?.sessionManager?.getSessionFile === "function" ? ctx.sessionManager.getSessionFile() ?? null : null;
  const parentSessionId =
    typeof ctx?.sessionManager?.getSessionId === "function" ? ctx.sessionManager.getSessionId() : undefined;
  const parentLeafId =
    typeof ctx?.sessionManager?.getLeafId === "function" ? ctx.sessionManager.getLeafId() ?? null : null;

  return {
    agent,
    cwd,
    ...(task !== undefined ? { task } : {}),
    ...(options.agentScope !== undefined ? { agentScope: options.agentScope } : {}),
    projectTrusted,
    ...(context !== undefined ? { context } : {}),
    ...(model !== undefined ? { model } : {}),
    ...(fast !== undefined ? { fast } : options.fast !== undefined ? { fast: options.fast } : {}),
    ...(thinking !== undefined ? { thinking } : {}),
    ...(parentModel ? { parentModel } : {}),
    scopedModelIds,
    availableModels,
    knownProviders,
    ...(skill !== undefined ? { skill } : options.skill !== undefined ? { skill: options.skill } : {}),
    ...(output !== undefined ? { output } : {}),
    ...(outputMode !== undefined ? { outputMode } : options.outputMode !== undefined ? { outputMode: options.outputMode } : {}),
    ...(outputSchema !== undefined ? { outputSchema } : options.outputSchema !== undefined ? { outputSchema: options.outputSchema } : {}),
    ...(options.extensionBindings !== undefined ? { extensionBindings: options.extensionBindings } : {}),
    ...(options.artifacts !== undefined ? { artifacts: options.artifacts } : {}),
    ...(options.sessionDir !== undefined ? { sessionDir: options.sessionDir } : {}),
    parentSessionFile,
    ...(parentSessionId !== undefined ? { parentSessionId } : {}),
    parentLeafId,
    ...(pi ? { runtimeSnapshotHost: pi } : {}),
  };
}

export async function runPreflightSafely(resolveSubagentLaunchContract, input) {
  try {
    const result = await resolveSubagentLaunchContract(input);
    if (!result || typeof result !== "object") {
      return { ok: false, code: "preflight_error", message: "Subagent launch contract preflight returned an invalid response." };
    }
    if (!result.ok) {
      return {
        ok: false,
        code: result.code ?? "preflight_error",
        message: sanitizeDiagnosticText(result.message ?? "Subagent launch contract preflight failed."),
        diagnostics: result.diagnostics ?? [],
      };
    }
    return { ok: true, contract: result.contract };
  } catch (err) {
    return {
      ok: false,
      code: "preflight_error",
      message: sanitizeDiagnosticText(err?.message ?? String(err ?? "Subagent launch contract preflight threw.")),
    };
  }
}
