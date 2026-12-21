import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import {
  APERTURE_BASE_URL,
  APERTURE_PROVIDER,
  APPROVED_ROLE_CHAINS,
  APPROVED_ROLES,
  METADATA_LIMITS,
  isApprovedRole,
  validateApertureBaseUrl,
} from "../../lib/aperture-availability.mjs";

export { APERTURE_BASE_URL, APERTURE_PROVIDER, APPROVED_ROLE_CHAINS, APPROVED_ROLES, METADATA_LIMITS };

export const APERTURE_API = "anthropic-messages";
export const APERTURE_MANAGED_API_KEY = "not-required";
export const VIRTUAL_MAIN_MODEL_ID = "aperture-availability/main";
export const VIRTUAL_MAIN_QUALIFIED_ID = `${APERTURE_PROVIDER}/${VIRTUAL_MAIN_MODEL_ID}`;
export const MAIN_THINKING_LEVELS = Object.freeze(["low", "medium", "high"]);
export const SUBAGENT_ROLES = Object.freeze(["worker", "researcher"]);
export const FLAG_ROLES = "aperture-availability-roles";
export const FLAG_CONFIG = "aperture-availability-config";
export const PREPARE_TOOL_NAME = "aperture_prepare_subagent";
export const COMMAND_NAME = "aperture-availability";
export const STATUS_KEY = "aperture-availability";
export const POLICY_SCHEMA_VERSION = 1;

const VALID_THINKING_LEVELS = new Set(["off", "minimal", "low", "medium", "high", "xhigh", "max"]);
const ALLOWED_POLICY_KEYS = new Set(["version", "enabledRoles", "deadlineMs", "baseUrl"]);
const ALLOWED_ANTHROPIC_ENV = Object.freeze({
  ANTHROPIC_BASE_URL: APERTURE_BASE_URL,
  ANTHROPIC_AUTH_TOKEN: "-",
  ANTHROPIC_MODEL: "anthropic/claude-opus-5.5",
  ANTHROPIC_DEFAULT_OPUS_MODEL: "anthropic/claude-opus-5.5",
  ANTHROPIC_DEFAULT_SONNET_MODEL: "anthropic/claude-sonnet-5.6",
});
const CLAUDE_CLOUD_ENV_RE = /^CLAUDE_CODE_USE_(BEDROCK|VERTEX|FOUNDRY|MANTLE)$/;
const CONTROL_CHAR_RE = /[\u0000-\u001F\u007F-\u009F]/gu;

export function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

