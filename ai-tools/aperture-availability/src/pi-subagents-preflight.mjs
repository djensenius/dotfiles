import { resolveSubagentLaunchContract } from "pi-subagents/preflight";
import { verifyDeclaredPiSubagentsOwner } from "./preflight-adapter.mjs";

export function getDeclaredPreflightAdapter() {
  const owner = verifyDeclaredPiSubagentsOwner(import.meta.url);
  if (!owner.ok) return owner;
  if (typeof resolveSubagentLaunchContract !== "function") {
    return {
      ok: false,
      code: "preflight_import_failed",
      message: "Imported 'pi-subagents/preflight' does not export resolveSubagentLaunchContract.",
    };
  }
  return {
    ok: true,
    ownerRoot: owner.ownerRoot,
    ownerVersion: owner.ownerVersion,
    resolveSubagentLaunchContract,
  };
}
