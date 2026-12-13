// Run with Node, not Bun: module mocks must not replace the installed Pi SDK.
import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { stripVTControlCharacters } from "node:util";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

const packageDir = process.env.PI_PACKAGE_DIR || "/opt/agent-pi/src/packages/coding-agent";
const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
assert.equal(manifest.name, "@earendil-works/pi-coding-agent");
const sdkEntry = resolve(packageDir, manifest.exports["."].import);
const { createAgentSession, createCodemodeExtension, DefaultResourceLoader, initTheme, ModelRuntime, SessionManager, SettingsManager } =
  await import(pathToFileURL(sdkEntry).href);
const installedRequire = createRequire(sdkEntry);
let aiPackageDir;
for (const modulesDir of installedRequire.resolve.paths("@earendil-works/pi-ai")) {
  const candidate = join(modulesDir, "@earendil-works/pi-ai");
  try {
    await readFile(join(candidate, "package.json"));
    aiPackageDir = candidate;
    break;
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
}
assert.ok(aiPackageDir, "pi-ai must resolve from the installed SDK");
const aiManifest = JSON.parse(await readFile(join(aiPackageDir, "package.json"), "utf8"));
assert.equal(aiManifest.name, "@earendil-works/pi-ai");
const { InMemoryCredentialStore, getSystemMessageText } =
  await import(pathToFileURL(resolve(aiPackageDir, aiManifest.exports["."].import)).href);
const extensionPath = resolve(dirname(fileURLToPath(import.meta.url)),
  "../../config/pi-agent/pi-extensions/pi-web-search.ts");
const baseUrl = "http://pi-native-web-search.invalid/v1";
const marker = "\uE200cite\uE202turn1search0\uE201";
const source = { type: "url_citation", url: "https://example.invalid/native-(source)", title: "Offline [source]",
  start_index: 18, end_index: 18 + marker.length };
const { Markdown, visibleWidth } = await import(pathToFileURL(installedRequire.resolve("@earendil-works/pi-tui")).href);
const markdownTheme = Object.fromEntries([
  "heading", "link", "linkUrl", "code", "codeBlock", "codeBlockBorder", "quote", "quoteBorder",
  "hr", "listBullet", "bold", "italic", "strikethrough", "underline",
].map((name) => [name, (text) => text]));

function responseEvents(answer, withSource, activity, call) {
  const messageIndex = activity ? 2 : 0;
  const reasoning = { type: "reasoning", id: "rs_fixture", summary: [] };
  const item = { type: "message", id: `msg_${activity?.id ?? "followup"}`, role: "assistant", status: "completed",
    content: [{ type: "output_text", text: answer, annotations: withSource ? [source] : [] }] };
  return [
    { type: "response.created", response: { id: "resp_fixture", status: "in_progress" } },
    ...(activity ? [
      { type: "response.output_item.added", output_index: 0, item: reasoning },
      { type: "response.output_item.done", output_index: 0, item: reasoning },
      { type: "response.output_item.added", output_index: 1,
        item: { type: "web_search_call", id: activity.id, status: "in_progress" } },
      { type: "response.web_search_call.in_progress", item_id: activity.id, output_index: 1, sequence_number: 4 },
      { type: "response.web_search_call.searching", item_id: activity.id, output_index: 1, sequence_number: 5 },
      { type: "response.output_item.done", output_index: 1, item: activity },
      ...(activity.status === "completed" ? [
        { type: "response.web_search_call.completed", item_id: activity.id, output_index: 1, sequence_number: 7 },
      ] : []),
    ] : []),
    { type: "response.output_item.added", output_index: messageIndex, item: { ...item, content: [] } },
    { type: "response.content_part.added", output_index: messageIndex, content_index: 0,
      part: { type: "output_text", text: "", annotations: [] } },
    { type: "response.output_text.delta", output_index: messageIndex, content_index: 0, delta: answer },
    ...(withSource ? [{ type: "response.output_text.annotation.added", output_index: messageIndex, content_index: 0,
      annotation_index: 0, annotation: source }] : []),
    { type: "response.output_text.done", output_index: messageIndex, content_index: 0, text: answer },
    { type: "response.output_item.done", output_index: messageIndex, item },
    ...(call ? [
      { type: "response.output_item.added", output_index: messageIndex + 1, item: call },
      { type: "response.output_item.done", output_index: messageIndex + 1, item: call },
    ] : []),
    { type: "response.completed", response: { id: "resp_fixture", status: "completed",
      output: [...(activity ? [reasoning, activity] : []), item, ...(call ? [call] : [])],
      usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 } } },
  ];
}

