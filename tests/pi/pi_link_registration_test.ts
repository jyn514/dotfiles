import { expect, test } from "bun:test";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const fixture = fileURLToPath(new URL("./fixtures/pi-link/registration.mjs", import.meta.url));

test("native Link answers wait for registration and reuse the welcomed connection", () => {
  // The fixture substitutes the WebSocket in a separate process, so Bun's
  // shared module cache cannot change the real Link integration tests.
  const result = spawnSync(process.execPath, [fixture], { encoding: "utf8", timeout: 10_000 });
  expect(result.status, `${result.stdout}${result.stderr}${result.error ?? ""}`).toBe(0);
}, 15_000);
