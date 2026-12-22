// Opt-in personal-only slash command (`/aperture-decision`) calling Pi's native
// OpenAI Decisions adapter (`openai/gpt-6-luna`, `api: "openai-decisions"`) via
// Aperture (`http://ai/v1/decisions`). Advisory only: probabilities are not
// accuracy guarantees, no agents or CI/PR actions run, and no ZDR is claimed.
// Explicit `--personal` and work-context checks are best-effort opt-in guards
// (not an OS/sandbox/DLP security boundary). Ambient extensions in the same Pi
// process can inspect summaries or alter providers/hooks; prefer
// `pi --no-extensions -e ...`. Verify tailnet/DNS resolution for plain HTTP `ai`.

import { lstatSync, readFileSync, realpathSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionCommandContext } from "@earendil-works/pi-coding-agent";

export const COMMAND_NAME = "aperture-decision";
export const DEFAULT_BASE_URL = "http://ai/v1";
export const PINNED_PROVIDER = "openai";
export const PINNED_MODEL_ID = "gpt-6-luna";
export const PINNED_API = "openai-decisions";
export const API_KEY_PLACEHOLDER = "not-required";
export const MAX_SUMMARY_BYTES = 4096;
export const DEFAULT_TIMEOUT_MS = 10_000;
export const ADVISORY_THRESHOLD = 0.9;
const PROBABILITY_SUM_TOLERANCE = 1e-4;
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const WORK_DIR_SEGMENTS = new Set(["work", "workspaces", "pi-work", ".pi-work"]);
const WORK_FLAG_ENV_VARS = ["WORK_CONTEXT", "IS_WORK", "CODESPACES"] as const;
const TRUTHY_WORK_FLAGS = new Set(["1", "true", "yes"]);
const MAX_SELECTION_BYTES = 64 * 1024;
const ABORTED_ERROR_MESSAGE = "Aperture decision aborted (fail closed; no retry or fallback).";
const TIMEOUT_ERROR_MESSAGE = "Aperture decision timed out and aborted (fail closed; no retry or fallback).";
const REQUEST_FAILED_MESSAGE = "Aperture decision request failed (fail closed; no retry or fallback).";
const INVALID_RESPONSE_ERROR_MESSAGE = "Aperture decision failed closed: malformed classifier result (no fallback).";
const UNEXPECTED_MODEL_ERROR_MESSAGE = "Aperture decision failed closed: unexpected model identity returned (no fallback).";

export const DELEGATION_ROLES = ["scout", "planner", "worker", "reviewer"] as const;
export type DelegationRole = (typeof DELEGATION_ROLES)[number];

export const DELEGATION_QUESTIONS = Object.freeze({
	route: Object.freeze({
		type: "choice" as const,
		instructions:
			"Choose the single most appropriate next delegated role for the task summary. Judge only the stated work and available research, plan, or diff.",
		criteria: Object.freeze({
			scout: "Read-only local reconnaissance to locate relevant code/tests and clarify facts before planning or implementation.",
			planner: "Turn researched requirements into a bounded ordered plan with testable acceptance criteria before implementation.",
			worker: "Implement a bounded authorized change after research and a plan are available.",
			reviewer: "Read-only review of an existing diff/branch against a stated specification and test evidence.",
		}),
	}),
	delegation_useful: Object.freeze({
		type: "bool" as const,
		instructions:
			"Does this task summary warrant delegating meaningful scoped work to one of these four roles rather than handling a trivial lookup or question directly?",
		criteria: Object.freeze({
			true: "Meaningful scoped work fits scout, planner, worker, or reviewer delegation.",
			false: "Trivial direct work or work outside scout, planner, worker, and reviewer.",
		}),
	}),
});

export interface ApertureDecisionOptions {
	baseUrl?: string; // Test-only seam: loopback http://<host>:<port>/v1 URL.
	env?: Record<string, string | undefined>; // Test-only seam: environment map for work-context hints.
	timeoutMs?: number; // Test-only seam (loopback baseUrl only): lower request deadline in ms (<= DEFAULT_TIMEOUT_MS).
}