function sse(events) {
  return new Response(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("") + "data: [DONE]\n\n",
    { status: 200, headers: { "content-type": "text/event-stream" } });
}

// Built-in Responses serializes and parses the real request/stream. Only its
// HTTP boundary is replaced; no extension handler is invoked by this test.
test("native search citations and activity survive storage, reload, and request replay without visible reasoning", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-native-web-search-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  await Promise.all([mkdir(cwd), mkdir(agentDir)]);
  const requests = [];
  const streamEvents = [];
  const notificationKinds = new Set();
  const endedMessages = [];
  const guidance = [];
  let responsesCount = 0;
  let localCalls = 0;
  const localCall = { type: "function_call", id: "fc_lookup", call_id: "call_lookup", name: "lookup",
    arguments: "{}", status: "completed" };
  // Fail closed: even accidental model discovery or retries cannot contact a
  // real endpoint. No inherited credential store is opened; this literal is a
  // dummy value required by the built-in OpenAI client, never a paid API key.
  t.mock.method(globalThis, "fetch", async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    assert.ok(url === `${baseUrl}/responses` || url === `${baseUrl}/chat/completions`,
      `unexpected network request: ${url}`);
    const body = JSON.parse(init?.body ?? await input.clone().text());
    requests.push({ url, body });
    if (url.endsWith("/responses")) {
      responsesCount++;
      if (responsesCount === 2) return sse(responseEvents("Local lookup finished.", false));
      const activity = { type: "web_search_call", id: `ws_${responsesCount}`,
        action: { type: "open_page", url: source.url }, status: responsesCount === 1 ? "completed" : "failed" };
      const call = responsesCount === 1 ? localCall : undefined;
      return sse(responseEvents(`Offline answer ${responsesCount}. ${marker}`, responsesCount === 1, activity, call));
    }
    return sse([
      { id: "chat_fixture", object: "chat.completion.chunk", choices: [{ index: 0,
        delta: { role: "assistant", content: "Unsupported offline answer." }, finish_reason: null }] },
      { id: "chat_fixture", object: "chat.completion.chunk", choices: [{ index: 0,
        delta: {}, finish_reason: "stop" }] },
    ]);
  });
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await ModelRuntime.create({
    credentials: new InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(agentDir, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
  });
  for (const provider of ["offline-search-responses", "offline-search-unsupported"]) {
    await modelRuntime.setRuntimeApiKey(provider, "offline-not-a-credential");
  }
  const loader = new DefaultResourceLoader({
    cwd, agentDir, settingsManager,
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: [extensionPath], systemPrompt: "Offline native web-search regression.",
    extensionFactories: [(pi) => {
      pi.registerTool({
        name: "lookup", label: "Lookup", description: "Look up a local fixture.",
        parameters: { type: "object", properties: {} },
        async execute() {
          localCalls++;
          return { content: [{ type: "text", text: "local lookup result" }], details: {} };
        },
      });
      for (const [name, api] of [["offline-search-responses", "openai-responses"],
        ["offline-search-unsupported", "openai-completions"]]) {
        pi.registerProvider(name, { baseUrl, api, apiKey: "offline-not-a-credential",
          models: [{ id: "fixture", name: "Offline fixture", reasoning: false, input: ["text"],
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 8192, maxTokens: 256 }] });
      }
      // SDK 0.99 emits data; installed 0.85.1 emits event.payload. Observe
      // either native notification without manufacturing callback delivery.
      pi.on("provider_stream_event", (event) => {
        notificationKinds.add("provider_stream_event");
        streamEvents.push(structuredClone(event.data));
      });
      pi.on("provider_event", (event) => {
        notificationKinds.add("provider_event");
        streamEvents.push(structuredClone(event.event.payload));
      });
      pi.on("message_end", (event) => {
        if (event.message.role === "assistant") endedMessages.push(structuredClone(event.message));
      });
      pi.on("before_agent_start", (event) => guidance.push(event.systemPromptOptions.sections.web_search));
    }],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const sessionOptions = {
    cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
    model: { id: "fixture", name: "Offline fixture", provider: "offline-search-responses", api: "openai-responses",
      baseUrl, reasoning: false, input: ["text"], cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: 8192, maxTokens: 256 }, noTools: "builtin",
  };
  const first = await createAgentSession({ ...sessionOptions, sessionManager: SessionManager.create(cwd, join(root, "sessions")) });
  let session = first.session;
  const { extensionsResult } = first;
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  assert.equal(extensionsResult.extensions[0].path, extensionPath, "load the actual owned TypeScript source");
  const widgets = [];
  const extensionErrors = [];
  await session.bindExtensions({ mode: "tui", uiContext: {
    theme: { fg: (color, text) => `<${color}>${text}</${color}>` },
    setWidget(key, lines) {
      if (key !== "web-activity") return;
      widgets.push({ lines, textStarted: streamEvents.some((event) => event.type === "response.output_text.delta"),
        assistantEnded: endedMessages.length > 0 });
    },
  }, onError: (error) => extensionErrors.push(error) });
  session.setActiveToolsByName(["lookup"]);
  await session.prompt("Find an offline source.");
  assert.equal(localCalls, 1, "the native search does not dispatch a local tool");
  assert.deepEqual(extensionErrors, []);
  for (const status of ["in_progress", "searching"]) {
    assert.ok(widgets.some(({ lines, textStarted, assistantEnded }) => !textStarted && !assistantEnded &&
      lines?.includes(`<muted>- Web operation: details not reported — ${status}</muted>`)),
    `${status} appears in the live widget before any answer text, without a reported action`);
  }
  assert.ok(widgets.some(({ lines, textStarted }) => !textStarted &&
    lines?.includes(`<success>- Open page: ${source.url} — completed</success>`)),
  "the same call acquires its URL and completed color without losing details to a status-only event");
  assert.equal(widgets.at(-1).lines, undefined, "the final transcript record replaces the live widget");
  const completedFooter = `Web activity:\n- Open page: ${source.url} — completed`;
  const sessionFile = session.sessionFile;
  assert.ok(sessionFile, "session must be persisted in owned temporary storage");
  const stored = (await readFile(sessionFile, "utf8")).trim().split("\n").map((line) => JSON.parse(line));
  const savedAssistant = stored.find((entry) => entry.type === "message" && entry.message.role === "assistant").message;
  assert.ok(savedAssistant.content.some((block) => block.type === "thinking" && block.thinking === ""),
    "empty visible reasoning must not erase the activity record");
  const savedEntry = stored.find((entry) => entry.type === "message" && entry.message.role === "assistant");
  const savedActivity = stored.find((entry) => entry.type === "custom" && entry.customType === "web-search-display");
  assert.equal(savedActivity.data.messageId, savedEntry.id);
  assert.equal(savedActivity.data.footer, completedFooter);
  assert.ok(stored.every((entry) => entry.type !== "custom_message" || entry.customType !== "web-activity"));
  const raw = `Offline answer 1. ${marker}`;
  assert.equal(savedAssistant.content.find((block) => block.type === "text").text, raw);
  const liveTransform = extensionsResult.extensions[0].markdownTransformer.transformer;
  assert.equal(liveTransform(raw, { messageType: "assistant", isStreaming: true }), raw);
  const liveMarkdown = liveTransform(raw, { messageType: "assistant", isStreaming: false });
  assert.notEqual(liveMarkdown, raw);
  assert.ok(!savedAssistant.content.some((block) => block.type === "text" && block.text.includes("Web activity:")),
    "activity must not appear in the visible assistant answer");
  session.dispose();
  // A replacement session needs freshly loaded extension runtimes, not APIs bound to the disposed session.
  await loader.reload();
  const reopened = await createAgentSession({ ...sessionOptions, sessionManager: SessionManager.open(sessionFile) });
  session = reopened.session;
  await session.bindExtensions({ onError: (error) => extensionErrors.push(error) });
  assert.deepEqual(session.messages.find((message) => message.role === "assistant"), savedAssistant,
    "reload restores the authoritative saved assistant message");
  assert.ok(!session.messages.some((message) => message.role === "custom" && message.customType === "web-activity"));
  const reopenedExtension = reopened.extensionsResult.extensions[0];
  const transform = reopenedExtension.markdownTransformer.transformer;
  const reopenedMarkdown = transform(raw, { messageType: "assistant", messageId: savedEntry.id, isStreaming: false });
  assert.equal(reopenedMarkdown, liveMarkdown);
  initTheme("dark", false);
  const renderEntry = reopenedExtension.entryRenderers.get("web-search-display");
  const dim = "\x1b[2m";
  const accent = "\x1b[36m";
  const testTheme = { fg: (color, text) => `${color === "dim" ? dim : accent}${text}\x1b[0m` };
  const panel = (expanded) => renderEntry(savedActivity, {
    expanded, outputPadY: 0, keyText: (key) => {
      assert.equal(key, "app.tools.expand");
      return "alt+o";
    },
  }, testTheme);
  const clickable = panel(false);
  const collapsed = clickable.render(80);
  assert.equal(collapsed.length, 1);
  assert.match(collapsed[0], /\x1b\[36m▸ Web activity/);
  assert.equal(stripVTControlCharacters(collapsed[0]).trim(), "▸ Web activity · alt+o to expand");
  const narrow = clickable.render(24);
  assert.equal(narrow.length, 1);
  assert.ok(visibleWidth(narrow[0]) <= 24);
  const keyboardExpanded = panel(true).render(80);
  const click = {
    type: "click", button: "left", x: 2, y: 0, screenX: 2, screenY: 0,
    width: 80, height: 1, ctrl: false, alt: false, shift: false,
  };
  assert.equal(clickable.handleMouse({ ...click, button: "right" }), undefined);
  assert.ok(clickable.handleMouse(click));
  assert.deepEqual(clickable.render(80), keyboardExpanded);
  assert.equal(clickable.handleMouse({ ...click, y: 1, height: keyboardExpanded.length }), undefined);
  assert.ok(clickable.handleMouse({ ...click, height: keyboardExpanded.length }));
  assert.deepEqual(clickable.render(80), collapsed);
  const activityLines = keyboardExpanded.join("\n");
  assert.match(activityLines, /\x1b\[2m/);
  const activityText = stripVTControlCharacters(activityLines);
  assert.ok(activityText.includes(source.url));
  assert.match(activityText, /completed/);
  assert.doesNotMatch(activityText, /to expand/);
  await session.prompt("Answer without sources this time.");
  await session.setModel(modelRuntime.getModel("offline-search-unsupported", "fixture"));
  await session.prompt("Search is unsupported here.");
  assert.equal(requests.length, 4, "all turns reach a built-in provider through mocked HTTP");
  for (const request of requests.slice(0, 3)) {
    assert.deepEqual(request.body.tools.filter((tool) => tool.type === "web_search"),
      [{ type: "web_search", search_context_size: "medium" }],
      "the outgoing serialized request contains exactly one stock native search tool");
  }
  const immediate = requests[1].body.input;
  const replay = requests[2].body.input;
  assert.deepEqual(replay.slice(0, immediate.length), immediate,
    "reopening preserves the prefix sent to Responses after the local tool result");
  const replayedText = replay.flatMap((item) => item.role === "user"
    ? item.content.filter((part) => part.type === "input_text").map((part) => part.text) : []);
  assert.deepEqual(replayedText, ["Find an offline source.", "Answer without sources this time."]);
  const activityIndex = replay.findIndex((item) => item.type === "web_search_call");
  assert.equal(replay[activityIndex - 1].type, "reasoning");
  assert.deepEqual(replay[activityIndex], { type: "web_search_call", id: "ws_1",
    action: { type: "open_page", url: source.url }, status: "completed" });
  assert.equal(replay[activityIndex + 1].id, "msg_ws_1");
  assert.equal(replay[activityIndex + 1].content[0].text, raw);
  assert.equal(replay[activityIndex + 2].call_id, localCall.call_id);
  assert.deepEqual(replay[activityIndex + 3], {
    type: "function_call_output", call_id: localCall.call_id, output: "local lookup result",
  });
  assert.ok(!requests[3].body.tools?.some((tool) => tool.type === "web_search"),
    "unsupported API must not receive native search tools");
  assert.match(guidance[0], /Web search is available through the active model provider/);
  assert.match(guidance[1], /Web search is available through the active model provider/);
  assert.match(guidance[0], /An absent activity record does not prove that no retrieval happened/);
  assert.equal(guidance[2], undefined, "unsupported API must not receive search guidance");
  const assistants = session.messages.filter((message) => message.role === "assistant");
  assert.equal(assistants.length, 4, "sources must not create a separate assistant message");
  assert.deepEqual(assistants.map((message) => message.stopReason), ["toolUse", "stop", "stop", "stop"]);
  const lastSystem = session.messages.filter((message) => message.role === "system").at(-1);
  assert.equal(getSystemMessageText(lastSystem).includes("Web search is available"), false,
    "unsupported guidance is removed from the native transcript");
  assert.ok(streamEvents.some((event) => event?.type === "response.output_text.annotation.added" &&
    event.annotation.url === source.url), "a native provider notification delivers the streamed annotation data");
  assert.equal(notificationKinds.size, 1, "each SDK emits only one native notification shape");
  t.diagnostic(`Pi ${manifest.version}: ${[...notificationKinds].join(", ")}`);
  const text = (message) => message.content.filter((block) => block.type === "text").map((block) => block.text).join("\n");
  assert.match(text(assistants[0]), /^Offline answer 1\./);
  assert.equal(text(assistants[0]), raw);
  const labels = [];
  const rendered = new Markdown(reopenedMarkdown, 0, 0, {
    ...markdownTheme, link: (label) => { labels.push(label); return label; },
  }).render(120).join("\n");
  assert.deepEqual(labels, [source.title], "render only the citation, without an activity footer");
  assert.ok(rendered.includes(source.url), "the real Markdown renderer recognizes the citation URL");
  assert.ok(!rendered.includes(marker), "provider citation markup must not reach the rendered answer");
  assert.equal(text(assistants[2]), `Offline answer 3. ${marker}`,
    "missing annotations do not reuse an earlier inline citation or insert activity into the assistant answer");
  const history = SessionManager.open(sessionFile).getBranch();
  const activities = history.filter((entry) => entry.type === "custom" && entry.customType === "web-search-display");
  assert.deepEqual(activities.map((entry) => entry.data.footer), [
    completedFooter,
    `Web activity:\n- Open page: ${source.url} — failed`,
  ], "display each operation once, including failures without citations");
  assert.deepEqual(endedMessages, assistants, "display handling leaves assistant messages unchanged");
  assert.deepEqual(extensionErrors, []);
  assert.equal(text(assistants[1]).includes("— completed"), false, "collector resets between turns");
  assert.equal(text(assistants[3]).includes(source.url), false, "unsupported turn inherits no stale citations");
});


test("native search guidance explains empty codemode discovery and follows model switches without an info tool", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-native-web-guidance-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  await Promise.all([mkdir(cwd), mkdir(agentDir)]);
  const requests = [];
  const script = `text({
    catalog: ALL_TOOLS.filter(tool => tool.name === "native_web_search_info"),
    search: await searchTools("web"),
    declaration: await describeTool("native_web_search_info")
  });`;
  t.mock.method(globalThis, "fetch", async (input, init) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    assert.ok(url === baseUrl + "/responses" || url === baseUrl + "/chat/completions",
      "no discovery or extra search endpoint is contacted");
    const body = JSON.parse(init?.body ?? await input.clone().text());
    requests.push(body);
    const calling = requests.length % 2 === 1;
    if (url.endsWith("/chat/completions")) return sse([
      { id: "chat_info", object: "chat.completion.chunk", choices: [{ index: 0, delta: calling
        ? { role: "assistant", tool_calls: [{ index: 0, id: "call_info", type: "function",
          function: { name: "codemode", arguments: JSON.stringify({ code: script }) } }] }
        : { role: "assistant", content: "Information inspected." }, finish_reason: null }] },
      { id: "chat_info", object: "chat.completion.chunk", choices: [{ index: 0, delta: {},
        finish_reason: calling ? "tool_calls" : "stop" }] },
    ]);
    if (!calling) return sse(responseEvents("Information inspected.", false));
    const item = { type: "function_call", id: "fc_info", call_id: "call_info", name: "codemode",
      arguments: JSON.stringify({ code: script }), status: "completed" };
    return sse([
      { type: "response.created", response: { id: "resp_info", status: "in_progress" } },
      { type: "response.output_item.added", output_index: 0, item },
      { type: "response.output_item.done", output_index: 0, item },
      { type: "response.completed", response: { id: "resp_info", status: "completed", output: [item],
        usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2 } } },
    ]);
  });
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await ModelRuntime.create({
    credentials: new InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(agentDir, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
  });
  const supported = { id: "fixture", name: "Offline info fixture", provider: "offline-info", api: "openai-responses",
    baseUrl, reasoning: false, input: ["text"], cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 8192, maxTokens: 256 };
  const unsupported = { ...supported, provider: "offline-info-unsupported", api: "openai-completions" };
  for (const model of [supported, unsupported]) {
    await modelRuntime.setRuntimeApiKey(model.provider, "offline-not-a-credential");
  }
  const loader = new DefaultResourceLoader({
    cwd, agentDir, settingsManager, noExtensions: true, noSkills: true, noPromptTemplates: true,
    noThemes: true, noContextFiles: true, additionalExtensionPaths: [extensionPath],
    systemPrompt: "Offline native search guidance regression.",
    extensionFactories: [
      (pi) => createCodemodeExtension()(pi),
      (pi) => {
        for (const model of [supported, unsupported]) pi.registerProvider(model.provider, { api: model.api, baseUrl,
          apiKey: "offline-not-a-credential", models: [model] });
      },
    ],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const { session, extensionsResult } = await createAgentSession({
    cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime, model: supported,
    sessionManager: SessionManager.inMemory(cwd),
  });
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  session.setActiveToolsByName(["codemode"]);
  assert.ok(!session.getAllTools().some(tool => tool.name === "native_web_search_info"));
  assert.ok(!session.getCallableToolNames().includes("native_web_search_info"),
    "native search guidance does not need a capability-info tool");

  for (const [model, configured] of [[supported, true], [unsupported, false], [supported, true]]) {
    await session.setModel(model);
    const before = requests.length;
    await session.prompt("Inspect the local tool catalog through codemode.");
    assert.equal(requests.length - before, 2,
      "only the ordinary catalog-inspection tool call and follow-up requests occur");
    const result = session.messages.filter(message => message.role === "toolResult" && message.toolName === "codemode").at(-1);
    assert.ok(result && !result.isError, "the actual codemode tool executes successfully");
    const record = JSON.parse(result.content.filter(block => block.type === "text").at(-1).text);
    assert.deepEqual(record.catalog, []);
    assert.deepEqual(record.search, []);
    assert.equal(record.declaration, undefined);
    const serialized = requests[before];
    const systemItems = (serialized.input ?? serialized.messages).filter(item =>
      item.role === "system" || item.role === "developer");
    const systemText = systemItems.map(item => typeof item.content === "string"
      ? item.content : JSON.stringify(item.content)).join("\n");
    for (const instruction of [
      "Use provider-native web search directly, outside codemode.",
      "Native search is not listed in ALL_TOOLS or searchTools()",
      "an empty discovery result does not mean search is unavailable",
    ]) {
      assert.equal(systemText.includes(instruction), configured,
        "the actual provider request carries guidance only for a supported API");
    }
    assert.equal(serialized.tools.some(tool => tool.type === "web_search"), configured,
      "native search injection still follows the active API");
    assert.ok(!serialized.tools.some(tool => tool.name === "native_web_search_info"),
      "no capability-info function is declared alongside native search");
  }
});
