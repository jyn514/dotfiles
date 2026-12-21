import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync } from "node:fs";
import { mkdir, mkdtemp, rm, readFile, realpath, stat, writeFile } from "node:fs/promises";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { after, before, test } from "node:test";

const here = dirname(fileURLToPath(import.meta.url));
let directory;
let socketPath;
let marker;
let worker;
let nativeWorker;
let nativeSocket;

async function eventually(predicate) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (await predicate()) return;
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 20));
  }
  throw new Error("worker did not reach expected state");
}

async function connect(request, path = socketPath) {
  const socket = createConnection(path);
  await once(socket, "connect");
  socket.write(`${JSON.stringify({ model: null, session: null, ...request })}\n`);
  return socket;
}

async function frames(socket) {
  let text = "";
  const results = [];
  for await (const chunk of socket) {
    text += chunk.toString();
    let newline;
    while ((newline = text.indexOf("\n")) >= 0) {
      results.push(JSON.parse(text.slice(0, newline)));
      text = text.slice(newline + 1);
    }
  }
  assert.equal(text, "");
  return results;
}

before(async () => {
  directory = await mkdtemp(join(await realpath(tmpdir()), "codex-tool-worker-"));
  socketPath = join(directory, "worker.sock");
  marker = join(directory, "cancelled");
  worker = spawn(process.execPath, [resolve(here, "../image/tool-worker.mjs")], {
    cwd: directory,
    env: {
      ...process.env,
      HOME: directory,
      SANDBOX_WORK: join(directory, "work"),
      CODEX_SANDBOX_TOOL_SOCKET: socketPath,
      CODEX_SANDBOX_PI_TOOL_MODULE: pathToFileURL(join(here, "tool-worker-fixture.mjs")).href,
      CODEX_SANDBOX_CANCEL_MARKER: marker,
    },
    stdio: ["ignore", "ignore", "inherit"],
  });
  await eventually(() => existsSync(socketPath));
  assert.ok((await stat(join(directory, "work"))).isDirectory());
  nativeSocket = join(directory, "native.sock");
  const staleFile = join(directory, "model.json");
  await writeFile(staleFile, JSON.stringify({ modelId: "stale-file-model" }));
  const packageDir = process.env.PI_PACKAGE_DIR ?? "/opt/agent-pi/src/packages/coding-agent";
  const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
  const publicEntry = manifest.exports?.["."]?.import;
  assert.equal(manifest.name, "@earendil-works/pi-coding-agent");
  assert.equal(typeof publicEntry, "string");
  nativeWorker = spawn(process.execPath, [resolve(here, "../image/tool-worker.mjs")], {
    cwd: directory,
    env: { ...process.env, HOME: directory, PI_CALL_MODEL: "stale-env-model",
      PI_SESSION_ID: "stale-session", PI_SESSION_FILE: "/stale/session.jsonl",
      PI_MODEL_FILE: staleFile, CODEX_SANDBOX_TOOL_SOCKET: nativeSocket,
      CODEX_SANDBOX_PI_TOOL_MODULE: pathToFileURL(resolve(packageDir, publicEntry)).href },
    stdio: ["ignore", "ignore", "inherit"],
  });
  await eventually(() => existsSync(nativeSocket));
});

after(async () => {
  nativeWorker?.kill();
  if (nativeWorker) await once(nativeWorker, "exit");
  worker?.kill();
  if (worker) await once(worker, "exit");
  if (directory) await rm(directory, { recursive: true, force: true });
});

test("a guest read returns its result", async () => {
  const socket = await connect({ tool: "read", params: { path: "file.txt" } });
  assert.deepEqual(await frames(socket), [
    { kind: "result", result: { content: [{ type: "text", text: "guest:file.txt" }] } },
  ]);
});

test("startup listens before loading the Pi tool module", async () => {
  const lazySocket = join(directory, "lazy.sock");
  const lazyReady = join(directory, "lazy.ready");
  const lazyWorker = spawn(process.execPath, [resolve(here, "../image/tool-worker.mjs")], {
    cwd: directory,
    env: { ...process.env, HOME: directory, CODEX_SANDBOX_TOOL_SOCKET: lazySocket,
      CODEX_SANDBOX_TOOL_READY: lazyReady,
      CODEX_SANDBOX_PI_TOOL_MODULE: pathToFileURL(join(directory, "missing.mjs")).href },
    stdio: ["ignore", "ignore", "ignore"],
  });
  try {
    await eventually(() => existsSync(lazyReady));
    assert.equal(lazyWorker.exitCode, null);
    assert.equal((await stat(lazyReady)).mode & 0o777, 0o600);
    const socket = await connect({ tool: "read", params: { path: "file.txt" } }, lazySocket);
    const response = await frames(socket);
    assert.equal(response[0].kind, "error");
    assert.match(response[0].message, /missing\.mjs/);
  } finally {
    lazyWorker.kill();
    await once(lazyWorker, "exit");
  }
});

