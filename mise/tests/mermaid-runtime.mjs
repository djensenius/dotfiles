import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

export function verifyRuntimeBinding({ installRoot, mmdc, dataDir, nodeRequest, cliVersion }) {
  // mise records the selected dependency-install runtime after aube completes.
  const binding = JSON.parse(fs.readFileSync(path.join(installRoot, ".mise-node.json"), "utf8"));
  assert.equal(binding.request, nodeRequest);
  assert.ok(binding.version.startsWith(`${nodeRequest}.`));
  const boundNode = fs.realpathSync(binding.node);
  assert.ok(boundNode.startsWith(`${fs.realpathSync(dataDir)}${path.sep}`));
  assert.equal(execFileSync(boundNode, ["--version"], { encoding: "utf8" }).trim(),
    `v${binding.version}`);
  // Observe the actual CLI process, without changing PATH or provisioning a browser.
  const marker = "MERMAID_NODE_INTERPRETER:";
  const observer = `console.log(${JSON.stringify(marker)} + JSON.stringify({
    execPath: process.execPath, version: process.versions.node
  }))`;
  const lines = execFileSync(mmdc, ["--version"], {
    encoding: "utf8",
    env: {
      ...process.env,
      NODE_OPTIONS: `--import=data:text/javascript,${encodeURIComponent(observer)}`,
    },
  }).trim().split(/\r?\n/);
  assert.equal(lines.pop(), cliVersion);
  assert.equal(lines.length, 1);
  assert.ok(lines[0].startsWith(marker));
  const interpreter = JSON.parse(lines[0].slice(marker.length));
  assert.equal(fs.realpathSync(interpreter.execPath), boundNode);
  assert.equal(interpreter.version, binding.version);
  return { mermaidInstallerNode: binding.version, mmdcNode: interpreter.version };
}
