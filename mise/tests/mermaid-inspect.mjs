import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { execFileSync } from "node:child_process";
import { verifyRuntimeBinding } from "./mermaid-runtime.mjs";

const installRoot = fs.realpathSync(process.argv[2]);
const rootRequire = createRequire(path.join(installRoot, "package.json"));
const cliEntry = rootRequire.resolve("@mermaid-js/mermaid-cli");
const cliRequire = createRequire(cliEntry);

function metadata(entry, expectedName) {
  let directory = path.dirname(fs.realpathSync(entry));
  while (directory !== path.dirname(directory)) {
    const file = path.join(directory, "package.json");
    if (fs.existsSync(file)) {
      const pkg = JSON.parse(fs.readFileSync(file, "utf8"));
      if (pkg.name === expectedName) return pkg;
    }
    directory = path.dirname(directory);
  }
  throw new Error(`Cannot find metadata for ${expectedName}`);
}

const cli = metadata(cliEntry, "@mermaid-js/mermaid-cli");
const expectedTools = JSON.parse(fs.readFileSync("expected-tools.json", "utf8"));
const expected = expectedTools["npm:@mermaid-js/mermaid-cli"];
assert.equal(expectedTools.node, "latest");
assert.equal(expected.node, "24");
assert.equal(cli.version, expected.version);
const globalNodeRoot = fs.realpathSync(process.argv[4]);
assert.ok(globalNodeRoot.startsWith(`${fs.realpathSync(process.env.MISE_DATA_DIR)}${path.sep}`));
assert.ok(fs.realpathSync(process.execPath).startsWith(`${globalNodeRoot}${path.sep}`),
  "Inspector must run on the globally selected latest Node, not Mermaid's private runtime");
const mmdc = fs.realpathSync(process.argv[3]);
assert.ok(mmdc.startsWith(`${installRoot}${path.sep}`), "mmdc must come from mise");
console.log(JSON.stringify({
  globalNode: process.versions.node,
  ...verifyRuntimeBinding({
    installRoot, mmdc, dataDir: process.env.MISE_DATA_DIR,
    nodeRequest: expected.node, cliVersion: cli.version,
  }),
}));
const puppeteerEntry = cliRequire.resolve("puppeteer");
const puppeteerRequire = createRequire(puppeteerEntry);
const coreEntry = puppeteerRequire.resolve("puppeteer-core");
const coreRequire = createRequire(coreEntry);
const packages = [
  cli,
  metadata(cliRequire.resolve("mermaid"), "mermaid"),
  metadata(puppeteerEntry, "puppeteer"),
  metadata(coreEntry, "puppeteer-core"),
  metadata(coreRequire.resolve("chromium-bidi"), "chromium-bidi"),
];
assert.ok(
  [23, 24].includes(Number(packages[2].version.split(".")[0])),
  "Puppeteer must remain within the reviewed peer range below 25",
);
assert.ok(
  Number(packages[4].version.split(".")[0]) < 157,
  "chromium-bidi must not drift into the reported 157.x downgrade",
);
// Only public package metadata, never the environment or full lockfile.
for (const { name, version, engines, peerDependencies } of packages) {
  console.log(JSON.stringify({ name, version, engines, peerDependencies }));
}
const puppeteer = (await import(pathToFileURL(puppeteerEntry))).default;
const { getInstalledBrowsers } = await import(
  pathToFileURL(puppeteerRequire.resolve("@puppeteer/browsers"))
);
for (const [name, directory] of [
  ["configured", process.env.PUPPETEER_CACHE_DIR],
  ["home-default", path.join(process.env.HOME, ".cache", "puppeteer")],
]) {
  const installed = await getInstalledBrowsers({ cacheDir: directory });
  console.log(JSON.stringify({
    browserCache: name,
    directory,
    cacheExists: fs.existsSync(directory),
    installed: installed.map(({ browser, buildId, platform, executablePath }) => ({
      browser, buildId, platform, executablePath,
      executableExists: fs.existsSync(executablePath),
    })),
  }));
}
// Exercise the real CLI before asserting the inspector's predicted location.
// This distinguishes a launch failure from a resolver/inspection mismatch.
execFileSync(mmdc, ["-i", "diagram.mmd", "-o", "preflight.svg"], { stdio: "inherit" });
const browser = fs.realpathSync(puppeteer.executablePath({ headless: "shell" }));
const cache = fs.realpathSync(process.env.PUPPETEER_CACHE_DIR);
assert.ok(browser.startsWith(`${cache}${path.sep}`), "Browser must be freshly downloaded");
fs.accessSync(browser, fs.constants.X_OK);
fs.writeFileSync("browser-path.txt", `${browser}\n`);
console.log("PASS: pinned CLI and Puppeteer's fresh headless-shell download");
