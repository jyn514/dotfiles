#!/usr/bin/env node
import { parseArgs } from "node:util";
import type { FeedSelection } from "./search.ts";

export type Options =
  | { command: "help"; topic?: "posts" | "likes" | "login" }
  | { command: "login" }
  | ({ command: "read"; output: "text" | "json" | "gallery" } & FeedSelection);

const COMMAND_HELP = {
  posts: "Read public posts and replies, excluding reposts. Defaults to jyn.dev. No sign-in.\nSearch matches the author's own text and link metadata, not quotes.",
  likes: "Read posts liked by jyn.dev. Run bsky-read login to authorize access.\nSearch also matches quoted text and quoted link metadata.",
};

const READ_OPTIONS = `  --author HANDLE|DID   Select posts written by this author (optional @ prefix).
  --limit N             Stop after N matches; no limit by default.
  --media-only          Keep posts with attached images, video, or image galleries.
  --json                Write one JSON object per post.
  --gallery             Open matching media in a browser; cannot combine with --json.
  -h, --help            Show help.

All terms must occur, ignoring case. Quote a term to match a phrase.`;

function help(topic?: "posts" | "likes" | "login"): string {
  if (topic === "login") {
    return "Usage: bsky-read login\n\nAuthorize read-only access to the posts liked by jyn.dev in your browser.";
  }
  if (topic) {
    const sinceOption = topic === "posts"
      ? "  --since YYYY-MM-DD    Stop at posts older than midnight UTC on this date (feed time).\n"
      : "";
    return `Usage: bsky-read ${topic} [OPTIONS] [TERM ...]\n\n${COMMAND_HELP[topic]}\n\nOptions:\n${sinceOption}${READ_OPTIONS}`;
  }
  return `Usage: bsky-read {posts|likes} [OPTIONS] [TERM ...]
       bsky-read login

Read Bluesky posts, search likes, or view matching media in a browser.
Run without arguments for help.

Commands:
  posts   Read public posts and replies. No sign-in.
  likes   Read posts liked by jyn.dev.
  login   Authorize read-only access to likes.

Examples:
  bsky-read posts --limit 20
  bsky-read posts --since 2026-12-01 --json
  bsky-read likes "higher education" AI
  bsky-read likes --author @theotherhappyplace.bsky.social --gallery

Run bsky-read posts --help or bsky-read likes --help for filters and output options.`;
}

export function parseOptions(args: string[]): Options {
  const [command, ...rest] = args;
  if (command === undefined || ((command === "--help" || command === "-h") && rest.length === 0)) {
    return { command: "help" };
  }
  if (command === "login") {
    if (rest.length === 0) return { command };
    if (rest.length === 1 && (rest[0] === "--help" || rest[0] === "-h")) {
      return { command: "help", topic: command };
    }
    throw new Error("login takes no arguments.");
  }
  if (command !== "posts" && command !== "likes") {
    throw new Error(`Unknown command: ${command}`);
  }
  const { values, positionals } = parseArgs({
    args: rest,
    allowPositionals: true,
    options: {
      help: { type: "boolean", short: "h" },
      author: { type: "string" },
      limit: { type: "string" },
      since: { type: "string" },
      "media-only": { type: "boolean" },
      json: { type: "boolean" },
      gallery: { type: "boolean" },
    },
  });
  if (values.help) return { command: "help", topic: command };
  if (values.gallery && values.json) throw new Error("--gallery cannot be combined with --json.");
  if (positionals.some(term => term.trim() === "")) throw new Error("Search terms must not be empty.");
  const author = values.author?.replace(/^@/, "");
  if (author !== undefined && (author === "" || /\s/.test(author))) {
    throw new Error("--author requires an author handle or DID.");
  }
  let limit: number | undefined;
  if (values.limit !== undefined) {
    limit = Number(values.limit);
    if (!/^[0-9]+$/.test(values.limit) || !Number.isSafeInteger(limit) || limit < 1) {
      throw new Error("--limit requires a positive integer.");
    }
  }
  let sinceMs: number | undefined;
  if (values.since !== undefined) {
    if (command !== "posts") throw new Error("--since is only supported by bsky-read posts.");
    const date = new Date(`${values.since}T00:00:00.000Z`);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(values.since) || !Number.isFinite(date.getTime()) ||
        date.toISOString().slice(0, 10) !== values.since) {
      throw new Error("--since requires a valid date in YYYY-MM-DD format (UTC).");
    }
    sinceMs = date.getTime();
  }
  return {
    command: "read",
    source: command,
    terms: positionals,
    output: values.gallery ? "gallery" : values.json ? "json" : "text",
    mediaOnly: Boolean(values.gallery || values["media-only"]),
    author,
    limit,
    ...(sinceMs !== undefined ? { sinceMs } : {}),
  };
}

if (import.meta.main) {
  let options: Options | undefined;
  try {
    options = parseOptions(process.argv.slice(2));
    if (options.command === "help") {
      console.log(help(options.topic));
    } else {
      const { main } = await import("./main.ts");
      await main(options);
    }
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    if (!options) console.error("See bsky-read --help for usage.");
    process.exitCode = 1;
  }
}
