#!/usr/bin/env node

import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, realpathSync } from "node:fs";
import { mkdtemp, open, readFile, rm, stat } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";

import { CodexClient } from "../../libexec/codex-client.mjs";
export { CodexClient };

const execute = promisify(execFile);

export async function loadPiPackage(env = process.env) {
  const candidates = env.PI_PACKAGE_DIR ? [env.PI_PACKAGE_DIR] : [
    join(env.HOME || homedir(), ".local/share/pi/node/node_modules/@earendil-works/pi-coding-agent"),
    "/opt/agent-pi/src/packages/coding-agent",
  ];
  const found = candidates.find(directory => existsSync(join(directory, "package.json")));
  if (!found) throw new Error("installed Pi SDK not found; set PI_PACKAGE_DIR to its package directory");
  const directory = realpathSync(found);
  const manifest = JSON.parse(await readFile(join(directory, "package.json"), "utf8"));
  const entry = manifest.exports?.["./session"]?.import;
  if (manifest.name !== "@earendil-works/pi-coding-agent" || typeof entry !== "string") {
    throw new Error("installed Pi SDK has no public ./session export; rebuild and install the updated Pi fork");
  }
  const sdk = await import(pathToFileURL(resolve(directory, entry)).href);
  if (typeof sdk.SessionManager?.open !== "function" || typeof sdk.convertToLlm !== "function" ||
      !Number.isInteger(sdk.CURRENT_SESSION_VERSION)) {
    throw new Error("installed Pi session SDK lacks SessionManager.open, convertToLlm, or CURRENT_SESSION_VERSION");
  }
  return { sdk, manifest, directory, installedDirectory: resolve(found) };
}

export async function loadPi(env = process.env) {
  return (await loadPiPackage(env)).sdk;
}

export async function resolveSessionSource(source, signal, env = process.env) {
  const path = resolve(source);
  try {
    await stat(path);
    return path;
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(source)) {
    throw new Error(`Pi session file not found: ${path}`);
  }
  const sdk = await loadPi(env);
  const matches = (await sdk.SessionManager.listAll(undefined, signal))
    .filter(session => session.id.toLowerCase() === source.toLowerCase());
  if (!matches.length) throw new Error(`Pi session ID not found: ${source}`);
  if (matches.length > 1) {
    throw new Error(`Pi session ID ${source} matches multiple files; pass a path:\n${matches.map(session => session.path).join("\n")}`);
  }
  return matches[0].path;
}

function textBlocks(content) {
  if (typeof content === "string") return [{ type: "text", text: content }];
  if (!Array.isArray(content) || content.some(block => block.type !== "text" || typeof block.text !== "string")) {
    throw new Error("only text content is supported; images and unknown content blocks cannot be imported");
  }
  return content;
}

