// True Pi 1.10.0 native-adapter loopback integration tests for ai-tools/decisions/aperture.ts.
// Runs the installed Pi binary in isolated RPC mode against local stub servers only.
// Run: node --test ai-tools/decisions/aperture-loopback.test.ts
import assert from "node:assert/strict";
import { type ChildProcessByStdio, spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import type { Socket } from "node:net";
import type { Readable, Writable } from "node:stream";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const extensionPath = resolve(here, "aperture.ts");
const extensionHref = pathToFileURL(extensionPath).href;
const piLookup = spawnSync("which", ["pi"], { encoding: "utf8" });
const piPath = piLookup.status === 0 ? piLookup.stdout.trim() : null;

interface CapturedRequest {
	method: string;
	url: string;
	headers: Record<string, string | string[] | undefined>;
	body: Record<string, unknown>;
}

interface RpcRecord {
	id?: string;
	type?: string;
	command?: string;
	success?: boolean;
	method?: string;
	message?: string;
	notifyType?: string;
	data?: Record<string, unknown>;
}

function decisionResponse(
	choice: "scout" | "planner" | "worker" | "reviewer",
	topProb: number,
	usefulProb: number,
	model: unknown = "gpt-6-luna",
) {
	const roles = ["scout", "planner", "worker", "reviewer"] as const;
	const rest = (1 - topProb) / (roles.length - 1);
	return {
		model,
		answers: [
			{
				name: "route",
				type: "choice",
				choice,
				confidence: 0.9,
				probabilities: roles.map((value) => ({ value, probability: value === choice ? topProb : rest })),
			},
			{
				name: "delegation_useful",
				type: "predicate",
				probability: usefulProb,
			},
		],
		usage: { input_tokens: 24, output_tokens: 0 },
	};
}

function createChildCloser(child: ChildProcessByStdio<Writable, Readable, Readable>, killTimeoutMs = 5000) {
	let closed = false;
	let settledCode: number | null = null;
	const closedPromise = new Promise<number | null>((resolveClose) => {
		const finish = (code: number | null) => {
			if (closed) return;
			closed = true;
			settledCode = code;
			resolveClose(code);
		};
		child.once("close", (code) => finish(code));
		child.once("error", () => finish(child.exitCode ?? null));
		if (
			(child.exitCode !== null || child.signalCode !== null) &&
			(child.stdout.destroyed || child.stdout.readableEnded) &&
			(child.stderr.destroyed || child.stderr.readableEnded)
		) {
			finish(child.exitCode);
		}
	});
	child.stdin.on("error", () => {});

	const close = async (): Promise<number | null> => {
		if (!closed) {
			if (!child.stdin.destroyed && !child.stdin.writableEnded) {
				try { child.stdin.end(); } catch { /* ignore already-closed stdin */ }
			}
			if (child.exitCode !== null || child.signalCode !== null) {
				child.stdout.resume();
				child.stderr.resume();
			}
			let timer: ReturnType<typeof setTimeout> | undefined;
			try {
				await Promise.race([
					closedPromise,
					new Promise<void>((resolveTimer) => {
						timer = setTimeout(() => {
							if (!closed) {
								if (child.exitCode === null && child.signalCode === null) {
									try { child.kill("SIGKILL"); } catch { /* already exited */ }
								} else {
									child.stdin.destroy();
									child.stdout.destroy();
									child.stderr.destroy();
								}
							}
							resolveTimer();
						}, killTimeoutMs);
					}),
				]);
			} finally {
				if (timer !== undefined) clearTimeout(timer);
			}
		}
		return closed ? settledCode : await closedPromise;
	};

	return { close, closedPromise, isClosed: () => closed };
}

async function startRpcSession(opts: {
	baseUrl?: string;
	timeoutMs?: number;
	directExtension?: boolean;
	proxyUrl: string;
	extraEnv?: Record<string, string>;
	modelsJson?: Record<string, unknown>;
	authJson?: Record<string, unknown>;
	selectionMarkerRaw?: string;
	cwdSubdir?: string;
	sessionDirSubdir?: string;
}) {
	assert.ok(piPath, "pi executable must be installed to run native loopback verification");
	const scratch = mkdtempSync(join(tmpdir(), "pi-aperture-loopback-"));
	const agentDir = join(scratch, "agent");
	mkdirSync(agentDir, { recursive: true, mode: 0o700 });
	const sessionCwd = opts.cwdSubdir ? join(scratch, opts.cwdSubdir) : scratch;
	if (opts.cwdSubdir) mkdirSync(sessionCwd, { recursive: true, mode: 0o700 });
	const sessionDir = opts.sessionDirSubdir ? join(scratch, opts.sessionDirSubdir) : undefined;
	if (sessionDir) mkdirSync(sessionDir, { recursive: true, mode: 0o700 });
	if (opts.modelsJson) writeFileSync(join(agentDir, "models.json"), JSON.stringify(opts.modelsJson));
	if (opts.authJson) writeFileSync(join(agentDir, "auth.json"), JSON.stringify(opts.authJson));
	if (opts.selectionMarkerRaw !== undefined) {
		const profilesDir = join(scratch, ".pi", "profiles");
		mkdirSync(profilesDir, { recursive: true, mode: 0o700 });
		writeFileSync(join(profilesDir, "selection.json"), opts.selectionMarkerRaw);
	}

	let targetExtensionPath = extensionPath;
	if (!opts.directExtension) {
		assert.ok(opts.baseUrl, "baseUrl required when not loading production extension directly");
		targetExtensionPath = join(scratch, "aperture-loopback-wrapper.ts");
		const factoryOpts = opts.timeoutMs === undefined
			? { baseUrl: opts.baseUrl }
			: { baseUrl: opts.baseUrl, timeoutMs: opts.timeoutMs };
		writeFileSync(
			targetExtensionPath,
			`import { createApertureDecisionExtension } from ${JSON.stringify(extensionHref)};\nexport default createApertureDecisionExtension(${JSON.stringify(factoryOpts)});\n`,
		);
	}

	const env: Record<string, string> = {
		HOME: scratch,
		TMPDIR: scratch,
		TMP: scratch,
		TEMP: scratch,
		PATH: process.env.PATH ?? "",
		PI_CODING_AGENT_DIR: agentDir,
		XDG_CONFIG_HOME: join(scratch, ".config"),
		XDG_CACHE_HOME: join(scratch, ".cache"),
		XDG_DATA_HOME: join(scratch, ".local/share"),
		PI_OFFLINE: "1",
		PI_TELEMETRY: "0",
		NO_PROXY: "127.0.0.1,localhost",
		no_proxy: "127.0.0.1,localhost",
		HTTP_PROXY: opts.proxyUrl,
		HTTPS_PROXY: opts.proxyUrl,
		http_proxy: opts.proxyUrl,
		https_proxy: opts.proxyUrl,
		...opts.extraEnv,
	};

	const child = spawn(
		piPath,
		[
			"--mode", "rpc",
			...(sessionDir ? ["--session-dir", sessionDir] : ["--no-session"]),
			"--no-extensions",
			"--no-skills",
			"--no-prompt-templates",
			"--no-themes",
			"--no-context-files",
			"--no-tools",
			"--no-mcp",
			"--offline",
			"--no-approve",
			"-e", targetExtensionPath,
		],
		{ cwd: sessionCwd, env, stdio: ["pipe", "pipe", "pipe"] },
	);
	const childCloser = createChildCloser(child);

	const records: RpcRecord[] = [];
	let stdoutBuffer = "";
	let stderr = "";
	child.stderr.on("data", (chunk: Buffer) => { stderr += chunk.toString("utf8"); });
	child.stdout.on("data", (chunk: Buffer) => {
		stdoutBuffer += chunk.toString("utf8");
		let newlineIndex: number;
		while ((newlineIndex = stdoutBuffer.indexOf("\n")) !== -1) {
			const line = stdoutBuffer.slice(0, newlineIndex).replace(/\r$/u, "");
			stdoutBuffer = stdoutBuffer.slice(newlineIndex + 1);
			if (line) records.push(JSON.parse(line) as RpcRecord);
		}
	});

	let seq = 0;
	const request = async (command: Record<string, unknown>) => {
		const id = `req-${++seq}`;
		const beforeNotifications = records.filter((r) => r.type === "extension_ui_request" && r.method === "notify").length;
		if (!childCloser.isClosed() && !child.stdin.destroyed && !child.stdin.writableEnded) {
			child.stdin.write(`${JSON.stringify({ id, ...command })}\n`);
		}
		for (let i = 0; i < 400; i++) {
			const response = records.find((r) => r.id === id && r.type === "response");
			if (response) {
				const notifications = records
					.filter((r) => r.type === "extension_ui_request" && r.method === "notify")
					.slice(beforeNotifications);
				return { response, notifications };
			}
			if (childCloser.isClosed()) {
				throw new Error(`RPC child exited before responding to ${id}; stderr=${stderr}`);
			}
			await new Promise((r) => setTimeout(r, 25));
		}
		throw new Error(`Timed out waiting for RPC response ${id}; stderr=${stderr}`);
	};

	const close = async () => {
		try {
			const exitCode = await childCloser.close();
			return { exitCode, stderr, records };
		} finally {
			rmSync(scratch, { recursive: true, force: true });
		}
	};

	return { request, close, records };
}

test("Pi 1.10 native openai-decisions adapter sends exact loopback /v1/decisions request with no startup traffic, LLM chat, or error retry", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	let nextStatus = 200;
	let nextBody: unknown = decisionResponse("scout", 0.95, 0.94);

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			const raw = Buffer.concat(chunks).toString("utf8");
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(raw) as Record<string, unknown>,
			});
			res.writeHead(nextStatus, { "content-type": "application/json" });
			res.end(JSON.stringify(nextBody));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		const session = await startRpcSession({ baseUrl, proxyUrl });
		try {
			// Startup: only our manual command is registered; zero network traffic.
			const cmds = await session.request({ type: "get_commands" });
			assert.equal(cmds.response.success, true);
			const names = ((cmds.response.data?.commands as Array<{ name: string }>) ?? []).map((c) => c.name);
			assert.deepEqual(names, ["aperture-decision"]);
			assert.equal(requests.length, 0);

			// Missing consent and --work fail closed with zero network requests.
			for (const badCmd of [
				"/aperture-decision Locate feature X tests",
				"/aperture-decision --personal Locate feature X tests",
				"/aperture-decision --send Locate feature X tests",
				"/aperture-decision --work --send Locate feature X tests",
			]) {
				const refused = await session.request({ type: "prompt", message: badCmd });
				assert.equal(refused.response.success, true);
				assert.equal(refused.response.data?.disposition, "handled");
				assert.equal(refused.notifications.length, 1);
				assert.equal(refused.notifications[0].notifyType, "error");
				assert.equal(requests.length, 0);
			}

			// Valid call 1: exact POST /v1/decisions payload and placeholder auth.
			const summary = "Locate the existing tests for feature X before planning";
			const ok = await session.request({ type: "prompt", message: `/aperture-decision --personal --send ${summary}` });
			assert.equal(ok.response.success, true);
			assert.equal(ok.response.data?.disposition, "handled");
			assert.equal(requests.length, 1);

			const req1 = requests[0];
			assert.equal(req1.method, "POST");
			assert.equal(req1.url, "/v1/decisions");
			assert.equal(req1.headers.authorization, "Bearer not-required");
			assert.equal(req1.headers["content-type"], "application/json");
			assert.equal(req1.body.model, "gpt-6-luna");
			assert.deepEqual(JSON.parse(req1.body.input as string), { summary });
			const questions = req1.body.questions as Array<Record<string, unknown>>;
			assert.equal(questions.length, 2);
			assert.equal(questions[0].type, "choice");
			assert.equal(questions[0].name, "route");
			assert.deepEqual(
				(questions[0].choices as Array<{ value: string }>).map((c) => c.value),
				["scout", "planner", "worker", "reviewer"],
			);
			assert.equal(questions[1].type, "predicate");
			assert.equal(questions[1].name, "delegation_useful");

			assert.equal(ok.notifications.length, 1);
			assert.equal(ok.notifications[0].notifyType, "info");
			assert.match(ok.notifications[0].message ?? "", /Advisory delegation result \(GPT-6 Luna via Aperture/);
			assert.match(ok.notifications[0].message ?? "", /openai\/gpt-6-luna\): scout/);
			assert.match(ok.notifications[0].message ?? "", /probabilities are not accuracy guarantees/);
			assert.match(ok.notifications[0].message ?? "", /no ZDR is claimed/);

			// Valid call 2: low delegation_useful defers without forcing a role.
			nextBody = decisionResponse("worker", 0.96, 0.2);
			const deferred = await session.request({ type: "prompt", message: "/aperture-decision --personal --send What is 2 plus 2" });
			assert.equal(deferred.response.data?.disposition, "handled");
			assert.equal(requests.length, 2);
			assert.equal(deferred.notifications[0].notifyType, "warning");
			assert.match(deferred.notifications[0].message ?? "", /none \/ defer/);

			// Error call 3: HTTP 500 fails closed with strictly 1 request (zero retries) and no leaked body.
			nextStatus = 500;
			nextBody = { error: { message: "SYNTHETIC_INTERNAL_ERROR_DO_NOT_ECHO" } };
			const failed = await session.request({ type: "prompt", message: "/aperture-decision --personal --send Trigger upstream error" });
			assert.equal(failed.response.data?.disposition, "handled");
			assert.equal(requests.length, 3);
			assert.equal(failed.notifications[0].notifyType, "error");
			assert.match(failed.notifications[0].message ?? "", /fail closed; no retry or fallback/);
			assert.doesNotMatch(failed.notifications[0].message ?? "", /SYNTHETIC_INTERNAL_ERROR_DO_NOT_ECHO/);

			// No LLM chat run occurred at any point.
			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter ignores ambient OPENAI_API_KEY, auth.json, and models.json openai overrides, and rejects work env or selection.json", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(JSON.stringify(decisionResponse("reviewer", 0.96, 0.95)));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		// Adversarial OpenAI credentials/headers/baseUrl must never leak or redirect the decision call.
		const session = await startRpcSession({
			baseUrl,
			proxyUrl,
			extraEnv: { OPENAI_API_KEY: "sk-synthetic-env-must-not-be-sent" },
			modelsJson: {
				providers: {
					openai: {
						baseUrl: "http://127.0.0.1:1/wrong-openai-base",
						apiKey: "sk-synthetic-models-json-secret",
						headers: { "X-Direct-OpenAI-Leak": "should-never-appear" },
					},
				},
			},
			authJson: {
				openai: { type: "api_key", key: "sk-synthetic-auth-json-secret" },
			},
		});
		try {
			const res = await session.request({
				type: "prompt",
				message: "/aperture-decision --personal --send Review the existing diff against its spec",
			});
			assert.equal(res.response.success, true);
			assert.equal(res.response.data?.disposition, "handled");
			assert.equal(requests.length, 1);
			assert.equal(requests[0].headers.authorization, "Bearer not-required");
			assert.equal(requests[0].headers["x-direct-openai-leak"], undefined);
			assert.equal(res.notifications[0].notifyType, "info");
			assert.match(res.notifications[0].message ?? "", /openai\/gpt-6-luna\): reviewer/);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		// Known work profile env and selection.json work/malformed markers fail closed before any HTTP call.
		for (const sessionOpts of [
			{ baseUrl, proxyUrl, extraEnv: { PI_PROFILE: "work" } },
			{ baseUrl, proxyUrl, selectionMarkerRaw: JSON.stringify({ schemaVersion: 1, selectedProfile: "work", profiles: {} }) },
			{ baseUrl, proxyUrl, selectionMarkerRaw: "{malformed" },
		]) {
			const workSession = await startRpcSession(sessionOpts);
			try {
				const refused = await workSession.request({
					type: "prompt",
					message: "/aperture-decision --personal --send Review the existing diff",
				});
				assert.equal(refused.response.data?.disposition, "handled");
				assert.equal(requests.length, 1);
				assert.equal(refused.notifications[0].notifyType, "error");
				assert.match(refused.notifications[0].message ?? "", /personal-only/);
			} finally {
				const closed = await workSession.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
			}
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("production aperture.ts loads directly in Pi 1.10 with zero startup traffic and refuses calls without explicit consent", async () => {
	const proxySpyHits: string[] = [];
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		const session = await startRpcSession({ directExtension: true, proxyUrl });
		try {
			const cmds = await session.request({ type: "get_commands" });
			assert.equal(cmds.response.success, true);
			const names = ((cmds.response.data?.commands as Array<{ name: string }>) ?? []).map((c) => c.name);
			assert.deepEqual(names, ["aperture-decision"]);

			const refused = await session.request({
				type: "prompt",
				message: "/aperture-decision --personal Locate tests without --send",
			});
			assert.equal(refused.response.data?.disposition, "handled");
			assert.equal(refused.notifications[0].notifyType, "error");
			assert.match(refused.notifications[0].message ?? "", /missing --send/);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}
		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter honors explicit AbortController deadline against a stalled loopback stub with zero retries and fixed sanitized error", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	const openSockets = new Set<Socket>();
	let resolveStubAborted!: () => void;
	const stubAborted = new Promise<void>((resolveAbort) => { resolveStubAborted = resolveAbort; });

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		res.on("close", () => {
			if (!res.writableEnded) resolveStubAborted();
		});
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			// Intentionally never respond so only the explicit AbortController deadline can end the request.
		});
	});
	stubServer.on("connection", (socket: Socket) => {
		openSockets.add(socket);
		socket.on("close", () => openSockets.delete(socket));
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		const session = await startRpcSession({ baseUrl, timeoutMs: 150, proxyUrl });
		try {
			const res = await session.request({
				type: "prompt",
				message: "/aperture-decision --personal --send Stalled stub deadline verification",
			});
			assert.equal(res.response.success, true);
			assert.equal(res.response.data?.disposition, "handled");
			assert.equal(requests.length, 1);
			assert.equal(requests[0].method, "POST");
			assert.equal(requests[0].url, "/v1/decisions");
			assert.equal(requests[0].headers.authorization, "Bearer not-required");
			assert.equal(res.notifications.length, 1);
			assert.equal(res.notifications[0].notifyType, "error");
			assert.equal(
				res.notifications[0].message,
				"Aperture decision timed out and aborted (fail closed; no retry or fallback).",
			);

			// Confirm the native HTTP client actually closed/aborted the stalled loopback connection.
			let abortCheckTimer: ReturnType<typeof setTimeout> | undefined;
			try {
				await Promise.race([
					stubAborted,
					new Promise<never>((_, reject) => {
						abortCheckTimer = setTimeout(() => reject(new Error("stalled loopback stub did not observe client abort")), 2000);
					}),
				]);
			} finally {
				if (abortCheckTimer !== undefined) clearTimeout(abortCheckTimer);
			}

			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		for (const socket of openSockets) socket.destroy();
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter enforces per-call redirect: error on 307 and 308 with zero redirect-target requests and zero retries", async () => {
	const stubRequests: CapturedRequest[] = [];
	const targetRequests: Array<{ method: string; url: string; headers: Record<string, string | string[] | undefined>; body: string }> = [];
	const proxySpyHits: string[] = [];
	let nextRedirectStatus = 307;

	const redirectTargetServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			targetRequests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: Buffer.concat(chunks).toString("utf8"),
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(JSON.stringify(decisionResponse("scout", 0.99, 0.99)));
		});
	});
	await new Promise<void>((r) => redirectTargetServer.listen(0, "127.0.0.1", r));
	const targetPort = (redirectTargetServer.address() as { port: number }).port;
	const redirectLocation = `http://127.0.0.1:${targetPort}/v1/decisions`;

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			stubRequests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(nextRedirectStatus, {
				location: redirectLocation,
				"content-type": "application/json",
			});
			res.end(JSON.stringify({ error: { message: "SYNTHETIC_REDIRECT_BODY_DO_NOT_ECHO" } }));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		const session = await startRpcSession({ baseUrl, proxyUrl });
		try {
			for (const [index, status] of ([307, 308] as const).entries()) {
				nextRedirectStatus = status;
				const summary = `Redirect ${status} must fail closed without resending summary`;
				const res = await session.request({
					type: "prompt",
					message: `/aperture-decision --personal --send ${summary}`,
				});
				assert.equal(res.response.success, true);
				assert.equal(res.response.data?.disposition, "handled");
				assert.equal(stubRequests.length, index + 1, `expected exactly one POST on HTTP ${status} with zero retries`);
				assert.equal(stubRequests[index].method, "POST");
				assert.equal(stubRequests[index].url, "/v1/decisions");
				assert.equal(stubRequests[index].headers.authorization, "Bearer not-required");
				assert.deepEqual(JSON.parse(stubRequests[index].body.input as string), { summary });
				assert.equal(targetRequests.length, 0, `redirect target must receive zero requests on HTTP ${status}`);
				assert.equal(res.notifications.length, 1);
				assert.equal(res.notifications[0].notifyType, "error");
				assert.equal(
					res.notifications[0].message,
					"Aperture decision request failed (fail closed; no retry or fallback).",
				);
				assert.doesNotMatch(res.notifications[0].message ?? "", /SYNTHETIC_REDIRECT_BODY_DO_NOT_ECHO/);
				assert.doesNotMatch(res.notifications[0].message ?? "", new RegExp(String(targetPort)));
			}

			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => redirectTargetServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter refuses known work ctx.cwd when PI_CODING_AGENT_DIR and session storage are in non-work directories", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(JSON.stringify(decisionResponse("scout", 0.95, 0.95)));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		for (const workSubdir of [
			join("work", "repo"),
			join("workspaces", "repo"),
			join("pi-work", "repo"),
			join(".pi-work", "repo"),
		]) {
			const session = await startRpcSession({
				baseUrl,
				proxyUrl,
				cwdSubdir: workSubdir,
				sessionDirSubdir: "separate-sessions",
			});
			try {
				const refused = await session.request({
					type: "prompt",
					message: "/aperture-decision --personal --send Locate tests in work repo",
				});
				assert.equal(refused.response.success, true, workSubdir);
				assert.equal(refused.response.data?.disposition, "handled", workSubdir);
				assert.equal(requests.length, 0, `${workSubdir}: work ctx.cwd must refuse with zero classifier requests`);
				assert.equal(refused.notifications.length, 1, workSubdir);
				assert.equal(refused.notifications[0].notifyType, "error", workSubdir);
				assert.match(refused.notifications[0].message ?? "", /personal-only/, workSubdir);
				assert.equal((refused.notifications[0].message ?? "").includes(workSubdir), false, workSubdir);

				const chatEvents = session.records.filter((r) =>
					r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
				);
				assert.deepEqual(chatEvents, [], workSubdir);
			} finally {
				const closed = await session.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero for ${workSubdir}: ${closed.stderr}`);
			}
		}

		// Controls: non-work cwd controls ("worker-repo" and "dotfiles-worktree") with separate non-work session storage succeed.
		for (const [index, controlSubdir] of (["worker-repo", "dotfiles-worktree"] as const).entries()) {
			const controlSession = await startRpcSession({
				baseUrl,
				proxyUrl,
				cwdSubdir: controlSubdir,
				sessionDirSubdir: "separate-sessions",
			});
			try {
				const allowed = await controlSession.request({
					type: "prompt",
					message: `/aperture-decision --personal --send Locate tests in ${controlSubdir}`,
				});
				assert.equal(allowed.response.success, true, controlSubdir);
				assert.equal(allowed.response.data?.disposition, "handled", controlSubdir);
				assert.equal(requests.length, index + 1, controlSubdir);
				assert.equal(allowed.notifications.length, 1, controlSubdir);
				assert.equal(allowed.notifications[0].notifyType, "info", controlSubdir);
				assert.match(allowed.notifications[0].message ?? "", /openai\/gpt-6-luna\): scout/, controlSubdir);
			} finally {
				const closed = await controlSession.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero for ${controlSubdir}: ${closed.stderr}`);
			}
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter refuses WORK_CONTEXT=1, IS_WORK=yes, and CODESPACES=true with zero requests while false/unset controls succeed", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(JSON.stringify(decisionResponse("scout", 0.95, 0.95)));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		for (const extraEnv of [
			{ WORK_CONTEXT: "1" },
			{ IS_WORK: "yes" },
			{ CODESPACES: "true" },
		]) {
			const session = await startRpcSession({ baseUrl, proxyUrl, extraEnv });
			try {
				const refused = await session.request({
					type: "prompt",
					message: "/aperture-decision --personal --send SECRET_WORK_ENV_SUMMARY",
				});
				assert.equal(refused.response.success, true);
				assert.equal(refused.response.data?.disposition, "handled");
				assert.equal(requests.length, 0, `expected zero HTTP requests for ${JSON.stringify(extraEnv)}`);
				assert.equal(refused.notifications.length, 1);
				assert.equal(refused.notifications[0].notifyType, "error");
				assert.match(refused.notifications[0].message ?? "", /personal-only/);
				assert.doesNotMatch(refused.notifications[0].message ?? "", /SECRET_WORK_ENV_SUMMARY/);

				const chatEvents = session.records.filter((r) =>
					r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
				);
				assert.deepEqual(chatEvents, []);
			} finally {
				const closed = await session.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
			}
		}

		// Control: explicit false/non-truthy values allow the personal decision call.
		const controlSession = await startRpcSession({
			baseUrl,
			proxyUrl,
			extraEnv: { WORK_CONTEXT: "0", IS_WORK: "no", CODESPACES: "false" },
		});
		try {
			const allowed = await controlSession.request({
				type: "prompt",
				message: "/aperture-decision --personal --send Locate personal tests with false work flags",
			});
			assert.equal(allowed.response.success, true);
			assert.equal(allowed.response.data?.disposition, "handled");
			assert.equal(requests.length, 1);
			assert.equal(allowed.notifications.length, 1);
			assert.equal(allowed.notifications[0].notifyType, "info");
			assert.match(allowed.notifications[0].message ?? "", /openai\/gpt-6-luna\): scout/);
		} finally {
			const closed = await controlSession.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter fails closed on mismatched, aliased, missing, or invalid JSON response model with single POST, zero retries/fallback, and sanitized errors", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	let nextRawBody = "";

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(nextRawBody);
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	const cases: Array<{ label: string; rawBody: string; expectedMessage: string; leaked?: string }> = [
		{
			label: "wrong-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, "SECRET_LOOPBACK_WRONG_MODEL")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
			leaked: "SECRET_LOOPBACK_WRONG_MODEL",
		},
		{
			label: "suffixed-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, "gpt-6-luna-2026-01-01")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
			leaked: "gpt-6-luna-2026-01-01",
		},
		{
			label: "aliased-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, "openai/gpt-6-luna")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
			leaked: "openai/gpt-6-luna",
		},
		{
			label: "case-variant",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, "GPT-6-LUNA")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
			leaked: "GPT-6-LUNA",
		},
		{
			label: "whitespace-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, " gpt-6-luna ")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
		},
		{
			label: "empty-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, "")),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
		},
		{
			label: "missing-model",
			rawBody: JSON.stringify((() => { const body: Record<string, unknown> = decisionResponse("scout", 0.95, 0.95); delete body.model; return body; })()),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
		},
		{
			label: "null-model",
			rawBody: JSON.stringify(decisionResponse("scout", 0.95, 0.95, null)),
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
		},
		{
			label: "proto-model",
			rawBody: '{"__proto__":{"model":"gpt-6-luna"},"answers":[]}',
			expectedMessage: "Aperture decision failed closed: unexpected model identity returned (no fallback).",
		},
		{
			label: "invalid-json",
			rawBody: "{not-valid-json_SECRET_LOOPBACK_BODY",
			expectedMessage: "Aperture decision failed closed: malformed classifier result (no fallback).",
			leaked: "SECRET_LOOPBACK_BODY",
		},
	];

	try {
		const session = await startRpcSession({ baseUrl, proxyUrl });
		try {
			for (const [index, item] of cases.entries()) {
				nextRawBody = item.rawBody;
				const summary = `SECRET_SUMMARY_${item.label}`;
				const res = await session.request({
					type: "prompt",
					message: `/aperture-decision --personal --send ${summary}`,
				});
				assert.equal(res.response.success, true, item.label);
				assert.equal(res.response.data?.disposition, "handled", item.label);
				assert.equal(requests.length, index + 1, `${item.label}: expected strictly one POST with zero retries/fallback`);
				assert.equal(requests[index].method, "POST", item.label);
				assert.equal(requests[index].url, "/v1/decisions", item.label);
				assert.equal(requests[index].headers.authorization, "Bearer not-required", item.label);
				assert.equal(requests[index].body.model, "gpt-6-luna", item.label);
				assert.equal(res.notifications.length, 1, item.label);
				assert.equal(res.notifications[0].notifyType, "error", item.label);
				assert.equal(res.notifications[0].message, item.expectedMessage, item.label);
				assert.equal((res.notifications[0].message ?? "").includes(summary), false, `${item.label}: leaked summary`);
				if (item.leaked) {
					assert.equal((res.notifications[0].message ?? "").includes(item.leaked), false, `${item.label}: leaked raw response`);
				}
			}

			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter aborts post-header stalled 200 response body under AbortController deadline with single POST and fixed timeout error", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	const openSockets = new Set<Socket>();
	let resolveStubAborted!: () => void;
	const stubAborted = new Promise<void>((resolveAbort) => { resolveStubAborted = resolveAbort; });

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		res.on("close", () => {
			if (!res.writableEnded) resolveStubAborted();
		});
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			// Send 200 headers and partial JSON chunk, then stall indefinitely so clone.json() must abort under deadline.
			res.writeHead(200, { "content-type": "application/json" });
			res.write('{"model":"gpt-6-luna",');
		});
	});
	stubServer.on("connection", (socket: Socket) => {
		openSockets.add(socket);
		socket.on("close", () => openSockets.delete(socket));
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		const session = await startRpcSession({ baseUrl, timeoutMs: 150, proxyUrl });
		try {
			const res = await session.request({
				type: "prompt",
				message: "/aperture-decision --personal --send Post-header stalled body deadline verification",
			});
			assert.equal(res.response.success, true);
			assert.equal(res.response.data?.disposition, "handled");
			assert.equal(requests.length, 1);
			assert.equal(requests[0].method, "POST");
			assert.equal(requests[0].url, "/v1/decisions");
			assert.equal(requests[0].headers.authorization, "Bearer not-required");
			assert.equal(res.notifications.length, 1);
			assert.equal(res.notifications[0].notifyType, "error");
			assert.equal(
				res.notifications[0].message,
				"Aperture decision timed out and aborted (fail closed; no retry or fallback).",
			);

			let abortCheckTimer: ReturnType<typeof setTimeout> | undefined;
			try {
				await Promise.race([
					stubAborted,
					new Promise<never>((_, reject) => {
						abortCheckTimer = setTimeout(() => reject(new Error("stalled-body stub did not observe client abort")), 2000);
					}),
				]);
			} finally {
				if (abortCheckTimer !== undefined) clearTimeout(abortCheckTimer);
			}

			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		for (const socket of openSockets) socket.destroy();
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("Pi 1.10 native adapter rejects duplicate answer names, refusal-plus-valid entries, extra answers, and duplicate probability values before decode while valid controls succeed", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	let nextRawBody = "";

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(nextRawBody);
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	const validRoute = {
		name: "route",
		type: "choice",
		choice: "scout",
		confidence: 0.9,
		probabilities: [
			{ value: "scout", probability: 0.94 },
			{ value: "planner", probability: 0.02 },
			{ value: "worker", probability: 0.02 },
			{ value: "reviewer", probability: 0.02 },
		],
	};
	const validRouteWorker = {
		name: "route",
		type: "choice",
		choice: "worker",
		confidence: 0.9,
		probabilities: [
			{ value: "scout", probability: 0.02 },
			{ value: "planner", probability: 0.02 },
			{ value: "worker", probability: 0.94 },
			{ value: "reviewer", probability: 0.02 },
		],
	};
	const validUseful = { name: "delegation_useful", type: "predicate", probability: 0.95 };
	const validUsefulLow = { name: "delegation_useful", type: "predicate", probability: 0.1 };
	const expectedError = "Aperture decision failed closed: malformed classifier result (no fallback).";

	// Every bad case is an otherwise-valid HTTP 200 payload that would pass after last-wins collapse (plus both orderings).
	const badCases: Array<{ label: string; rawBody: string; leaked?: string }> = [
		{
			label: "route-refusal-before-valid",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [{ name: "route", type: "refusal", message: "SECRET_ROUTE_REFUSAL_BEFORE" }, validRoute, validUseful],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
			leaked: "SECRET_ROUTE_REFUSAL_BEFORE",
		},
		{
			label: "route-valid-before-refusal",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRoute, { name: "route", type: "refusal", message: "SECRET_ROUTE_REFUSAL_AFTER" }, validUseful],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
			leaked: "SECRET_ROUTE_REFUSAL_AFTER",
		},
		{
			label: "duplicate-valid-route",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRouteWorker, validRoute, validUseful],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
		},
		{
			label: "useful-refusal-before-valid",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRoute, { name: "delegation_useful", type: "refusal", message: "SECRET_USEFUL_REFUSAL_BEFORE" }, validUseful],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
			leaked: "SECRET_USEFUL_REFUSAL_BEFORE",
		},
		{
			label: "useful-valid-before-refusal",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRoute, validUseful, { name: "delegation_useful", type: "refusal", message: "SECRET_USEFUL_REFUSAL_AFTER" }],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
			leaked: "SECRET_USEFUL_REFUSAL_AFTER",
		},
		{
			label: "duplicate-valid-useful",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRoute, validUsefulLow, validUseful],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
		},
		{
			label: "extra-answer-alongside-valid-two",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [validRoute, validUseful, { name: "SECRET_EXTRA_ANSWER", type: "predicate", probability: 0.5 }],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
			leaked: "SECRET_EXTRA_ANSWER",
		},
		{
			label: "duplicate-prob-adjacent-with-all-roles",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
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
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
		},
		{
			label: "duplicate-prob-non-adjacent-with-all-roles",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [
					{
						name: "route",
						type: "choice",
						choice: "scout",
						confidence: 0.9,
						probabilities: [
							{ value: "scout", probability: 0.1 },
							{ value: "planner", probability: 0.02 },
							{ value: "worker", probability: 0.02 },
							{ value: "reviewer", probability: 0.02 },
							{ value: "scout", probability: 0.94 },
						],
					},
					validUseful,
				],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
		},
		{
			label: "duplicate-non-top-prob-with-all-roles",
			rawBody: JSON.stringify({
				model: "gpt-6-luna",
				answers: [
					{
						name: "route",
						type: "choice",
						choice: "scout",
						confidence: 0.9,
						probabilities: [
							{ value: "planner", probability: 0.8 },
							{ value: "scout", probability: 0.94 },
							{ value: "planner", probability: 0.02 },
							{ value: "worker", probability: 0.02 },
							{ value: "reviewer", probability: 0.02 },
						],
					},
					validUseful,
				],
				usage: { input_tokens: 24, output_tokens: 0 },
			}),
		},
	];

	try {
		const session = await startRpcSession({ baseUrl, proxyUrl });
		try {
			for (const [index, item] of badCases.entries()) {
				nextRawBody = item.rawBody;
				const summary = `SECRET_DUP_SUMMARY_${item.label}`;
				const res = await session.request({
					type: "prompt",
					message: `/aperture-decision --personal --send ${summary}`,
				});
				assert.equal(res.response.success, true, item.label);
				assert.equal(res.response.data?.disposition, "handled", item.label);
				assert.equal(requests.length, index + 1, `${item.label}: expected strictly one POST with zero retries`);
				assert.equal(requests[index].method, "POST", item.label);
				assert.equal(requests[index].url, "/v1/decisions", item.label);
				assert.equal(requests[index].headers.authorization, "Bearer not-required", item.label);
				assert.equal(requests[index].body.model, "gpt-6-luna", item.label);
				assert.equal(res.notifications.length, 1, item.label);
				assert.equal(res.notifications[0].notifyType, "error", item.label);
				assert.equal(res.notifications[0].message, expectedError, item.label);
				assert.equal((res.notifications[0].message ?? "").includes(summary), false, `${item.label}: leaked summary`);
				if (item.leaked) {
					assert.equal((res.notifications[0].message ?? "").includes(item.leaked), false, `${item.label}: leaked raw response`);
				}
			}

			// Valid controls in both answer orderings still succeed after the rejection cases.
			const controlCases: Array<{ label: string; rawBody: string; expectedRole: string }> = [
				{
					label: "valid-canonical-order",
					rawBody: JSON.stringify({ model: "gpt-6-luna", answers: [validRoute, validUseful], usage: { input_tokens: 24, output_tokens: 0 } }),
					expectedRole: "scout",
				},
				{
					label: "valid-reversed-order",
					rawBody: JSON.stringify({ model: "gpt-6-luna", answers: [validUseful, validRouteWorker], usage: { input_tokens: 24, output_tokens: 0 } }),
					expectedRole: "worker",
				},
			];
			for (const [offset, control] of controlCases.entries()) {
				nextRawBody = control.rawBody;
				const res = await session.request({
					type: "prompt",
					message: `/aperture-decision --personal --send Valid control ${control.label}`,
				});
				assert.equal(res.response.success, true, control.label);
				assert.equal(res.response.data?.disposition, "handled", control.label);
				assert.equal(requests.length, badCases.length + offset + 1, control.label);
				assert.equal(res.notifications.length, 1, control.label);
				assert.equal(res.notifications[0].notifyType, "info", control.label);
				assert.match(res.notifications[0].message ?? "", new RegExp(`openai/gpt-6-luna\\): ${control.expectedRole}`), control.label);
			}

			const chatEvents = session.records.filter((r) =>
				r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
			);
			assert.deepEqual(chatEvents, []);
		} finally {
			const closed = await session.close();
			assert.equal(closed.exitCode, 0, `pi exited non-zero: ${closed.stderr}`);
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});