export type ParseResult =
	| { ok: true; summary: string }
	| { ok: false; reason: "work_context_rejected" | "missing_consent" | "unknown_flag" | "invalid_args" | "invalid_summary"; message: string };

export type DecisionOutcome =
	| {
			ok: true; advisoryRole: DelegationRole | null; topChoice: DelegationRole;
			roleProbability: number; usefulProbability: number;
			probabilities: Record<DelegationRole, number>; confidence: number; endpoint: string;
	  }
	| { ok: false; reason: string; message: string };

const isRecord = (value: unknown): value is Record<string, unknown> =>
	typeof value === "object" && value !== null && !Array.isArray(value);
const isUnitNumber = (value: unknown): value is number =>
	typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
const isDelegationRole = (value: unknown): value is DelegationRole =>
	typeof value === "string" && (DELEGATION_ROLES as readonly string[]).includes(value);
const fail = (reason: string, message: string): DecisionOutcome => ({ ok: false, reason, message });

function validateLoopbackBaseUrl(rawUrl: string): string {
	let parsed: URL;
	try { parsed = new URL(rawUrl); } catch { throw new Error("Test baseUrl must be a valid loopback HTTP URL"); }
	const path = parsed.pathname.replace(/\/+$/u, "");
	if (
		parsed.protocol !== "http:" || !LOOPBACK_HOSTS.has(parsed.hostname) || parsed.port === "" ||
		path !== "/v1" || parsed.username !== "" || parsed.password !== "" ||
		parsed.search !== "" || parsed.hash !== ""
	) {
		throw new Error("Test baseUrl must be a loopback http://<host>:<port>/v1 URL with no credentials/query/fragment");
	}
	return `${parsed.origin}/v1`;
}

function validateLoopbackTimeoutMs(rawTimeoutMs: number, hasLoopbackBaseUrl: boolean): number {
	if (!hasLoopbackBaseUrl) throw new Error("Test timeoutMs is only allowed when using a loopback baseUrl");
	if (!Number.isInteger(rawTimeoutMs) || rawTimeoutMs <= 0 || rawTimeoutMs > DEFAULT_TIMEOUT_MS) {
		throw new Error(`Test timeoutMs must be a positive integer <= ${DEFAULT_TIMEOUT_MS}`);
	}
	return rawTimeoutMs;
}

async function readCloneJsonAbortable(clone: Response, signal: AbortSignal): Promise<unknown> {
	const jsonPromise = clone.json();
	if (signal.aborted) { jsonPromise.catch(() => {}); throw signal.reason ?? new Error("aborted"); }
	let onAbort!: () => void;
	const abortPromise = new Promise<never>((_, reject) => {
		onAbort = () => { jsonPromise.catch(() => {}); reject(signal.reason ?? new Error("aborted")); };
		signal.addEventListener("abort", onAbort, { once: true });
	});
	try { return await Promise.race([jsonPromise, abortPromise]); }
	finally { signal.removeEventListener("abort", onAbort); }
}

function hasValidRawDecisionAnswers(parsed: Record<string, unknown>): boolean {
	if (!Object.hasOwn(parsed, "answers") || !Array.isArray(parsed.answers) || parsed.answers.length !== 2) return false;
	let sawRoute = false;
	let sawUseful = false;
	for (const answer of parsed.answers) {
		if (!isRecord(answer) || !Object.hasOwn(answer, "name") || !Object.hasOwn(answer, "type")) return false;
		if (answer.name === "route") {
			if (sawRoute || answer.type !== "choice") return false;
			if (!Object.hasOwn(answer, "probabilities") || !Array.isArray(answer.probabilities) || answer.probabilities.length !== DELEGATION_ROLES.length) {
				return false;
			}
			const seenRoles = new Set<string>();
			for (const entry of answer.probabilities) {
				if (!isRecord(entry) || !Object.hasOwn(entry, "value") || !isDelegationRole(entry.value) || seenRoles.has(entry.value)) {
					return false;
				}
				seenRoles.add(entry.value);
			}
			if (seenRoles.size !== DELEGATION_ROLES.length) return false;
			sawRoute = true;
		} else if (answer.name === "delegation_useful") {
			if (sawUseful || answer.type !== "predicate") return false;
			sawUseful = true;
		} else {
			return false;
		}
	}
	return sawRoute && sawUseful;
}

