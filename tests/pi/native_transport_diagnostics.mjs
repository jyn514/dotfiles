import assert from "node:assert/strict";
import { channel } from "node:diagnostics_channel";
import { createServer } from "node:http";
import { createServer as createTcpServer } from "node:net";
import { createRequire } from "node:module";
import { once } from "node:events";
import { test, beforeEach, afterEach } from "node:test";
import { promisify } from "node:util";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, readdir, realpath, rm, stat, writeFile, symlink, copyFile, cp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import transportDiagnostics, { observeTransport, instrumentProvider, probeNetwork, parseTcpSamples } from "../../config/pi-agent/pi-extensions/transport-diagnostics.ts";

let previousDiagnostics;
let previousFamily;
beforeEach(() => {
  previousDiagnostics = process.env.PI_TRANSPORT_DIAGNOSTICS;
  previousFamily = process.env.PI_HTTP_FAMILY;
  process.env.PI_TRANSPORT_DIAGNOSTICS = "1";
  delete process.env.PI_HTTP_FAMILY;
});
afterEach(() => {
  if (previousDiagnostics === undefined) delete process.env.PI_TRANSPORT_DIAGNOSTICS;
  else process.env.PI_TRANSPORT_DIAGNOSTICS = previousDiagnostics;
  if (previousFamily === undefined) delete process.env.PI_HTTP_FAMILY;
  else process.env.PI_HTTP_FAMILY = previousFamily;
});

test("explicit opt-out registers no observers, hooks, or commands", () => {
  process.env.PI_TRANSPORT_DIAGNOSTICS = "0";
  const sources = ["undici:request:error", "undici:websocket:open", "undici:websocket:close"].map(channel);
  assert.ok(sources.every(source => !source.hasSubscribers));
  transportDiagnostics({ on() { assert.fail("unexpected hook"); },
    registerCommand() { assert.fail("unexpected command"); } });
  assert.ok(sources.every(source => !source.hasSubscribers));
});

async function installedAiModule(subpath = ".") {
  const packageDir = await realpath(process.env.PI_PACKAGE_DIR);
  const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
  const require = createRequire(resolve(packageDir, manifest.exports["."].import));
  for (const modules of require.resolve.paths("@earendil-works/pi-ai")) {
    const directory = join(modules, "@earendil-works/pi-ai");
    let aiManifest;
    try { aiManifest = JSON.parse(await readFile(join(directory, "package.json"), "utf8")); }
    catch (error) { if (error.code === "ENOENT") continue; throw error; }
    const target = subpath === "." ? aiManifest.exports["."].import
      : aiManifest.exports["./providers/*"].import.replace("*", subpath);
    return import(pathToFileURL(resolve(directory, target)).href);
  }
  throw new Error("installed Pi provider not found");
}

async function installedProvider() { return (await installedAiModule("openai-codex")).openaiCodexProvider(); }

