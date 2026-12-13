import { spawnSync } from "node:child_process";
import { rmSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(scriptDir, "..");
const outDir = path.join(webDir, ".test-dist");
const tscBin = path.join(webDir, "node_modules", "typescript", "bin", "tsc");

function cleanup() {
  rmSync(outDir, { recursive: true, force: true });
}

try {
  cleanup();

  const compile = spawnSync(
    process.execPath,
    [tscBin, "-p", "tsconfig.test.json"],
    { cwd: webDir, stdio: "inherit" },
  );

  if (compile.status !== 0) {
    process.exitCode = compile.status ?? 1;
  } else {
    const compiledTestsDir = path.join(outDir, "tests");
    const testFiles = readdirSync(compiledTestsDir)
      .filter((name) => name.endsWith(".test.js"))
      .sort()
      .map((name) => path.join(compiledTestsDir, name));

    const testRun = spawnSync(process.execPath, ["--test", ...testFiles], {
      cwd: webDir,
      stdio: "inherit",
    });

    process.exitCode = testRun.status ?? 1;
  }
} finally {
  cleanup();
}
