import { expect, test } from "bun:test";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { subagentRuntimeDirectory } from "./runtime-directory.js";

const name = "pi-codex-subagents";
const unix = test.skipIf(process.platform === "win32");

function fixture(run: (root: string) => void): void {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "pi-runtime-"));
  try { run(root); } finally { fs.rmSync(root, { force: true, recursive: true }); }
}

unix("uses a private XDG runtime directory without relocating legacy runs", () => fixture(root => {
  const xdg = path.join(root, "xdg");
  fs.mkdirSync(xdg, { mode: 0o700 });
  const selected = subagentRuntimeDirectory(name, { XDG_RUNTIME_DIR: xdg }, root);
  selected.ensure!();
  expect(selected.socketDirectory).toBe(path.join(xdg, name, "sockets"));
  expect(fs.statSync(selected.socketDirectory).mode & 0o777).toBe(0o700);
  expect(selected.legacyRoot).toBe(path.join(root, name, os.userInfo().username));
}));

unix("bypasses the old shared directory even if it is inaccessible", () => fixture(root => {
  const shared = path.join(root, name);
  fs.mkdirSync(shared, { mode: 0o700 });
  fs.chmodSync(shared, 0o000);
  try {
    const selected = subagentRuntimeDirectory(name, {}, root);
    selected.ensure!();
    expect(selected.socketDirectory).toBe(path.join(root, `${name}-${os.userInfo().uid}`, "sockets"));
    expect(fs.statSync(shared).mode & 0o777).toBe(0o000);
  } finally { fs.chmodSync(shared, 0o700); }
}));

unix("falls back from a nonprivate XDG runtime directory and refuses a symlink at the fallback", () => fixture(root => {
  const xdg = path.join(root, "xdg");
  fs.mkdirSync(xdg);
  fs.chmodSync(xdg, 0o755);
  const fallback = path.join(root, `${name}-${os.userInfo().uid}`);
  fs.symlinkSync(xdg, fallback);
  const selected = subagentRuntimeDirectory(name, { XDG_RUNTIME_DIR: xdg }, root);
  expect(selected.socketDirectory).toBe(path.join(fallback, "sockets"));
  expect(() => selected.ensure!()).toThrow("must be private and owned by this user");
  expect(fs.readdirSync(xdg)).toEqual([]);
  expect(fs.statSync(xdg).mode & 0o777).toBe(0o755);
}));

test("keeps the explicit temporary directory layout", () => fixture(root => {
  const override = path.join(root, "override");
  const selected = subagentRuntimeDirectory(name, { PI_SUBAGENT_TEMP_DIR: override }, root);
  expect(selected.socketDirectory).toBe(path.join(override, name, os.userInfo().username, "sockets"));
  expect(selected.ensure).toBeUndefined();
}));