test("loopback child closer resolves deterministically after early child exit, pre-exited attachment, paused streams, and owned-child SIGKILL fallback", async () => {
	// 1. Child exits early BEFORE close() is called: cached close promise resolves immediately with no hang.
	{
		const child = spawn(process.execPath, ["-e", "process.exit(42)"], { stdio: ["pipe", "pipe", "pipe"] });
		const closer = createChildCloser(child);
		child.stdout.resume();
		child.stderr.resume();
		const earlyCode = await closer.closedPromise;
		assert.equal(earlyCode, 42);
		assert.equal(closer.isClosed(), true);
		assert.equal(await closer.close(), 42);
		assert.equal(await closer.close(), 42);
	}

	// 2. Child already emitted close BEFORE createChildCloser is attached: close() still resolves without hanging.
	{
		const child = spawn(process.execPath, ["-e", "process.exit(7)"], { stdio: ["pipe", "pipe", "pipe"] });
		const alreadyClosed = new Promise<number | null>((resolveClose) => {
			child.once("close", (code) => resolveClose(code));
		});
		child.stdout.resume();
		child.stderr.resume();
		assert.equal(await alreadyClosed, 7);
		const closer = createChildCloser(child);
		assert.equal(closer.isClosed(), true);
		assert.equal(await closer.close(), 7);
	}

	// 3. Child exited with unread/paused stdout before close(): close() drains and resolves without hanging.
	{
		const child = spawn(process.execPath, ["-e", "console.log('buffered'); process.exit(9)"], { stdio: ["pipe", "pipe", "pipe"] });
		const closer = createChildCloser(child);
		await new Promise<void>((resolveExit) => child.once("exit", () => resolveExit()));
		assert.equal(await closer.close(), 9);
	}

	// 4. Owned child ignoring stdin.end() is killed by SIGKILL fallback (owned child only, never process-global).
	{
		const child = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: ["pipe", "pipe", "pipe"] });
		const closer = createChildCloser(child, 50);
		child.stdout.resume();
		child.stderr.resume();
		const exitCode = await closer.close();
		assert.equal(exitCode, null);
		assert.equal(child.signalCode, "SIGKILL");
		assert.equal(closer.isClosed(), true);
	}
});