test("native skill validation uses the portable entry and ignores default skills", async () => {
  const entry = { module: pathToFileURL(resolve(here, "../../../config/pi-agent/pi-extensions/validate-skill-worker.ts")).href,
    export: "validateSkillWorker" };
  async function validate(path) {
    const socket = await connect({ tool: "validate_skill", params: { path }, entry }, nativeSocket);
    const response = await frames(socket);
    assert.equal(response.length, 1);
    assert.equal(response[0].kind, "result", JSON.stringify(response));
    return response[0].result.details;
  }
  const path = join(directory, "SKILL.md");
  await writeFile(path, "---\nname: worker-skill\ndescription: A worker fixture.\n---\n");
  for (const input of [path, "@SKILL.md"]) {
    assert.deepEqual(await validate(input), {
      loaded: true, name: "worker-skill", diagnostics: [],
    });
  }
  const defaults = join(directory, ".pi/skills/unrelated");
  await mkdir(defaults, { recursive: true });
  await writeFile(join(defaults, "SKILL.md"), "---\nname: unrelated\ndescription: A default skill.\n---\n");
  // A valid default must not turn a missing requested skill into success.
  assert.deepEqual(await validate("missing.md"), {
    loaded: false, diagnostics: [{ type: "warning", message: "skill path does not exist",
      path: join(directory, "missing.md") }],
  });
});

test("unknown tools do not execute", async () => {
  for (const tool of ["host_exec", "constructor", "validate_skill"]) {
    const socket = await connect({ tool, params: {} });
    assert.deepEqual(await frames(socket), [{ kind: "error", code: "UNSUPPORTED_OPERATION",
      message: `unsupported guest operation: ${tool}; no worker entry was supplied` }]);
  }
});

test("a human shell command streams guest output and exit status", async () => {
  const socket = await connect({ tool: "user_bash", params: { command: "ignored" } });
  assert.deepEqual(await frames(socket), [
    { kind: "data", data: Buffer.from("guest shell output").toString("base64") },
    { kind: "result", result: { exitCode: 3 } },
  ]);
});

test("losing the caller cancels guest work", async () => {
  const socket = await connect({ tool: "bash", params: { command: "sleep" } });
  await new Promise((resolveFrame, reject) => {
    socket.once("data", (data) => {
      try {
        assert.equal(JSON.parse(data.toString().trim()).kind, "update");
        resolveFrame();
      } catch (error) {
        reject(error);
      }
    });
  });
  socket.destroy();
  await eventually(() => existsSync(marker));
  assert.equal(await readFile(marker, "utf8"), "cancelled");
});

const modelA = { provider: "provider-a", modelId: "model-a" };
const modelB = { provider: "provider-b", modelId: "model-b" };

function output(resultFrames) {
  const result = resultFrames.find(frame => frame.kind === "result");
  assert.ok(result, JSON.stringify(resultFrames));
  return result.result.content.map(block => block.text ?? "").join("");
}

// Native SDK execution: A is running while B starts under the same worker.
// A reads the environment only after B has completed and released its gate.
test("overlapping SDK bash calls keep their invocation models", async () => {
  const a = await connect({ tool: "bash", model: modelA, params: {
    command: "touch a-started; while [ ! -f release-a ]; do sleep 0.02; done; printf '%s' \"$PI_CALL_MODEL\"",
  } }, nativeSocket);
  const aFrames = frames(a);
  await eventually(() => existsSync(join(directory, "a-started")));
  const b = await connect({ tool: "bash", model: modelB, params: {
    command: "printf '%s' \"$PI_CALL_MODEL\"; touch release-a",
  } }, nativeSocket);
  assert.equal(output(await frames(b)), "model-b");
  assert.equal(output(await aFrames), "model-a");
});

test("overlapping SDK shell calls keep their working directories", async () => {
  for (const tool of ["bash", "user_bash"]) {
    const aCwd = join(directory, `cwd-${tool}-a`);
    const bCwd = join(directory, `cwd-${tool}-b`);
    await mkdir(aCwd);
    await mkdir(bCwd);
    const release = join(bCwd, "release");
    const a = await connect({ tool, cwd: aCwd, params: {
      command: `touch started; while [ ! -f '${release}' ]; do sleep 0.02; done; pwd`,
    } }, nativeSocket);
    const aFrames = frames(a);
    await eventually(() => existsSync(join(aCwd, "started")));
    const b = await connect({ tool, cwd: bCwd, params: { command: "pwd; touch release" } }, nativeSocket);
    const shellOutput = records => tool === "bash" ? output(records)
      : records.filter(frame => frame.kind === "data")
        .map(frame => Buffer.from(frame.data, "base64").toString()).join("");
    assert.equal(shellOutput(await frames(b)).trim(), bCwd);
    assert.equal(shellOutput(await aFrames).trim(), aCwd);
  }
  // An old caller omits cwd and must still get the original worker directory.
  const original = await connect({ tool: "bash", params: { command: "pwd" } }, nativeSocket);
  assert.equal(output(await frames(original)).trim(), directory);
});

