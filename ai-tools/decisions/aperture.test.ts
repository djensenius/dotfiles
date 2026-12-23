// Unit tests for ai-tools/decisions/aperture.ts using a fake Pi harness.
// Run: node --test ai-tools/decisions/aperture.test.ts
import assert from "node:assert/strict";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import apertureDecisionDefault, {
	API_KEY_PLACEHOLDER,
	COMMAND_NAME,
	createApertureDecisionExtension,
	DEFAULT_BASE_URL,
	DEFAULT_TIMEOUT_MS,
	DELEGATION_QUESTIONS,
	DELEGATION_ROLES,
	MAX_SUMMARY_BYTES,
	PINNED_API,
	PINNED_MODEL_ID,
	PINNED_PROVIDER,
} from "./aperture.ts";

interface RecordedNotification {
	text: string;
	level: string;
}

function makeCatalogModel(overrides: Record<string, unknown> = {}) {
	return {
		type: "classifier",
		provider: PINNED_PROVIDER,
		id: PINNED_MODEL_ID,
		name: "GPT-6 Luna",
		api: PINNED_API,
		baseUrl: "https://api.openai.com/v1",
		input: ["text", "image"],
		cost: { input: 0.1, output: 0, cacheRead: 0.1, cacheWrite: 0.1 },
		contextWindow: 922_000,
		headers: { "X-Direct-OpenAI": "must-not-inherit" },
		...overrides,
	};
}

function makeValidResult(
	role: (typeof DELEGATION_ROLES)[number] = "scout",
	topProb = 0.94,
	usefulProb = 0.95,
	confidence = 0.88,
) {
	const rest = (1 - topProb) / (DELEGATION_ROLES.length - 1);
	return {
		api: PINNED_API,
		provider: PINNED_PROVIDER,
		model: PINNED_MODEL_ID,
		stopReason: "stop",
		answers: {
			route: {
				type: "choice",
				choice: role,
				confidence,
				probabilities: Object.fromEntries(DELEGATION_ROLES.map((r) => [r, r === role ? topProb : rest])),
			},
			delegation_useful: {
				type: "bool",
				probability: usefulProb,
			},
		},
	};
}

function makeValidWireResponse(
	role: (typeof DELEGATION_ROLES)[number] = "scout",
	topProb = 0.94,
	usefulProb = 0.95,
	confidence = 0.9,
) {
	const rest = (1 - topProb) / (DELEGATION_ROLES.length - 1);
	return {
		model: PINNED_MODEL_ID,
		answers: [
			{
				name: "route",
				type: "choice",
				choice: role,
				confidence,
				probabilities: DELEGATION_ROLES.map((value) => ({ value, probability: value === role ? topProb : rest })),
			},
			{
				name: "delegation_useful",
				type: "predicate",
				probability: usefulProb,
			},
		],
	};
}

function createFakePi(extensionFactory = apertureDecisionDefault) {
	const commands = new Map<string, { description?: string; handler: (args: string, ctx: unknown) => Promise<void> }>();
	const forbiddenCalls: string[] = [];

	const pi = {
		registerCommand(name: string, options: { description?: string; handler: (args: string, ctx: unknown) => Promise<void> }) {
			commands.set(name, options);
		},
		registerTool() { forbiddenCalls.push("registerTool"); },
		registerProvider() { forbiddenCalls.push("registerProvider"); },
		registerVirtualModel() { forbiddenCalls.push("registerVirtualModel"); },
		registerMcpServer() { forbiddenCalls.push("registerMcpServer"); },
		on(event: string) { forbiddenCalls.push(`on:${event}`); },
		setActiveTools() { forbiddenCalls.push("setActiveTools"); },
		sendMessage() { forbiddenCalls.push("sendMessage"); },
		sendUserMessage() { forbiddenCalls.push("sendUserMessage"); },
		exec() { forbiddenCalls.push("exec"); },
	};

	extensionFactory(pi as never);

	return {
		commands,
		forbiddenCalls,
		async invoke(
			args: string,
			opts: {
				catalogModel?: unknown;
				classifyResult?: unknown;
				classifyError?: Error;
				classifyHandler?: (options: Record<string, unknown>) => Promise<unknown>;
				sessionDir?: string;
				cwd?: string;
				signal?: AbortSignal;
			} = {},
		) {
			const notifications: RecordedNotification[] = [];
			const findCalls: Array<[string, string, string]> = [];
			const classifyCalls: Array<{ model: Record<string, unknown>; context: Record<string, unknown>; options: Record<string, unknown> }> = [];
			const catalogModel = "catalogModel" in opts ? opts.catalogModel : makeCatalogModel();

			const ctx = {
				hasUI: true,
				signal: opts.signal,
				cwd: opts.cwd ?? "/synthetic/cwd/must-not-upload",
				sessionManager: {
					getSessionDir: () => opts.sessionDir ?? "/synthetic/home/.pi/agent/sessions",
					getEntries: () => { throw new Error("must not read session transcript"); },
					getBranch: () => { throw new Error("must not read session branch"); },
				},
				ui: {
					notify(text: string, level: string) {
						notifications.push({ text, level });
					},
				},
				modelRegistry: {
					findOfType(type: string, provider: string, id: string) {
						findCalls.push([type, provider, id]);
						return catalogModel;
					},
					async classify(model: Record<string, unknown>, context: Record<string, unknown>, options: Record<string, unknown>) {
						classifyCalls.push({ model, context, options });
						if (opts.classifyHandler) return await opts.classifyHandler(options);
						if (opts.classifyError) throw opts.classifyError;
						return "classifyResult" in opts ? opts.classifyResult : makeValidResult();
					},
				},
			};

			const cmd = commands.get(COMMAND_NAME);
			assert.ok(cmd, `command ${COMMAND_NAME} must be registered`);
			await cmd.handler(args, ctx);
			return { notifications, findCalls, classifyCalls, catalogModel };
		},
	};
}

test("startup registers only the manual slash command with zero tools, providers, hooks, or calls", () => {
	const harness = createFakePi();
	assert.deepEqual([...harness.commands.keys()], [COMMAND_NAME]);
	assert.deepEqual(harness.forbiddenCalls, []);
});

test("factory seam accepts only explicit loopback http://<host>:<port>/v1 URLs", () => {
	for (const valid of [
		"http://127.0.0.1:4321/v1",
		"http://127.0.0.1:4321/v1/",
		"http://localhost:8080/v1",
		"http://[::1]:9000/v1",
	]) {
		assert.doesNotThrow(() => createApertureDecisionExtension({ baseUrl: valid }));
	}
	for (const invalid of [
		"http://ai/v1",
		"https://api.openai.com/v1",
		"https://127.0.0.1:4321/v1",
		"http://127.0.0.1/v1",
		"http://127.0.0.1:4321/v2",
		"http://user:pass@127.0.0.1:4321/v1",
		"http://127.0.0.1:4321/v1?x=1",
		"http://127.0.0.1:4321/v1#frag",
		"http://192.168.1.5:4321/v1",
		"not-a-url",
	]) {
		assert.throws(() => createApertureDecisionExtension({ baseUrl: invalid }), /loopback/i);
	}
});

