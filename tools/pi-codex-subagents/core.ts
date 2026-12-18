import { spawn, spawnSync, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { StringDecoder } from "node:string_decoder";
import { fileURLToPath } from "node:url";
import * as fs from "node:fs";
import * as net from "node:net";
import * as os from "node:os";
import * as path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { CONFIG_DIR_NAME, DefaultPackageManager, getAgentDir, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import {
  CONTROL_COMMAND, CONTROL_VERSION, CONTINUATION_MESSAGE, controlRecord, hasUnresolvedInputs,
  assertSessionAuthority, type ControlRequest, type SavedSession,
} from "./handoff.js";
import {
  LINK_COMMAND, LINK_CONTROL_ENTRY, LINK_REPLY_NOTIFY, LINK_TIMEOUT_MS, LINK_VERSION, PEER_NOTIFY, CHILD_LINK_TOOLS,
  admittedLink, isLinkDelivery, linkFailure, type LinkCommand, type LinkDelivery,
  type LinkResult, type LinkStatus, type LinkWorkerAddress, type NativeLinkWorkerAddress, type PeerRequest,
} from "./link.js";
import {
  EXTENSION_COMMAND, EXTENSION_NOTIFY, EXTENSION_TIMEOUT_MS, ExtensionChannelError,
  channelFailure, channelName, channelResult, jsonValue, parseChannelWire,
  type ChannelReply, type JsonValue, type WorkerOrigin,
} from "./extension-channel.js";
import { parseStreamingJson, type AssistantMessage } from "@earendil-works/pi-ai";
import { WaitTimeout } from "./wait.js";

import { PACKAGE_BASENAME, SUBAGENT_DIR, ensureChildPromptFile, readChildPrompt } from "./child-prompt.js";
import { isPrivateRuntimeDirectory, subagentRuntimeDirectory } from "./runtime-directory.js";
export { PACKAGE_BASENAME, SUBAGENT_DIR } from "./child-prompt.js";

// Pi's CLI owns the factories, but does not publicly export their names.
// Keep this approved list aligned with supported Pi CLI releases.
export const CHILD_BUILTIN_EXTENSION_NAMES = ["llama.cpp", "codemode", "tool-search", "mcp"] as const;
const CONFIG_PATH = path.join(SUBAGENT_DIR, "config.json");
const AGENTS_DIR = path.join(SUBAGENT_DIR, "agents");
const runtimeDirectory = subagentRuntimeDirectory(PACKAGE_BASENAME);
const LEGACY_RUNS_DIR = path.join(runtimeDirectory.legacyRoot, "runs");
const LEGACY_SOCKET_DIR = path.join(runtimeDirectory.legacyRoot, "sockets");
const SOCKET_DIR = runtimeDirectory.socketDirectory;

export const DEFAULT_STARTUP_TIMEOUT_MS = 15_000;
export const DEFAULT_RETENTION_DAYS = 7;
export const DEFAULT_MODEL_RESPONSE_TIMEOUT_MS = 10 * 60_000;
const ACTIVITY_PERSIST_INTERVAL_MS = 5_000;
export const DEFAULT_THINKING = "high";
export const DEFAULT_TOOLS = "read,bash,grep,find,ls";

export const THINKING_LEVELS = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;
const FINAL_STATUSES = new Set<AgentRuntimeStatus>(["completed", "failed", "interrupted"]);

export type ThinkingLevel = (typeof THINKING_LEVELS)[number];
export type AgentRuntimeStatus = "starting" | "running" | "suspended" | "completed" | "failed" | "interrupted";

export interface SubagentBroadcastOutcome {
  task_name: string;
  status: "queued" | "handled" | "skipped" | "failed" | "unknown";
  reason?: string;
}

export interface DirectSkillRoute {
  agentType: string;
  proposalOnly?: boolean;
}

export interface SubagentConfig {
  shortcut?: string;
  storageDir?: string;
  retentionDays?: number;
  models?: string[];
  modelsFromEnabledModels?: boolean;
  modelGuidance?: string;
  modelResponseTimeoutMs?: number;
  directSkillRoutes?: Record<string, DirectSkillRoute>;
  defaults?: {
    skills?: string[];
    extensions?: string[];
  };
}

export interface AgentDefinition {
  name: string;
  description?: string;
  hint?: string;
  questions?: string;
  provider?: string;
  model?: string;
  thinking?: ThinkingLevel;
  tools?: string;
  skills?: string[];
  extensions?: string[];
  disabledExtensions?: string[];
  prompt?: string;
}

export interface ChildProcessOwnership {
  pid: number;
  processIdentity: string;
  token: string;
  ownerPid: number;
  ownerProcessIdentity?: string;
  startedAt: number;
}

export interface ForkFrom {
  session_id: string;
  through_entry_id: string;
}

export type { NativeLinkWorkerAddress } from "./link.js";
type PeerEpisodeRequest = { id: string; worker: LinkWorkerAddress }
  | { id: string; reference: LinkDelivery; native?: NativeLinkWorkerAddress };
const NATIVE_LINK_CHANNEL = "pi-link:native-followup:v1";

export interface AgentInfo {
  id: string;
  taskName: string;
  canonicalName: string;
  parentSessionId: string;
  parentSessionFile?: string;
  agentType?: string;
  provider: string;
  modelId: string;
  model: string;
  thinking?: ThinkingLevel;
  tools?: string;
  skills?: string[];
  skillPaths?: string[];
  extensions?: string[];
  extensionPaths?: string[];
  disabledExtensions?: string[];
  /** Parent's resolved trust decision, retained even with a cwd override and on worker recreation. */
  projectTrusted?: boolean;
  cwd: string;
  sessionFile: string;
  /** Actual native child identity; distinct from the managed task ID. */
  sessionId?: string;
  forkFrom?: ForkFrom;
  infoFile: string;
  logFile: string;
  createdAt: number;
  updatedAt: number;
  startedAt?: number;
  completedAt?: number;
  lastActivity?: number;
  messageCount: number;
  status: AgentRuntimeStatus;
  lastTaskMessage?: string;
  finalResponse?: string;
  error?: string;
  childProcess?: ChildProcessOwnership;
  /** Keeps saved work out of retention cleanup; the group manifest owns its payload. */
  suspensionGeneration?: string;
  admission?: "started" | "queued" | "handled" | "rejected" | "unknown";
  /** Peer-only continuation ownership survives native pause/recreation. Parent waits retain their own result. */
  peerEpisode?: { parentResult: AgentResponseEntry; requests: PeerEpisodeRequest[]; escalation?: string };
}

export interface AgentListEntry {
  agent_name: string;
  agent_status: AgentRuntimeStatus;
  last_task_message: string | null;
  parent_session_id?: string;
}

export interface AgentResponseEntry {
  agent_name: string;
  status: AgentRuntimeStatus;
  finalResponse?: string;
  error?: string;
  last_task_message: string | null;
}

export interface SpawnAgentParams {
  task_name: string;
  message: string;
  fork_from?: ForkFrom;
  agent_type?: string;
  skills?: string[];
  loadedSkillPaths?: Record<string, string>;
  cwd: string;
  parentSessionId: string;
  parentSessionFile?: string;
  inheritedProvider: string;
  inheritedModelId: string;
  inheritedThinking?: ThinkingLevel;
  inheritedTools?: string;
  projectTrusted?: boolean;
  model?: { provider: string; modelId: string };
  thinking?: ThinkingLevel;
  templatePromptPosition?: "before" | "after";
  admittedToolCallId?: string;
}

interface PendingRequest {
  resolve: (data: any) => void;
  reject: (error: Error) => void;
  timer?: ReturnType<typeof setTimeout>;
}

interface LiveAgent {
  info: AgentInfo;
  proc: ChildProcessWithoutNullStreams;
  broadcaster: EventBroadcaster;
  logger: SessionLogger;
  pending: Map<string, PendingRequest>;
  reqId: number;
  stderr: string;
  expectedExit: boolean;
  processFinished: boolean;
  finalizedRun: boolean;
  exitPromise: Promise<void>;
  resolveExit: () => void;
  termination?: Promise<void>;
  candidateResponse: string;
  candidateError?: string;
  candidateReported?: boolean;
  candidateParentOwned?: boolean;
  modelResponseTimer?: ReturnType<typeof setTimeout>;
  lastActivityPersistedAt: number;
  handoffGeneration?: string;
  restoredHeld?: boolean;
  releasing?: boolean;
  settledWhileReleasing?: boolean;
  controlGeneration?: string;
  restoreFailure?: string;
  startup?: Promise<void>;
  /** Keep the RPC process until admitted-message receipts have been read. */
  linkDeliveries: number;
  extensionPending: Map<string, (reply: ChannelReply) => void>;
  extensionDeliveries: number;
}

export interface AgentCompletionEvent {
  /** Informational text shares delivery/pause ownership, never completion waits. */
  commentary?: string;
  /** A terminating tool can settle on text already delivered as commentary. */
  finalResponseReported?: true;
  /** Peer escalation/failure delivery is independent of parent assignment waits. */
  attention?: true;
  id: string;
  parentSessionId: string;
  agentName: string;
  status: AgentRuntimeStatus;
  finalResponse?: string;
  error?: string;
  createdAt: number;
}

export interface AgentActivityEvent {
  parentSessionId: string;
  agentName: string;
  active: boolean;
}

export interface AgentManagerOptions {
  onExtensionRequest?: (event: { ownerSessionId: string; origin: WorkerOrigin; channel: string; payload: JsonValue }) => Promise<ChannelReply>;
  onLinkReply?: (event: { ownerSessionId: string; worker: LinkWorkerAddress; reference: LinkDelivery; message: string }) => Promise<LinkResult>;
  onActivityChange?: (event: AgentActivityEvent) => void;
  onUnclaimedCompletion?: (event: AgentCompletionEvent) => void;
  modelResponseTimeoutMs?: number;
}

interface Waiter {
  parentSessionId: string;
  targets?: Set<string>;
  resolve: (event?: AgentCompletionEvent) => void;
}

export interface CompletionState {
  mailbox: AgentCompletionEvent[];
  delivered: string[];
  targets: string[];
}

class RpcRequestError extends Error {
  readonly outcome: "rejected" | "unknown";
  constructor(message: string, outcome: "rejected" | "unknown") {
    super(message);
    this.outcome = outcome;
  }
}

export function formatAgentError(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error);
  const errno = error && typeof error === "object" ? (error as { errno?: unknown }).errno : undefined;
  const edquot = os.constants.errno.EDQUOT;
  const quotaExceeded = (typeof edquot === "number" && (errno === edquot || errno === -edquot || message.includes(`system error -${edquot}`)))
    || (error && typeof error === "object" && (error as { code?: unknown }).code === "EDQUOT")
    || /\bEDQUOT\b/.test(message);
  return quotaExceeded && !/disk quota exceeded/i.test(message)
    ? `${message}\nCause: Disk quota exceeded (EDQUOT).`
    : message;
}

function abortError(signal?: AbortSignal): Error {
  return signal?.reason instanceof Error ? signal.reason : new Error("Wait canceled.");
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw abortError(signal);
}

function expandHome(value: string): string {
  return value === "~" ? os.homedir() : value.startsWith("~/") ? path.join(os.homedir(), value.slice(2)) : value;
}

function stringList(value: unknown): string[] | undefined {
  const entries = Array.isArray(value)
    ? value.filter((entry): entry is string => typeof entry === "string")
    : typeof value === "string"
      ? value.split(",")
      : [];
  const normalized = entries.map((entry) => entry.trim()).filter(Boolean);
  return normalized.length ? normalized : undefined;
}

function isThinkingLevel(value: unknown): value is ThinkingLevel {
  return typeof value === "string" && (THINKING_LEVELS as readonly string[]).includes(value);
}

function normalizeDirectSkillRoutes(value: unknown): Record<string, DirectSkillRoute> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const entries = Object.entries(value as Record<string, unknown>)
    .map(([rawSkill, route]) => ({ skill: rawSkill.trim(), route }))
    .filter(({ skill }) => skill.length > 0);
  const counts = new Map<string, number>();
  for (const { skill } of entries) counts.set(skill, (counts.get(skill) ?? 0) + 1);

  const routes: Record<string, DirectSkillRoute> = {};
  for (const { skill, route: value } of entries) {
    if (counts.get(skill) !== 1 || !value || typeof value !== "object" || Array.isArray(value)) continue;
    const route = value as Record<string, unknown>;
    if (typeof route.agentType !== "string" || !route.agentType.trim()) continue;
    routes[skill] = {
      agentType: route.agentType.trim(),
      ...(route.proposalOnly === true ? { proposalOnly: true } : {}),
    };
  }
  return routes;
}

function normalizeConfig(value: unknown): SubagentConfig {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const raw = value as Record<string, unknown>;
  const directSkillRoutes = normalizeDirectSkillRoutes(raw.directSkillRoutes);
  const defaultsRaw = raw.defaults && typeof raw.defaults === "object" && !Array.isArray(raw.defaults)
    ? raw.defaults as Record<string, unknown>
    : undefined;
  const defaults = defaultsRaw ? {
    ...(stringList(defaultsRaw.skills) ? { skills: stringList(defaultsRaw.skills) } : {}),
    ...(stringList(defaultsRaw.extensions) ? { extensions: stringList(defaultsRaw.extensions) } : {}),
  } : undefined;
  const retentionDays = typeof raw.retentionDays === "number" && Number.isFinite(raw.retentionDays) && raw.retentionDays >= 0
    ? raw.retentionDays
    : undefined;
  const modelResponseTimeoutMs = typeof raw.modelResponseTimeoutMs === "number"
    && Number.isFinite(raw.modelResponseTimeoutMs)
    && raw.modelResponseTimeoutMs >= 0
    ? raw.modelResponseTimeoutMs
    : undefined;
  return {
    ...(typeof raw.shortcut === "string" && raw.shortcut.trim() ? { shortcut: raw.shortcut.trim() } : {}),
    ...(typeof raw.storageDir === "string" && raw.storageDir.trim() ? { storageDir: raw.storageDir.trim() } : {}),
    ...(retentionDays !== undefined ? { retentionDays } : {}),
    ...(stringList(raw.models) ? { models: stringList(raw.models) } : {}),
    ...(raw.modelsFromEnabledModels === true ? { modelsFromEnabledModels: true } : {}),
    ...(typeof raw.modelGuidance === "string" && raw.modelGuidance.trim() ? { modelGuidance: raw.modelGuidance.trim() } : {}),
    ...(modelResponseTimeoutMs !== undefined ? { modelResponseTimeoutMs } : {}),
    ...(Object.keys(directSkillRoutes).length ? { directSkillRoutes } : {}),
    ...(defaults && Object.keys(defaults).length ? { defaults } : {}),
  };
}

export function loadSubagentConfig(): SubagentConfig {
  try {
    if (fs.existsSync(CONFIG_PATH)) return normalizeConfig(JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8")));
  } catch {}
  return {};
}

export function getRunsDir(): string {
  const configured = loadSubagentConfig().storageDir;
  if (configured) {
    const expanded = expandHome(configured);
    return path.isAbsolute(expanded) ? expanded : path.resolve(SUBAGENT_DIR, expanded);
  }
  return path.join(SUBAGENT_DIR, "runs");
}

function ensurePrivateDir(directory: string, enforceMode = false): void {
  const existed = fs.existsSync(directory);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  if (process.platform !== "win32" && (enforceMode || !existed)) fs.chmodSync(directory, 0o700);
}

function ensureBaseDirs(): void {
  fs.mkdirSync(AGENTS_DIR, { recursive: true });
  ensureChildPromptFile();
  ensurePrivateDir(getRunsDir(), !loadSubagentConfig().storageDir);
  ensureSocketDirectory();
}

function ensureSocketDirectory(): void {
  if (runtimeDirectory.ensure) runtimeDirectory.ensure();
  else ensurePrivateDir(SOCKET_DIR, true);
}

const SCOPE_DIR_PATTERN = /^[0-9a-f]{24}$/;
const AGENT_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const OUTPUT_FILE_PATTERN = /^\d+-[0-9a-f-]{36}\.txt$/i;
const TASK_LOCK_PATTERN = /^\.task-[0-9a-f]{24}\.lock$/;

function isAgentArtifact(name: string, agentId: string): boolean {
  return name === `${agentId}.jsonl`
    || name === `${agentId}.info.json`
    || name === `${agentId}.log`
    || name === `${agentId}.fork`
    || new RegExp(`^${agentId}\\.info\\.json\\.\\d+\\.tmp$`).test(name);
}

function pruneScope(directory: string, cutoff: number): void {
  const entries = fs.readdirSync(directory, { withFileTypes: true });

  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.endsWith(".info.json")) continue;
    const agentId = entry.name.slice(0, -".info.json".length);
    if (!AGENT_ID_PATTERN.test(agentId)) continue;
    const info = readInfoFile(path.join(directory, entry.name));
    const agentEntries = entries.filter((candidate) => isAgentArtifact(candidate.name, agentId));
    let latest = Math.max(info?.lastActivity ?? 0, info?.updatedAt ?? 0, info?.createdAt ?? 0);
    for (const candidate of agentEntries) {
      try { latest = Math.max(latest, fs.statSync(path.join(directory, candidate.name)).mtimeMs); } catch {}
    }
    if (info?.status === "suspended" || info?.suspensionGeneration || isRunActive(agentId) || latest >= cutoff) continue;
    let failed = false;
    for (const candidate of agentEntries.filter((candidate) => candidate.name !== entry.name)) {
      try { fs.rmSync(path.join(directory, candidate.name), { force: true, recursive: true }); } catch { failed = true; }
    }
    if (failed) continue;
    try { fs.rmSync(path.join(directory, entry.name), { force: true }); } catch {}
  }

  for (const entry of entries) {
    if (!entry.isFile() || !TASK_LOCK_PATTERN.test(entry.name)) continue;
    const lockFile = path.join(directory, entry.name);
    try {
      if (fs.statSync(lockFile).mtimeMs >= cutoff) continue;
      const owner = JSON.parse(fs.readFileSync(lockFile, "utf8")) as { pid?: number };
      if (typeof owner.pid === "number" && processAlive(owner.pid)) continue;
    } catch {}
    try { fs.rmSync(lockFile, { force: true }); } catch {}
  }

  try { fs.rmdirSync(directory); } catch {}
}

