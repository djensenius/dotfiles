// Mirrors successful pi-memory long-term `memory_write` appends into the shared
// Hindsight memory, one way, through the repository's hindsight-mirror
// launcher (`hindsight-mirror pi`, tool-call JSON on stdin). Daily logs and the
// scratchpad are not mirrored.
//
// It must never block or crash Pi: the launcher runs in the background with a
// timeout, every error is swallowed and nothing (least of all the memory
// content) is logged. When the launcher reports a failed mirror (exit 75), the
// agent is told on its next turn to retain the fact manually.

import { spawn } from "node:child_process";
import { accessSync, constants, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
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
			const child = spawnImpl(launcher, ["pi"], {
				stdio: ["pipe", "ignore", "ignore"],
				timeout: timeoutMs,
				killSignal: "SIGKILL",
			});
			child.on("error", () => {});
			child.on("close", (code) => {
				if (code === MIRROR_FAILED_EXIT) reportFailure();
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