test("Pi 1.10 native adapter refuses symlinked .pi/.pi/profiles/selection.json and non-directory or unreadable metadata states with zero requests while symlinked HOME ancestor with real subdirectories succeeds", async () => {
	const requests: CapturedRequest[] = [];
	const proxySpyHits: string[] = [];
	const fixtureRoot = mkdtempSync(join(tmpdir(), "pi-aperture-parent-fixtures-"));
	const restoreModes: Array<{ path: string; mode: number }> = [];
	const validPersonal = JSON.stringify({ schemaVersion: 1, selectedProfile: "personal", profiles: {} });

	const stubServer = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			requests.push({
				method: req.method ?? "",
				url: req.url ?? "",
				headers: req.headers,
				body: JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>,
			});
			res.writeHead(200, { "content-type": "application/json" });
			res.end(JSON.stringify(decisionResponse("scout", 0.95, 0.95)));
		});
	});
	const proxySpyServer = createServer((req, res) => {
		proxySpyHits.push(`${req.method} ${req.url}`);
		res.writeHead(502).end("unexpected HTTP(S)_PROXY spy traffic");
	});
	proxySpyServer.on("connect", (req, socket) => {
		proxySpyHits.push(`CONNECT ${req.url}`);
		socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
	});

	await new Promise<void>((r) => stubServer.listen(0, "127.0.0.1", r));
	await new Promise<void>((r) => proxySpyServer.listen(0, "127.0.0.1", r));

	const stubPort = (stubServer.address() as { port: number }).port;
	const spyPort = (proxySpyServer.address() as { port: number }).port;
	const baseUrl = `http://127.0.0.1:${stubPort}/v1`;
	const proxyUrl = `http://127.0.0.1:${spyPort}`;

	try {
		// External targets containing an otherwise-valid personal marker.
		const extPi = join(fixtureRoot, "ext-pi");
		mkdirSync(join(extPi, "profiles"), { recursive: true });
		writeFileSync(join(extPi, "profiles", "selection.json"), validPersonal);

		const extProfiles = join(fixtureRoot, "ext-profiles");
		mkdirSync(extProfiles, { recursive: true });
		writeFileSync(join(extProfiles, "selection.json"), validPersonal);

		const extMarker = join(fixtureRoot, "ext-selection.json");
		writeFileSync(extMarker, validPersonal);

		const refusedHomes: Array<{ label: string; home: string }> = [];

		// 1. .pi symlink pointing to external dir with valid personal marker.
		const piLinkHome = join(fixtureRoot, "pi-link-home");
		mkdirSync(piLinkHome, { recursive: true });
		symlinkSync(extPi, join(piLinkHome, ".pi"));
		refusedHomes.push({ label: "symlink-.pi", home: piLinkHome });

		// 2. .pi/profiles symlink pointing to external dir with valid personal marker.
		const profilesLinkHome = join(fixtureRoot, "profiles-link-home");
		mkdirSync(join(profilesLinkHome, ".pi"), { recursive: true });
		symlinkSync(extProfiles, join(profilesLinkHome, ".pi", "profiles"));
		refusedHomes.push({ label: "symlink-.pi-profiles", home: profilesLinkHome });

		// 3. Non-directory .pi (regular file) and non-directory .pi/profiles (regular file).
		const filePiHome = join(fixtureRoot, "file-pi-home");
		mkdirSync(filePiHome, { recursive: true });
		writeFileSync(join(filePiHome, ".pi"), "not-a-directory");
		refusedHomes.push({ label: "file-.pi", home: filePiHome });

		const fileProfilesHome = join(fixtureRoot, "file-profiles-home");
		mkdirSync(join(fileProfilesHome, ".pi"), { recursive: true });
		writeFileSync(join(fileProfilesHome, ".pi", "profiles"), "not-a-directory");
		refusedHomes.push({ label: "file-.pi-profiles", home: fileProfilesHome });

		// 4. Unchanged final-file symlink, directory selection.json, and unknown selectedProfile value.
		const fileLinkHome = join(fixtureRoot, "file-link-home");
		mkdirSync(join(fileLinkHome, ".pi", "profiles"), { recursive: true });
		symlinkSync(extMarker, join(fileLinkHome, ".pi", "profiles", "selection.json"));
		refusedHomes.push({ label: "symlink-selection.json", home: fileLinkHome });

		const dirMarkerHome = join(fixtureRoot, "dir-marker-home");
		mkdirSync(join(dirMarkerHome, ".pi", "profiles", "selection.json"), { recursive: true });
		refusedHomes.push({ label: "dir-selection.json", home: dirMarkerHome });

		const unknownValHome = join(fixtureRoot, "unknown-val-home");
		mkdirSync(join(unknownValHome, ".pi", "profiles"), { recursive: true });
		writeFileSync(join(unknownValHome, ".pi", "profiles", "selection.json"), JSON.stringify({ schemaVersion: 1, selectedProfile: "staging" }));
		refusedHomes.push({ label: "unknown-selectedProfile", home: unknownValHome });

		// 5. Symlinked HOME ancestor containing a symlinked .pi/profiles still refuses.
		const realAncestor = join(fixtureRoot, "real-ancestor");
		const ancestorLink = join(fixtureRoot, "ancestor-link");
		mkdirSync(realAncestor, { recursive: true });
		symlinkSync(realAncestor, ancestorLink);

		const badAncestorHome = join(realAncestor, "bad-home");
		mkdirSync(join(badAncestorHome, ".pi"), { recursive: true });
		symlinkSync(extProfiles, join(badAncestorHome, ".pi", "profiles"));
		refusedHomes.push({ label: "symlinked-HOME-ancestor-bad-profiles", home: join(ancestorLink, "bad-home") });

		// 6. Unreadable .pi/profiles directory (non-root hosts/CI).
		if (typeof process.getuid === "function" && process.getuid() !== 0) {
			const unreadableHome = join(fixtureRoot, "unreadable-profiles-home");
			const unreadableProfiles = join(unreadableHome, ".pi", "profiles");
			mkdirSync(unreadableProfiles, { recursive: true });
			writeFileSync(join(unreadableProfiles, "selection.json"), validPersonal);
			chmodSync(unreadableProfiles, 0o000);
			restoreModes.push({ path: unreadableProfiles, mode: 0o700 });
			refusedHomes.push({ label: "unreadable-.pi-profiles", home: unreadableHome });
		}

		for (const item of refusedHomes) {
			const session = await startRpcSession({ baseUrl, proxyUrl, extraEnv: { HOME: item.home } });
			try {
				const refused = await session.request({
					type: "prompt",
					message: "/aperture-decision --personal --send SECRET_PARENT_RPC_SUMMARY",
				});
				assert.equal(refused.response.success, true, item.label);
				assert.equal(refused.response.data?.disposition, "handled", item.label);
				assert.equal(requests.length, 0, `${item.label}: must refuse with zero HTTP requests`);
				assert.equal(refused.notifications.length, 1, item.label);
				assert.equal(refused.notifications[0].notifyType, "error", item.label);
				assert.match(refused.notifications[0].message ?? "", /personal-only/, item.label);
				assert.doesNotMatch(refused.notifications[0].message ?? "", /SECRET_PARENT_RPC_SUMMARY/, item.label);

				const chatEvents = session.records.filter((r) =>
					r.type === "agent_start" || r.type === "turn_start" || r.type === "message_start",
				);
				assert.deepEqual(chatEvents, [], item.label);
			} finally {
				const closed = await session.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero for ${item.label}: ${closed.stderr}`);
			}
		}

		// Controls that MUST succeed over real Pi RPC + real loopback stub:
		// A. Symlinked HOME ancestor with REAL owned .pi/.pi/profiles and valid personal marker (OS /var style).
		const validAncestorHome = join(realAncestor, "valid-home");
		mkdirSync(join(validAncestorHome, ".pi", "profiles"), { recursive: true });
		writeFileSync(join(validAncestorHome, ".pi", "profiles", "selection.json"), validPersonal);

		// B. Symlinked HOME ancestor with absent metadata (must not create .pi).
		const absentAncestorHome = join(realAncestor, "absent-home");
		mkdirSync(absentAncestorHome, { recursive: true });

		// C. Real valid metadata control and real absent-metadata control.
		const realValidHome = join(fixtureRoot, "real-valid-home");
		mkdirSync(join(realValidHome, ".pi", "profiles"), { recursive: true });
		writeFileSync(join(realValidHome, ".pi", "profiles", "selection.json"), validPersonal);

		const realAbsentHome = join(fixtureRoot, "real-absent-home");
		mkdirSync(realAbsentHome, { recursive: true });

		const allowedHomes: Array<{ label: string; home: string; expectNoPiDir?: string }> = [
			{ label: "symlinked-HOME-ancestor-valid", home: join(ancestorLink, "valid-home") },
			{ label: "symlinked-HOME-ancestor-absent", home: join(ancestorLink, "absent-home"), expectNoPiDir: join(absentAncestorHome, ".pi") },
			{ label: "real-valid-metadata", home: realValidHome },
			{ label: "real-absent-metadata", home: realAbsentHome, expectNoPiDir: join(realAbsentHome, ".pi") },
		];

		for (const [index, item] of allowedHomes.entries()) {
			const session = await startRpcSession({ baseUrl, proxyUrl, extraEnv: { HOME: item.home } });
			try {
				const allowed = await session.request({
					type: "prompt",
					message: `/aperture-decision --personal --send Locate tests for ${item.label}`,
				});
				assert.equal(allowed.response.success, true, item.label);
				assert.equal(allowed.response.data?.disposition, "handled", item.label);
				assert.equal(requests.length, index + 1, item.label);
				assert.equal(allowed.notifications.length, 1, item.label);
				assert.equal(allowed.notifications[0].notifyType, "info", item.label);
				assert.match(allowed.notifications[0].message ?? "", /openai\/gpt-6-luna\): scout/, item.label);
				if (item.expectNoPiDir) {
					assert.equal(existsSync(item.expectNoPiDir), false, `${item.label}: must not create .pi`);
				}
			} finally {
				const closed = await session.close();
				assert.equal(closed.exitCode, 0, `pi exited non-zero for ${item.label}: ${closed.stderr}`);
			}
		}

		assert.deepEqual(proxySpyHits, [], `unexpected HTTP(S)_PROXY spy traffic: ${proxySpyHits.join(", ")}`);
	} finally {
		for (const item of restoreModes) {
			try { chmodSync(item.path, item.mode); } catch { /* ignore cleanup error */ }
		}
		rmSync(fixtureRoot, { recursive: true, force: true });
		await new Promise<void>((r) => stubServer.close(() => r()));
		await new Promise<void>((r) => proxySpyServer.close(() => r()));
	}
});
