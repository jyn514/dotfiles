import type { loadSkills, ResourceDiagnostic, truncateHead } from "@earendil-works/pi-coding-agent";
import type { ToolExecutionContext } from "../../../libexec/pi-tool-execution.ts";

/** Format the same validation result in host Pi and the sandbox worker. */
export function validateSkillResult(params: { path: string }, cwd: string, agentDir: string, sdk: { loadSkills: typeof loadSkills; truncateHead: typeof truncateHead }) {
  const { skills, diagnostics } = sdk.loadSkills({
    cwd, agentDir, skillPaths: [params.path.replace(/^@/, "")], includeDefaults: false,
  });
  const details: { loaded: boolean; name?: string; diagnostics: ResourceDiagnostic[] } = {
    loaded: skills.length > 0, name: skills[0]?.name, diagnostics,
  };
  const output = sdk.truncateHead(JSON.stringify(details, null, 2));
  return {
    content: [{ type: "text" as const, text: output.content + (output.truncated
      ? "\n[Output truncated; full diagnostics are in result details.]" : "") }],
    details,
  };
}

/** Use the sandbox's installed Pi SDK without importing host registration code. */
export async function validateSkillWorker(params: { path: string }, ctx: ToolExecutionContext) {
  const sdk = await import(ctx.piModule);
  return validateSkillResult(params, ctx.cwd, ctx.agentDir, sdk);
}
