// Unit test for extensions/hindsight-mirror.ts using a fake Pi and a fake
// launcher script (never the real Hindsight server or HOME).
// Run: node ai-tools/tests/hindsight-mirror-extension.test.ts
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import hindsightMirror, { FAILURE_MESSAGE } from "../extensions/hindsight-mirror.ts";

function assert(condition: unknown, message: string): asserts condition {
	if (!condition) throw new Error(message);
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(check: () => boolean, message: string) {
	for (let i = 0; i < 200; i++) {
		if (check()) return;
		await sleep(10);
	}
	throw new Error(message);
}

type Handler = (event: unknown, ctx: unknown) => unknown;

function createPi() {
	const handlers = new Map<string, Handler>();
	const messages: Array<{ message: unknown; options: unknown }> = [];
	return {
		handlers,
		messages,
		pi: {
			on(name: string, handler: Handler) {
				handlers.set(name, handler);
			},
			sendMessage(message: unknown, options: unknown) {
				messages.push({ message, options });
			},
		},
		emit(name: string, event: unknown) {
			return handlers.get(name)?.(event, {});
		},
	};
}

const tmp = mkdtempSync(join(tmpdir(), "hindsight-mirror-extension-"));
try {
	// The fake launcher records its argument and stdin, then exits with $EXIT.
	const log = join(tmp, "calls");
	const launcher = join(tmp, "hindsight-mirror");
	writeFileSync(
		launcher,
		`#!/bin/sh\nprintf '%s' "\${HINDSIGHT_CONFIG_DIR:-default}" > '${tmp}/dir'\nprintf '%s\\n' "$1" >> '${log}'\ncat >> '${log}'\nprintf '\\n' >> '${log}'\nsleep "$(cat '${tmp}/sleep')"\nexit "$(cat '${tmp}/exit')"\n`,
	);
	chmodSync(launcher, 0o755);
	writeFileSync(join(tmp, "exit"), "0");
	writeFileSync(join(tmp, "sleep"), "0");
	// Never read the real Pi agent directory.
	const settingsPath = join(tmp, "hindsight-mirror.json");

	const harness = createPi();
	hindsightMirror(harness.pi as never, { launcher, settingsPath });
	const call = (id: string, toolName: string, args: unknown, isError = false) => {
		harness.emit("tool_execution_start", { toolCallId: id, toolName, args });
		harness.emit("tool_execution_end", { toolCallId: id, toolName, result: {}, isError });
	};

	// Ignored: daily target, other tools, failed writes, empty content, overwrites.
	call("1", "memory_write", { target: "daily", content: "daily note" });
	call("2", "read", { target: "long_term", content: "not memory" });
	call("3", "memory_write", { target: "long_term", content: "failed write" }, true);
	call("4", "memory_write", { target: "long_term", content: "   " });
	call("4b", "memory_write", { target: "long_term", content: "Whole new MEMORY.md", mode: "overwrite" });
	harness.emit("tool_execution_end", { toolCallId: "5", toolName: "memory_write", result: {}, isError: false });
	await sleep(100);
	assert(!existsSync(log), "irrelevant calls must not run the launcher");

	// Mirrored: successful long-term write.
	call("6", "memory_write", { target: "long_term", content: "The user likes synthetic tests.", mode: "append" });
	await waitFor(() => existsSync(log) && readFileSync(log, "utf8").includes("}"), "launcher was not run");
	const [mode, json] = readFileSync(log, "utf8").split("\n");
	assert(mode === "pi", `unexpected launcher mode ${mode}`);
	const payload = JSON.parse(json);
	assert(payload.toolName === "memory_write", "payload toolName");
	assert(payload.args.target === "long_term" && payload.args.content === "The user likes synthetic tests.", "payload args");
	await sleep(50);
	assert(harness.messages.length === 0, "a successful mirror must not message the agent");
	assert(readFileSync(join(tmp, "dir"), "utf8") === "default", "no record keeps the default config dir");

	// A failed mirror (exit 75) tells the agent on its next turn.
	writeFileSync(join(tmp, "exit"), "75");
	call("7", "memory_write", { target: "long_term", content: "Another fact." });
	await waitFor(() => harness.messages.length === 1, "failure was not reported");
	const [{ message, options }] = harness.messages as Array<{ message: { content: string }; options: { deliverAs: string } }>;
	assert(message.content === FAILURE_MESSAGE, "failure message text");
	assert(!JSON.stringify(message).includes("Another fact."), "failure message must not contain memory content");
	assert(options.deliverAs === "nextTurn", "failure message must not interrupt the turn");

	// Any other non-zero exit is a failure too.
	writeFileSync(join(tmp, "exit"), "1");
	call("7b", "memory_write", { target: "long_term", content: "Exit one." });
	await waitFor(() => harness.messages.length === 2, "non-zero exit was not reported");

	// A launcher killed by the timeout (signal, no exit code) is a failure, once.
	writeFileSync(join(tmp, "exit"), "0");
	writeFileSync(join(tmp, "sleep"), "5");
	const slow = createPi();
	hindsightMirror(slow.pi as never, { launcher, settingsPath, timeoutMs: 200 });
	slow.emit("tool_execution_start", { toolCallId: "t", toolName: "memory_write", args: { target: "long_term", content: "Slow." } });
	slow.emit("tool_execution_end", { toolCallId: "t", toolName: "memory_write", result: {}, isError: false });
	await waitFor(() => slow.messages.length === 1, "timeout was not reported");
	await sleep(100);
	assert(slow.messages.length === 1, "a timeout must be reported once");
	writeFileSync(join(tmp, "sleep"), "0");

	// A recorded non-default config directory is passed to the launcher.
	writeFileSync(settingsPath, JSON.stringify({ hindsightConfigDir: "/synthetic/hindsight config" }));
	const custom = createPi();
	hindsightMirror(custom.pi as never, { launcher, settingsPath });
	rmSync(join(tmp, "dir"), { force: true });
	custom.emit("tool_execution_start", { toolCallId: "c", toolName: "memory_write", args: { target: "long_term", content: "Custom." } });
	custom.emit("tool_execution_end", { toolCallId: "c", toolName: "memory_write", result: {}, isError: false });
	await waitFor(() => existsSync(join(tmp, "dir")), "custom launcher was not run");
	await sleep(50);
	assert(readFileSync(join(tmp, "dir"), "utf8") === "/synthetic/hindsight config", "recorded config dir must be used");
	// A relative or malformed record is ignored.
	writeFileSync(settingsPath, JSON.stringify({ hindsightConfigDir: "relative/dir" }));
	rmSync(join(tmp, "dir"), { force: true });
	custom.emit("tool_execution_start", { toolCallId: "r", toolName: "memory_write", args: { target: "long_term", content: "Relative." } });
	custom.emit("tool_execution_end", { toolCallId: "r", toolName: "memory_write", result: {}, isError: false });
	await waitFor(() => existsSync(join(tmp, "dir")), "relative-record launcher was not run");
	await sleep(50);
	assert(readFileSync(join(tmp, "dir"), "utf8") === "default", "a relative record must be ignored");
	rmSync(settingsPath);

	// A missing launcher or a launcher that cannot start never throws.
	const missing = createPi();
	hindsightMirror(missing.pi as never, { launcher: join(tmp, "does-not-exist"), settingsPath });
	missing.emit("tool_execution_start", { toolCallId: "8", toolName: "memory_write", args: { target: "long_term", content: "x" } });
	missing.emit("tool_execution_end", { toolCallId: "8", toolName: "memory_write", result: {}, isError: false });
	const none = createPi();
	hindsightMirror(none.pi as never, { launcher: null, settingsPath });
	none.emit("tool_execution_start", { toolCallId: "9", toolName: "memory_write", args: { target: "long_term", content: "x" } });
	none.emit("tool_execution_end", { toolCallId: "9", toolName: "memory_write", result: {}, isError: false });
	none.emit("tool_execution_start", null);
	await sleep(100);
	// A launcher that cannot start is a failed mirror (reported once); no
	// resolvable launcher at all stays quiet.
	assert(missing.messages.length === 1, "a launcher that cannot start must be reported once");
	assert(none.messages.length === 0, "no launcher stays quiet");

	console.log("hindsight-mirror extension tests passed");
} finally {
	rmSync(tmp, { recursive: true, force: true });
}