function createValidatedFetch(
	deadlineSignal: AbortSignal,
	onValidationFailure: (message: string) => void,
): (input: string | URL | Request, init?: RequestInit) => Promise<Response> {
	return async function validatedFetch(input: string | URL | Request, init?: RequestInit): Promise<Response> {
		const fetchSignal = init?.signal && init.signal !== deadlineSignal
			? AbortSignal.any([deadlineSignal, init.signal])
			: deadlineSignal;
		const response = await globalThis.fetch(input, { ...init, redirect: "error", signal: fetchSignal });
		if (!response.ok) return response;

		const failResponse = (message: string): Error => {
			void response.body?.cancel().catch(() => {});
			onValidationFailure(message);
			return new Error(message);
		};
		let parsed: unknown;
		try {
			parsed = await readCloneJsonAbortable(response.clone(), fetchSignal);
		} catch (error) {
			void response.body?.cancel().catch(() => {});
			if (fetchSignal.aborted) throw error;
			throw failResponse(INVALID_RESPONSE_ERROR_MESSAGE);
		}
		if (!isRecord(parsed)) throw failResponse(INVALID_RESPONSE_ERROR_MESSAGE);
		if (!Object.hasOwn(parsed, "model") || parsed.model !== PINNED_MODEL_ID) throw failResponse(UNEXPECTED_MODEL_ERROR_MESSAGE);
		if (!hasValidRawDecisionAnswers(parsed)) throw failResponse(INVALID_RESPONSE_ERROR_MESSAGE);
		return response;
	};
}

function createDeadlineSignal(parentSignal: AbortSignal | undefined, timeoutMs: number) {
	const controller = new AbortController();
	let timedOut = false;
	const onParentAbort = () => controller.abort(parentSignal?.reason);
	if (parentSignal?.aborted) controller.abort(parentSignal.reason);
	else parentSignal?.addEventListener("abort", onParentAbort, { once: true });
	const timer = controller.signal.aborted
		? undefined
		: setTimeout(() => { if (!controller.signal.aborted) { timedOut = true; controller.abort(); } }, timeoutMs);
	return {
		signal: controller.signal,
		didTimeout: () => timedOut,
		cleanup: () => { if (timer !== undefined) clearTimeout(timer); parentSignal?.removeEventListener("abort", onParentAbort); },
	};
}

export function parseDecisionArgs(rawArgs: string): ParseResult {
	let rest = typeof rawArgs === "string" ? rawArgs.trim() : "";
	let personal = false;
	let send = false;
	const usage = `Usage: /${COMMAND_NAME} --personal --send <short non-sensitive summary>`;

	while (rest.startsWith("-")) {
		const splitAt = rest.search(/\s/u);
		const token = splitAt === -1 ? rest : rest.slice(0, splitAt);
		rest = splitAt === -1 ? "" : rest.slice(splitAt).trimStart();
		if (token === "--") break;
		if (token === "--work" || token.startsWith("--work=") || token === "--profile=work") {
			return { ok: false, reason: "work_context_rejected", message: `Refused: /${COMMAND_NAME} is personal-only and rejects --work.` };
		}
		if (token === "--personal") {
			if (personal) return { ok: false, reason: "invalid_args", message: "Refused: duplicate --personal flag." };
			personal = true;
		} else if (token === "--send") {
			if (send) return { ok: false, reason: "invalid_args", message: "Refused: duplicate --send flag." };
			send = true;
		} else {
			return { ok: false, reason: "unknown_flag", message: `Refused: unknown flag. ${usage}` };
		}
	}

	if (!personal || !send) {
		const missing = [!personal ? "--personal" : "", !send ? "--send" : ""].filter(Boolean).join(" and ");
		return { ok: false, reason: "missing_consent", message: `Refused: explicit consent flags required on every call (missing ${missing}). ${usage}` };
	}

	const summary = rest.trim();
	if (summary.length === 0 || summary.includes("\0")) {
		return { ok: false, reason: "invalid_summary", message: `Refused: provide a non-empty text summary (<= ${MAX_SUMMARY_BYTES} UTF-8 bytes) with no NUL bytes.` };
	}
	if (Buffer.byteLength(summary, "utf8") > MAX_SUMMARY_BYTES) {
		return { ok: false, reason: "invalid_summary", message: `Refused: summary exceeds ${MAX_SUMMARY_BYTES} UTF-8 bytes; provide a short non-sensitive summary only.` };
	}
	return { ok: true, summary };
}