function pruneRunsRoot(root: string, cutoff: number): void {
  let entries: fs.Dirent[];
  try { entries = fs.readdirSync(root, { withFileTypes: true }); } catch { return; }
  for (const entry of entries) {
    const target = path.join(root, entry.name);
    if (entry.name === "_outputs" && entry.isDirectory()) {
      if (readAllInfos().some((info) => info.suspensionGeneration)) continue;
      let outputs: fs.Dirent[];
      try { outputs = fs.readdirSync(target, { withFileTypes: true }); } catch { continue; }
      for (const output of outputs) {
        if (!output.isFile() || !OUTPUT_FILE_PATTERN.test(output.name)) continue;
        const outputPath = path.join(target, output.name);
        try {
          if (fs.statSync(outputPath).mtimeMs < cutoff) fs.rmSync(outputPath, { force: true });
        } catch {}
      }
      continue;
    }
    if (!entry.isDirectory() || !SCOPE_DIR_PATTERN.test(entry.name)) continue;
    try { pruneScope(target, cutoff); } catch {}
  }
}

function pruneExpiredRuns(): void {
  const retentionDays = loadSubagentConfig().retentionDays ?? DEFAULT_RETENTION_DAYS;
  if (retentionDays === 0) return;
  const cutoff = Date.now() - retentionDays * 24 * 60 * 60 * 1000;
  for (const root of runsRoots()) pruneRunsRoot(root, cutoff);
}

export function parentScopeKey(parentSessionId: string): string {
  return createHash("sha256").update(parentSessionId).digest("hex").slice(0, 24);
}

export function taskStorageKey(taskName: string): string {
  return createHash("sha256").update(taskName).digest("hex").slice(0, 24);
}

function runsRoots(): string[] {
  return [...new Set([getRunsDir(), LEGACY_RUNS_DIR])];
}

function scopeDir(parentSessionId: string): string {
  return path.join(getRunsDir(), parentScopeKey(parentSessionId));
}

function scopeDirs(parentSessionId: string): string[] {
  const key = parentScopeKey(parentSessionId);
  return runsRoots().map((root) => path.join(root, key));
}

function normalizeTaskName(name: string): string {
  const normalized = name.trim().replace(/^\/+|\/+$/g, "");
  if (!/^[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*$/.test(normalized)) {
    throw new Error("task_name must use letters, digits, underscores, dashes, and optional slash path separators");
  }
  return normalized;
}

function saveInfo(info: AgentInfo): void {
  fs.mkdirSync(path.dirname(info.infoFile), { recursive: true });
  info.updatedAt = Date.now();
  const temporary = `${info.infoFile}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, JSON.stringify(info, null, 2));
  fs.renameSync(temporary, info.infoFile);
}

function readInfoFile(file: string): AgentInfo | undefined {
  try {
    const info = JSON.parse(fs.readFileSync(file, "utf8")) as Omit<AgentInfo, "status"> & { status: AgentRuntimeStatus | "closed"; closedAt?: number };
    if (info.status === "closed") {
      info.status = info.error ? "failed" : info.finalResponse !== undefined ? "completed" : "interrupted";
      delete info.closedAt;
    }
    return info as AgentInfo;
  } catch {
    return undefined;
  }
}

function readInfos(directory: string): AgentInfo[] {
  if (!fs.existsSync(directory)) return [];
  return fs.readdirSync(directory)
    .filter((name) => name.endsWith(".info.json"))
    .flatMap((name) => {
      const info = readInfoFile(path.join(directory, name));
      return info && typeof info.id === "string" && AGENT_ID_PATTERN.test(info.id) ? [info] : [];
    });
}

function sortInfos(infos: AgentInfo[]): AgentInfo[] {
  return infos.sort((a, b) => b.createdAt - a.createdAt || a.id.localeCompare(b.id));
}

function readScopeInfos(parentSessionId: string): AgentInfo[] {
  return sortInfos(scopeDirs(parentSessionId).flatMap(readInfos));
}

function readAllInfos(): AgentInfo[] {
  const directories = runsRoots().flatMap((root) => {
    if (!fs.existsSync(root)) return [];
    return fs.readdirSync(root, { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && SCOPE_DIR_PATTERN.test(entry.name))
      .map((entry) => path.join(root, entry.name));
  });
  return sortInfos(directories.flatMap(readInfos));
}

export function getAgent(name: string, parentSessionId: string): AgentInfo | null {
  const taskName = normalizeTaskName(name);
  return readScopeInfos(parentSessionId).find((info) => info.taskName === taskName) ?? null;
}

export function parseAgentDefinitionText(text: string, fallbackName: string): AgentDefinition {
  const match = text.match(/^---\s*\n([\s\S]*?)\n---\s*\n?/);
  const attrs: Record<string, string> = {};
  if (match) {
    for (const line of match[1].split(/\r?\n/)) {
      const entry = line.match(/^([A-Za-z0-9_-]+):\s*(.*?)\s*$/);
      if (entry) attrs[entry[1]] = entry[2].replace(/^['"]|['"]$/g, "");
    }
  }
  return {
    name: attrs.name || fallbackName,
    description: attrs.description,
    hint: attrs.hint || attrs.caller_hint,
    questions: attrs.questions?.trim() || undefined,
    provider: attrs.provider,
    model: attrs.model,
    thinking: isThinkingLevel(attrs.thinking) ? attrs.thinking : undefined,
    tools: attrs.tools,
    skills: stringList(attrs.skills),
    extensions: stringList(attrs.extensions),
    disabledExtensions: stringList(attrs.disabledExtensions),
    prompt: (match ? text.slice(match[0].length) : text).trim() || undefined,
  };
}

export function listAgentDefinitions(): AgentDefinition[] {
  ensureBaseDirs();
  const definitions: AgentDefinition[] = [];
  for (const name of fs.readdirSync(AGENTS_DIR)) {
    if (!name.endsWith(".md")) continue;
    try {
      definitions.push(parseAgentDefinitionText(fs.readFileSync(path.join(AGENTS_DIR, name), "utf8"), name.replace(/\.md$/, "")));
    } catch {}
  }
  return definitions.sort((a, b) => a.name.localeCompare(b.name));
}

export function getAgentDefinition(name?: string): AgentDefinition | undefined {
  return name ? listAgentDefinitions().find((definition) => definition.name === name) : undefined;
}

export function getAgentDefinitionsDescription(): string {
  const definitions = listAgentDefinitions();
  if (!definitions.length) return "None configured, so omit `agent_type`.";
  return definitions.map((definition) => {
    let line = `- \`${definition.name}\`${definition.description ? ` — ${definition.description}` : ""}`;
    if (definition.name === "strategist") line += " — model: always the current parent model (overrides ignored)";
    else if (definition.provider && definition.model) line += ` — model: ${definition.provider}/${definition.model}`;
    if (definition.thinking) line += ` — thinking: ${definition.thinking}`;
    if (definition.extensions?.length) line += ` — extensions: ${definition.extensions.join(", ")}`;
    if (definition.questions) line += `\n  Role questions: ${definition.questions}`;
    return definition.hint ? `${line}\n  Caller hint: ${definition.hint}` : line;
  }).join("\n");
}

function normalizeTools(tools: string | undefined): string {
  if (tools === undefined) return DEFAULT_TOOLS;
  return tools.split(",").map((tool) => tool.trim()).filter(Boolean).join(",");
}

function normalizeList(values?: string[]): string[] | undefined {
  const normalized = Array.from(new Set((values ?? []).map((value) => value.trim()).filter(Boolean)));
  return normalized.length ? normalized : undefined;
}

function findNearestSkillDirs(cwd: string): string[] {
  const directories: string[] = [];
  let current = cwd;
  while (true) {
    directories.push(path.join(current, CONFIG_DIR_NAME, "skills"));
    directories.push(path.join(current, ".agents", "skills"));
    const parent = path.dirname(current);
    if (parent === current) break;
    current = parent;
  }
  return directories;
}

function parseSkillName(content: string): string | undefined {
  const match = content.match(/^---\s*\n([\s\S]*?)\n---/);
  const frontmatter = match?.[1] ?? content.slice(0, 2048);
  return frontmatter.match(/^name:\s*["']?([^"'\n]+)["']?\s*$/m)?.[1]?.trim();
}

function resolveSkillPath(skill: string, cwd: string): string {
  const expanded = expandHome(skill);
  if (path.isAbsolute(expanded) || expanded.startsWith(".")) {
    const candidate = path.resolve(cwd, expanded);
    if (fs.existsSync(candidate)) return candidate;
    throw new Error(`Skill path not found: ${skill}`);
  }
  const npmRoot = path.join(getAgentDir(), "npm", "node_modules");
  const roots = [path.join(getAgentDir(), "skills"), path.join(os.homedir(), ".agents", "skills"), ...findNearestSkillDirs(cwd), npmRoot];
  for (const root of roots) {
    const directDirectory = path.join(root, skill);
    if (fs.existsSync(path.join(directDirectory, "SKILL.md"))) return directDirectory;
    const directMarkdown = path.join(root, `${skill}.md`);
    if (fs.existsSync(directMarkdown)) return directMarkdown;
  }
  const stack = fs.existsSync(npmRoot) ? [npmRoot] : [];
  while (stack.length) {
    const directory = stack.pop()!;
    let entries: fs.Dirent[];
    try { entries = fs.readdirSync(directory, { withFileTypes: true }); } catch { continue; }
    const skillFile = path.join(directory, "SKILL.md");
    if (fs.existsSync(skillFile)) {
      try {
        if (parseSkillName(fs.readFileSync(skillFile, "utf8")) === skill) return directory;
      } catch {}
    }
    for (const entry of entries) {
      if (!entry.isDirectory()) continue;
      if (entry.name === "node_modules" && directory !== npmRoot) continue;
      stack.push(path.join(directory, entry.name));
    }
  }
  throw new Error(`Skill not found: ${skill}`);
}

function resolveSkillPaths(skills: string[] | undefined, cwd: string, loadedSkillPaths?: Record<string, string>): string[] | undefined {
  return skills?.map((skill) => loadedSkillPaths?.[skill] ?? resolveSkillPath(skill, cwd));
}

function looksLikePath(value: string): boolean {
  return value === "~" || value.startsWith("~/") || value.startsWith(".") || path.isAbsolute(value);
}

function resolveExtensionPath(extension: string, cwd: string): string {
  if (looksLikePath(extension)) {
    const expanded = expandHome(extension);
    const resolved = path.isAbsolute(expanded) ? expanded : path.resolve(cwd, expanded);
    if (!fs.existsSync(resolved)) throw new Error(`Extension path not found: ${extension}`);
    return resolved;
  }
  const candidates = [
    path.join(cwd, CONFIG_DIR_NAME, "npm", "node_modules", extension),
    path.join(getAgentDir(), "npm", "node_modules", extension),
  ];
  const resolved = candidates.find((candidate) => fs.existsSync(candidate));
  if (!resolved) throw new Error(`Installed extension package not found: ${extension}. Install it with pi install first.`);
  return resolved;
}

function resolveExtensionPaths(extensions: string[] | undefined, cwd: string): string[] | undefined {
  return extensions?.map((extension) => resolveExtensionPath(extension, cwd));
}

function canonicalExtensionPath(entrypoint: string): string {
  if (entrypoint.startsWith("builtin:")) return entrypoint;
  return fs.realpathSync(entrypoint);
}

/** Resolve, but never import extensions here: exclusions must precede factories and hooks. */
export async function resolveChildExtensionPaths(info: Pick<AgentInfo, "cwd" | "projectTrusted" | "extensionPaths" | "disabledExtensions">): Promise<string[]> {
  const agentDir = getAgentDir();
  const settingsManager = SettingsManager.create(info.cwd, agentDir, { projectTrusted: info.projectTrusted ?? false });
  // Older supported resolvers ignore this newer optional property and have no
  // built-in extension resources; keep their existing package discovery intact.
  const packageOptions = { cwd: info.cwd, agentDir, settingsManager, builtinExtensions: [...CHILD_BUILTIN_EXTENSION_NAMES] };
  const packages = new DefaultPackageManager(packageOptions);
  const discovered = await packages.resolve();
  const explicit = await packages.resolveExtensionSources(info.extensionPaths ?? [], { temporary: true });
  const disabled = info.disabledExtensions ?? [];
  const disabledPaths = new Set(disabled.filter(looksLikePath).map(value => {
    const expanded = expandHome(value);
    const absolute = path.resolve(info.cwd, expanded);
    return fs.existsSync(absolute) ? canonicalExtensionPath(absolute) : absolute;
  }));
  const helper = canonicalExtensionPath(fileURLToPath(new URL("./child-helper.ts", import.meta.url)));
  const packageEntrypoints = new Map<string, Set<string>>();
  const selected = new Set<string>();
  for (const resource of [...explicit.extensions, ...discovered.extensions]) {
    if (!resource.enabled) continue;
    const entrypoint = canonicalExtensionPath(resource.path);
    if (entrypoint === helper || disabledPaths.has(entrypoint) || disabled.includes(entrypoint)) continue;
    let denied = false;
    if (!entrypoint.startsWith("builtin:")) {
      // A package name identifies only its declared entrypoints, not every file
      // under its directory (in particular, not our independently loaded helper).
      let directory = path.dirname(entrypoint);
      while (true) {
        const manifest = path.join(directory, "package.json");
        if (fs.existsSync(manifest)) {
          const { name } = JSON.parse(fs.readFileSync(manifest, "utf8"));
          if (typeof name === "string" && disabled.some(value => value === name || value === name.split("/").at(-1))) {
            let entries = packageEntrypoints.get(directory);
            if (!entries) {
              const resolved = await packages.resolveExtensionSources([directory], { temporary: true });
              entries = new Set(resolved.extensions.map(value => canonicalExtensionPath(value.path)));
              packageEntrypoints.set(directory, entries);
            }
            denied = entries.has(entrypoint);
          }
          break;
        }
        const parent = path.dirname(directory);
        if (parent === directory) break;
        directory = parent;
      }
    }
    if (!denied) selected.add(entrypoint);
  }
  return [...selected];
}

export interface PeekMarker { pid: number; startedAt: number; token: string }

export function getSocketPath(agentId: string): string {
  return process.platform === "win32"
    ? `\\\\.\\pipe\\${PACKAGE_BASENAME}-${os.userInfo().username}-${agentId}`
    : path.join(SOCKET_DIR, `${agentId}.sock`);
}

function markerPath(agentId: string, kind: "active" | "peek"): string {
  return path.join(SOCKET_DIR, `${agentId}.${kind}.json`);
}

function processAlive(pid: number): boolean {
  try { process.kill(pid, 0); return true; } catch (error: any) { return error?.code === "EPERM"; }
}

function processDefinitelyGone(pid: number): boolean {
  if (!Number.isSafeInteger(pid) || pid <= 0) return true;
  try { process.kill(pid, 0); return false; } catch (error: any) { return error?.code === "ESRCH"; }
}

interface ProcessSnapshot {
  identity: string;
  tokenMatches?: boolean;
}

function hashIdentity(value: string | Buffer): string {
  return createHash("sha256").update(value).digest("hex");
}

function inspectProcess(pid: number, token?: string): ProcessSnapshot | undefined {
  if (!Number.isSafeInteger(pid) || pid <= 0 || !processAlive(pid)) return undefined;
  try {
    if (process.platform === "linux") {
      const stat = fs.readFileSync(`/proc/${pid}/stat`, "utf8");
      const fields = stat.slice(stat.lastIndexOf(")") + 2).split(" ");
      const startTicks = fields[19];
      const commandLine = fs.readFileSync(`/proc/${pid}/cmdline`);
      if (!startTicks || !commandLine.length) return undefined;
      const environment = token ? fs.readFileSync(`/proc/${pid}/environ`) : undefined;
      return {
        identity: `linux:${startTicks}:${hashIdentity(commandLine)}`,
        ...(token ? { tokenMatches: environment?.includes(Buffer.from(`PI_SUBAGENT_OWNER_TOKEN=${token}\0`)) ?? false } : {}),
      };
    }
    if (process.platform === "win32") {
      const script = `$p=Get-CimInstance Win32_Process -Filter "ProcessId = ${pid}"; if ($null -ne $p) { [Console]::Out.Write($p.CreationDate.ToUniversalTime().Ticks.ToString() + [char]0 + $p.CommandLine) }`;
      const result = spawnSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script], { encoding: "utf8", timeout: 3000 });
      const output = result.status === 0 ? result.stdout : "";
      return output ? { identity: `windows:${hashIdentity(output)}` } : undefined;
    }
    // Darwin does not reliably expose another process's environment through ps, even to its parent.
    const canVerifyToken = process.platform !== "darwin";
    const result = spawnSync("ps", [canVerifyToken ? "eww" : "ww", "-p", String(pid), "-o", "lstart=", "-o", "command="], { encoding: "utf8", timeout: 3000 });
    const output = result.status === 0 ? result.stdout.trim() : "";
    if (!output) return undefined;
    return {
      identity: `unix:${hashIdentity(output)}`,
      ...(token && canVerifyToken ? { tokenMatches: output.includes(`PI_SUBAGENT_OWNER_TOKEN=${token}`) } : {}),
    };
  } catch {
    return undefined;
  }
}