export function convertMessages(messages) {
  const history = [];
  const display = [];
  const addDisplay = item => {
    const displayed = { id: `pi_item_${display.length}`, ...item };
    display.push(displayed);
    return displayed;
  };
  const calls = new Map();
  const resultIds = new Set(messages.filter(message => message.role === "toolResult").map(message => message.toolCallId));
  // Reserve source IDs before assigning replacements, including calls seen later.
  const reservedIds = new Set(messages.filter(message => message.role === "assistant" && Array.isArray(message.content))
    .flatMap(message => message.content.filter(block => block.type === "toolCall").map(block => block.id)));
  let nextCall = 0;
  let omittedReasoning = 0;
  let omittedWebSearch = 0;
  let omittedSystem = 0;
  let omittedToolCalls = 0;
  let visibility;
  for (const message of messages) {
    if (message.role === "system") {
      // Pi persists prompts (including compaction snapshots); Codex owns instructions.
      omittedSystem += 1;
    } else if (message.role === "user") {
      const content = textBlocks(message.content).map(block => ({ type: "input_text", text: block.text }));
      history.push({ type: "message", role: "user", content });
      addDisplay({ type: "UserMessage", content: content.map(block => ({ type: "text", text: block.text, text_elements: [] })) });
      const text = content.map(block => block.text).join("\n");
      if (visibility === undefined && text.trim()) visibility = text;
    } else if (message.role === "assistant") {
      if (!Array.isArray(message.content)) throw new Error("assistant content must be an array");
      let content = [];
      const flush = () => {
        if (content.length) {
          history.push({ type: "message", role: "assistant", content });
          addDisplay({ type: "AgentMessage", content: content.map(block => ({ type: "Text", text: block.text })) });
        }
        content = [];
      };
      for (const block of message.content) {
        if (block.type === "text" && typeof block.text === "string") {
          content.push({ type: "output_text", text: block.text });
        } else if (block.type === "thinking") {
          omittedReasoning += 1;
        } else if (block.type === "webSearch") {
          // This records a provider operation, not a local call with a tool result.
          omittedWebSearch += 1;
        } else if (block.type === "toolCall") {
          if (typeof block.id !== "string" || !block.id || calls.has(block.id)) {
            throw new Error(`invalid or duplicate tool-call ID: ${block.id}`);
          }
          if (typeof block.name !== "string" || !block.name || !block.arguments ||
              typeof block.arguments !== "object" || Array.isArray(block.arguments)) {
            throw new Error(`invalid tool call: ${block.id}`);
          }
          if ((message.stopReason === "error" || message.stopReason === "aborted") && !resultIds.has(block.id)) {
            // Pi can persist a call from an interrupted response without a result.
            // Keep its ID for duplicate detection, but emit neither a call nor a fabricated result.
            calls.set(block.id, null);
            omittedToolCalls += 1;
            continue;
          }
          flush();
          let id = block.id;
          if (id.length > 64) {
            do { id = `pi_import_${++nextCall}`; } while (reservedIds.has(id));
            reservedIds.add(id);
          }
          const displayed = addDisplay({ type: "DynamicToolCall", tool: block.name,
            arguments: block.arguments, status: "in_progress" });
          calls.set(block.id, { name: block.name, id, displayed, completed: false });
          history.push({ type: "function_call", call_id: id, name: block.name,
            arguments: JSON.stringify(block.arguments) });
        } else {
          throw new Error(`unsupported assistant content: ${block.type}`);
        }
      }
      flush();
    } else if (message.role === "toolResult") {
      const call = calls.get(message.toolCallId);
      if (!call || call.completed || call.name !== message.toolName) {
        throw new Error(`unmatched, duplicate, or misnamed tool result: ${message.toolCallId}`);
      }
      const text = textBlocks(message.content).map(block => block.text).join("\n");
      history.push({ type: "function_call_output", call_id: call.id,
        output: message.isError ? JSON.stringify({ isError: true, content: text }) : text });
      Object.assign(call.displayed, { status: message.isError ? "failed" : "completed",
        success: !message.isError, content_items: [{ type: "inputText", text }] });
      call.completed = true;
    } else {
      throw new Error(`unsupported message role: ${message.role}`);
    }
  }
  for (const [id, call] of calls) {
    if (call && !call.completed) throw new Error(`tool call has no result: ${id}`);
  }
  if (visibility === undefined) throw new Error("selected context has no user text for Codex's resume picker");
  return { history, display, visibility, omittedReasoning, omittedWebSearch, omittedSystem, omittedToolCalls };
}

export async function readSession(source, cwdOverride, signal, env = process.env) {
  const sdk = await loadPi(env);
  const temporary = await mkdtemp(join(tmpdir(), "pi-to-codex-"));
  let failure;
  try {
    const copy = join(temporary, "session.jsonl");
    await execute("cp", [resolve(source), copy], { signal });
    await execute("cmp", [resolve(source), copy], { signal });
    const entries = (await readFile(copy, "utf8")).split("\n").filter(line => line.trim()).map((line, index) => {
      try { return JSON.parse(line); }
      catch { throw new Error(`invalid JSON in source snapshot at line ${index + 1}`); }
    });
    const header = entries[0];
    if (header?.type !== "session" || !Number.isInteger(header.version) ||
        header.version < 1 || header.version > sdk.CURRENT_SESSION_VERSION) {
      throw new Error("source must start with a supported Pi session header");
    }
    // Opening an older session can rewrite it. Only the private snapshot is writable.
    const manager = sdk.SessionManager.open(copy);
    const cwd = resolve(cwdOverride ?? manager.getCwd());
    if (!(await stat(cwd)).isDirectory()) throw new Error(`destination cwd is not a directory: ${cwd}`);
    return { ...convertMessages(sdk.convertToLlm(manager.buildSessionContext().messages)), cwd };
  } catch (error) { failure = error; throw error; }
  finally {
    try { await rm(temporary, { recursive: true, force: true }); }
    catch (cleanup) {
      if (failure) failure.message += `; snapshot cleanup: ${cleanup.message}`;
      else throw cleanup;
    }
  }
}


