// Mirrors successful pi-memory long-term `memory_write` appends into the shared
// Hindsight memory, one way, through the repository's hindsight-mirror
// launcher (`hindsight-mirror pi`, tool-call JSON on stdin). Daily logs and the
// scratchpad are not mirrored.
//
// It must never block or crash Pi: the launcher runs in the background with a
// timeout, every error is swallowed and nothing (least of all the memory
// content) is logged. When the launcher fails (a non-zero exit such as 75 for
// a failed mirror, or a signal such as the timeout's SIGKILL), the agent is
// told on its next turn to retain the fact manually.
//
// When the installer ran with a non-default HINDSIGHT_CONFIG_DIR it records
// that directory in <Pi agent dir>/hindsight-mirror.json, and the launcher is
// started with it; otherwise the launcher's default applies.

import { spawn } from "node:child_process";
import { accessSync, constants, readFileSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export const MIRROR_FAILED_EXIT = 75;
export const FAILURE_MESSAGE =
	"Automatic Hindsight mirroring of this memory failed; retain the same fact to Hindsight manually if appropriate.";
const MIRROR_TIMEOUT_MS = 15_000;
const MAX_PENDING_CALLS = 64;

type SpawnLike = typeof spawn;

export interface HindsightMirrorOptions {
	launcher?: string | null;
	settingsPath?: string;
	spawn?: SpawnLike;
	timeoutMs?: number;
}

function isExecutable(path: string): boolean {
	try {
		accessSync(path, constants.X_OK);
		return true;
	} catch {
		return false;
	}
}

// Prefers the launcher next to this extension's real (symlink-resolved)
// location in the checkout, then the installed ~/.local/bin link.
export function resolveLauncher(): string | null {
	const candidates: string[] = [];
	try {
		const extension = realpathSync(fileURLToPath(import.meta.url));
		candidates.push(join(dirname(extension), "..", "bin", "hindsight-mirror"));
	} catch {
		// Fall back to the installed link.
	}
	try {
		candidates.push(join(homedir(), ".local", "bin", "hindsight-mirror"));
	} catch {
		// No home directory; nothing else to try.
	}
	return candidates.find(isExecutable) ?? null;
}

export function defaultSettingsPath(): string {
	const agentDir = process.env.PI_CODING_AGENT_DIR || join(homedir(), ".pi", "agent");
	return join(agentDir, "hindsight-mirror.json");
}

// The persisted Hindsight config directory, or null for the default.
export function persistedConfigDir(path: string): string | null {
	try {
		const value = JSON.parse(readFileSync(path, "utf8"))?.hindsightConfigDir;
		return typeof value === "string" && isAbsolute(value) ? value : null;
	} catch {
		return null;
	}
}

// Only appends (the default mode) add a fact; an overwrite replaces the whole
// of MEMORY.md and is not mirrored as new content.
function isLongTermAppend(args: unknown): args is { target: "long_term"; content: string } {
	if (args === null || typeof args !== "object") return false;
	const { target, content, mode } = args as Record<string, unknown>;
	return target === "long_term" && (mode === undefined || mode === "append") &&
		typeof content === "string" && content.trim() !== "";
}

export default function hindsightMirror(pi: ExtensionAPI, options: HindsightMirrorOptions = {}) {
	const spawnImpl = options.spawn ?? spawn;
	const timeoutMs = options.timeoutMs ?? MIRROR_TIMEOUT_MS;
	let launcher: string | null | undefined = options.launcher;
	// tool_execution_end carries no arguments, so remember long-term writes.
	const pending = new Map<string, { target: "long_term"; content: string }>();

	const reportFailure = () => {
		try {
			pi.sendMessage(
				{ customType: "hindsight-mirror", content: FAILURE_MESSAGE, display: true },
				{ deliverAs: "nextTurn" },
			);
		} catch {
			// Reporting is best effort.
		}
	};

	const mirror = (args: { target: "long_term"; content: string }) => {
		if (launcher === undefined) launcher = resolveLauncher();
		if (!launcher) return;
		try {
			let configDir: string | null = null;
			try {
				configDir = persistedConfigDir(options.settingsPath ?? defaultSettingsPath());
			} catch {
				// No home directory; use the launcher's default.
			}
			const child = spawnImpl(launcher, ["pi"], {
				env: configDir ? { ...process.env, HINDSIGHT_CONFIG_DIR: configDir } : process.env,
				stdio: ["pipe", "ignore", "ignore"],
				timeout: timeoutMs,
				killSignal: "SIGKILL",
			});
			// Any failure counts: a non-zero exit (75 is a failed mirror) or a
			// signal, such as the SIGKILL sent when the timeout expires.
			let failed = false;
			const fail = () => {
				if (failed) return;
				failed = true;
				reportFailure();
			};
			child.on("error", fail);
			child.on("close", (code, signal) => {
				if (code !== 0 || signal !== null) fail();
			});
			child.stdin?.on("error", () => {});
			child.stdin?.end(JSON.stringify({ toolName: "memory_write", args }));
		} catch {
			// Mirroring must never affect Pi.
		}
	};

	pi.on("tool_execution_start", (event) => {
		try {
			if (event.toolName !== "memory_write" || !isLongTermAppend(event.args)) return;
			if (pending.size >= MAX_PENDING_CALLS) pending.clear();
			pending.set(event.toolCallId, { target: "long_term", content: event.args.content });
		} catch {
			// Ignore malformed events.
		}
	});

	pi.on("tool_execution_end", (event) => {
		try {
			const args = pending.get(event.toolCallId);
			pending.delete(event.toolCallId);
			if (!args || event.toolName !== "memory_write" || event.isError) return;
			mirror(args);
		} catch {
			// Ignore malformed events.
		}
	});
}