function checkProfileSelectionMarker(homeDir: string | undefined): string | null {
	const home = typeof homeDir === "string" ? homeDir.trim() : "";
	if (!home) return null;
	const refuse = (detail: string) => `Refused: ${detail}. /${COMMAND_NAME} is personal-only.`;
	const isEnoent = (error: unknown) => (error as NodeJS.ErrnoException | undefined)?.code === "ENOENT";
	let realHome: string;
	try { realHome = realpathSync(home); }
	catch (error) { return isEnoent(error) ? null : refuse("unreadable profile selection marker (fail closed)"); }
	let homeStat: ReturnType<typeof lstatSync>;
	try { homeStat = lstatSync(realHome); } catch { return refuse("unreadable profile selection marker (fail closed)"); }
	if (!homeStat.isDirectory()) return refuse("unsupported profile selection marker (fail closed)");
	for (const dir of [join(realHome, ".pi"), join(realHome, ".pi", "profiles")]) {
		let dirStat: ReturnType<typeof lstatSync>;
		try { dirStat = lstatSync(dir); }
		catch (error) { return isEnoent(error) ? null : refuse("unreadable profile selection marker (fail closed)"); }
		if (dirStat.isSymbolicLink() || !dirStat.isDirectory()) return refuse("unsupported profile selection marker (fail closed)");
	}
	const markerPath = join(realHome, ".pi", "profiles", "selection.json");
	let stat: ReturnType<typeof lstatSync>;
	try { stat = lstatSync(markerPath); }
	catch (error) { return isEnoent(error) ? null : refuse("unreadable profile selection marker (fail closed)"); }
	if (stat.isSymbolicLink() || !stat.isFile() || stat.size > MAX_SELECTION_BYTES) {
		return refuse("unsupported profile selection marker (fail closed)");
	}
	let raw: string;
	try { raw = readFileSync(markerPath, "utf8"); } catch { return refuse("unreadable profile selection marker (fail closed)"); }
	let parsed: unknown;
	try { parsed = JSON.parse(raw); } catch { return refuse("malformed profile selection marker (fail closed)"); }
	if (!isRecord(parsed) || parsed.schemaVersion !== 1 || typeof parsed.selectedProfile !== "string") {
		return refuse("unknown or malformed profile selection marker (fail closed)");
	}
	if (parsed.selectedProfile === "work") return refuse("profile selection marker is set to work");
	if (parsed.selectedProfile !== "personal") return refuse("unknown profile selection marker value (fail closed)");
	return null;
}

export function detectKnownWorkContext(
	env: Record<string, string | undefined>,
	sessionDir?: string,
	cwd?: string,
): string | null {
	for (const key of ["PI_PROFILE", "DOTFILES_PROFILE", "AI_PROFILE"]) {
		const raw = env[key]?.trim().toLowerCase();
		if (raw && raw !== "personal") {
			return `Refused: non-personal profile environment (${key}). /${COMMAND_NAME} is personal-only.`;
		}
	}
	const workFlag = env.PI_WORK_PROFILE?.trim().toLowerCase();
	if (workFlag && workFlag !== "0" && workFlag !== "false") return `Refused: PI_WORK_PROFILE is enabled. /${COMMAND_NAME} is personal-only.`;
	for (const key of WORK_FLAG_ENV_VARS) {
		const raw = env[key]?.trim().toLowerCase();
		if (raw && TRUTHY_WORK_FLAGS.has(raw)) {
			return `Refused: work environment signal (${key}) is enabled. /${COMMAND_NAME} is personal-only.`;
		}
	}
	for (const dir of [env.PI_CODING_AGENT_DIR, sessionDir, cwd]) {
		if (dir?.split(/[/\\]+/u).some((segment) => WORK_DIR_SEGMENTS.has(segment.toLowerCase()))) {
			return `Refused: known work directory detected. /${COMMAND_NAME} is personal-only.`;
		}
	}
	return checkProfileSelectionMarker(env.HOME);
}