test("consent flags, --work, unknown/duplicate flags, and bounded summaries fail closed with zero classify calls", async () => {
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
	const oversized = "🌱".repeat(Math.floor(MAX_SUMMARY_BYTES / 4) + 1);
	const cases: Array<[string, RegExp]> = [
		["", /missing --personal and --send/],
		["   ", /missing --personal and --send/],
		["--personal locate tests", /missing --send/],
		["--send locate tests", /missing --personal/],
		["locate tests --personal --send", /missing --personal and --send/],
		["--work --send locate tests", /rejects --work/],
		["--personal --work --send locate tests", /rejects --work/],
		["--work=1 --personal --send locate tests", /rejects --work/],
		["--profile=work --personal --send locate tests", /rejects --work/],
		["--personal --send --unknown locate tests", /Refused: unknown flag\./],
		["--personal --send -x locate tests", /Refused: unknown flag\./],
		["--personal --send --token=sk-synthetic-secret-value locate tests", /Refused: unknown flag\./],
		["--personal --personal --send locate tests", /duplicate --personal/],
		["--personal --send --send locate tests", /duplicate --send/],
		["--personal --send", /non-empty text summary/],
		["--personal --send   ", /non-empty text summary/],
		["--personal --send bad\0summary", /NUL/],
		[`--personal --send ${oversized}`, /exceeds 4096 UTF-8 bytes/],
	];

	for (const [args, pattern] of cases) {
		const res = await harness.invoke(args);
		assert.equal(res.findCalls.length, 0, `expected zero model lookups for: ${args}`);
		assert.equal(res.classifyCalls.length, 0, `expected zero classify calls for: ${args}`);
		assert.equal(res.notifications.length, 1);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, pattern);
		assert.doesNotMatch(res.notifications[0].text, /--unknown|-x|--token|sk-synthetic-secret-value/);
	}
	assert.deepEqual(harness.forbiddenCalls, []);
});

test("known work profile environment variables and work Pi directories fail closed", async () => {
	const workEnvs: Array<Record<string, string | undefined>> = [
		{ PI_PROFILE: "work" },
		{ PI_PROFILE: "enterprise" },
		{ DOTFILES_PROFILE: "work" },
		{ AI_PROFILE: "work" },
		{ PI_WORK_PROFILE: "1" },
		{ PI_WORK_PROFILE: "true" },
		{ PI_CODING_AGENT_DIR: "/tmp/profiles/pi-work" },
		{ PI_CODING_AGENT_DIR: "/Users/synthetic/.pi-work/agent" },
		{ PI_CODING_AGENT_DIR: "/workspaces/agent" },
	];

	for (const env of workEnvs) {
		const harness = createFakePi(createApertureDecisionExtension({ env }));
		const res = await harness.invoke("--personal --send Locate auth tests");
		assert.equal(res.findCalls.length, 0);
		assert.equal(res.classifyCalls.length, 0);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, /personal-only/);
	}

	const sessionWorkHarness = createFakePi(createApertureDecisionExtension({ env: {} }));
	const sessionRes = await sessionWorkHarness.invoke("--personal --send Locate auth tests", {
		sessionDir: "/Users/synthetic/work/sessions",
	});
	assert.equal(sessionRes.classifyCalls.length, 0);
	assert.equal(sessionRes.notifications[0].level, "error");
	assert.match(sessionRes.notifications[0].text, /personal-only/);

	// Explicit personal env and non-work paths (including substrings like "worker-test") succeed.
	const personalHarness = createFakePi(createApertureDecisionExtension({
		env: { PI_PROFILE: "personal", PI_WORK_PROFILE: "0", PI_CODING_AGENT_DIR: "/tmp/worker-test/agent" },
	}));
	const okRes = await personalHarness.invoke("--personal --send -- Investigate -v flag");
	assert.equal(okRes.classifyCalls.length, 1);
	assert.deepEqual(okRes.classifyCalls[0].context.state, { summary: "Investigate -v flag" });
	assert.equal(okRes.notifications[0].level, "info");
});

test("HOME/.pi/profiles/selection.json rejects work, malformed, unknown, and symlink markers and allows personal or absent", async () => {
	const root = mkdtempSync(join(tmpdir(), "aperture-selection-marker-"));
	try {
		const profilesDir = join(root, ".pi", "profiles");
		const markerPath = join(profilesDir, "selection.json");
		const harness = createFakePi(createApertureDecisionExtension({ env: { HOME: root } }));

		// Absent selection.json is allowed.
		const absentRes = await harness.invoke("--personal --send Locate tests");
		assert.equal(absentRes.classifyCalls.length, 1);
		assert.equal(absentRes.notifications[0].level, "info");

		mkdirSync(profilesDir, { recursive: true });

		// Valid personal selection.json is allowed.
		writeFileSync(markerPath, JSON.stringify({ schemaVersion: 1, selectedProfile: "personal", profiles: {} }));
		const personalRes = await harness.invoke("--personal --send Locate tests");
		assert.equal(personalRes.classifyCalls.length, 1);
		assert.equal(personalRes.notifications[0].level, "info");

		// Work, malformed, unknown schemaVersion, and unknown selectedProfile fail closed.
		const rejectedPayloads: Array<[string, RegExp]> = [
			[JSON.stringify({ schemaVersion: 1, selectedProfile: "work", profiles: {} }), /selection marker is set to work/],
			["{broken-json", /malformed profile selection marker/],
			[JSON.stringify({ schemaVersion: 2, selectedProfile: "personal" }), /unknown or malformed profile selection marker/],
			[JSON.stringify({ schemaVersion: 1, selectedProfile: "staging" }), /unknown profile selection marker value/],
		];
		for (const [content, pattern] of rejectedPayloads) {
			writeFileSync(markerPath, content);
			const res = await harness.invoke("--personal --send Locate tests");
			assert.equal(res.classifyCalls.length, 0);
			assert.equal(res.notifications[0].level, "error");
			assert.match(res.notifications[0].text, pattern);
		}

		// Symlink marker fails closed.
		rmSync(markerPath);
		const target = join(root, "real-selection.json");
		writeFileSync(target, JSON.stringify({ schemaVersion: 1, selectedProfile: "personal" }));
		symlinkSync(target, markerPath);
		const symlinkRes = await harness.invoke("--personal --send Locate tests");
		assert.equal(symlinkRes.classifyCalls.length, 0);
		assert.equal(symlinkRes.notifications[0].level, "error");
		assert.match(symlinkRes.notifications[0].text, /unsupported profile selection marker/);
	} finally {
		rmSync(root, { recursive: true, force: true });
	}
});

test("missing catalog model or wrong model identity/API fails closed without fallback", async () => {
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
	const badModels = [
		undefined,
		makeCatalogModel({ type: "chat" }),
		makeCatalogModel({ provider: "typesafe" }),
		makeCatalogModel({ id: "jev-latest" }),
		makeCatalogModel({ api: "typesafe-system-one" }),
		makeCatalogModel({ api: "openai-responses" }),
	];

	for (const catalogModel of badModels) {
		const res = await harness.invoke("--personal --send Locate tests", { catalogModel });
		assert.equal(res.findCalls.length, 1);
		assert.deepEqual(res.findCalls[0], ["classifier", PINNED_PROVIDER, PINNED_MODEL_ID]);
		assert.equal(res.classifyCalls.length, 0);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, /fail closed; no fallback/);
	}
});

