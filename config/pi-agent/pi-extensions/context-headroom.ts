import { type ExtensionAPI, type ExtensionContext, SettingsManager } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

export default function contextHeadroom(pi: ExtensionAPI): void {
  function estimate(ctx: ExtensionContext) {
    if (!ctx.model) return { kind: "unavailable" } as const;
    const settings = SettingsManager.inMemory(pi.getSettings()).getCompactionSettings(ctx.model);
    if (!settings.enabled) return { kind: "disabled" } as const;
    const usage = ctx.getContextUsage();
    if (usage?.tokens == null || usage.contextWindow <= 0) return { kind: "unavailable" } as const;

    const headroom = usage.contextWindow - settings.reserveTokens - usage.tokens;
    const amount = headroom < 1_000 ? String(headroom) : `${Math.round(headroom / 1_000)}k`;
    return {
      kind: "estimate",
      text: headroom <= 0
        ? "At or above the estimated auto-compaction threshold."
        : `≈${amount} ${headroom === 1 ? "token" : "tokens"} until auto-compaction.`,
    } as const;
  }

  pi.on("before_agent_start", (event, ctx) => {
    const result = estimate(ctx);
    // Pi saves section updates in order, so replay keeps the instructions that preceded reasoning.
    if (result.kind === "estimate") {
      event.systemPromptOptions.sections.context_headroom = `At turn start: ${result.text} Call context_headroom for a fresh estimate after large tool results.`;
    } else {
      delete event.systemPromptOptions.sections.context_headroom;
    }
  });

  pi.registerTool({
    name: "context_headroom",
    label: "Context headroom",
    description: "Estimate tokens remaining before auto-compaction. Use before a large read if the turn-start estimate may be stale.",
    parameters: Type.Object({}),
    async execute(_id, _params, signal, _onUpdate, ctx) {
      signal?.throwIfAborted();
      const result = estimate(ctx);
      const text = result.kind === "estimate" ? result.text
        : result.kind === "disabled" ? "Auto-compaction is disabled for this model."
        : "No current context usage estimate is available.";
      return { content: [{ type: "text", text }], details: undefined };
    },
  });
}