async function withClient(work, signal, env, cwd) {
  const client = new CodexClient({ signal, env, cwd });
  let failure;
  try {
    await client.initialize();
    return await work(client);
  } catch (error) { failure = error; throw error; }
  finally {
    try { await client.close(); }
    catch (cleanup) {
      if (failure) failure.message += `; cleanup: ${cleanup.message}`;
      else throw cleanup;
    }
  }
}

function displayEvents(threadId, items) {
  const events = [];
  let turnId;
  const complete = () => {
    if (turnId) events.push({ type: "task_complete", turn_id: turnId, last_agent_message: null });
  };
  for (const item of items) {
    if (!turnId || item.type === "UserMessage") {
      complete();
      turnId = randomUUID();
      events.push({ type: "task_started", turn_id: turnId, model_context_window: null });
    }
    events.push({ type: "item_completed", thread_id: threadId, turn_id: turnId, item, completed_at_ms: 0 });
  }
  complete();
  return events;
}

export async function appendDisplayHistory(thread, context) {
  if (typeof thread.path !== "string" || typeof thread.id !== "string") {
    throw new Error("Codex did not return a persisted thread path and ID");
  }
  const file = await open(thread.path, "r+");
  try {
    const before = await file.stat({ bigint: true });
    const bytes = await file.readFile();
    if (!bytes.length || bytes.at(-1) !== 10) throw new Error("Codex rollout is empty or incomplete");
    const records = bytes.toString("utf8").trimEnd().split("\n").map(line => JSON.parse(line));
    const meta = records[0];
    if (meta.type !== "session_meta" || meta.payload?.id !== thread.id || meta.payload?.history_mode !== "paginated") {
      throw new Error("unsupported Codex rollout header; visibility update was not written");
    }
    let ordinal = -1;
    for (const record of records) {
      if (!Number.isSafeInteger(record.ordinal) || record.ordinal <= ordinal) {
        throw new Error("unsupported Codex rollout ordinals; visibility update was not written");
      }
      ordinal = record.ordinal;
    }
    const after = await file.stat({ bigint: true });
    if (after.size !== before.size || after.mtimeNs !== before.mtimeNs) {
      throw new Error("new Codex rollout changed before the visibility update");
    }
    // Paginated UI history reads canonical items; response_items are model context only.
    // The legacy user event separately supplies the picker's has_user_event metadata.
    const events = [{ type: "user_message", message: context.visibility, images: [], local_images: [], text_elements: [] },
      ...displayEvents(thread.id, context.display)];
    if (!Number.isSafeInteger(ordinal + events.length)) throw new Error("Codex rollout ordinal overflow");
    const timestamp = new Date().toISOString();
    const addition = Buffer.from(events.map(payload => JSON.stringify({ type: "event_msg", timestamp,
      ordinal: ++ordinal, payload }) + "\n").join(""));
    // readFile left the descriptor at EOF; writeFile completes partial writes.
    await file.writeFile(addition);
    await file.sync();
  } finally { await file.close(); }
}

async function visible(client, id) {
  let cursor = null;
  const seen = new Set();
  do {
    const page = await client.request("thread/list", { modelProviders: [], useStateDbOnly: true, limit: 100, cursor });
    if (!Array.isArray(page?.data)) throw new Error("Codex returned an invalid thread list");
    if (page.data.some(thread => thread.id === id)) return true;
    cursor = page.nextCursor;
    if (cursor !== null && cursor !== undefined && (typeof cursor !== "string" || !cursor || seen.has(cursor))) {
      throw new Error("Codex returned an invalid thread-list cursor");
    }
    seen.add(cursor);
  } while (cursor);
  return false;
}