test("IPv4 fetch survives dispatcher replacement and IPv6-first DNS", async () => {
  const directory = await mkdtemp(join(tmpdir(), "pi-ipv4-"));
  try {
    const packageDir = await realpath(process.env.PI_PACKAGE_DIR);
    const require = createRequire(join(packageDir, "package.json"));
    const undici = require.resolve("undici/package.json");
    await symlink(resolve(undici, "../.."), join(directory, "node_modules"), "dir");
    const fixture = join(directory, "fetch.mjs");
    await copyFile(new URL("./fixtures/ipv4_fetch.mjs", import.meta.url), fixture);
    const preload = fileURLToPath(new URL("../../config/pi-agent/pi-extensions/transport/ipv4.mjs", import.meta.url));
    const result = await promisify(execFile)(process.execPath, [fixture, preload], { timeout: 10000 });
    assert.equal(result.stdout.trim(), "IPv4");
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("installed Pi loads the extension and releases its observers on reload", async () => {
  const packageDir = process.env.PI_PACKAGE_DIR;
  assert.ok(packageDir, "run through dev/test-environment to locate installed Pi");
  const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
  const { discoverAndLoadExtensions } = await import(pathToFileURL(resolve(packageDir, manifest.exports["."].import)).href);
  const directory = await mkdtemp(join(tmpdir(), "pi-transport-loader-"));
  // The image copies this tree without the repository's tools directory.
  const packaged = join(directory, "agent/pi-extensions");
  await cp(new URL("../../config/pi-agent/pi-extensions/", import.meta.url), packaged, { recursive: true });
  const extension = join(packaged, "transport-diagnostics.ts");
  const sources = ["undici:request:error", "undici:websocket:open", "undici:websocket:close"].map(channel);
  assert.ok(sources.every(source => !source.hasSubscribers));
  try {
    for (const fullTracing of [false, true]) {
      if (fullTracing) process.env.PI_TRANSPORT_DIAGNOSTICS = "1";
      else delete process.env.PI_TRANSPORT_DIAGNOSTICS;
      const loaded = await discoverAndLoadExtensions([extension], directory, join(directory, "agent"));
      assert.deepEqual(loaded.errors, []);
      assert.ok(sources.every(source => source.hasSubscribers));
      assert.equal(channel("undici:request:bodyChunkReceived").hasSubscribers, fullTracing);
      for (const handler of loaded.extensions[0].handlers.get("session_shutdown")) {
        await handler({ type: "session_shutdown", reason: "reload" }, {});
      }
      assert.ok(sources.every(source => !source.hasSubscribers));
    }
  } finally { await rm(directory, { recursive: true, force: true }); }
});

test("captures a real fetch stream failure with response timing and peer", async () => {
  const records = [];
  const stop = observeTransport(record => { if (record.type === "http_attempt") records.push(record); }, () => "test-session");
  const server = createServer((_request, response) => {
    response.writeHead(200, { "Content-Type": "text/event-stream", "x-request-id": "fixture-request",
      "Set-Cookie": "private-cookie", "x-private": "private-response" });
    response.write("data: incomplete\n\n");
    setTimeout(() => response.socket.destroy(), 20);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/codex/responses`, {
      method: "POST", headers: { Authorization: "Bearer secret", Cookie: "private-cookie",
        "User-Agent": "diagnostic-fixture", "x-client-request-id": "fixture-client",
        "OpenAI-Beta": "responses=experimental", "x-private": "private-request" }, body: "private prompt",
    });
    await assert.rejects(response.text());
    assert.equal(records.length, 1);
    const record = records[0];
    assert.equal(record.status, 200);
    assert.equal(record.sessionId, "test-session");
    assert.equal(record.requestId, "fixture-request");
    assert.equal(record.requestHeaders["user-agent"], "diagnostic-fixture");
    assert.equal(record.requestHeaders["x-client-request-id"], "fixture-client");
    assert.equal(record.requestHeaders["openai-beta"], "responses=experimental");
    assert.equal(record.responseHeaders["x-request-id"], "fixture-request");
    assert.equal(record.responseHeaders["content-type"], "text/event-stream");
    assert.ok(record.elapsedMs >= record.headersMs);
    assert.equal(typeof record.lastChunkAgoMs, "number");
    assert.ok(record.lastChunkAgoMs >= 0);
    assert.ok(record.lastChunkAgoMs <= record.elapsedMs - record.headersMs);
    assert.equal(record.socket.remoteAddress, "127.0.0.1");
    assert.equal(record.socket.remotePort, server.address().port);
    assert.ok(record.socket.bytesRead > 0);
    assert.ok(record.errors.some(error => error.code === "UND_ERR_SOCKET"));
    assert.doesNotMatch(JSON.stringify(record), /secret|private|incomplete/);
  } finally {
    stop();
    server.close();
    await once(server, "close");
  }
});

function failRequest(path = "/backend-api/codex/responses?private-query", origin = "https://user:password@chatgpt.com") {
  const request = { method: "POST", origin, path, headers: "Bearer private-token" };
  channel("undici:request:create").publish({ request });
  channel("undici:request:error").publish({ request, error: Object.assign(new Error("private-token"), {
    code: "UND_ERR_SOCKET", cause: Object.assign(new Error("private prompt"), { code: "ECONNRESET" }),
  }) });
}

test("omits sensitive fields, ignores unrelated requests, and unsubscribes", () => {
  const records = [];
  const stop = observeTransport(record => { if (record.type === "http_attempt") records.push(record); });
  try {
    failRequest("/unrelated");
    failRequest();
    assert.equal(records.length, 1);
    assert.equal(records[0].origin, "https://chatgpt.com");
    assert.equal(records[0].path, "/backend-api/codex/responses");
    assert.equal(records[0].lastChunkAgoMs, null, "no observed chunk must not imply zero idle time");
    assert.deepEqual(records[0].errors.map(error => error.code), ["UND_ERR_SOCKET", "ECONNRESET"]);
    assert.doesNotMatch(JSON.stringify(records), /password|user:|private/);
  } finally { stop(); }
  failRequest();
  assert.equal(records.length, 1);
});

test("websocket synthetic handshake responses and errors retain only safe diagnostics", () => {
  const records = [];
  const stop = observeTransport(record => records.push(record), () => "ws-session");
  const request = overrides => ({ origin: "https://api.openai.com", path: "/v1/responses?private-query",
    method: "GET", upgrade: "websocket", headers: "Authorization: Bearer private-token", ...overrides });
  const create = request => channel("undici:request:create").publish({ request });
  const headers = request => channel("undici:request:headers").publish({ request, response: {
    statusCode: 403, headers: [Buffer.from("x-request-id"), Buffer.from("req-fixture"),
      Buffer.from("cf-ray"), Buffer.from("ray-fixture"), Buffer.from("set-cookie"), Buffer.from("private-cookie")],
  } });
  const error = request => channel("undici:request:error").publish({ request,
    error: Object.assign(new Error("private-message"), { code: "UND_ERR_SOCKET",
      cause: Object.assign(new Error("private-prompt"), { code: "ECONNRESET" }) }) });
  try {
    for (const unrelated of [request({ origin: "https://example.com" }), request({ path: "/v1/other" }),
      request({ method: "POST", upgrade: undefined }), request({ upgrade: undefined })]) {
      create(unrelated); headers(unrelated); error(unrelated);
      assert.deepEqual(records, [], `ignored request: ${JSON.stringify(unrelated)}`);
    }
    const rejected = request();
    create(rejected); headers(rejected); error(rejected);
    const failed = request();
    create(failed); error(failed);
    assert.equal(records.length, 2);
    const [response, failure] = records;
    assert.equal(response.type, "websocket_handshake");
    assert.equal(response.outcome, "http_response");
    assert.equal(response.status, 403);
    assert.equal(response.requestId, "req-fixture");
    assert.equal(response.cfRay, "ray-fixture");
    assert.equal(failure.type, "websocket_handshake");
    assert.equal(failure.outcome, "request_error");
    assert.deepEqual(failure.errors.map(item => item.code), ["UND_ERR_SOCKET", "ECONNRESET"]);
    assert.ok(failure.errors.every(item => typeof item.name === "string"));
    assert.ok(records.every(record => record.sessionId === "ws-session"));
    assert.doesNotMatch(JSON.stringify(records), /private|authorization|set-cookie/i);
  } finally { stop(); }
});

test("full WebSocket tracing correlates successful opens and routine closes", () => {
  const records = [];
  const stop = observeTransport(record => records.push(record), () => "ws-session", { traceSuccessfulWebSockets: true });
  const open = websocket => channel("undici:websocket:open").publish({ websocket,
    handshakeResponse: { status: 101, headers: { "x-request-id": "req-open",
      "cf-ray": "ray-open", "set-cookie": "private-cookie" } } });
  const close = websocket => channel("undici:websocket:close").publish({ websocket, code: 1005, reason: "private-reason" });
  try {
    const unrelated = { url: "wss://example.com/v1/responses?private-query" };
    const unknown = { url: "wss://api.openai.com/v1/responses" };
    open(unrelated); close(unrelated); close(unknown);
    assert.deepEqual(records, []);
    const websocket = { url: "wss://api.openai.com/v1/responses" };
    open(websocket); close(websocket); close(websocket);
    assert.equal(records.length, 2);
    const [opened, closed] = records;
    assert.equal(opened.type, "websocket_handshake");
    assert.equal(opened.outcome, "opened");
    assert.equal(opened.status, 101);
    assert.equal(opened.requestId, "req-open");
    assert.equal(opened.cfRay, "ray-open");
    assert.equal(typeof opened.connectionId, "string");
    assert.ok(opened.connectionId.length > 0);
    assert.equal(closed.type, "websocket_close");
    assert.equal(closed.connectionId, opened.connectionId);
    assert.equal(closed.code, 1005);
    assert.equal(typeof closed.elapsedMs, "number");
    assert.ok(closed.elapsedMs >= 0);
    assert.ok(records.every(record => record.sessionId === "ws-session"));
    assert.doesNotMatch(JSON.stringify(records), /private|set-cookie/i);
  } finally { stop(); }
});

test("diagnostics subscribers cannot break transport when logging throws", () => {
  const stop = observeTransport(() => { throw new Error("disk failed"); });
  try { assert.doesNotThrow(() => failRequest()); } finally { stop(); }
});

test("default configuration writes WebSocket failures but leaves Codex HTTP tracing off", async () => {
  delete process.env.PI_TRANSPORT_DIAGNOSTICS;
  const previousHome = process.env.HOME;
  const home = await mkdtemp(join(tmpdir(), "pi-websocket-default-"));
  process.env.HOME = home;
  const hooks = new Map();
  const pi = { on: (name, handler) => hooks.set(name, handler),
    registerCommand() { assert.fail("unexpected HTTP probe command"); } };
  try {
    transportDiagnostics(pi);
    assert.ok(hooks.has("session_start"));
    hooks.get("session_start")({}, { sessionManager: { getSessionId: () => "default-session" },
      modelRegistry: { getProvider() { assert.fail("unexpected Codex provider lookup"); } } });
    failRequest();
    const request = { origin: "https://api.openai.com", path: "/v1/responses", method: "GET", upgrade: "websocket" };
    channel("undici:request:create").publish({ request });
    channel("undici:request:headers").publish({ request, response: { statusCode: 429, headers: [] } });
    const socketLifecycle = (code, ray) => {
      const websocket = { url: "wss://api.openai.com/v1/responses" };
      channel("undici:websocket:open").publish({ websocket, handshakeResponse: { status: 101,
        headers: { "x-request-id": "open-id", "cf-ray": ray, "set-cookie": "private-cookie" } } });
      channel("undici:websocket:close").publish({ websocket, code, reason: "private-reason" });
    };
    socketLifecycle(1000, "routine-1000");
    socketLifecycle(1005, "routine-1005");
    socketLifecycle(1006, "failed-ray");
    await hooks.get("session_shutdown")();
    const log = await readFile(join(home, `.pi/agent/logs/transport-${process.pid}.jsonl`), "utf8");
    const records = log.trim().split("\n").map(line => JSON.parse(line));
    assert.deepEqual(records.map(record => [record.type, record.sessionId]),
      [["websocket_handshake", "default-session"], ["websocket_close", "default-session"]]);
    const [rejected, disconnected] = records;
    assert.equal(rejected.status, 429);
    assert.equal(disconnected.code, 1006);
    assert.equal(disconnected.handshakeStatus, 101);
    assert.equal(disconnected.requestId, "open-id");
    assert.equal(disconnected.cfRay, "failed-ray");
    assert.ok(Date.parse(disconnected.openedAt) <= Date.parse(disconnected.timestamp));
    assert.ok(disconnected.elapsedMs >= 0);
    assert.doesNotMatch(log, /private|routine-/);
  } finally {
    await hooks.get("session_shutdown")?.();
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    await rm(home, { recursive: true, force: true });
  }
});

test("extension flushes its private log on shutdown and survives a write failure", async () => {
  // homedir() follows HOME on this Node runtime; use disposable state even outside the wrapper.
  const previousHome = process.env.HOME;
  const home = await mkdtemp(join(tmpdir(), "pi-transport-test-"));
  process.env.HOME = home;
  const hooks = new Map();
  const pi = { on: (name, handler) => hooks.set(name, handler), registerCommand: () => {} };
  try {
    transportDiagnostics(pi);
    hooks.get("session_start")({}, { sessionManager: { getSessionId: () => "fixture-session" },
      modelRegistry: { getProvider: () => undefined } });
    failRequest();
    await hooks.get("session_shutdown")();
    const directory = join(home, ".pi/agent/logs");
    const files = await readdir(directory);
    assert.equal(files.length, 1);
    assert.equal((await stat(directory)).mode & 0o777, 0o700);
    assert.equal((await stat(join(directory, files[0]))).mode & 0o777, 0o600);
    const record = JSON.parse(await readFile(join(directory, files[0]), "utf8"));
    assert.equal(record.sessionId, "fixture-session");
    await rm(directory, { recursive: true });
    await writeFile(directory, "blocks directory creation");
    transportDiagnostics(pi);
    failRequest();
    // A failed writer must not reject shutdown or the next request.
    await hooks.get("session_shutdown")();
  } finally {
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    await rm(home, { recursive: true, force: true });
  }
});

test("native provider distinguishes successful reader cleanup, remote failure, and explicit abort", async () => {
  const original = await installedProvider();
  const records = [];
  const stop = observeTransport(record => { if (record.type === "http_attempt") records.push(record); });
  const provider = instrumentProvider(original, record => records.push(record));
  assert.equal(provider.auth, original.auth);
  assert.equal(provider.getModels, original.getModels);
  let mode = "complete";
  const server = createServer((_request, response) => {
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    response.write('data: {"type":"response.created","response":{"id":"resp_fixture"}}\n\n');
    if (mode === "complete") {
      // Leave HTTP open: the real Pi parser must cancel it after the terminal SSE event.
      response.write('data: {"type":"response.completed","response":{"id":"resp_fixture","status":"completed","output":[],"usage":{"input_tokens":1,"output_tokens":0,"total_tokens":1}}}\n\n');
    } else if (mode === "drop") {
      setTimeout(() => response.socket.destroy(), 20);
    }
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const model = { ...original.getModels()[0], baseUrl: `http://127.0.0.1:${server.address().port}` };
  const token = `fixture.${Buffer.from(JSON.stringify({ "https://api.openai.com/auth": {
    chatgpt_account_id: "fixture-account",
  } })).toString("base64url")}.fixture`;
  try {
    for (const scenario of ["complete", "drop", "abort"]) {
      mode = scenario;
      const controller = new AbortController();
      let seenEvents = 0;
      const stream = provider.streamSimple(model, { messages: [] }, {
        apiKey: token, transport: "sse", signal: controller.signal, maxRetries: 0,
        onProviderStreamEvent: () => {
          seenEvents++;
          if (scenario === "abort") controller.abort();
        },
      });
      const result = await stream.result();
      await new Promise(resolve => setImmediate(resolve));
      const record = records.at(-1);
      assert.ok(seenEvents > 0, "existing callbacks must still run");
      assert.equal(records.length, ["complete", "drop", "abort"].indexOf(scenario) + 1);
      assert.equal(record.responseId, "resp_fixture");
      assert.equal(record.model, model.id);
      assert.equal(record.provider, "openai-codex");
      assert.equal(record.addressFamily, 4);
      assert.ok(record.chunkCount > 0);
      assert.ok(record.receivedBodyBytes > 0);
      assert.equal(record.signalAborted, scenario === "abort");
      assert.equal(record.callStopReason, result.stopReason);
      if (scenario === "complete") {
        assert.equal(result.stopReason, "stop");
        assert.equal(record.transportOutcome, "reader_cleanup");
        assert.equal(record.terminalEventType, "response.completed");
      } else {
        assert.equal(result.stopReason, scenario === "abort" ? "aborted" : "error");
        assert.equal(record.transportOutcome, "error");
        assert.equal(record.terminalEventType, null);
        assert.equal(record.lastEventType, "response.created");
      }
    }
    assert.doesNotMatch(JSON.stringify(records), /fixture-account|apiKey|encrypted_content/);
  } finally {
    stop(); server.closeAllConnections(); server.close();
    await once(server, "close");
  }
});

test("network probe reports stalled TLS separately from DNS/TCP success", async () => {
  const sockets = new Set();
  const server = createTcpServer(socket => { sockets.add(socket); socket.on("close", () => sockets.delete(socket)); });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const results = await probeNetwork("127.0.0.1", server.address().port, 20);
    assert.equal(results[0].outcome, "timeout");
    assert.equal(typeof results[0].tcpMs, "number");
    assert.equal(results[1].outcome, "no_address");
  } finally {
    for (const socket of sockets) socket.destroy();
    server.close(); await once(server, "close");
  }
});

test("concurrent native provider calls retain separate retry, response, and callback metadata", async () => {
  const records = [];
  const stop = observeTransport(record => { if (record.type === "http_attempt") records.push(record); });
  const provider = instrumentProvider(await installedProvider(), record => records.push(record));
  const calls = new Map();
  const server = createServer((request, response) => {
    const call = request.headers["x-test-call"];
    const count = (calls.get(call) ?? 0) + 1;
    calls.set(call, count);
    if (count === 1) {
      response.writeHead(503, { "Content-Type": "application/json", "retry-after-ms": "0" });
      response.end('{"error":{"message":"server overloaded"}}');
      return;
    }
    response.writeHead(200, { "Content-Type": "text/event-stream", "x-request-id": `request_${call}` });
    response.end(`data: {"type":"response.completed","response":{"id":"resp_${call}","status":"completed","output":[],"usage":{"input_tokens":1,"output_tokens":0,"total_tokens":1}}}\n\n`);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const model = { ...provider.getModels()[0], baseUrl: `http://127.0.0.1:${server.address().port}` };
  const token = `fixture.${Buffer.from(JSON.stringify({ "https://api.openai.com/auth": {
    chatgpt_account_id: "fixture-account",
  } })).toString("base64url")}.fixture`;
  let fetchCalls = 0;
  try {
    await Promise.all(["a", "b"].map(async call => {
      const stream = provider.streamSimple(model, { messages: [] }, {
        apiKey: token, transport: "sse", maxRetries: 1, headers: { "x-test-call": call },
        fetch: (...args) => { fetchCalls++; return fetch(...args); },
      });
      assert.equal((await stream.result()).stopReason, "stop");
    }));
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(fetchCalls, 4, "the caller's fetch implementation is preserved through retries");
    assert.equal(records.length, 4);
    const reused = records.find(record => record.observedRequestsOnSocket > 1);
    assert.ok(reused, "the keep-alive fixture must exercise observed socket reuse");
    assert.ok(records.some(record => record.socketId === reused.socketId && record.observedRequestsOnSocket === 1));
    const groups = Map.groupBy(records, record => record.operationId);
    assert.equal(groups.size, 2);
    for (const attempts of groups.values()) {
      assert.deepEqual(attempts.map(record => record.attempt), [1, 2]);
      assert.deepEqual(attempts.map(record => record.status), [503, 200]);
      assert.equal(attempts[0].responseId, null, "the failed attempt must not acquire its retry's response ID");
      assert.equal(attempts[0].terminalEventType, null);
      assert.equal(attempts[1].terminalEventType, "response.completed");
      assert.equal(attempts[1].transportOutcome, "http_complete");
      assert.equal(attempts[1].responseId.replace("resp_", "request_"), attempts[1].requestId);
    }
  } finally {
    stop(); server.closeAllConnections(); server.close(); await once(server, "close");
  }
});

test("real Pi session reload restores and re-decorates the resolved provider", async () => {
  const directory = await mkdtemp(join(tmpdir(), "pi-transport-reload-"));
  const packageDir = await realpath(process.env.PI_PACKAGE_DIR);
  const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
  const { createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager } =
    await import(pathToFileURL(resolve(packageDir, manifest.exports["."].import)).href);
  const { InMemoryCredentialStore } = await installedAiModule();
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await ModelRuntime.create({ credentials: new InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(directory, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false });
  const original = modelRuntime.getProvider("openai-codex");
  const extension = fileURLToPath(new URL("../../config/pi-agent/pi-extensions/transport-diagnostics.ts", import.meta.url));
  const entrypoint = join(directory, "extension.ts");
  await writeFile(entrypoint, `export { default } from ${JSON.stringify(extension)};\n`);
  const loader = new DefaultResourceLoader({ cwd: directory, agentDir: directory, settingsManager,
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: [entrypoint] });
  await loader.reload();
  const { session } = await createAgentSession({ cwd: directory, agentDir: directory,
    resourceLoader: loader, settingsManager, modelRuntime,
    sessionManager: SessionManager.inMemory(directory), model: original.getModels()[0], tools: [] });
  const errors = [];
  try {
    await session.bindExtensions({ onError: error => errors.push(error) });
    const first = modelRuntime.getProvider("openai-codex");
    assert.notEqual(first.streamSimple, original.streamSimple);
    await session.reload();
    const second = modelRuntime.getProvider("openai-codex");
    assert.notEqual(second.streamSimple, first.streamSimple);
    assert.equal(second.auth, original.auth);
    // Shutdown restoration also covers removing this extension on the next reload.
    await writeFile(entrypoint, "export default function () {}\n");
    await session.reload();
    assert.equal(modelRuntime.getProvider("openai-codex").streamSimple, original.streamSimple);
    assert.deepEqual(errors, []);
  } finally { session.dispose(); await rm(directory, { recursive: true, force: true }); }
});

test("TCP parser accepts IPv4/IPv6 endpoints and retains only numeric diagnostic fields", () => {
  const samples = parseTcpSamples("ESTAB 0 13 127.0.0.1:1234 127.0.0.1:443 rtt:1.2/0.3 retrans:0/2 bytes_retrans:120 private:secret\n"
    + "CLOSE-WAIT 1 0 [::1]:1235 [::1]:443 rto:200 cwnd:10 unacked:1");
  assert.equal(samples.length, 2);
  assert.deepEqual(samples[0].stats.rtt, [1.2, 0.3]);
  assert.deepEqual(samples[0].stats.retrans, [0, 2]);
  assert.equal(samples[1].remote.address, "::1");
  assert.doesNotMatch(JSON.stringify(samples), /secret|private/);
});

test("live TCP counters and socket closure correlate with an induced event-loop stall", async () => {
  const records = [];
  const stop = observeTransport(record => records.push(record));
  let reset = false;
  const server = createServer((_request, response) => {
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    response.write("data: incomplete\n\n");
    const socket = response.socket;
    if (reset) setTimeout(() => socket.resetAndDestroy(), 20);
    else setTimeout(() => socket.end(), 1300);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/codex/responses`);
    const reader = response.body.getReader();
    await reader.read();
    await new Promise(resolve => setTimeout(resolve, 30));
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 150);
    await assert.rejects(reader.read());
    await new Promise(resolve => setImmediate(resolve));
    const attempt = records.find(record => record.type === "http_attempt");
    assert.ok(attempt.eventLoop.maxDelayMs >= 100);
    assert.ok(attempt.eventLoop.lastChunkGapMaxDelayMs >= 100);
    assert.ok(attempt.eventLoop.stallCount >= 1);
    assert.ok(attempt.eventLoop.utilization.active >= 100);
    const tcp = records.find(record => record.type === "tcp_sample" && record.attemptId === attempt.attemptId);
    if (process.platform === "linux") {
      assert.ok(tcp, "ss must observe the real connection, not a synthetic sample");
      assert.equal(tcp.socketId, attempt.socketId);
      assert.equal(tcp.local.port, attempt.socket.localPort);
      assert.equal(tcp.remote.port, server.address().port);
      assert.ok(tcp.stats.rtt, "kernel TCP_INFO must include RTT");
    }
    assert.ok(records.some(record => record.type === "socket_event" && record.socketId === attempt.socketId && record.event === "end"));

    reset = true;
    const second = await fetch(`http://127.0.0.1:${server.address().port}/codex/responses`);
    await assert.rejects(second.text());
    await new Promise(resolve => setImmediate(resolve));
    const failure = records.filter(record => record.type === "http_attempt").at(-1);
    assert.ok(records.some(record => record.type === "socket_event" && record.socketId === failure.socketId
      && record.event === "error" && record.errors.some(error => error.code === "ECONNRESET")));
    assert.doesNotMatch(JSON.stringify(records), /incomplete/);
  } finally {
    stop(); server.closeAllConnections(); server.close(); await once(server, "close");
  }
});

test("missing ss reports unavailable TCP sampling without failing the HTTP request", async () => {
  if (process.platform !== "linux") return;
  const records = [];
  const stop = observeTransport(record => records.push(record));
  const directory = await mkdtemp(join(tmpdir(), "pi-no-ss-"));
  const previousPath = process.env.PATH;
  const server = createServer((_request, response) => {
    response.write("first chunk");
    setTimeout(() => response.end("last chunk"), 1200);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    process.env.PATH = directory;
    const response = await fetch(`http://127.0.0.1:${server.address().port}/codex/responses`);
    assert.equal(await response.text(), "first chunklast chunk");
    const status = records.filter(record => record.type === "tcp_sampling_status");
    assert.equal(status.length, 1);
    assert.equal(status[0].reason, "ss_missing");
    assert.equal(records.find(record => record.type === "http_attempt").transportOutcome, "http_complete");
    assert.doesNotMatch(JSON.stringify(records), /first chunk|last chunk/);
  } finally {
    if (previousPath === undefined) delete process.env.PATH;
    else process.env.PATH = previousPath;
    stop(); server.closeAllConnections(); server.close(); await once(server, "close");
    await rm(directory, { recursive: true, force: true });
  }
});
