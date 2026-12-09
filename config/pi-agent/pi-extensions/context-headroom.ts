import { type ExtensionAPI, SettingsManager } from "@earendil-works/pi-coding-agent";

export default function contextHeadroom(pi: ExtensionAPI): void {
  pi.on("context_with_system", (event, ctx) => {
    const usage = ctx.getContextUsage();
    if (!ctx.model || usage?.tokens == null || usage.contextWindow <= 0) return;

    const settings = SettingsManager.inMemory(pi.getSettings()).getCompactionSettings(ctx.model);
    if (!settings.enabled) return;

    const headroom = usage.contextWindow - settings.reserveTokens - usage.tokens;
    const amount = headroom < 1_000 ? String(headroom) : `${Math.round(headroom / 1_000)}k`;
    const content = headroom <= 0
      ? "At or above the estimated auto-compaction threshold."
      : `≈${amount} ${headroom === 1 ? "token" : "tokens"} until auto-compaction.`;

    // Keep changing status out of the stored transcript and after the stable prompt.
    return { messages: [...event.messages, { role: "system", content, timestamp: Date.now() }] };
  });
}
