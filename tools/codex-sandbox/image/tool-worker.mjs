import { createServer } from "node:net";
import { mkdirSync, writeFileSync } from "node:fs";
import { stat } from "node:fs/promises";
import { isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import { createEditSuggestionsTool } from "./edit-suggestions-core.ts";

const startupStarted = performance.now();
const toolModule = process.env.CODEX_SANDBOX_PI_TOOL_MODULE ??
  "/opt/agent-pi/src/packages/coding-agent/dist/index.js";
let toolModulePromise;
function loadToolModule() {
  if (!toolModulePromise) {
    const started = performance.now();
    toolModulePromise = import(toolModule).then((module) => {
      if (process.env.CODEX_SANDBOX_TIMING) {
        process.stderr.write(`Sandbox service: agent/tool-module-import=${
          ((performance.now() - started) / 1000).toFixed(2)}s\n`);
      }
      return module;
    });
  }
  return toolModulePromise;
}

const socketPath = process.env.CODEX_SANDBOX_TOOL_SOCKET ?? "/tmp/codex-tool-worker.sock";
const maxRequestBytes = 8 * 1024 * 1024;

// Required even for non-shell tools: null is explicit unknown, not legacy fallback.
function parseCallModel(model) {
  if (model === null) return null;
  if (!model || typeof model !== "object" || Array.isArray(model) ||
      Object.keys(model).length !== 2 || !Object.hasOwn(model, "provider") ||
      !Object.hasOwn(model, "modelId") ||
      [model.provider, model.modelId].some(value =>
        typeof value !== "string" || value.length === 0 || /[\x00-\x1f\x7f-\x9f]/u.test(value))) {
    throw new Error("invalid call model");
  }
  return { provider: model.provider, modelId: model.modelId };
}

function parseCallSession(session) {
  if (session === null) return null;
  if (!session || typeof session !== "object" || Array.isArray(session) ||
      Object.keys(session).length !== 2 ||
      typeof session.id !== "string" || !session.id || /[\x00-\x1f\x7f-\x9f]/u.test(session.id) ||
      !(session.file === null || (typeof session.file === "string" &&
        session.file.startsWith("/") && !/[\x00-\x1f\x7f-\x9f]/u.test(session.file)))) {
    throw new Error("invalid call session");
  }
  return { id: session.id, file: session.file };
}

async function parseCallCwd(request) {
  // Existing host attachments omit cwd. Their calls retain the launch directory.
  if (!Object.hasOwn(request, "cwd")) return process.cwd();
  const cwd = request.cwd;
  if (typeof cwd !== "string" || !isAbsolute(cwd) || cwd.includes("\0")) {
    throw new Error("invalid call working directory");
  }
  if (!(await stat(cwd)).isDirectory()) throw new Error("call working directory is not a directory");
  return cwd;
}

function workerError(code, message, cause) {
  return Object.assign(new Error(message, { cause }), { code });
}

function parseWorkerEntry(value) {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).length !== 2 || typeof value.module !== "string" ||
      typeof value.export !== "string" || !value.export || value.export.includes("\0")) {
    throw workerError("INVALID_WORKER_ENTRY", "worker entry requires a file module URL and an export name");
  }
  try {
    const url = new URL(value.module);
    if (url.protocol !== "file:" || url.search || url.hash) throw new Error("not a local file module");
    fileURLToPath(url);
  } catch (error) {
    throw workerError("INVALID_WORKER_ENTRY", "worker entry module must be a local file URL without query or fragment", error);
  }
  return value;
}

async function runWorkerEntry(entry, params, context) {
  context.signal.throwIfAborted();
  let executionModule;
  try {
    executionModule = await import(entry.module);
  } catch (error) {
    throw workerError("WORKER_MODULE_LOAD_FAILED",
      `could not import worker module ${entry.module}: ${error instanceof Error ? error.message : String(error)}`, error);
  }
  if (!Object.hasOwn(executionModule, entry.export) || typeof executionModule[entry.export] !== "function") {
    throw workerError("WORKER_EXPORT_MISSING", `worker module ${entry.module} has no callable export ${entry.export}`);
  }
  context.signal.throwIfAborted();
  return executionModule[entry.export](params, context);
}

function send(socket, message) {
  if (!socket.destroyed) socket.write(`${JSON.stringify(message)}\n`);
}