test("per-call clone pins http://ai/v1, placeholder apiKey, strips inherited headers, and sends text-only summary", async () => {
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
	const controller = new AbortController();
	const res = await harness.invoke("--send --personal Review the existing diff against issue spec", {
		signal: controller.signal,
		classifyResult: makeValidResult("reviewer", 0.96, 0.95),
	});

	assert.equal(res.findCalls.length, 1);
	assert.equal(res.classifyCalls.length, 1);
	const call = res.classifyCalls[0];
	const original = res.catalogModel as Record<string, unknown>;

	// Per-call clone overrides baseUrl and drops inherited headers without mutating catalog entry.
	assert.equal(call.model.baseUrl, DEFAULT_BASE_URL);
	assert.equal(call.model.provider, PINNED_PROVIDER);
	assert.equal(call.model.id, PINNED_MODEL_ID);
	assert.equal(call.model.api, PINNED_API);
	assert.equal("headers" in call.model, false);
	assert.equal(original.baseUrl, "https://api.openai.com/v1");
	assert.deepEqual(original.headers, { "X-Direct-OpenAI": "must-not-inherit" });

	// Text-only bounded state and fixed advisory questions; no transcript/files/images.
	assert.deepEqual(call.context, {
		state: { summary: "Review the existing diff against issue spec" },
		questions: DELEGATION_QUESTIONS,
	});
	assert.equal("images" in call.context, false);

	// Explicit non-secret placeholder, zero retries, explicit combined AbortSignal, per-call no-redirect fetch, header clearing, and defence-in-depth onPayload guard.
	assert.equal(call.options.apiKey, API_KEY_PLACEHOLDER);
	assert.equal(call.options.maxRetries, 0);
	assert.equal("timeoutMs" in call.options, false);
	assert.ok(call.options.signal instanceof AbortSignal);
	assert.equal(call.options.signal.aborted, false);
	assert.equal(typeof call.options.fetch, "function");
	assert.notEqual(call.options.fetch, globalThis.fetch);
	const transformHeaders = call.options.transformHeaders as (h: Record<string, string>) => Record<string, string>;
	assert.deepEqual(transformHeaders({ "X-Direct-OpenAI": "leak" }), {});
	const onPayload = call.options.onPayload as (p: unknown, m: Record<string, unknown>) => unknown;
	assert.deepEqual(onPayload({ ok: true }, call.model), { ok: true });
	assert.throws(() => onPayload({ ok: true }, { ...call.model, baseUrl: "https://api.openai.com/v1" }), /unexpected decision endpoint/);

	// Advisory notice discloses Aperture route, Pi identity, no accuracy guarantee, no ZDR, no actions.
	assert.equal(res.notifications.length, 1);
	assert.equal(res.notifications[0].level, "info");
	assert.match(res.notifications[0].text, /Advisory delegation result \(GPT-6 Luna via Aperture http:\/\/ai\/v1\/decisions; Pi adapter identity: openai\/gpt-6-luna\): reviewer/);
	assert.match(res.notifications[0].text, /probabilities are not accuracy guarantees/);
	assert.match(res.notifications[0].text, /no ZDR is claimed/);
	assert.match(res.notifications[0].text, /no agents or CI\/permission\/review\/merge actions were run/);
	assert.deepEqual(harness.forbiddenCalls, []);
});

test("advisory threshold defers when role probability or delegation_useful is below 0.9", async () => {
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));

	for (const role of DELEGATION_ROLES) {
		const res = await harness.invoke("--personal --send Valid summary", {
			classifyResult: makeValidResult(role, 0.9, 0.9, 0),
		});
		assert.equal(res.notifications[0].level, "info");
		assert.match(res.notifications[0].text, new RegExp(`: ${role} \\(`));
	}

	for (const [topProb, usefulProb] of [[0.899, 0.99], [0.99, 0.899], [0.5, 0.5]] as const) {
		const res = await harness.invoke("--personal --send Trivial question", {
			classifyResult: makeValidResult("worker", topProb, usefulProb, 1),
		});
		assert.equal(res.notifications[0].level, "warning");
		assert.match(res.notifications[0].text, /none \/ defer/);
	}
});

test("provider errors, aborts, throws, and malformed results fail closed atomically without leaking details", async () => {
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));

	const errRes = await harness.invoke("--personal --send Locate tests", {
		classifyResult: {
			api: PINNED_API, provider: PINNED_PROVIDER, model: PINNED_MODEL_ID,
			answers: {}, stopReason: "error", errorMessage: "SENSITIVE_UPSTREAM_BODY",
		},
	});
	assert.equal(errRes.classifyCalls.length, 1);
	assert.equal(errRes.notifications[0].level, "error");
	assert.doesNotMatch(errRes.notifications[0].text, /SENSITIVE_UPSTREAM_BODY/);
	assert.match(errRes.notifications[0].text, /fail closed; no retry or fallback/);

	const abortRes = await harness.invoke("--personal --send Locate tests", {
		classifyResult: {
			api: PINNED_API, provider: PINNED_PROVIDER, model: PINNED_MODEL_ID,
			answers: {}, stopReason: "aborted",
		},
	});
	assert.equal(abortRes.notifications[0].level, "error");
	assert.match(abortRes.notifications[0].text, /aborted/);

	const throwRes = await harness.invoke("--personal --send Locate tests", {
		classifyError: new Error("SECRET_ERROR_TEXT"),
	});
	assert.equal(throwRes.notifications[0].level, "error");
	assert.doesNotMatch(throwRes.notifications[0].text, /SECRET_ERROR_TEXT/);

	const mutations: Array<(v: Record<string, unknown>) => void> = [
		(v) => { v.provider = "typesafe"; },
		(v) => { v.model = "gpt-5"; },
		(v) => { v.api = "typesafe-system-one"; },
		(v) => { delete v.answers; },
		(v) => { (v.answers as Record<string, unknown>).route = { type: "bool", probability: 0.9 }; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).route).choice = "shell"; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).route).confidence = 1.5; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).route).confidence = Number.NaN; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).delegation_useful).type = "choice"; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).delegation_useful).probability = -0.1; },
		(v) => { delete ((v.answers as Record<string, Record<string, Record<string, unknown>>>).route.probabilities).scout; },
		(v) => { ((v.answers as Record<string, Record<string, Record<string, unknown>>>).route.probabilities).extra = 0; },
		(v) => { ((v.answers as Record<string, Record<string, Record<string, unknown>>>).route.probabilities).scout = 0.5; },
		(v) => { ((v.answers as Record<string, Record<string, unknown>>).route).choice = "planner"; },
		(v) => { (v.answers as Record<string, unknown>).extra = { type: "bool", probability: 0.5 }; },
	];

	for (const mutate of mutations) {
		const candidate = makeValidResult("scout", 0.94, 0.95) as unknown as Record<string, unknown>;
		mutate(candidate);
		const res = await harness.invoke("--personal --send Locate tests", { classifyResult: candidate });
		assert.equal(res.classifyCalls.length, 1);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, /failed closed/);
	}
});

test("factory timeoutMs seam lowers deadline only for loopback and cannot raise production 10s deadline", () => {
	const loopback = "http://127.0.0.1:4321/v1";
	for (const valid of [1, 50, 250, DEFAULT_TIMEOUT_MS]) {
		assert.doesNotThrow(() => createApertureDecisionExtension({ baseUrl: loopback, timeoutMs: valid }));
	}
	// Production (no loopback baseUrl) rejects any timeoutMs override.
	for (const prodOverride of [50, DEFAULT_TIMEOUT_MS, DEFAULT_TIMEOUT_MS + 1]) {
		assert.throws(() => createApertureDecisionExtension({ timeoutMs: prodOverride }), /loopback baseUrl/i);
	}
	// Loopback still cannot raise above DEFAULT_TIMEOUT_MS or pass non-positive/non-integer values.
	for (const invalid of [0, -1, 1.5, Number.NaN, Number.POSITIVE_INFINITY, DEFAULT_TIMEOUT_MS + 1, 60_000]) {
		assert.throws(() => createApertureDecisionExtension({ baseUrl: loopback, timeoutMs: invalid }), /positive integer/i);
	}
});