export function validateDecisionResult(result: unknown, endpoint: string): DecisionOutcome {
	if (!isRecord(result)) return fail("invalid_result", INVALID_RESPONSE_ERROR_MESSAGE);
	if (result.stopReason === "aborted") return fail("aborted", ABORTED_ERROR_MESSAGE);
	if (result.stopReason !== "stop") return fail("request_failed", REQUEST_FAILED_MESSAGE);
	if (
		result.provider !== PINNED_PROVIDER || result.model !== PINNED_MODEL_ID ||
		(result.api !== undefined && result.api !== PINNED_API)
	) {
		return fail("invalid_result", UNEXPECTED_MODEL_ERROR_MESSAGE);
	}

	const answers = result.answers;
	if (!isRecord(answers) || !isRecord(answers.route) || !isRecord(answers.delegation_useful)) {
		return fail("invalid_result", "Aperture decision failed closed: missing required answers (no fallback).");
	}
	const { route, delegation_useful: useful } = answers;
	const probs = route.probabilities;
	if (
		Object.keys(answers).length !== 2 ||
		route.type !== "choice" || !isDelegationRole(route.choice) || !isUnitNumber(route.confidence) ||
		!isRecord(probs) || Object.keys(probs).length !== DELEGATION_ROLES.length ||
		!DELEGATION_ROLES.every((role) => Object.hasOwn(probs, role) && isUnitNumber(probs[role])) ||
		useful.type !== "bool" || !isUnitNumber(useful.probability)
	) {
		return fail("invalid_result", "Aperture decision failed closed: invalid answer contract (no fallback).");
	}

	const typedProbs = probs as Record<DelegationRole, number>;
	const sum = DELEGATION_ROLES.reduce((acc, role) => acc + typedProbs[role], 0);
	const topProb = typedProbs[route.choice];
	if (Math.abs(sum - 1) > PROBABILITY_SUM_TOLERANCE || !DELEGATION_ROLES.every((role) => typedProbs[role] <= topProb)) {
		return fail("invalid_result", "Aperture decision failed closed: inconsistent choice probabilities (no fallback).");
	}

	const advisoryRole = topProb >= ADVISORY_THRESHOLD && useful.probability >= ADVISORY_THRESHOLD ? route.choice : null;
	return {
		ok: true, advisoryRole, topChoice: route.choice, roleProbability: topProb,
		usefulProbability: useful.probability, probabilities: typedProbs, confidence: route.confidence, endpoint,
	};
}

export function formatDecisionNotice(outcome: DecisionOutcome): { text: string; level: "info" | "warning" | "error" } {
	if (!outcome.ok) return { text: outcome.message, level: "error" };
	const pct = (value: number) => `${(value * 100).toFixed(1)}%`;
	const dist = DELEGATION_ROLES.map((role) => `${role}=${pct(outcome.probabilities[role])}`).join(", ");
	const summary = outcome.advisoryRole
		? `${outcome.advisoryRole} (top=${pct(outcome.roleProbability)}, delegation_useful=${pct(outcome.usefulProbability)})`
		: `none / defer (top=${outcome.topChoice} ${pct(outcome.roleProbability)}, delegation_useful=${pct(outcome.usefulProbability)})`;
	return {
		level: outcome.advisoryRole ? "info" : "warning",
		text: [
			`Advisory delegation result (GPT-6 Luna via Aperture ${outcome.endpoint}; Pi adapter identity: ${PINNED_PROVIDER}/${PINNED_MODEL_ID}): ${summary}`,
			`Probabilities: ${dist}`,
			"Note: Advisory only; probabilities are not accuracy guarantees, no ZDR is claimed, and no agents or CI/permission/review/merge actions were run.",
		].join("\n"),
	};
}

