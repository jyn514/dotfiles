import type { ToolCall, ToolResultMessage } from "@earendil-works/pi-ai";
import type { ExtensionAPI, SessionEntry } from "@earendil-works/pi-coding-agent";
import { type Static, Type } from "typebox";

const CODEMODE = "codemode";
const RETRY = "codemode_retry";
const SOURCE = "codemodeRetrySource";
const ATTEMPT = "codemodeRetryAttempt";

type AttemptResult = Extract<SessionEntry, { type: "message" }> & { message: ToolResultMessage };

const parameters = Type.Object({
  attempt: Type.Integer({ minimum: 1, maximum: Number.MAX_SAFE_INTEGER, description: "Retry number shown by a failed codemode or codemode_retry result in this session, on any branch." }),
  edits: Type.Array(Type.Object({
    oldText: Type.String({ minLength: 1, description: "Literal text that occurs exactly once." }),
    newText: Type.String({ description: "Literal replacement text; may be empty." }),
  }), { description: "Apply in order before running. Use [] to rerun unchanged source." }),
  allowReplay: Type.Optional(Type.Boolean({
    description: "Required if the previous attempt made tool/model calls or its call record is incomplete. Set only after checking that rerunning from the beginning is appropriate.",
  })),
});

export default function codemodeRetry(pi: ExtensionAPI) {
  // Parallel results may get their hints before Pi appends any of them to the session.
  const issued = new Map<string, number>();
  function nextAttempt(session: { getSessionId(): string; getEntries(): SessionEntry[] }): number {
    const id = session.getSessionId();
    let last = issued.get(id) ?? 0;
    for (const entry of session.getEntries()) {
      if (!isFailedAttempt(entry)) continue;
      const attempt = attemptNumber(entry);
      if (attempt !== undefined && attempt > last) last = attempt;
    }
    const next = last + 1;
    issued.set(id, next);
    return next;
  }

  pi.on("tool_result", (event, ctx) => {
    if (event.toolName !== CODEMODE || !event.isError || typeof event.input.code !== "string") return;

    const code = event.input.code;
    const branch = ctx.sessionManager.getBranch();
    if (event.parentToolCallId !== undefined) {
      if (findCall(branch, event.parentToolCallId)?.name !== RETRY) return;
      // Nested call arguments may be omitted from history. Pass the effective source to the retry tool.
      return { details: { ...record(event.details), [SOURCE]: code } };
    }

    const call = findCall(branch, event.toolCallId);
    // Normally the assistant's tool call already stores the source. Save a separate copy only if a hook rewrote it.
    const savedSource = call?.arguments.code === code ? undefined : { [SOURCE]: code };
    const active = pi.getActiveTools();
    const enabled = active.includes(RETRY) && active.includes(CODEMODE) && pi.getAllTools().some(
      (tool) => tool.name === CODEMODE && tool.exposure === "direct",
    );
    if (!enabled) return savedSource ? { details: { ...record(event.details), ...savedSource } } : undefined;
    const attempt = nextAttempt(ctx.sessionManager);
    return {
      details: { ...record(event.details), ...savedSource, [ATTEMPT]: attempt },
      content: [...event.content, retryHint(attempt)],
    };
  });

  pi.registerTool({
    name: RETRY,
    label: "Retry codemode",
    description: "Patch an earlier failed codemode script and rerun it from the beginning without resending the full script. Earlier effects are not undone.",
    exposure: "model-only",
    prepareLoadout: ({ callable }) => ({ hiddenDeclarations: callable.some((tool) => tool.name === CODEMODE) ? [] : [RETRY] }),
    reachesTools: () => [CODEMODE],
    parameters,
    async execute(_toolCallId, { attempt, edits, allowReplay }, signal, onUpdate, ctx) {
      if (!ctx.tools.some((tool) => tool.name === CODEMODE)) {
        throw new Error("Retry requires an active codemode tool callable from extensions. Enable codemode and use a Pi build that supports nested codemode calls.");
      }

      const session = ctx.sessionManager;
      const entry = findFailedAttempt(session.getEntries(), attempt);
      const originalBranch = session.getBranch(entry.id);
      const source = record(entry.message.details)?.[SOURCE] ?? (entry.message.toolName === CODEMODE
        ? findCall(originalBranch, entry.message.toolCallId)?.arguments.code
        : undefined);
      if (typeof source !== "string") throw new Error(`No script source was saved for retry #${attempt}. No script ran.`);
      const code = applyEdits(source, edits);
      const currentBranch = new Set(session.getBranch().map(({ id }) => id));
      const otherBranch = !currentBranch.has(entry.id);
      const label = otherBranch
        ? originalBranch.findLast(({ id }) => !currentBranch.has(id) && session.getLabel(id))
        : undefined;
      const origin = otherBranch
        ? `Retry #${attempt} comes from another branch (${label ? JSON.stringify(session.getLabel(label.id)) : entry.timestamp}). The script runs on the current branch.`
        : undefined;
      const replay = replayWarning(entry.message);
      if (replay && !allowReplay) {
        throw new Error(`${origin ? `${origin} ` : ""}${replay} Retrying runs the whole script again; prior effects are not undone. Check for effects before rerunning, then set allowReplay: true to proceed.`);
      }

      const outcome = await ctx.executeTool(CODEMODE, { code }, { signal, onUpdate });
      const details = outcome.result.details;
      // Only a call that reached codemode's result hook becomes a new retry target. A validation or
      // permission error before execution has no effective script; retry the original instead.
      const retryAttempt = outcome.isError && typeof record(details)?.[SOURCE] === "string"
        ? nextAttempt(session)
        : undefined;
      // Pi counts the nested result's usage on the enclosing call.
      return {
        content: [
          ...(origin ? [{ type: "text" as const, text: origin }] : []),
          ...(replay ? [{ type: "text" as const, text: `Retry requested from the beginning. ${replay} Prior effects were not undone.` }] : []),
          ...outcome.result.content,
          ...(retryAttempt === undefined ? [] : [retryHint(retryAttempt)]),
        ],
        details: retryAttempt === undefined ? details : { ...record(details), [ATTEMPT]: retryAttempt },
        isError: outcome.isError,
      };
    },
  });
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function retryHint(attempt: number) {
  return { type: "text" as const, text: `Retry #${attempt} available. Call codemode_retry with attempt: ${attempt}.` };
}

function findCall(branch: readonly SessionEntry[], id: string): ToolCall | undefined {
  let found: ToolCall | undefined;
  for (const entry of branch) {
    if (entry.type !== "message" || entry.message.role !== "assistant") continue;
    for (const block of entry.message.content) {
      if (block.type !== "toolCall" || block.id !== id) continue;
      if (found) return undefined;
      found = block;
    }
  }
  return found;
}

function isFailedAttempt(entry: SessionEntry): entry is AttemptResult {
  return entry.type === "message" && entry.message.role === "toolResult" && entry.message.isError
    && (entry.message.toolName === CODEMODE || entry.message.toolName === RETRY);
}

function attemptNumber(entry: AttemptResult): number | undefined {
  const value = record(entry.message.details)?.[ATTEMPT];
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? value : undefined;
}

function findFailedAttempt(entries: readonly SessionEntry[], attempt: number): AttemptResult {
  const matches = entries.filter(isFailedAttempt).filter(entry => attemptNumber(entry) === attempt);
  if (matches.length !== 1) {
    throw new Error(`Retry #${attempt} does not identify a unique completed failure in this session. No script ran.`);
  }
  return matches[0];
}

function applyEdits(source: string, edits: Static<typeof parameters>["edits"]): string {
  let code = source;
  for (const [index, { oldText, newText }] of edits.entries()) {
    const start = oldText.length === 0 ? -1 : code.indexOf(oldText);
    if (start === -1 || code.indexOf(oldText, start + 1) !== -1) {
      throw new Error(`Edit ${index + 1}: oldText must occur exactly once after applying preceding edits. No script ran.`);
    }
    code = code.slice(0, start) + newText + code.slice(start + oldText.length);
  }
  return code;
}

function replayWarning(result: ToolResultMessage): string | undefined {
  const calls = record(result.details)?.calls;
  const seen: string[] = [];
  let incomplete = !Array.isArray(calls);
  if (Array.isArray(calls)) {
    for (const call of calls) {
      const item = record(call);
      if (typeof item?.name === "string" && typeof item.status === "string") seen.push(`${item.name} (${item.status})`);
      else incomplete = true;
    }
  }
  if (seen.length === 0) {
    // The session summary includes a retry's nested codemode wrapper; that is not itself a script call.
    for (const call of result.nestedCalls?.calls ?? []) {
      if (call.name !== CODEMODE) seen.push(`${call.name} (${call.status})`);
    }
  }
  // A retry's own codemode wrapper may exceed the nested argument size limit even if the script called nothing.
  if (seen.length === 0 && !incomplete) return undefined;
  incomplete ||= result.nestedCalls?.complete === false;
  const report = seen.length ? `Previous attempt called: ${seen.join(", ")}.` : "";
  return [report, incomplete ? "The previous attempt's call record is incomplete." : ""].filter(Boolean).join(" ");
}
