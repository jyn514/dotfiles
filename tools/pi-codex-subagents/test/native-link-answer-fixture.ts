import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { appendFileSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { EXTENSION_DISCOVER, ExtensionChannelError, type ChildEndpoint } from "../extension-channel.ts";
import type { LinkDelivery, LinkStatus } from "../link.ts";

// Stand in for the Pi Link endpoint, leaving input admission and extension RPC native.
export default function (pi: ExtensionAPI) {
  pi.events.emit(EXTENSION_DISCOVER, { version: 1, provide(endpoint: ChildEndpoint) {
    if (endpoint.role !== "child") return;
    endpoint.register("pi-link:native-followup:v1", async (payload, ctx) => {
      const { action, message, content } = payload as unknown as { action: string; message: LinkDelivery; content: string };
      if (action === "deliver") {
        const admission = await ctx!.submitInput({ kind: "prepared", message: {
          customType: "fixture-native-link", display: false, content: `[Link] ${message.content}`,
        }, options: { triggerTurn: true } });
        if (admission.disposition === "rejected") throw new Error(admission.error);
        return { status: "submitted" };
      }
      if (action !== "answer") throw new Error("Unexpected native link action");
      appendFileSync(join(ctx!.cwd, "answer-attempts.jsonl"), JSON.stringify({ message, content }) + "\n");
      const { status, reason } = JSON.parse(readFileSync(join(ctx!.cwd, "answer-outcome.json"), "utf8")) as {
        status: LinkStatus | "timeout"; reason?: string;
      };
      if (status === "timeout") throw new ExtensionChannelError("timeout", `Private context: ${content}`);
      if (status === "skipped") return { status, reason: reason! };
      return { content: [{ type: "text", text: `Private context: ${content}` }],
        details: { operation: "reply", empty: false, outcomes: [{ kind: "routing", name: "hub", status, ...(reason ? { reason } : {}) }],
          ...(status !== "submitted" ? { error: reason! } : {}) }, ...(status !== "submitted" ? { isError: true } : {}) };
    });
  } });
}