test("explicit AbortController deadline and combined ctx.signal abort stalled calls with fixed sanitized errors", async () => {
	const harness = createFakePi(createApertureDecisionExtension({
		baseUrl: "http://127.0.0.1:4321/v1",
		timeoutMs: 30,
		env: {},
	}));

	// 1. Deadline fires while classify is stalled and throws on abort.
	const timeoutThrowRes = await harness.invoke("--personal --send Stalled throw test", {
		classifyHandler: (options) => new Promise((_, reject) => {
			const sig = options.signal as AbortSignal;
			sig.addEventListener("abort", () => reject(new Error("SECRET_ABORT_DETAIL")), { once: true });
		}),
	});
	assert.equal(timeoutThrowRes.classifyCalls.length, 1);
	assert.equal(timeoutThrowRes.notifications[0].level, "error");
	assert.equal(
		timeoutThrowRes.notifications[0].text,
		"Aperture decision timed out and aborted (fail closed; no retry or fallback).",
	);
	assert.doesNotMatch(timeoutThrowRes.notifications[0].text, /SECRET_ABORT_DETAIL/);

	// 2. Deadline fires while classify resolves with stopReason: "aborted".
	const timeoutResolveRes = await harness.invoke("--personal --send Stalled resolve test", {
		classifyHandler: (options) => new Promise((resolve) => {
			const sig = options.signal as AbortSignal;
			sig.addEventListener("abort", () => resolve({
				api: PINNED_API, provider: PINNED_PROVIDER, model: PINNED_MODEL_ID,
				answers: {}, stopReason: "aborted",
			}), { once: true });
		}),
	});
	assert.equal(timeoutResolveRes.classifyCalls.length, 1);
	assert.equal(timeoutResolveRes.notifications[0].level, "error");
	assert.equal(
		timeoutResolveRes.notifications[0].text,
		"Aperture decision timed out and aborted (fail closed; no retry or fallback).",
	);

	// 3. Pre-aborted ctx.signal fails closed before calling classify.
	const preAborted = new AbortController();
	preAborted.abort();
	const preAbortRes = await harness.invoke("--personal --send Pre-aborted test", {
		signal: preAborted.signal,
	});
	assert.equal(preAbortRes.classifyCalls.length, 0);
	assert.equal(preAbortRes.notifications[0].level, "error");
	assert.equal(
		preAbortRes.notifications[0].text,
		"Aperture decision aborted (fail closed; no retry or fallback).",
	);

	// 4. Mid-flight ctx.signal abort propagates to combined signal and reports aborted (not timeout).
	const longHarness = createFakePi(createApertureDecisionExtension({
		baseUrl: "http://127.0.0.1:4321/v1",
		timeoutMs: 5_000,
		env: {},
	}));
	const parentController = new AbortController();
	const midFlightRes = await longHarness.invoke("--personal --send Mid-flight cancel test", {
		signal: parentController.signal,
		classifyHandler: (options) => new Promise((_, reject) => {
			const sig = options.signal as AbortSignal;
			sig.addEventListener("abort", () => reject(new Error("parent-cancelled")), { once: true });
			queueMicrotask(() => parentController.abort());
		}),
	});
	assert.equal(midFlightRes.classifyCalls.length, 1);
	assert.equal(midFlightRes.notifications[0].level, "error");
	assert.equal(
		midFlightRes.notifications[0].text,
		"Aperture decision aborted (fail closed; no retry or fallback).",
	);
});

test("per-call fetch wrapper enforces redirect: error without mutating globalThis.fetch", async () => {
	const originalFetch = globalThis.fetch;
	const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
	const res = await harness.invoke("--personal --send Verify per-call redirect policy");

	assert.equal(globalThis.fetch, originalFetch, "extension must never mutate globalThis.fetch");
	assert.equal(res.classifyCalls.length, 1);
	const requestFetch = res.classifyCalls[0].options.fetch as (
		input: string | URL | Request,
		init?: RequestInit,
	) => Promise<Response>;
	assert.equal(typeof requestFetch, "function");
	assert.notEqual(requestFetch, originalFetch);

	const url = new URL("http://ai/v1/decisions");
	const forwarded: Array<{ input: string | URL | Request; init: RequestInit | undefined }> = [];
	const originals: Response[] = [];
	globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
		forwarded.push({ input, init });
		const response = new Response(JSON.stringify(makeValidWireResponse()), {
			status: 200,
			headers: { "content-type": "application/json" },
		});
		originals.push(response);
		return response;
	}) as typeof globalThis.fetch;
	let returned: Response[];
	try {
		returned = [
			await requestFetch(url, { method: "POST", body: "{}" }),
			await requestFetch("http://ai/v1/decisions", { method: "POST", redirect: "follow" }),
			await requestFetch("http://ai/v1/decisions"),
		];
	} finally {
		globalThis.fetch = originalFetch;
	}

	assert.equal(forwarded.length, 3);
	assert.equal(forwarded[0].input, url);
	assert.equal(forwarded[0].init?.method, "POST");
	assert.equal(forwarded[0].init?.body, "{}");
	assert.equal(forwarded[0].init?.redirect, "error");
	assert.equal(forwarded[1].init?.redirect, "error");
	assert.equal(forwarded[2].init?.redirect, "error");
	for (let i = 0; i < originals.length; i++) {
		assert.equal(returned[i], originals[i], "must return the original unmodified Response");
		assert.equal(returned[i].bodyUsed, false, "must inspect a clone without consuming the original Response body");
	}
});

test("known work ctx.cwd fails closed even when PI_CODING_AGENT_DIR and sessionDir are non-work", async () => {
	const harness = createFakePi(createApertureDecisionExtension({
		env: { PI_CODING_AGENT_DIR: "/synthetic/home/.pi/agent" },
	}));
	const nonWorkSessionDir = "/synthetic/home/.pi/agent/sessions";

	for (const workCwd of [
		"/Users/synthetic/work/repo",
		"/workspaces",
		"/workspaces/repo",
		"/Users/synthetic/workspaces/repo",
		"C:\\Users\\synthetic\\Workspaces\\repo",
		"/Users/synthetic/pi-work/repo",
		"/Users/synthetic/.pi-work/repo",
		"C:\\Users\\synthetic\\Work\\repo",
		"C:\\Users\\synthetic\\.PI-WORK\\repo",
	]) {
		const res = await harness.invoke("--personal --send Locate tests", {
			cwd: workCwd,
			sessionDir: nonWorkSessionDir,
		});
		assert.equal(res.findCalls.length, 0, `expected zero model lookups for cwd ${workCwd}`);
		assert.equal(res.classifyCalls.length, 0, `expected zero classify calls for cwd ${workCwd}`);
		assert.equal(res.notifications.length, 1);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, /personal-only/);
		assert.doesNotMatch(res.notifications[0].text, /synthetic|repo/i);
	}

	// Non-work cwd controls succeed when agent dir and session dir are non-work.
	for (const nonWorkCwd of ["/Users/synthetic/worker-repo", "/Users/synthetic/Developer/dotfiles-worktree"]) {
		const okRes = await harness.invoke("--personal --send Locate tests", {
			cwd: nonWorkCwd,
			sessionDir: nonWorkSessionDir,
		});
		assert.equal(okRes.classifyCalls.length, 1, `expected classify call for ${nonWorkCwd}`);
		assert.equal(okRes.notifications[0].level, "info", `expected info for ${nonWorkCwd}`);
	}
});