// Match verifies the recorded identity and, where available, the token;
// mismatch proves they do not identify this process. Unknown means inspection
// could not decide: denial is not proof that the process exited.
function ownershipStatus(ownership: ChildProcessOwnership): "match" | "mismatch" | "unknown" {
  const identity = inspectProcess(ownership.pid);
  if (!identity) return processDefinitelyGone(ownership.pid) ? "mismatch" : "unknown";
  if (identity.identity !== ownership.processIdentity) return "mismatch";
  const snapshot = inspectProcess(ownership.pid, ownership.token);
  if (!snapshot) return processDefinitelyGone(ownership.pid) ? "mismatch" : "unknown";
  return snapshot.identity === ownership.processIdentity && snapshot.tokenMatches !== false ? "match" : "mismatch";
}

function ownershipMatches(ownership: ChildProcessOwnership): boolean {
  return ownershipStatus(ownership) === "match";
}

function markActive(agentId: string, kind: "active" | "peek", marker: PeekMarker): void {
  fs.writeFileSync(markerPath(agentId, kind), JSON.stringify(marker, null, 2));
}

function clearActive(agentId: string, kind: "active" | "peek", owner?: Pick<PeekMarker, "pid" | "token">): void {
  const file = markerPath(agentId, kind);
  try {
    if (owner && fs.existsSync(file)) {
      const current = JSON.parse(fs.readFileSync(file, "utf8"));
      if (current.pid !== owner.pid || current.token !== owner.token) return;
    }
    fs.unlinkSync(file);
  } catch {}
}

function isActive(agentId: string, kind: "active" | "peek"): boolean {
  const file = markerPath(agentId, kind);
  try {
    if (!fs.existsSync(file)) return false;
    const marker = JSON.parse(fs.readFileSync(file, "utf8")) as PeekMarker;
    if (processAlive(marker.pid)) return true;
    clearActive(agentId, kind, marker);
  } catch {
    clearActive(agentId, kind);
  }
  return false;
}

function isRunActive(agentId: string): boolean {
  if (isActive(agentId, "active") || isActive(agentId, "peek")) return true;
  // An older parent can still be using its original socket directory. Protect
  // its runs from reconciliation and pruning, without cleaning up its markers.
  if (SOCKET_DIR === LEGACY_SOCKET_DIR || !isPrivateRuntimeDirectory(LEGACY_SOCKET_DIR)) return false;
  return ["active", "peek"].some(kind => {
    try {
      const marker = JSON.parse(fs.readFileSync(path.join(LEGACY_SOCKET_DIR, `${agentId}.${kind}.json`), "utf8"));
      return Number.isSafeInteger(marker.pid) && marker.pid > 0 && processAlive(marker.pid);
    } catch { return false; }
  });
}

export function isPeekActive(agentId: string): boolean {
  return isActive(agentId, "peek");
}

class SessionLogger {
  private stream: fs.WriteStream | null = null;
  constructor(private readonly file: string) {}
  write(level: string, category: string, message: string, data?: any): void {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    if (!this.stream) {
      const stream = fs.createWriteStream(this.file, { flags: "a" });
      stream.on("error", () => {
        if (this.stream === stream) this.stream = null;
      });
      this.stream = stream;
    }
    this.stream.write(JSON.stringify({ ts: new Date().toISOString(), level, category, message, ...(data !== undefined ? { data } : {}) }) + "\n");
    if (process.env.PI_SUBAGENT_DEBUG) console.error(`[${level}] ${category}: ${message}`, data ?? "");
  }
  info(category: string, message: string, data?: any): void { this.write("INFO", category, message, data); }
  stderr(chunk: string): void { this.write("STDERR", "pi-process", chunk.trim()); }
  close(): void { this.stream?.end(); this.stream = null; }
}

export type RpcAssistantStreamStatus = "thinking" | "streaming" | "calling";

export class RpcAssistantStreamState {
  status: RpcAssistantStreamStatus = "thinking";
  message: AssistantMessage | null = null;
  private readonly toolArguments = new Map<number, string>();

  start(message: AssistantMessage): void {
    this.message = message;
    this.status = "thinking";
    this.toolArguments.clear();
  }

  update(delta: any, cumulativeMessage?: AssistantMessage): void {
    if (cumulativeMessage?.role === "assistant") {
      this.message = cumulativeMessage;
    } else if (this.message) {
      this.applyDelta(delta);
    }
    if (delta?.type === "thinking_start" || delta?.type === "thinking_delta" || delta?.type === "thinking_end") {
      this.status = "thinking";
    } else if (delta?.type === "text_start" || delta?.type === "text_delta" || delta?.type === "text_end") {
      this.status = "streaming";
    } else if (delta?.type === "toolcall_start" || delta?.type === "toolcall_delta" || delta?.type === "toolcall_end") {
      this.status = "calling";
    }
  }

  resume(
    message: AssistantMessage,
    status: RpcAssistantStreamStatus,
    toolArguments: Array<[number, string]> = [],
  ): void {
    this.message = message;
    this.status = status;
    this.toolArguments.clear();
    for (const [index, raw] of toolArguments) {
      if (Number.isInteger(index) && index >= 0 && typeof raw === "string") this.toolArguments.set(index, raw);
    }
  }

  snapshotToolArguments(): Array<[number, string]> {
    return [...this.toolArguments.entries()];
  }

  finish(message?: AssistantMessage): void {
    if (message?.role === "assistant") this.message = message;
    this.toolArguments.clear();
  }

  clear(): void {
    this.message = null;
    this.toolArguments.clear();
  }

  private applyDelta(delta: any): void {
    if (!this.message || !Number.isInteger(delta?.contentIndex) || delta.contentIndex < 0) return;
    const index = delta.contentIndex;
    const content = this.message.content as any[];
    if (delta.type === "thinking_start") {
      content[index] = { type: "thinking", thinking: "" };
    } else if (delta.type === "thinking_delta") {
      const block = content[index]?.type === "thinking" ? content[index] : { type: "thinking", thinking: "" };
      block.thinking += typeof delta.delta === "string" ? delta.delta : "";
      content[index] = block;
    } else if (delta.type === "thinking_end") {
      content[index] = { type: "thinking", thinking: typeof delta.content === "string" ? delta.content : "" };
    } else if (delta.type === "text_start") {
      content[index] = { type: "text", text: "" };
    } else if (delta.type === "text_delta") {
      const block = content[index]?.type === "text" ? content[index] : { type: "text", text: "" };
      block.text += typeof delta.delta === "string" ? delta.delta : "";
      content[index] = block;
    } else if (delta.type === "text_end") {
      content[index] = { type: "text", text: typeof delta.content === "string" ? delta.content : "" };
    } else if (delta.type === "toolcall_start") {
      this.toolArguments.set(index, "");
      content[index] = { type: "toolCall", id: `streaming-${index}`, name: "tool", arguments: {} };
    } else if (delta.type === "toolcall_delta") {
      const raw = `${this.toolArguments.get(index) ?? ""}${typeof delta.delta === "string" ? delta.delta : ""}`;
      this.toolArguments.set(index, raw);
      const block = content[index]?.type === "toolCall"
        ? content[index]
        : { type: "toolCall", id: `streaming-${index}`, name: "tool", arguments: {} };
      block.arguments = parseStreamingJson(raw);
      content[index] = block;
    } else if (delta.type === "toolcall_end" && delta.toolCall?.type === "toolCall") {
      this.toolArguments.delete(index);
      content[index] = delta.toolCall;
    }
  }
}

class EventBroadcaster {
  private server: net.Server | null = null;
  private connections: net.Socket[] = [];
  private readonly marker: PeekMarker = { pid: process.pid, startedAt: Date.now(), token: randomUUID() };
  private status: RpcAssistantStreamStatus | "tool" | "done" = "thinking";
  private toolName?: string;
  private readonly assistantStream = new RpcAssistantStreamState();
  private userMessage: any = null;
  private readonly activeTools = new Map<string, { toolCallId: string; toolName: string; args: any; partialResult?: any; result?: any; isError?: boolean }>();

  constructor(private readonly agentId: string) {}

  start(): void {
    try {
      ensureSocketDirectory();
      markActive(this.agentId, "active", this.marker);
    } catch (error) {
      clearActive(this.agentId, "active");
      throw error;
    }
    const socketPath = getSocketPath(this.agentId);
    if (process.platform !== "win32") {
      try { if (fs.existsSync(socketPath)) fs.unlinkSync(socketPath); } catch {}
    }
    this.server = net.createServer((connection) => {
      this.connections.push(connection);
      try {
        connection.write(JSON.stringify({
          type: "sync",
          status: this.status,
          toolName: this.toolName,
          partialMessage: this.assistantStream.message,
          toolArguments: this.assistantStream.snapshotToolArguments(),
          userMessage: this.userMessage,
          activeTools: [...this.activeTools.values()],
        }) + "\n");
      } catch {}
      const remove = () => { this.connections = this.connections.filter((candidate) => candidate !== connection); };
      connection.on("close", remove);
      connection.on("error", remove);
    });
    this.server.on("listening", () => markActive(this.agentId, "peek", this.marker));
    this.server.on("error", () => this.stopSocket());
    try { this.server.listen(socketPath); } catch { this.stopSocket(); }
  }

  broadcast(event: any): void {
    if (event.type === "message_start" && event.message?.role === "user") {
      this.userMessage = event.message;
    } else if (event.type === "message_start" && event.message?.role === "assistant") {
      this.assistantStream.start(event.message);
      this.status = "thinking";
    } else if (event.type === "message_update") {
      this.assistantStream.update(event.assistantMessageEvent, event.message);
      this.status = this.assistantStream.status;
    } else if (event.type === "tool_execution_start") {
      this.status = "tool";
      this.toolName = event.toolName;
      if (event.toolCallId) {
        this.activeTools.set(event.toolCallId, {
          toolCallId: event.toolCallId,
          toolName: event.toolName,
          args: event.args,
        });
      }
    } else if (event.type === "tool_execution_update" && event.toolCallId) {
      const active = this.activeTools.get(event.toolCallId);
      if (active) active.partialResult = event.partialResult;
    } else if (event.type === "tool_execution_end" && event.toolCallId) {
      const active = this.activeTools.get(event.toolCallId);
      if (active) {
        active.result = event.result;
        active.isError = event.isError ?? false;
      }
    } else if (event.type === "message_end") {
      if (event.message?.role === "assistant") this.assistantStream.finish(event.message);
      if (event.message?.role === "toolResult" && event.message.toolCallId) {
        this.activeTools.delete(event.message.toolCallId);
      }
      this.assistantStream.clear();
      this.userMessage = null;
    } else if (event.type === "agent_settled") {
      this.assistantStream.clear();
      this.userMessage = null;
      this.activeTools.clear();
      this.status = "done";
      this.toolName = undefined;
    }
    const line = JSON.stringify(event) + "\n";
    for (const connection of this.connections) {
      try { connection.write(line); } catch {}
    }
  }

  private stopSocket(): void {
    clearActive(this.agentId, "peek", this.marker);
    for (const connection of this.connections) {
      try { connection.destroy(); } catch {}
    }
    this.connections = [];
    try { this.server?.close(); } catch {}
    this.server = null;
    if (process.platform !== "win32") {
      try { if (fs.existsSync(getSocketPath(this.agentId))) fs.unlinkSync(getSocketPath(this.agentId)); } catch {}
    }
  }

  stop(): void {
    clearActive(this.agentId, "active", this.marker);
    this.stopSocket();
  }
}

export class RpcJsonlDecoder {
  private readonly decoder = new StringDecoder("utf8");
  private buffer = "";

  push(chunk: Buffer | string): string[] {
    this.buffer += typeof chunk === "string" ? chunk : this.decoder.write(chunk);
    const lines: string[] = [];
    while (true) {
      const index = this.buffer.indexOf("\n");
      if (index === -1) break;
      let line = this.buffer.slice(0, index);
      this.buffer = this.buffer.slice(index + 1);
      if (line.endsWith("\r")) line = line.slice(0, -1);
      lines.push(line);
    }
    return lines;
  }

  end(): string[] {
    this.buffer += this.decoder.end();
    if (!this.buffer) return [];
    const line = this.buffer.endsWith("\r") ? this.buffer.slice(0, -1) : this.buffer;
    this.buffer = "";
    return [line];
  }
}

function extractTextFromMessage(message: any): string {
  const content = message?.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.filter((part) => part?.type === "text" && typeof part.text === "string").map((part) => part.text).join("\n\n");
}

function previewText(text: string | undefined, maxLength = 180): string | null {
  if (!text) return null;
  const normalized = text.replace(/\s+/g, " ").trim();
  return normalized.length <= maxLength ? normalized : `${normalized.slice(0, Math.max(0, maxLength - 1))}…`;
}

function getPiCommand(): { command: string; prefixArgs: string[] } {
  if (process.env.PI_SUBAGENT_PI_BIN) return { command: process.env.PI_SUBAGENT_PI_BIN, prefixArgs: [] };
  const currentEntry = process.argv[1];
  if (currentEntry && fs.existsSync(currentEntry)) return { command: process.execPath, prefixArgs: [...process.execArgv, currentEntry] };
  return { command: process.execPath, prefixArgs: [] };
}

function canonicalAgentName(target: string): string {
  return target.startsWith("/") ? target : `/${target}`;
}

function targetMatches(event: AgentCompletionEvent, targets?: Set<string>): boolean {
  return !targets || targets.has(event.agentName);
}

export function consumeFirstMatchingMailboxEvent(events: AgentCompletionEvent[], parentSessionId: string, targets?: Set<string>): AgentCompletionEvent | undefined {
  const index = events.findIndex((event) => !event.attention && event.commentary === undefined && event.parentSessionId === parentSessionId && targetMatches(event, targets));
  if (index === -1) return undefined;
  return events.splice(index, 1)[0];
}

export class AgentManager {
  private readonly live = new Map<string, LiveAgent>();
  private readonly mailbox: AgentCompletionEvent[] = [];
  private waiters: Waiter[] = [];
  private readonly waitAllClaims = new Set<{
    parentSessionId: string;
    targets: Set<string>;
    suppressedEventIds: Set<string>;
  }>();
  private readonly defaultWaitAllTargets = new Map<string, Set<string>>();
  private readonly shutdownController = new AbortController();
  private readonly ownerProcessIdentity = inspectProcess(process.pid)?.identity;
  private readonly reconciliation: Promise<void>;
  private readonly pauses = new Map<string, { allowed: Set<string>; failures: string[] }>();
  private readonly submissions = new Map<string, Set<Promise<unknown>>>();
  private readonly captures = new Map<string, Record<string, SavedSession>>();
  private readonly deliveredCompletions = new Set<string>();
  private readonly ordinaryPausedChildren = new Set<string>();
  private readonly peerDeliveries = new Map<string, Promise<unknown>>();

  constructor(private readonly options: AgentManagerOptions = {}) {
    ensureBaseDirs();
    pruneExpiredRuns();
    this.reconciliation = this.reconcilePersistedChildren();
  }

  async ready(): Promise<void> {
    await this.reconciliation;
  }

  private notifyStatusChange(info: AgentInfo): void {
    try {
      this.options.onActivityChange?.({
        parentSessionId: info.parentSessionId,
        agentName: info.canonicalName,
        active: info.status === "starting" || info.status === "running",
      });
    } catch {}
  }

  private notifyUnclaimedCompletion(event: AgentCompletionEvent): void {
    if (this.pauses.has(event.parentSessionId) || this.deliveredCompletions.has(event.id)) return;
    try { this.options.onUnclaimedCompletion?.(event); } catch {}
  }

  private submit<T>(parentId: string, toolCallId: string | undefined, operation: () => Promise<T>): Promise<T> {
    const pause = this.pauses.get(parentId);
    if (pause && (!toolCallId || !pause.allowed.has(toolCallId))) {
      return Promise.reject(new Error("Subagent group is paused; only the admitted tool batch may drain."));
    }
    const pending = this.submissions.get(parentId) ?? new Set<Promise<unknown>>();
    this.submissions.set(parentId, pending);
    // Register before any asynchronous startup, restart, or preflight work can begin.
    const result = Promise.resolve().then(operation);
    pending.add(result);
    void result.then(
      () => { pending.delete(result); },
      (error: unknown) => {
        pending.delete(result);
        this.pauses.get(parentId)?.failures.push(formatAgentError(error));
      },
    );
    return result;
  }

  beginPause(parentId: string): void {
    if (!this.pauses.has(parentId)) this.pauses.set(parentId, { allowed: new Set(), failures: [] });
    else this.pauses.get(parentId)!.failures = [];
    for (const waiter of [...this.waiters]) {
      if (waiter.parentSessionId === parentId) waiter.resolve();
    }
  }

  allowDrainingToolCall(parentId: string, toolCallId: string): void {
    this.pauses.get(parentId)?.allowed.add(toolCallId);
  }

  async drainSubmissions(parentId: string): Promise<void> {
    while (this.submissions.get(parentId)?.size) {
      await Promise.allSettled([...this.submissions.get(parentId)!]);
    }
    const failures = this.pauses.get(parentId)?.failures ?? [];
    if (failures.length) throw new Error(`Subagent admission did not resolve successfully: ${failures.join("; ")}`);
  }

  endPause(parentId: string): void {
    this.pauses.delete(parentId);
    for (const info of readScopeInfos(parentId)) {
      const saved = this.captures.get(parentId)?.[info.id];
      if (info.status !== "suspended" && (!saved || !hasUnresolvedInputs(saved))) {
        const live = this.live.get(info.id);
        delete info.suspensionGeneration;
        if (live) delete live.info.suspensionGeneration;
        saveInfo(live?.info ?? info);
      }
    }
    for (const live of this.live.values()) {
      if (live.info.parentSessionId === parentId && FINAL_STATUSES.has(live.info.status)) {
        void this.terminateProcess(live).catch((error) => {
          live.logger.info("exit", "failed to dispose resumed terminal child", { error: formatAgentError(error) });
        });
      }
    }
  }

