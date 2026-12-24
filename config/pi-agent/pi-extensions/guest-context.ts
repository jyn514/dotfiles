import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { AgentMessage } from "@earendil-works/pi-agent-core";
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { expandInstructionFile } from "./pi-instruction-includes.ts";
import {
  rewritePiResourcePaths, sessionToolMetadataToGuest, sessionToolTextToGuest,
} from "./guest-tools-core.ts";
import { createGuestAttachment, toolExecutionMetadata } from "../../../libexec/pi-tool-execution.ts";

/** The same request projection for normal parent turns and generated checkpoints.
 * Bind launch-selected paths once, but read instructions and caller cwd for each
 * request. Stored history, quoted evidence, routing and tool execution stay intact.
 */
export function guestContextProjection(attachment = createGuestAttachment(process.env)) {
  if (!attachment) return async (messages: AgentMessage[], _ctx: ExtensionContext) => messages;
  if (!attachment.cwd) throw new Error("guest working directory is unavailable");
  const { repository, resourcePaths } = attachment;
  const sandboxContext = renderSandboxContext(repository, process.env.CODEX_SANDBOX_JJ_PUSH_SUMMARY);
  const hostRepository = Object.entries(resourcePaths)
    .find(([, guestPath]) => guestPath === repository)?.[0];
  const instructionFiles = [
    ...(hostRepository ? [join(hostRepository, ".agents/sandbox/AGENTS.md")] : []),
    join(homedir(), ".agents/sandbox/AGENTS.md"),
  ];

  return async (messages: AgentMessage[], ctx: ExtensionContext): Promise<AgentMessage[]> => {
    const cwd = attachment.workingDirectory(ctx);
    const instructions: string[] = [];
    for (const path of instructionFiles) {
      if (existsSync(path)) instructions.push(await expandInstructionFile(path));
    }
    const sandboxInstructions = instructions.length
      ? rewritePiResourcePaths(instructions.join("\n\n"), resourcePaths)
      : null;
    const rewriteSystem = (text: string) => rewritePiResourcePaths(text, resourcePaths)
      .replace(/^Current working directory: .*$/m, () => `Current working directory: ${cwd}`)
      .replace(/<cwd>\n[^\n]*\n<\/cwd>/g, () => `<cwd>\n${cwd}\n</cwd>`);
    const rewriteSkill = (text: string) =>
      /^<skill name="[^"]+" location="[^"]+">\n/.test(text)
        ? rewritePiResourcePaths(text, resourcePaths)
        : text;
    let firstSystem = true;
    return messages.map((message) => {
      if (message.role === "system") {
        const sections = Object.fromEntries(
          Object.entries(message.sections ?? {}).map(([name, text]) =>
            [name, text === null ? null : rewriteSystem(text)]),
        );
        if (firstSystem || message.sections?.sandbox_context !== undefined) {
          sections.sandbox_context = sandboxContext;
        }
        if (firstSystem || message.sections?.sandbox_instructions !== undefined) {
          sections.sandbox_instructions = sandboxInstructions;
        }
        firstSystem = false;
        return {
          ...message,
          content: typeof message.content === "string"
            ? rewriteSystem(message.content)
            : message.content.map((block) => ({ ...block, text: rewriteSystem(block.text) })),
          ...(sections ? { sections } : {}),
        };
      }
      if (message.role === "toolResult" &&
        (message.toolName === "search_sessions" || message.toolName === "read_session") &&
        toolExecutionMetadata(message.details)?.target !== "guest") {
        return {
          ...message,
          details: sessionToolMetadataToGuest(message.details, resourcePaths),
          content: message.content.map((block) => block.type === "text"
            ? { ...block, text: sessionToolTextToGuest(message.toolName, block.text, message.details, resourcePaths) }
            : block),
        };
      }
      // Link identities can contain paths; project cwd lines only, not names or host UI metadata.
      if (message.role === "toolResult" && message.toolName === "link_list") {
        return {
          ...message,
          content: message.content.map((block) => block.type === "text"
            ? { ...block, text: block.text.replace(/^([ \t]+cwd: )(.+)$/gm,
              (_line: string, label: string, path: string) => label + rewritePiResourcePaths(path, resourcePaths)) }
            : block),
        };
      }
      if (message.role !== "user") return message;
      return {
        ...message,
        content: typeof message.content === "string"
          ? rewriteSkill(message.content)
          : message.content.map((block) => block.type === "text"
            ? { ...block, text: rewriteSkill(block.text) }
            : block),
      };
    });
  };
}

/** Keep launch metadata in one Markdown paragraph, even for syntax-like names. */
function escapePromptLiteral(value: string): string {
  return value.replace(/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}<>`\\]/gu, (character) =>
    character.split("").map((unit) => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`).join(""));
}

/** Project the launcher report; missing or unreadable reports make no push claim. */
function renderSandboxContext(repository: string | undefined, pushSummary: string | undefined): string | null {
  if (!repository) return null;
  const checkout = escapePromptLiteral(repository);
  const workspace = readFileSync(new URL("../../agents/sandbox-context.md", import.meta.url), "utf8")
    .replaceAll("{{repository}}", () => checkout).trim();
  const push = renderJjPushSummary(checkout, pushSummary);
  return [workspace, push].filter(Boolean).join("\n\n");
}

/** Describe launch authority without deriving it from the per-request cwd. */
function renderJjPushSummary(checkout: string, raw: string | undefined): string | undefined {
  if (raw === undefined) return;
  let summary: unknown;
  try {
    summary = JSON.parse(raw);
  } catch {
    return;
  }
  if (summary === null) return `JJ push is disabled for the launch checkout \`${checkout}\`.`;
  if (typeof summary !== "object" || Array.isArray(summary)
    || !("remote" in summary) || typeof summary.remote !== "string" || !summary.remote.trim()
    || !("branch_prefix" in summary)) return;
  const prefix = summary.branch_prefix;
  const validPrefix = (value: unknown): value is string => typeof value === "string" && !!value.trim();
  if (!validPrefix(prefix) && !(Array.isArray(prefix) && prefix.length > 0 && prefix.every(validPrefix))) return;
  const remote = escapePromptLiteral(summary.remote);
  const branches = typeof prefix === "string"
    ? `prefix \`${escapePromptLiteral(prefix)}\``
    : `any of these prefixes: ${prefix.map((value) => `\`${escapePromptLiteral(value)}\``).join(", ")}`;
  return `JJ push from the launch checkout \`${checkout}\` only, to remote \`${remote}\`: `
    + `select branches explicitly under ${branches}. `
    + "Git enforces JJ's exact lease per ref. No branch deletion or tag pushes.";
}
