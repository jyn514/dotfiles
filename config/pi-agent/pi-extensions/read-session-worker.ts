import type { ToolExecutionContext } from "../../../libexec/pi-tool-execution.ts";
import { readSessionToolResult, type ReadSessionOptions } from "../../../tools/pi-session-search/session-store.ts";
import { sessionTitleMetadata } from "./session-title-reader.ts";

// The guest imports this file directly, without Pi's extension-loader package aliases.
export async function readSessionWorker(params: ReadSessionOptions, ctx: ToolExecutionContext) {
  const result = await readSessionToolResult(params, ctx.signal);
  if ("isError" in result) {
    result.content[0].text = result.content[0].text.replace("read_session failed:", "read_session failed in guest:");
    return result;
  }
  if (result.details.sessionFile && !Array.isArray(result.details.versions)) {
    const sdk = await import(ctx.piModule);
    Object.assign(result.details, await sessionTitleMetadata(result.details.sessionFile, sdk.SessionManager));
  }
  return result;
}
