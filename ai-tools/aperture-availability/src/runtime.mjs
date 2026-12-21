import {
  APERTURE_API,
  APERTURE_BASE_URL,
  APERTURE_PROVIDER,
  APPROVED_ROLES,
  COMMAND_NAME,
  FLAG_CONFIG,
  FLAG_ROLES,
  MAIN_THINKING_LEVELS,
  POLICY_SCHEMA_VERSION,
  PREPARE_TOOL_NAME,
  STATUS_KEY,
  SUBAGENT_ROLES,
  VIRTUAL_MAIN_MODEL_ID,
  VIRTUAL_MAIN_QUALIFIED_ID,
  createDiagnosticReporter,
  disabledPolicy,
  hasDiskPhysicalVirtualCollision,
  hasPhysicalVirtualCollision,
  parseRolesCsv,
  resolveAgentDir,
  resolveOptInPolicy,
  sanitizeDiagnosticText,
  validatePolicyObject,
} from "./policy.mjs";
import { MAIN_VIRTUAL_MODEL_SPEC, createMainRouteHandler } from "./main-router.mjs";
import { createSubagentRouter } from "./subagent-router.mjs";

export {
  APERTURE_API,
  APERTURE_BASE_URL,
  APERTURE_PROVIDER,
  APPROVED_ROLES,
  COMMAND_NAME,
  FLAG_CONFIG,
  FLAG_ROLES,
  MAIN_THINKING_LEVELS,
  POLICY_SCHEMA_VERSION,
  PREPARE_TOOL_NAME,
  STATUS_KEY,
  SUBAGENT_ROLES,
  VIRTUAL_MAIN_MODEL_ID,
  VIRTUAL_MAIN_QUALIFIED_ID,
  parseRolesCsv,
  resolveOptInPolicy,
  validatePolicyObject,
};

export const APERTURE_AVAILABILITY_CONTRACT = Object.freeze({
  packageName: "aperture-availability",
  entrypoint: "./src/index.mjs",
  policySchemaVersion: POLICY_SCHEMA_VERSION,
  flags: Object.freeze({
    roles: `--${FLAG_ROLES}`,
    config: `--${FLAG_CONFIG}`,
  }),
  virtualMainModel: Object.freeze({
    provider: APERTURE_PROVIDER,
    id: VIRTUAL_MAIN_MODEL_ID,
    qualifiedId: VIRTUAL_MAIN_QUALIFIED_ID,
    thinkingLevels: MAIN_THINKING_LEVELS,
  }),
  tools: Object.freeze({
    prepareSubagent: PREPARE_TOOL_NAME,
  }),
  command: `/${COMMAND_NAME}`,
  statusKey: STATUS_KEY,
  approvedRoles: APPROVED_ROLES,
  subagentRoles: SUBAGENT_ROLES,
  supportedPiSubagentsRange: "~0.91.0",
});

const PREPARE_TOOL_PARAMETERS = Object.freeze({
  type: "object",
  additionalProperties: false,
  required: ["role"],
  properties: {
    role: {
      type: "string",
      enum: [...SUBAGENT_ROLES],
      description: 'Enabled Aperture subagent role to prepare ("worker" or "researcher").',
    },
    cwd: {
      type: "string",
      description: "Local launch working directory (defaults to current session cwd).",
    },
    agentScope: {
      type: "string",
      enum: ["user", "project", "both"],
      description: "Optional subagent discovery scope to validate.",
    },
    context: {
      type: "string",
      enum: ["fresh", "fork"],
      description: "Optional subagent context mode to validate.",
    },
    thinking: {
      type: "string",
      description: "Optional thinking level override to validate against capabilities and ceiling.",
    },
  },
});

function formatStatusReport({ policy, policyError, virtualRegistered, lastObservation }) {
  const lines = [
    `Aperture availability routing:`,
    `- enabledRoles: ${policy.enabledRoles.length > 0 ? policy.enabledRoles.join(", ") : "none (disabled)"}`,
    `- policySource: ${policy.source}`,
    `- virtualMainModel: ${virtualRegistered ? `${VIRTUAL_MAIN_QUALIFIED_ID} (registered)` : "not registered"}`,
  ];
  if (policyError) {
    lines.push(`- policyError: ${policyError.reason} (${policyError.message})`);
  }
  if (lastObservation) {
    lines.push(
      `- lastObservation: role=${lastObservation.role ?? "none"} reason=${lastObservation.reason ?? "none"} outcome=${lastObservation.outcome ?? "none"} preferred=${lastObservation.preferredModel ?? "none"} selected=${lastObservation.selectedModel ?? "none"} fallback=${lastObservation.fallbackUsed}`,
    );
    if (lastObservation.observation) {
      lines.push(
        `  metadata: ok=${lastObservation.observation.ok} status=${lastObservation.observation.status ?? "none"} records=${lastObservation.observation.recordCount ?? "none"} durationMs=${lastObservation.observation.durationMs} observedAt=${lastObservation.observation.observedAt}`,
      );
    }
  } else {
    lines.push("- lastObservation: none (diagnostic only; zero requests performed)");
  }
  return lines.join("\n");
}

