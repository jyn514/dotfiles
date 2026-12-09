import { randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import * as path from "node:path";
import type { ExtensionAPI, MessageRenderer, SessionShutdownEvent, Theme } from "@earendil-works/pi-coding-agent";
import {
  DEFAULT_MAX_BYTES,
  DEFAULT_MAX_LINES,
  SettingsManager,
  formatSize,
  getMarkdownTheme,
  truncateHead,
} from "@earendil-works/pi-coding-agent";
import { StringEnum } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { Box, Markdown, Text, matchesKey, truncateToWidth, visibleWidth, type KeyId } from "@earendil-works/pi-tui";
import {
  AgentManager,
  getAgentDefinition,
  getAgentDefinitionsDescription,
  loadSubagentConfig,
  THINKING_LEVELS,
  type AgentCompletionEvent,
  type AgentInfo,
  type DirectSkillRoute,
  type ThinkingLevel,
  writeFullToolOutput,
} from "./core.js";
import { LINK_DISCOVER, LINK_REPLY, LINK_VERSION, linkFailure, type LinkDiscovery, type LinkResult, type LinkWorkerReply } from "./link.js";
import { channelRegistry, ExtensionChannelError, provideExtensionEndpoint } from "./extension-channel.js";
import { SubagentPeekOverlay } from "./peek.js";
import { startRestartController } from "./restart-control.js";
import { SuspensionCoordinator } from "./suspension.js";
import type { StartupSession } from "./index.js";
import { waitWithSteering } from "./wait.js";

function textResult(text: string, details?: any) {
  return { content: [{ type: "text" as const, text }], details };
}

interface BoundedText {
  text: string;
  fullOutputPath?: string;
  truncated?: true;
}

function boundedText(text: string, maxBytes = DEFAULT_MAX_BYTES, maxLines = DEFAULT_MAX_LINES): BoundedText {
  const truncation = truncateHead(text, { maxBytes, maxLines });
  if (!truncation.truncated) return { text };
  const fullOutputPath = writeFullToolOutput(text);
  const notice = `\n\n[Output truncated: ${truncation.outputLines} of ${truncation.totalLines} lines (${formatSize(truncation.outputBytes)} of ${formatSize(truncation.totalBytes)}). Full output saved to: ${fullOutputPath}]`;
  return { text: truncation.content + notice, fullOutputPath, truncated: true };
}

function boundedTextResult(text: string, details?: any) {
  const bounded = boundedText(text);
  if (!bounded.truncated) return textResult(bounded.text, details);
  return textResult(bounded.text, { ...details, fullOutputPath: bounded.fullOutputPath, truncated: true });
}

function cleanTarget(target: string): string {
  return target.trim().replace(/^\/+/, "");
}

function parseTargets(value: unknown): string[] | undefined {
  return Array.isArray(value) ? value.map((target) => cleanTarget(String(target))).filter(Boolean) : undefined;
}

function parentSessionId(ctx: any): string {
  const id = ctx?.sessionManager?.getSessionId?.();
  if (!id) throw new Error("The parent Pi session has no session id.");
  return String(id);
}

function formatDuration(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

function formatColumn(text: string, width: number): string {
  const clipped = truncateToWidth(text, width);
  return clipped + " ".repeat(Math.max(0, width - visibleWidth(clipped)));
}

function runtimeLabel(info: AgentInfo): string {
  const start = info.startedAt || info.createdAt;
  const final = ["completed", "failed", "interrupted"].includes(info.status);
  const end = final ? (info.completedAt || info.updatedAt || Date.now()) : Date.now();
  return formatDuration(end - start);
}

export default function (pi: ExtensionAPI, startup?: StartupSession): void | Promise<void> {
  const widgetKey = "pi-codex-subagents";
  const completionMessageType = "pi-codex-subagent-completion";
  let cachedSkills: Array<{ name: string; description: string; filePath: string }> = [];
  let cachedSkillsSignature = "";
  let activeContext: any;
  const activeAgents = new Set<string>();

  type SpawnModel = { provider: string; modelId: string };

  const exactPair = (pattern: string): SpawnModel | undefined => {
    const colon = pattern.lastIndexOf(":");
    const reference = colon > 0 && (THINKING_LEVELS as readonly string[]).includes(pattern.slice(colon + 1)) ? pattern.slice(0, colon) : pattern;
    const slash = reference.indexOf("/");
    if (slash <= 0 || /[*?[\]]/.test(reference)) return undefined;
    return { provider: reference.slice(0, slash), modelId: reference.slice(slash + 1) };
  };

  let spawnModels = new Map<string, SpawnModel>();
  let modelGuidance: string | undefined;

  const resolveSpawnModels = (ctx: any) => {
    const config = loadSubagentConfig();
    const models = new Map<string, SpawnModel>();
    const available = new Set(ctx.modelRegistry.getAvailable().map((model: any) => `${model.provider}/${model.id}`));
    const unavailable: string[] = [];
    for (const entry of config.models ?? []) {
      const pair = exactPair(entry);
      if (pair && available.has(`${pair.provider}/${pair.modelId}`)) models.set(`${pair.provider}/${pair.modelId}`, pair);
      else unavailable.push(entry);
    }
    if (config.modelsFromEnabledModels) {
      for (const { model } of ctx.scopedModels ?? []) models.set(`${model.provider}/${model.id}`, { provider: model.provider, modelId: model.id });
    }
    if (unavailable.length) ctx.ui?.notify?.(`spawn_agent models not available: ${unavailable.join(", ")}`, "warning");
    return models;
  };

  const isCurrentSession = (parentId: string) => {
    try { return activeContext && parentSessionId(activeContext) === parentId; }
    catch { return false; }
  };

  const refreshAgentWidget = () => {
    if (!activeContext || activeContext.mode !== "tui") return;
    const running = [...activeAgents];
    if (!running.length) {
      activeContext.ui.setWidget(widgetKey, undefined);
      return;
    }
    const label = running.length === 1
      ? `${running[0]} running`
      : `${running.length} subagents running`;
    activeContext.ui.setWidget(widgetKey, (_tui: any, theme: Theme) => ({
      render(width: number) {
        const marker = "◌ ";
        const suffix = " · /subagents";
        if (width <= visibleWidth(marker) + visibleWidth(suffix)) {
          return [truncateToWidth(theme.fg("dim", "/subagents"), width, "")];
        }
        const available = width - visibleWidth(marker) - visibleWidth(suffix);
        const clippedLabel = truncateToWidth(label, available, "…");
        return [
          theme.fg("accent", marker) + theme.fg("text", clippedLabel) + theme.fg("dim", suffix),
        ];
      },
      invalidate() {},
    }));
  };

  let suspension: SuspensionCoordinator;
  const completionMessage = (event: AgentCompletionEvent) => {
    const commentary = event.commentary !== undefined;
    const payload = JSON.stringify({
      agent_name: event.agentName,
      status: event.status,
      ...(commentary ? { commentary: event.commentary, informational: true } : {}),
      ...(event.finalResponseReported ? { final_response_reported_as_commentary: true } : {}),
      ...(event.finalResponse !== undefined && !event.finalResponseReported ? { final_response: event.finalResponse } : {}),
      ...(event.error ? { error: event.error } : {}),
    }, null, 2);
    const bounded = boundedText(payload, DEFAULT_MAX_BYTES - 1024, DEFAULT_MAX_LINES - 4);
    return {
      customType: commentary ? "pi-codex-subagent-commentary" : completionMessageType,
      content: `<subagent_notification>\n${bounded.text}\n</subagent_notification>`,
      display: true,
      details: {
        completionId: event.id,
        agent_name: event.agentName,
        status: event.status,
        ...(event.commentary !== undefined ? {
          commentary: truncateHead(event.commentary, { maxBytes: DEFAULT_MAX_BYTES - 1024, maxLines: DEFAULT_MAX_LINES - 4 }).content,
        } : {}),
        ...(bounded.fullOutputPath ? { fullOutputPath: bounded.fullOutputPath } : {}),
      },
    };
  };
  const deliverCompletion = (event: AgentCompletionEvent) => {
    if (!isCurrentSession(event.parentSessionId)) return;
    if (suspension?.completion(event)) return;
    // Legacy void delivery has no admission acknowledgment. Saved capture reconciles its ID.
    pi.sendMessage(completionMessage(event), { deliverAs: "steer", triggerTurn: true });
  };

  const extensionChannels = channelRegistry();
  const manager = new AgentManager({
    onExtensionRequest: async event => {
      if (!isCurrentSession(event.ownerSessionId) || suspension?.isPaused(event.ownerSessionId)) {
        return { ok: false, code: "inactive", message: "Parent session is not active or is paused." };
      }
      return extensionChannels.receive(event.channel, event.payload, event.origin);
    },
    onActivityChange: (event) => {
      if (!isCurrentSession(event.parentSessionId)) return;
      if (event.active) activeAgents.add(event.agentName);
      else activeAgents.delete(event.agentName);
      refreshAgentWidget();
    },
    onUnclaimedCompletion: deliverCompletion,
    onLinkReply: async (event) => {
      const ctx = activeContext;
      if (!ctx || !isCurrentSession(event.ownerSessionId)) return linkFailure("skipped", "parent_session_not_active");
      if (suspension?.isPaused(event.ownerSessionId)) return linkFailure("skipped", "parent_paused");
      let response: Promise<LinkResult> | undefined;
      const request: LinkWorkerReply = { version: LINK_VERSION, ...event, respond(result) {
        if (!response) response = Promise.resolve(result);
      } };
      pi.events.emit(LINK_REPLY, request);
      if (!response) return linkFailure("unsupported", "link_integration_unavailable");
      if (activeContext !== ctx || !isCurrentSession(event.ownerSessionId)) return linkFailure("skipped", "parent_session_changed");
      return response;
    },
  });

  provideExtensionEndpoint(pi, {
    version: 1, role: "parent", register: extensionChannels.register,
    async request(workerId, channel, payload) {
      const ctx = activeContext;
      if (!ctx) throw new ExtensionChannelError("closed", "Parent session is not started.");
      const owner = parentSessionId(ctx);
      if (suspension?.isPaused(owner)) throw new ExtensionChannelError("inactive", "Parent session is paused.");
      const result = await manager.requestExtension(owner, workerId, channel, payload);
      if (activeContext !== ctx || !isCurrentSession(owner)) throw new ExtensionChannelError("closed", "Parent session changed; request outcome is unknown.");
      return result;
    },
  });

  suspension = new SuspensionCoordinator(pi, manager, completionMessage);
  const restartController = startRestartController(pi, suspension);

  pi.events.on(LINK_DISCOVER, (value: unknown) => {
    const request = value as LinkDiscovery;
    if (!request || request.version !== LINK_VERSION || typeof request.ownerSessionId !== "string"
      || typeof request.provide !== "function" || !isCurrentSession(request.ownerSessionId)) return;
    const ctx = activeContext;
    const owner = request.ownerSessionId;
    const current = () => activeContext === ctx && isCurrentSession(owner);
    request.provide({
      reply: (worker, message) => current() ? manager.replyLink(owner, worker, message)
        : Promise.resolve({ status: "skipped", reason: "parent_session_changed" }),
      replyNative: (worker, message) => current() && !suspension?.isPaused(owner) ? manager.replyNativeLink(owner, worker, message)
        : Promise.resolve({ status: "skipped", reason: "parent_session_changed_or_paused" }),
    });
  });

  pi.on("tool_call", (event: any, ctx: any) => {
    const id = parentSessionId(ctx);
    if (suspension.isPreparing(id)) manager.allowDrainingToolCall(id, event.toolCallId);
  });

  const renderCompletion: MessageRenderer<{ agent_name?: string; status?: string }> = (message, { expanded }, theme) => {
    const status = message.details?.status;
    const color = status === "completed" ? "success" : status === "failed" ? "error" : "warning";
    let text = theme.fg(color, `${status === "completed" ? "✓" : "✗"} ${message.details?.agent_name || "subagent"} ${status || "finished"}`);
    if (expanded && typeof message.content === "string") text += `\n${theme.fg("dim", message.content)}`;
    return new Text(text, 0, 0);
  };
  pi.registerMessageRenderer(completionMessageType, renderCompletion, { renderHistorical: renderCompletion });

  const renderCommentaryHeading: MessageRenderer<{ agent_name?: string }> = (message, { outputPad, outputPadY }, theme) =>
    new Text(theme.fg("accent", `◌ ${message.details?.agent_name || "subagent"}`) + theme.fg("dim", " · update"), outputPad, outputPadY);
  const renderCommentary: MessageRenderer<{ agent_name?: string; commentary?: string; fullOutputPath?: string }> = (message, options, theme) => {
    if (options.expanded && typeof message.content === "string") {
      const container = new Box(options.outputPad, options.outputPadY);
      container.addChild(renderCommentaryHeading(message, { ...options, outputPad: 0, outputPadY: 0 }, theme)!);
      container.addChild(new Text(theme.fg("dim", message.content), 0, 0));
      return container;
    }
    let commentary = message.details?.commentary;
    if (commentary === undefined && typeof message.content === "string") {
      // Older saved notifications contain the body only in the model-facing envelope.
      const prefix = "<subagent_notification>\n";
      const suffix = "\n</subagent_notification>";
      if (message.content.startsWith(prefix) && message.content.endsWith(suffix)) {
        let payload: unknown;
        try {
          payload = JSON.parse(message.content.slice(prefix.length, -suffix.length));
        } catch (error) {
          if (!(error instanceof SyntaxError)) throw error;
        }
        if (payload && typeof payload === "object" && "commentary" in payload && typeof payload.commentary === "string") {
          commentary = payload.commentary;
        }
      }
    }
    if (commentary === undefined) return undefined;
    const body = new Markdown(commentary, 0, 0, getMarkdownTheme());
    const container = new Box(options.outputPad, options.outputPadY);
    container.addChild(renderCommentaryHeading(message, { ...options, outputPad: 0, outputPadY: 0 }, theme)!);
    container.addChild({
      render(width: number) {
        const lines = body.render(width);
        if (options.expanded || lines.length <= 6) return lines;
        return [...lines.slice(0, 6), truncateToWidth(theme.fg("dim", `… ${options.keyHint("app.tools.expand", "to expand")}`), width)];
      },
      invalidate() { body.invalidate(); },
    });
    if (message.details?.fullOutputPath) {
      container.addChild(new Text(theme.fg("dim", `Full output: ${message.details.fullOutputPath}`), 0, 0));
    }
    return container;
  };
  pi.registerMessageRenderer("pi-codex-subagent-commentary", renderCommentary, { renderHistorical: renderCommentaryHeading });

  interface SpawnFromContextRequest {
    taskName: string;
    message: string;
    cwd?: string;
    agentType?: string;
    skills?: string[];
    loadedSkillPaths?: Record<string, string>;
    modelReference?: string;
    thinking?: ThinkingLevel;
    templatePromptPosition?: "before" | "after";
    forkFrom?: { session_id: string; through_entry_id: string };
    admittedToolCallId?: string;
  }

  const spawnFromContext = async (ctx: any, request: SpawnFromContextRequest) => {
    const currentModel = ctx.model;
    if (!currentModel?.provider || !currentModel?.id) throw new Error("the parent has no active provider/model pair.");
    const requestedSkills = request.skills ?? [];
    const loadedSkillPaths = {
      ...Object.fromEntries(cachedSkills.map((skill) => [skill.name, skill.filePath])),
      ...request.loadedSkillPaths,
    };
    const unavailableSkills = requestedSkills.filter((skill) => !Object.hasOwn(loadedSkillPaths, skill));
    if (unavailableSkills.length) throw new Error(`skills are not loaded in the parent session: ${unavailableSkills.join(", ")}`);
    const model = request.modelReference ? spawnModels.get(request.modelReference) : undefined;
    if (request.modelReference && !model) throw new Error(`model "${request.modelReference}" is not in the configured spawn models: ${[...spawnModels.keys()].join(", ") || "none"}`);
    if (model && !ctx.modelRegistry.getAvailable().some((entry: any) => entry.provider === model.provider && entry.id === model.modelId)) {
      throw new Error(`model "${request.modelReference}" is not currently available.`);
    }
    return manager.spawnAgent({
      task_name: request.taskName,
      message: request.message,
      fork_from: request.forkFrom,
      agent_type: request.agentType,
      skills: requestedSkills,
      loadedSkillPaths,
      cwd: path.resolve(ctx.cwd, request.cwd ?? "."),
      parentSessionId: parentSessionId(ctx),
      parentSessionFile: ctx.sessionManager.getSessionFile?.(),
      inheritedProvider: currentModel.provider,
      inheritedModelId: currentModel.id,
      inheritedThinking: pi.getThinkingLevel() as ThinkingLevel,
      projectTrusted: typeof ctx.isProjectTrusted === "function" ? ctx.isProjectTrusted() : false,
      model,
      thinking: request.thinking,
      templatePromptPosition: request.templatePromptPosition,
      admittedToolCallId: request.admittedToolCallId,
    });
  };

  const spawnAgentTool = {
    name: "spawn_agent",
    label: "Spawn Agent",
    get description() {
      return `Spawn a Pi subagent for a concrete task. Without fork_from it starts fresh; fork_from retains the named native session branch through the selected entry (inclusive), then appends the required message. Current child configuration still applies. Children use normal Pi context and base/append prompt composition with additive child-role instructions. They discover built-in, configured, and local extensions, skills, and prompt templates using the parent's resolved project trust. Agent templates may configure a provider/model pair, thinking level, tools, skills, and extensions; template-only \`disabledExtensions\` excludes extension entrypoints (including \`builtin:name\`) before they execute. Omitted model and thinking settings inherit from the parent. With template tools omitted, fresh children use normal activation and forks retain native source-active selection among currently registered tools. Plain-name template tools override that selection; modifiers follow Pi's native rules.
${spawnModels.size ? `
A task may run on a model of its own, independently of its role: \`model\` takes one of the values its schema lists, and \`thinking\` sets the reasoning effort. Caller overrides precede template defaults, then parent settings. Exception: \`strategist\` always uses the current parent model, ignoring caller and template model settings; thinking still follows normal precedence.
` : ""}${modelGuidance ? `
Model selection guidance:
${modelGuidance}
` : ""}
Returns after the child accepts its initial task. Continue with independent work instead of waiting; the child's final response will be delivered automatically when ready. Use \`wait_agent\` only when your next action depends on the subagent response and you have no useful work to do meanwhile.

\`agent_type\` is optional. Omit it for a generic subagent. Use a template only when the task matches it. The selected template's role questions, if any, follow the assignment in the worker's initial message. Caller hints are dispatch advice and are not added to that message.

Available agent templates:
${getAgentDefinitionsDescription()}

Available parent skills that may be added by name:
${cachedSkills.length ? cachedSkills.map((skill) => `- \`${skill.name}\``).join("\n") : "No model-invocable skills are loaded in the parent session."}`;
    },
    get parameters() {
      return Type.Object({
        task_name: Type.String({ description: "Task name for the new agent. Use letters, digits, underscores, dashes, and optional slash path separators." }),
        message: Type.String({ description: "Required initial task, appended after any retained fork context." }),
        cwd: Type.Optional(Type.String({ minLength: 1, description: "Working directory for the child. Defaults to the parent directory; relative paths resolve against it. The child retains the parent's project-trust decision." })),
        fork_from: Type.Optional(Type.Object({
          session_id: Type.String({ minLength: 1, description: "Exact native source session ID." }),
          through_entry_id: Type.String({ minLength: 1, description: "Inclusive final entry on the source branch." }),
        }, { additionalProperties: false })),
        agent_type: Type.Optional(Type.String({ description: "Optional agent template name from ~/.pi/agent/pi-codex-subagents/agents/." })),
        skills: Type.Optional(Type.Array(Type.String(), { description: "Additional skill names from the loaded parent skills listed in this tool description." })),
        ...(spawnModels.size
          ? {
              model: Type.Optional(StringEnum([...spawnModels.keys()], { description: "Optional model for this task, independent of role. Overrides the template model, otherwise inherits the parent model. Ignored for strategist, which always uses the current parent model." })),
              thinking: Type.Optional(StringEnum(THINKING_LEVELS, { description: "Optional thinking level. Defaults to the template level, otherwise the parent level." })),
            }
          : {}),
      });
    },
    async execute(_toolCallId: string, params: any, _signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      try {
        const result = await spawnFromContext(ctx, {
          admittedToolCallId: _toolCallId,
          taskName: params.task_name,
          message: params.message,
          cwd: params.cwd,
          forkFrom: params.fork_from,
          agentType: params.agent_type,
          skills: params.skills,
          modelReference: params.model,
          thinking: params.thinking,
        });
        const info = manager.getAgentInfo(result.task_name, parentSessionId(ctx));
        return textResult(`Spawned ${result.task_name}.`, {
          ...result,
          session_id: info.sessionId,
          ...(info.forkFrom ? { fork_from: info.forkFrom } : {}),
          provider: info.provider,
          modelId: info.modelId,
          thinking: info.thinking,
        });
      } catch (error) {
        throw new Error(`spawn_agent failed: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
    renderCall(args: any, theme: Theme) {
      return new Text(theme.fg("toolTitle", theme.bold("spawn_agent ")) + theme.fg("accent", args.task_name || "?") + theme.fg("dim", (args.agent_type ? ` [${args.agent_type}]` : "") + (args.model ? ` ${args.model}` : "")), 0, 0);
    },
    renderResult(result: any, _options: any, theme: Theme) {
      if (result.isError) return new Text(theme.fg("error", `✗ ${result.content?.[0]?.text || "failed"}`), 0, 0);
      const model = result.details?.provider && result.details?.modelId
        ? ` · ${result.details.provider}/${result.details.modelId}`
        : "";
      const thinking = result.details?.thinking ? ` · ${result.details.thinking}` : "";
      return new Text(theme.fg("success", `✓ ${result.details?.task_name || "spawned"}${model}${thinking}`), 0, 0);
    },
  };

  const directSkillMessage = (text: string, route: DirectSkillRoute, ctx: any): string => {
    if (!route.proposalOnly) return text;
    const sessionId = parentSessionId(ctx);
    const sessionFile = ctx.sessionManager.getSessionFile?.();
    return [
      text,
      "",
      "This is delegated analysis for a parent Pi session.",
      `Parent session ID: ${sessionId}`,
      `Parent session file: ${sessionFile || "(not saved)"}`,
      "Operate in suggest mode only. Do not mutate the parent or child session.",
      "Return the exact proposal and whether the original request authorized its application.",
    ].join("\n");
  };

  pi.on("input", async (event: any, ctx: any) => {
    if (event.source === "extension" || event.streamingBehavior || event.images?.length) return;
    if (typeof ctx.resolveSkillCommand !== "function") return;
    const invocation = ctx.resolveSkillCommand(event.text);
    if (!invocation) return;

    const route = loadSubagentConfig().directSkillRoutes?.[invocation.skill.name];
    if (!route) return;
    // The direct-route producer assigns this namespace before forwarding the raw skill command.
    // Its worker owns that skill locally, including later invocations; other skills still route normally.
    if (process.env.PI_SUBAGENT_TASK_NAME?.startsWith(`direct/${invocation.skill.name}/`)) return;
    if (suspension.isPaused(parentSessionId(ctx))) {
      ctx.ui?.notify?.("Direct skill delegation is blocked while the subagent group is paused.", "warning");
      return; // No effect occurred; native admission must reject, not acknowledge consumption.
    }
    const definition = getAgentDefinition(route.agentType);
    if (!definition) {
      ctx.ui?.notify?.(`Direct skill route template not found: ${route.agentType}`, "warning");
      return;
    }
    if (!ctx.model?.provider || !ctx.model?.id || !ctx.sessionManager.getSessionId?.()) {
      ctx.ui?.notify?.("Direct skill delegation requires an active model and parent session identity", "warning");
      return;
    }
    const parentSessionFile = ctx.sessionManager.getSessionFile?.();
    if (route.proposalOnly && (!parentSessionFile || !existsSync(parentSessionFile))) {
      ctx.ui?.notify?.("Proposal-only direct skill routing requires an existing parent session file", "warning");
      return;
    }

    try {
      const result = await spawnFromContext(ctx, {
        taskName: `direct/${invocation.skill.name}/${randomUUID()}`,
        message: directSkillMessage(event.text, route, ctx),
        agentType: route.agentType,
        skills: [invocation.skill.name],
        loadedSkillPaths: { [invocation.skill.name]: invocation.skill.filePath },
        templatePromptPosition: "after",
      });
      ctx.ui?.notify?.(`Delegated /skill:${invocation.skill.name} to ${result.task_name}`, "info");
      if (process.env.PI_SUBAGENT_ID) {
        // A managed caller needs a native turn: "handled" ends an input with no run.
        // Ordinary helper waiting/integration keeps the caller alive without a new lifecycle protocol.
        return { action: "transform" as const, text: [
          `The /skill:${invocation.skill.name} request is delegated to subagent ${result.task_name}.`,
          `Use wait_agent with targets [${JSON.stringify(result.task_name)}], then integrate its returned result into your response.`,
          "Do not execute the skill again locally or spawn a duplicate.",
          "", "Original request and constraints:", directSkillMessage(event.text, route, ctx),
        ].join("\n") };
      }
    } catch (error) {
      ctx.ui?.notify?.(`Direct skill delegation failed: ${error instanceof Error ? error.message : String(error)}`, "error");
    }
    return { action: "handled" as const };
  });

  const startSession = async (_event: any, ctx: any) => {
    activeContext = ctx;
    // Synchronous discovery fences admission before the first await/automatic startup work.
    suspension.discover(ctx);
    activeAgents.clear();
    if (loadSubagentConfig().directSkillRoutes && typeof ctx.resolveSkillCommand !== "function") {
      ctx.ui?.notify?.("Direct skill routes require Pi extension context resolveSkillCommand() support", "warning");
    }
    modelGuidance = loadSubagentConfig().modelGuidance;
    try { spawnModels = resolveSpawnModels(ctx); }
    catch (error: any) { ctx.ui?.notify?.(`spawn_agent model resolution failed, keeping the previous list: ${error?.message || error}`, "warning"); }
    pi.registerTool(spawnAgentTool);
    await manager.ready();
    if (activeContext !== ctx) return;
    try { suspension.resumeEmptyParent(ctx); }
    catch (error) { ctx.ui?.notify?.(`Automatic unpause failed: ${error instanceof Error ? error.message : String(error)}`, "error"); }
    for (const entry of manager.listAgents(undefined, parentSessionId(ctx))) {
      if (entry.agent_status === "starting" || entry.agent_status === "running") activeAgents.add(entry.agent_name);
    }
    refreshAgentWidget();
  };

  pi.on("session_start", startSession);

  pi.on("before_agent_start", async (event: any) => {
    const skills = event?.systemPromptOptions?.skills;
    const nextSkills = Array.isArray(skills)
      ? skills
          .filter((skill: any) => !skill?.disableModelInvocation && typeof skill?.name === "string" && typeof skill?.filePath === "string")
          .map((skill: any) => ({ name: skill.name, description: String(skill.description || ""), filePath: skill.filePath }))
      : [];
    const signature = JSON.stringify(nextSkills);
    if (signature !== cachedSkillsSignature) {
      cachedSkills = nextSkills;
      cachedSkillsSignature = signature;
      pi.registerTool(spawnAgentTool);
    }
  });

  pi.on("session_shutdown", async (event: SessionShutdownEvent, ctx: any) => {
    await restartController?.close(event.reason);
    if (activeContext?.mode === "tui") activeContext.ui.setWidget(widgetKey, undefined);
    activeContext = undefined;
    activeAgents.clear();
    try { await manager.shutdown(); } finally { suspension.shutdown(ctx); }
  });

  pi.registerTool(spawnAgentTool);

  pi.registerTool({
    name: "wait_agent",
    label: "Wait Agent",
    description: "Wait for session-owned agents: until 'any' (default) returns one completion; until 'all' returns every selected agent's final response. Omit targets to use the current session's existing owned-agent selection. Use only when your next action depends on those responses; otherwise continue working and let completions arrive automatically. Queued steering, a follow-up during a direct call, or an optional timeout ends only the wait, without stopping child agents. Nested calls only wake for steering. The result identifies completion, steering, follow-up, or timeout; timeout includes pending task names.",
    parameters: Type.Object({
      targets: Type.Optional(Type.Array(Type.String(), { description: "Current-session-owned agent task names. Omit for the next owned completion ('any') or the session's remaining tracked agents ('all')." })),
      until: Type.Optional(StringEnum(["any", "all"], { description: "Return after any one target completes (default), or after all targets reach final status." })),
      timeout_seconds: Type.Optional(Type.Number({ exclusiveMinimum: 0, description: "Optional positive finite wait duration in seconds; timeout does not stop agents." })),
    }),
    async execute(_id: string, params: any, signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      try {
        const until = params.until === undefined ? "any" : params.until;
        if (until !== "any" && until !== "all") throw new Error("until must be 'any' or 'all'.");
        if (params.timeout_seconds !== undefined && (typeof params.timeout_seconds !== "number" || !Number.isFinite(params.timeout_seconds) || params.timeout_seconds <= 0)) throw new Error("timeout_seconds must be a positive finite number.");
        const result = await waitWithSteering(ctx,
          waitSignal => until === "all"
            ? manager.waitAllAgents(parentSessionId(ctx), parseTargets(params.targets), waitSignal)
            : manager.waitAgent(parentSessionId(ctx), parseTargets(params.targets), waitSignal), signal, params.timeout_seconds);
        const reported = "reason" in result || ("paused" in result && result.paused) ? result : { ...result, reason: "completion" };
        return {
          ...boundedTextResult(JSON.stringify(reported, null, 2), { message: reported.message }),
          ...(ctx.isDirectToolCall && "interrupted" in result && result.interrupted ? { yieldToFollowUps: true } : {}),
        };
      } catch (error) {
        if (signal?.aborted) throw error;
        throw new Error(`wait_agent failed: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
    renderCall(args: any, theme: Theme) {
      const targets = Array.isArray(args.targets) && args.targets.length ? args.targets.join(",") : "owned agents";
      return new Text(theme.fg("toolTitle", theme.bold("wait_agent ")) + theme.fg("accent", `${args.until ?? "any"}: ${targets}`), 0, 0);
    },
    renderResult(result: any, _options: any, theme: Theme) {
      if (result.isError) return new Text(theme.fg("error", "✗ wait failed"), 0, 0);
      return new Text(theme.fg("success", result.details?.message || "done"), 0, 0);
    },
  });

  pi.registerTool({
    name: "list_agents",
    label: "List Agents",
    description: "List compact agent names and statuses for the current parent session, newest first with active agents prioritized. Returns 10 by default; use offset for another page or path_prefix to narrow the result. Set include_all only for an explicit read-only historical listing across parent sessions.",
    parameters: Type.Object({
      path_prefix: Type.Optional(Type.String({ description: "Task-path prefix filter without a trailing slash." })),
      include_all: Type.Optional(Type.Boolean({ description: "Include agents from all parent sessions and show parent_session_id. Default false." })),
      limit: Type.Optional(Type.Integer({ minimum: 1, maximum: 100, description: "Maximum agents to return. Default 10; maximum 100." })),
      offset: Type.Optional(Type.Integer({ minimum: 0, description: "Zero-based offset into the compact ordered result. Default 0." })),
    }),
    async execute(_id: string, params: any, _signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      const listed = manager.listAgents(params.path_prefix, parentSessionId(ctx), params.include_all === true);
      const ordered = [
        ...listed.filter((agent) => agent.agent_status === "starting" || agent.agent_status === "running"),
        ...listed.filter((agent) => agent.agent_status !== "starting" && agent.agent_status !== "running"),
      ];
      const limit = Number.isInteger(params.limit) ? Math.max(1, Math.min(100, params.limit)) : 10;
      const offset = Number.isInteger(params.offset) ? Math.max(0, params.offset) : 0;
      const agents = ordered.slice(offset, offset + limit).map(({ agent_name, agent_status, parent_session_id }) => ({
        agent_name,
        agent_status,
        ...(parent_session_id ? { parent_session_id } : {}),
      }));
      const nextOffset = offset + agents.length < ordered.length ? offset + agents.length : null;
      const result = { total: ordered.length, returned: agents.length, offset, limit, next_offset: nextOffset, agents };
      return textResult(JSON.stringify(result, null, 2), result);
    },
    renderCall(_args: any, theme: Theme) { return new Text(theme.fg("toolTitle", theme.bold("list_agents")), 0, 0); },
    renderResult(result: any, options: any, theme: Theme) {
      const agents = result.details?.agents || [];
      const total = result.details?.total ?? agents.length;
      if (!options.expanded) return new Text(theme.fg("success", `✓ ${agents.length} of ${total} agents`), 0, 0);
      return new Text(result.content?.[0]?.text || JSON.stringify(result.details, null, 2), 0, 0);
    },
  });

  pi.registerTool({
    name: "read_agent_response",
    label: "Read Agent Response",
    description: "Read one current-session agent's latest final raw text response. Tool calls and intermediate assistant text are excluded.",
    parameters: Type.Object({ target: Type.String({ description: "Session-owned agent task name." }) }),
    async execute(_id: string, params: any, _signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      try {
        const result = manager.readAgentResponse(cleanTarget(params.target), parentSessionId(ctx));
        return boundedTextResult(JSON.stringify(result, null, 2), { agent_name: result.agent_name, status: result.status });
      } catch (error) {
        throw new Error(`read_agent_response failed: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
    renderCall(args: any, theme: Theme) {
      return new Text(theme.fg("toolTitle", theme.bold("read_agent_response ")) + theme.fg("accent", args.target || "?"), 0, 0);
    },
    renderResult(result: any, _options: any, theme: Theme) {
      if (result.isError) return new Text(theme.fg("error", "✗ read failed"), 0, 0);
      return new Text(theme.fg("success", `✓ ${result.details?.agent_name || "response"}`), 0, 0);
    },
  });

  if (!process.env.PI_SUBAGENT_ID) pi.registerTool({
    name: "broadcast_subagents",
    label: "Broadcast to Subagents",
    description: "Steer all active direct subagents owned by this session with the same message. Never contacts other sessions or reopens finished or paused workers. Returns per-worker routing outcomes, not proof that workers read or acted on the message.",
    parameters: Type.Object({
      message: Type.String({ minLength: 1, description: "Message to send to your active subagents." }),
    }, { additionalProperties: false }),
    async execute(id, { message }, signal, _onUpdate, ctx) {
      if (!message.trim()) throw new Error("Broadcast message must not be blank.");
      const outcomes = await manager.broadcastSubagents(parentSessionId(ctx), message, id, signal);
      if (!outcomes.length) return textResult("No active subagents.", { outcomes });
      const lines = outcomes.map(({ task_name, status, reason }) => `${task_name}  ${status}${reason ? ` — ${reason}` : ""}`);
      lines.push("", "A routing receipt does not establish that the worker read or acted on the message.");
      return textResult(lines.join("\n"), { outcomes });
    },
  });

  pi.registerTool({
    name: "steer_subagent",
    label: "Steer Subagent",
    description: "Send a message to a session-owned agent. Steers the current run when active; otherwise starts a new turn.",
    parameters: Type.Object({
      target: Type.String({ description: "Session-owned agent task name." }),
      message: Type.String({ description: "Message text to send." }),
    }),
    async execute(_id: string, params: any, _signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      try {
        const result = await manager.sendMessage(parentSessionId(ctx), cleanTarget(params.target), params.message, _id);
        return textResult(result.delivery === "steer" ? "Message steered into the running agent." : "Message started a new agent turn.", { target: params.target, ...result });
      } catch (error) {
        throw new Error(`steer_subagent failed: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
    renderCall(args: any, theme: Theme) { return new Text(theme.fg("toolTitle", theme.bold("steer_subagent ")) + theme.fg("accent", args.target || "?"), 0, 0); },
    renderResult(result: any, _options: any, theme: Theme) {
      if (result.isError) return new Text(theme.fg("error", "✗ send failed"), 0, 0);
      return new Text(theme.fg("success", result.details?.delivery === "steer" ? "✓ steered" : "✓ started"), 0, 0);
    },
  });

  pi.registerTool({
    name: "interrupt_agent",
    label: "Interrupt Agent",
    description: "Abort a session-owned agent's current turn while keeping its session available for later steer_subagent calls.",
    parameters: Type.Object({ target: Type.String({ description: "Session-owned agent task name." }) }),
    async execute(_id: string, params: any, _signal: AbortSignal | undefined, _onUpdate: any, ctx: any) {
      try {
        const result = await manager.interruptAgent(parentSessionId(ctx), cleanTarget(params.target));
        return textResult("Interrupt request handled.", result);
      } catch (error) {
        throw new Error(`interrupt_agent failed: ${error instanceof Error ? error.message : String(error)}`);
      }
    },
    renderCall(args: any, theme: Theme) { return new Text(theme.fg("toolTitle", theme.bold("interrupt_agent ")) + theme.fg("accent", args.target || "?"), 0, 0); },
    renderResult(result: any, _options: any, theme: Theme) {
      if (result.isError) return new Text(theme.fg("error", "✗ interrupt failed"), 0, 0);
      return new Text(theme.fg("warning", `↯ previous: ${result.details?.previous_status || "unknown"}`), 0, 0);
    },
  });

  async function openAgentOverlay(ctx: any, task: string, scopeId = parentSessionId(ctx), includeAll = false) {
    if (ctx.mode !== "tui") {
      ctx.ui.notify("Subagent overlays require interactive TUI mode.", "warning");
      return;
    }
    let info: AgentInfo;
    try { info = manager.getAgentInfo(task, scopeId); }
    catch (error) { ctx.ui.notify(error instanceof Error ? error.message : String(error), "error"); return; }

    while (true) {
      const navigation = await ctx.ui.custom((tui: any, theme: any, _keybindings: any, done: any) => new SubagentPeekOverlay(tui, theme, info, done, {
        settings: SettingsManager.inMemory(pi.getSettings()),
        toolsExpanded: ctx.ui.getToolsExpanded(),
      }), {
        overlay: true,
        overlayOptions: { anchor: "right-center", width: "45%", minWidth: 50, maxHeight: 60, margin: { right: 2, top: 2, bottom: 2 } },
      });
      if (navigation !== "previous" && navigation !== "next") return;

      const currentSessionId = parentSessionId(ctx);
      const entries = manager.listAgents(undefined, currentSessionId, includeAll);
      if (entries.length < 2) return;
      const currentIndex = entries.findIndex((entry) =>
        entry.agent_name === info.canonicalName &&
        (entry.parent_session_id || currentSessionId) === info.parentSessionId
      );
      if (currentIndex === -1) return;
      const offset = navigation === "next" ? 1 : -1;
      const next = entries[(currentIndex + offset + entries.length) % entries.length];
      info = manager.getAgentInfo(next.agent_name, next.parent_session_id || currentSessionId);
    }
  }

  async function pickAgent(ctx: any): Promise<{ task: string; parentSessionId: string; includeAll: boolean } | undefined> {
    const currentSessionId = parentSessionId(ctx);
    return await ctx.ui.custom((tui: any, theme: any, _keybindings: any, done: any) => {
      let selected = 0;
      let showAll = false;
      let cached: string[] | undefined;
      let cachedWidth: number | undefined;
      const fg = theme.fg.bind(theme);
      const pageSize = 10;
      const refresh = () => { cached = undefined; tui.requestRender(); };
      const agents = () => manager.listAgents(undefined, currentSessionId, showAll);
      return {
        render(width: number): string[] {
          if (cached && cachedWidth === width) return cached;
          const entries = agents();
          if (selected >= entries.length) selected = Math.max(0, entries.length - 1);
          const scopeLabel = showAll ? "all sessions" : "this session";
          const lines = [fg("accent", "─".repeat(width)), fg("accent", theme.bold(" Subagents")) + fg("dim", ` (${entries.length}, ${scopeLabel})`), ""];
          if (!entries.length) lines.push(fg("dim", showAll ? "No subagents found." : "No subagents for this session. Press tab to show all."));
          const viewStart = entries.length > pageSize ? Math.max(0, Math.min(selected - Math.floor(pageSize / 2), entries.length - pageSize)) : 0;
          const viewEnd = Math.min(viewStart + pageSize, entries.length);
          const statusWidth = 11;
          const durationWidth = 6;
          const thinkingWidth = 7;
          const fixedWidth = 2 + statusWidth + durationWidth + thinkingWidth + 4 + (showAll ? 9 : 0);
          const nameWidth = Math.min(28, Math.max(8, width - fixedWidth - 8));
          const modelWidth = Math.max(0, Math.min(28, width - fixedWidth - nameWidth));
          if (viewStart > 0) lines.push(fg("dim", `  ↑ ${viewStart} more`));
          for (let index = viewStart; index < viewEnd; index++) {
            const entry = entries[index];
            const info = manager.getAgentInfo(entry.agent_name, entry.parent_session_id || currentSessionId);
            const pointer = index === selected ? fg("accent", "› ") : "  ";
            const name = formatColumn(entry.agent_name, nameWidth);
            const sessionId = entry.parent_session_id || "";
            const parent = showAll ? ` ${sessionId.slice(-8)}` : "";
            const details = [
              formatColumn(runtimeLabel(info), durationWidth),
              formatColumn(info.modelId || "unknown", modelWidth),
              formatColumn(info.thinking || "off", thinkingWidth),
            ].join(" ");
            lines.push(pointer + fg(index === selected ? "accent" : "text", name) + " " + fg(entry.agent_status === "failed" ? "error" : entry.agent_status === "completed" ? "success" : "warning", entry.agent_status.padEnd(statusWidth)) + " " + fg("dim", details + parent));
            const template = `Template: ${info.agentType || "none"}`;
            const preview = entry.last_task_message ? ` · ${entry.last_task_message.replace(/\s+/g, " ")}` : "";
            lines.push("  " + fg("dim", truncateToWidth(template + preview, Math.max(0, width - 4))));
          }
          if (viewEnd < entries.length) lines.push(fg("dim", `  ↓ ${entries.length - viewEnd} more`));
          lines.push("", fg("dim", "enter: open  tab: this/all sessions  r: refresh  q/esc: close"));
          cached = lines.map((line) => truncateToWidth(line, width));
          cachedWidth = width;
          return cached;
        },
        handleInput(data: string) {
          const entries = agents();
          if (matchesKey(data, "escape") || data === "q") { done(undefined); return; }
          if (matchesKey(data, "tab") || data === "\t") { showAll = !showAll; selected = 0; refresh(); return; }
          if (data === "r") { refresh(); return; }
          if (matchesKey(data, "down") || data === "j") { selected = Math.min(entries.length - 1, selected + 1); refresh(); return; }
          if (matchesKey(data, "up") || data === "k") { selected = Math.max(0, selected - 1); refresh(); return; }
          if (matchesKey(data, "return") && entries[selected]) {
            done({ task: entries[selected].agent_name, parentSessionId: entries[selected].parent_session_id || currentSessionId, includeAll: showAll });
          }
        },
        invalidate() { cached = undefined; },
      };
    });
  }

  const browseAgents = async (ctx: any) => {
    if (ctx.mode !== "tui") {
      ctx.ui.notify("Subagent overlays require interactive TUI mode.", "warning");
      return;
    }
    const selected = await pickAgent(ctx);
    if (selected) await openAgentOverlay(ctx, selected.task, selected.parentSessionId, selected.includeAll);
  };

  const shortcut = loadSubagentConfig().shortcut?.trim();
  if (shortcut) {
    pi.registerShortcut(shortcut as KeyId, {
      description: "Browse subagents",
      handler: browseAgents,
    });
  }

  pi.registerCommand("pause", {
    description: "Save parent and subagents; --status, --discard, or --exit",
    allowedWhilePaused: true,
    handler: async (args: string, ctx: any) => {
      suspension.setCommandContext(ctx);
      try {
        const option = args.trim();
        if (option === "--status") { ctx.ui?.notify?.(suspension.status(), "info"); return; }
        if (option === "--discard") { await suspension.discard(ctx); ctx.ui?.notify?.(suspension.status(), "info"); return; }
        if (option && option !== "--exit") throw new Error("Usage: /pause [--exit|--status|--discard]");
        await suspension.pause(ctx, option === "--exit");
      } catch (error) { ctx.ui?.notify?.(`Not saved: ${error instanceof Error ? error.message : String(error)}`, "error"); }
    },
  });
  pi.registerCommand("unpause", {
    description: "Restore saved parent and subagent work",
    allowedWhilePaused: true,
    handler: async (args: string, ctx: any) => {
      suspension.setCommandContext(ctx);
      try {
        if (args.trim()) throw new Error("Usage: /unpause");
        await suspension.unpause(ctx);
      } catch (error) { ctx.ui?.notify?.(`Resume incomplete: ${error instanceof Error ? error.message : String(error)}`, "error"); }
    },
  });

  pi.registerCommand("subagents", {
    allowedWhilePaused: true,
    description: "Browse subagents",
    handler: async (_args, ctx) => { suspension.setCommandContext(ctx); await browseAgents(ctx); },
  });

  if (startup) return startSession(startup.event, startup.ctx);
}