test("explicit WORK_CONTEXT, IS_WORK, and CODESPACES truthy signals fail closed with zero lookups/calls while false or unset controls succeed", async () => {
	const refusedEnvs: Array<Record<string, string | undefined>> = [
		{ WORK_CONTEXT: "1" },
		{ WORK_CONTEXT: "true" },
		{ WORK_CONTEXT: " True " },
		{ WORK_CONTEXT: "YES" },
		{ IS_WORK: "yes" },
		{ IS_WORK: "1" },
		{ IS_WORK: "true" },
		{ IS_WORK: " Yes " },
		{ CODESPACES: "true" },
		{ CODESPACES: "1" },
		{ CODESPACES: "yes" },
		{ CODESPACES: " TRUE " },
	];

	for (const env of refusedEnvs) {
		const harness = createFakePi(createApertureDecisionExtension({ env }));
		const res = await harness.invoke("--personal --send SECRET_SUMMARY_MUST_NOT_ECHO");
		assert.equal(res.findCalls.length, 0, `expected zero model lookups for ${JSON.stringify(env)}`);
		assert.equal(res.classifyCalls.length, 0, `expected zero classify calls for ${JSON.stringify(env)}`);
		assert.equal(res.notifications.length, 1);
		assert.equal(res.notifications[0].level, "error");
		assert.match(res.notifications[0].text, /personal-only/);
		assert.doesNotMatch(res.notifications[0].text, /SECRET_SUMMARY_MUST_NOT_ECHO/);
	}

	const allowedEnvs: Array<Record<string, string | undefined>> = [
		{},
		{ WORK_CONTEXT: "0", IS_WORK: "no", CODESPACES: "false" },
		{ WORK_CONTEXT: "", IS_WORK: "   ", CODESPACES: "FALSE" },
		{ WORK_CONTEXT: "false", IS_WORK: "0", CODESPACES: "no" },
	];

	for (const env of allowedEnvs) {
		const harness = createFakePi(createApertureDecisionExtension({ env }));
		const res = await harness.invoke("--personal --send Locate personal tests");
		assert.equal(res.findCalls.length, 1, `expected model lookup for ${JSON.stringify(env)}`);
		assert.equal(res.classifyCalls.length, 1, `expected classify call for ${JSON.stringify(env)}`);
		assert.equal(res.notifications.length, 1);
		assert.equal(res.notifications[0].level, "info");
	}
});