  getCompletionState(parentId: string): CompletionState {
    const mailbox = this.mailbox.filter((event) => event.parentSessionId === parentId);
    return {
      mailbox: mailbox.map((event) => ({ ...event })),
      delivered: mailbox.filter((event) => this.deliveredCompletions.has(event.id)).map((event) => event.id),
      targets: [...(this.defaultWaitAllTargets.get(parentId) ?? [])],
    };
  }

  restoreCompletionState(parentId: string, state: CompletionState): void {
    const ids = new Set(this.mailbox.map((event) => event.id));
    for (const event of state.mailbox) {
      if (event.parentSessionId !== parentId) throw new Error("Completion state belongs to another parent session.");
      if (!ids.has(event.id)) { this.mailbox.push({ ...event }); ids.add(event.id); }
    }
    for (const id of state.delivered) this.deliveredCompletions.add(id);
    this.defaultWaitAllTargets.set(parentId, new Set(state.targets));
  }

  markCompletionDelivered(id: string): void {
    const index = this.mailbox.findIndex(event => event.id === id && event.commentary !== undefined);
    // Acknowledged updates need no retained history; pending updates still survive pause.
    if (index !== -1) this.mailbox.splice(index, 1);
    else this.deliveredCompletions.add(id);
  }

  private clearChildOwnership(info: AgentInfo, expectedToken: string): void {
    const persisted = readInfoFile(info.infoFile);
    if (persisted?.childProcess?.token === expectedToken) {
      delete persisted.childProcess;
      saveInfo(persisted);
    }
    if (info.childProcess?.token === expectedToken) delete info.childProcess;
  }

  private markPersistedStartupFailed(info: AgentInfo, error: unknown): void {
    const persisted = readInfoFile(info.infoFile) ?? info;
    if (FINAL_STATUSES.has(persisted.status)) return;
    persisted.status = "failed";
    persisted.error = formatAgentError(error);
    delete persisted.finalResponse;
    delete persisted.childProcess;
    persisted.completedAt = Date.now();
    persisted.lastActivity = Date.now();
    saveInfo(persisted);
    Object.assign(info, persisted);
    this.notifyStatusChange(persisted);
  }

