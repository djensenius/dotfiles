import * as path from "node:path";
import {
  APPROVED_ROLE_CHAINS,
  fetchApertureModels,
  resolveRoleModel,
} from "../../lib/aperture-availability.mjs";
import {
  APERTURE_PROVIDER,
  PREPARE_TOOL_NAME,
  SUBAGENT_ROLES,
  VIRTUAL_MAIN_QUALIFIED_ID,
  getPhysicalRegistryModels,
  isPlainObject,
  isThinkingLevelCompatible,
  isVirtualModelObject,
  refersToVirtualMainModel,
  sanitizeDiagnosticText,
  splitThinkingSuffix,
  validateApertureTransportPreconditions,
} from "./policy.mjs";
import {
  buildPreflightSnapshot,
  hasNestedLaunchOffer,
  inspectIndependentPlacement,
  readSubagentExtensionConfig,
  runPreflightSafely,
  verifyActiveSubagentToolOwnership,
  verifyBuiltinAgentFile,
} from "./preflight-adapter.mjs";

const SUBAGENT_ROLE_SET = new Set(SUBAGENT_ROLES);
const WORKER_ALIASES = new Set(["worker", "developer", "coder", "implementer", "develop"]);

function resolveChildCwd(sessionCwd, rawCwd) {
  const base = typeof sessionCwd === "string" && sessionCwd.trim() ? sessionCwd : process.cwd();
  if (typeof rawCwd !== "string" || !rawCwd.trim()) return path.resolve(base);
  return path.resolve(base, rawCwd.trim());
}

function mightTargetEnabledRoleByName(agentName, enabledRoleSet) {
  if (typeof agentName !== "string") return false;
  const norm = agentName.trim().toLowerCase();
  if (enabledRoleSet.has("worker") && WORKER_ALIASES.has(norm)) return true;
  if (enabledRoleSet.has("researcher") && norm === "researcher") return true;
  return false;
}

function virtualChildBlockReason(label) {
  return `Blocked ${label}: root virtual model '${VIRTUAL_MAIN_QUALIFIED_ID}' cannot be selected or inherited by a subagent child.`;
}

function resolveExplicitVirtualRef(explicitModel, ctx) {
  if (typeof explicitModel !== "string") return false;
  const trimmed = explicitModel.trim();
  if (!trimmed) return false;
  if (refersToVirtualMainModel(trimmed)) return true;
  if (trimmed === "inherit" && isVirtualModelObject(ctx?.model)) return true;
  return false;
}