export function sanitizeDiagnosticText(value, maxLength = 280) {
  const cleaned = String(value ?? "")
    .replace(CONTROL_CHAR_RE, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (cleaned.length <= maxLength) return cleaned;
  return `${cleaned.slice(0, Math.max(0, maxLength - 1))}…`;
}

export function splitThinkingSuffix(spec) {
  if (typeof spec !== "string") return { baseModel: "", thinkingLevel: undefined };
  const idx = spec.lastIndexOf(":");
  if (idx <= 0) return { baseModel: spec.trim(), thinkingLevel: undefined };
  const maybeLevel = spec.slice(idx + 1).trim();
  if (VALID_THINKING_LEVELS.has(maybeLevel)) {
    return { baseModel: spec.slice(0, idx).trim(), thinkingLevel: maybeLevel };
  }
  return { baseModel: spec.trim(), thinkingLevel: undefined };
}

export function normalizeModelSegment(segment) {
  return String(segment ?? "")
    .toLowerCase()
    .replace(/[._]+/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
}

export function refersToVirtualMainModel(modelSpec) {
  if (typeof modelSpec !== "string") return false;
  const trimmed = modelSpec.trim();
  if (!trimmed) return false;
  const { baseModel } = splitThinkingSuffix(trimmed);
  if (baseModel === VIRTUAL_MAIN_QUALIFIED_ID || baseModel === VIRTUAL_MAIN_MODEL_ID) return true;
  const normQualified = `${normalizeModelSegment(APERTURE_PROVIDER)}/${normalizeModelSegment(VIRTUAL_MAIN_MODEL_ID)}`;
  const normId = normalizeModelSegment(VIRTUAL_MAIN_MODEL_ID);
  const slashIdx = baseModel.indexOf("/");
  if (slashIdx > 0) {
    const first = baseModel.slice(0, slashIdx);
    const rest = baseModel.slice(slashIdx + 1);
    if (normalizeModelSegment(first) === normalizeModelSegment(APERTURE_PROVIDER)) {
      if (normalizeModelSegment(rest) === normId) return true;
    }
  }
  for (const sep of [":", "."]) {
    const sepIdx = baseModel.indexOf(sep);
    if (sepIdx > 0) {
      const first = baseModel.slice(0, sepIdx);
      const rest = baseModel.slice(sepIdx + 1);
      if (normalizeModelSegment(first) === normalizeModelSegment(APERTURE_PROVIDER)) {
        if (normalizeModelSegment(rest) === normId) return true;
      }
    }
  }
  return normalizeModelSegment(baseModel) === normId || normalizeModelSegment(baseModel) === normQualified;
}

export function isVirtualModelObject(model) {
  if (!model || typeof model !== "object") return false;
  if (model.api === "pi-virtual") return true;
  return model.provider === APERTURE_PROVIDER && model.id === VIRTUAL_MAIN_MODEL_ID;
}

export function parseRolesCsv(raw) {
  if (typeof raw !== "string") {
    return Object.freeze({ ok: false, reason: "invalid_policy", message: "Roles flag must be a string." });
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed === "none" || trimmed === "off") {
    return Object.freeze({ ok: true, enabledRoles: Object.freeze([]) });
  }
  const seen = new Set();
  const roles = [];
  for (const part of trimmed.split(",")) {
    const role = part.trim();
    if (!role || !isApprovedRole(role)) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Unsupported Aperture availability role '${sanitizeDiagnosticText(role, 64)}'. Allowed roles: ${APPROVED_ROLES.join(", ")}.`,
      });
    }
    if (seen.has(role)) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Duplicate Aperture availability role '${role}'.`,
      });
    }
    seen.add(role);
    roles.push(role);
  }
  return Object.freeze({ ok: true, enabledRoles: Object.freeze(roles) });
}