const server = createServer((socket) => {
  const controller = new AbortController();
  let input = Buffer.alloc(0);
  let started = false;
  let settled = false;

  socket.on("close", () => {
    if (!settled) controller.abort();
  });
  socket.on("data", (chunk) => {
    if (started) {
      socket.destroy();
      return;
    }
    input = Buffer.concat([input, chunk]);
    if (input.length > maxRequestBytes) {
      started = true;
      send(socket, { kind: "error", message: "tool request is too large" });
      socket.end();
      return;
    }
    const newline = input.indexOf(10);
    if (newline < 0) return;
    if (newline !== input.length - 1) {
      started = true;
      send(socket, { kind: "error", message: "unexpected data after tool request" });
      socket.end();
      return;
    }
    started = true;
    void (async () => {
      let guarded;
      const reply = (frame) => {
        const boundary = guarded?.metadata();
        send(socket, { ...frame, ...(boundary ? { boundary } : {}) });
      };
      try {
        const request = JSON.parse(input.subarray(0, newline).toString("utf8"));
        if (!request || typeof request !== "object" ||
            typeof request.tool !== "string" || !request.params ||
            typeof request.params !== "object" || Array.isArray(request.params) ||
            Object.keys(request).some(key => !["tool", "params", "model", "session", "cwd", "id", "entry"].includes(key))) {
          throw new Error("invalid tool request");
        }
        const model = parseCallModel(request.model);
        const session = parseCallSession(request.session);
        const cwd = await parseCallCwd(request);
        // Each request owns its environment; never publish session state globally.
        const callEnv = (base) => {
          const env = { ...base, PI_CALL_MODEL: model?.modelId ?? "" };
          delete env.PI_SESSION_ID;
          delete env.PI_SESSION_FILE;
          if (session) {
            env.PI_SESSION_ID = session.id;
            if (session.file !== null) env.PI_SESSION_FILE = session.file;
          }
          return env;
        };
        let result;
        if (Object.hasOwn(request, "entry")) {
          const entry = parseWorkerEntry(request.entry);
          const { getAgentDir } = await loadToolModule();
          // Entry selection belongs to the host registration, not model params.
          // Keep request.tool intact for policy, diagnostics and legacy calls.
          result = await runWorkerEntry(entry, request.params, {
            cwd, agentDir: getAgentDir(), piModule: toolModule, model, session,
            signal: controller.signal,
            onUpdate: (partialResult) => send(socket, { kind: "update", result: partialResult }),
          });
        } else if (request.tool === "commit_boundary_checkpoint") {
          if (Object.keys(request.params).length !== 0) throw new Error("invalid checkpoint request");
          // Older host attachments still request captures. The feature is off;
          // acknowledge without creating a checkpoint or intercepting writes.
          result = { revision: null };
        } else if (request.tool === "user_bash") {
          const { createLocalBashOperations } = await loadToolModule();
          if (typeof request.params.command !== "string") throw new Error("invalid bash command");
          result = await createLocalBashOperations().exec(
            request.params.command, cwd, {
              env: callEnv(process.env),
              signal: controller.signal,
              timeout: request.params.timeout,
              onData: (data) => send(socket, { kind: "data", data: data.toString("base64") }),
            },
          );
        } else {
          const {
            createReadTool, createBashTool, createPowerShellTool, createEditTool,
            createWriteTool, createGrepTool, createFindTool, createLsTool,
            createEditToolDefinition, generateDiffString,
          } = await loadToolModule();
          const toolFactories = {
            read: createReadTool, bash: createBashTool, powershell: createPowerShellTool,
            edit: (cwd) => createEditSuggestionsTool({ createEditToolDefinition, generateDiffString }, cwd),
            write: createWriteTool, grep: createGrepTool,
            find: createFindTool, ls: createLsTool,
          };
          const spawnHook = context => ({
            ...context, env: callEnv(context.env),
          });
          if (!Object.hasOwn(toolFactories, request.tool)) {
            throw workerError("UNSUPPORTED_OPERATION", `unsupported guest operation: ${request.tool}; no worker entry was supplied`);
          }
          const shellOptions = request.tool === "bash" || request.tool === "powershell"
            ? { spawnHook } : undefined;
          const tool = guarded?.tool ?? toolFactories[request.tool](cwd, shellOptions);
          result = await tool.execute(
            request.id ?? "guest-tool", request.params, controller.signal,
            (partialResult) => send(socket, { kind: "update", result: partialResult }),
          );
        }
        reply({ kind: "result", result });
      } catch (error) {
        reply({ kind: "error", message: error instanceof Error ? error.message : String(error),
          ...(typeof error?.code === "string" ? { code: error.code } : {}) });
      } finally {
        settled = true;
        socket.end();
      }
    })();
  });
});

server.maxConnections = 32;
if (process.env.SANDBOX_WORK) mkdirSync(process.env.SANDBOX_WORK, { recursive: true });
server.listen(socketPath, () => {
  const readyPath = process.env.CODEX_SANDBOX_TOOL_READY;
  if (readyPath) writeFileSync(readyPath, "", { flag: "wx", mode: 0o600 });
  if (process.env.CODEX_SANDBOX_TIMING) {
    process.stderr.write(`Sandbox service: agent/tool-worker-ready=${
      ((performance.now() - startupStarted) / 1000).toFixed(2)}s\n`);
  }
});
process.on("SIGTERM", () => server.close());
process.on("SIGINT", () => server.close());