export function createSubagentRouter({
  pi,
  getPolicy,
  getPolicyError,
  getAgentDir,
  env,
  fetchImpl,
  reporter,
  preflightAdapterOverride,
}) {
  async function resolveVerifiedAdapter() {
    if (!preflightAdapterOverride) {
      return {
        ok: false,
        code: "preflight_unavailable",
        message: "No verified 'pi-subagents/preflight' adapter was bound to this runtime.",
      };
    }

    const adapter =
      typeof preflightAdapterOverride === "function"
        ? await preflightAdapterOverride()
        : preflightAdapterOverride;
    if (!adapter || adapter.ok === false) {
      return (
        adapter ?? {
          ok: false,
          code: "preflight_unavailable",
          message: "Verified 'pi-subagents/preflight' adapter is unavailable.",
        }
      );
    }

    if (adapter.verifyOwnership !== false) {
      if (!adapter.ownerRoot) {
        return {
          ok: false,
          code: "unverified_subagent_owner",
          message: "Preflight adapter did not supply a verifiable 'pi-subagents' owner root.",
        };
      }
      const own = verifyActiveSubagentToolOwnership(pi, adapter.ownerRoot);
      if (!own.ok) return own;
    }

    return {
      ok: true,
      ownerRoot: adapter.ownerRoot ?? null,
      ownerVersion: adapter.ownerVersion ?? "0.91.0",
      resolveSubagentLaunchContract: adapter.resolveSubagentLaunchContract,
    };
  }

  async function evaluateDirectLeaf({
    targetObj,
    agentName,
    task,
    cwd,
    explicitModel,
    topOptions,
    context,
    output,
    ctx,
    policy,
    agentDir,
    adapter,
    label,
  }) {
    if (explicitModel !== undefined && explicitModel !== "") {
      if (resolveExplicitVirtualRef(explicitModel, ctx)) {
        return { action: "block", reason: virtualChildBlockReason(label) };
      }
      // Run preflight if main virtual model is registered to catch abbreviated aliases that resolve to it.
      if (policy.enabledRoleSet.has("main") && typeof agentName === "string" && agentName.trim()) {
        const checkSnap = buildPreflightSnapshot({
          pi,
          ctx,
          agent: agentName,
          task,
          cwd,
          model: explicitModel,
          options: topOptions,
          context,
          output,
        });
        const check = await runPreflightSafely(adapter.resolveSubagentLaunchContract, checkSnap);
        if (check.ok && check.contract?.model && refersToVirtualMainModel(check.contract.model)) {
          return { action: "block", reason: virtualChildBlockReason(label) };
        }
      }
      return { action: "pass" };
    }

    if (typeof agentName !== "string" || !agentName.trim()) {
      return { action: "pass" };
    }

    const snapshot = buildPreflightSnapshot({
      pi,
      ctx,
      agent: agentName,
      task,
      cwd,
      options: topOptions,
      context,
      output,
    });
    const unmodified = await runPreflightSafely(adapter.resolveSubagentLaunchContract, snapshot);
    if (!unmodified.ok) {
      return {
        action: "block",
        reason: `Aperture preflight blocked ${label} (${unmodified.code}): ${unmodified.message}`,
      };
    }

    const contract = unmodified.contract;
    if (contract.model && refersToVirtualMainModel(contract.model)) {
      return { action: "block", reason: virtualChildBlockReason(label) };
    }

    const effectiveRole = contract.agent?.name;
    if (!SUBAGENT_ROLE_SET.has(effectiveRole) || !policy.enabledRoleSet.has(effectiveRole)) {
      return { action: "pass" };
    }

    // Do not substitute for project/user/custom/runtime shadows merely because they share the role name.
    const builtinCheck = verifyBuiltinAgentFile(contract, adapter.ownerRoot);
    if (!builtinCheck.ok) {
      return { action: "pass", skippedReason: "shadowed_definition" };
    }

    const projectTrusted = typeof ctx?.isProjectTrusted === "function" ? ctx.isProjectTrusted() : true;
    const parentProvider = ctx?.model?.provider;
    const placement = inspectIndependentPlacement({
      role: effectiveRole,
      cwd,
      agentDir,
      projectTrusted,
      parentProvider,
      callOptions: topOptions,
      agentFilePath: contract.agent?.filePath,
      env,
    });
    if (!placement.ok) {
      return { action: "block", reason: placement.message };
    }

    if (typeof contract.model !== "string" || !contract.model.trim()) {
      return {
        action: "block",
        reason: `Aperture availability blocked ${label}: role '${effectiveRole}' resolved without a provable local native Pi model (possible external runner).`,
      };
    }

    // Require the exact expected managed preferred physical model so higher-precedence pins are never clobbered.
    const expectedPreferredId = APPROVED_ROLE_CHAINS[effectiveRole][0];
    const expectedPreferredQualified = `${APERTURE_PROVIDER}/${expectedPreferredId}`;
    const effectiveBaseModel = splitThinkingSuffix(contract.model).baseModel;
    if (effectiveBaseModel !== expectedPreferredQualified) {
      return { action: "pass", skippedReason: "higher_precedence_pin" };
    }

    // Validate Aperture transport preconditions BEFORE any network GET.
    const transport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
    });
    if (!transport.ok) {
      return { action: "block", reason: `Aperture availability blocked ${label}: ${transport.message}` };
    }

    const physicalModels = getPhysicalRegistryModels(ctx?.modelRegistry);
    if (!physicalModels) {
      return { action: "block", reason: `Aperture availability blocked ${label}: model registry is unavailable.` };
    }

    const resolved = await resolveRoleModel({
      role: effectiveRole,
      configuredModels: physicalModels,
      configuredRoleModel: expectedPreferredId,
      baseUrl: policy.baseUrl,
      deadlineMs: policy.deadlineMs,
      signal: ctx?.signal,
      ...(fetchImpl ? { fetch: fetchImpl } : {}),
    });

    reporter.recordObservation({
      role: effectiveRole,
      reason: "subagent",
      outcome: resolved.ok ? resolved.reason : resolved.discoveryReason ?? resolved.reason,
      preferredModel: expectedPreferredId,
      selectedModel: resolved.selectedModel,
      fallbackUsed: resolved.fallbackUsed,
      observation: resolved.observation,
    });

    if (!resolved.ok) {
      const detail =
        resolved.discoveryReason && resolved.discoveryReason !== "ok"
          ? `${resolved.reason} (${resolved.discoveryReason})`
          : resolved.reason;
      const reason = `Aperture availability blocked ${label} (role=${effectiveRole}): ${detail}.`;
      reporter.emit(ctx, "error", reason);
      return { action: "block", reason };
    }

    const targetTransport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
      targetModelId: resolved.selectedModel,
    });
    if (!targetTransport.ok) {
      return { action: "block", reason: `Aperture availability blocked ${label}: ${targetTransport.message}` };
    }

    const thinkingCheck = isThinkingLevelCompatible(targetTransport.model, contract.thinking);
    if (!thinkingCheck.ok) {
      return { action: "block", reason: `Aperture availability blocked ${label}: ${thinkingCheck.message}` };
    }

    // Second preflight with the concrete physical candidate to prove modelScope and thinkingCeiling admission.
    const finalPreflight = await runPreflightSafely(adapter.resolveSubagentLaunchContract, {
      ...snapshot,
      model: resolved.qualifiedModel,
    });
    if (!finalPreflight.ok) {
      const reason = `Aperture candidate '${resolved.qualifiedModel}' for ${label} (role=${effectiveRole}) rejected by preflight (${finalPreflight.code}): ${finalPreflight.message}`;
      reporter.emit(ctx, "error", reason);
      return { action: "block", reason };
    }

    const finalThinkingCheck = isThinkingLevelCompatible(targetTransport.model, finalPreflight.contract?.thinking);
    if (!finalThinkingCheck.ok) {
      return { action: "block", reason: `Aperture availability blocked ${label}: ${finalThinkingCheck.message}` };
    }

    return {
      action: "stage",
      targetObj,
      model: resolved.qualifiedModel,
      role: effectiveRole,
      preferredModel: expectedPreferredId,
      selectedModel: resolved.selectedModel,
      fallbackUsed: resolved.fallbackUsed,
    };
  }

  async function handleSubagentToolCall(event, ctx) {
    const policyError = getPolicyError();
    if (policyError) {
      return { block: true, reason: `Aperture availability policy error: ${policyError.message}` };
    }
    const policy = getPolicy();
    if (!policy.enabled) return undefined;

    const input = event?.input;
    if (!isPlainObject(input)) return undefined;

    const options = isPlainObject(input.options) ? input.options : {};
    const agentDir = getAgentDir();

    // Never route journal-reused/resumed workflows, but still block virtual model usage if explicitly passed.
    if (options.reuseFrom !== undefined) {
      if (resolveExplicitVirtualRef(input.model, ctx)) {
        return { block: true, reason: virtualChildBlockReason("subagent") };
      }
      return undefined;
    }

    const adapter = await resolveVerifiedAdapter();
    if (!adapter.ok) {
      // If only `main` is enabled and pi-subagents is absent/unverified, still enforce direct virtual-model guard.
      const anyChildEnabled = SUBAGENT_ROLES.some((r) => policy.enabledRoleSet.has(r));
      if (!anyChildEnabled) {
        if (resolveExplicitVirtualRef(input.model, ctx)) {
          return { block: true, reason: virtualChildBlockReason("subagent") };
        }
        if (Array.isArray(input.tasks) && input.tasks.some((t) => resolveExplicitVirtualRef(t?.model, ctx))) {
          return { block: true, reason: virtualChildBlockReason("subagent tasks") };
        }
        if (Array.isArray(options.chain)) {
          for (const step of options.chain) {
            if (resolveExplicitVirtualRef(step?.model, ctx)) {
              return { block: true, reason: virtualChildBlockReason("subagent chain") };
            }
            if (Array.isArray(step?.parallel) && step.parallel.some((p) => resolveExplicitVirtualRef(p?.model, ctx))) {
              return { block: true, reason: virtualChildBlockReason("subagent chain") };
            }
          }
        }
        if (isVirtualModelObject(ctx?.model)) {
          return {
            block: true,
            reason: `Aperture availability blocked subagent call while root virtual model '${VIRTUAL_MAIN_QUALIFIED_ID}' is active: ${adapter.message}`,
          };
        }
        return undefined;
      }
      return { block: true, reason: `Aperture availability preflight unavailable: ${adapter.message}` };
    }

    const leaves = [];
    if (Array.isArray(options.chain)) {
      const extCfg = readSubagentExtensionConfig(agentDir);
      if (!extCfg.ok) {
        return { block: true, reason: extCfg.message };
      }
      if (!extCfg.workflowScriptsDisabled) {
        return {
          block: true,
          reason:
            "Aperture availability blocked options.chain: pi-subagents only accepts options.chain when disabledFeatures includes 'workflow-scripts'.",
        };
      }
      if (resolveExplicitVirtualRef(input.model, ctx)) {
        return { block: true, reason: virtualChildBlockReason("subagent chain") };
      }

      const chainSteps = options.chain;
      const isDelayedChain = chainSteps.length > 1;
      const nestedOfferAvailable = hasNestedLaunchOffer(pi);

      for (let i = 0; i < chainSteps.length; i += 1) {
        const step = chainSteps[i];
        if (!isPlainObject(step)) continue;
        if (Array.isArray(step.parallel)) {
          for (let j = 0; j < step.parallel.length; j += 1) {
            const sub = step.parallel[j];
            if (!isPlainObject(sub)) continue;
            leaves.push({
              targetObj: sub,
              agentName: sub.agent,
              task: sub.task,
              cwd: resolveChildCwd(ctx?.cwd, sub.cwd ?? input.cwd),
              explicitModel: sub.model ?? input.model,
              label: `options.chain[${i}].parallel[${j}]`,
              delayedWithoutOffer: isDelayedChain && !nestedOfferAvailable,
            });
          }
        } else {
          leaves.push({
            targetObj: step,
            agentName: step.agent,
            task: step.task,
            cwd: resolveChildCwd(ctx?.cwd, step.cwd ?? input.cwd),
            explicitModel: step.model ?? input.model,
            label: `options.chain[${i}]`,
            delayedWithoutOffer: isDelayedChain && !nestedOfferAvailable,
          });
        }
      }
    } else if (Array.isArray(input.tasks)) {
      if (resolveExplicitVirtualRef(input.model, ctx)) {
        return { block: true, reason: virtualChildBlockReason("subagent tasks") };
      }
      for (let i = 0; i < input.tasks.length; i += 1) {
        const item = input.tasks[i];
        if (!isPlainObject(item)) continue;
        leaves.push({
          targetObj: item,
          agentName: item.agent,
          task: item.task,
          cwd: resolveChildCwd(ctx?.cwd, item.cwd ?? input.cwd),
          explicitModel: item.model ?? input.model,
          label: `tasks[${i}]`,
          delayedWithoutOffer: false,
        });
      }
    } else if (typeof input.agent === "string") {
      leaves.push({
        targetObj: input,
        agentName: input.agent,
        task: input.task,
        cwd: resolveChildCwd(ctx?.cwd, input.cwd),
        explicitModel: input.model,
        label: `subagent(${input.agent})`,
        delayedWithoutOffer: false,
      });
    } else {
      if (resolveExplicitVirtualRef(input.model, ctx)) {
        return { block: true, reason: virtualChildBlockReason("subagent") };
      }
      return undefined;
    }

    // Stage all leaf mutations first; commit ONLY if every leaf validates cleanly (all-or-nothing).
    const staged = [];
    for (const leaf of leaves) {
      const outcome = await evaluateDirectLeaf({
        targetObj: leaf.targetObj,
        agentName: leaf.agentName,
        task: leaf.task,
        cwd: leaf.cwd,
        explicitModel: leaf.explicitModel,
        topOptions: options,
        context: input.context,
        output: input.output,
        ctx,
        policy,
        agentDir,
        adapter,
        label: leaf.label,
      });
      if (outcome.action === "block") {
        return { block: true, reason: outcome.reason };
      }
      if (outcome.action === "stage") {
        if (leaf.delayedWithoutOffer) {
          return {
            block: true,
            reason: `Aperture availability declined automatic routing on delayed ${leaf.label}: 'subagent_launch' is unavailable in this session to verify per-step freshness; pass explicit physical model pins.`,
          };
        }
        staged.push(outcome);
      }
    }

    for (const item of staged) {
      item.targetObj.model = item.model;
      if (item.fallbackUsed) {
        reporter.emit(
          ctx,
          "warning",
          `Aperture availability fallback (role=${item.role}): preferred=${APERTURE_PROVIDER}/${item.preferredModel} selected=${item.model}`,
        );
      }
    }

    return undefined;
  }

  async function handleSubagentLaunchToolCall(event, ctx) {
    const policyError = getPolicyError();
    if (policyError) {
      return { block: true, reason: `Aperture availability policy error: ${policyError.message}` };
    }
    const policy = getPolicy();
    if (!policy.enabled) return undefined;

    const input = event?.input;
    if (!isPlainObject(input)) return undefined;

    // Never route or mutate retained resumes.
    if (input.resume !== undefined) return undefined;

    const agentDir = getAgentDir();
    const label = `subagent_launch(${sanitizeDiagnosticText(input.key ?? input.agent ?? "child", 64)})`;

    // Case 1: Explicit model on subagent_launch (NEVER mutate model on subagent_launch; 0.91 ignores it).
    if (typeof input.model === "string" && input.model.trim().length > 0) {
      if (resolveExplicitVirtualRef(input.model, ctx)) {
        return { block: true, reason: virtualChildBlockReason(label) };
      }

      const anyChildEnabled = SUBAGENT_ROLES.some((r) => policy.enabledRoleSet.has(r));
      if (!anyChildEnabled) return undefined;

      // Without cwd (e.g., placed remote child) we cannot prove local native config; preserve explicit physical pin.
      if (typeof input.cwd !== "string" || !input.cwd.trim() || typeof input.agent !== "string" || !input.agent.trim()) {
        return undefined;
      }

      const adapter = await resolveVerifiedAdapter();
      if (!adapter.ok) {
        return { block: true, reason: `Aperture availability preflight unavailable at ${label}: ${adapter.message}` };
      }

      const snapshot = buildPreflightSnapshot({
        pi,
        ctx,
        agent: input.agent,
        task: input.task,
        cwd: input.cwd,
        model: input.model,
      });
      const check = await runPreflightSafely(adapter.resolveSubagentLaunchContract, snapshot);
      if (!check.ok) {
        return { block: true, reason: `Aperture preflight blocked ${label} (${check.code}): ${check.message}` };
      }
      if (check.contract?.model && refersToVirtualMainModel(check.contract.model)) {
        return { block: true, reason: virtualChildBlockReason(label) };
      }

      const effectiveRole = check.contract?.agent?.name;
      if (!SUBAGENT_ROLE_SET.has(effectiveRole) || !policy.enabledRoleSet.has(effectiveRole)) {
        return undefined;
      }
      const builtinCheck = verifyBuiltinAgentFile(check.contract, adapter.ownerRoot);
      if (!builtinCheck.ok) {
        return undefined;
      }

      // If the explicit pin is a managed Aperture physical model for this enabled role,
      // freshly verify it is still advertised at actual admission (never replace/reselect).
      const baseModel = splitThinkingSuffix(check.contract.model ?? input.model).baseModel;
      const prefix = `${APERTURE_PROVIDER}/`;
      if (!baseModel.startsWith(prefix)) return undefined;
      const pinnedId = baseModel.slice(prefix.length);
      if (!APPROVED_ROLE_CHAINS[effectiveRole].includes(pinnedId)) return undefined;

      const transport = validateApertureTransportPreconditions({
        modelRegistry: ctx?.modelRegistry,
        agentDir,
        env,
        targetModelId: pinnedId,
      });
      if (!transport.ok) {
        return { block: true, reason: `Aperture availability blocked ${label}: ${transport.message}` };
      }

      const thinkingCheck = isThinkingLevelCompatible(transport.model, check.contract?.thinking);
      if (!thinkingCheck.ok) {
        return { block: true, reason: `Aperture availability blocked ${label}: ${thinkingCheck.message}` };
      }

      const discovery = await fetchApertureModels({
        baseUrl: policy.baseUrl,
        deadlineMs: policy.deadlineMs,
        signal: ctx?.signal,
        ...(fetchImpl ? { fetch: fetchImpl } : {}),
      });
      reporter.recordObservation({
        role: effectiveRole,
        reason: "subagent_launch_verify",
        outcome: discovery.ok
          ? discovery.modelIds.includes(pinnedId)
            ? "pinned_verified"
            : "pinned_model_unavailable"
          : discovery.reason,
        preferredModel: APPROVED_ROLE_CHAINS[effectiveRole][0],
        selectedModel: discovery.ok && discovery.modelIds.includes(pinnedId) ? pinnedId : null,
        fallbackUsed: pinnedId !== APPROVED_ROLE_CHAINS[effectiveRole][0],
        observation: discovery.observation,
      });
      if (!discovery.ok) {
        const reason = `Aperture availability blocked ${label}: fresh admission check failed (${discovery.reason}) for pinned model '${APERTURE_PROVIDER}/${pinnedId}'.`;
        reporter.emit(ctx, "error", reason);
        return { block: true, reason };
      }
      if (!discovery.modelIds.includes(pinnedId)) {
        const reason = `Aperture availability blocked ${label}: pinned model '${APERTURE_PROVIDER}/${pinnedId}' is no longer advertised at admission; refusing to silently reselect.`;
        reporter.emit(ctx, "error", reason);
        return { block: true, reason };
      }
      return undefined;
    }

    // Case 2: No explicit model on subagent_launch.
    // 0.91 subagent_launch does NOT propagate model mutations; never mutate agent/task/model here.
    const anyChildEnabled = SUBAGENT_ROLES.some((r) => policy.enabledRoleSet.has(r));
    if (typeof input.agent !== "string" || !input.agent.trim()) {
      if (anyChildEnabled) {
        return {
          block: true,
          reason: `Aperture availability blocked ${label}: offer omitted agent; pass an explicit physical model pin.`,
        };
      }
      return undefined;
    }

    if (typeof input.cwd !== "string" || !input.cwd.trim()) {
      if (mightTargetEnabledRoleByName(input.agent, policy.enabledRoleSet)) {
        return {
          block: true,
          reason: `Aperture availability blocked ${label}: offer omitted cwd needed to prove local managed role '${input.agent}'. Call '${PREPARE_TOOL_NAME}' and pass an explicit physical 'model' pin.`,
        };
      }
      if (isVirtualModelObject(ctx?.model)) {
        return { block: true, reason: virtualChildBlockReason(label) };
      }
      return undefined;
    }

    const adapter = await resolveVerifiedAdapter();
    if (!adapter.ok) {
      if (!anyChildEnabled && !isVirtualModelObject(ctx?.model)) return undefined;
      return { block: true, reason: `Aperture availability preflight unavailable at ${label}: ${adapter.message}` };
    }

    const snapshot = buildPreflightSnapshot({
      pi,
      ctx,
      agent: input.agent,
      task: input.task,
      cwd: input.cwd,
    });
    const unmodified = await runPreflightSafely(adapter.resolveSubagentLaunchContract, snapshot);
    if (!unmodified.ok) {
      return { block: true, reason: `Aperture preflight blocked ${label} (${unmodified.code}): ${unmodified.message}` };
    }

    const contract = unmodified.contract;
    if (contract.model && refersToVirtualMainModel(contract.model)) {
      return { block: true, reason: virtualChildBlockReason(label) };
    }

    const effectiveRole = contract.agent?.name;
    if (!SUBAGENT_ROLE_SET.has(effectiveRole) || !policy.enabledRoleSet.has(effectiveRole)) {
      return undefined;
    }

    const builtinCheck = verifyBuiltinAgentFile(contract, adapter.ownerRoot);
    if (!builtinCheck.ok) {
      return undefined;
    }

    const projectTrusted = typeof ctx?.isProjectTrusted === "function" ? ctx.isProjectTrusted() : true;
    const placement = inspectIndependentPlacement({
      role: effectiveRole,
      cwd: input.cwd,
      agentDir,
      projectTrusted,
      parentProvider: ctx?.model?.provider,
      callOptions: undefined,
      agentFilePath: contract.agent?.filePath,
      env,
    });
    if (!placement.ok) {
      return { block: true, reason: placement.message };
    }

    if (typeof contract.model !== "string" || !contract.model.trim()) {
      return {
        block: true,
        reason: `Aperture availability blocked ${label}: role '${effectiveRole}' resolved without a provable local native Pi model.`,
      };
    }

    const expectedPreferredId = APPROVED_ROLE_CHAINS[effectiveRole][0];
    const expectedPreferredQualified = `${APERTURE_PROVIDER}/${expectedPreferredId}`;
    const effectiveBaseModel = splitThinkingSuffix(contract.model).baseModel;
    if (effectiveBaseModel !== expectedPreferredQualified) {
      return undefined;
    }

    const transport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
      targetModelId: expectedPreferredId,
    });
    if (!transport.ok) {
      return { block: true, reason: `Aperture availability blocked ${label}: ${transport.message}` };
    }

    const thinkingCheck = isThinkingLevelCompatible(transport.model, contract.thinking);
    if (!thinkingCheck.ok) {
      return { block: true, reason: `Aperture availability blocked ${label}: ${thinkingCheck.message}` };
    }

    const discovery = await fetchApertureModels({
      baseUrl: policy.baseUrl,
      deadlineMs: policy.deadlineMs,
      signal: ctx?.signal,
      ...(fetchImpl ? { fetch: fetchImpl } : {}),
    });
    const preferredAvailable = discovery.ok && discovery.modelIds.includes(expectedPreferredId);

    reporter.recordObservation({
      role: effectiveRole,
      reason: "subagent_launch",
      outcome: preferredAvailable ? "preferred_available" : discovery.ok ? "preferred_unavailable" : discovery.reason,
      preferredModel: expectedPreferredId,
      selectedModel: preferredAvailable ? expectedPreferredId : null,
      fallbackUsed: false,
      observation: discovery.observation,
    });

    if (preferredAvailable) {
      return undefined;
    }

    const cause = discovery.ok ? "preferred model is not advertised" : `metadata discovery failed (${discovery.reason})`;
    const reason = `Aperture availability blocked dynamic launch of '${effectiveRole}' (${cause}); pi-subagents 0.91 subagent_launch cannot propagate model changes. Call ${PREPARE_TOOL_NAME}({ role: "${effectiveRole}", cwd: ${JSON.stringify(input.cwd)} }) and pass the returned explicit physical 'model' to runs.run(..., { agent: "${effectiveRole}", model, ... }).`;
    reporter.emit(ctx, "warning", reason);
    return { block: true, reason };
  }

  async function executePrepareTool(params, signal, ctx) {
    const failTool = (code, message) => ({
      isError: true,
      content: [{ type: "text", text: `Error (${code}): ${sanitizeDiagnosticText(message, 400)}` }],
      details: { ok: false, code, adviceOnly: true },
    });

    const policyError = getPolicyError();
    if (policyError) return failTool(policyError.reason ?? "invalid_policy", policyError.message);

    const policy = getPolicy();
    const role = typeof params?.role === "string" ? params.role.trim() : "";
    if (!SUBAGENT_ROLE_SET.has(role)) {
      return failTool("role_not_routable", `Role must be one of: ${SUBAGENT_ROLES.join(", ")}.`);
    }
    if (!policy.enabledRoleSet.has(role)) {
      return failTool("role_not_enabled", `Aperture availability routing is not enabled for role '${role}'.`);
    }

    const cwd = resolveChildCwd(ctx?.cwd, params?.cwd);
    const agentDir = getAgentDir();

    const transport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
    });
    if (!transport.ok) return failTool(transport.reason, transport.message);

    const adapter = await resolveVerifiedAdapter();
    if (!adapter.ok) return failTool(adapter.code ?? "preflight_unavailable", adapter.message);

    const snapshot = buildPreflightSnapshot({
      pi,
      ctx,
      agent: role,
      cwd,
      options: params?.agentScope ? { agentScope: params.agentScope } : {},
      context: params?.context,
      thinking: params?.thinking,
    });
    const unmodified = await runPreflightSafely(adapter.resolveSubagentLaunchContract, snapshot);
    if (!unmodified.ok) return failTool(unmodified.code ?? "preflight_error", unmodified.message);

    const contract = unmodified.contract;
    if (contract.agent?.name !== role) {
      return failTool("role_mismatch", `Agent '${role}' resolved to unexpected role '${contract.agent?.name ?? "unknown"}'.`);
    }
    const builtinCheck = verifyBuiltinAgentFile(contract, adapter.ownerRoot);
    if (!builtinCheck.ok) return failTool("shadowed_definition", builtinCheck.reason);

    const projectTrusted = typeof ctx?.isProjectTrusted === "function" ? ctx.isProjectTrusted() : true;
    const placement = inspectIndependentPlacement({
      role,
      cwd,
      agentDir,
      projectTrusted,
      parentProvider: ctx?.model?.provider,
      callOptions: undefined,
      agentFilePath: contract.agent?.filePath,
      env,
    });
    if (!placement.ok) return failTool(placement.code ?? "placement_unsupported", placement.message);

    const expectedPreferredId = APPROVED_ROLE_CHAINS[role][0];
    const expectedPreferredQualified = `${APERTURE_PROVIDER}/${expectedPreferredId}`;
    const effectiveBaseModel = splitThinkingSuffix(contract.model ?? "").baseModel;
    if (effectiveBaseModel !== expectedPreferredQualified) {
      return failTool(
        "configured_registry_drift",
        `Role '${role}' effective model is '${effectiveBaseModel || "none"}', expected managed preferred '${expectedPreferredQualified}'.`,
      );
    }

    const physicalModels = getPhysicalRegistryModels(ctx?.modelRegistry);
    if (!physicalModels) return failTool("invalid_model_registry", "Model registry is unavailable.");

    const resolved = await resolveRoleModel({
      role,
      configuredModels: physicalModels,
      configuredRoleModel: expectedPreferredId,
      baseUrl: policy.baseUrl,
      deadlineMs: policy.deadlineMs,
      signal: signal ?? ctx?.signal,
      ...(fetchImpl ? { fetch: fetchImpl } : {}),
    });

    reporter.recordObservation({
      role,
      reason: "prepare",
      outcome: resolved.ok ? resolved.reason : resolved.discoveryReason ?? resolved.reason,
      preferredModel: expectedPreferredId,
      selectedModel: resolved.selectedModel,
      fallbackUsed: resolved.fallbackUsed,
      observation: resolved.observation,
    });

    if (!resolved.ok) {
      const detail =
        resolved.discoveryReason && resolved.discoveryReason !== "ok"
          ? `${resolved.reason} (${resolved.discoveryReason})`
          : resolved.reason;
      return failTool(resolved.reason, `Unable to prepare Aperture physical model for '${role}': ${detail}.`);
    }

    const targetTransport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
      targetModelId: resolved.selectedModel,
    });
    if (!targetTransport.ok) return failTool(targetTransport.reason, targetTransport.message);

    const thinkingCheck = isThinkingLevelCompatible(targetTransport.model, contract.thinking);
    if (!thinkingCheck.ok) return failTool(thinkingCheck.reason, thinkingCheck.message);

    const finalPreflight = await runPreflightSafely(adapter.resolveSubagentLaunchContract, {
      ...snapshot,
      model: resolved.qualifiedModel,
    });
    if (!finalPreflight.ok) {
      return failTool(
        finalPreflight.code ?? "preflight_error",
        `Candidate '${resolved.qualifiedModel}' rejected by preflight: ${finalPreflight.message}`,
      );
    }

    const finalThinkingCheck = isThinkingLevelCompatible(targetTransport.model, finalPreflight.contract?.thinking);
    if (!finalThinkingCheck.ok) return failTool(finalThinkingCheck.reason, finalThinkingCheck.message);

    if (resolved.fallbackUsed) {
      reporter.emit(
        ctx,
        "warning",
        `Aperture availability prepare fallback (role=${role}): preferred=${APERTURE_PROVIDER}/${expectedPreferredId} selected=${resolved.qualifiedModel}`,
      );
    }

    const summary = [
      `Prepared physical Aperture candidate (point-in-time advice only, not a reusable availability grant; nothing launched):`,
      `role: ${role}`,
      `model: ${resolved.qualifiedModel}`,
      `preferredModel: ${APERTURE_PROVIDER}/${expectedPreferredId}`,
      `fallbackUsed: ${resolved.fallbackUsed}`,
      `cwd: ${cwd}`,
      `Pass this explicit physical model to runs.run(..., { agent: "${role}", model: "${resolved.qualifiedModel}", ... }).`,
    ].join("\n");

    return {
      isError: false,
      content: [{ type: "text", text: summary }],
      details: Object.freeze({
        ok: true,
        role,
        provider: APERTURE_PROVIDER,
        model: resolved.qualifiedModel,
        modelId: resolved.selectedModel,
        preferredModel: `${APERTURE_PROVIDER}/${expectedPreferredId}`,
        fallbackUsed: resolved.fallbackUsed,
        cwd,
        adviceOnly: true,
        observation: resolved.observation,
      }),
    };
  }

  return {
    handleSubagentToolCall,
    handleSubagentLaunchToolCall,
    executePrepareTool,
    resolveVerifiedAdapter,
  };
}