export function createApertureDecisionExtension(options: ApertureDecisionOptions = {}): (pi: ExtensionAPI) => void {
	const hasLoopbackBaseUrl = options.baseUrl !== undefined;
	const baseUrl = hasLoopbackBaseUrl ? validateLoopbackBaseUrl(options.baseUrl!) : DEFAULT_BASE_URL;
	const endpoint = `${baseUrl}/decisions`;
	const env = options.env ?? process.env;
	const timeoutMs = options.timeoutMs === undefined ? DEFAULT_TIMEOUT_MS : validateLoopbackTimeoutMs(options.timeoutMs, hasLoopbackBaseUrl);

	return function apertureDecisionExtension(pi: ExtensionAPI) {
		pi.registerCommand(COMMAND_NAME, {
			description: "Advisory delegation check via Aperture GPT-6 Luna (personal-only; requires --personal --send <short summary>)",
			handler: async (args: string, ctx: ExtensionCommandContext) => {
				const notify = (text: string, level: "info" | "warning" | "error") => ctx.ui?.notify?.(text, level);
				const parsed = parseDecisionArgs(args);
				if (!parsed.ok) { notify(parsed.message, "error"); return; }

				const workReason = detectKnownWorkContext(env, ctx.sessionManager?.getSessionDir?.(), ctx.cwd);
				if (workReason) { notify(workReason, "error"); return; }

				const catalogModel = ctx.modelRegistry?.findOfType?.("classifier", PINNED_PROVIDER, PINNED_MODEL_ID);
				if (
					!catalogModel || catalogModel.type !== "classifier" || catalogModel.provider !== PINNED_PROVIDER ||
					catalogModel.id !== PINNED_MODEL_ID || catalogModel.api !== PINNED_API ||
					typeof ctx.modelRegistry?.classify !== "function"
				) {
					notify(`Refused: pinned classifier ${PINNED_PROVIDER}/${PINNED_MODEL_ID} (${PINNED_API}) is unavailable (fail closed; no fallback).`, "error");
					return;
				}

				if (ctx.signal?.aborted) { notify(ABORTED_ERROR_MESSAGE, "error"); return; }

				const { headers: _droppedHeaders, ...modelWithoutHeaders } = catalogModel as Record<string, unknown>;
				const requestModel = { ...modelWithoutHeaders, baseUrl };
				const deadline = createDeadlineSignal(ctx.signal, timeoutMs);
				let fetchValidationError: string | null = null;
				let rawResult: unknown;
				try {
					rawResult = await ctx.modelRegistry.classify(
						requestModel as typeof catalogModel,
						{ state: { summary: parsed.summary }, questions: DELEGATION_QUESTIONS },
						{
							apiKey: API_KEY_PLACEHOLDER,
							maxRetries: 0,
							signal: deadline.signal,
							fetch: createValidatedFetch(deadline.signal, (message) => { fetchValidationError ??= message; }),
							transformHeaders: () => ({}),
							onPayload: (payload: unknown, model: { baseUrl?: string; api?: string; provider?: string; id?: string }) => {
								if (model.baseUrl !== baseUrl || model.api !== PINNED_API || model.provider !== PINNED_PROVIDER || model.id !== PINNED_MODEL_ID) {
									throw new Error("Refusing unexpected decision endpoint or model");
								}
								return payload;
							},
						} as Record<string, unknown>,
					);
				} catch {
					notify(
						deadline.didTimeout()
							? TIMEOUT_ERROR_MESSAGE
							: deadline.signal.aborted
								? ABORTED_ERROR_MESSAGE
								: (fetchValidationError ?? REQUEST_FAILED_MESSAGE),
						"error",
					);
					return;
				} finally { deadline.cleanup(); }
				if (deadline.didTimeout()) { notify(TIMEOUT_ERROR_MESSAGE, "error"); return; }
				if (deadline.signal.aborted) { notify(ABORTED_ERROR_MESSAGE, "error"); return; }
				if (fetchValidationError) { notify(fetchValidationError, "error"); return; }
				const notice = formatDecisionNotice(validateDecisionResult(rawResult, endpoint));
				notify(notice.text, notice.level);
			},
		});
	};
}

export default createApertureDecisionExtension();