test("per-call fetch wrapper validates own top-level model on 2xx clone, returns original unmodified Response, preserves non-2xx, and aborts stalled bodies", async () => {
	const originalFetch = globalThis.fetch;

	// 1. Valid 200 JSON returns the exact original unmodified Response with body unread.
	{
		const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
		const payload = makeValidWireResponse("scout", 0.95, 0.95);
		const expected = new Response(JSON.stringify(payload), {
			status: 200,
			headers: { "content-type": "application/json", "x-test-orig": "preserved" },
		});
		let seenResponse: Response | undefined;
		globalThis.fetch = (async () => expected) as typeof globalThis.fetch;
		try {
			const res = await harness.invoke("--personal --send Valid response passthrough", {
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					seenResponse = await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
					assert.equal(seenResponse, expected);
					assert.equal(seenResponse.bodyUsed, false);
					assert.equal(seenResponse.headers.get("x-test-orig"), "preserved");
					assert.deepEqual(await seenResponse.json(), payload);
					return makeValidResult("scout", 0.95, 0.95);
				},
			});
			assert.equal(res.notifications[0].level, "info");
		} finally {
			globalThis.fetch = originalFetch;
		}
		assert.equal(globalThis.fetch, originalFetch);
	}

	// 2. Non-2xx responses bypass JSON model inspection and return the original Response unmodified.
	for (const [status, rawBody] of [
		[500, JSON.stringify({ error: { message: "SECRET_NON_2XX_ERROR" } })],
		[429, "not-even-json-SECRET_RATE_LIMIT"],
	] as const) {
		const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
		const expected = new Response(rawBody, { status, headers: { "content-type": "application/json" } });
		globalThis.fetch = (async () => expected) as typeof globalThis.fetch;
		try {
			const res = await harness.invoke("--personal --send Non-2xx passthrough", {
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					const got = await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
					assert.equal(got, expected);
					assert.equal(got.bodyUsed, false);
					assert.equal(await got.text(), rawBody);
					return {
						api: PINNED_API, provider: PINNED_PROVIDER, model: PINNED_MODEL_ID,
						answers: {}, stopReason: "error", errorMessage: rawBody,
					};
				},
			});
			assert.equal(res.notifications[0].level, "error");
			assert.equal(res.notifications[0].text, "Aperture decision request failed (fail closed; no retry or fallback).");
			assert.doesNotMatch(res.notifications[0].text, /SECRET_NON_2XX_ERROR|SECRET_RATE_LIMIT/);
		} finally {
			globalThis.fetch = originalFetch;
		}
	}

	// 3. Missing, mismatched, aliased, prototype-inherited, non-object, and invalid JSON 200 responses fail closed with fixed sanitized errors.
	const badCases: Array<{ label: string; body: string; expectedMessage: string; leaked?: string }> = [
		{ label: "missing-model", body: JSON.stringify({ answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "wrong-model", body: JSON.stringify({ model: "SECRET_WRONG_MODEL", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).", leaked: "SECRET_WRONG_MODEL" },
		{ label: "suffixed-model", body: JSON.stringify({ model: "gpt-6-luna-2026-01-01", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).", leaked: "gpt-6-luna-2026-01-01" },
		{ label: "aliased-model", body: JSON.stringify({ model: "openai/gpt-6-luna", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).", leaked: "openai/gpt-6-luna" },
		{ label: "case-variant", body: JSON.stringify({ model: "GPT-6-LUNA", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).", leaked: "GPT-6-LUNA" },
		{ label: "whitespace-model", body: JSON.stringify({ model: " gpt-6-luna ", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "empty-model", body: JSON.stringify({ model: "", answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "null-model", body: JSON.stringify({ model: null, answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "numeric-model", body: JSON.stringify({ model: 42, answers: [] }), expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "proto-model", body: '{"__proto__":{"model":"gpt-6-luna"},"answers":[]}', expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback)." },
		{ label: "null-json", body: "null", expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback)." },
		{ label: "array-json", body: "[]", expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback)." },
		{ label: "string-json", body: JSON.stringify("gpt-6-luna"), expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback)." },
		{ label: "invalid-json", body: "{broken_SECRET_RAW_JSON", expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback).", leaked: "SECRET_RAW_JSON" },
		{ label: "empty-body", body: "", expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback)." },
	];

	for (const mode of ["rethrow", "return-error-result"] as const) {
		for (const item of badCases) {
			const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
			globalThis.fetch = (async () => new Response(item.body, {
				status: 200,
				headers: { "content-type": "application/json" },
			})) as typeof globalThis.fetch;
			try {
				const res = await harness.invoke("--personal --send SECRET_USER_SUMMARY", {
					classifyHandler: async (options) => {
						const requestFetch = options.fetch as typeof globalThis.fetch;
						if (mode === "rethrow") {
							await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
							throw new Error("requestFetch must reject invalid response");
						}
						try {
							await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
							throw new Error("requestFetch must reject invalid response");
						} catch {
							return {
								api: PINNED_API, provider: PINNED_PROVIDER, model: PINNED_MODEL_ID,
								answers: {}, stopReason: "error", errorMessage: "SECRET_INTERNAL_CAUGHT_ERROR",
							};
						}
					},
				});
				assert.equal(res.classifyCalls.length, 1, `${mode}/${item.label}`);
				assert.equal(res.notifications.length, 1, `${mode}/${item.label}`);
				assert.equal(res.notifications[0].level, "error", `${mode}/${item.label}`);
				assert.equal(res.notifications[0].text, item.expectedMessage, `${mode}/${item.label}`);
				assert.doesNotMatch(res.notifications[0].text, /SECRET_USER_SUMMARY|SECRET_INTERNAL_CAUGHT_ERROR/);
				if (item.leaked) {
					assert.equal(res.notifications[0].text.includes(item.leaked), false, `${mode}/${item.label} leaked diagnostic`);
				}
			} finally {
				globalThis.fetch = originalFetch;
			}
		}
	}

	// 4. Stalled 200 response body after headers remains abortable under both deadline timeout and parent ctx.signal.
	{
		const harness = createFakePi(createApertureDecisionExtension({
			baseUrl: "http://127.0.0.1:4321/v1",
			timeoutMs: 40,
			env: {},
		}));
		globalThis.fetch = (async () => new Response(new ReadableStream({ start() {} }), {
			status: 200,
			headers: { "content-type": "application/json" },
		})) as typeof globalThis.fetch;
		try {
			const timeoutRes = await harness.invoke("--personal --send Stalled body timeout test", {
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					await requestFetch("http://127.0.0.1:4321/v1/decisions", { method: "POST", body: "{}", signal: options.signal as AbortSignal });
					return makeValidResult();
				},
			});
			assert.equal(timeoutRes.notifications[0].level, "error");
			assert.equal(timeoutRes.notifications[0].text, "Aperture decision timed out and aborted (fail closed; no retry or fallback).");
		} finally {
			globalThis.fetch = originalFetch;
		}

		const longHarness = createFakePi(createApertureDecisionExtension({
			baseUrl: "http://127.0.0.1:4321/v1",
			timeoutMs: 5_000,
			env: {},
		}));
		const parentController = new AbortController();
		globalThis.fetch = (async () => {
			queueMicrotask(() => parentController.abort());
			return new Response(new ReadableStream({ start() {} }), {
				status: 200,
				headers: { "content-type": "application/json" },
			});
		}) as typeof globalThis.fetch;
		try {
			const abortRes = await longHarness.invoke("--personal --send Stalled body cancel test", {
				signal: parentController.signal,
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					await requestFetch("http://127.0.0.1:4321/v1/decisions", { method: "POST", body: "{}", signal: options.signal as AbortSignal });
					return makeValidResult();
				},
			});
			assert.equal(abortRes.notifications[0].level, "error");
			assert.equal(abortRes.notifications[0].text, "Aperture decision aborted (fail closed; no retry or fallback).");
		} finally {
			globalThis.fetch = originalFetch;
		}
	}

	assert.equal(globalThis.fetch, originalFetch, "extension must never mutate globalThis.fetch");
});

test("per-call fetch wrapper rejects duplicate answer names, refusal-plus-valid entries, extra answers, and duplicate probability values before decode while accepting both valid answer orders", async () => {
	const originalFetch = globalThis.fetch;
	const validRoute = makeValidWireResponse("scout", 0.94, 0.95).answers[0];
	const validRouteWorker = makeValidWireResponse("worker", 0.94, 0.95).answers[0];
	const validUseful = makeValidWireResponse("scout", 0.94, 0.95).answers[1];
	const validUsefulLow = { name: "delegation_useful", type: "predicate", probability: 0.1 };
	const expectedError = "Aperture decision failed closed: malformed classifier result (no fallback).";

	const badPayloads: Array<{ label: string; body: string; leaked?: string }> = [
		{ label: "missing-answers", body: JSON.stringify({ model: PINNED_MODEL_ID }) },
		{ label: "empty-answers", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [] }) },
		{ label: "proto-answers", body: `{"model":"${PINNED_MODEL_ID}","__proto__":{"answers":${JSON.stringify([validRoute, validUseful])}}}` },
		{ label: "route-refusal-before-valid", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [{ name: "route", type: "refusal", message: "SECRET_RAW_REFUSAL_1" }, validRoute, validUseful] }), leaked: "SECRET_RAW_REFUSAL_1" },
		{ label: "route-valid-before-refusal", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, { name: "route", type: "refusal", message: "SECRET_RAW_REFUSAL_2" }, validUseful] }), leaked: "SECRET_RAW_REFUSAL_2" },
		{ label: "duplicate-valid-route", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRouteWorker, validRoute, validUseful] }) },
		{ label: "two-routes-no-useful", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRouteWorker, validRoute] }) },
		{ label: "useful-refusal-before-valid", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, { name: "delegation_useful", type: "refusal", message: "SECRET_RAW_REFUSAL_3" }, validUseful] }), leaked: "SECRET_RAW_REFUSAL_3" },
		{ label: "useful-valid-before-refusal", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, validUseful, { name: "delegation_useful", type: "refusal", message: "SECRET_RAW_REFUSAL_4" }] }), leaked: "SECRET_RAW_REFUSAL_4" },
		{ label: "duplicate-valid-useful", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, validUsefulLow, validUseful] }) },
		{ label: "two-useful-no-route", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validUsefulLow, validUseful] }) },
		{ label: "extra-answer", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, validUseful, { name: "SECRET_EXTRA_ANSWER", type: "predicate", probability: 0.5 }] }), leaked: "SECRET_EXTRA_ANSWER" },
		{ label: "single-refusal-route", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [{ name: "route", type: "refusal", message: "SECRET_SINGLE_REFUSAL" }, validUseful] }), leaked: "SECRET_SINGLE_REFUSAL" },
		{ label: "single-refusal-useful", body: JSON.stringify({ model: PINNED_MODEL_ID, answers: [validRoute, { name: "delegation_useful", type: "refusal", message: "SECRET_SINGLE_USEFUL_REFUSAL" }] }), leaked: "SECRET_SINGLE_USEFUL_REFUSAL" },
		{
			label: "duplicate-prob-5-entries-all-roles",
			body: JSON.stringify({
				model: PINNED_MODEL_ID,
				answers: [
					{
						name: "route",
						type: "choice",
						choice: "scout",
						confidence: 0.9,
						probabilities: [
							{ value: "scout", probability: 0.1 },
							{ value: "scout", probability: 0.94 },
							{ value: "planner", probability: 0.02 },
							{ value: "worker", probability: 0.02 },
							{ value: "reviewer", probability: 0.02 },
						],
					},
					validUseful,
				],
			}),
		},
		{
			label: "duplicate-prob-4-entries-missing-role",
			body: JSON.stringify({
				model: PINNED_MODEL_ID,
				answers: [
					{
						name: "route",
						type: "choice",
						choice: "scout",
						confidence: 0.9,
						probabilities: [
							{ value: "scout", probability: 0.5 },
							{ value: "scout", probability: 0.94 },
							{ value: "planner", probability: 0.03 },
							{ value: "worker", probability: 0.03 },
						],
					},
					validUseful,
				],
			}),
		},
		{
			label: "unknown-prob-role",
			body: JSON.stringify({
				model: PINNED_MODEL_ID,
				answers: [
					{
						name: "route",
						type: "choice",
						choice: "scout",
						confidence: 0.9,
						probabilities: [
							{ value: "scout", probability: 0.94 },
							{ value: "planner", probability: 0.02 },
							{ value: "worker", probability: 0.02 },
							{ value: "SECRET_ROLE", probability: 0.02 },
						],
					},
					validUseful,
				],
			}),
			leaked: "SECRET_ROLE",
		},
		{
			label: "proto-prob-value",
			body: `{"model":"${PINNED_MODEL_ID}","answers":[{"name":"route","type":"choice","choice":"scout","confidence":0.9,"probabilities":[{"__proto__":{"value":"scout"},"probability":0.94},{"value":"planner","probability":0.02},{"value":"worker","probability":0.02},{"value":"reviewer","probability":0.02}]},${JSON.stringify(validUseful)}]}`,
		},
	];

	for (const item of badPayloads) {
		const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
		globalThis.fetch = (async () => new Response(item.body, {
			status: 200,
			headers: { "content-type": "application/json" },
		})) as typeof globalThis.fetch;
		try {
			const res = await harness.invoke("--personal --send SECRET_WIRE_SUMMARY", {
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
					throw new Error(`requestFetch must reject ${item.label}`);
				},
			});
			assert.equal(res.classifyCalls.length, 1, item.label);
			assert.equal(res.notifications.length, 1, item.label);
			assert.equal(res.notifications[0].level, "error", item.label);
			assert.equal(res.notifications[0].text, expectedError, item.label);
			assert.doesNotMatch(res.notifications[0].text, /SECRET_WIRE_SUMMARY/);
			if (item.leaked) {
				assert.equal(res.notifications[0].text.includes(item.leaked), false, `${item.label} leaked raw data`);
			}
		} finally {
			globalThis.fetch = originalFetch;
		}
	}

	// Both valid answer orderings succeed and return the original unmodified Response.
	for (const [label, answers] of [
		["route-first", [validRoute, validUseful]],
		["useful-first", [validUseful, validRoute]],
	] as const) {
		const harness = createFakePi(createApertureDecisionExtension({ env: {} }));
		const expected = new Response(JSON.stringify({ model: PINNED_MODEL_ID, answers }), {
			status: 200,
			headers: { "content-type": "application/json" },
		});
		globalThis.fetch = (async () => expected) as typeof globalThis.fetch;
		try {
			const res = await harness.invoke("--personal --send Valid wire order control", {
				classifyHandler: async (options) => {
					const requestFetch = options.fetch as typeof globalThis.fetch;
					const got = await requestFetch("http://ai/v1/decisions", { method: "POST", body: "{}" });
					assert.equal(got, expected, label);
					assert.equal(got.bodyUsed, false, label);
					return makeValidResult("scout", 0.94, 0.95);
				},
			});
			assert.equal(res.notifications[0].level, "info", label);
		} finally {
			globalThis.fetch = originalFetch;
		}
	}

	assert.equal(globalThis.fetch, originalFetch, "extension must never mutate globalThis.fetch");
});