export function validatePolicyObject(raw, source = "explicit") {
  if (!isPlainObject(raw)) {
    return Object.freeze({ ok: false, reason: "invalid_policy", message: "Aperture availability policy must be a JSON object." });
  }
  for (const key of Reflect.ownKeys(raw)) {
    if (typeof key !== "string" || !ALLOWED_POLICY_KEYS.has(key)) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Unsupported Aperture availability policy key '${sanitizeDiagnosticText(String(key), 64)}'.`,
      });
    }
  }
  if (raw.version !== POLICY_SCHEMA_VERSION) {
    return Object.freeze({
      ok: false,
      reason: "invalid_policy",
      message: `Unsupported Aperture availability policy version; expected ${POLICY_SCHEMA_VERSION}.`,
    });
  }
  if (!Array.isArray(raw.enabledRoles)) {
    return Object.freeze({
      ok: false,
      reason: "invalid_policy",
      message: "Aperture availability policy 'enabledRoles' must be an array of approved roles.",
    });
  }
  const seen = new Set();
  const enabledRoles = [];
  for (const role of raw.enabledRoles) {
    if (typeof role !== "string" || !isApprovedRole(role)) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Unsupported Aperture availability role '${sanitizeDiagnosticText(role, 64)}' in policy.`,
      });
    }
    if (seen.has(role)) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Duplicate Aperture availability role '${role}' in policy.`,
      });
    }
    seen.add(role);
    enabledRoles.push(role);
  }
  let deadlineMs = METADATA_LIMITS.deadlineMs;
  if (raw.deadlineMs !== undefined) {
    if (
      typeof raw.deadlineMs !== "number" ||
      !Number.isFinite(raw.deadlineMs) ||
      raw.deadlineMs <= 0 ||
      raw.deadlineMs > METADATA_LIMITS.deadlineMs
    ) {
      return Object.freeze({
        ok: false,
        reason: "invalid_policy",
        message: `Aperture availability policy 'deadlineMs' must be between 1 and ${METADATA_LIMITS.deadlineMs}.`,
      });
    }
    deadlineMs = raw.deadlineMs;
  }
  let baseUrl = APERTURE_BASE_URL;
  if (raw.baseUrl !== undefined) {
    const check = validateApertureBaseUrl(raw.baseUrl);
    if (!check.ok) {
      return Object.freeze({
        ok: false,
        reason: "invalid_endpoint",
        message: `Aperture availability policy 'baseUrl' must be canonical '${APERTURE_BASE_URL}'.`,
      });
    }
    baseUrl = check.baseUrl;
  }
  return Object.freeze({
    ok: true,
    policy: Object.freeze({
      version: POLICY_SCHEMA_VERSION,
      enabled: enabledRoles.length > 0,
      enabledRoles: Object.freeze(enabledRoles),
      enabledRoleSet: seen,
      deadlineMs,
      baseUrl,
      source,
      childProcessBlocked: false,
    }),
  });
}

export function loadPolicyFromConfigFile(configPath) {
  if (typeof configPath !== "string" || !configPath.trim()) {
    return Object.freeze({ ok: false, reason: "invalid_policy", message: "Aperture availability config path must be non-empty." });
  }
  const resolved = path.resolve(configPath.trim());
  let text;
  try {
    const st = fs.statSync(resolved);
    if (!st.isFile()) {
      return Object.freeze({ ok: false, reason: "invalid_policy", message: "Aperture availability config path is not a regular file." });
    }
    text = fs.readFileSync(resolved, "utf8");
  } catch {
    return Object.freeze({ ok: false, reason: "invalid_policy", message: "Unable to read Aperture availability config file." });
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return Object.freeze({ ok: false, reason: "invalid_policy", message: "Invalid JSON in Aperture availability config file." });
  }
  return validatePolicyObject(parsed, "config");
}

export function extractCliFlagValues(argv = process.argv) {
  if (!Array.isArray(argv)) return { ok: true, rolesFlag: undefined, configFlag: undefined };
  let rolesFlag;
  let configFlag;
  const rolesLong = `--${FLAG_ROLES}`;
  const configLong = `--${FLAG_CONFIG}`;
  for (let i = 2; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === "--") break;
    if (token === rolesLong || token.startsWith(`${rolesLong}=`)) {
      if (rolesFlag !== undefined) {
        return { ok: false, reason: "invalid_policy", message: `Duplicate --${FLAG_ROLES} flag.` };
      }
      if (token.startsWith(`${rolesLong}=`)) {
        rolesFlag = token.slice(rolesLong.length + 1);
      } else {
        if (i + 1 >= argv.length) {
          return { ok: false, reason: "invalid_policy", message: `Missing value for --${FLAG_ROLES}.` };
        }
        rolesFlag = argv[++i];
      }
    } else if (token === configLong || token.startsWith(`${configLong}=`)) {
      if (configFlag !== undefined) {
        return { ok: false, reason: "invalid_policy", message: `Duplicate --${FLAG_CONFIG} flag.` };
      }
      if (token.startsWith(`${configLong}=`)) {
        configFlag = token.slice(configLong.length + 1);
      } else {
        if (i + 1 >= argv.length) {
          return { ok: false, reason: "invalid_policy", message: `Missing value for --${FLAG_CONFIG}.` };
        }
        configFlag = argv[++i];
      }
    }
  }
  return { ok: true, rolesFlag, configFlag };
}

export function disabledPolicy(source = "disabled", childProcessBlocked = false) {
  return Object.freeze({
    version: POLICY_SCHEMA_VERSION,
    enabled: false,
    enabledRoles: Object.freeze([]),
    enabledRoleSet: new Set(),
    deadlineMs: METADATA_LIMITS.deadlineMs,
    baseUrl: APERTURE_BASE_URL,
    source,
    childProcessBlocked,
  });
}

export function resolveOptInPolicy({ pi, argv = process.argv, env = process.env, explicitPolicy, preferGetFlagOnly = false } = {}) {
  if (env?.PI_SUBAGENT_CHILD === "1") {
    return Object.freeze({ ok: true, policy: disabledPolicy("child-blocked", true) });
  }
  if (explicitPolicy !== undefined) {
    return validatePolicyObject(explicitPolicy, "explicit");
  }

  let rolesFlag = typeof pi?.getFlag === "function" ? pi.getFlag(FLAG_ROLES) : undefined;
  let configFlag = typeof pi?.getFlag === "function" ? pi.getFlag(FLAG_CONFIG) : undefined;

  if (!preferGetFlagOnly && rolesFlag === undefined && configFlag === undefined) {
    const cli = extractCliFlagValues(argv);
    if (!cli.ok) {
      return Object.freeze({ ok: false, reason: cli.reason, message: cli.message });
    }
    rolesFlag = cli.rolesFlag;
    configFlag = cli.configFlag;
  }

  if (rolesFlag !== undefined && configFlag !== undefined) {
    return Object.freeze({
      ok: false,
      reason: "conflicting_policy_sources",
      message: `Specify at most one of --${FLAG_ROLES} or --${FLAG_CONFIG}.`,
    });
  }
  if (rolesFlag !== undefined) {
    const parsed = parseRolesCsv(rolesFlag);
    if (!parsed.ok) return parsed;
    return validatePolicyObject(
      { version: POLICY_SCHEMA_VERSION, enabledRoles: [...parsed.enabledRoles] },
      "flag-roles",
    );
  }
  if (configFlag !== undefined) {
    return loadPolicyFromConfigFile(configFlag);
  }
  return Object.freeze({ ok: true, policy: disabledPolicy("disabled", false) });
}

export function resolveAgentDir({ agentDir, env = process.env, getHostAgentDir } = {}) {
  if (typeof agentDir === "string" && agentDir.trim()) return path.resolve(agentDir.trim());
  if (typeof getHostAgentDir === "function") {
    try {
      const hostDir = getHostAgentDir();
      if (typeof hostDir === "string" && hostDir.trim()) return path.resolve(hostDir.trim());
    } catch {
      // Fall back to environment / default directory below.
    }
  }
  if (typeof env?.PI_CODING_AGENT_DIR === "string" && env.PI_CODING_AGENT_DIR.trim()) {
    return path.resolve(env.PI_CODING_AGENT_DIR.trim());
  }
  const home = typeof env?.HOME === "string" && env.HOME.trim() ? env.HOME.trim() : os.homedir();
  return path.join(home, ".pi", "agent");
}

function hasNonEmptyKeys(obj) {
  return obj !== undefined && obj !== null && (typeof obj !== "object" || Array.isArray(obj) || Object.keys(obj).length > 0);
}

export function inspectApertureEnvironment(env = process.env) {
  if (!env || typeof env !== "object") return { ok: true };
  if (typeof env[APERTURE_MANAGED_API_KEY] === "string" && env[APERTURE_MANAGED_API_KEY].length > 0) {
    return {
      ok: false,
      reason: "unsupported_env_override",
      message: `Environment variable '${APERTURE_MANAGED_API_KEY}' overrides the managed Aperture placeholder API key.`,
    };
  }
  for (const [key, value] of Object.entries(env)) {
    if (value === undefined) continue;
    if (Object.hasOwn(ALLOWED_ANTHROPIC_ENV, key) && value === ALLOWED_ANTHROPIC_ENV[key]) continue;
    if (key.startsWith("ANTHROPIC_") || CLAUDE_CLOUD_ENV_RE.test(key)) {
      return {
        ok: false,
        reason: "unsupported_env_override",
        message: `Environment variable '${key}' can override Aperture routing or credentials.`,
      };
    }
  }
  return { ok: true };
}

function readOptionalJsonObject(filePath, label) {
  if (!fs.existsSync(filePath)) return { ok: true, exists: false, data: null };
  let text;
  try {
    text = fs.readFileSync(filePath, "utf8");
  } catch {
    return { ok: false, reason: `invalid_${label}`, message: `Unable to read ${label} file.` };
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, reason: `invalid_${label}`, message: `Invalid JSON in ${label} file.` };
  }
  if (!isPlainObject(parsed)) {
    return { ok: false, reason: `invalid_${label}`, message: `Expected JSON object in ${label} file.` };
  }
  return { ok: true, exists: true, data: parsed };
}

export function hasDiskPhysicalVirtualCollision(agentDir) {
  if (!agentDir) return false;
  const modelsRead = readOptionalJsonObject(path.join(agentDir, "models.json"), "models_config");
  if (!modelsRead.ok || !modelsRead.exists) return false;
  const providers = modelsRead.data.providers;
  if (!isPlainObject(providers) || !Object.hasOwn(providers, APERTURE_PROVIDER)) return false;
  const providerCfg = providers[APERTURE_PROVIDER];
  if (!isPlainObject(providerCfg) || !Array.isArray(providerCfg.models)) return false;
  return providerCfg.models.some((entry) => isPlainObject(entry) && entry.id === VIRTUAL_MAIN_MODEL_ID);
}

export function inspectApertureDiskConfig(agentDir, { checkVirtualCollision = true } = {}) {
  if (!agentDir) return { ok: true };

  // Scan for a colliding physical model ID independently BEFORE auth.json or other provider checks
  // so an earlier auth/config error can never mask a virtual-over-physical collision.
  if (checkVirtualCollision && hasDiskPhysicalVirtualCollision(agentDir)) {
    return {
      ok: false,
      reason: "virtual_model_collision",
      message: `Physical model '${VIRTUAL_MAIN_QUALIFIED_ID}' collides with the Aperture virtual main model ID.`,
    };
  }

  // Passively read auth.json without ever invoking Pi auth or credential commands.
  const authRead = readOptionalJsonObject(path.join(agentDir, "auth.json"), "auth_config");
  if (!authRead.ok) return authRead;
  if (authRead.exists && Object.hasOwn(authRead.data, APERTURE_PROVIDER)) {
    return {
      ok: false,
      reason: "unsupported_auth_override",
      message: `auth.json contains credentials for '${APERTURE_PROVIDER}', overriding managed Aperture transport.`,
    };
  }

  // Passively read models.json without ever invoking Pi auth or !command execution.
  const modelsRead = readOptionalJsonObject(path.join(agentDir, "models.json"), "models_config");
  if (!modelsRead.ok) return modelsRead;
  if (!modelsRead.exists) return { ok: true };

  const providers = modelsRead.data.providers;
  if (providers === undefined) return { ok: true };
  if (!isPlainObject(providers)) {
    return { ok: false, reason: "invalid_models_config", message: "models.json 'providers' must be an object." };
  }
  if (!Object.hasOwn(providers, APERTURE_PROVIDER)) return { ok: true };

  const providerCfg = providers[APERTURE_PROVIDER];
  if (!isPlainObject(providerCfg)) {
    return { ok: false, reason: "invalid_models_config", message: `models.json provider '${APERTURE_PROVIDER}' must be an object.` };
  }
  if (providerCfg.api !== APERTURE_API) {
    return {
      ok: false,
      reason: "unsupported_provider_api",
      message: `Provider '${APERTURE_PROVIDER}' must use api '${APERTURE_API}'.`,
    };
  }
  if (!validateApertureBaseUrl(providerCfg.baseUrl).ok) {
    return {
      ok: false,
      reason: "invalid_endpoint",
      message: `Provider '${APERTURE_PROVIDER}' baseUrl must be canonical '${APERTURE_BASE_URL}'.`,
    };
  }
  if (providerCfg.apiKey !== APERTURE_MANAGED_API_KEY) {
    return {
      ok: false,
      reason: "unsupported_api_key",
      message: `Provider '${APERTURE_PROVIDER}' apiKey must be managed placeholder '${APERTURE_MANAGED_API_KEY}' (no commands, env expansion, or custom keys).`,
    };
  }
  if (providerCfg.authHeader !== undefined && providerCfg.authHeader !== false) {
    return {
      ok: false,
      reason: "unsupported_provider_headers",
      message: `Provider '${APERTURE_PROVIDER}' must not enable authHeader.`,
    };
  }
  if (hasNonEmptyKeys(providerCfg.headers)) {
    return {
      ok: false,
      reason: "unsupported_provider_headers",
      message: `Provider '${APERTURE_PROVIDER}' must not configure custom headers.`,
    };
  }
  if (hasNonEmptyKeys(providerCfg.modelOverrides)) {
    return {
      ok: false,
      reason: "unsupported_model_override",
      message: `Provider '${APERTURE_PROVIDER}' must not configure modelOverrides.`,
    };
  }
  if (providerCfg.models !== undefined) {
    if (!Array.isArray(providerCfg.models)) {
      return { ok: false, reason: "invalid_models_config", message: `Provider '${APERTURE_PROVIDER}' models must be an array.` };
    }
    for (const entry of providerCfg.models) {
      if (!isPlainObject(entry)) {
        return { ok: false, reason: "invalid_models_config", message: `Provider '${APERTURE_PROVIDER}' contains an invalid model entry.` };
      }
      if (checkVirtualCollision && entry.id === VIRTUAL_MAIN_MODEL_ID) {
        return {
          ok: false,
          reason: "virtual_model_collision",
          message: `Physical model '${VIRTUAL_MAIN_QUALIFIED_ID}' collides with the Aperture virtual main model ID.`,
        };
      }
      if (entry.api !== undefined && entry.api !== APERTURE_API) {
        return {
          ok: false,
          reason: "unsupported_provider_api",
          message: `Model '${sanitizeDiagnosticText(entry.id, 80)}' overrides api away from '${APERTURE_API}'.`,
        };
      }
      if (entry.baseUrl !== undefined && !validateApertureBaseUrl(entry.baseUrl).ok) {
        return {
          ok: false,
          reason: "invalid_endpoint",
          message: `Model '${sanitizeDiagnosticText(entry.id, 80)}' overrides baseUrl away from '${APERTURE_BASE_URL}'.`,
        };
      }
      if (hasNonEmptyKeys(entry.headers)) {
        return {
          ok: false,
          reason: "unsupported_provider_headers",
          message: `Model '${sanitizeDiagnosticText(entry.id, 80)}' configures unsupported custom headers.`,
        };
      }
    }
  }
  return { ok: true };
}

export function getPhysicalRegistryModels(modelRegistry) {
  if (!modelRegistry || typeof modelRegistry.getAll !== "function") return null;
  const all = modelRegistry.getAll();
  if (!Array.isArray(all)) return null;
  return all.filter((model) => model && typeof model === "object" && model.api !== "pi-virtual");
}

export function hasPhysicalVirtualCollision(modelRegistry) {
  const physical = getPhysicalRegistryModels(modelRegistry);
  if (!physical) return false;
  return physical.some((model) => model.provider === APERTURE_PROVIDER && model.id === VIRTUAL_MAIN_MODEL_ID);
}

export function inspectApertureRegistryState(modelRegistry, { targetModelId } = {}) {
  if (!modelRegistry || typeof modelRegistry.getAll !== "function") {
    return { ok: false, reason: "invalid_model_registry", message: "Model registry is unavailable." };
  }
  if (typeof modelRegistry.getError === "function") {
    const err = modelRegistry.getError();
    if (typeof err === "string" && err.trim().length > 0) {
      return { ok: false, reason: "model_registry_error", message: "Model registry reported a configuration error." };
    }
  }
  if (hasPhysicalVirtualCollision(modelRegistry)) {
    return {
      ok: false,
      reason: "virtual_model_collision",
      message: `Physical model '${VIRTUAL_MAIN_QUALIFIED_ID}' collides with the Aperture virtual main model ID.`,
    };
  }
  if (typeof modelRegistry.getRegisteredProviderConfig === "function") {
    const regCfg = modelRegistry.getRegisteredProviderConfig(APERTURE_PROVIDER);
    if (regCfg !== undefined && regCfg !== null) {
      if (!isPlainObject(regCfg)) {
        return { ok: false, reason: "unsupported_provider_override", message: `Invalid registered provider config for '${APERTURE_PROVIDER}'.` };
      }
      if (regCfg.baseUrl !== undefined && !validateApertureBaseUrl(regCfg.baseUrl).ok) {
        return { ok: false, reason: "invalid_endpoint", message: `Registered provider '${APERTURE_PROVIDER}' overrides baseUrl.` };
      }
      if (regCfg.api !== undefined && regCfg.api !== APERTURE_API) {
        return { ok: false, reason: "unsupported_provider_api", message: `Registered provider '${APERTURE_PROVIDER}' overrides api.` };
      }
      if (regCfg.apiKey !== undefined && regCfg.apiKey !== APERTURE_MANAGED_API_KEY) {
        return { ok: false, reason: "unsupported_api_key", message: `Registered provider '${APERTURE_PROVIDER}' overrides apiKey.` };
      }
      if (regCfg.authHeader !== undefined && regCfg.authHeader !== false) {
        return { ok: false, reason: "unsupported_provider_headers", message: `Registered provider '${APERTURE_PROVIDER}' enables authHeader.` };
      }
      if (hasNonEmptyKeys(regCfg.headers)) {
        return { ok: false, reason: "unsupported_provider_headers", message: `Registered provider '${APERTURE_PROVIDER}' sets custom headers.` };
      }
      if (regCfg.streamSimple !== undefined || regCfg.oauth !== undefined) {
        return { ok: false, reason: "unsupported_provider_override", message: `Registered provider '${APERTURE_PROVIDER}' installs custom transport or OAuth.` };
      }
    }
  }
  if (typeof modelRegistry.getProvider === "function") {
    const providerObj = modelRegistry.getProvider(APERTURE_PROVIDER);
    if (providerObj && typeof providerObj === "object") {
      if (providerObj.baseUrl !== undefined && !validateApertureBaseUrl(providerObj.baseUrl).ok) {
        return { ok: false, reason: "invalid_endpoint", message: `Effective provider '${APERTURE_PROVIDER}' baseUrl is not canonical '${APERTURE_BASE_URL}'.` };
      }
      if (hasNonEmptyKeys(providerObj.headers)) {
        return { ok: false, reason: "unsupported_provider_headers", message: `Effective provider '${APERTURE_PROVIDER}' sets custom headers.` };
      }
    }
  }
  if (targetModelId !== undefined) {
    const physical = getPhysicalRegistryModels(modelRegistry) ?? [];
    const target = physical.find((model) => model.provider === APERTURE_PROVIDER && model.id === targetModelId);
    if (!target) {
      return {
        ok: false,
        reason: "model_not_configured",
        message: `Physical model '${APERTURE_PROVIDER}/${targetModelId}' is not in the configured model registry.`,
      };
    }
    if (target.api !== APERTURE_API) {
      return {
        ok: false,
        reason: "unsupported_provider_api",
        message: `Physical model '${APERTURE_PROVIDER}/${targetModelId}' must use api '${APERTURE_API}'.`,
      };
    }
    if (!validateApertureBaseUrl(target.baseUrl).ok) {
      return {
        ok: false,
        reason: "invalid_endpoint",
        message: `Physical model '${APERTURE_PROVIDER}/${targetModelId}' baseUrl must be canonical '${APERTURE_BASE_URL}'.`,
      };
    }
    if (hasNonEmptyKeys(target.headers)) {
      return {
        ok: false,
        reason: "unsupported_provider_headers",
        message: `Physical model '${APERTURE_PROVIDER}/${targetModelId}' configures unsupported custom headers.`,
      };
    }
    if (typeof modelRegistry.getAvailable === "function") {
      const available = modelRegistry.getAvailable();
      if (Array.isArray(available)) {
        const isAvailable = available.some(
          (model) => model && model.api !== "pi-virtual" && model.provider === APERTURE_PROVIDER && model.id === targetModelId,
        );
        if (!isAvailable) {
          return {
            ok: false,
            reason: "model_not_available",
            message: `Physical model '${APERTURE_PROVIDER}/${targetModelId}' is not currently available in the Pi model registry.`,
          };
        }
      }
    }
    return { ok: true, model: target };
  }
  return { ok: true };
}

export function validateApertureTransportPreconditions({ modelRegistry, agentDir, env = process.env, targetModelId } = {}) {
  const envCheck = inspectApertureEnvironment(env);
  if (!envCheck.ok) return envCheck;
  const diskCheck = inspectApertureDiskConfig(agentDir);
  if (!diskCheck.ok) return diskCheck;
  return inspectApertureRegistryState(modelRegistry, { targetModelId });
}

export function isThinkingLevelCompatible(model, thinkingLevel) {
  if (thinkingLevel === undefined) return { ok: true };
  if (typeof thinkingLevel !== "string" || !VALID_THINKING_LEVELS.has(thinkingLevel)) {
    return { ok: false, reason: "invalid_thinking_level", message: `Unsupported thinking level '${sanitizeDiagnosticText(thinkingLevel, 32)}'.` };
  }
  const map = model?.thinkingLevelMap && typeof model.thinkingLevelMap === "object" ? model.thinkingLevelMap : null;
  if (thinkingLevel === "off") {
    if (model?.reasoning === true && map && Object.hasOwn(map, "off") && map.off === null) {
      return {
        ok: false,
        reason: "thinking_level_incompatible",
        message: `Physical model '${model.provider}/${model.id}' does not support thinking level 'off'.`,
      };
    }
    return { ok: true };
  }
  if (model?.reasoning !== true) {
    return {
      ok: false,
      reason: "thinking_level_incompatible",
      message: `Physical model '${model?.provider}/${model?.id}' does not support reasoning for thinking level '${thinkingLevel}'.`,
    };
  }
  if (map && Object.hasOwn(map, thinkingLevel)) {
    if (map[thinkingLevel] === null || map[thinkingLevel] === undefined || map[thinkingLevel] === "") {
      return {
        ok: false,
        reason: "thinking_level_incompatible",
        message: `Physical model '${model.provider}/${model.id}' does not support thinking level '${thinkingLevel}'.`,
      };
    }
    return { ok: true };
  }
  if (thinkingLevel === "xhigh") {
    if (model?.supportsXhigh === true) return { ok: true };
    return {
      ok: false,
      reason: "thinking_level_incompatible",
      message: `Physical model '${model.provider}/${model.id}' does not support thinking level 'xhigh'.`,
    };
  }
  if (thinkingLevel === "max") {
    return {
      ok: false,
      reason: "thinking_level_incompatible",
      message: `Physical model '${model.provider}/${model.id}' does not support thinking level 'max'.`,
    };
  }
  return { ok: true };
}

export function messagesContainImages(messages) {
  if (!Array.isArray(messages)) return false;
  for (const msg of messages) {
    if (!msg || typeof msg !== "object" || !Array.isArray(msg.content)) continue;
    for (const block of msg.content) {
      if (block && typeof block === "object" && block.type === "image") return true;
    }
  }
  return false;
}

export function isModalityCompatible(model, messages) {
  const input = Array.isArray(model?.input) ? model.input : ["text"];
  if (!input.includes("text")) {
    return {
      ok: false,
      reason: "modality_incompatible",
      message: `Physical model '${model?.provider}/${model?.id}' does not support text input.`,
    };
  }
  if (messagesContainImages(messages) && !input.includes("image")) {
    return {
      ok: false,
      reason: "modality_incompatible",
      message: `Physical model '${model?.provider}/${model?.id}' does not support image input required by this request.`,
    };
  }
  return { ok: true };
}

export function isScopedModelCompatible(scopedModels, model, thinkingLevel) {
  if (!Array.isArray(scopedModels) || scopedModels.length === 0) return { ok: true };
  const entry = scopedModels.find(
    (item) => item?.model?.provider === model.provider && item?.model?.id === model.id,
  );
  if (!entry) {
    return {
      ok: false,
      reason: "model_out_of_scope",
      message: `Physical model '${model.provider}/${model.id}' is outside the active session scoped models.`,
    };
  }
  if (entry.thinkingLevel !== undefined && thinkingLevel !== undefined && entry.thinkingLevel !== thinkingLevel) {
    return {
      ok: false,
      reason: "thinking_level_out_of_scope",
      message: `Scoped model '${model.provider}/${model.id}' requires thinking level '${entry.thinkingLevel}', not '${thinkingLevel}'.`,
    };
  }
  return { ok: true };
}

export function createDiagnosticReporter({ onDiagnostic, setStatus } = {}) {
  let lastObservation = null;

  const recordObservation = (entry) => {
    lastObservation = Object.freeze({
      role: entry.role ?? null,
      reason: entry.reason ?? null,
      outcome: entry.outcome ?? null,
      preferredModel: entry.preferredModel ?? null,
      selectedModel: entry.selectedModel ?? null,
      fallbackUsed: Boolean(entry.fallbackUsed),
      observation: entry.observation ?? null,
    });
    return lastObservation;
  };

  const emit = (ctx, level, message, shortStatus) => {
    const safeMessage = sanitizeDiagnosticText(message);
    if (typeof onDiagnostic === "function") {
      try {
        onDiagnostic({ level, message: safeMessage, status: shortStatus ?? null, headless: ctx?.hasUI !== true });
      } catch {
        // Never break routing because of diagnostic observer failures.
      }
    }
    if (ctx?.hasUI === true) {
      if (typeof ctx.ui?.notify === "function") {
        try {
          ctx.ui.notify(safeMessage, level);
        } catch {
          // Ignore stale UI context errors.
        }
      }
      if (shortStatus !== undefined && typeof ctx.ui?.setStatus === "function") {
        try {
          ctx.ui.setStatus(STATUS_KEY, shortStatus);
        } catch {
          // Ignore stale UI context errors.
        }
      }
      if (shortStatus !== undefined && typeof setStatus === "function") {
        setStatus(shortStatus);
      }
      return;
    }
    // Headless mode (print/json/no-UI): never write to stdout to avoid polluting protocol/output.
    if (typeof onDiagnostic !== "function") {
      try {
        process.stderr.write(`[aperture-availability] ${level}: ${safeMessage}\n`);
      } catch {
        // Ignore stderr write errors.
      }
    }
  };

  return {
    recordObservation,
    getLastObservation: () => lastObservation,
    emit,
  };
}
