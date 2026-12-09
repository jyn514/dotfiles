import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import type * as Pi from "@earendil-works/pi-coding-agent";
import type { Marked, Token, Tokens } from "@earendil-works/pi-tui";
import type { ToolExecutionContext } from "../../../libexec/pi-tool-execution.ts";

export type ReadHeadingInput = Pi.ReadToolInput & { heading?: string };

function headingLabel(tokens: Token[]): string {
  return tokens.map(token => {
    switch (token.type) {
      case "html": return "";
      case "br": return "\n";
      default:
        if ("tokens" in token && token.tokens) return headingLabel(token.tokens);
        return "text" in token ? token.text : "";
    }
  }).join("");
}

function findAnchor(headings: Tokens.Heading[], fragment: string) {
  let requested: string;
  try {
    requested = decodeURIComponent(fragment.slice(1));
  } catch {
    throw new Error(`Markdown heading anchor ${JSON.stringify(fragment)} has invalid percent encoding`);
  }
  const used = new Set<string>();
  const nextSuffix = new Map<string, number>();
  for (const heading of headings) {
    // Use the parsed label so formatting and link destinations don't enter the slug.
    const base = headingLabel(heading.tokens).toLowerCase()
      .replace(/[^\p{L}\p{M}\p{N}\p{Pc} -]/gu, "").replaceAll(" ", "-");
    let anchor = base;
    let suffix = nextSuffix.get(base) ?? 1;
    while (used.has(anchor)) anchor = `${base}-${suffix++}`;
    used.add(anchor);
    nextSuffix.set(base, suffix);
    if (anchor === requested) return heading;
  }
  throw new Error(`Markdown heading anchor ${JSON.stringify(fragment)} not found`);
}

function findHeading(headings: Tokens.Heading[], heading: string) {
  if (heading.startsWith("#")) return findAnchor(headings, heading);
  const matches = headings.filter(token => token.text === heading);
  if (!matches.length) throw new Error(`Markdown heading ${JSON.stringify(heading)} not found`);
  if (matches.length > 1) throw new Error(`Markdown heading ${JSON.stringify(heading)} is ambiguous; use its #anchor or a line read instead`);
  return matches[0];
}

function findSection(text: string, heading: string, MarkdownParser: typeof Marked) {
  const parser = new MarkdownParser();
  const offsets = new WeakMap<Tokens.Heading, number>();
  // Marked tokens don't carry positions, and concatenating their raw strings can
  // omit source (for example duplicate link definitions). Record positions as
  // Marked recognizes headings in the remaining input, then use top-level tokens only.
  const tokenizer = new class extends parser.Tokenizer {
    heading(src: string) {
      const token = super.heading(src);
      if (token) offsets.set(token, text.length - src.length);
      return token;
    }
    lheading(src: string) {
      const token = super.lheading(src);
      if (token) offsets.set(token, text.length - src.length);
      return token;
    }
  }();
  const headings = parser.lexer(text, { ...parser.defaults, tokenizer })
    .filter((token): token is Tokens.Heading => token.type === "heading");
  const match = findHeading(headings, heading);
  const next = headings.slice(headings.indexOf(match) + 1).find(token => token.depth <= match.depth);
  const start = offsets.get(match)!;
  return { start, end: next ? offsets.get(next)! : text.length };
}

export async function readHeadingWorker(params: ReadHeadingInput, ctx: ToolExecutionContext) {
  const sdk: typeof Pi = await import(ctx.piModule);
  const read = sdk.createReadTool(ctx.cwd);
  if (params.heading === undefined) {
    return read.execute("guest-read", params, ctx.signal, ctx.onUpdate);
  }
  const { path, heading, offset, limit } = params;
  if (!heading.trim()) throw new Error("heading must contain Markdown heading text or a #anchor");
  if (limit !== undefined && (!Number.isSafeInteger(limit) || limit < 1)) {
    throw new Error("limit must be a positive integer when reading by heading");
  }

  // Use native path resolution, access, cancellation and text-size limits. Work
  // from that single read so a later edit can't move the selected line range.
  const source = await read.execute("guest-read-heading", { path }, ctx.signal);
  if (typeof source.structuredContent !== "string" || source.content.some(block => block.type === "image")) {
    throw new Error("heading can only be used with Markdown text files");
  }
  const sdkRequire = createRequire(ctx.piModule);
  const tui: typeof import("@earendil-works/pi-tui") = await import(pathToFileURL(sdkRequire.resolve("@earendil-works/pi-tui")).href);
  ctx.signal.throwIfAborted();
  const text = source.structuredContent.replace(/\r\n?/g, "\n");
  const { start, end } = findSection(text, heading, tui.Marked);
  const firstLine = text.slice(0, start).split("\n").length;
  const lines = text.slice(start, end).split("\n");
  if (lines.at(-1) === "") lines.pop();
  const lastLine = firstLine + lines.length - 1;
  const from = offset ?? firstLine;
  if (!Number.isSafeInteger(from) || from < firstLine || from > lastLine) {
    throw new Error(`offset must be a file line within heading ${JSON.stringify(heading)} (lines ${firstLine}–${lastLine})`);
  }
  const startIndex = from - firstLine;
  const selected = lines.slice(startIndex, limit === undefined ? undefined : startIndex + limit).join("\n");
  const preview = sdk.truncateHead(selected);
  let content = preview.content;
  const requestedLines = Math.min(limit ?? lines.length, lastLine - from + 1);
  const nextOffset = from + (preview.truncated ? Math.max(1, preview.outputLines) : requestedLines);
  if (preview.firstLineExceedsLimit) {
    content = `[Line ${from} exceeds the preview byte limit. Use a programmatic read for the full line.]`;
  }
  if (nextOffset <= lastLine) {
    content += `\n\n[To ${preview.firstLineExceedsLimit ? "skip that line and continue" : "continue"} within this section, repeat read with the same heading and offset=${nextOffset}.]`;
  }
  return {
    content: [{ type: "text" as const, text: content }],
    details: preview.truncated ? { truncation: preview } : undefined,
    structuredContent: selected,
  };
}
