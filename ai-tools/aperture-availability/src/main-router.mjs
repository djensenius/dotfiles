import {
  APPROVED_ROLE_CHAINS,
  fetchApertureModels,
  selectRoleModel,
} from "../../lib/aperture-availability.mjs";
import {
  APERTURE_PROVIDER,
  MAIN_THINKING_LEVELS,
  VIRTUAL_MAIN_MODEL_ID,
  VIRTUAL_MAIN_QUALIFIED_ID,
  getPhysicalRegistryModels,
  isModalityCompatible,
  isScopedModelCompatible,
  isThinkingLevelCompatible,
  isVirtualModelObject,
  validateApertureTransportPreconditions,
} from "./policy.mjs";

const MAIN_CHAIN = APPROVED_ROLE_CHAINS.main;
const MAIN_PREFERRED = MAIN_CHAIN[0];
const MAIN_CHAIN_SET = new Set(MAIN_CHAIN);

export const MAIN_VIRTUAL_MODEL_SPEC = Object.freeze({
  provider: APERTURE_PROVIDER,
  id: VIRTUAL_MAIN_MODEL_ID,
  name: "Aperture Main (Availability)",
  thinkingLevels: [...MAIN_THINKING_LEVELS],
  input: ["text", "image"],
  contextWindow: 1_050_000,
  maxTokens: 128_000,
});

function routeError(code, message) {
  const error = new Error(message);
  error.code = code;
  return error;
}

function validatePinnedModelCandidate(pin, reasonLabel, requestThinkingLevel) {
  if (!pin || typeof pin !== "object" || !pin.model || typeof pin.model !== "object") {
    throw routeError(
      `missing_${reasonLabel}_pin`,
      `Aperture main ${reasonLabel} request has no verifiable physical model provenance; refusing to guess or switch models.`,
    );
  }
  const model = pin.model;
  if (isVirtualModelObject(model)) {
    throw routeError(
      "virtual_pin_disallowed",
      `Aperture main ${reasonLabel} request cannot pin virtual model '${VIRTUAL_MAIN_QUALIFIED_ID}'.`,
    );
  }
  if (model.provider !== APERTURE_PROVIDER || !MAIN_CHAIN_SET.has(model.id)) {
    throw routeError(
      "unapproved_pin",
      `Aperture main ${reasonLabel} pinned model '${model.provider}/${model.id}' is not in the approved main chain.`,
    );
  }
  const thinkingLevel = pin.thinkingLevel ?? requestThinkingLevel;
  return { modelId: model.id, thinkingLevel };
}

function validatePhysicalDispatchCompatibility({ modelRegistry, scopedModels, agentDir, env, modelId, thinkingLevel, messages }) {
  const transport = validateApertureTransportPreconditions({
    modelRegistry,
    agentDir,
    env,
    targetModelId: modelId,
  });
  if (!transport.ok) {
    throw routeError(transport.reason, transport.message);
  }
  const physicalModel = transport.model;

  const thinkingCheck = isThinkingLevelCompatible(physicalModel, thinkingLevel);
  if (!thinkingCheck.ok) {
    throw routeError(thinkingCheck.reason, thinkingCheck.message);
  }

  const modalityCheck = isModalityCompatible(physicalModel, messages);
  if (!modalityCheck.ok) {
    throw routeError(modalityCheck.reason, modalityCheck.message);
  }

  const scopeCheck = isScopedModelCompatible(scopedModels, physicalModel, thinkingLevel);
  if (!scopeCheck.ok) {
    throw routeError(scopeCheck.reason, scopeCheck.message);
  }

  return physicalModel;
}

