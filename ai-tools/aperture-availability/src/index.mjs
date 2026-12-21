import { getAgentDir } from "@earendil-works/pi-coding-agent";
import { getDeclaredPreflightAdapter } from "./pi-subagents-preflight.mjs";
import {
  APERTURE_API,
  APERTURE_AVAILABILITY_CONTRACT,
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
  createApertureAvailabilityExtension,
  parseRolesCsv,
  resolveOptInPolicy,
  validatePolicyObject,
} from "./runtime.mjs";

export {
  APERTURE_API,
  APERTURE_AVAILABILITY_CONTRACT,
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
  createApertureAvailabilityExtension,
  getDeclaredPreflightAdapter,
  parseRolesCsv,
  resolveOptInPolicy,
  validatePolicyObject,
};

export default function apertureAvailabilityExtension(pi, runtimeOptions = {}) {
  return createApertureAvailabilityExtension(pi, {
    getAgentDir,
    preflightAdapter: getDeclaredPreflightAdapter,
    ...runtimeOptions,
  });
}
