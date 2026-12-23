/*
Copyright 2026 Adobe. All rights reserved.
This file is licensed to you under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License. You may obtain a copy
of the License at http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software distributed under
the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR REPRESENTATIONS
OF ANY KIND, either express or implied. See the License for the specific language
governing permissions and limitations under the License.
*/

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { EditCandidatePageSchema } from "./edit-candidate-schema.ts";
import {
	DEFAULT_MAX_RESULTS,
	MAX_RESULTS_HARD_CAP,
	formatHitsForCommand,
	parseFindSessionsArgs,
	readSessionToolResult,
	searchSessions,
} from "./session-store.ts";

export type { EditCandidate } from "./edit-candidate-schema.ts";
export * from "./session-store.ts";

function getCurrentSessionId(ctx: ExtensionContext): string | undefined {
	try {
		const header = (ctx.sessionManager as { getHeader?: () => { id?: string } | null }).getHeader?.();
		return header?.id;
	} catch {
		return undefined;
	}
}

export default function (pi: ExtensionAPI) {
	pi.registerTool({
		name: "search_sessions",
		label: "Search prior Pi and Codex sessions",
		description:
			"Search prior Pi and Codex session transcripts without resuming them. Use for prior discussions or decisions. Searches retained Codex versions, excludes classified injected Codex context and whole Pi goal-continuation envelopes, and collapses recorded copies within each source. Read-only.",
		promptSnippet: "Find prior Pi and Codex sessions matching a query.",
		promptGuidelines: [
			"Use search_sessions with a focused query; narrow by cwd when the project is known.",
			"Treat search_sessions hits as candidates, not complete evidence: read promising hits with read_session and deduplicate hits from the same session or task.",
		],
		parameters: Type.Object({
			query: Type.String({
				description:
					"Plain substring (case-insensitive) or `/regex/flags` form. Regex flags `g` and `y` are stripped because they break the snippet/index logic; case-sensitivity in the regex form is honored (use `/Foo/i` for case-insensitive). Searches user/assistant message text.",
			}),
			cwd: Type.Optional(
				Type.String({
					description: "Filter sessions by working directory (substring match against the session's cwd, e.g. 'OneAdobe' or '/home/sesselma/workspace').",
				}),
			),
			since: Type.Optional(
				Type.String({ description: "ISO date/time; ignore sessions started before this (Pi filename timestamp; Codex metadata timestamp)." }),
			),
			until: Type.Optional(
				Type.String({ description: "ISO date/time; ignore sessions started after this (Pi filename timestamp; Codex metadata timestamp)." }),
			),
			role: Type.Optional(
				Type.Union([Type.Literal("user"), Type.Literal("assistant"), Type.Literal("any")], {
					description: "Restrict matches to user messages, assistant messages, or both. Default: any.",
				}),
			),
			includeToolCalls: Type.Optional(
				Type.Boolean({ description: "Also search assistant tool-call names/arguments; for past tool usage, query the exact tool name or distinctive argument. Default false." }),
			),
			maxResults: Type.Optional(
				Type.Integer({
					minimum: 1,
					maximum: MAX_RESULTS_HARD_CAP,
					description: `Maximum number of hits to return. Default ${DEFAULT_MAX_RESULTS}, hard cap ${MAX_RESULTS_HARD_CAP}.`,
				}),
			),
			maxResultsPerSession: Type.Optional(
				Type.Integer({
					minimum: 1,
					maximum: MAX_RESULTS_HARD_CAP,
					description: "Maximum retained hits per session file. Omit for no per-session limit; use 2–3 to compare sessions. Retains first-encountered matches, then moves to the next file. sessionsAtLimit counts files reaching this cap; truncated marks the total hit limit, and incompleteCoverage marks skipped records/files or cancellation.",
				}),
			),
			includeCurrentSession: Type.Optional(
				Type.Boolean({ description: "Include the current session in results. Default false." }),
			),
		}),
		async execute(_toolCallId, params, signal, _onUpdate, ctx) {
			const query = String(params.query ?? "").trim();
			if (!query) {
				return {
					content: [{ type: "text", text: "Error: `query` is required." }],
					details: {},
					isError: true,
				};
			}
			const excludeSessionId = params.includeCurrentSession ? undefined : getCurrentSessionId(ctx);
			try {
				const result = await searchSessions({
					query,
					cwd: params.cwd as string | undefined,
					since: params.since as string | undefined,
					until: params.until as string | undefined,
					role: params.role as "user" | "assistant" | "any" | undefined,
					includeToolCalls: params.includeToolCalls as boolean | undefined,
					maxResults: params.maxResults as number | undefined,
					maxResultsPerSession: params.maxResultsPerSession as number | undefined,
					excludeSessionId,
					signal,
				});
				const details = {
					count: result.hits.length,
					truncated: result.truncated,
					sessionsAtLimit: result.sessionsAtLimit,
					skippedRecords: result.skippedRecords,
					excludedGoalContinuations: result.excludedGoalContinuations,
					duplicateHitsSuppressed: result.duplicateHitsSuppressed,
					incompleteCoverage: result.incompleteCoverage,
				};
				const payload = {
					...details,
					scannedFiles: result.scannedFiles,
					skippedFiles: result.skippedFiles,
					hits: result.hits,
				};
				return {
					content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
					details,
				};
			} catch (e) {
				return {
					content: [{ type: "text", text: `search_sessions failed: ${(e as Error).message}` }],
					details: {},
					isError: true,
				};
			}
		},
	});

	pi.registerTool({
		name: "read_session",
		label: "Read a prior Pi or Codex session",
		description:
			"Read prior Pi or Codex session messages: start, tail, continuation, or centered context. Use view: edit_candidates for recorded Pi edit/write targets and inspectable source references, not an ownership or completion inventory. A Codex file selects that version and reconstructs its inherited history. An ambiguous Codex sessionId returns an indexed version list with previews and sessionFile paths, not full transcripts or a tool error. Read-only.",
		promptSnippet: "Read prior Pi or Codex history by file or session ID; list versions when a Codex ID is ambiguous.",
		promptGuidelines: [
			"Use read_session with the returned sessionFile unchanged and a modest maxMessages.",
		],
		outputSchema: Type.Union([Type.String(), EditCandidatePageSchema]),
		parameters: Type.Object({
			view: Type.Optional(Type.Union([Type.Literal("transcript"), Type.Literal("edit_candidates")], {
				description: "Default transcript returns text. edit_candidates returns a structured Pi-only shortlist with recorded tool_call, nested_call or checkpoint paths and source references; use source in a transcript read for inspection. incomplete marks skipped or missing evidence, not exhaustive coverage. maxMessages counts whole source records; targets are never split. Cursors cannot cross views.",
			})),
			sessionFile: Type.Optional(Type.String({
				description: "Path to any readable session .jsonl file, including exports and subagent transcripts. Relative paths resolve from the Pi root. Search and version-list paths can be passed unchanged. Provide exactly one of sessionFile or sessionId.",
			})),
			sessionId: Type.Optional(Type.String({
				description: "Exact session header ID, resolved within configured Pi, subagent, and Codex roots. Multiple Codex versions return an indexed preview list; choose a returned sessionFile to read one. Use when a parent session path comes from another machine or sandbox. Provide exactly one of sessionFile or sessionId.",
			})),
			tail: Type.Optional(Type.Boolean({
				description: "Return the last maxMessages eligible messages in file order. With maxMessages=0, select the safe EOF cursor. Default false.",
			})),
			after: Type.Optional(Type.String({
				description: "Opaque nextCursor from an earlier read in the same view. Continue the same file/version after its committed boundary; safe across appends, errors if consumed history changed or a file was replaced. Reads return cursors even when empty; version lists do not. hasMore covers only the initial snapshot. Mutually exclusive with tail=true and centered modes.",
			})),
			aroundEntryId: Type.Optional(Type.String({
				description: "Exact entry ID, including Pi custom-message IDs and candidate source tool-result/checkpoint IDs; center on the first eligible occurrence in file order. Errors if missing. Mutually exclusive with other selection modes.",
			})),
			aroundTimestamp: Type.Optional(
				Type.String({ description: "Center on the nearest message to a search hit's timestamp (ISO date/time; invalid dates rejected). Ties prefer the first message in file order. Mutually exclusive with other selection modes." }),
			),
			contextMessages: Type.Optional(
				Type.Integer({ minimum: 0, maximum: Number.MAX_SAFE_INTEGER, description: "Maximum context radius on each side of a centered target. Default 6. maxMessages shrinks symmetrically, always retaining the anchor when positive; extra context prefers preceding messages." }),
			),
			maxMessages: Type.Optional(
				Type.Integer({ minimum: 0, maximum: Number.MAX_SAFE_INTEGER, description: "Maximum returned eligible messages, or whole source records in edit_candidates. Default 30. Zero returns none and does not advance the cursor, except tail=true selects safe EOF." }),
			),
		}),
		async execute(_toolCallId, params, signal) {
			return readSessionToolResult(params, signal);
		},
	});

	pi.registerCommand("find-sessions", {
		description:
			"Search past Pi and Codex sessions. Usage: /find-sessions [--cwd=substr] [--role=user|assistant] [--since=ISO] [--until=ISO] [--max=N] <query>",
		handler: async (rawArgs, ctx) => {
			const args = (rawArgs ?? "").trim();
			if (!args) {
				ctx.ui.notify("Usage: /find-sessions [--cwd=…] [--role=…] [--since=…] [--until=…] [--max=N] <query>", "warning");
				return;
			}
			const parsed = parseFindSessionsArgs(args);
			if (parsed.error) {
				ctx.ui.notify(parsed.error, "warning");
				return;
			}
			if (!parsed.query) {
				ctx.ui.notify("Missing query.", "warning");
				return;
			}
			ctx.ui.notify(`Searching prior sessions for: ${parsed.query}`, "info");
			const result = await searchSessions({
				query: parsed.query,
				cwd: parsed.cwd,
				role: parsed.role,
				since: parsed.since,
				until: parsed.until,
				maxResults: parsed.max,
				excludeSessionId: getCurrentSessionId(ctx),
			});
			pi.sendMessage(
				{
					customType: "session-search",
					content: formatHitsForCommand(result),
					display: true,
				},
				{ triggerTurn: false },
			);
		},
	});
}
