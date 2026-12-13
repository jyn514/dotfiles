import { type ExtensionAPI, type ExtensionContext, getMarkdownTheme } from "@earendil-works/pi-coding-agent";
import { Box, Markdown, MouseRegion, TruncatedText } from "@earendil-works/pi-tui";
import {
  addWebSearchToPayload,
  appendWebSearchSources,
  formatWebSearchActivity,
  createMetadataCollector,
  linkWebSearchCitations,
  SUPPORTED_SEARCH_APIS,
} from "./pi-web-search-core";

const DISPLAY_ENTRY = "web-search-display";

interface WebSearchDisplay {
  messageId: string;
  links: [original: string, linked: string][];
  footer: string;
}

const SEARCH_INSTRUCTIONS = `Web search is available through the active model provider.
Use provider-native web search directly, outside codemode.
Native search is not listed in ALL_TOOLS or searchTools(); an empty discovery result does not mean search is unavailable.
Use it for current facts, recent events, or information requiring external sources.
Search results and snippets may lag behind origin sites. For claims about what is latest or current, verify against a live first-party page, feed, or source repository instead of relying only on result ordering or snippets.
Honor any domain, date-range, result-count, or primary-source constraints in the user's request.
Web search records describe provider-reported operations, not page contents or proof of correct interpretation. An absent activity record does not prove that no retrieval happened.`;

export default function webSearch(pi: ExtensionAPI) {
  let collector = createMetadataCollector();
  const savedLinks = new Map<string, Map<string, string>>();
  const liveLinks = new Map<string, string | null>();
  let display: Omit<WebSearchDisplay, "messageId"> | undefined;

  function restore(ctx: ExtensionContext) {
    savedLinks.clear();
    liveLinks.clear();
    for (const entry of ctx.sessionManager.getBranch()) {
      if (entry.type !== "custom" || entry.customType !== DISPLAY_ENTRY) continue;
      const data = entry.data as WebSearchDisplay;
      savedLinks.set(data.messageId, new Map(data.links));
    }
  }

  pi.registerMarkdownTransformer((markdown, { messageId, isStreaming }) => {
    if (isStreaming) return markdown;
    return (messageId ? savedLinks.get(messageId)?.get(markdown) : liveLinks.get(markdown)) ?? markdown;
  }, { messageTypes: ["assistant"] });

  pi.registerEntryRenderer<WebSearchDisplay>(DISPLAY_ENTRY, (entry, { expanded, keyText }, theme) => {
    if (!entry.data?.footer) return;
    const details = entry.data.footer.replace(/^Web activity:\n/, "");
    const panel = new Box(1, 0);
    let open = expanded;

    function update() {
      panel.clear();
      const title = theme.fg("accent", `${open ? "▾" : "▸"} Web activity`);
      const expandKey = open ? "" : keyText("app.tools.expand");
      const heading = expandKey ? `${title}${theme.fg("dim", ` · ${expandKey} to expand`)}` : title;
      panel.addChild(new MouseRegion(new TruncatedText(heading), (event) => {
        if (event.type !== "click" || event.button !== "left") return;
        open = !open;
        update();
        return { handled: true };
      }));
      if (open) {
        panel.addChild(new Markdown(details, 0, 0, getMarkdownTheme(), {
          color: (text) => theme.fg("dim", text),
        }));
      }
    }

    update();
    return panel;
  });

  function clearWidget(ctx: ExtensionContext) {
    if (ctx.mode === "tui") ctx.ui.setWidget("web-activity", undefined);
  }

  function updateWidget(ctx: ExtensionContext) {
    if (ctx.mode !== "tui") return;
    const { activities } = collector.metadata;
    const activity = formatWebSearchActivity(activities);
    if (!activity) return;
    const lines = activity.split("\n").map((line, index) => {
      const status = activities[index - 1]?.status;
      const color = status === "completed" ? "success"
        : status === "failed" || status === "incomplete" ? "error" : "muted";
      return ctx.ui.theme.fg(color, line);
    });
    ctx.ui.setWidget("web-activity", lines, { placement: "aboveEditor" });
  }

  pi.on("agent_end", (_event, ctx) => clearWidget(ctx));
  pi.on("session_start", (_event, ctx) => {
    clearWidget(ctx);
    restore(ctx);
  });
  pi.on("session_tree", (_event, ctx) => restore(ctx));
  pi.on("session_shutdown", (_event, ctx) => clearWidget(ctx));

  pi.on("before_provider_request", (event, ctx) => {
    return addWebSearchToPayload(event.payload, ctx.model?.api);
  });

  pi.on("before_agent_start", (event, ctx) => {
    if (!ctx.model || !SUPPORTED_SEARCH_APIS.has(ctx.model.api)) {
      delete event.systemPromptOptions.sections.web_search;
      return;
    }
    event.systemPromptOptions.sections.web_search = SEARCH_INSTRUCTIONS;
  });

  pi.on("turn_start", (_event, ctx) => {
    collector = createMetadataCollector();
    display = undefined;
    clearWidget(ctx);
  });

  // The installed SDK calls this provider_event; stock v0.99 calls it
  // provider_stream_event. Register both notification shapes for the upgrade.
  type ProviderNotification = { data: unknown } | { event: { payload: unknown } };
  const onProviderEvent = pi.on.bind(pi) as (
    name: "provider_event" | "provider_stream_event",
    handler: (event: ProviderNotification, ctx: ExtensionContext) => void,
  ) => unknown;
  const observe = (event: ProviderNotification, ctx: ExtensionContext) => {
    collector.observe("data" in event ? event.data : event.event.payload);
    updateWidget(ctx);
  };
  onProviderEvent("provider_event", observe);
  onProviderEvent("provider_stream_event", observe);

  pi.on("message_end", (event, ctx) => {
    if (event.message.role !== "assistant") return;
    clearWidget(ctx);
    const { sources, annotatedTexts, activities } = collector.metadata;
    const content = event.message.content;
    const linked = linkWebSearchCitations(content, annotatedTexts);
    const links: WebSearchDisplay["links"] = [];
    for (const [index, original] of content.entries()) {
      const replacement = linked[index];
      if (original.type !== "text" || replacement.type !== "text" || !original.text.includes("\uE200cite\uE202")) continue;
      const raw = original.text.trim();
      const rendered = replacement.text.trim();
      // Live components have no entry ID. If the same text means different
      // things in two live replies, leave it alone and show the source list.
      const previous = liveLinks.get(raw);
      liveLinks.set(raw, previous === undefined || previous === rendered ? rendered : null);
      if (raw !== rendered) links.push([raw, rendered]);
    }
    // Include a source again when its live inline link is ambiguous.
    const visible = linked.map((block, index) => {
      const original = content[index];
      return original.type === "text" && liveLinks.get(original.text.trim()) === null ? original : block;
    });
    const withSources = appendWebSearchSources(visible, sources);
    const sourceBlock = withSources.length > visible.length ? withSources.at(-1) : undefined;
    const sourceList = sourceBlock?.type === "text" ? sourceBlock.text : undefined;
    const footer = [formatWebSearchActivity(activities), sourceList].filter(Boolean).join("\n\n");
    if (links.length || footer) display = { links, footer };
  });

  pi.on("turn_end", (event) => {
    if (!display) return;
    const data = { ...display, messageId: event.messageEntryId };
    display = undefined;
    savedLinks.set(data.messageId, new Map(data.links));
    return { entries: [...event.entries, { type: "custom", customType: DISPLAY_ENTRY, data }] };
  });
}