// Validate the real profile, source and cwd without starting Codex. This lets
// the CLI check compatibility between input preparation and publication.
export async function prepareSession(source, { cwd, signal, report = console.error, env = process.env,
  python = "python3" } = {}) {
  const profilePath = join(env.CODEX_HOME || join(env.HOME || homedir(), ".codex"), "dotfiles.config.toml");
  // app-server rejects --profile. Its thread API accepts configuration overrides.
  const { stdout } = await execute(python, [join(dirname(fileURLToPath(import.meta.url)), "read-profile.py"),
    profilePath], { signal, env });
  const config = JSON.parse(stdout);
  source = await resolveSessionSource(source, signal, env);
  report(`Reading selected Pi context from ${source}...`);
  const context = await readSession(source, cwd, signal, env);
  signal?.throwIfAborted();
  if (context.omittedSystem) report(`Omitting ${context.omittedSystem} Pi system message(s); using Codex instructions.`);
  if (context.omittedReasoning) report(`Omitting ${context.omittedReasoning} provider-specific reasoning block(s).`);
  if (context.omittedWebSearch) {
    const noun = context.omittedWebSearch === 1 ? "record" : "records";
    report(`Omitting ${context.omittedWebSearch} provider web search ${noun}; keeping surrounding assistant text.`);
  }
  if (context.omittedToolCalls) {
    const noun = context.omittedToolCalls === 1 ? "tool call" : "tool calls";
    report(`Omitting ${context.omittedToolCalls} ${noun} without results from interrupted Pi responses.`);
  }
  return { context, config };
}

// Publish an already-validated snapshot using owned Codex clients. This is the
// effect boundary: callers must complete any preflight before entering it.
// childCwd overrides app-server startup cwd; leaving it unset preserves the
// caller's cwd independently of the imported thread's context.cwd.
export async function publishSession({ context, config }, { signal, report = console.error, env = process.env, childCwd } = {}) {
  report(`Importing into Codex in ${context.cwd}...`);
  let thread;
  let attempted = false;
  try {
    await withClient(async client => {
      attempted = true;
      const result = await client.request("thread/resume", { threadId: randomUUID(), history: context.history,
        cwd: context.cwd, config, excludeTurns: true });
      thread = result.thread;
    }, signal, env, childCwd);
    // The fresh ID has not been published. Its sole writer must exit before
    // appending native display history and the picker's visibility event.
    signal?.throwIfAborted();
    await appendDisplayHistory(thread, context);
    await withClient(async client => {
      await client.request("thread/resume", { threadId: thread.id, config, excludeTurns: true });
      // Codex can defer resume-derived picker metadata until an append or
      // explicit metadata update. Naming this owned thread commits its
      // reconstructed preview without adding model-context messages or running a turn.
      const name = Array.from(context.visibility.trim().replace(/\s+/g, " ")).slice(0, 80).join("");
      await client.request("thread/name/set", { threadId: thread.id, name });
    }, signal, env, childCwd);
    // Verify persistence from another process, not the resumed writer's live state.
    await withClient(async client => {
      if (!(await visible(client, thread.id))) throw new Error("imported thread is absent from Codex's resume index");
      const result = await client.request("thread/read", { threadId: thread.id, includeTurns: true });
      const items = result.thread?.turns?.flatMap(turn => turn.items);
      if (!items || items.length !== context.display.length ||
          items.some((item, index) => item.id !== context.display[index].id)) {
        throw new Error("imported UI history does not match the selected Pi context");
      }
    }, signal, env, childCwd);
    return { id: thread.id, items: context.history.length };
  } catch (error) {
    if (thread?.id) error.message += `; thread ${thread.id} may be partially imported; inspect it before retrying`;
    else if (attempted) error.message += "; injection may have created a thread; inspect recent Codex sessions before retrying";
    throw error;
  }
}

// Low-level, preflight-free import for explicit isolated environments and tests.
// The CLI checks compatibility between preparation and publication instead.
export async function importSession(source, options = {}) {
  return publishSession(await prepareSession(source, options), options);
}