export function createMainRouteHandler({ getPolicy, getPolicyError, getAgentDir, env, fetchImpl, reporter }) {
  return async function routeMainRequest(request, ctx) {
    const policyError = getPolicyError();
    if (policyError) {
      reporter.emit(ctx, "error", `Aperture main routing blocked: ${policyError.message}`);
      throw routeError(policyError.reason ?? "invalid_policy", policyError.message);
    }

    const policy = getPolicy();
    if (!policy.enabledRoleSet.has("main")) {
      const msg = "Aperture availability routing is not enabled for role 'main'.";
      reporter.emit(ctx, "error", msg);
      throw routeError("role_not_enabled", msg);
    }

    const agentDir = getAgentDir();
    const baseTransport = validateApertureTransportPreconditions({
      modelRegistry: ctx?.modelRegistry,
      agentDir,
      env,
    });
    if (!baseTransport.ok) {
      reporter.recordObservation({
        role: "main",
        reason: request?.reason ?? "unknown",
        outcome: baseTransport.reason,
        preferredModel: MAIN_PREFERRED,
        selectedModel: null,
        fallbackUsed: false,
        observation: null,
      });
      reporter.emit(ctx, "error", `Aperture main routing blocked: ${baseTransport.message}`);
      throw routeError(baseTransport.reason, baseTransport.message);
    }

    const reason = request?.reason;
    const physicalModels = getPhysicalRegistryModels(ctx?.modelRegistry);
    if (!physicalModels) {
      const msg = "Aperture main routing blocked: model registry is unavailable.";
      reporter.emit(ctx, "error", msg);
      throw routeError("invalid_model_registry", msg);
    }

    if (reason === "user") {
      // Pre-validate configured registry for main before any network I/O.
      const configuredApertureIds = new Set(
        physicalModels.filter((m) => m.provider === APERTURE_PROVIDER).map((m) => m.id),
      );
      if (!configuredApertureIds.has(MAIN_PREFERRED)) {
        const msg = `Aperture main preferred model '${APERTURE_PROVIDER}/${MAIN_PREFERRED}' is not configured in the model registry.`;
        reporter.emit(ctx, "error", msg);
        throw routeError("configured_registry_drift", msg);
      }

      const discovery = await fetchApertureModels({
        baseUrl: policy.baseUrl,
        deadlineMs: policy.deadlineMs,
        signal: request.signal,
        ...(fetchImpl ? { fetch: fetchImpl } : {}),
      });
      if (!discovery.ok) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: discovery.reason,
          preferredModel: MAIN_PREFERRED,
          selectedModel: null,
          fallbackUsed: false,
          observation: discovery.observation,
        });
        const msg = `Aperture main routing failed: metadata discovery unavailable (${discovery.reason}).`;
        reporter.emit(ctx, "error", msg, "aperture: discovery failed");
        throw routeError("discovery_unavailable", msg);
      }

      const selection = selectRoleModel({
        role: "main",
        configuredModels: physicalModels,
        discoveredModels: [...discovery.modelIds],
      });
      if (!selection.ok) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: selection.reason,
          preferredModel: MAIN_PREFERRED,
          selectedModel: null,
          fallbackUsed: false,
          observation: discovery.observation,
        });
        const msg = `Aperture main routing failed: ${selection.reason}.`;
        reporter.emit(ctx, "error", msg, `aperture: ${selection.reason}`);
        throw routeError(selection.reason, msg);
      }

      let physicalModel;
      try {
        physicalModel = validatePhysicalDispatchCompatibility({
          modelRegistry: ctx.modelRegistry,
          scopedModels: ctx.scopedModels,
          agentDir,
          env,
          modelId: selection.selectedModel,
          thinkingLevel: request.thinkingLevel,
          messages: request.messages,
        });
      } catch (err) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: err.code ?? "incompatible_model",
          preferredModel: MAIN_PREFERRED,
          selectedModel: selection.selectedModel,
          fallbackUsed: selection.fallbackUsed,
          observation: discovery.observation,
        });
        reporter.emit(ctx, "error", `Aperture main routing blocked: ${err.message}`, "aperture: blocked");
        throw err;
      }

      reporter.recordObservation({
        role: "main",
        reason,
        outcome: selection.reason,
        preferredModel: MAIN_PREFERRED,
        selectedModel: selection.selectedModel,
        fallbackUsed: selection.fallbackUsed,
        observation: discovery.observation,
      });

      const prevId =
        request.previous?.model?.provider === APERTURE_PROVIDER ? request.previous.model.id : null;
      const switched = prevId !== null && prevId !== selection.selectedModel;
      const statusText = selection.fallbackUsed
        ? `aperture main→${selection.selectedModel} (fallback)`
        : `aperture main→${selection.selectedModel}`;

      if (selection.fallbackUsed) {
        reporter.emit(
          ctx,
          "warning",
          `Aperture availability fallback (role=main): preferred=${APERTURE_PROVIDER}/${MAIN_PREFERRED} selected=${APERTURE_PROVIDER}/${selection.selectedModel}`,
          statusText,
        );
      } else if (switched) {
        reporter.emit(
          ctx,
          "info",
          `Aperture availability switch (role=main): previous=${APERTURE_PROVIDER}/${prevId} selected=${APERTURE_PROVIDER}/${selection.selectedModel}`,
          statusText,
        );
      } else if (ctx?.hasUI === true && typeof ctx.ui?.setStatus === "function") {
        try {
          ctx.ui.setStatus("aperture-availability", statusText);
        } catch {
          // Ignore stale UI status errors.
        }
      }

      return { model: physicalModel, thinkingLevel: request.thinkingLevel };
    }

    if (reason === "continuation" || reason === "retry" || reason === "direct") {
      let pinned;
      try {
        if (reason === "retry") {
          // Retry may ONLY reuse failed.model (never previous, which could be an earlier turn).
          if (!request?.failed?.model) {
            throw routeError(
              "missing_retry_failed_pin",
              "Aperture main retry requires failed.model provenance; refusing fallback to previous turn or reselection.",
            );
          }
          pinned = validatePinnedModelCandidate(request.failed, "retry", request.thinkingLevel);
        } else {
          pinned = validatePinnedModelCandidate(request.previous, reason, request.thinkingLevel);
        }
      } catch (err) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: err.code ?? "missing_pin",
          preferredModel: MAIN_PREFERRED,
          selectedModel: null,
          fallbackUsed: false,
          observation: null,
        });
        reporter.emit(ctx, "error", `Aperture main ${reason} blocked: ${err.message}`, "aperture: pin missing");
        throw err;
      }

      let physicalModel;
      try {
        physicalModel = validatePhysicalDispatchCompatibility({
          modelRegistry: ctx.modelRegistry,
          scopedModels: ctx.scopedModels,
          agentDir,
          env,
          modelId: pinned.modelId,
          thinkingLevel: pinned.thinkingLevel,
          messages: request.messages,
        });
      } catch (err) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: err.code ?? "incompatible_pin",
          preferredModel: MAIN_PREFERRED,
          selectedModel: pinned.modelId,
          fallbackUsed: pinned.modelId !== MAIN_PREFERRED,
          observation: null,
        });
        reporter.emit(ctx, "error", `Aperture main ${reason} blocked: ${err.message}`, "aperture: blocked");
        throw err;
      }

      // Fresh discovery must verify the exact pinned physical model is still advertised; never replace it.
      const discovery = await fetchApertureModels({
        baseUrl: policy.baseUrl,
        deadlineMs: policy.deadlineMs,
        signal: request.signal,
        ...(fetchImpl ? { fetch: fetchImpl } : {}),
      });
      if (!discovery.ok) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: discovery.reason,
          preferredModel: MAIN_PREFERRED,
          selectedModel: null,
          fallbackUsed: false,
          observation: discovery.observation,
        });
        const msg = `Aperture main ${reason} failed: metadata discovery unavailable (${discovery.reason}).`;
        reporter.emit(ctx, "error", msg, "aperture: discovery failed");
        throw routeError("discovery_unavailable", msg);
      }

      if (!discovery.modelIds.includes(pinned.modelId)) {
        reporter.recordObservation({
          role: "main",
          reason,
          outcome: "pinned_model_unavailable",
          preferredModel: MAIN_PREFERRED,
          selectedModel: null,
          fallbackUsed: false,
          observation: discovery.observation,
        });
        const msg = `Aperture main ${reason} blocked: pinned model '${APERTURE_PROVIDER}/${pinned.modelId}' is no longer advertised; refusing to replace pin.`;
        reporter.emit(ctx, "error", msg, "aperture: pin unavailable");
        throw routeError("pinned_model_unavailable", msg);
      }

      reporter.recordObservation({
        role: "main",
        reason,
        outcome: "pinned_verified",
        preferredModel: MAIN_PREFERRED,
        selectedModel: pinned.modelId,
        fallbackUsed: pinned.modelId !== MAIN_PREFERRED,
        observation: discovery.observation,
      });

      return { model: physicalModel, thinkingLevel: pinned.thinkingLevel };
    }

    const msg = `Aperture main routing blocked: unsupported route reason '${String(reason ?? "")}'.`;
    reporter.emit(ctx, "error", msg);
    throw routeError("unsupported_route_reason", msg);
  };
}