test("invalid explicit working directories never fall back to the worker root", async () => {
  for (const cwd of [null, "", "relative", 123, {}, "/bad\0path", join(directory, "missing"), join(directory, "model.json")]) {
    const socket = await connect({ tool: "bash", cwd, params: { command: "touch invalid-cwd-executed" } }, nativeSocket);
    const result = await frames(socket);
    assert.equal(result[0].kind, "error", JSON.stringify({ cwd, result }));
  }
  assert.equal(existsSync(join(directory, "invalid-cwd-executed")), false);
});

test("overlapping SDK calls keep session ID and file in both shell paths", async () => {
  for (const tool of ["bash", "user_bash"]) {
    const started = `session-${tool}-started`;
    const release = `session-${tool}-release`;
    const a = await connect({ tool, session: { id: "session-a", file: "/sessions/a with spaces.jsonl" }, params: {
      command: `touch ${started}; while [ ! -f ${release} ]; do sleep 0.02; done; printf '%s|%s' "$PI_SESSION_ID" "$PI_SESSION_FILE"`,
    } }, nativeSocket);
    const aFrames = frames(a);
    await eventually(() => existsSync(join(directory, started)));
    const b = await connect({ tool, session: { id: "session-b", file: "/sessions/b.jsonl" }, params: {
      command: `printf '%s|%s' "$PI_SESSION_ID" "$PI_SESSION_FILE"; touch ${release}`,
    } }, nativeSocket);
    const shellOutput = (records) => tool === "bash" ? output(records)
      : records.filter(frame => frame.kind === "data")
        .map(frame => Buffer.from(frame.data, "base64").toString()).join("");
    assert.equal(shellOutput(await frames(b)), "session-b|/sessions/b.jsonl");
    assert.equal(shellOutput(await aFrames), "session-a|/sessions/a with spaces.jsonl");
    for (const session of [null, { id: "ephemeral", file: null }]) {
      const socket = await connect({ tool, session, params: {
        command: "printf '%s|%s|%s' \"${PI_SESSION_ID-unset}\" \"${PI_SESSION_FILE-unset}\" \"$PI_CALL_MODEL\"",
      } }, nativeSocket);
      assert.equal(shellOutput(await frames(socket)), session ? "ephemeral|unset|" : "unset|unset|");
    }
  }
});

test("malformed or missing session metadata prevents execution", async () => {
  for (const session of [undefined, {}, [], "session", { id: "a" }, { id: "", file: null },
    { id: "a\n", file: null }, { id: "a", file: "relative.jsonl" },
    { id: "a", file: "/bad\nfile" }, { id: "a", file: null, extra: true }]) {
    const socket = await connect({ tool: "bash", session, params: { command: "touch invalid-executed" } }, nativeSocket);
    assert.deepEqual(await frames(socket), [{ kind: "error", message: "invalid call session" }]);
  }
  assert.equal(existsSync(join(directory, "invalid-executed")), false);
});

test("explicit unknown overrides stale environment and shared file in both shell paths", async () => {
  for (const tool of ["bash", "user_bash"]) {
    const socket = await connect({ tool, model: null, params: {
      command: "printf '<%s>' \"$PI_CALL_MODEL\"",
    } }, nativeSocket);
    const resultFrames = await frames(socket);
    if (tool === "bash") assert.equal(output(resultFrames), "<>");
    else {
      assert.equal(resultFrames.filter(frame => frame.kind === "data")
        .map(frame => Buffer.from(frame.data, "base64").toString()).join(""), "<>");
      assert.equal(resultFrames.at(-1).result.exitCode, 0);
    }
  }
  assert.equal(JSON.parse(await readFile(join(directory, "model.json"), "utf8")).modelId, "stale-file-model");
});

test("human shell SDK operations receive the per-call model", async () => {
  const socket = await connect({ tool: "user_bash", model: modelB, params: {
    command: "printf '%s' \"$PI_CALL_MODEL\"",
  } }, nativeSocket);
  const resultFrames = await frames(socket);
  assert.equal(resultFrames.filter(frame => frame.kind === "data")
    .map(frame => Buffer.from(frame.data, "base64").toString()).join(""), "model-b");
});

test("missing, malformed model or caller environment prevents all execution", async () => {
  const invalid = [undefined, {}, [], "model-a", { provider: "p" },
    { modelId: "m" }, { provider: "p", modelId: "m", extra: "x" },
    { provider: "", modelId: "m" }, { provider: "p", modelId: "" },
    { provider: "p\n", modelId: "m" }, { provider: "p", modelId: "m\u007f" },
    { provider: "p", modelId: "m\u0085" }, { provider: 1, modelId: "m" }];
  for (const tool of ["bash", "user_bash", "read"]) {
    for (const model of invalid) {
      const socket = await connect({ tool, model, params: {
        command: "touch invalid-executed", path: "model.json",
      } }, nativeSocket);
      assert.deepEqual(await frames(socket), [{ kind: "error", message: "invalid call model" }]);
    }
  }
  const envRequest = await connect({ tool: "bash", model: modelA,
    env: { PI_CALL_MODEL: "injected" }, params: { command: "touch invalid-executed" } }, nativeSocket);
  assert.deepEqual(await frames(envRequest), [{ kind: "error", message: "invalid tool request" }]);
  assert.equal(existsSync(join(directory, "invalid-executed")), false);
});
