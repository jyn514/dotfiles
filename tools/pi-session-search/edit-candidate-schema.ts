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

import { Type, type Static } from "typebox";

const EditCandidateSchema = Type.Object({
	source: Type.Object({ sessionFile: Type.String(), aroundEntryId: Type.String() }),
	timestamp: Type.String(),
	targets: Type.Array(Type.Object({
		kind: Type.Union([Type.Literal("tool_call"), Type.Literal("nested_call"), Type.Literal("checkpoint")]),
		path: Type.String(),
		toolName: Type.Optional(Type.String()),
		toolCallId: Type.Optional(Type.String()),
	})),
	incomplete: Type.Optional(Type.Boolean()),
});
export type EditCandidate = Static<typeof EditCandidateSchema>;
export const EditCandidatePageSchema = Type.Object({
	view: Type.Literal("edit_candidates"),
	sessionFile: Type.String(),
	candidates: Type.Array(EditCandidateSchema),
	nextCursor: Type.String(),
	hasMore: Type.Boolean(),
	skippedRecords: Type.Integer({ minimum: 0 }),
	incomplete: Type.Boolean(),
});
export type EditCandidatePage = Static<typeof EditCandidatePageSchema>;
