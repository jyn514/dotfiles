// Load explicitly with pi -e ./config/pi-agent/pi-extensions/responses-prefix-debug.ts.
// /responses-prefix-debug watches OpenAI Responses for a prefix mismatch on fresh reasoning.
// Arms on OpenAI Responses session start and reload. Stops after the first matching rejection.
// Use /responses-prefix-debug off to cancel, or run it without arguments to re-arm.
// Only the comparison and OpenAI HTTP request IDs are saved as a custom entry.
import { getSystemMessageText, renderSystemMessageUpdate, type SystemMessage } from "@earendil-works/pi-ai";
import type { ContextWithSystemEvent, ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { channel } from "node:diagnostics_channel";
import { isDeepStrictEqual } from "node:util";

type JsonObject = Record<string, unknown>;
type Request = JsonObject & { input: JsonObject[] };
interface ResponseTrace {
  done: Map<number, JsonObject>;
  output: JsonObject[];
  rejected: Set<string>;
  completed: boolean;
}

interface SystemSource {
  update: string;
  prompt: string;
  sections: [name: string, value: string | null][];
  timestamp: number;
  index: number;
  entryId?: string;
}

interface Projection {
  contextBefore?: SystemSource[];
  contextAfter?: SystemSource[];
  initialPayload?: { index: number; item: JsonObject }[];
}

interface Exchange {
  provider: string;
  model: string;
  request: Request;
  http?: { requestId: string; body?: Request };
  response: ResponseTrace;
  projection: Projection;
  historyAtSend: SystemSource[];
  leafAtSend: string | null;
  midConversationSystemMessages: boolean | null;
}

const ENTRY = "responses-prefix-debug";
const MAX_BODY_BYTES = 16 * 1024 * 1024;

interface HttpRequest {
  origin: string | URL;
  path: string;
  method: string;
  headers: string[];
}

function header(headers: readonly (string | Buffer)[], name: string): string | undefined {
  for (let i = 0; i + 1 < headers.length; i += 2) {
    if (String(headers[i]).toLowerCase() === name) return String(headers[i + 1]);
  }
}

// Match Node's sent body chunks to Pi's response hook by the server-assigned request ID.
function observeHttp(sessionId: string, receive: (requestId: string, body: Buffer | undefined) => void): () => void {
  const pending = new WeakMap<HttpRequest, { chunks: Buffer[]; size: number; sent: boolean }>();
  const subscriptions: (() => void)[] = [];
  function subscribe<T>(name: string, handler: (event: T) => void) {
    const source = channel(`undici:request:${name}`);
    // Diagnostics subscribers run inside the transport and must not throw.
    const listener = (event: unknown) => { try { handler(event as T); } catch {} };
    source.subscribe(listener);
    subscriptions.push(() => source.unsubscribe(listener));
  }
  subscribe<{ request: HttpRequest }>("create", ({ request }) => {
    if (String(request.origin) !== "https://api.openai.com" || request.method !== "POST" ||
      request.path.split("?", 1)[0] !== "/v1/responses" || header(request.headers, "x-client-request-id") !== sessionId) return;
    pending.set(request, { chunks: [], size: 0, sent: false });
  });
  subscribe<{ request: HttpRequest; chunk: Uint8Array | string }>("bodyChunkSent", ({ request, chunk }) => {
    const trace = pending.get(request);
    if (!trace || trace.size > MAX_BODY_BYTES) return;
    trace.size += typeof chunk === "string" ? Buffer.byteLength(chunk) : chunk.byteLength;
    if (trace.size <= MAX_BODY_BYTES) trace.chunks.push(Buffer.from(chunk));
    else trace.chunks = [];
  });
  subscribe<{ request: HttpRequest }>("bodySent", ({ request }) => {
    const trace = pending.get(request);
    if (trace) trace.sent = true;
  });
  subscribe<{ request: HttpRequest; response: { headers: (string | Buffer)[] } }>("headers", ({ request, response }) => {
    const trace = pending.get(request);
    if (!trace) return;
    pending.delete(request);
    const requestId = header(response.headers, "x-request-id");
    if (requestId) receive(requestId, trace.sent && trace.size > 0 && trace.size <= MAX_BODY_BYTES
      ? Buffer.concat(trace.chunks, trace.size) : undefined);
  });
  subscribe<{ request: HttpRequest }>("error", ({ request }) => pending.delete(request));
  return () => { for (const unsubscribe of subscriptions) unsubscribe(); };
}

function object(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function objects(value: unknown): value is JsonObject[] {
  return Array.isArray(value) && value.every(object);
}

function traceResponse(trace: ResponseTrace, data: unknown): void {
  if (!object(data)) return;
  if (data.type === "response.output_item.done" && typeof data.output_index === "number" && object(data.item)) {
    trace.done.set(data.output_index, structuredClone(data.item));
    return;
  }
  if (!["response.completed", "response.incomplete", "response.failed", "response.done"].includes(String(data.type)) ||
    !object(data.response)) return;
  trace.completed = true;
  if (objects(data.response.output) && data.response.output.length > 0) {
    trace.output = structuredClone(data.response.output);
  }
  if (!objects(data.response.input_transformations)) return;
  for (const item of data.response.input_transformations) {
    if (item.type === "reasoning" && item.action === "removed" && item.reason === "prefix_mismatch" &&
      typeof item.id === "string") trace.rejected.add(item.id);
  }
}

function changedKeys(a: JsonObject, b: JsonObject): string[] {
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].filter((key) => !isDeepStrictEqual(a[key], b[key]));
}

function describeItem(item: JsonObject | undefined) {
  return item ? {
    type: typeof item.type === "string" ? item.type : undefined,
    role: typeof item.role === "string" ? item.role : undefined,
  } : null;
}

function comparePrefix(expected: readonly (JsonObject | undefined)[], actual: readonly JsonObject[], replayIndex: number) {
  let unchanged = 0;
  while (unchanged < expected.length && unchanged < replayIndex &&
    isDeepStrictEqual(expected[unchanged], actual[unchanged])) unchanged++;
  const before = expected[unchanged];
  const after = unchanged < replayIndex ? actual[unchanged] : undefined;
  return {
    expectedCount: expected.length,
    actualCount: replayIndex,
    unchanged,
    firstDifference: unchanged === expected.length && unchanged === replayIndex ? null : {
      index: unchanged,
      before: describeItem(before),
      after: describeItem(after),
      changedFields: before && after ? changedKeys(before, after) : [],
      expectedItemElsewhereAt: before
        ? actual.findIndex((item, index) => index !== unchanged && isDeepStrictEqual(before, item))
        : -1,
    },
  };
}

function systemSource(message: SystemMessage, index: number, entryId?: string): SystemSource {
  return {
    update: renderSystemMessageUpdate(message),
    prompt: getSystemMessageText(message),
    sections: Object.entries(message.sections ?? {}),
    timestamp: message.timestamp,
    index,
    entryId,
  };
}

function savedSystems(ctx: ExtensionContext): SystemSource[] {
  return ctx.sessionManager.getBranch().flatMap((entry, index) =>
    entry.type === "message" && entry.message.role === "system"
      ? [systemSource(entry.message, index, entry.id)]
      : []);
}

function instructionItems(input: JsonObject[]) {
  return input.flatMap((item, index) => item.role === "developer" || item.role === "system" ? [{ item, index }] : []);
}

function instructionText(item: JsonObject): string | undefined {
  if (typeof item.content === "string") return item.content;
  if (!objects(item.content) || item.content.some((part) => part.type !== "input_text" || typeof part.text !== "string")) return;
  return item.content.map((part) => part.text).join("\n\n");
}

function describeOrigin(item: JsonObject, exchange: Exchange, historyAtReport: SystemSource[]) {
  const text = instructionText(item);
  function matches(sources: SystemSource[] | undefined) {
    if (!sources) return null;
    if (!text) return [];
    return sources.flatMap(({ update, prompt, index, entryId, sections, timestamp }) => {
      const matchingSections = sections.flatMap(([name, value]) => value && text.includes(value) ? [name] : []);
      const match = text === update ? "exact-update"
        : text === prompt ? "exact-prompt"
        : update.length > 0 && text.startsWith(`${update}\n\n`) ? "update-with-suffix"
        : matchingSections.length > 0 ? "contains-section-value"
        : undefined;
      return match ? [{ index, entryId, timestamp, match,
        sections: match === "contains-section-value" ? matchingSections : sections.map(([name]) => name),
      }] : [];
    });
  }
  return {
    initialPayloadAt: exchange.projection.initialPayload?.filter(({ item: candidate }) =>
      isDeepStrictEqual(candidate, item)).map(({ index }) => index) ?? null,
    initialPayloadSameTextAt: exchange.projection.initialPayload?.filter(({ item: candidate }) =>
      text !== undefined && instructionText(candidate) === text).map(({ index }) => index) ?? null,
    finalPayloadAt: instructionItems(exchange.request.input).filter(({ item: candidate }) =>
      isDeepStrictEqual(candidate, item)).map(({ index }) => index),
    contextBefore: matches(exchange.projection.contextBefore),
    contextAfter: matches(exchange.projection.contextAfter),
    historyAtSend: matches(exchange.historyAtSend),
    historyAtReport: matches(historyAtReport),
  };
}

function compare(previous: Exchange, current: Exchange, ctx: ExtensionContext) {
  const { response } = previous;
  const next = current.response;
  if (!next.completed || next.rejected.size === 0) return;

  const orderedOutput = new Map(response.done);
  for (const [index, item] of response.output.entries()) orderedOutput.set(index, item);
  const output = [...orderedOutput.entries()].sort(([a], [b]) => a - b);
  const freshRejections = new Set(output.flatMap(([, item]) =>
    item.type === "reasoning" && typeof item.id === "string" && next.rejected.has(item.id) &&
    !response.rejected.has(item.id) ? [item.id] : []));
  if (freshRejections.size === 0) return;

  const firstHttp = previous.http;
  const secondHttp = current.http;
  function describeHttp(exchange: Exchange) {
    return {
      requestId: exchange.http?.requestId ?? null,
      bodyCaptured: exchange.http?.body !== undefined,
      changedFieldsFromHook: exchange.http?.body ? changedKeys(exchange.request, exchange.http.body) : null,
    };
  }
  const transport = {
    comparedAt: firstHttp?.body && secondHttp?.body ? "http-body" : "payload-hook",
    first: describeHttp(previous),
    second: describeHttp(current),
  };
  if (firstHttp?.body && secondHttp?.body) {
    previous = { ...previous, request: firstHttp.body };
    current = { ...current, request: secondHttp.body };
  }
  const { input: before, ...beforeOptions } = previous.request;
  const { input: after, ...afterOptions } = current.request;
  const replayById = new Map(after.map((item, index) => [item.id, { item, index }]));
  const historyAtReport = savedSystems(ctx);
  function changedInstructions(source: Exchange, other: Exchange) {
    const otherInstructions = instructionItems(other.request.input);
    // Pair equal items one-to-one so an extra occurrence of an instruction is visible.
    return instructionItems(source.request.input).flatMap(({ item, index }) => {
      const match = otherInstructions.findIndex(({ item: candidate }) => isDeepStrictEqual(candidate, item));
      if (match >= 0) {
        otherInstructions.splice(match, 1);
        return [];
      }
      return [{ index, ...describeItem(item),
        source: describeOrigin(item, source, historyAtReport),
        other: describeOrigin(item, other, historyAtReport),
      }];
    });
  }
  const expectedPrefix: (JsonObject | undefined)[] = [...before];
  // Unobserved output positions leave holes. Do not treat them as an unchanged prefix.
  return {
    firstInputCount: before.length,
    secondInputCount: after.length,
    changedOptions: changedKeys(beforeOptions, afterOptions),
    transport,
    provenance: {
      provider: previous.provider,
      model: previous.model,
      firstLeafAtSend: previous.leafAtSend,
      secondLeafAtSend: current.leafAtSend,
      midConversationSystemMessages: [previous.midConversationSystemMessages, current.midConversationSystemMessages],
      instructionsOnlyInFirst: changedInstructions(previous, current),
      instructionsOnlyInSecond: changedInstructions(current, previous),
    },
    firstTerminalEventSeen: response.completed,
    firstResponseOutput: output.map(([outputIndex, item]) => {
      const replay = typeof item.id === "string" ? replayById.get(item.id) : undefined;
      const freshRejection = typeof item.id === "string" && freshRejections.has(item.id);
      expectedPrefix.length = before.length + outputIndex;
      const prefixBeforeReplay = freshRejection && replay
        ? comparePrefix(expectedPrefix, after, replay.index)
        : undefined;
      const difference = prefixBeforeReplay?.firstDifference;
      const expected = difference ? expectedPrefix[difference.index] : undefined;
      const actual = difference && replay && difference.index < replay.index ? after[difference.index] : undefined;
      const instructionAtDifference = [expected, actual].map((candidate) =>
        candidate && (candidate.role === "system" || candidate.role === "developer") ? {
          first: describeOrigin(candidate, previous, historyAtReport),
          second: describeOrigin(candidate, current, historyAtReport),
        } : null);
      expectedPrefix.push(item);
      return {
        outputIndex,
        ...describeItem(item),
        replayIndex: replay?.index ?? null,
        changedFields: replay ? changedKeys(item, replay.item) : [],
        freshRejection,
        prefixBeforeReplay,
        instructionAtDifference: instructionAtDifference.some(Boolean) ? instructionAtDifference : undefined,
      };
    }),
    firstPrefixMismatchCount: response.rejected.size,
    secondPrefixMismatchCount: next.rejected.size,
    freshRejectionCount: freshRejections.size,
  };
}

// Explicit loading registers both observers together; other extensions may run before or after them.
export default function responsesPrefixDebug(pi: ExtensionAPI): void {
  const registerLateObservers = registerPrefixObservers(pi);
  registerLateObservers();
}

function registerPrefixObservers(pi: ExtensionAPI): () => void {
  let capture: { previous?: Exchange; current?: Exchange; pending: Projection } | undefined;
  let stopHttp: (() => void) | undefined;
  const httpBodies = new Map<string, Buffer>();
  function stop() {
    stopHttp?.();
    stopHttp = undefined;
    httpBodies.clear();
    capture = undefined;
  }
  const contextObserver = (stage: "contextBefore" | "contextAfter") => ({ messages }: ContextWithSystemEvent) => {
    if (!capture) return;
    if (stage === "contextBefore") capture.pending = {};
    capture.pending[stage] = messages.flatMap((message, index) =>
      message.role === "system" ? [systemSource(message, index)] : []);
  };
  pi.on("context_with_system", contextObserver("contextBefore"));
  pi.on("before_provider_request", ({ payload }, ctx) => {
    if (!capture || ctx.model?.api !== "openai-responses" || !object(payload) || !objects(payload.input)) return;
    capture.pending.initialPayload = structuredClone(instructionItems(payload.input));
  });
  function arm(ctx: ExtensionContext) {
    stop();
    capture = { pending: {} };
    stopHttp = observeHttp(ctx.sessionManager.getSessionId(), (requestId, body) => {
      if (!capture?.current || !body) return;
      // A retry or cache warm may finish without a corresponding Pi response hook.
      if (httpBodies.size >= 2) httpBodies.clear();
      httpBodies.set(requestId, body);
    });
    ctx.ui.setStatus(ENTRY, "Responses diff: waiting for fresh rejection");
  }
  pi.on("session_start", (_event, ctx) => {
    if (ctx.model?.api === "openai-responses") arm(ctx);
  });
  pi.registerCommand(ENTRY, {
    description: "Capture the next prefix mismatch on fresh OpenAI Responses reasoning",
    handler: async (args, ctx) => {
      if (args === "off") {
        stop();
        ctx.ui.setStatus(ENTRY, undefined);
        return;
      }
      if (args || !ctx.isIdle() || ctx.model?.api !== "openai-responses") {
        ctx.ui.notify("Run /responses-prefix-debug while idle on OpenAI Responses; use off to cancel.", "warning");
        return;
      }
      arm(ctx);
      ctx.ui.notify("Watching for a fresh reasoning rejection. Work normally; only the comparison and OpenAI request IDs are saved.", "info");
    },
  });

  pi.on("after_provider_response", (event, ctx) => {
    const current = capture?.current;
    if (!current || ctx.model?.api !== "openai-responses" || current.provider !== "openai") return;
    const requestId = event.headers["x-request-id"];
    if (!requestId) return;
    current.http = { requestId };
    const bytes = httpBodies.get(requestId);
    httpBodies.clear();
    if (!bytes) return;
    let decoded: unknown;
    try { decoded = JSON.parse(bytes.toString("utf8")); } catch { return; }
    if (object(decoded) && objects(decoded.input)) current.http.body = { ...decoded, input: decoded.input };
  });
  pi.on("provider_stream_event", (event) => {
    const current = capture?.current;
    if (event.api === "openai-responses" && current && event.provider === current.provider &&
      event.model === current.model) traceResponse(current.response, event.data);
  });
  function finish(ctx: ExtensionContext) {
    if (!capture?.previous || !capture.current) return;
    const { previous, current } = capture;
    if (previous.provider !== current.provider || previous.model !== current.model) return;
    const result = compare(previous, current, ctx);
    if (!result) return;
    stop();
    pi.appendEntry(ENTRY, { trigger: "fresh-prefix-mismatch", traceVersion: 3, ...result });
    ctx.ui.setStatus(ENTRY, undefined);
    ctx.ui.notify(`Responses diff saved: ${result.freshRejectionCount} fresh reasoning item(s) rejected.`, "info");
  }
  pi.on("turn_end", (_event, ctx) => finish(ctx));
  pi.on("agent_end", (_event, ctx) => finish(ctx));
  pi.on("session_tree", (_event, ctx) => {
    stop();
    ctx.ui.setStatus(ENTRY, undefined);
  });
  pi.on("session_shutdown", stop);
  return () => {
    pi.on("context_with_system", contextObserver("contextAfter"));
    pi.on("before_provider_request", ({ payload }, ctx) => {
      if (!capture) return;
      httpBodies.clear();
      const model = ctx.model;
      if (model?.api !== "openai-responses" || !object(payload) || !objects(payload.input)) {
        // Do not match requests across a gap in the capture.
        capture = { pending: {} };
        return;
      }
      capture.previous = capture.current;
      const compat = model.compat && Object.getOwnPropertyDescriptor(model.compat, "supportsMidConvoSystemMessages")?.value;
      // Match JSON serialization: absent properties and undefined are equivalent here.
      const request = JSON.parse(JSON.stringify(payload)) as Request;
      capture.current = {
        provider: model.provider,
        model: model.id,
        request,
        response: { done: new Map(), output: [], rejected: new Set(), completed: false },
        projection: capture.pending,
        historyAtSend: savedSystems(ctx),
        leafAtSend: ctx.sessionManager.getLeafId(),
        midConversationSystemMessages: typeof compat === "boolean" ? compat : null,
      };
      capture.pending = {};
    });
  };
}