test("HOME/.pi and HOME/.pi/profiles symlinks, non-directories, and unreadable states fail closed with zero lookups while symlinked HOME ancestor with real subdirectories succeeds", async () => {
	const root = mkdtempSync(join(tmpdir(), "aperture-selection-parents-"));
	const restoreModes: Array<{ path: string; mode: number }> = [];
	const validPersonal = JSON.stringify({ schemaVersion: 1, selectedProfile: "personal", profiles: {} });

	try {
		// External target directories holding an otherwise-valid personal selection marker.
		const extPi = join(root, "ext-pi");
		const extPiProfiles = join(extPi, "profiles");
		mkdirSync(extPiProfiles, { recursive: true });
		writeFileSync(join(extPiProfiles, "selection.json"), validPersonal);

		const extProfiles = join(root, "ext-profiles");
		mkdirSync(extProfiles, { recursive: true });
		writeFileSync(join(extProfiles, "selection.json"), validPersonal);

		const extMarker = join(root, "ext-selection.json");
		writeFileSync(extMarker, validPersonal);

		const assertRefused = async (label: string, home: string, expectedPattern: RegExp) => {
			const harness = createFakePi(createApertureDecisionExtension({ env: { HOME: home } }));
			const res = await harness.invoke("--personal --send SECRET_PARENT_SUMMARY");
			assert.equal(res.findCalls.length, 0, `${label}: expected zero model lookups`);
			assert.equal(res.classifyCalls.length, 0, `${label}: expected zero classify calls`);
			assert.equal(res.notifications.length, 1, label);
			assert.equal(res.notifications[0].level, "error", label);
			assert.match(res.notifications[0].text, expectedPattern, label);
			assert.match(res.notifications[0].text, /personal-only/, label);
			assert.doesNotMatch(res.notifications[0].text, /SECRET_PARENT_SUMMARY/, label);
		};

		const assertAllowed = async (label: string, env: Record<string, string | undefined>) => {
			const harness = createFakePi(createApertureDecisionExtension({ env }));
			const res = await harness.invoke("--personal --send Locate personal tests");
			assert.equal(res.findCalls.length, 1, `${label}: expected model lookup`);
			assert.equal(res.classifyCalls.length, 1, `${label}: expected classify call`);
			assert.equal(res.notifications.length, 1, label);
			assert.equal(res.notifications[0].level, "info", label);
		};

		// 1. Symlinked .pi directory pointing to external dir with valid personal marker.
		const piLinkHome = join(root, "pi-link-home");
		mkdirSync(piLinkHome, { recursive: true });
		symlinkSync(extPi, join(piLinkHome, ".pi"));
		await assertRefused("symlink-.pi", piLinkHome, /unsupported profile selection marker/);

		// 2. Symlinked .pi/profiles directory pointing to external dir with valid personal marker.
		const profilesLinkHome = join(root, "profiles-link-home");
		mkdirSync(join(profilesLinkHome, ".pi"), { recursive: true });
		symlinkSync(extProfiles, join(profilesLinkHome, ".pi", "profiles"));
		await assertRefused("symlink-.pi-profiles", profilesLinkHome, /unsupported profile selection marker/);

		// 3. Dangling .pi and .pi/profiles symlinks fail closed.
		const danglingPiHome = join(root, "dangling-pi-home");
		mkdirSync(danglingPiHome, { recursive: true });
		symlinkSync(join(root, "missing-target"), join(danglingPiHome, ".pi"));
		await assertRefused("dangling-.pi", danglingPiHome, /unsupported profile selection marker/);

		const danglingProfilesHome = join(root, "dangling-profiles-home");
		mkdirSync(join(danglingProfilesHome, ".pi"), { recursive: true });
		symlinkSync(join(root, "missing-target"), join(danglingProfilesHome, ".pi", "profiles"));
		await assertRefused("dangling-.pi-profiles", danglingProfilesHome, /unsupported profile selection marker/);

		// 4. Non-directory .pi (regular file) and non-directory .pi/profiles (regular file) fail closed.
		const filePiHome = join(root, "file-pi-home");
		mkdirSync(filePiHome, { recursive: true });
		writeFileSync(join(filePiHome, ".pi"), "not-a-directory");
		await assertRefused("file-.pi", filePiHome, /unsupported profile selection marker/);

		const fileProfilesHome = join(root, "file-profiles-home");
		mkdirSync(join(fileProfilesHome, ".pi"), { recursive: true });
		writeFileSync(join(fileProfilesHome, ".pi", "profiles"), "not-a-directory");
		await assertRefused("file-.pi-profiles", fileProfilesHome, /unsupported profile selection marker/);

		// 5. Unchanged final-file symlink and directory selection.json fail closed.
		const fileLinkHome = join(root, "file-link-home");
		mkdirSync(join(fileLinkHome, ".pi", "profiles"), { recursive: true });
		symlinkSync(extMarker, join(fileLinkHome, ".pi", "profiles", "selection.json"));
		await assertRefused("symlink-selection.json", fileLinkHome, /unsupported profile selection marker/);

		const dirMarkerHome = join(root, "dir-marker-home");
		mkdirSync(join(dirMarkerHome, ".pi", "profiles", "selection.json"), { recursive: true });
		await assertRefused("dir-selection.json", dirMarkerHome, /unsupported profile selection marker/);

		// 6. Unknown profile selection value and unknown schema version fail closed.
		const unknownValHome = join(root, "unknown-val-home");
		mkdirSync(join(unknownValHome, ".pi", "profiles"), { recursive: true });
		writeFileSync(join(unknownValHome, ".pi", "profiles", "selection.json"), JSON.stringify({ schemaVersion: 1, selectedProfile: "unknown-profile" }));
		await assertRefused("unknown-selectedProfile", unknownValHome, /unknown profile selection marker value/);

		// 7. Unexpected HOME states: regular file, path under regular file (ENOTDIR), symlink loop (ELOOP).
		const fileHome = join(root, "home-is-file");
		writeFileSync(fileHome, "not-a-directory");
		await assertRefused("home-is-file", fileHome, /unsupported profile selection marker/);
		await assertRefused("home-under-file", join(fileHome, "child"), /unreadable profile selection marker/);

		const loopHome = join(root, "home-loop");
		symlinkSync(loopHome, loopHome);
		await assertRefused("home-loop", loopHome, /unreadable profile selection marker/);

		// 8. Unreadable owned directories and marker file fail closed (non-root hosts/CI).
		if (typeof process.getuid === "function" && process.getuid() !== 0) {
			const unreadablePiHome = join(root, "unreadable-pi-home");
			const unreadablePi = join(unreadablePiHome, ".pi");
			mkdirSync(join(unreadablePi, "profiles"), { recursive: true });
			writeFileSync(join(unreadablePi, "profiles", "selection.json"), validPersonal);
			chmodSync(unreadablePi, 0o000);
			restoreModes.push({ path: unreadablePi, mode: 0o700 });
			await assertRefused("unreadable-.pi", unreadablePiHome, /unreadable profile selection marker/);

			const unreadableProfilesHome = join(root, "unreadable-profiles-home");
			const unreadableProfiles = join(unreadableProfilesHome, ".pi", "profiles");
			mkdirSync(unreadableProfiles, { recursive: true });
			writeFileSync(join(unreadableProfiles, "selection.json"), validPersonal);
			chmodSync(unreadableProfiles, 0o000);
			restoreModes.push({ path: unreadableProfiles, mode: 0o700 });
			await assertRefused("unreadable-.pi-profiles", unreadableProfilesHome, /unreadable profile selection marker/);

			const unreadableMarkerHome = join(root, "unreadable-marker-home");
			const unreadableMarker = join(unreadableMarkerHome, ".pi", "profiles", "selection.json");
			mkdirSync(join(unreadableMarkerHome, ".pi", "profiles"), { recursive: true });
			writeFileSync(unreadableMarker, validPersonal);
			chmodSync(unreadableMarker, 0o000);
			restoreModes.push({ path: unreadableMarker, mode: 0o600 });
			await assertRefused("unreadable-selection.json", unreadableMarkerHome, /unreadable profile selection marker/);
		}

		// 9. Symlinked HOME ancestor (OS /var -> /private/var style) with REAL owned subdirectories succeeds.
		const realAncestor = join(root, "real-ancestor");
		const realUserHome = join(realAncestor, "user-home");
		mkdirSync(join(realUserHome, ".pi", "profiles"), { recursive: true });
		writeFileSync(join(realUserHome, ".pi", "profiles", "selection.json"), validPersonal);
		const ancestorLink = join(root, "ancestor-link");
		symlinkSync(realAncestor, ancestorLink);
		await assertAllowed("symlinked-HOME-ancestor-valid", { HOME: join(ancestorLink, "user-home") });

		const directHomeLink = join(root, "direct-home-link");
		symlinkSync(realUserHome, directHomeLink);
		await assertAllowed("direct-symlinked-HOME-valid", { HOME: directHomeLink });

		// Symlinked HOME ancestor with absent metadata succeeds and does NOT create .pi.
		const realEmptyUserHome = join(realAncestor, "empty-user-home");
		mkdirSync(realEmptyUserHome, { recursive: true });
		await assertAllowed("symlinked-HOME-ancestor-absent", { HOME: join(ancestorLink, "empty-user-home") });
		assert.equal(existsSync(join(realEmptyUserHome, ".pi")), false, "must not create .pi directory");

		// Symlinked HOME ancestor containing a symlinked .pi/profiles still refuses.
		const realBadUserHome = join(realAncestor, "bad-user-home");
		mkdirSync(join(realBadUserHome, ".pi"), { recursive: true });
		symlinkSync(extProfiles, join(realBadUserHome, ".pi", "profiles"));
		await assertRefused("symlinked-HOME-ancestor-with-symlinked-profiles", join(ancestorLink, "bad-user-home"), /unsupported profile selection marker/);

		// 10. Valid real metadata, absent-metadata, nonexistent HOME, and missing/empty HOME controls succeed.
		await assertAllowed("valid-real-metadata", { HOME: realUserHome });
		await assertAllowed("absent-metadata-real-home", { HOME: realEmptyUserHome });
		assert.equal(existsSync(join(realEmptyUserHome, ".pi")), false);

		const piOnlyHome = join(root, "pi-only-home");
		mkdirSync(join(piOnlyHome, ".pi"), { recursive: true });
		await assertAllowed("absent-profiles-dir", { HOME: piOnlyHome });
		assert.equal(existsSync(join(piOnlyHome, ".pi", "profiles")), false);

		const profilesOnlyHome = join(root, "profiles-only-home");
		mkdirSync(join(profilesOnlyHome, ".pi", "profiles"), { recursive: true });
		await assertAllowed("absent-selection-file", { HOME: profilesOnlyHome });

		const nonexistentHome = join(root, "does-not-exist-home");
		await assertAllowed("nonexistent-HOME", { HOME: nonexistentHome });
		assert.equal(existsSync(nonexistentHome), false);

		await assertAllowed("missing-HOME", {});
		await assertAllowed("empty-HOME", { HOME: "   " });
	} finally {
		for (const item of restoreModes) {
			try { chmodSync(item.path, item.mode); } catch { /* ignore cleanup error */ }
		}
		rmSync(root, { recursive: true, force: true });
	}
});
