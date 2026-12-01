// Exercise the real extension's answer endpoint with a scripted WebSocket.
// This process never binds a port; it controls exactly when welcome arrives.
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { cp, mkdtemp, readFile, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const sourceDir = fileURLToPath(new URL("../../../../tools/pi-link", import.meta.url));
const dir = await mkdtemp(join(tmpdir(), "pi-link-registration-"));
try {
  const source = await readFile(join(sourceDir, "index.ts"), "utf8");
  const wsImport = 'from "ws";';
  assert.ok(source.includes(wsImport));
  const httpImport = 'from "node:http";';
  assert.ok(source.includes(httpImport));
  // Use real Pi package resolution while substituting only the transport.
  await symlink(fileURLToPath(new URL("../../../../node_modules", import.meta.url)), join(dir, "node_modules"), "dir");
  for (const file of ["identity.ts", "identity-format.mjs", "messaging.ts"]) await cp(join(sourceDir, file), join(dir, file));
  await writeFile(join(dir, "index.ts"), source.replaceAll(wsImport, 'from "./transport.mjs";')
    .replaceAll(httpImport, 'from "./transport.mjs";'));
  await writeFile(join(dir, "transport.mjs"), `
    import { EventEmitter } from "node:events";
    export const sockets = [];
    export class WebSocket extends EventEmitter {
      static OPEN = 1;
      readyState = 0;
      frames = [];
      constructor() { super(); sockets.push(this); }
      open() { this.readyState = 1; this.emit("open"); }
      send(raw) { this.frames.push(JSON.parse(raw)); }
      receive(frame) { this.emit("message", JSON.stringify(frame)); }
      close() { this.readyState = 3; this.emit("close"); }
      terminate() { this.close(); }
    }
    export const hubAttempts = [];
    export function createServer() {
      const server = new EventEmitter();
      server.listen = () => { hubAttempts.push(server); server.emit("error", new Error("port busy")); };
      server.close = () => {};
      return server;
    }
    export class WebSocketServer extends EventEmitter {
      constructor({server}) { super(); server.on("error", error => this.emit("error", error)); }
      close() {}
    }
  `);
  const { default: install } = await import(join(dir, "index.ts"));
  const { sockets, hubAttempts } = await import(join(dir, "transport.mjs"));
  const turn = () => new Promise(resolve => setImmediate(resolve));
  const request = {
    action: "answer", ownerSessionId: "owner", workerId: "worker", nativeSessionId: "child-session", nativeName: "child@workers",
    message: { id: "question", from: "requester@workers", fromSessionId: "requester-session", content: "" }, content: "answer",
  };
  const messages = socket => socket.frames.filter(frame => frame.type === "link_request");
  async function child(run) {
    sockets.length = 0;
    Object.assign(process.env, { PI_SUBAGENT_PARENT_SESSION_ID: "owner", PI_SUBAGENT_ID: "worker", PI_SUBAGENT_TASK_NAME: "child", PI_LINK_NAME: "child@workers" });
    const events = new EventEmitter();
    const handlers = new Map(), commands = new Map();
    const noop = () => {};
    let answer;
    events.on("subagents:extension-channel:v1", ({ provide }) => provide({ role: "child", register(name, handler) {
      assert.equal(name, "pi-link:native-followup:v1");
      answer = () => handler(request, {});
    } }));
    install({ events, on: (name, handler) => handlers.set(name, handler), getFlag: name => name === "link",
      getPauseState: () => "unpaused", getSessionName: noop, setSessionName: noop, registerFlag: noop,
      registerCommand: (name, command) => commands.set(name, command), registerTool: noop,
      registerMessageRenderer: noop, appendEntry: noop });
    const ctx = { cwd: dir, mode: "rpc", hasUI: true, ui: {
      get theme() { throw new Error("headless RPC has no initialized theme"); },
      setStatus: noop, setTitle: noop, notify: noop,
    },
      getContextUsage: noop, sessionManager: { getSessionId: () => "child-session", getEntries: () => [] } };
    try {
      await handlers.get("session_start")({}, ctx);
      await run(answer, commands, ctx);
    } finally { await handlers.get("session_shutdown")(); }
  }
  function welcome(socket, version = 2, name = "child@workers") {
    socket.receive({ type: "welcome", name, terminals: [name, "requester@workers"],
      sessionIds: { "requester@workers": "requester-session" }, ...(version ? { messagingVersion: version } : {}) });
  }
  function receipt(socket, frame) {
    assert.equal(frame.replyTo, "question");
    assert.deepEqual(frame.destination, { name: "requester@workers", sessionId: "requester-session" });
    assert.equal(frame.message, "answer");
    socket.receive({ type: "link_receipt", id: frame.id, messagingVersion: 2, empty: false,
      outcomes: [{ kind: "root", name: "requester@workers", sessionId: "requester-session", status: "submitted" }] });
  }

  await child(async (answer, commands, ctx) => {
    let finished = false;
    const first = answer().finally(() => { finished = true; });
    const manual = commands.get("link-connect").handler("", ctx);
    assert.equal(sockets.length, 1, "concurrent connection requests share the same socket");
    const [socket] = sockets;
    socket.open();
    await turn();
    assert.deepEqual(socket.frames.map(frame => frame.type), ["register"]);
    assert.equal(finished, false, "open is not ready to send the answer");
    welcome(socket);
    await manual;
    assert.equal(messages(socket).length, 1);
    receipt(socket, messages(socket)[0]);
    assert.equal((await first).details.outcomes[0].status, "submitted");
    const second = answer();
    await turn();
    assert.equal(sockets.length, 1, "a welcomed connection is reused");
    assert.equal(messages(socket).length, 2);
    receipt(socket, messages(socket)[1]);
    assert.equal((await second).details.outcomes[0].status, "submitted");
  });

  await child(async (answer) => {
    const pending = answer();
    const [socket] = sockets;
    socket.open();
    welcome(socket, null);
    assert.equal((await pending).details.outcomes[0].reason, "hub_unsupported", "legacy welcome is ready but cannot route modern replies");
    assert.equal(messages(socket).length, 0);
  });

  await child(async (answer, commands, ctx) => {
    const pending = answer();
    const [socket] = sockets;
    socket.open();
    await commands.get("link-disconnect").handler("", ctx);
    welcome(socket);
    assert.deepEqual(await pending, { status: "skipped", reason: "native_worker_disconnected" });
    assert.equal(sockets.length, 1);
    assert.equal(messages(socket).length, 0);
  });

  await child(async (answer, commands, ctx) => {
    const pending = answer();
    const [old] = sockets;
    old.open();
    await commands.get("link-name").handler("renamed@workers", ctx);
    assert.equal(old.readyState, 3, "a pending registration with the old preference is cancelled");
    assert.equal(sockets.length, 2);
    const current = sockets[1];
    current.open();
    assert.equal(current.frames[0].name, "renamed@workers");
    welcome(old);
    assert.equal(messages(old).length, 0);
    assert.deepEqual(await pending, { status: "skipped", reason: "native_worker_disconnected" });
    welcome(current, 2, "renamed-2@workers");
    const result = answer();
    await turn();
    assert.equal(sockets.length, 2, "use the replacement socket with its assigned name");
    receipt(current, messages(current)[0]);
    assert.equal((await result).details.outcomes[0].status, "submitted");
  });

  await child(async (answer) => {
    const pending = answer();
    const [socket] = sockets;
    socket.open();
    // The test transport leaves this registration unanswered and the hub port busy.
    assert.deepEqual(await pending, { status: "skipped", reason: "native_worker_disconnected" });
    assert.equal(socket.readyState, 3, "a connection that never gets welcome is terminated");
    assert.equal(hubAttempts.length, 1, "registration timeout uses the ordinary hub fallback");
    welcome(socket);
    assert.equal(messages(socket).length, 0);
  });
} finally { await rm(dir, { recursive: true, force: true }); }