  private async waitForOwnedExit(ownership: ChildProcessOwnership, timeoutMs: number): Promise<boolean> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (ownershipStatus(ownership) === "mismatch") return true;
      await delay(25);
    }
    return ownershipStatus(ownership) === "mismatch";
  }

  private signalOwnedProcess(ownership: ChildProcessOwnership, signal: NodeJS.Signals): void {
    if (!ownershipMatches(ownership)) return;
    try {
      if (process.platform !== "win32") process.kill(-ownership.pid, signal);
      else process.kill(ownership.pid, signal);
    } catch {
      try { process.kill(ownership.pid, signal); } catch {}
    }
  }

  private async terminateOwnedChild(info: AgentInfo): Promise<void> {
    const ownership = info.childProcess;
    if (!ownership) return;
    const status = ownershipStatus(ownership);
    if (status === "unknown") throw new Error(`Unable to inspect owned child process for ${info.canonicalName}.`);
    if (status === "mismatch") {
      this.clearChildOwnership(info, ownership.token);
      return;
    }
    if (process.platform === "win32") {
      await new Promise<void>((resolve) => {
        const killer = spawn("taskkill", ["/pid", String(ownership.pid), "/T", "/F"], { stdio: "ignore" });
        killer.once("error", () => resolve());
        killer.once("exit", () => resolve());
      });
      await this.waitForOwnedExit(ownership, 2000);
    } else {
      this.signalOwnedProcess(ownership, "SIGTERM");
      if (!await this.waitForOwnedExit(ownership, 1000)) {
        this.signalOwnedProcess(ownership, "SIGKILL");
        await this.waitForOwnedExit(ownership, 1000);
      }
    }
    if (ownershipStatus(ownership) !== "mismatch") throw new Error(`Unable to confirm exit of owned child process for ${info.canonicalName}.`);
    this.clearChildOwnership(info, ownership.token);
  }

  private async reconcilePersistedChildren(): Promise<void> {
    for (const info of readAllInfos()) {
      const ownership = info.childProcess;
      if (!ownership) {
        if ((info.status === "starting" || info.status === "running") && !isRunActive(info.id)) {
          try {
            this.markPersistedStartupFailed(info, "Agent startup did not complete before its owning extension stopped.");
          } catch {}
        }
        continue;
      }
      try {
        // Other live managers own their workers. In particular, a sibling may
        // lack permission to read the worker environment used to verify its token.
        if (ownership.ownerPid !== process.pid) {
          const owner = inspectProcess(ownership.ownerPid);
          if (owner && (!ownership.ownerProcessIdentity || owner.identity === ownership.ownerProcessIdentity)) continue;
          if (!owner && !processDefinitelyGone(ownership.ownerPid)) continue;
        }
        const child = ownershipStatus(ownership);
        if (child === "unknown") continue;
        if (child === "match") await this.terminateOwnedChild(info);
        if (info.status === "starting" || info.status === "running") {
          info.status = "interrupted";
          info.lastActivity = Date.now();
          saveInfo(info);
          this.notifyStatusChange(info);
        }
        this.clearChildOwnership(info, ownership.token);
      } catch {}
    }
  }

  spawnAgent(params: SpawnAgentParams): Promise<{ task_name: string; nickname: null }> {
    return this.submit(params.parentSessionId, params.admittedToolCallId, () => this.spawnAdmittedAgent(params));
  }

  private async spawnAdmittedAgent(params: SpawnAgentParams): Promise<{ task_name: string; nickname: null }> {
    await this.reconciliation;
    const taskName = normalizeTaskName(params.task_name);
    const definition = getAgentDefinition(params.agent_type);
    if (params.agent_type && !definition) throw new Error(`Agent template not found: ${params.agent_type}`);
    const templateModel = definition?.provider && definition.model ? { provider: definition.provider, modelId: definition.model } : undefined;
    const parentModel = { provider: params.inheritedProvider, modelId: params.inheritedModelId };
    // Strategist is a role invariant, not a template default: every spawn route reaches this point.
    const { provider, modelId } = definition?.name === "strategist" ? parentModel : params.model ?? templateModel ?? parentModel;
    const config = loadSubagentConfig();
    readChildPrompt();
    const configuredSkills = definition?.skills ?? config.defaults?.skills;
    const skills = normalizeList([...(configuredSkills ?? []), ...(params.skills ?? [])]);
    const extensions = normalizeList(definition?.extensions ?? config.defaults?.extensions);
    // An omitted allowlist must not hide tools registered by normal discovery.
    const tools = definition?.tools !== undefined ? normalizeTools(definition.tools) : undefined;
    const thinking = params.thinking ?? definition?.thinking ?? params.inheritedThinking ?? DEFAULT_THINKING;
    const cwd = path.resolve(params.cwd);
    const directory = scopeDir(params.parentSessionId);
    ensurePrivateDir(directory, true);

    const lockFile = path.join(directory, `.task-${taskStorageKey(taskName)}.lock`);
    let lock: number | undefined;
    try {
      try {
        lock = fs.openSync(lockFile, "wx");
        fs.writeFileSync(lock, JSON.stringify({ pid: process.pid, createdAt: Date.now() }));
      } catch (error: any) {
        if (error?.code === "EEXIST") throw new Error(`Agent ${taskName} is already being created.`);
        throw error;
      }
      if (readScopeInfos(params.parentSessionId).some((info) => info.taskName === taskName)) {
        throw new Error(`Agent ${taskName} already exists in this parent session. Use a new task_name.`);
      }
      const id = randomUUID();
      const info: AgentInfo = {
        id,
        taskName,
        canonicalName: `/${taskName}`,
        parentSessionId: params.parentSessionId,
        parentSessionFile: params.parentSessionFile,
        agentType: params.agent_type,
        provider,
        modelId,
        model: `${provider}:${modelId}`,
        thinking,
        tools,
        skills,
        skillPaths: resolveSkillPaths(skills, cwd, params.loadedSkillPaths),
        extensions,
        extensionPaths: resolveExtensionPaths(extensions, cwd),
        disabledExtensions: normalizeList(definition?.disabledExtensions),
        projectTrusted: params.projectTrusted ?? false,
        cwd,
        sessionFile: path.join(directory, `${id}.jsonl`),
        infoFile: path.join(directory, `${id}.info.json`),
        logFile: path.join(directory, `${id}.log`),
        createdAt: Date.now(),
        updatedAt: Date.now(),
        startedAt: Date.now(),
        lastActivity: Date.now(),
        messageCount: 0,
        status: "starting",
        lastTaskMessage: params.message,
      };
      if (params.fork_from) {
        const origin = params.fork_from;
        if (!origin.session_id?.trim() || !origin.through_entry_id?.trim()) {
          throw new Error("fork_from requires session_id and through_entry_id.");
        }
        const paths = new Set<string>();
        const consider = (sessions: Awaited<ReturnType<typeof SessionManager.list>>): void => {
          for (const session of sessions) {
            if (session.id === origin.session_id) paths.add(fs.realpathSync(session.path));
          }
        };
        consider(await SessionManager.listAll());
        if (params.parentSessionFile) consider(await SessionManager.list(cwd, path.dirname(params.parentSessionFile)));
        for (const managed of readAllInfos()) {
          consider(await SessionManager.list(managed.cwd, path.dirname(managed.sessionFile)));
        }
        const sources = [...paths];
        if (sources.length !== 1) {
          throw new Error(sources.length ? `Ambiguous source session: ${origin.session_id}` : `Source session not found: ${origin.session_id}`);
        }
        const forkDirectory = path.join(directory, `${id}.fork`);
        ensurePrivateDir(forkDirectory, true);
        try {
          const child = SessionManager.forkFrom(sources[0], cwd, forkDirectory);
          if (!child.getEntry(origin.through_entry_id)) throw new Error(`Source entry not found: ${origin.through_entry_id}`);
          const sessionFile = child.createBranchedSession(origin.through_entry_id);
          // Empty-history persistence is public in newer Pi; older versions may
          // intentionally defer the file until a response that cannot run here.
          if ("ensurePersisted" in child) (child as SessionManager & { ensurePersisted(): void }).ensurePersisted();
          if (!sessionFile || !fs.existsSync(sessionFile)) throw new Error("This Pi version cannot persist the selected fork cut before child startup.");
          info.sessionFile = sessionFile;
          info.sessionId = child.getSessionId();
          info.forkFrom = { ...origin };
        } catch (error) {
          fs.rmSync(forkDirectory, { recursive: true, force: true });
          throw error;
        }
      }
      saveInfo(info);
      this.notifyStatusChange(info);
      const targets = this.defaultWaitAllTargets.get(params.parentSessionId) ?? new Set<string>();
      targets.add(info.canonicalName);
      this.defaultWaitAllTargets.set(params.parentSessionId, targets);
      const promptParts = params.templatePromptPosition === "after"
        ? [params.message, definition?.prompt] // Direct skill input keeps its existing handoff.
        : definition?.questions
          // A leading slash in assignment text must not become a native input command.
          ? [`Assignment:\n${params.message}`, `Role questions:\n${definition.questions}`, definition.prompt]
          : [definition?.prompt, params.message];
      const prompt = promptParts.filter(Boolean).join("\n\n");
      try {
        await this.startLiveAgent(info, prompt, params.message);
      } catch (error) {
        const message = formatAgentError(error);
        if (!(error instanceof RpcRequestError && error.outcome === "unknown")) {
          try { this.markPersistedStartupFailed(info, message); } catch {}
        }
        if (error instanceof Error && error.message === message) throw error;
        throw new Error(message, { cause: error });
      }
      return { task_name: info.canonicalName, nickname: null };
    } finally {
      if (lock !== undefined) {
        fs.closeSync(lock);
        try { fs.unlinkSync(lockFile); } catch {}
      }
    }
  }

  private async startLiveAgent(info: AgentInfo, initialMessage?: string, displayMessage?: string, held = false): Promise<LiveAgent> {
    readChildPrompt();
    if (info.status !== "starting" && info.status !== "running") {
      this.notifyStatusChange({ ...info, status: "starting", lastActivity: Date.now() });
    }
    const extensionPaths = await resolveChildExtensionPaths(info);
    const logger = new SessionLogger(info.logFile);
    const broadcaster = new EventBroadcaster(info.id);
    broadcaster.start();
    const launch = getPiCommand();
    const args = [
      ...launch.prefixArgs,
      "--mode", "rpc",
      "--no-extensions",
      "--provider", info.provider,
      "--model", info.modelId,
      "--session", info.sessionFile,
    ];
    // Without a captured parent decision, do not grant project trust.
    args.push(info.projectTrusted ? "--approve" : "--no-approve");
    if (info.thinking) args.push("--thinking", info.thinking);
    if (info.tools !== undefined) {
      // --tools is a registration allowlist: activation cannot resurrect an
      // excluded extension tool. Derive the helper surface on every launch,
      // including persisted workers whose task-tool list predates the bridge.
      const configuredTools = info.tools.split(",").map(name => name.trim()).filter(Boolean);
      const modifiers = configuredTools.some(name => name.startsWith("+") || name.startsWith("-"));
      if (!configuredTools.length) args.push("--no-builtin-tools");
      const bridgeTools = CHILD_LINK_TOOLS.map(name => modifiers ? `+${name}` : name);
      // Keep modifiers as modifiers; native CLI validation still rejects mixed
      // or otherwise malformed tool lists rather than silently repairing them.
      args.push("--tools", [...configuredTools, ...bridgeTools].join(","));
    }
    args.push("--extension", fileURLToPath(new URL("./child-helper.ts", import.meta.url)));
    for (const extensionPath of extensionPaths) args.push("--extension", extensionPath);
    for (const skillPath of info.skillPaths ?? []) args.push("--skill", skillPath);
    const childToken = randomUUID();
    const childEnv: NodeJS.ProcessEnv = { ...process.env, PI_SUBAGENT_OWNER_TOKEN: childToken, PI_SUBAGENT_HOLD: held ? "1" : "0",
      PI_SUBAGENT_ID: info.id, PI_SUBAGENT_PARENT_SESSION_ID: info.parentSessionId, PI_SUBAGENT_TASK_NAME: info.taskName,
      PI_SUBAGENT_EXTENSION_CHANNEL_VERSION: "1" };
    delete childEnv.PI_LINK_NAME;
    let proc: ChildProcessWithoutNullStreams;
    try {
      logger.info("spawn", "starting child pi", { command: launch.command, args, cwd: info.cwd });
      proc = spawn(launch.command, args, {
        cwd: info.cwd,
        stdio: ["pipe", "pipe", "pipe"],
        env: childEnv,
        detached: process.platform !== "win32",
      });
    } catch (error) {
      broadcaster.stop();
      logger.close();
      throw error;
    }
    let resolveExit!: () => void;
    const exitPromise = new Promise<void>((resolve) => { resolveExit = resolve; });
    const live: LiveAgent = {
      info,
      proc,
      broadcaster,
      logger,
      pending: new Map(),
      reqId: 0,
      stderr: "",
      expectedExit: false,
      processFinished: false,
      finalizedRun: false,
      exitPromise,
      resolveExit,
      candidateResponse: "",
      lastActivityPersistedAt: info.updatedAt,
      restoredHeld: held,
      linkDeliveries: 0,
      extensionPending: new Map(),
      extensionDeliveries: 0,
    };
    let finishStartup!: () => void;
    live.startup = new Promise<void>(resolve => { finishStartup = resolve; });
    this.live.set(info.id, live);
    const decoder = new RpcJsonlDecoder();
    const finishProcess = (error?: Error) => {
      if (live.processFinished) return;
      this.clearModelResponseTimer(live);
      live.processFinished = true;
      const persisted = readInfoFile(live.info.infoFile);
      if (persisted && FINAL_STATUSES.has(persisted.status)) {
        this.adoptTerminalState(live, persisted);
      }
      for (const finish of [...live.extensionPending.values()]) finish({ ok: false, code: "closed", message: "Worker process exited; outcome is unknown." });
      for (const [requestId, pending] of live.pending) {
        clearTimeout(pending.timer);
        pending.reject(error ?? new Error("Child Pi process exited before responding."));
        live.pending.delete(requestId);
      }
      if (!live.expectedExit && !live.finalizedRun && !FINAL_STATUSES.has(live.info.status)) {
        this.markFailed(live, error?.message ?? "Child Pi process exited unexpectedly.");
      }
      const ownership = live.info.childProcess;
      if (ownership) this.clearChildOwnership(live.info, ownership.token);
      if (this.live.get(info.id) === live) this.live.delete(info.id);
      broadcaster.stop();
      logger.close();
      proc.stdin.removeAllListeners();
      proc.stdout.removeAllListeners();
      proc.stderr.removeAllListeners();
      proc.removeAllListeners();
      try { proc.stdin.destroy(); } catch {}
      try { proc.stdout.destroy(); } catch {}
      try { proc.stderr.destroy(); } catch {}
      live.resolveExit();
    };
    proc.stdout.on("data", (chunk) => {
      for (const line of decoder.push(chunk)) this.handleLine(live, line);
    });
    proc.stdout.on("end", () => {
      for (const line of decoder.end()) this.handleLine(live, line);
    });
    proc.stderr.on("data", (data) => {
      const chunk = data.toString();
      live.stderr = `${live.stderr}${chunk}`.slice(-64 * 1024);
      logger.stderr(chunk);
    });
    proc.stdin.on("error", (error) => {
      logger.info("stdin", "child stdin error", { error: error.message });
      if (!live.expectedExit) {
        const persisted = readInfoFile(live.info.infoFile);
        if (persisted && FINAL_STATUSES.has(persisted.status)) {
          this.adoptTerminalState(live, persisted);
        } else if (!live.finalizedRun) {
          this.markFailed(live, error.message);
        }
        void this.terminateProcess(live);
      }
    });
    proc.on("error", (error) => finishProcess(error));
    proc.on("exit", (code, signal) => {
      logger.info("exit", "child exited", { code, signal });
      const suffix = live.stderr.trim() ? `: ${live.stderr.trim().slice(-1000)}` : "";
      finishProcess(live.expectedExit ? undefined : new Error(`Child Pi exited (code=${code}, signal=${signal})${suffix}`));
    });

    let prompted = false;
    try {
      if (!proc.pid) throw new Error("Child Pi process did not provide a PID.");
      const state = await this.sendCommand(live, { type: "get_state" }, DEFAULT_STARTUP_TIMEOUT_MS);
      if (typeof state?.sessionId === "string") info.sessionId = state.sessionId;
      let snapshot: ProcessSnapshot | undefined;
      for (let attempt = 0; attempt < 20 && !snapshot; attempt++) {
        snapshot = inspectProcess(proc.pid, childToken);
        if (!snapshot || snapshot.tokenMatches === false) await delay(10);
      }
      if (!snapshot || snapshot.tokenMatches === false) throw new Error("Unable to verify child Pi process ownership.");
      info.childProcess = {
        pid: proc.pid,
        processIdentity: snapshot.identity,
        token: childToken,
        ownerPid: process.pid,
        ownerProcessIdentity: this.ownerProcessIdentity,
        startedAt: Date.now(),
      };
      saveInfo(info);
      if (initialMessage) {
        prompted = true;
        await this.prompt(live, initialMessage, displayMessage);
      }
      return live;
    } catch (error) {
      if (prompted && error instanceof RpcRequestError && error.outcome === "unknown") throw error;
      if (!live.finalizedRun) this.markFailed(live, error instanceof Error ? error.message : String(error));
      await this.terminateProcess(live);
      throw error;
    } finally { finishStartup(); }
  }

  private sendCommand(live: LiveAgent, command: Record<string, unknown>, timeoutMs = DEFAULT_STARTUP_TIMEOUT_MS): Promise<any> {
    if (live.processFinished || live.expectedExit) return Promise.reject(new Error(`Agent ${live.info.taskName} process is not available.`));
    const id = `req-${++live.reqId}`;
    return new Promise((resolve, reject) => {
      const timer = timeoutMs === 0 ? undefined : setTimeout(() => {
        live.pending.delete(id);
        reject(new RpcRequestError(`Timed out waiting for child Pi RPC command: ${String(command.type ?? "unknown")}`, "unknown"));
      }, timeoutMs);
      live.pending.set(id, { resolve, reject, timer });
      live.proc.stdin.write(JSON.stringify({ id, ...command }) + "\n", (error) => {
        if (!error) return;
        const pending = live.pending.get(id);
        if (!pending) return;
        clearTimeout(pending.timer);
        live.pending.delete(id);
        pending.reject(new RpcRequestError(error.message, "unknown"));
      });
    });
  }

  private async prompt(live: LiveAgent, message: string, displayMessage?: string): Promise<void> {
    const previousFinalState = {
      status: live.info.status,
      finalResponse: live.info.finalResponse,
      error: live.info.error,
      completedAt: live.info.completedAt,
    };
    const targets = this.defaultWaitAllTargets.get(live.info.parentSessionId) ?? new Set<string>();
    targets.add(live.info.canonicalName);
    this.defaultWaitAllTargets.set(live.info.parentSessionId, targets);
    live.info.status = "running";
    live.info.lastTaskMessage = displayMessage ?? message;
    live.info.lastActivity = Date.now();
    live.info.messageCount += 1;
    live.finalizedRun = false;
    live.candidateResponse = "";
    live.candidateError = undefined;
    live.candidateReported = false;
    live.candidateParentOwned = !live.info.peerEpisode;
    delete live.info.finalResponse;
    delete live.info.error;
    delete live.info.completedAt;
    saveInfo(live.info);
    live.lastActivityPersistedAt = live.info.updatedAt;
    this.notifyStatusChange(live.info);
    live.info.admission = "unknown";
    try {
      const result = await this.sendCommand(live, { type: "prompt", message });
      const disposition = result?.disposition;
      live.info.admission = disposition === "started" || disposition === "queued" || disposition === "handled"
        ? disposition : "unknown";
      this.removeMailboxEvents(live.info.parentSessionId, live.info.canonicalName);
      saveInfo(live.info);
      if (disposition === "handled" && !live.finalizedRun) {
        this.markCompleted(live);
        if (!this.pauses.has(live.info.parentSessionId)) void this.terminateProcess(live);
      }
    } catch (error) {
      if (!(error instanceof RpcRequestError && error.outcome === "rejected")) {
        live.info.admission = "unknown";
        live.info.error = `Input admission is unknown: ${formatAgentError(error)}`;
        saveInfo(live.info);
        throw error instanceof RpcRequestError ? error : new RpcRequestError(formatAgentError(error), "unknown");
      }
      live.info.admission = "rejected";
      live.info.status = previousFinalState.status;
      if (previousFinalState.finalResponse !== undefined) live.info.finalResponse = previousFinalState.finalResponse;
      else delete live.info.finalResponse;
      if (previousFinalState.error !== undefined) live.info.error = previousFinalState.error;
      else delete live.info.error;
      if (previousFinalState.completedAt !== undefined) live.info.completedAt = previousFinalState.completedAt;
      else delete live.info.completedAt;
      saveInfo(live.info);
      this.notifyStatusChange(live.info);
      throw error;
    }
  }

  private activeWorkerUnavailable(live: LiveAgent, parentId: string): string | undefined {
    if (live.info.parentSessionId !== parentId || this.live.get(live.info.id) !== live) return "worker_not_owned";
    const saved = this.captures.get(parentId)?.[live.info.id];
    const controlled = live.controlGeneration && (!saved || saved.marker !== "started" || hasUnresolvedInputs(saved));
    if (this.pauses.has(parentId) || this.ordinaryPausedChildren.has(live.info.id)
      || live.restoredHeld || live.releasing || controlled || live.handoffGeneration) return "worker_paused";
    if (live.processFinished || live.expectedExit || live.finalizedRun
      || !["starting", "running"].includes(live.info.status)) return "worker_inactive";
  }

  private liveOwnedWorkers(parentId: string): LiveAgent[] {
    return [...this.live.values()].filter(live => live.info.parentSessionId === parentId
      && ["starting", "running"].includes(live.info.status) && !live.expectedExit && !live.processFinished);
  }

  broadcastSubagents(parentId: string, message: string, toolCallId?: string, signal?: AbortSignal): Promise<SubagentBroadcastOutcome[]> {
    const selected = this.liveOwnedWorkers(parentId);
    return this.submit(parentId, toolCallId, () => Promise.all(selected.map(async (live): Promise<SubagentBroadcastOutcome> => {
      const task_name = live.info.canonicalName;
      const skipReason = () => signal?.aborted ? "cancelled" : this.activeWorkerUnavailable(live, parentId);
      let sending = false;
      try {
        let reason = skipReason();
        if (reason) return { task_name, status: "skipped", reason };
        await live.startup;
        reason = skipReason();
        if (reason) return { task_name, status: "skipped", reason };
        const state = await this.sendCommand(live, { type: "get_state" });
        reason = skipReason();
        if (reason) return { task_name, status: "skipped", reason };
        if (typeof state?.pauseState !== "string") return { task_name, status: "failed", reason: "native_pause_state_unavailable" };
        if (state.pauseState !== "unpaused") return { task_name, status: "skipped", reason: "worker_paused" };
        if (!state.isStreaming) return { task_name, status: "skipped", reason: "worker_inactive" };
        sending = true;
        const { disposition } = await this.sendCommand(live, { type: "steer", message }) ?? {};
        if (disposition === "queued" || disposition === "handled") return { task_name, status: disposition };
        return { task_name, status: "unknown", reason: "steering_disposition_unavailable" };
      } catch (error) {
        if (!sending) {
          const reason = skipReason();
          if (reason) return { task_name, status: "skipped", reason };
        }
        const status = sending && !(error instanceof RpcRequestError && error.outcome === "rejected") ? "unknown" : "failed";
        return { task_name, status, reason: formatAgentError(error) };
      }
    })));
  }

  async replyLink(parentId: string, worker: LinkWorkerAddress, message: LinkDelivery): Promise<{ status: LinkStatus; reason?: string }> {
    if (!isLinkDelivery(message)) return { status: "failed", reason: "invalid_link_delivery" };
    if (!readScopeInfos(parentId).some(info => info.id === worker?.workerId)) return { status: "skipped", reason: "worker_not_owned_or_inactive" };
    try {
      const result = await this.submit(parentId, undefined,
        () => this.routePeer(parentId, worker.workerId, message, message.answer !== false));
      return { status: result.details.status as LinkStatus, ...(result.details.reason ? { reason: String(result.details.reason) } : {}) };
    } catch (error) { return { status: "skipped", reason: formatAgentError(error) }; }
  }

  /** The child provider owns fresh identity/group/connection checks. This manager
   * binds the locator to its saved worker before preparing any RPC process. */
  async replyNativeLink(parentId: string, worker: NativeLinkWorkerAddress, message: LinkDelivery): Promise<{ status: LinkStatus; reason?: string }> {
    if (!isLinkDelivery(message)) return { status: "failed", reason: "invalid_link_delivery" };
    let parentResult: AgentResponseEntry | undefined;
    try {
      const result = await this.requestExtension(parentId, worker.workerId, NATIVE_LINK_CHANNEL,
        jsonValue({ action: "deliver", ownerSessionId: parentId, ...worker, message }), {
          validate: info => {
            if (info.sessionId !== worker.nativeSessionId) throw new ExtensionChannelError("binding_mismatch", "Native worker session does not match the original author.");
            const live = this.live.get(info.id);
            if (live && this.activeWorkerUnavailable(live, parentId) === "worker_paused") throw new ExtensionChannelError("inactive", "Worker is paused or held.");
            if (info.status === "completed") parentResult = info.peerEpisode?.parentResult ?? this.agentResponse(info);
          },
          prepare: child => {
            const request: PeerEpisodeRequest = { id: message.id, reference: { ...message, content: "" }, native: worker };
            const answer = message.answer !== false;
            if (parentResult) child.info.peerEpisode = { parentResult, requests: answer ? [request] : [] };
            else if (child.info.peerEpisode && answer) child.info.peerEpisode.requests.push(request);
            saveInfo(child.info);
          },
        }) as { status?: LinkStatus; reason?: string };
      if (result?.status && !["submitted", "unknown"].includes(result.status)) {
        const live = this.live.get(worker.workerId);
        if (live?.info.peerEpisode) {
          live.info.peerEpisode.requests = live.info.peerEpisode.requests.filter(request => request.id !== message.id);
          saveInfo(live.info);
        }
      }
      return result?.status ? { status: result.status, ...(result.reason ? { reason: result.reason } : {}) }
        : { status: "unknown", reason: "native_link_receipt_missing" };
    } catch (error) {
      return { status: error instanceof ExtensionChannelError && ["binding_mismatch", "inactive", "unavailable"].includes(error.code) ? "skipped" : "unknown",
        reason: formatAgentError(error) };
    }
  }

  private async answerNativeLink(parentId: string, worker: NativeLinkWorkerAddress, reference: LinkDelivery, content: string): Promise<LinkResult> {
    const result = await this.requestExtension(parentId, worker.workerId, NATIVE_LINK_CHANNEL,
      jsonValue({ action: "answer", ownerSessionId: parentId, ...worker, message: reference, content }), {
        validate: info => {
          if (info.sessionId !== worker.nativeSessionId) throw new ExtensionChannelError("binding_mismatch", "Native author changed.");
        },
      }) as unknown as LinkResult | { status: LinkStatus; reason: string };
    return "details" in result ? result : linkFailure(result.status, result.reason);
  }

  private async deliverLink(live: LiveAgent, parentId: string, message: LinkDelivery): Promise<{ status: LinkStatus; reason?: string }> {
    if (!isLinkDelivery(message)) return { status: "failed", reason: "invalid_link_delivery" };
    const deadline = Date.now() + LINK_TIMEOUT_MS;
    const remaining = () => {
      const ms = deadline - Date.now();
      if (ms <= 0) throw new RpcRequestError("Worker link deadline exceeded", "unknown");
      return ms;
    };
    const command = (value: Record<string, unknown>) => this.sendCommand(live, value, remaining());
    live.linkDeliveries++;
    try {
      let reason = this.activeWorkerUnavailable(live, parentId);
      if (reason) return { status: "skipped", reason };
      if (live.startup) {
        let timer: ReturnType<typeof setTimeout> | undefined;
        try { await Promise.race([live.startup, new Promise<never>((_, reject) => {
          timer = setTimeout(() => reject(new RpcRequestError("Worker startup deadline exceeded", "unknown")), remaining());
        })]); } finally { clearTimeout(timer); }
      }
      reason = this.activeWorkerUnavailable(live, parentId);
      if (reason) return { status: "skipped", reason };
      const state = await command({ type: "get_state" });
      if (typeof state?.pauseState !== "string") return { status: "unsupported", reason: "native_pause_state_unavailable" };
      if (state.pauseState !== "unpaused") return { status: "skipped", reason: "worker_paused" };
      reason = this.activeWorkerUnavailable(live, parentId);
      if (reason) return { status: "skipped", reason };
      const requestId = randomUUID();
      const request: LinkCommand = { version: LINK_VERSION, requestId, action: "deliver", ownerSessionId: parentId,
        workerId: live.info.id, message, peer: true };
      const response = await command({ type: "prompt", message: `/${LINK_COMMAND} ${JSON.stringify(request)}` });
      if (response?.disposition !== "handled") return { status: "unknown", reason: "link_command_not_handled" };
      const entries = await command({ type: "get_entries" });
      const record = entries?.entries?.findLast((entry: any) => entry.type === "custom" && entry.customType === LINK_CONTROL_ENTRY
        && entry.data?.version === LINK_VERSION && entry.data.requestId === requestId)?.data;
      if (!record || !["submitted", "failed", "skipped", "unsupported", "unknown"].includes(record.status)) {
        return { status: "unknown", reason: "link_receipt_missing" };
      }
      return { status: record.status, ...(typeof record.reason === "string" ? { reason: record.reason } : {}) };
    } catch (error) {
      return { status: error instanceof RpcRequestError && error.outcome === "rejected" ? "failed" : "unknown",
        reason: formatAgentError(error) };
    } finally {
      live.linkDeliveries--;
      if (!live.linkDeliveries && live.finalizedRun && !this.pauses.has(parentId)) void this.terminateProcess(live);
    }
  }

  /** Exact managed worker IDs only. Handlers own meaning and any actual user-input admission. */
  async requestExtension(parentId: string, workerId: string, channel: string, payload: JsonValue,
    hooks?: { validate(info: AgentInfo): void; prepare?(child: LiveAgent): void }): Promise<JsonValue> {
    channelName(channel);
    payload = jsonValue(payload);
    return this.submit(parentId, undefined, async () => {
      const previous = this.peerDeliveries.get(workerId) ?? Promise.resolve();
      const operation = previous.catch(() => {}).then(async () => {
        let info = readScopeInfos(parentId).find(info => info.id === workerId);
        if (!info) throw new ExtensionChannelError("unavailable", "Worker is not owned by this parent session.");
        hooks?.validate(info);
        const inactive = () => this.pauses.has(parentId) || info!.suspensionGeneration || this.ordinaryPausedChildren.has(workerId)
          || ["failed", "interrupted", "suspended"].includes(info!.status);
        if (inactive()) throw new ExtensionChannelError("inactive", "Worker is paused, interrupted, suspended, or failed.");
        let live = this.live.get(workerId);
        if (live && live.info.parentSessionId !== parentId) throw new ExtensionChannelError("unavailable", "Worker belongs to another parent.");
        if (live?.finalizedRun || live?.expectedExit) {
          await this.terminateProcess(live);
          live = undefined;
          info = readInfoFile(info.infoFile)!;
        }
        if (inactive()) throw new ExtensionChannelError("inactive", "Worker became inactive.");
        const saved = !live ? structuredClone(info) : undefined;
        if (!live) {
          if (info.status !== "completed") throw new ExtensionChannelError("inactive", "Worker has no live owned process or completed session.");
          info.status = "starting";
          delete info.completedAt;
          saveInfo(info);
          this.notifyStatusChange(info);
          live = await this.startLiveAgent(info);
        }
        const child = live;
        child.linkDeliveries++;
        child.extensionDeliveries++;
        const requestId = randomUUID();
        let timer: ReturnType<typeof setTimeout> | undefined;
        try {
          if (child.startup) await child.startup;
          // Starting workers are eligible; native/handoff pause ownership still refuses admission.
          if (this.activeWorkerUnavailable(child, parentId)) throw new ExtensionChannelError("inactive", "Worker is inactive or paused.");
          const state = await this.sendCommand(child, { type: "get_state" }, EXTENSION_TIMEOUT_MS);
          if (state?.pauseState !== "unpaused") throw new ExtensionChannelError("inactive", "Worker is paused or native pause state is unavailable.");
          if (this.activeWorkerUnavailable(child, parentId)) throw new ExtensionChannelError("inactive", "Worker became inactive or paused.");
          hooks?.prepare?.(child);
          const reply = new Promise<ChannelReply>(resolve => {
            const finish = (result: ChannelReply) => {
              if (!child.extensionPending.delete(requestId)) return;
              clearTimeout(timer); resolve(result);
            };
            child.extensionPending.set(requestId, finish);
            timer = setTimeout(() => finish({ ok: false, code: "timeout", message: "Extension request timed out; outcome is unknown. Do not retry automatically." }), EXTENSION_TIMEOUT_MS);
          });
          const response = await this.sendCommand(child, { type: "prompt", message: `/${EXTENSION_COMMAND} ${JSON.stringify({ version: 1, action: "request", requestId, channel, payload })}` }, EXTENSION_TIMEOUT_MS);
          if (response?.disposition !== "handled") throw new ExtensionChannelError("unknown", "Extension command was not handled; outcome is unknown.");
          return channelResult(await reply);
        } catch (error) {
          if (error instanceof ExtensionChannelError) throw error;
          throw new ExtensionChannelError(child.processFinished ? "closed"
            : error instanceof RpcRequestError && error.message.startsWith("Timed out") ? "timeout" : "unknown",
          `${formatAgentError(error)} Request outcome may be unknown; do not retry automatically.`);
        } finally {
          clearTimeout(timer);
          child.extensionPending.delete(requestId);
          // A command need not start a run. Restore the saved completed state without
          // fabricating another completion or leaving an idle process indefinitely.
          if (!child.processFinished) {
            try {
              const state = await this.sendCommand(child, { type: "get_state" }, EXTENSION_TIMEOUT_MS);
              if (saved && !state?.isStreaming && child.info.status === "starting" && !child.finalizedRun) {
                child.info = { ...saved, childProcess: child.info.childProcess };
                child.finalizedRun = true;
                saveInfo(child.info);
                this.notifyStatusChange(child.info);
              }
            } catch { /* Process exit owns failure state; unknown admissions are never retried. */ }
          }
          child.extensionDeliveries--;
          child.linkDeliveries--;
          if (!child.linkDeliveries && child.finalizedRun && !this.pauses.has(parentId)) await this.terminateProcess(child);
        }
      });
      this.peerDeliveries.set(workerId, operation);
      try { return await operation; }
      finally { if (this.peerDeliveries.get(workerId) === operation) this.peerDeliveries.delete(workerId); }
    }).catch(error => {
      if (error instanceof ExtensionChannelError) throw error;
      throw new ExtensionChannelError(this.pauses.has(parentId) ? "inactive" : "unknown", formatAgentError(error));
    });
  }

  private async handleExtensionRequest(live: LiveAgent, wire: string): Promise<void> {
    let request;
    try { request = parseChannelWire(wire); } catch { return; }
    if (request.action === "result") { live.extensionPending.get(request.requestId)?.(request.result); return; }
    const parentId = live.info.parentSessionId;
    let result: ChannelReply;
    try {
      if (this.activeWorkerUnavailable(live, parentId)) throw new ExtensionChannelError("inactive", "Worker is inactive or paused.");
      // A session_start consumer may publish before the first prompt, which is a
      // valid starting worker. Identity always comes from the manager's record.
      result = await this.options.onExtensionRequest?.({ ownerSessionId: parentId,
        origin: { workerId: live.info.id, taskName: live.info.taskName, ...(live.info.sessionId ? { sessionId: live.info.sessionId } : {}) },
        channel: request.channel, payload: request.payload })
        ?? { ok: false, code: "unavailable", message: "Parent extension channel is unavailable." };
    } catch (error) { result = channelFailure(error); }
    // A late reply never recreates a child or holds one alive.
    if (live.processFinished || live.expectedExit) return;
    try {
      await this.sendCommand(live, { type: "prompt", message: `/${EXTENSION_COMMAND} ${JSON.stringify({ version: 1, action: "result", requestId: request.requestId, result })}` }, EXTENSION_TIMEOUT_MS);
    } catch { /* The original child deadline/session close reports the unknown result. */ }
  }

  /** Manager-local addressing never depends on a child's temporary pi-link connection. */
  private async sendPeer(sender: LiveAgent, target: string, content: string, replyTo?: string): Promise<LinkResult> {
    const parentId = sender.info.parentSessionId;
    const message: LinkDelivery = { id: randomUUID(), from: sender.info.canonicalName, fromSessionId: parentId,
      fromWorker: { ownerSessionId: parentId, workerId: sender.info.id, taskName: sender.info.canonicalName },
      content, ...(replyTo ? { replyTo } : {}) };
    try {
      return await this.submit(parentId, undefined, async () => {
        if (this.activeWorkerUnavailable(sender, parentId)) return linkFailure("skipped", "sender_inactive_or_paused");
        return this.routePeer(parentId, target, message, !replyTo);
      });
    } catch (error) { return linkFailure("skipped", formatAgentError(error)); }
  }

  private async routePeer(parentId: string, target: string, message: LinkDelivery, answer: boolean): Promise<LinkResult> {
    const info = readScopeInfos(parentId).find(info => info.id === target || info.canonicalName === canonicalAgentName(target));
    if (!info) return linkFailure("failed", "peer_not_found");
    if (info.id === message.fromWorker?.workerId) return linkFailure("failed", "self_target");
    const request = (): PeerEpisodeRequest => message.fromWorker?.ownerSessionId === parentId
      ? { id: message.id, worker: message.fromWorker }
      : { id: message.id, reference: { ...message, content: "" } };
    // Serialize only deliveries to this worker: concurrent sends share one reopened process.
    const previous = this.peerDeliveries.get(info.id) ?? Promise.resolve();
    const operation = previous.catch(() => {}).then(async (): Promise<LinkResult> => {
      const deliver = async (settlementRetry = false): Promise<LinkResult> => {
        let current = readInfoFile(info.infoFile)!;
        if (this.pauses.has(parentId) || current.suspensionGeneration || this.ordinaryPausedChildren.has(info.id)) {
          return linkFailure("skipped", "worker_paused");
        }
        let live = this.live.get(info.id);
        if (live?.finalizedRun || live?.expectedExit) {
          await this.terminateProcess(live);
          live = undefined;
          current = readInfoFile(info.infoFile)!;
        }
        if (["failed", "interrupted", "suspended"].includes(current.status)) return linkFailure("skipped", `worker_${current.status}`);
        if (!live && current.status !== "completed") return linkFailure("skipped", "worker_not_owned_or_inactive");
        if (!live) {
          const parentResult = current.peerEpisode?.parentResult ?? this.agentResponse(current);
          current.peerEpisode = { parentResult, requests: answer ? [request()] : [] };
          current.status = "starting";
          delete current.completedAt;
          saveInfo(current);
          this.notifyStatusChange(current);
          live = await this.startLiveAgent(current);
        } else if (live.info.peerEpisode && answer) {
          live.info.peerEpisode.requests.push(request());
          saveInfo(live.info);
        }
        const result = await this.deliverLink(live, parentId, message);
        if (result.status !== "submitted" && live.info.peerEpisode) {
          live.info.peerEpisode.requests = live.info.peerEpisode.requests.filter(request => request.id !== message.id);
          saveInfo(live.info);
          // No input is owned by a known rejection; do not leave an idle process running.
          if (current.status === "starting" && live.info.status === "starting") {
            if (result.status === "unknown") this.markFailed(live, `Peer input admission unknown: ${result.reason}`);
            else {
              live.info.status = "completed";
              live.finalizedRun = true;
              saveInfo(live.info);
              this.notifyStatusChange(live.info);
            }
            await this.terminateProcess(live);
          }
        }
        // A running target may settle during preflight. This known no-submission
        // refusal can reopen its completed session; never retry unknown admission.
        if (!settlementRetry && result.status === "skipped" && result.reason === "worker_inactive") return deliver(true);
        return { content: [{ type: "text", text: `Peer ${current.canonicalName}: ${result.status}${result.reason ? ` (${result.reason})` : ""}.` }],
          details: { ...result, messageId: message.id, workerId: current.id }, ...(result.status !== "submitted" ? { isError: true } : {}) };
      };
      return deliver();
    });
    this.peerDeliveries.set(info.id, operation);
    try { return await operation; }
    catch (error) { return linkFailure("unknown", formatAgentError(error)); }
    finally { if (this.peerDeliveries.get(info.id) === operation) this.peerDeliveries.delete(info.id); }
  }

  private async handlePeerRequest(live: LiveAgent, wire: string): Promise<void> {
    let request: PeerRequest;
    try { request = JSON.parse(wire); } catch { return; }
    if (request?.version !== LINK_VERSION || typeof request.requestId !== "string" || !request.requestId
      || !["list", "send", "escalate"].includes(request.action)) return;
    let result: LinkResult;
    try {
      const parentId = live.info.parentSessionId;
      const state = await this.sendCommand(live, { type: "get_state" }, LINK_TIMEOUT_MS);
      if (this.activeWorkerUnavailable(live, parentId) || state?.pauseState !== "unpaused") result = linkFailure("skipped", "sender_inactive_or_paused");
      else if (request.action === "list") {
        const peers = readScopeInfos(parentId).filter(info => info.id !== live.info.id).map(info => ({
          workerId: info.id, taskName: info.canonicalName, status: info.status,
        }));
        result = { content: [{ type: "text", text: JSON.stringify(peers) }], details: { peers } };
      } else if (request.action === "escalate") {
        if (typeof request.message !== "string" || !request.message.trim()) result = linkFailure("failed", "invalid_escalation");
        else if (!live.info.peerEpisode) result = linkFailure("failed", "parent_episode_already_reports_completion");
        else {
          live.info.peerEpisode.escalation = request.message;
          saveInfo(live.info);
          result = { content: [{ type: "text", text: "Parent attention requested on completion; peer reply routing is unchanged." }],
            details: { status: "submitted" } };
        }
      } else if (typeof request.target !== "string" || !request.target.trim() || typeof request.message !== "string" || !request.message.trim()) {
        result = linkFailure("failed", "invalid_peer_message");
      } else result = await this.sendPeer(live, request.target, request.message);
    } catch (error) { result = linkFailure("unknown", formatAgentError(error)); }
    await this.returnLinkResult(live, request.requestId, result);
  }

  private async completePeerEpisode(info: AgentInfo): Promise<void> {
    if (info.peerEpisode?.escalation) {
      this.pushMailbox({ attention: true, id: randomUUID(), parentSessionId: info.parentSessionId,
        agentName: info.canonicalName, status: "completed", createdAt: Date.now(),
        finalResponse: `Peer escalation: ${info.peerEpisode.escalation}\n\n${info.finalResponse ?? ""}` });
      delete info.peerEpisode.escalation;
    }
    const requests = [...(info.peerEpisode?.requests ?? [])];
    if (info.peerEpisode) info.peerEpisode.requests = [];
    saveInfo(info);
    for (const request of requests) {
      if (!("worker" in request) && request.native) {
        await this.completeNativePeerAnswer(info, request.native, request.reference);
        continue;
      }
      const message: LinkDelivery = { id: randomUUID(), from: info.canonicalName, fromSessionId: info.parentSessionId,
        fromWorker: { workerId: info.id, taskName: info.canonicalName, ownerSessionId: info.parentSessionId },
        replyTo: request.id, content: info.finalResponse ?? "" };
      let result: LinkResult;
      try {
        if ("worker" in request) result = await this.submit(info.parentSessionId, undefined,
          () => this.routePeer(info.parentSessionId, request.worker.workerId, message, false));
        else result = await this.options.onLinkReply?.({ ownerSessionId: info.parentSessionId,
          worker: { workerId: info.id, taskName: info.canonicalName }, reference: request.reference, message: info.finalResponse ?? "" })
          ?? linkFailure("unsupported", "link_integration_unavailable");
      } catch (error) { result = linkFailure("skipped", formatAgentError(error)); }
      if ("worker" in request && result.details.status !== "submitted") {
        // A failed peer answer needs attention, unlike an ordinary peer completion.
        this.pushMailbox({ attention: true, id: randomUUID(), parentSessionId: info.parentSessionId, agentName: info.canonicalName,
          status: "failed", error: `Peer answer to ${request.worker.taskName} was not submitted: ${JSON.stringify(result.details)}`,
          finalResponse: info.finalResponse, createdAt: Date.now() });
      }
    }
  }

  private async completeNativePeerAnswer(info: AgentInfo, worker: NativeLinkWorkerAddress, reference: LinkDelivery): Promise<void> {
    let status: unknown;
    let reason: unknown;
    try {
      const result = await this.answerNativeLink(info.parentSessionId, worker, reference, info.finalResponse ?? "");
      // A native endpoint can refuse preflight directly; routed replies have per-target outcomes.
      const outcomes = result.details.outcomes;
      if (result.details.status === "submitted" || (Array.isArray(outcomes) && outcomes.some(outcome => outcome?.status === "submitted"))) return;
      ({ status, reason } = Array.isArray(outcomes) ? outcomes[0] ?? {} : result.details);
    } catch (error) {
      reason = error instanceof ExtensionChannelError ? error.code : "native_link_request_failed";
      status = reason === "binding_mismatch" || reason === "inactive" || reason === "unavailable" ? "skipped" : "unknown";
    }
    const description = status === "failed" || status === "unsupported" || status === "skipped"
      ? `was not submitted: ${status}` : "submission is unknown";
    // Expose routing codes, not the private answer, raw receipt, or exception text.
    const diagnostic = typeof reason === "string" && /^[a-z][a-z0-9_]{0,79}$/.test(reason) ? ` (${reason})` : "";
    this.pushMailbox({ attention: true, id: randomUUID(), parentSessionId: info.parentSessionId, agentName: info.canonicalName,
      status: "failed", error: `Automatic Pi Link answer to ${reference.from} ${description}${diagnostic}. No retry was attempted.`,
      createdAt: Date.now() });
  }

  private async returnLinkResult(live: LiveAgent, requestId: string, result: LinkResult): Promise<void> {
    const command: LinkCommand = { version: LINK_VERSION, requestId, action: "result", result };
    try { await this.sendCommand(live, { type: "prompt", message: `/${LINK_COMMAND} ${JSON.stringify(command)}` }, LINK_TIMEOUT_MS); }
    catch (error) { live.logger.info("link", "could not return worker routing result", { error: formatAgentError(error) }); }
  }

  private async handleLinkReply(live: LiveAgent, wire: string): Promise<void> {
    let request: any;
    try { request = JSON.parse(wire); } catch { return; }
    if (request?.version !== LINK_VERSION || typeof request.requestId !== "string" || !request.requestId
      || typeof request.replyTo !== "string" || !request.replyTo || typeof request.message !== "string" || !request.message.trim()) return;
    const parentId = live.info.parentSessionId;
    let result: LinkResult;
    try {
      let reason = this.activeWorkerUnavailable(live, parentId);
      if (reason) result = linkFailure("skipped", reason);
      else {
        const state = await this.sendCommand(live, { type: "get_state" }, LINK_TIMEOUT_MS);
        const data = await this.sendCommand(live, { type: "get_entries" }, LINK_TIMEOUT_MS);
        reason = this.activeWorkerUnavailable(live, parentId);
        const reference = data?.entries?.map((entry: any) => admittedLink(entry, parentId, live.info.id, state?.sessionId))
          .findLast((delivery: LinkDelivery | undefined) => delivery?.id === request.replyTo);
        const nativeEntry = data?.entries?.findLast((entry: any) =>
          admittedLink(entry, parentId, live.info.id, state?.sessionId)?.id === request.replyTo
          && typeof entry.details?.nativeName === "string");
        if (reason) result = linkFailure("skipped", reason);
        else if (typeof state?.pauseState !== "string") result = linkFailure("unsupported", "native_pause_state_unavailable");
        else if (state.pauseState !== "unpaused") result = linkFailure("skipped", "worker_paused");
        else if (typeof state?.sessionId !== "string" || !reference) result = linkFailure("failed", "link_reference_not_admitted");
        else if (nativeEntry) {
          result = await this.answerNativeLink(parentId, { workerId: live.info.id, taskName: live.info.canonicalName,
            nativeSessionId: state.sessionId, nativeName: nativeEntry.details.nativeName }, reference, request.message);
        } else if (reference.fromSessionId === parentId && reference.fromWorker?.ownerSessionId === parentId) {
          result = await this.sendPeer(live, reference.fromWorker.workerId, request.message, reference.id);
        } else result = await this.options.onLinkReply?.({ ownerSessionId: parentId,
          worker: { workerId: live.info.id, taskName: live.info.canonicalName }, reference, message: request.message })
          ?? linkFailure("unsupported", "link_integration_unavailable");
        if (result.details.status === "submitted" || (Array.isArray(result.details.outcomes) && result.details.outcomes.some((outcome: any) => outcome.status === "submitted"))) {
          if (live.info.peerEpisode) {
            live.info.peerEpisode.requests = live.info.peerEpisode.requests.filter(item => item.id !== reference?.id);
            saveInfo(live.info);
          }
        }
      }
    } catch (error) { result = linkFailure("unknown", formatAgentError(error)); }
    await this.returnLinkResult(live, request.requestId, result);
  }

  private async control(live: LiveAgent, request: ControlRequest) {
    const before = await this.sendCommand(live, { type: "get_entries" });
    const earlier = new Set((before?.entries ?? []).map((entry: { id: string }) => entry.id));
    if (request.action !== "inspect") live.controlGeneration = request.generation;
    const response = await this.sendCommand(live, {
      type: "prompt", message: `/${CONTROL_COMMAND} ${JSON.stringify(request)}`,
    }, request.action === "capture" || request.action === "finish" ? 0 : DEFAULT_STARTUP_TIMEOUT_MS);
    const data = await this.sendCommand(live, { type: "get_entries" });
    const record = controlRecord((data?.entries ?? []).filter((entry: { id: string }) => !earlier.has(entry.id)), request.generation, request.action);
    if (response?.disposition !== "handled" || !record || record.version !== CONTROL_VERSION
      || (!record.ok && request.action !== "finish")) {
      throw new Error(record?.error ?? "Child did not publish a matching successful suspension control record; use Pi with handoff/submitInput support.");
    }
    return record;
  }

  /** Request native pauses without waiting for running provider/tool work to finish. */
  async pauseChildren(parentId: string): Promise<void> {
    await Promise.all([...this.live.values()].filter((live) => live.info.parentSessionId === parentId
      && !live.expectedExit && !FINAL_STATUSES.has(live.info.status)).map(async (live) => {
      await this.sendCommand(live, { type: "pause" });
      this.ordinaryPausedChildren.add(live.info.id);
    }));
  }

  async captureChildren(
    parentId: string, generation: string, onCapture: (id: string, saved: SavedSession) => void,
    onProgress?: (activity: string) => void,
  ): Promise<Record<string, SavedSession>> {
    onProgress?.("draining parent subagent submissions");
    await this.drainSubmissions(parentId);
    const retained = this.captures.get(parentId) ?? {};
    this.captures.set(parentId, retained);
    const captured: Record<string, SavedSession> = {};
    // Recheck after parent drain: an already-admitted tool may have started a
    // child since the initial pause. Fence all of them before capturing any one.
    onProgress?.("requesting child pauses");
    await this.pauseChildren(parentId);
    for (let info of readScopeInfos(parentId)) {
      let live = this.live.get(info.id);
      if (live?.expectedExit) {
        onProgress?.(`closing child ${info.canonicalName}`);
        await live.termination;
        live = undefined;
        info = this.getAgentInfo(info.taskName, parentId);
      }
      if (!live) {
        if (info.status === "suspended" && retained[info.id]) {
          captured[info.id] = retained[info.id];
          onCapture(info.id, retained[info.id]);
        } else if (!FINAL_STATUSES.has(info.status)) {
          throw new Error(`Cannot save ${info.canonicalName}: no live child or retained capture proves ownership.`);
        }
        continue;
      }
      if (!FINAL_STATUSES.has(info.status) && info.admission === "unknown") {
        throw new Error(`Cannot save ${info.canonicalName}: its task admission is unknown; inspect it before retrying.`);
      }
      let saved = retained[info.id];
      if (!live.restoredHeld && (!saved || live.handoffGeneration !== generation)) {
        onProgress?.(`capturing child ${info.canonicalName}`);
        live.handoffGeneration = generation;
        // Unknown helper text must never fall through to a provider request.
        // A parked run is not idle: dispatch the opted-in helper immediately.
        await this.sendCommand(live, { type: "pause" });
        const record = await this.control(live, { action: "capture", generation: `${generation}:${info.id}` });
        if (!record.snapshot) throw new Error(`Child ${info.canonicalName} returned no captured payload.`);
        saved = record.snapshot;
        retained[info.id] = saved;
        this.ordinaryPausedChildren.delete(info.id);
      }
      if (!saved) throw new Error(`Child ${info.canonicalName} has no retained capture.`);
      captured[info.id] = saved;
      if (!FINAL_STATUSES.has(live.info.status)) live.info.status = "suspended";
      live.info.suspensionGeneration = generation;
      saveInfo(live.info);
      this.notifyStatusChange(live.info);
      // Parent persistence must succeed before EOF makes get_entries unavailable.
      onCapture(info.id, saved);
      onProgress?.(`closing child ${info.canonicalName}`);
      await this.terminateProcess(live, true);
      assertSessionAuthority(saved, SessionManager.open(info.sessionFile));
    }
    return captured;
  }

  async prepareChildren(parentId: string, snapshots: Record<string, SavedSession>): Promise<void> {
    await this.reconciliation;
    this.captures.set(parentId, snapshots);
    for (const [id, saved] of Object.entries(snapshots)) {
      const info = readScopeInfos(parentId).find((entry) => entry.id === id);
      if (!info) throw new Error(`Saved child ${id} is missing its AgentInfo.`);
      assertSessionAuthority(saved, SessionManager.open(info.sessionFile));
      if (FINAL_STATUSES.has(info.status)) continue;
      if (saved.marker === "started" || saved.marker === "unknown") {
        const live = this.live.get(id);
        if (!live || live.expectedExit) {
          throw new Error(`Child ${info.canonicalName} lost its process after continuation admission; inspect unknown effects, do not replay it.`);
        }
        continue;
      }
      const live = this.live.get(id) ?? await this.startLiveAgent(info, undefined, undefined, true);
      let state = await this.sendCommand(live, { type: "get_state" });
      if (live.controlGeneration && state?.pauseState === "unpaused" && !state?.isStreaming) {
        // A failed arm may already own staged asides. Export them before retry.
        const record = await this.control(live, { action: "disarm", generation: live.controlGeneration });
        if (!record.snapshot) throw new Error(`Child ${info.canonicalName} did not retain its partial replay.`);
        Object.assign(saved, record.snapshot);
        state = await this.sendCommand(live, { type: "get_state" });
      }
      live.restoredHeld = true;
      if (live.restoreFailure) throw new Error(live.restoreFailure);
      if (state?.pauseState !== "paused" || state?.isStreaming) {
        throw new Error(`Child ${info.canonicalName} did not start paused; its template is unsupported for restoration.`);
      }
      await this.control(live, { action: "inspect", generation: `${saved.handoff.requestId}:prepare` });
    }
  }

  async resumeChild(
    parentId: string, id: string, saved: SavedSession, onUpdate: (saved: SavedSession) => void,
  ): Promise<{ complete: boolean; error?: string }> {
    const info = readScopeInfos(parentId).find((entry) => entry.id === id);
    if (!info) throw new Error(`Saved child ${id} is missing its AgentInfo.`);
    if (FINAL_STATUSES.has(info.status)) {
      const retained = hasUnresolvedInputs(saved);
      return retained ? { complete: false, error: `Terminal child ${info.canonicalName} still has retained input; inspect or explicitly discard it.` } : { complete: true };
    }
    const unresolved = hasUnresolvedInputs(saved);
    if (saved.marker === "started" && !unresolved) return { complete: true };
    if (saved.marker === "unknown") return { complete: false, error: `Child ${info.canonicalName} has an unknown prior admission.` };
    const live = this.live.get(id);
    if (!live || live.expectedExit) throw new Error(`Child ${info.canonicalName} has not been prepared.`);
    const generation = saved.handoff.requestId;
    live.releasing = true;
    let complete = false;
    try {
      let disposition: "started" | "queued" | "handled" | "rejected" | "unknown" = saved.marker === "started" ? "started" : "unknown";
      if (saved.marker !== "started") {
        await this.control(live, { action: "arm", generation, snapshot: saved });
        live.handoffGeneration = undefined;
        live.restoredHeld = false;
        const priorMarker = saved.marker;
        saved.marker = "unknown";
        try { onUpdate(saved); } catch (error) {
          saved.marker = priorMarker; // No RPC submission occurred.
          throw error;
        }
        try {
          const result = await this.sendCommand(live, { type: "prompt", message: CONTINUATION_MESSAGE });
          if (result?.disposition === "started" || result?.disposition === "queued" || result?.disposition === "handled") {
            disposition = result.disposition;
          }
        } catch (error) {
          if (error instanceof RpcRequestError && error.outcome === "rejected") disposition = "rejected";
          else live.logger.info("resume", "prompt acknowledgment is unknown", { error: formatAgentError(error) });
        }
        saved.marker = disposition === "queued" ? "unknown" : disposition;
        onUpdate(saved);
      }
      if (disposition !== "started") live.handoffGeneration = generation;
      const record = await this.control(live, { action: "finish", generation, disposition });
      if (!record.snapshot) throw new Error("Child release did not return its updated input ownership.");
      this.captures.get(parentId)![id] = record.snapshot;
      complete = record.ok && record.snapshot.marker === "started";
      onUpdate(record.snapshot);
      if (!complete) {
        live.info.status = "suspended";
        saveInfo(live.info);
        return { complete: false, error: record.error ?? record.snapshot.error ?? `Child ${info.canonicalName} did not admit every saved input.` };
      }
      return { complete: true };
    } finally {
      live.releasing = false;
      if (complete && live.settledWhileReleasing && !live.finalizedRun) {
        if (live.candidateError) this.markFailed(live, live.candidateError);
        else this.markCompleted(live);
      }
    }
  }

  async releaseUncapturedChildren(parentId: string): Promise<void> {
    for (const id of [...this.ordinaryPausedChildren]) {
      const live = this.live.get(id);
      if (!live || live.info.parentSessionId !== parentId) continue;
      if (FINAL_STATUSES.has(live.info.status)) { this.ordinaryPausedChildren.delete(id); continue; }
      const state = await this.sendCommand(live, { type: "get_state" });
      if (live.handoffGeneration && !state?.isStreaming) {
        throw new Error(`Child ${live.info.canonicalName} may already be handed off; retry capture before releasing it.`);
      }
      await this.sendCommand(live, { type: "resume" });
      live.handoffGeneration = undefined;
      this.ordinaryPausedChildren.delete(id);
    }
  }

  async discardSuspension(parentId: string): Promise<void> {
    // The coordinator publishes revocation first. Forget every extension owner,
    // including live child replay controllers, without aborting admitted runs.
    await this.reconciliation;
    this.captures.delete(parentId);
    for (const persisted of readScopeInfos(parentId)) {
      const live = this.live.get(persisted.id);
      const info = live?.info ?? persisted;
      if (live?.controlGeneration) {
        await this.control(live, { action: "discard", generation: live.controlGeneration });
        live.controlGeneration = undefined;
      }
      if (live) {
        const state = await this.sendCommand(live, { type: "get_state" });
        if (state?.isStreaming || state?.isCompacting) {
          info.status = "running";
          live.handoffGeneration = undefined;
          live.restoredHeld = false;
          if (state.pauseState !== "unpaused") await this.sendCommand(live, { type: "resume" });
          this.ordinaryPausedChildren.delete(info.id);
        } else if (info.status === "suspended") {
          await this.terminateProcess(live, true);
          info.status = "interrupted";
        }
      } else if (info.status === "suspended") info.status = "interrupted";
      delete info.suspensionGeneration;
      saveInfo(info);
    }
    await this.releaseUncapturedChildren(parentId);
    this.endPause(parentId);
  }

  private clearModelResponseTimer(live: LiveAgent): void {
    if (live.modelResponseTimer) clearTimeout(live.modelResponseTimer);
    delete live.modelResponseTimer;
  }

  private startModelResponseTimer(live: LiveAgent): void {
    this.clearModelResponseTimer(live);
    const timeoutMs = Math.max(
      0,
      this.options.modelResponseTimeoutMs ?? loadSubagentConfig().modelResponseTimeoutMs ?? DEFAULT_MODEL_RESPONSE_TIMEOUT_MS,
    );
    if (timeoutMs === 0) return;
    live.modelResponseTimer = setTimeout(() => {
      delete live.modelResponseTimer;
      if (live.processFinished || live.expectedExit || live.finalizedRun) return;
      const error = `Model response exceeded ${timeoutMs} ms without completing.`;
      this.markFailed(live, error);
      void this.terminateProcess(live).catch((terminationError) => {
        live.logger.info("timeout", "failed to terminate timed-out child", {
          error: terminationError instanceof Error ? terminationError.message : String(terminationError),
        });
      });
    }, timeoutMs);
    live.modelResponseTimer.unref?.();
  }

  private handleLine(live: LiveAgent, line: string): void {
    if (!line.trim()) return;
    let event: any;
    try { event = JSON.parse(line); } catch {
      live.logger.info("rpc", "ignored invalid JSON line", { line: line.slice(0, 1000) });
      return;
    }
    if (event.type === "extension_ui_request" && event.method === "notify"
      && typeof event.message === "string" && event.message.startsWith(EXTENSION_NOTIFY)) {
      // Dispatch without blocking the response loop: handlers can make nested RPC requests.
      void this.handleExtensionRequest(live, event.message.slice(EXTENSION_NOTIFY.length));
      return;
    }
    if (event.type === "extension_ui_request" && event.method === "notify"
      && typeof event.message === "string" && event.message.startsWith(LINK_REPLY_NOTIFY)) {
      // Notification handling must not block the RPC response loop (the tool is still running).
      void this.handleLinkReply(live, event.message.slice(LINK_REPLY_NOTIFY.length));
      return;
    }
    if (event.type === "extension_ui_request" && event.method === "notify"
      && typeof event.message === "string" && event.message.startsWith(PEER_NOTIFY)) {
      void this.handlePeerRequest(live, event.message.slice(PEER_NOTIFY.length));
      return;
    }
    live.broadcaster.broadcast(event);
    if (event.type === "pause_state_changed" && event.state === "paused") this.clearModelResponseTimer(live);
    if (event.type === "response") {
      const pending = event.id ? live.pending.get(event.id) : undefined;
      if (!pending) return;
      clearTimeout(pending.timer);
      live.pending.delete(event.id);
      if (event.success) pending.resolve(event.data);
      else pending.reject(new RpcRequestError(event.error || "RPC command failed", "rejected"));
      return;
    }
    const highFrequencyUpdate = event.type === "message_update" || event.type === "tool_execution_update";
    if (!highFrequencyUpdate) {
      const persisted = readInfoFile(live.info.infoFile);
      if (persisted && FINAL_STATUSES.has(persisted.status) && persisted.status !== live.info.status) {
        this.adoptTerminalState(live, persisted);
        return;
      }
    }
    // An extension handler may admit actual user input after the prior run settles.
    // Its in-flight command keeps the process owned; a native start is the evidence
    // of a new run, not the handler's opaque JSON result.
    if (event.type === "agent_start" && live.extensionDeliveries && live.info.status === "completed") {
      live.finalizedRun = false;
      // This is fresh native input, not continuation of the already reported final.
      live.candidateResponse = "";
      live.candidateError = undefined;
      live.candidateReported = false;
      live.candidateParentOwned = !live.info.peerEpisode;
    }
    if (event.type === "agent_start" && live.releasing) {
      live.finalizedRun = false;
      live.settledWhileReleasing = false;
    }
    if (live.finalizedRun || live.expectedExit) return;
    if (event.type === "agent_start") {
      live.info.status = "running";
      live.info.lastActivity = Date.now();
      saveInfo(live.info);
      live.lastActivityPersistedAt = live.info.updatedAt;
      this.notifyStatusChange(live.info);
      return;
    }
    if (event.type === "message_start" && event.message?.role === "assistant") {
      // A further assistant response proves the preceding completed text was not final.
      this.reportCommentary(live);
      live.candidateResponse = "";
      live.candidateError = undefined;
      live.candidateReported = false;
      this.startModelResponseTimer(live);
      return;
    }
    if (highFrequencyUpdate) {
      live.info.status = "running";
      live.info.lastActivity = Date.now();
      if (live.info.lastActivity - live.lastActivityPersistedAt >= ACTIVITY_PERSIST_INTERVAL_MS) {
        saveInfo(live.info);
        live.lastActivityPersistedAt = live.info.updatedAt;
      }
      return;
    }
    if (event.type === "tool_execution_start" || event.type === "tool_execution_end") {
      live.info.status = "running";
      live.info.lastActivity = Date.now();
      saveInfo(live.info);
      live.lastActivityPersistedAt = live.info.updatedAt;
      return;
    }
    if (event.type === "message_end" && event.message?.role === "assistant") {
      this.clearModelResponseTimer(live);
      live.candidateResponse = extractTextFromMessage(event.message).trim();
      live.candidateError = event.message.stopReason === "error" || event.message.stopReason === "aborted"
        ? event.message.errorMessage || `Agent ended with ${event.message.stopReason}.`
        : undefined;
      live.candidateReported = false;
      live.candidateParentOwned = !live.info.peerEpisode;
      // Tool-calling text must arrive before a possibly long-running tool finishes.
      if (event.message.stopReason === "toolUse") this.reportCommentary(live);
      return;
    }
    if (event.type === "agent_end") {
      const lastAssistant = [...(event.messages ?? [])].reverse().find((message: any) => message?.role === "assistant");
      if (lastAssistant) {
        live.candidateResponse = extractTextFromMessage(lastAssistant).trim();
        live.candidateError = lastAssistant.stopReason === "error" || lastAssistant.stopReason === "aborted"
          ? lastAssistant.errorMessage || `Agent ended with ${lastAssistant.stopReason}.`
          : undefined;
      }
      return;
    }
    if (event.type === "auto_retry_end" && event.success === false && event.finalError) {
      live.candidateError = event.finalError;
      return;
    }
    if (event.type === "agent_settled") {
      this.clearModelResponseTimer(live);
      if (live.info.status === "interrupted" || live.finalizedRun) return;
      if (live.handoffGeneration && event.aborted === true) return;
      const saved = this.captures.get(live.info.parentSessionId)?.[live.info.id];
      if (live.releasing || (saved && hasUnresolvedInputs(saved))) {
        live.settledWhileReleasing = true;
        return;
      }
      if (live.candidateError) this.markFailed(live, live.candidateError);
      else this.markCompleted(live);
      if (this.pauses.has(live.info.parentSessionId) || live.linkDeliveries) return;
      void this.terminateProcess(live).catch((error) => {
        live.logger.info("hibernate", "failed to terminate settled child", { error: error instanceof Error ? error.message : String(error) });
      });
    }
  }

  private reportCommentary(live: LiveAgent): void {
    if (!live.candidateResponse || live.candidateError || live.candidateReported
      || !live.candidateParentOwned || live.info.peerEpisode || live.restoredHeld) return;
    live.candidateReported = true;
    this.pushMailbox({
      id: randomUUID(), parentSessionId: live.info.parentSessionId,
      agentName: live.info.canonicalName, status: "running",
      commentary: live.candidateResponse, createdAt: Date.now(),
    });
  }

  private adoptTerminalState(live: LiveAgent, persisted: AgentInfo): void {
    if (live.finalizedRun) return;
    live.info = persisted;
    live.finalizedRun = true;
    this.notifyStatusChange(persisted);
    if (persisted.status === "completed" && persisted.peerEpisode) return;
    this.pushMailbox({
      id: randomUUID(),
      parentSessionId: persisted.parentSessionId,
      agentName: persisted.canonicalName,
      status: persisted.status,
      ...(persisted.peerEpisode ? { attention: true as const } : {}),
      finalResponse: persisted.finalResponse,
      error: persisted.error,
      createdAt: Date.now(),
    });
  }

  private markCompleted(live: LiveAgent): void {
    if (live.restoredHeld) {
      this.markFailed(live, "Restored child completed work before continuation admission; its template is unsupported.");
      return;
    }
    if (live.finalizedRun) return;
    live.finalizedRun = true;
    live.info.status = "completed";
    live.info.finalResponse = live.candidateResponse;
    delete live.info.error;
    live.info.completedAt = Date.now();
    live.info.lastActivity = Date.now();
    saveInfo(live.info);
    this.notifyStatusChange(live.info);
    if (live.info.peerEpisode) {
      void this.completePeerEpisode(live.info).catch(error => this.pushMailbox({ attention: true,
        id: randomUUID(), parentSessionId: live.info.parentSessionId, agentName: live.info.canonicalName,
        status: "failed", error: `Peer completion routing failed: ${formatAgentError(error)}`, createdAt: Date.now() }));
      return;
    }
    this.pushMailbox({
      id: randomUUID(),
      parentSessionId: live.info.parentSessionId,
      agentName: live.info.canonicalName,
      status: "completed",
      finalResponse: live.info.finalResponse,
      ...(live.candidateReported ? { finalResponseReported: true as const } : {}),
      createdAt: Date.now(),
    });
  }

  private markFailed(live: LiveAgent, error: string): void {
    if (live.finalizedRun) return;
    if (live.restoredHeld) {
      // A held process owns no task yet. Its startup failure cannot complete the
      // saved task or authorize dropping its capture on the next retry.
      this.clearModelResponseTimer(live);
      live.info.status = "suspended";
      live.info.error = `Restoration failed before continuation admission: ${formatAgentError(error)}`;
      live.restoreFailure = live.info.error;
      delete live.info.finalResponse;
      delete live.info.completedAt;
      saveInfo(live.info);
      this.notifyStatusChange(live.info);
      return;
    }
    live.finalizedRun = true;
    live.info.status = "failed";
    live.info.error = formatAgentError(error);
    delete live.info.finalResponse;
    live.info.completedAt = Date.now();
    live.info.lastActivity = Date.now();
    saveInfo(live.info);
    this.notifyStatusChange(live.info);
    this.pushMailbox({
      id: randomUUID(),
      parentSessionId: live.info.parentSessionId,
      agentName: live.info.canonicalName,
      status: "failed",
      ...(live.info.peerEpisode ? { attention: true as const } : {}),
      error,
      createdAt: Date.now(),
    });
  }

  private removeMailboxEvents(parentSessionId: string, agentName: string): void {
    for (let index = this.mailbox.length - 1; index >= 0; index--) {
      const event = this.mailbox[index];
      if (!event.attention && event.commentary === undefined && event.parentSessionId === parentSessionId && event.agentName === agentName) this.mailbox.splice(index, 1);
    }
  }

  private pushMailbox(event: AgentCompletionEvent, notify = true): void {
    if (event.attention || event.commentary !== undefined) {
      this.mailbox.push(event);
      if (notify) this.notifyUnclaimedCompletion(event);
      return;
    }
    this.removeMailboxEvents(event.parentSessionId, event.agentName);
    const waiterIndex = this.waiters.findIndex((waiter) => waiter.parentSessionId === event.parentSessionId && targetMatches(event, waiter.targets));
    if (waiterIndex !== -1) {
      const [waiter] = this.waiters.splice(waiterIndex, 1);
      waiter.resolve(event);
      return;
    }
    this.mailbox.push(event);
    const matchingClaims = [...this.waitAllClaims].filter((claim) =>
      claim.parentSessionId === event.parentSessionId && claim.targets.has(event.agentName)
    );
    if (notify) {
      for (const claim of matchingClaims) claim.suppressedEventIds.add(event.id);
      if (!matchingClaims.length) this.notifyUnclaimedCompletion(event);
    }
  }

  listAgents(pathPrefix: string | undefined, parentSessionId: string, includeAll = false): AgentListEntry[] {
    const prefix = pathPrefix?.trim().replace(/^\/+/, "");
    const infos = includeAll ? readAllInfos() : readScopeInfos(parentSessionId);
    return infos
      .filter((info) => !prefix || info.taskName.startsWith(prefix))
      .map((info) => ({
        agent_name: info.canonicalName,
        agent_status: info.status,
        last_task_message: previewText(info.lastTaskMessage),
        ...(includeAll ? { parent_session_id: info.parentSessionId } : {}),
      }));
  }

  getAgentInfo(target: string, parentSessionId: string): AgentInfo {
    const info = getAgent(target, parentSessionId);
    if (!info) throw new Error(`Agent not found in this parent session: ${target}`);
    return info;
  }

  readAgentResponse(target: string, parentSessionId: string): AgentResponseEntry {
    return this.agentResponse(this.getAgentInfo(target, parentSessionId));
  }

  private agentResponse(info: AgentInfo): AgentResponseEntry {
    return {
      agent_name: info.canonicalName,
      status: info.status,
      ...(info.finalResponse !== undefined ? { finalResponse: info.finalResponse } : {}),
      ...(info.error ? { error: info.error } : {}),
      last_task_message: previewText(info.lastTaskMessage),
    };
  }

  private finishWaitTarget(parentSessionId: string, agentName: string): void {
    this.defaultWaitAllTargets.get(parentSessionId)?.delete(canonicalAgentName(agentName));
  }

  async waitAgent(parentSessionId: string, targets?: string[], signal?: AbortSignal): Promise<{ message: string; event?: AgentCompletionEvent; paused?: boolean; reason?: "timeout"; pending?: string[] }> {
    if (this.pauses.has(parentSessionId)) return { message: "Subagent group paused; no completion was consumed.", paused: true };
    const waitSignal = signal ? AbortSignal.any([signal, this.shutdownController.signal]) : this.shutdownController.signal;
    throwIfAborted(waitSignal);
    const normalizedTargets = targets?.length ? new Set(targets.map(canonicalAgentName)) : undefined;
    const existing = consumeFirstMatchingMailboxEvent(this.mailbox, parentSessionId, normalizedTargets);
    if (existing) {
      this.finishWaitTarget(parentSessionId, existing.agentName);
      return { message: `Wait completed: ${existing.agentName} ${existing.status}.`, event: existing };
    }
    if (normalizedTargets) {
      const targetInfos = readScopeInfos(parentSessionId).filter((info) => normalizedTargets.has(info.canonicalName));
      if (!targetInfos.length) throw new Error(`Agent not found in this parent session: ${Array.from(normalizedTargets).join(", ")}`);
      const finalInfo = targetInfos.find((info) => info.peerEpisode || FINAL_STATUSES.has(info.status));
      if (finalInfo) {
        this.finishWaitTarget(parentSessionId, finalInfo.canonicalName);
        return {
          message: `Wait completed: ${finalInfo.canonicalName} ${finalInfo.status}.`,
          event: {
            id: randomUUID(),
            parentSessionId,
            agentName: finalInfo.canonicalName,
            status: finalInfo.peerEpisode?.parentResult.status ?? finalInfo.status,
            finalResponse: finalInfo.peerEpisode ? finalInfo.peerEpisode.parentResult.finalResponse : finalInfo.finalResponse,
            error: finalInfo.peerEpisode ? finalInfo.peerEpisode.parentResult.error : finalInfo.error,
            createdAt: Date.now(),
          },
        };
      }
    }
    return await new Promise((resolve, reject) => {
      let waiter: Waiter;
      let settled = false;
      const settle = (callback: () => void) => {
        if (settled) return;
        settled = true;
        waitSignal.removeEventListener("abort", onAbort);
        this.waiters = this.waiters.filter((candidate) => candidate !== waiter);
        callback();
      };
      const onAbort = () => settle(() => {
        if (waitSignal.reason instanceof WaitTimeout) {
          const pending = readScopeInfos(parentSessionId)
            .filter((info) => (!normalizedTargets || normalizedTargets.has(info.canonicalName)) && !info.peerEpisode && !FINAL_STATUSES.has(info.status))
            .map((info) => info.canonicalName);
          resolve({ message: "Wait timed out; child agents were not stopped.", reason: "timeout", pending });
        } else reject(abortError(waitSignal));
      });
      waiter = {
        parentSessionId,
        targets: normalizedTargets,
        resolve: (event) => settle(() => {
          if (!event) {
            resolve({ message: "Subagent group paused; no completion was consumed.", paused: true });
            return;
          }
          this.finishWaitTarget(parentSessionId, event.agentName);
          resolve({ message: `Wait completed: ${event.agentName} ${event.status}.`, event });
        }),
      };
      this.waiters.push(waiter);
      waitSignal.addEventListener("abort", onAbort, { once: true });
      if (waitSignal.aborted) onAbort();
    });
  }

  async waitAllAgents(parentSessionId: string, targets?: string[], signal?: AbortSignal): Promise<{ message: string; responses: AgentResponseEntry[]; paused?: boolean; reason?: "timeout"; pending?: string[] }> {
    const waitSignal = signal ? AbortSignal.any([signal, this.shutdownController.signal]) : this.shutdownController.signal;
    throwIfAborted(waitSignal);
    const explicitTargets = targets?.length ? new Set(targets.map(canonicalAgentName)) : undefined;
    const defaultTargets = this.defaultWaitAllTargets.get(parentSessionId) ?? new Set<string>();
    const targetSet = explicitTargets ?? new Set(defaultTargets);
    if (explicitTargets) {
      const infos = readScopeInfos(parentSessionId);
      const missing = [...explicitTargets].filter((target) => !infos.some((info) => target === info.canonicalName));
      if (missing.length) throw new Error(`Agent not found in this parent session: ${missing.join(", ")}`);
    }
    const matchingInfos = () => readScopeInfos(parentSessionId).filter((info) => targetSet.has(info.canonicalName));
    const pendingNames = () => matchingInfos().filter((info) => !info.peerEpisode && !FINAL_STATUSES.has(info.status)).map((info) => info.canonicalName);
    const finalize = (pending: string[] = []) => {
      const responses = matchingInfos().filter((info) => info.peerEpisode || FINAL_STATUSES.has(info.status))
        .map((info) => info.peerEpisode?.parentResult ?? this.agentResponse(info));
      for (const response of responses) this.finishWaitTarget(parentSessionId, response.agent_name);
      for (let index = this.mailbox.length - 1; index >= 0; index--) {
        const event = this.mailbox[index];
        if (!event.attention && event.commentary === undefined && event.parentSessionId === parentSessionId && responses.some((response) => response.agent_name === event.agentName)) this.mailbox.splice(index, 1);
      }
      return {
        message: pending.length ? "Wait timed out; child agents were not stopped." : "All target agents reached final status.",
        responses,
        ...(pending.length ? { reason: "timeout" as const, pending } : {}),
      };
    };
    const claim = { parentSessionId, targets: targetSet, suppressedEventIds: new Set<string>() };
    this.waitAllClaims.add(claim);
    try {
      while (true) {
        throwIfAborted(waitSignal);
        if (this.pauses.has(parentSessionId)) return { message: "Subagent group paused; no completion was consumed.", responses: [], paused: true };
        if (!pendingNames().length) return finalize();
        await delay(250, undefined, { signal: waitSignal });
      }
    } catch (error) {
      if (waitSignal.reason instanceof WaitTimeout && !this.shutdownController.signal.aborted) return finalize(pendingNames());
      throw error;
    } finally {
      this.waitAllClaims.delete(claim);
      for (const eventId of claim.suppressedEventIds) {
        const event = this.mailbox.find((candidate) => candidate.id === eventId);
        if (!event) continue;
        const claimedElsewhere = [...this.waitAllClaims].some((candidate) =>
          candidate.parentSessionId === event.parentSessionId && candidate.targets.has(event.agentName)
        );
        if (!claimedElsewhere) this.notifyUnclaimedCompletion(event);
      }
    }
  }

  sendMessage(parentSessionId: string, target: string, message: string, toolCallId?: string): Promise<{ delivery: "steer" | "prompt" }> {
    return this.submit(parentSessionId, toolCallId, () => this.sendAdmittedMessage(parentSessionId, target, message));
  }

  private async sendAdmittedMessage(parentSessionId: string, target: string, message: string): Promise<{ delivery: "steer" | "prompt" }> {
    await this.reconciliation;
    let info = this.getAgentInfo(target, parentSessionId);
    let live = this.live.get(info.id);
    if (live?.expectedExit) {
      await live.termination;
      live = undefined;
      info = this.getAgentInfo(target, parentSessionId);
    }
    if (info.status === "suspended") throw new Error("Agent is suspended; use /unpause before sending new work.");
    // Only an actual parent send changes the episode owner back to the parent.
    delete info.peerEpisode;
    if (live) delete live.info.peerEpisode;
    saveInfo(info);
    const wasLive = Boolean(live);
    if (!live) {
      if (info.childProcess) await this.terminateOwnedChild(info);
      if (info.status === "starting" || info.status === "running") {
        info.status = "interrupted";
        info.lastActivity = Date.now();
        saveInfo(info);
      }
      live = await this.startLiveAgent(info);
    }
    if (wasLive && (info.status === "starting" || info.status === "running")) {
      await this.sendCommand(live, { type: "steer", message });
      info.lastTaskMessage = message;
      info.lastActivity = Date.now();
      saveInfo(info);
      return { delivery: "steer" };
    }
    try {
      await this.prompt(live, message, message);
      return { delivery: "prompt" };
    } catch (error) {
      if (error instanceof RpcRequestError && error.outcome === "unknown") throw error;
      await this.terminateProcess(live);
      throw error;
    }
  }

  async interruptAgent(parentSessionId: string, target: string): Promise<{ previous_status: AgentRuntimeStatus }> {
    await this.reconciliation;
    const info = this.getAgentInfo(target, parentSessionId);
    const previous = info.status;
    if (previous !== "starting" && previous !== "running") return { previous_status: previous };
    const live = this.live.get(info.id);
    info.status = "interrupted";
    info.lastActivity = Date.now();
    saveInfo(info);
    this.notifyStatusChange(info);
    if (live) {
      live.info.status = "interrupted";
      live.info.lastActivity = info.lastActivity;
      live.finalizedRun = true;
      await this.terminateProcess(live);
    } else {
      await this.terminateOwnedChild(info);
    }
    if (!info.peerEpisode) {
      this.finishWaitTarget(parentSessionId, info.canonicalName);
      this.pushMailbox({ id: randomUUID(), parentSessionId, agentName: info.canonicalName, status: "interrupted", createdAt: Date.now() }, false);
    }
    return { previous_status: previous };
  }

  private signalProcessTree(live: LiveAgent, signal: NodeJS.Signals): void {
    try {
      if (process.platform !== "win32" && live.proc.pid) process.kill(-live.proc.pid, signal);
      else live.proc.kill(signal);
    } catch {
      try { live.proc.kill(signal); } catch {}
    }
  }

  private async forceKillWindowsTree(live: LiveAgent): Promise<void> {
    if (process.platform !== "win32" || !live.proc.pid) return;
    await new Promise<void>((resolve) => {
      const killer = spawn("taskkill", ["/pid", String(live.proc.pid), "/T", "/F"], { stdio: "ignore" });
      killer.once("error", () => resolve());
      killer.once("exit", () => resolve());
    });
  }

  private terminateProcess(live: LiveAgent, captured = false): Promise<void> {
    this.clearModelResponseTimer(live);
    if (live.processFinished) return Promise.resolve();
    if (live.termination) return live.termination;
    live.termination = (async () => {
      const abortRequest = captured ? Promise.resolve() : this.sendCommand(live, { type: "abort" }, 1000);
      live.expectedExit = true;
      try { await abortRequest; } catch {}
      try { live.proc.stdin.end(); } catch {}
      await Promise.race([live.exitPromise, delay(500)]);
      if (!live.processFinished) {
        this.signalProcessTree(live, "SIGTERM");
        await Promise.race([live.exitPromise, delay(1000)]);
      }
      if (!live.processFinished) {
        if (process.platform === "win32") await this.forceKillWindowsTree(live);
        else this.signalProcessTree(live, "SIGKILL");
        await Promise.race([live.exitPromise, delay(1000)]);
      }
      if (!live.processFinished) throw new Error(`Unable to terminate child Pi process for ${live.info.canonicalName}.`);
    })();
    return live.termination;
  }

  async shutdown(): Promise<void> {
    this.shutdownController.abort(new Error("Agent manager shut down."));
    await this.reconciliation;
    const terminations: Promise<void>[] = [];
    for (const live of this.live.values()) {
      if (live.info.status === "starting" || live.info.status === "running") {
        live.info.status = "interrupted";
        live.info.lastActivity = Date.now();
        live.finalizedRun = true;
        saveInfo(live.info);
        this.notifyStatusChange(live.info);
      }
      terminations.push(this.terminateProcess(live, live.info.status === "suspended"));
    }
    await Promise.allSettled(terminations);
  }
}

export function writeFullToolOutput(content: string): string {
  const directory = path.join(getRunsDir(), "_outputs");
  ensurePrivateDir(directory, true);
  const file = path.join(directory, `${Date.now()}-${randomUUID()}.txt`);
  fs.writeFileSync(file, content);
  return file;
}
