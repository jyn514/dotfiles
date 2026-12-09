/** A real public-SDK AgentSession and the shipped RPC loop; only model I/O is faux.
 * Accepts the extension manager's CLI-shaped argv, not a replacement production API.
 */
import { appendFileSync, existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { getCurrentSystemPrompt, getCurrentTools } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { setTimeout as delay } from "node:timers/promises";
import { CHILD_BUILTIN_EXTENSION_NAMES } from "../core.ts";
import { fauxAssistantMessage, fauxProvider, fauxToolCall, type FauxResponseFactory } from "@earendil-works/pi-ai/providers/faux";
import { providerCallsFile } from "./held-tool-extension.ts";
import { CONTINUATION_MESSAGE } from "../handoff.ts";
import {
  createAgentSessionFromServices,
  createAgentSessionRuntime,
  createAgentSessionServices,
  type CreateAgentSessionRuntimeFactory,
  type InlineExtension,
  ModelRuntime,
  runRpcMode,
  SessionManager,
  SettingsManager,
} from "@earendil-works/pi-coding-agent";

const root = process.env.PI_TEST_OWNED_ROOT;
if (!root || !process.env.PI_TEST_CORE_TSCONFIG) throw new Error("Use the isolated source-test bootstrap");
const isOwned = (path: string) => {
  const rel = relative(realpathSync(root), realpathSync(path));
  return rel === "" || (rel !== ".." && !rel.startsWith("../") && !rel.startsWith("/"));
};
if (!isOwned(process.cwd()) || !isOwned(process.env.HOME!)) throw new Error("Fixture cwd and HOME must be disposable");
const argv = process.argv.slice(2);
const option = (name: string) => { const i = argv.indexOf(name); return i < 0 ? undefined : argv[i + 1]; };
const sessionFile = option("--session");
if (sessionFile && !isOwned(dirname(resolve(sessionFile)))) throw new Error("Session file must be disposable");
const extensions = argv.flatMap((arg, i) => arg === "--extension"
  ? [argv[i + 1].startsWith("builtin:") ? argv[i + 1] : resolve(argv[i + 1])] : []);
const skills = argv.flatMap((arg, i) => arg === "--skill" ? [resolve(argv[i + 1])] : []);
const agentDir = join(process.env.HOME!, ".pi/agent");
mkdirSync(agentDir, { recursive: true });
// Optional multi-model faux catalog exercises real model selection without provider I/O.
const modelCatalog = process.env.PI_TEST_MODEL_CATALOG ? JSON.parse(process.env.PI_TEST_MODEL_CATALOG) : undefined;
const faux = fauxProvider(modelCatalog);
function messageText(message: { content: unknown } | undefined): string {
  if (typeof message?.content === "string") return message.content;
  return Array.isArray(message?.content) ? message.content.filter(part => part.type === "text").map(part => part.text).join("\n") : "";
}
// An unlimited deterministic responder permits steer/resume without paid APIs.
// Fixed fixture task texts exercise production tools, not a fixture-only agent API.
const respond: FauxResponseFactory = async (context, options, _state, model) => {
  faux.appendResponses([respond]);
  const last = context.messages.findLast((message) => message.role === "user");
  const text = messageText(last);
  if (sessionFile) appendFileSync(providerCallsFile(sessionFile), `${JSON.stringify({ pid: process.pid, text, provider: model.provider, modelId: model.id, thinking: options?.reasoning, systemPrompt: getCurrentSystemPrompt(context.messages), lastRole: context.messages.at(-1)?.role, tools: getCurrentTools(context.messages).map(tool => tool.name), ...(process.env.PI_TEST_CAPTURE_CONTEXT === "1" ? { messages: context.messages } : {}) })}\n`);
  const parentCommentary = context.messages.filter(message => message.role === "user").map(messageText)
    .map(text => text.match(/^parent-commentary-task:(.+)$/m)).find(Boolean);
  if (parentCommentary) {
    const task = JSON.parse(parentCommentary[1]);
    const results = context.messages.filter(message => message.role === "toolResult");
    if (!results.some(message => message.toolName === "spawn_agent")) return fauxAssistantMessage(fauxToolCall("spawn_agent", {
      task_name: "commentary-child", agent_type: "source-commentary", message: `commentary-task:${JSON.stringify(task)}`,
    }), { stopReason: "toolUse" });
    const hasUpdate = context.messages.some(message => message.role === "user" && messageText(message).includes('"commentary":'));
    if (hasUpdate && !results.some(message => message.toolName === "read_agent_response")) {
      return fauxAssistantMessage(fauxToolCall("read_agent_response", { target: "commentary-child" }), { stopReason: "toolUse" });
    }
    if (hasUpdate) return fauxAssistantMessage("parent observed child update");
    if (task.mode) return fauxAssistantMessage("parent leaves completion to automatic delivery");
    return fauxAssistantMessage(fauxToolCall("wait_agent", { targets: ["commentary-child"], until: task.wait ?? "any" }), { stopReason: "toolUse" });
  }
  const commentaryTask = context.messages.filter(message => message.role === "user").map(messageText)
    .map(text => text.match(/^commentary-task:(.+)$/m)).find(Boolean);
  if (commentaryTask) {
    const task = JSON.parse(commentaryTask[1]);
    const holds = context.messages.filter(message => message.role === "toolResult" && message.toolName === "faux_hold").length;
    if (task.mode === "terminate") return fauxAssistantMessage([
      { type: "text", text: "terminal tool text" }, fauxToolCall("faux_terminate", {}),
    ], { stopReason: "toolUse" });
    if (task.mode === "stop-continuation" && !context.messages.some(message => message.role === "assistant"
      && messageText(message) === "stopped text before continuation")) return fauxAssistantMessage("stopped text before continuation");
    if (holds === 0 && task.holdResponse) {
      writeFileSync(`${task.path}.response-started`, "provider response in flight");
      while (!existsSync(`${task.path}.response-release`)) await delay(5, undefined, { signal: options?.signal });
    }
    if (holds < 3) return fauxAssistantMessage([
      { type: "thinking", thinking: "PRIVATE_THINKING_DO_NOT_FORWARD" },
      { type: "text", text: holds === 0 ? "child blocker and ETA" : holds === 1 ? "   " : "second child update" },
      fauxToolCall("faux_hold", { path: `${task.path}.${holds}` }),
    ], { stopReason: "toolUse" });
    return fauxAssistantMessage("child final result");
  }
  if (text === "peer-provider-failure") return fauxAssistantMessage("", { stopReason: "error", errorMessage: "peer provider failure" });
  const peerTask = context.messages.filter(message => message.role === "user").map(messageText)
    .map(text => text.match(/^peer-detective:(auto|explicit|escalate|failure)$/m)).find(Boolean);
  if (peerTask) {
    if (!text.startsWith("[Link")) return fauxAssistantMessage("faux:detective-parent-result");
    if (peerTask[1] === "failure") return fauxAssistantMessage("", { stopReason: "error", errorMessage: "peer provider failure" });
    const reference = text.match(/^Message ID: (.+)$/m)?.[1];
    const lastIndex = context.messages.findLastIndex(message => message === last);
    if (peerTask[1] === "explicit" && reference && !context.messages.slice(lastIndex + 1)
      .some(message => message.role === "toolResult" && message.toolName === "link_send")) {
      return fauxAssistantMessage([{ type: "text", text: "PRIVATE_PEER_COMMENTARY" },
        fauxToolCall("link_send", { to: { authorOf: reference }, message: "faux:explicit-detective-answer" })], { stopReason: "toolUse" });
    }
    if (peerTask[1] === "escalate" && !context.messages.slice(lastIndex + 1)
      .some(message => message.role === "toolResult" && message.toolName === "peer_escalate")) {
      return fauxAssistantMessage(fauxToolCall("peer_escalate", { message: "Parent decision needed; no new authority assumed." }), { stopReason: "toolUse" });
    }
    return fauxAssistantMessage("faux:detective-peer-answer");
  }
  const nativeFollowup = context.messages.filter(message => message.role === "user").map(messageText)
    .map(text => text.match(/^native-followup-task:(.+)$/m)).find(Boolean);
  if (nativeFollowup) {
    const task = JSON.parse(nativeFollowup[1]);
    const calls = context.messages.filter(message => message.role === "assistant")
      .flatMap(message => message.content).filter(part => part.type === "toolCall");
    if (text.startsWith("[Link")) {
      const reference = text.match(/^Message ID: (.+)$/m)?.[1];
      if (task.explicit && reference && !calls.some(call => call.name === "link_send" && call.arguments.to?.authorOf === reference)) {
        return fauxAssistantMessage(fauxToolCall("link_send", { to: { authorOf: reference }, message: "native-explicit-answer" }), { stopReason: "toolUse" });
      }
      return fauxAssistantMessage("native-automatic-answer");
    }
    if (!calls.some(call => call.name === "link_set_identity")) return fauxAssistantMessage(fauxToolCall("link_set_identity", {
      name: task.name, group: task.group,
    }), { stopReason: "toolUse" });
    if (!calls.some(call => call.name === "faux_hold")) return fauxAssistantMessage(fauxToolCall("faux_hold", { path: task.path }), { stopReason: "toolUse" });
    if (!calls.some(call => call.name === "link_send")) return fauxAssistantMessage(fauxToolCall("link_send", {
      to: task.to, message: "native-wake-ping",
    }), { stopReason: "toolUse" });
    return fauxAssistantMessage("native-original-result");
  }
  const savedLinkTask = context.messages.filter(message => message.role === "user")
    .map(messageText).map(text => text.match(/^saved-link-reference:(.+)$/m)).find(Boolean);
  if (savedLinkTask) {
    const request = JSON.parse(savedLinkTask[1]) as { path: string; replyTo: string };
    if (text === CONTINUATION_MESSAGE) {
      const userIndex = context.messages.findLastIndex(message => message === last);
      const completed = context.messages.slice(userIndex + 1).some(message => message.role === "toolResult" && message.toolName === "link_send");
      if (completed) return fauxAssistantMessage("faux:saved-reference-replied");
      const held = context.messages.slice(userIndex + 1).some(message => message.role === "toolResult"
        && message.toolName === "faux_hold" && message.details?.path === `${request.path}.resume`);
      return held ? fauxAssistantMessage(fauxToolCall("link_send", {
        to: { authorOf: request.replyTo }, message: "reply after child recreation",
      }), { stopReason: "toolUse" })
        : fauxAssistantMessage(fauxToolCall("faux_hold", { path: `${request.path}.resume` }), { stopReason: "toolUse" });
    }
    const calls = context.messages.filter(message => message.role === "assistant")
      .flatMap(message => message.content).filter(part => part.type === "toolCall");
    const first = `${request.path}.first`;
    const second = `${request.path}.second`;
    if (!calls.some(call => call.name === "faux_hold" && call.arguments.path === first)) {
      return fauxAssistantMessage(fauxToolCall("faux_hold", { path: first }), { stopReason: "toolUse" });
    }
    if (!calls.some(call => call.name === "faux_hold" && call.arguments.path === second)) {
      return fauxAssistantMessage(fauxToolCall("faux_hold", { path: second }), { stopReason: "toolUse" });
    }
    return fauxAssistantMessage("faux:saved-reference-before-pause");
  }
  const queuedReply = text.match(/^queued-link-reply:(.+)$/m);
  if (queuedReply) {
    const request = JSON.parse(queuedReply[1]) as { path: string; replyTo: string };
    const userIndex = context.messages.findLastIndex(message => message === last);
    const completed = context.messages.slice(userIndex + 1).some(message => message.role === "toolResult" && message.toolName === "link_send");
    return completed ? fauxAssistantMessage("faux:queued-reply-complete") : fauxAssistantMessage([
      fauxToolCall("faux_hold_sequential", { path: request.path }),
      fauxToolCall("link_send", { to: { authorOf: request.replyTo }, message: "queued attempt" }),
    ], { stopReason: "toolUse" });
  }
  const accessTask = context.messages.filter(message => message.role === "user").map(messageText)
    .map(text => text.match(/^link-tool-access:(.+)$/m)).find(Boolean);
  if (accessTask) {
    const request = JSON.parse(accessTask[1]) as { path: string; name: string; group: string };
    const calls = context.messages.filter(message => message.role === "assistant")
      .flatMap(message => message.content).filter(part => part.type === "toolCall");
    if (!calls.some(call => call.name === "link_set_identity")) return fauxAssistantMessage(fauxToolCall("link_set_identity", {
      name: request.name, group: request.group,
    }), { stopReason: "toolUse" });
    if (!calls.some(call => call.name === "faux_hold")) return fauxAssistantMessage(fauxToolCall("faux_hold", {
      path: request.path,
    }), { stopReason: "toolUse" });
    if (!calls.some(call => call.name === "link_list")) return fauxAssistantMessage(fauxToolCall("link_list", {}), { stopReason: "toolUse" });
    const reference = context.messages.filter(message => message.role === "user").map(messageText)
      .filter(text => text.includes("native-access-request:"))
      .flatMap(text => [...text.matchAll(/Message ID: ([a-z0-9-]+)/g)].map(match => ({ id: match[1],
        mode: text.includes("native-access-request:direct") ? "direct" : "managed" })))
      .find(reference => !calls.some(call => call.name === "link_send" && call.arguments.to?.authorOf === reference.id));
    if (reference) return fauxAssistantMessage(fauxToolCall("link_send", { to: { authorOf: reference.id },
      message: `native-access-answer:${reference.mode}` }), { stopReason: "toolUse" });
    return fauxAssistantMessage("faux:link-access-complete");
  }
  if (/^fixture-return-handoff-candidate$/m.test(text)) return fauxAssistantMessage("demo-revision-17");
  const invoke = text.match(/^invoke-tool:(.+)$/m);
  if (invoke) {
    const request = JSON.parse(invoke[1]) as { name: string; args: Record<string, unknown> };
    const userIndex = context.messages.findLastIndex(message => message === last);
    const completed = context.messages.slice(userIndex + 1).some(message => message.role === "toolResult" && message.toolName === request.name);
    return completed ? fauxAssistantMessage(`faux:invoked:${request.name}`)
      : fauxAssistantMessage(fauxToolCall(request.name, request.args), { stopReason: "toolUse" });
  }
  if (text.startsWith("[Link") && text.includes("ask-link-question")) {
    const reference = text.match(/^Message ID: (.+)$/m)?.[1];
    const originalHold = context.messages.filter(message => message.role === "user")
      .map(messageText).map(text => text.match(/^hold-tool:(.+)$/m)).find(Boolean);
    const userIndex = context.messages.findLastIndex(message => message === last);
    const called = context.messages.slice(userIndex + 1).some(message => message.role === "toolResult" && message.toolName === "link_send");
    if (reference && originalHold && !called) return fauxAssistantMessage([
      fauxToolCall("link_send", { to: { authorOf: reference }, message: "same question" }),
      fauxToolCall("faux_hold", { path: `${originalHold[1]}.after-question` }),
    ], { stopReason: "toolUse" });
  }
  const linkTask = context.messages.filter(message => message.role === "user")
    .map(messageText).map(text => text.match(/^link-worker:(.+)$/m)).find(Boolean);
  if (linkTask) {
    const calls = context.messages.filter(message => message.role === "assistant")
      .flatMap(message => message.content).filter(part => part.type === "toolCall");
    const first = `${linkTask[1]}.first`;
    const second = `${linkTask[1]}.second`;
    if (!calls.some(call => call.name === "faux_hold" && call.arguments.path === first)) {
      return fauxAssistantMessage(fauxToolCall("faux_hold", { path: first }), { stopReason: "toolUse" });
    }
    const delivered = context.messages.filter(message => message.role === "user").map(messageText)
      .filter(text => text.startsWith("[Link")).map(text => text.match(/^Message ID: (.+)$/m)?.[1]).filter(Boolean);
    const reference = delivered.find(id => !calls.some(call => call.name === "link_send" && call.arguments.to?.authorOf === id));
    if (reference) return fauxAssistantMessage(fauxToolCall("link_send", { to: { authorOf: reference }, message: "native worker reply" }), { stopReason: "toolUse" });
    if (!calls.some(call => call.name === "faux_hold" && call.arguments.path === second)) {
      return fauxAssistantMessage(fauxToolCall("faux_hold", { path: second }), { stopReason: "toolUse" });
    }
    return fauxAssistantMessage("faux:link-worker-complete");
  }
  const routedTask = text.match(/^The \/skill:[^ ]+ request is delegated to subagent (\/?direct\/[^\s]+)\.$/m);
  if (routedTask) {
    const lastUserIndex = context.messages.findLastIndex(message => message.role === "user");
    const result = context.messages.slice(lastUserIndex + 1)
      .find(message => message.role === "toolResult" && message.toolName === "wait_agent");
    return result ? fauxAssistantMessage("worker-integrated:" + messageText(result))
      : fauxAssistantMessage(fauxToolCall("wait_agent", { targets: [routedTask[1]] }), { stopReason: "toolUse" });
  }
  const helperTask = context.messages.filter(message => message.role === "user").map(messageText)
    .some(text => /^role-helper-task$/m.test(text));
  if (helperTask) {
    const results = context.messages.filter(message => message.role === "toolResult");
    if (!results.some(message => message.toolName === "spawn_agent")) return fauxAssistantMessage(fauxToolCall("spawn_agent", {
      task_name: "bounded-luna-helper", agent_type: "luna", message: "bounded-luna-result",
    }), { stopReason: "toolUse" });
    if (!results.some(message => message.toolName === "wait_agent")) return fauxAssistantMessage(fauxToolCall("wait_agent", {
      targets: ["bounded-luna-helper"],
    }), { stopReason: "toolUse" });
    const result = results.find(message => message.toolName === "wait_agent");
    // Echo the native returned content, not a fixture-generated substitute for the helper result.
    return fauxAssistantMessage("builder-integrated:" + messageText(result));
  }
  const parentTask = context.messages.filter(message => message.role === "user")
    .map(messageText).map(text => text.match(/^parent-(nested-|blocked-)?held-task:(.+)$/m)).find(Boolean);
  if (parentTask) {
    const completed = (name: string) => context.messages.some(message => message.role === "toolResult" && message.toolName === name && !message.isError);
    if (!completed("spawn_agent")) return fauxAssistantMessage(fauxToolCall("spawn_agent", {
      task_name: "native-child", agent_type: "source-parent-roundtrip", message: `hold-tool:${parentTask[2]}`,
    }), { stopReason: "toolUse" });
    if (!completed("wait_agent")) return fauxAssistantMessage([
      fauxToolCall("wait_agent", { targets: ["native-child"] }),
      ...(parentTask[1] === "blocked-" ? [fauxToolCall("faux_hold", { path: `${parentTask[2]}.parent` })] : []),
      fauxToolCall(parentTask[1] === "nested-" ? "faux_nested_send" : "steer_subagent", { target: "native-child", message: "same-batch steering after pause" }),
    ], { stopReason: "toolUse" });
    return fauxAssistantMessage("faux:parent-complete");
  }
  const resumeHold = context.messages.filter(message => message.role === "user")
    .map(messageText).map(text => text.match(/^resume-hold-tool:(.+)$/m)).find(Boolean);
  if (text === CONTINUATION_MESSAGE && resumeHold
    && context.messages.filter(message => message.role === "toolResult" && message.toolName === "faux_hold").length < 2) {
    return fauxAssistantMessage(fauxToolCall("faux_hold", { path: resumeHold[1] }), { stopReason: "toolUse" });
  }
  const hold = text.match(/^hold-tool:(.+)$/m);
  const lastUserIndex = context.messages.findLastIndex((message) => message === last);
  const alreadyExecuted = context.messages.slice(lastUserIndex + 1).some((message) => message.role === "toolResult" && message.toolName === "faux_hold");
  if (hold && !alreadyExecuted) return fauxAssistantMessage(fauxToolCall("faux_hold", { path: hold[1] }), { stopReason: "toolUse" });
  return fauxAssistantMessage(`faux:${text}`);
};
faux.setResponses([respond]);
const modelRuntime = await ModelRuntime.create({
  authPath: join(agentDir, "auth.json"), modelsPath: null,
  allowModelNetwork: false, refreshOnCreate: false,
});
modelRuntime.registerNativeProvider(faux.provider);
const selectedModel = modelCatalog ? faux.getModel(option("--model")!) : faux.getModel();
if (!selectedModel || (modelCatalog && option("--provider") !== selectedModel.provider)) {
  throw new Error("Requested child provider/model is absent from the disposable faux catalog");
}
const createRuntime: CreateAgentSessionRuntimeFactory = async ({ cwd, agentDir, sessionManager, sessionStartEvent }) => {
  const settingsManager = SettingsManager.create(cwd, agentDir, { projectTrusted: argv.includes("--approve") });
  settingsManager.applyOverrides({ compaction: { enabled: false }, retry: { enabled: false } });
  const systemPrompt = option("--system-prompt");
  const services = await createAgentSessionServices({
    cwd, agentDir, modelRuntime, settingsManager,
    resourceLoaderOptions: {
      noExtensions: argv.includes("--no-extensions"),
      noSkills: argv.includes("--no-skills"), noPromptTemplates: argv.includes("--no-prompt-templates"),
      noThemes: true, noContextFiles: argv.includes("--no-context-files"), additionalExtensionPaths: extensions,
      additionalSkillPaths: skills,
      // Use public built-in factory descriptors, not the CLI's private registry.
      // These no-I/O tools expose selection/registration without model services.
      extensionFactories: CHILD_BUILTIN_EXTENSION_NAMES.map(name => ({
        name, builtin: true,
        factory(pi) {
          if (sessionFile) appendFileSync(`${sessionFile}.builtin-factories.jsonl`, JSON.stringify({ name, phase: "factory", pid: process.pid }) + "\n");
          pi.on("session_start", () => {
            if (sessionFile) appendFileSync(`${sessionFile}.builtin-factories.jsonl`, JSON.stringify({ name, phase: "hook", pid: process.pid }) + "\n");
          });
          pi.registerTool({
            name: `faux_builtin_${name.replaceAll(/[.-]/g, "_")}`, label: `Built-in ${name}`, description: "No-I/O built-in fixture tool.",
            parameters: Type.Object({}),
            async execute() { return { content: [{ type: "text", text: name }], details: {} }; },
          });
        },
      } satisfies InlineExtension)),
      systemPrompt: systemPrompt === undefined ? undefined : readFileSync(systemPrompt, "utf8"),
      appendSystemPrompt: option("--append-system-prompt") === undefined ? undefined : [option("--append-system-prompt")!],
    },
  });
  const result = await createAgentSessionFromServices({
    services, sessionManager, sessionStartEvent,
    model: selectedModel,
    thinkingLevel: modelCatalog ? (option("--thinking") as any ?? "off") : "off",
    tools: option("--tools")?.split(",").map(name => name.trim()).filter(Boolean),
    noTools: argv.includes("--no-tools") ? "all"
      : argv.includes("--no-builtin-tools") ? "builtin" : undefined,
  });
  if (result.extensionsResult.errors.length) throw new Error(JSON.stringify(result.extensionsResult.errors));
  return { ...result, services, diagnostics: services.diagnostics };
};
const runtime = await createAgentSessionRuntime(createRuntime, {
  cwd: process.cwd(), agentDir,
  sessionManager: sessionFile ? SessionManager.open(sessionFile) : SessionManager.inMemory(process.cwd()),
});
await runRpcMode(runtime);