export function createApertureAvailabilityExtension(pi, runtimeOptions = {}) {
  const env = runtimeOptions.env ?? process.env;
  const argv = runtimeOptions.argv ?? process.argv;
  const fetchImpl = runtimeOptions.fetch;
  const explicitPolicy = runtimeOptions.policy;
  const hostGetAgentDir = runtimeOptions.getAgentDir;

  let policy = disabledPolicy("disabled", false);
  let policyError = null;
  let virtualRegistered = false;
  let prepareToolRegistered = false;

  const getAgentDir = () =>
    resolveAgentDir({
      agentDir: runtimeOptions.agentDir,
      env,
      getHostAgentDir: hostGetAgentDir,
    });

  const reporter = createDiagnosticReporter({
    onDiagnostic: runtimeOptions.onDiagnostic,
  });

  if (typeof pi.registerFlag === "function") {
    pi.registerFlag(FLAG_ROLES, {
      description: "Opt-in comma-separated Aperture availability roles (main,worker,researcher)",
      type: "string",
    });
    pi.registerFlag(FLAG_CONFIG, {
      description: "Path to validated Aperture availability JSON policy file",
      type: "string",
    });
  }

  const routeMain = createMainRouteHandler({
    getPolicy: () => policy,
    getPolicyError: () => policyError,
    getAgentDir,
    env,
    fetchImpl,
    reporter,
  });

  const subagentRouter = createSubagentRouter({
    pi,
    getPolicy: () => policy,
    getPolicyError: () => policyError,
    getAgentDir,
    env,
    fetchImpl,
    reporter,
    preflightAdapterOverride: runtimeOptions.preflightAdapter,
  });

  function syncVirtualModelRegistration(modelRegistry, ctx) {
    const wantsMain = !policyError && policy.enabledRoleSet.has("main");
    if (!wantsMain) {
      if (virtualRegistered && typeof pi.unregisterVirtualModel === "function") {
        pi.unregisterVirtualModel(APERTURE_PROVIDER, VIRTUAL_MAIN_MODEL_ID);
      }
      virtualRegistered = false;
      return;
    }

    const diskCollision = hasDiskPhysicalVirtualCollision(getAgentDir());
    const registryCollision = modelRegistry ? hasPhysicalVirtualCollision(modelRegistry) : false;
    if (diskCollision || registryCollision) {
      if (virtualRegistered && typeof pi.unregisterVirtualModel === "function") {
        pi.unregisterVirtualModel(APERTURE_PROVIDER, VIRTUAL_MAIN_MODEL_ID);
      }
      virtualRegistered = false;
      if (ctx) {
        reporter.emit(
          ctx,
          "error",
          `Aperture virtual model '${VIRTUAL_MAIN_QUALIFIED_ID}' not registered: collides with a physical model ID.`,
        );
      }
      return;
    }

    if (!virtualRegistered && typeof pi.registerVirtualModel === "function") {
      pi.registerVirtualModel({
        ...MAIN_VIRTUAL_MODEL_SPEC,
        route: routeMain,
      });
      virtualRegistered = true;
    }
  }

  function syncPrepareToolRegistration() {
    const wantsSubagent = !policyError && SUBAGENT_ROLES.some((role) => policy.enabledRoleSet.has(role));
    if (wantsSubagent && !prepareToolRegistered && typeof pi.registerTool === "function") {
      pi.registerTool({
        name: PREPARE_TOOL_NAME,
        label: "Aperture Prepare Subagent",
        description:
          "Metadata-only Aperture availability check for an enabled subagent role ('worker' or 'researcher'). Returns a recommended explicit physical model ID to pass to runs.run(..., { agent, model, ... }); never launches a subagent and is point-in-time advice only.",
        promptSnippet:
          "Prepare an explicit physical Aperture model ID for a dynamic workflow worker or researcher child without launching it",
        promptGuidelines: [
          `Use ${PREPARE_TOOL_NAME} before dynamic workflow runs.run(...) calls for enabled worker or researcher roles when an explicit physical Aperture model pin is needed.`,
        ],
        parameters: PREPARE_TOOL_PARAMETERS,
        annotations: {
          readOnlyHint: true,
          destructiveHint: false,
          idempotentHint: false,
          openWorldHint: true,
        },
        async execute(_toolCallId, params, signal, _onUpdate, ctx) {
          return subagentRouter.executePrepareTool(params, signal, ctx);
        },
      });
      prepareToolRegistered = true;
    } else if (!wantsSubagent && prepareToolRegistered && typeof pi.registerTool === "function") {
      pi.registerTool({
        name: PREPARE_TOOL_NAME,
        label: "Aperture Prepare Subagent",
        description: "Disabled Aperture prepare tool.",
        parameters: PREPARE_TOOL_PARAMETERS,
        exposure: "hidden",
        async execute() {
          return {
            isError: true,
            content: [{ type: "text", text: "Aperture availability subagent routing is disabled." }],
            details: { ok: false, code: "disabled", adviceOnly: true },
          };
        },
      });
      prepareToolRegistered = false;
    }
  }

  function applyResolvedPolicy(resolved, { modelRegistry, ctx } = {}) {
    if (resolved.ok) {
      policy = resolved.policy;
      policyError = null;
    } else {
      policy = disabledPolicy("invalid", false);
      policyError = { reason: resolved.reason, message: resolved.message };
      if (ctx) {
        reporter.emit(ctx, "error", `Aperture availability policy invalid: ${resolved.message}`);
      }
    }
    syncVirtualModelRegistration(modelRegistry, ctx);
    syncPrepareToolRegistration();
  }

  const initial = resolveOptInPolicy({ pi, argv, env, explicitPolicy });
  applyResolvedPolicy(initial);

  if (typeof pi.registerCommand === "function") {
    pi.registerCommand(COMMAND_NAME, {
      description: "Show Aperture availability routing opt-in status and last diagnostic observation",
      handler: async (_args, ctx) => {
        const report = formatStatusReport({
          policy,
          policyError,
          virtualRegistered,
          lastObservation: reporter.getLastObservation(),
        });
        if (ctx?.hasUI === true && typeof ctx.ui?.notify === "function") {
          ctx.ui.notify(report, policyError ? "error" : "info");
        } else {
          reporter.emit(ctx, policyError ? "error" : "info", report);
        }
      },
    });
  }

  pi.on("session_start", async (_event, ctx) => {
    // Prefer Pi's parsed session flags instead of reparsing shared process.argv.
    const resolved = resolveOptInPolicy({ pi, argv, env, explicitPolicy, preferGetFlagOnly: true });
    applyResolvedPolicy(resolved, { modelRegistry: ctx?.modelRegistry, ctx });
  });

  pi.on("tool_call", async (event, ctx) => {
    if (!event || typeof event !== "object") return undefined;
    if (event.toolName !== "subagent" && event.toolName !== "subagent_launch") return undefined;
    try {
      if (event.toolName === "subagent") {
        return await subagentRouter.handleSubagentToolCall(event, ctx);
      }
      return await subagentRouter.handleSubagentLaunchToolCall(event, ctx);
    } catch (err) {
      if (!policyError && !policy.enabled) return undefined;
      const detail = sanitizeDiagnosticText(err?.message ?? String(err ?? "unexpected error"), 200);
      const reason = `Aperture availability internal error blocked ${event.toolName}: ${detail}`;
      reporter.emit(ctx, "error", reason);
      return { block: true, reason };
    }
  });

  pi.on("session_shutdown", async (_event, ctx) => {
    if (ctx?.hasUI === true && typeof ctx.ui?.setStatus === "function") {
      try {
        ctx.ui.setStatus(STATUS_KEY, undefined);
      } catch {
        // Ignore stale UI errors during shutdown.
      }
    }
  });

  return Object.freeze({
    getPolicy: () => policy,
    getPolicyError: () => policyError,
    isVirtualRegistered: () => virtualRegistered,
    isPrepareToolRegistered: () => prepareToolRegistered,
    getLastObservation: () => reporter.getLastObservation(),
    routeMain,
    subagentRouter,
  });
}
