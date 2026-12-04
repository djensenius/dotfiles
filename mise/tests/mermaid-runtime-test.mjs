import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { verifyRuntimeBinding } from "./mermaid-runtime.mjs";

test("runtime receipt and actual CLI interpreter must agree", () => {
  const directory = path.resolve(`.mermaid-runtime-test-${process.pid}`);
  fs.mkdirSync(directory);
  try {
    const node = fs.realpathSync(process.execPath);
    const nodeRequest = process.versions.node.split(".")[0];
    const mmdc = path.join(directory, "mmdc");
    fs.writeFileSync(mmdc, `#!${node}\nconsole.log("11.15.0");\n`, { mode: 0o755 });
    const receipt = path.join(directory, ".mise-node.json");
    const binding = { request: nodeRequest, version: process.versions.node, node };
    fs.writeFileSync(receipt, JSON.stringify(binding));
    const options = {
      installRoot: directory, mmdc, dataDir: path.dirname(node),
      nodeRequest, cliVersion: "11.15.0",
    };
    assert.deepEqual(verifyRuntimeBinding(options), {
      mermaidInstallerNode: process.versions.node, mmdcNode: process.versions.node,
    });
    for (const change of [
      { request: "0" }, { version: "0.0.0" }, { node: path.join(directory, "absent") },
    ]) {
      fs.writeFileSync(receipt, JSON.stringify({ ...binding, ...change }));
      assert.throws(() => verifyRuntimeBinding(options));
    }
    // A version-shaped receipt alone must not attest the real CLI interpreter.
    const pretendedNode = path.join(directory, "claimed-node");
    fs.writeFileSync(pretendedNode,
      `#!/bin/sh\nprintf 'v${process.versions.node}\\n'\n`, { mode: 0o755 });
    fs.writeFileSync(receipt, JSON.stringify({ ...binding, node: pretendedNode }));
    assert.throws(() => verifyRuntimeBinding({ ...options, dataDir: directory }));
    fs.writeFileSync(receipt, JSON.stringify(binding));
    fs.writeFileSync(mmdc, "#!/bin/sh\nprintf '11.15.0\\n'\n", { mode: 0o755 });
    assert.throws(() => verifyRuntimeBinding(options));
  } finally {
    fs.rmSync(directory, { recursive: true });
  }
});
