// Deliberately avoid Bun's *_test filename pattern. dev/test runs this with
// Node so Bun's mock.module registrations cannot replace the installed SDK.
import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir, type, release } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

const packageDir = process.env.PI_PACKAGE_DIR || "/opt/agent-pi/src/packages/coding-agent";
const manifestPath = join(packageDir, "package.json");
const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
// Use the installed build: the locked test SDK predates structured prompt options.
assert.equal(manifest.name, "@earendil-works/pi-coding-agent");
const sdkEntry = resolve(packageDir, manifest.exports["."].import);
const { createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager,
  getReadmePath, getDocsPath, getExamplesPath } =
  await import(pathToFileURL(sdkEntry).href);
const installedRequire = createRequire(sdkEntry);
// pi-ai is import-only; createRequire.resolve() uses the unsupported require
// condition. Find its manifest through the installed SDK's dependency search
// paths, then import the declared public root export (never a private module).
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
const { fauxProvider, fauxAssistantMessage, InMemoryCredentialStore, getSystemMessageText } =
  await import(pathToFileURL(resolve(aiPackageDir, aiManifest.exports["."].import)).href);
const extensionDir = resolve(dirname(fileURLToPath(import.meta.url)), "../../config/pi-agent/pi-extensions");
const extensionNames = ["current-date", "host-os", "pi-instruction-includes", "pi-web-search"];
const sectionNames = ["current_date", "host_os", "instruction_includes", "web_search"];

test("the default bundle replays the headroom snapshot and offers an updated estimate on demand", async (t) => {
  const { fauxToolCall } = await import(pathToFileURL(resolve(aiPackageDir, aiManifest.exports["."].import)).href);
  const root = await mkdtemp(join(tmpdir(), "pi-native-context-headroom-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const referencePath = join(root, "reference.txt");
  await writeFile(referencePath, "Context headroom fixture. ".repeat(500));

  for (const enabled of [true, false]) {
    await t.test(enabled ? "enabled with a model override" : "disabled", async (t) => {
      const faux = fauxProvider({
        provider: `native-headroom-${enabled}`, api: "openai-responses",
        models: [{ id: "headroom", contextWindow: 60_000 }],
      });
      const model = faux.getModel();
      const agentDir = await mkdtemp(join(root, "agent-"));
      const requests = [];
      faux.setResponses([
        (context) => {
          requests.push(structuredClone(context));
          return fauxAssistantMessage([fauxToolCall("read", { path: referencePath })], { stopReason: "toolUse" });
        },
        (context) => {
          requests.push(structuredClone(context));
          return fauxAssistantMessage([fauxToolCall("context_headroom", {})], { stopReason: "toolUse" });
        },
        (context) => {
          requests.push(structuredClone(context));
          return fauxAssistantMessage("offline answer");
        },
        (context) => {
          requests.push(structuredClone(context));
          return fauxAssistantMessage("offline follow-up");
        },
      ]);
      const settingsManager = SettingsManager.inMemory({
        compaction: { enabled, reserveTokens: 10_000, modelOverrides: { [`${model.provider}/${model.id}`]: { reserveTokens: 15_000 } } },
        retry: { enabled: false },
      });
      const modelRuntime = await ModelRuntime.create({
        credentials: new InMemoryCredentialStore(), modelsPath: null,
        modelsStorePath: join(agentDir, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
      });
      const loader = new DefaultResourceLoader({
        cwd: root, agentDir, settingsManager,
        noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
        additionalExtensionPaths: [join(extensionDir, "index.ts")],
        systemPrompt: "Keep the original prompt.",
        extensionFactories: [(pi) => { pi.registerProvider(faux.provider); }],
      });
      await loader.reload();
      assert.deepEqual(loader.getExtensions().errors, []);
      const { session, extensionsResult } = await createAgentSession({
        cwd: root, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
        sessionManager: SessionManager.inMemory(root), model,
      });
      t.after(() => session.dispose());
      assert.deepEqual(extensionsResult.errors, []);
      await session.prompt("Read the reference file.");
      await session.prompt("Continue.");

      const status = /≈(\d+)k tokens until auto-compaction/;
      assert.equal(requests.length, 4);
      const [first, second, third, fourth] = requests.map(({ messages }) => messages);
      assert.ok(getSystemMessageText(first[0]).includes("Keep the original prompt."));
      const transcript = (messages) => JSON.parse(JSON.stringify(messages));
      assert.deepEqual(transcript(second.slice(0, first.length)), transcript(first));
      assert.deepEqual(transcript(third.slice(0, second.length)), transcript(second));
      assert.deepEqual(transcript(fourth.slice(0, third.length)), transcript(third));
      const snapshots = fourth.flatMap((message) =>
        message.role === "system" && message.sections?.context_headroom ? [message.sections.context_headroom] : []);
      const saved = session.sessionManager.getEntries().flatMap((entry) =>
        entry.type === "message" && entry.message.role === "system" && entry.message.sections?.context_headroom
          ? [entry.message.sections.context_headroom] : []);
      assert.deepEqual(saved, snapshots);
      const result = third.findLast((message) => message.role === "toolResult" && message.toolName === "context_headroom");
      assert.ok(result);
      const resultText = result.content.map((block) => block.text).join("");
      if (enabled) {
        assert.equal(snapshots.length, 2);
        assert.match(snapshots[0], /At turn start:/);
        const snapshot = Number(status.exec(snapshots[0])?.[1]);
        const fresh = Number(status.exec(resultText)?.[1]);
        assert.ok(snapshot > 35 && snapshot <= 45, `model override should set the threshold at 45k: ${snapshot}k shown`);
        assert.ok(fresh > 0 && fresh < snapshot, `fresh result should account for the read: ${fresh}k vs ${snapshot}k`);
        const followUp = Number(status.exec(snapshots[1])?.[1]);
        assert.ok(followUp > 0 && followUp < snapshot, `next turn should have a new snapshot: ${followUp}k vs ${snapshot}k`);
      } else {
        assert.deepEqual(snapshots, []);
        assert.equal(resultText, "Auto-compaction is disabled for this model.");
      }
    });
  }
});

test("the default bundle counts Pi conversation time across the 03:00 local boundary", async (t) => {
  const { fauxToolCall } = await import(pathToFileURL(resolve(aiPackageDir, aiManifest.exports["."].import)).href);
  const responsesApi = aiManifest.exports["./api/*"].import.replace("*", "openai-responses");
  const { stream: streamResponses } = await import(pathToFileURL(resolve(aiPackageDir, responsesApi)).href);
  const root = await mkdtemp(join(tmpdir(), "pi-native-local-time-"));
  const savedAgentDir = process.env.PI_CODING_AGENT_DIR;
  t.after(async () => {
    if (savedAgentDir === undefined) delete process.env.PI_CODING_AGENT_DIR;
    else process.env.PI_CODING_AGENT_DIR = savedAgentDir;
    await rm(root, { recursive: true, force: true });
  });
  const referencePath = join(root, "reference.txt");
  await writeFile(referencePath, "offline fixture\n");

  const minute = 60_000;
  for (const [mode, boundary, firstTime] of [
    ["winter", "2026-11-29T02:00:00Z", "02:58"],
    ["spring change", "2026-03-29T01:00:00Z", "01:58"],
    ["autumn change", "2026-10-25T02:00:00Z", "02:58"],
  ]) {
    await t.test(mode, async (t) => {
      const dayStart = Date.parse(boundary);
      const at = (offset) => dayStart + offset * minute;
      const agentDir = await mkdtemp(join(root, "agent-"));
      process.env.PI_CODING_AGENT_DIR = agentDir;
      const streak = (start, count) => Array.from({ length: count }, (_, index) => [start + 8 * index, "user"]);
      for (const [project, messages] of [
        ["--first--", [[-624, "user"], [-619, "assistant"], ...streak(-614, 76), [-6, "user"]]],
        ["--second--", [[2, "user"], ...streak(16, 73)]],
        ["--copied--", [[2, "user"]]],
      ]) {
        const folder = join(agentDir, "sessions", project);
        await mkdir(folder, { recursive: true });
        await writeFile(join(folder, "old_session.jsonl"), messages.map(([offset, role], id) => JSON.stringify({
          type: "message", id: String(id), parentId: null, timestamp: new Date(at(offset)).toISOString(),
          message: { role, timestamp: at(offset), content: "Do not send history contents to the model." },
        })).join("\n") + "\n");
      }
      t.mock.timers.enable({ apis: ["Date"], now: at(-2) });
      const faux = fauxProvider({ provider: `native-local-time-${mode.replace(" ", "-")}`, api: "anthropic-messages" });
      const requests = [];
      const capture = (context) => {
        requests.push(structuredClone(context));
        return fauxAssistantMessage("offline answer");
      };
      faux.setResponses([
        (context) => {
          requests.push(structuredClone(context));
          t.mock.timers.setTime(at(1));
          return fauxAssistantMessage([fauxToolCall("read", { path: referencePath })], { stopReason: "toolUse" });
        },
        capture,
        capture,
        capture,
        capture,
      ]);
      const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
      const modelRuntime = await ModelRuntime.create({
        credentials: new InMemoryCredentialStore(), modelsPath: null,
        modelsStorePath: join(root, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
      });
      const loader = new DefaultResourceLoader({
        cwd: root, agentDir, settingsManager,
        noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
        additionalExtensionPaths: [join(extensionDir, "index.ts")],
        systemPrompt: "Keep this prompt unchanged.",
        extensionFactories: [(pi) => { pi.registerProvider(faux.provider); }],
      });
      await loader.reload();
      assert.deepEqual(loader.getExtensions().errors, []);
      const { session, extensionsResult } = await createAgentSession({
        cwd: root, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
        sessionManager: SessionManager.inMemory(root), model: faux.getModel(),
      });
      t.after(() => session.dispose());
      assert.deepEqual(extensionsResult.errors, []);
      await session.prompt("Read the reference file.");
      t.mock.timers.setTime(at(8));
      await session.prompt("Suggest a title for it.");
      t.mock.timers.setTime(at(600));
      await session.prompt("Give me one alternative.");
      t.mock.timers.setTime(at(600) + 1_000);
      await session.prompt("Which one do you prefer?");

      const snapshot = (time, estimate) => `<local_time>\nLocal time: ${time}.${estimate ? `\nTime talking to agents since 3 AM: ${estimate}.` : ""}\n</local_time>`;
      // The clock times and reset are the contract here, not the zone's name.
      const withoutZoneLabel = (section) => section.replace(/^(Local time: \d\d:\d\d) \([^\n()]+\)\.$/m, "$1.");
      const userText = (context) => context.messages.filter((message) => message.role === "user")
        .flatMap((message) => message.content.map((block) => block.text));
      const prompts = ["Read the reference file.", "Suggest a title for it.", "Give me one alternative.", "Which one do you prefer?"];
      assert.deepEqual(requests.map(userText), [1, 1, 2, 3, 4].map((count) => prompts.slice(0, count)));
      const initial = systems(requests[0]);
      assert.equal(initial.length, 1);
      assert.equal(withoutZoneLabel(initial[0].sections.local_time), snapshot(firstTime, "10 h 12 min"));
      assert.deepEqual(systems(requests[1]), initial, "tool continuations keep the first snapshot");
      const next = systems(requests[2]);
      assert.equal(next.length, 2);
      assert.deepEqual(next[0], initial[0]);
      const { local_time: reset, ...otherSections } = next[1].sections;
      assert.deepEqual(otherSections, {}, "only local time changes after crossing 03:00");
      assert.equal(withoutZoneLabel(reset), snapshot("03:08"), "03:00 resets the estimate");
      assert.equal(withoutZoneLabel(systems(requests[3]).at(-1).sections.local_time), snapshot("13:00"), "exactly ten hours is hidden");
      assert.equal(withoutZoneLabel(systems(requests[4]).at(-1).sections.local_time), snapshot("13:00", "10 h 1 min"),
        "more than ten hours is shown, even within the same clock minute");

      if (mode !== "winter") return;
      // Verify the actual OpenAI request shape without contacting the provider.
      const model = {
        ...faux.getModel(), id: "offline-local-time", provider: "openai", api: "openai-responses",
        baseUrl: "https://openai.invalid/v1", reasoning: true,
        compat: { supportsMidConvoSystemMessages: true },
      };
      const payloads = [];
      for (const context of requests.slice(1, 3)) {
        const result = await streamResponses(model, context, {
          apiKey: "offline-fixture",
          onPayload: (payload) => {
            payloads.push(structuredClone(payload));
            throw new Error("offline payload captured");
          },
          fetch: async () => assert.fail("network is forbidden"),
        }).result();
        assert.equal(result.errorMessage, "offline payload captured");
      }
      const [before, after] = payloads.map((payload) => payload.input);
      assert.deepEqual(after.slice(0, before.length), before, "the earlier OpenAI input remains unchanged");
      const patch = after.slice(before.length).find((item) => typeof item.content === "string"
        && item.content.includes(reset));
      assert.equal(patch?.role, "developer", "OpenAI receives the updated snapshot as developer context");
    });
  }
});

async function expectedHostName() {
  if (type() === "Linux") {
    for (const path of ["/etc/os-release", "/usr/lib/os-release"]) {
      let text;
      try { text = await readFile(path, "utf8"); } catch { continue; }
      const match = text.match(/^PRETTY_NAME=(.*)$/m);
      if (match) return match[1].trim().replace(/^(["'])(.*)\1$/, "$2").replace(/\\(["\\$`])/g, "$1");
      break;
    }
  }
  return `${type()} ${release()}`;
}

function systems(context) {
  return context.messages.filter((message) => message.role === "system");
}

test("native prompt composition shares rules and skills but scopes root and worker policy", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-native-root-"));
  const saved = { directory: process.env.PI_CODING_AGENT_DIR, child: process.env.PI_SUBAGENT_ID };
  const sessions = [];
  t.after(async () => {
    for (const session of sessions) session.dispose();
    if (saved.directory === undefined) delete process.env.PI_CODING_AGENT_DIR;
    else process.env.PI_CODING_AGENT_DIR = saved.directory;
    if (saved.child === undefined) delete process.env.PI_SUBAGENT_ID;
    else process.env.PI_SUBAGENT_ID = saved.child;
    await rm(root, { recursive: true, force: true });
  });
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  process.env.PI_CODING_AGENT_DIR = agentDir;
  await mkdir(cwd);
  await mkdir(join(agentDir, "skills", "shared-skill"), { recursive: true });
  await writeFile(join(agentDir, "AGENTS.md"), "@shared.md\n");
  await writeFile(join(agentDir, "shared.md"), "Shared global working rules.");
  await writeFile(join(cwd, "AGENTS.md"), "Shared project working rules.");
  await writeFile(join(agentDir, "ROOT.md"), "Root-only coordination rules.\n@root-detail.md\n");
  await writeFile(join(agentDir, "root-detail.md"), "Root-only included detail.");
  await writeFile(join(agentDir, "skills", "shared-skill", "SKILL.md"),
    "---\nname: shared-skill\ndescription: Shared skill discovery marker.\n---\nRead only when selected.\n");

  let nativePreamble;
  for (const [custom, children] of [[false, [null, false, true]], [true, [false, true]]]) {
    for (const child of children) {
      if (child) process.env.PI_SUBAGENT_ID = "managed-worker";
      else delete process.env.PI_SUBAGENT_ID;
      const faux = fauxProvider({ provider: `native-root-${custom}-${child}`, api: "anthropic-messages" });
      const requests = [];
      faux.setResponses([(context) => {
        requests.push(structuredClone(context));
        return fauxAssistantMessage("offline root-selection check");
      }]);
      const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
      const modelRuntime = await ModelRuntime.create({
        credentials: new InMemoryCredentialStore(), modelsPath: null,
        modelsStorePath: join(agentDir, "models-store.json"),
        allowModelNetwork: false, refreshOnCreate: false,
      });
      const loader = new DefaultResourceLoader({
        cwd, agentDir, settingsManager,
        noExtensions: true, noPromptTemplates: true, noThemes: true,
        additionalExtensionPaths: child === null ? [] : [join(extensionDir, "pi-instruction-includes.ts")],
        ...(custom ? { systemPrompt: "Configured base prompt.", appendSystemPrompt: ["Configured append prompt."] } : {}),
        extensionFactories: [(pi) => { pi.registerProvider(faux.provider); }],
      });
      await loader.reload();
      assert.deepEqual(loader.getExtensions().errors, []);
      const { session, extensionsResult } = await createAgentSession({
        cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
        sessionManager: SessionManager.inMemory(cwd), model: faux.getModel(),
      });
      sessions.push(session);
      assert.deepEqual(extensionsResult.errors, []);
      await session.prompt("Inspect the current instructions without calling tools.");
      assert.equal(requests.length, 1);
      const messages = systems(requests[0]);
      assert.equal(messages.length, 1);
      const rendered = getSystemMessageText(messages[0]);
      if (child === null) {
        nativePreamble = messages[0].sections.preamble;
        assert.ok(nativePreamble);
        session.dispose();
        sessions.pop();
        continue;
      }
      for (const marker of ["Shared global working rules.", "Shared project working rules.", "Shared skill discovery marker."]) {
        assert.equal(rendered.split(marker).length - 1, 1, `${marker} occurs once (custom=${custom}, child=${child})`);
      }
      for (const marker of ["Root-only coordination rules.", "Root-only included detail."]) {
        assert.equal(rendered.split(marker).length - 1, child ? 0 : 1, `${marker} is root-only (custom=${custom}, child=${child})`);
      }
      assert.equal(rendered.split("# Shared worker instructions").length - 1, child ? 1 : 0,
        `worker policy is child-only (custom=${custom}, child=${child})`);
      if (custom) {
        assert.equal(messages[0].sections.preamble, "Configured base prompt.");
        assert.match(rendered, /Configured append prompt\./);
      } else {
        assert.equal(messages[0].sections.preamble, nativePreamble);
        assert.ok(messages[0].sections.tools);
        assert.ok(messages[0].sections.rules);
        assert.ok(messages[0].sections.docs);
      }
      session.dispose();
      sessions.pop();
    }
  }
});

// A returned full-prompt handler can still leave structured transcript patches.
// Inspect forceSystemPrompt after all four handlers as well as the provider's
// transcript; otherwise that old implementation could falsely pass this test.
test("native session renders four sections once and sends only changed-section patches", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-native-sections-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  await mkdir(cwd);
  await mkdir(agentDir);
  const instructionsPath = join(cwd, "AGENTS.md");
  const includePath = join(cwd, "host-instructions.md");
  const loaderInstructions = "Loader-owned project instructions.\n@host-instructions.md";
  const includedInstructions = "Included from the actual host disk: preserve the release checklist.";
  await writeFile(instructionsPath, loaderInstructions);
  await writeFile(includePath, includedInstructions);

  const supported = fauxProvider({ provider: "native-sections-supported", api: "anthropic-messages" });
  const unsupported = fauxProvider({ provider: "native-sections-unsupported", api: "openai-completions" });
  const requests = [];
  const capture = (context) => {
    requests.push(structuredClone(context));
    return fauxAssistantMessage("offline native answer");
  };
  supported.setResponses([capture, capture, capture]);
  unsupported.setResponses([capture]);
  const inspections = [];
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await ModelRuntime.create({
    credentials: new InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(agentDir, "models-store.json"),
    allowModelNetwork: false, refreshOnCreate: false,
  });
  const loader = new DefaultResourceLoader({
    cwd, agentDir, settingsManager,
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: extensionNames.map((name) => join(extensionDir, `${name}.ts`)),
    agentsFilesOverride: () => ({ agentsFiles: [{ path: instructionsPath, content: loaderInstructions }] }),
    systemPrompt: "Native regression base instructions.",
    appendSystemPrompt: ["Loader-owned appended instructions."],
    extensionFactories: [(pi) => {
      pi.registerProvider(supported.provider);
      pi.registerProvider(unsupported.provider);
      pi.on("before_agent_start", (event, ctx) => {
        inspections.push({
          force: event.systemPromptOptions.forceSystemPrompt,
          sections: structuredClone(event.systemPromptOptions.sections),
          prompt: ctx.getSystemPrompt(),
        });
      });
    }],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const { session, extensionsResult } = await createAgentSession({
    cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
    sessionManager: SessionManager.inMemory(cwd), model: supported.getModel(), tools: [],
  });
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  assert.deepEqual(extensionsResult.extensions.slice(0, 4).map((extension) => extension.path),
    extensionNames.map((name) => join(extensionDir, `${name}.ts`)));

  // Local dates at noon avoid DST/midnight ambiguity; only Date is faked.
  t.mock.timers.enable({ apis: ["Date"], now: new Date(2026, 9, 6, 12).getTime() });
  await session.prompt("first turn");
  t.mock.timers.setTime(new Date(2026, 9, 7, 12).getTime());
  await session.prompt("after local date rollover");
  await session.prompt("unchanged third turn");
  await session.setModel(unsupported.getModel());
  await session.prompt("unsupported search model");
  assert.equal(requests.length, 4, "all turns reached the offline native provider");
  assert.equal(supported.state.callCount, 3);
  assert.equal(unsupported.state.callCount, 1);
  assert.deepEqual(inspections.map((inspection) => inspection.force), [undefined, undefined, undefined, undefined],
    "section contributors must never force a full leading prompt");
  assert.deepEqual(Object.keys(inspections[0].sections), sectionNames, "registration order is retained");

  const initial = systems(requests[0]);
  assert.equal(initial.length, 1);
  assert.equal(initial[0].content, "");
  const rendered = getSystemMessageText(initial[0]);
  for (const name of sectionNames) {
    assert.equal(rendered.split(`<${name}>`).length - 1, 1, `${name} rendered exactly once`);
    assert.equal(rendered.split(`</${name}>`).length - 1, 1, `${name} closed exactly once`);
  }
  for (const text of ["Native regression base instructions.", "Loader-owned appended instructions.",
    loaderInstructions, includedInstructions, `User's host OS: ${await expectedHostName()}.`,
    "Today's date: 2026-10-06.", "Web search is available through the active model provider."]) {
    assert.equal(rendered.split(text).length - 1, 1, `${text} occurs once in the model prompt`);
  }
  assert.match(initial[0].sections.instruction_includes, new RegExp(includePath));
  assert.equal(inspections[0].prompt, rendered);
  const customKeys = Object.keys(initial[0].sections).filter((name) => sectionNames.includes(name));
  assert.deepEqual(customKeys, sectionNames);

  const rollover = systems(requests[1]);
  assert.equal(rollover.length, 2);
  assert.deepEqual(rollover[0], initial[0], "cached initial system prefix remains intact");
  assert.equal(rollover[1].content, "");
  assert.deepEqual(rollover[1].sections, { current_date: "<current_date>\nToday's date: 2026-10-07.\n</current_date>" });
  assert.deepEqual(systems(requests[2]), rollover, "unchanged inputs append no system patch");
  const switched = systems(requests[3]);
  assert.equal(switched.length, 3);
  assert.deepEqual(switched.slice(0, 2), rollover);
  assert.equal(switched[2].content, "");
  assert.deepEqual(switched[2].sections, { web_search: null });
  assert.equal(inspections[3].sections.web_search, undefined);
  assert.equal(inspections[3].prompt.includes("<web_search>"), false);
  assert.equal(inspections[3].prompt.includes("Today's date: 2026-10-07."), true);
  assert.equal(inspections[3].prompt.includes(includedInstructions), true);
  assert.deepEqual(session.messages.filter((message) => message.role === "system"), switched,
    "the provider consumed the session's real system transcript");
});

// Compare against Pi's own generated docs instead of copying its path/routing
// template into the extension or test. The guest case reaches the forced-prompt
// projection received by a provider, not just the extension's options.
test("the bundle preserves native documentation and guest routing changes only its paths", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-task-directed-docs-"));
  const environmentKeys = ["CODEX_SANDBOX_TOOL_CONTAINER", "CODEX_SANDBOX_GUEST_CWD",
    "CODEX_SANDBOX_PI_RESOURCE_PATHS", "CODEX_SANDBOX_PREVIOUS_CWD"];
  const saved = Object.fromEntries(environmentKeys.map((key) => [key, process.env[key]]));
  const sessions = [];
  t.after(async () => {
    for (const session of sessions) session.dispose();
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    await rm(root, { recursive: true, force: true });
  });
  for (const key of environmentKeys) delete process.env[key];
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  const guestCwd = join(root, "guest");
  await Promise.all([cwd, agentDir, guestCwd].map((path) => mkdir(path)));
  const resourcePaths = {
    [getReadmePath()]: "/guest/pi/README.md",
    [getDocsPath()]: "/guest/pi/docs",
    [getExamplesPath()]: "/guest/pi/examples",
  };
  const faux = fauxProvider({ provider: "task-directed-docs", api: "anthropic-messages" });
  const requests = [];
  const capture = (context) => {
    requests.push(structuredClone(context));
    return fauxAssistantMessage("offline documentation policy check");
  };
  faux.setResponses([capture, capture, capture]);
  const inspections = [];
  const bundle = join(extensionDir, "index.ts");
  for (const extensionPaths of [[], [bundle], [bundle, join(extensionDir, "guest-tools.ts")]]) {
    if (extensionPaths.length === 2) {
      process.env.CODEX_SANDBOX_TOOL_CONTAINER = "fixture-not-contacted";
      process.env.CODEX_SANDBOX_GUEST_CWD = guestCwd;
      process.env.CODEX_SANDBOX_PI_RESOURCE_PATHS = JSON.stringify(resourcePaths);
    }
    const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
    const modelRuntime = await ModelRuntime.create({
      credentials: new InMemoryCredentialStore(), modelsPath: null,
      modelsStorePath: join(agentDir, "models-store.json"),
      allowModelNetwork: false, refreshOnCreate: false,
    });
    const loader = new DefaultResourceLoader({
      cwd, agentDir, settingsManager,
      noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
      additionalExtensionPaths: extensionPaths,
      extensionFactories: [(pi) => {
        pi.registerProvider(faux.provider);
        pi.on("before_agent_start", (event) => {
          inspections.push({ force: event.systemPromptOptions.forceSystemPrompt,
            prompt: event.systemPrompt, docs: event.systemPromptOptions.sections.docs });
        });
      }],
    });
    await loader.reload();
    assert.deepEqual(loader.getExtensions().errors, []);
    const { session } = await createAgentSession({
      cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
      sessionManager: SessionManager.inMemory(cwd), model: faux.getModel(), tools: [],
    });
    sessions.push(session);
    await session.prompt("check documentation policy");
  }
  assert.equal(requests.length, 3, "baseline, bundle, and guest all reached the provider");
  const prompts = requests.map((request) => getSystemMessageText(systems(request)[0]));
  const bodies = prompts.map((prompt) => {
    assert.equal(prompt.match(/^<docs>$/gm)?.length, 1, "docs renders exactly once");
    const body = prompt.match(/^<docs>\n([\s\S]*?)\n<\/docs>$/m)?.[1];
    assert.ok(body, "generated docs must remain present");
    return body;
  });
  // The legacy policy rewrite has its own fixture in task_directed_docs_test.ts.
  assert.equal(bodies[1], bodies[0], "the bundle preserves the installed Pi's generated documentation");
  assert.equal(inspections[1].force, undefined, "the bundle must not force the full prompt");
  let expectedGuest = bodies[1];
  for (const [host, guest] of Object.entries(resourcePaths)) {
    expectedGuest = expectedGuest.replaceAll(host, guest);
    assert.ok(bodies[2].includes(guest), "each documentation path is translated for guest tools");
    assert.equal(bodies[2].includes(host), false, "host documentation paths do not leak");
  }
  assert.equal(bodies[2], expectedGuest, "guest routing changes paths, not policy or topic routes");
  assert.equal(inspections[2].force, undefined, "guest projection must preserve structured prompt sections");
  assert.equal(systems(requests[2])[0].sections.docs, `<docs>\n${expectedGuest}\n</docs>`);
  assert.equal(prompts[1], inspections[1].prompt);
});

// Use a built-in provider, not faux: faux skips before_provider_request. Only
// fetch and the editor surface are replaced; native hook/command dispatch stays real.
for (const guest of [false, true]) {
  test(`prepared-prompt viewers survive settlement and clear on reload (guest=${guest})`, async (t) => {
    const root = await mkdtemp(join(tmpdir(), "pi-native-prompt-viewers-"));
    const keys = ["CODEX_SANDBOX_TOOL_CONTAINER", "CODEX_SANDBOX_GUEST_CWD",
      "CODEX_SANDBOX_PI_RESOURCE_PATHS", "CODEX_SANDBOX_PREVIOUS_CWD"];
    const saved = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
    t.after(async () => {
      for (const [key, value] of Object.entries(saved)) {
        if (value === undefined) delete process.env[key];
        else process.env[key] = value;
      }
      await rm(root, { recursive: true, force: true });
    });
    for (const key of keys) delete process.env[key];
    const cwd = join(root, "project");
    const agentDir = join(root, "agent");
    await Promise.all([mkdir(cwd), mkdir(agentDir)]);
    const includePath = join(cwd, "rules.md");
    const firstMarker = "First expanded instruction marker.";
    const secondMarker = "Second expanded instruction marker with a different size.";
    await writeFile(includePath, firstMarker);
    if (guest) {
      process.env.CODEX_SANDBOX_TOOL_CONTAINER = "offline-fixture-not-contacted";
      process.env.CODEX_SANDBOX_GUEST_CWD = "/guest/project";
      process.env.CODEX_SANDBOX_PI_RESOURCE_PATHS = JSON.stringify({
        "/host/policy.md": "/guest/policy.md", [includePath]: "/guest/rules.md", [cwd]: "/guest/project",
      });
    }
    const baseUrl = "http://pi-native-prompt-viewers.invalid/v1";
    const requests = [];
    t.mock.method(globalThis, "fetch", async (input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      assert.equal(url, `${baseUrl}/chat/completions`, "no real network requests are allowed");
      requests.push(JSON.parse(init?.body ?? await input.clone().text()));
      const chunks = [
        { id: "viewer_fixture", object: "chat.completion.chunk", choices: [{ index: 0,
          delta: { role: "assistant", content: "Offline viewer answer." }, finish_reason: null }] },
        { id: "viewer_fixture", object: "chat.completion.chunk", choices: [{ index: 0,
          delta: {}, finish_reason: "stop" }] },
      ];
      return new Response(chunks.map((chunk) => `data: ${JSON.stringify(chunk)}\n\n`).join("") +
        "data: [DONE]\n\n", { status: 200, headers: { "content-type": "text/event-stream" } });
    });
    const model = { id: "fixture", name: "Offline fixture", provider: "offline-prompt-viewers",
      api: "openai-completions", baseUrl, reasoning: false, input: ["text"],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 8192, maxTokens: 256 };
    const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
    const modelRuntime = await ModelRuntime.create({
      credentials: new InMemoryCredentialStore(), modelsPath: null,
      modelsStorePath: join(agentDir, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
    });
    await modelRuntime.setRuntimeApiKey(model.provider, "offline-not-a-credential");
    const prepared = [];
    const loader = new DefaultResourceLoader({
      cwd, agentDir, settingsManager,
      noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
      additionalExtensionPaths: ["pi-instruction-includes", "system-prompt", "context-breakdown",
        ...(guest ? ["guest-tools"] : [])].map((name) => join(extensionDir, `${name}.ts`)),
      agentsFilesOverride: () => ({ agentsFiles: [{ path: join(cwd, "AGENTS.md"), content: "@rules.md" }] }),
      systemPrompt: "Native viewer base instructions. Host reference: /host/policy.md",
      extensionFactories: [(pi) => {
        pi.registerProvider(model.provider, { baseUrl, api: model.api, apiKey: "offline-not-a-credential",
          models: [model] });
        pi.on("before_provider_request", (_event, ctx) => { prepared.push(ctx.getSystemPrompt()); });
      }],
    });
    await loader.reload();
    assert.deepEqual(loader.getExtensions().errors, []);
    const { session, extensionsResult } = await createAgentSession({
      cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
      sessionManager: SessionManager.inMemory(cwd), model, tools: [],
    });
    t.after(() => session.dispose());
    assert.deepEqual(extensionsResult.errors, []);
    const editors = [];
    const notifications = [];
    await session.bindExtensions({ mode: "tui", uiContext: {
      editor: async (title, text) => { editors.push({ title, text }); return "ignored edit"; },
      notify: (text, level) => notifications.push({ text, level }),
    } });
    const inspect = async () => {
      await session.prompt("/system-prompt");
      await session.prompt("/context-breakdown");
    };
    await inspect();
    assert.equal(editors.length, 0, "startup must not display the untransformed base prompt");
    assert.equal(notifications.length, 2);
    assert.ok(notifications.every(({ text }) => text.includes("No system prompt captured")));
    assert.equal(requests.length, 0, "viewer commands must not call the provider");

    await session.prompt("First native request.");
    assert.equal(requests.length, 1);
    assert.equal(prepared.length, 1, "the native provider fires the actual capture hook");
    assert.equal(session.messages.at(-1).stopReason, "stop", session.messages.at(-1).errorMessage);
    assert.ok(!session.systemPrompt.includes(firstMarker), "Pi's getter reverted after settlement");
    const firstSystem = requests[0].messages.find((message) => ["system", "developer"].includes(message.role));
    if (guest) {
      assert.ok(firstSystem.content.includes("/guest/policy.md"));
      assert.ok(!firstSystem.content.includes("/host/policy.md"));
      assert.ok(firstSystem.content.includes("<cwd>\n/guest/project\n</cwd>"));
      assert.ok(prepared[0].includes("/host/policy.md"), "capture excludes context-message projection");
    } else {
      assert.equal(firstSystem.content, prepared[0], "capture matches the provider without context rewrites");
    }
    await inspect();
    assert.ok(editors[0].text.endsWith(`\n\n${prepared[0]}`), "viewer retains the prepared prompt snapshot");
    assert.ok(editors[0].text.includes(firstMarker));
    assert.ok(editors[0].text.includes(`Selected model: ${model.provider}/${model.id}`));
    assert.match(editors[0].text, /Captured at: \d{4}-\d{2}-\d{2}T/);
    assert.ok(editors[1].text.includes(`Prompt subtotal: ${Math.ceil(prepared[0].length / 4).toLocaleString("en-US")}`));
    if (guest) {
      assert.ok(editors[0].text.includes("/host/policy.md"));
      assert.ok(editors[0].text.includes("excludes context-message and provider-payload rewrites"));
    }
    assert.equal(requests.length, 1);

    await writeFile(includePath, secondMarker);
    await session.prompt("Second native request.");
    await inspect();
    assert.equal(requests.length, 2);
    assert.ok(editors[2].text.endsWith(`\n\n${prepared[1]}`));
    assert.ok(editors[2].text.includes(secondMarker));
    assert.ok(!editors[2].text.includes(firstMarker), "latest capture replaces previous instructions");
    assert.ok(editors[3].text.includes(`Prompt subtotal: ${Math.ceil(prepared[1].length / 4).toLocaleString("en-US")}`));

    await session.reload();
    await inspect();
    assert.equal(editors.length, 4, "reload must not show a stale snapshot or idle base prompt");
    assert.equal(notifications.length, 4);
    assert.ok(notifications.slice(2).every(({ text }) => text.includes("No system prompt captured")));
    assert.equal(requests.length, 2);
    await session.prompt("New request after reload.");
    await inspect();
    assert.equal(requests.length, 3);
    assert.ok(editors[4].text.endsWith(`\n\n${prepared[2]}`));
    assert.ok(editors[4].text.includes(secondMarker), "capture resumes in the reloaded runtime");
  });
}

// Exercise the actual client route and shared/reference sources, not a second
// copy of their policy prose. Only the reference's explicit read reaches tools.
test("native prompt expands shared instructions but reads task evidence only explicitly", async (t) => {
  const { copyFile, cp, realpath } = await import("node:fs/promises");
  const { execFile } = await import("node:child_process");
  const { promisify } = await import("node:util");
  const { fauxToolCall } = await import(pathToFileURL(resolve(aiPackageDir, aiManifest.exports["."].import)).href);
  const repository = resolve(extensionDir, "../../..");
  const root = await mkdtemp(join(tmpdir(), "pi-native-evidence-route-"));
  const keys = ["HOME", "CODEX_SANDBOX_TOOL_CONTAINER", "CODEX_SANDBOX_GUEST_CWD",
    "CODEX_SANDBOX_PI_RESOURCE_PATHS", "CODEX_SANDBOX_PREVIOUS_CWD"];
  const saved = Object.fromEntries(keys.map((key) => [key, process.env[key]]));
  t.after(async () => {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    await rm(root, { recursive: true, force: true });
  });
  for (const key of keys) delete process.env[key];
  const home = join(root, "home");
  process.env.HOME = home;
  const cwd = join(root, "project");
  const agentDir = join(home, ".pi/agent");
  await Promise.all([cwd, agentDir, join(home, ".agents"), join(root, "checkout")]
    .map((path) => mkdir(path, { recursive: true })));
  const manifest = JSON.parse(await readFile(join(repository, "install.conf.json"), "utf8"));
  const destinations = ["$HOME/.agents/shared.md", "$HOME/.agents/skills"];
  const links = {};
  const defaults = [];
  for (const entry of manifest) {
    if (entry.defaults) defaults.push(entry);
    for (const [destination, spec] of Object.entries(entry.link ?? {})) {
      assert.notEqual(destination, "$HOME/.agents/change-with-evidence.md", "no new top-level link");
      assert.notEqual(destination, "$HOME/.agents/skills/coding-judgement/SKILL.md", "no individual link");
      if (!destinations.includes(destination)) continue;
      assert.equal(links[destination], undefined, "one authority per installed role");
      links[destination] = spec;
      const source = typeof spec === "string" ? spec : spec.path;
      await cp(join(repository, source), join(root, "checkout", source), { recursive: true });
    }
  }
  assert.deepEqual(Object.keys(links).sort(), destinations.toSorted());
  const config = join(root, "checkout/install.conf.json");
  await writeFile(config, JSON.stringify([...defaults, { link: links }]));
  await promisify(execFile)(join(repository, "vendor/dotbot/bin/dotbot"),
    ["-d", join(root, "checkout"), "-c", config], { env: { ...process.env, HOME: home }, cwd: root });
  const skillsPath = join(home, ".agents/skills");
  const skillsSpec = links["$HOME/.agents/skills"];
  assert.equal(await realpath(skillsPath),
    join(root, "checkout", typeof skillsSpec === "string" ? skillsSpec : skillsSpec.path));
  const instructionsPath = join(agentDir, "AGENTS.md");
  await copyFile(join(repository, "config/pi-agent/AGENTS.md"), instructionsPath);
  const client = await readFile(instructionsPath, "utf8");
  const shared = await readFile(join(home, ".agents/shared.md"), "utf8");
  const routes = [...shared.matchAll(/\[Coding judgement\]\(([^)]+)\)/g)];
  const referenceTargets = new Set(routes.map(([, route]) => {
    assert.ok(route.startsWith("~/"), "task references address the installed HOME");
    return fileURLToPath(new URL(route.slice(2), pathToFileURL(`${home}/`)));
  }));
  assert.equal(referenceTargets.size, 1, "repeated and fragment links use one installed authority");
  const [referencePath] = referenceTargets;
  assert.ok(referencePath.startsWith(`${skillsPath}/`), "task reference uses the whole-directory skills installation");
  const reference = await readFile(referencePath, "utf8");
  assert.ok(reference.startsWith("---\nname: coding-judgement\n"), "coding entrypoint is a skill");
  const referenceBody = reference.replace(/^---\n[\s\S]*?\n---\n/, "");
  const referenceParagraphs = referenceBody.trim().split(/\n\s*\n/)
    .filter((paragraph) => !paragraph.startsWith("#"));
  assert.ok(referenceParagraphs.length > 0, "reference must contain task rules");
  const faux = fauxProvider({ provider: "native-evidence-route", api: "anthropic-messages" });
  const requests = [];
  // Native tool declarations carry executable functions; capture only their
  // JSON projection alongside the text transcript consumed by the provider.
  const capture = (context) => {
    requests.push({ messages: JSON.parse(JSON.stringify(context.messages)) });
    return fauxAssistantMessage("offline evidence route check");
  };
  faux.setResponses([capture, (context) => {
    requests.push({ messages: JSON.parse(JSON.stringify(context.messages)) });
    return fauxAssistantMessage([fauxToolCall("read", { path: referencePath })], { stopReason: "toolUse" });
  }, capture, capture, capture]);
  const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await ModelRuntime.create({
    credentials: new InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(agentDir, "models-store.json"), allowModelNetwork: false, refreshOnCreate: false,
  });
  const loader = new DefaultResourceLoader({
    cwd, agentDir, settingsManager,
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalSkillPaths: [skillsPath],
    additionalExtensionPaths: [join(extensionDir, "pi-instruction-includes.ts")],
    agentsFilesOverride: () => ({ agentsFiles: [{ path: instructionsPath, content: client }] }),
    extensionFactories: [(pi) => { pi.registerProvider(faux.provider); }],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const skillMetadata = loader.getSkills().skills;
  assert.ok(skillMetadata.length > 0, "whole skills directory is actually scanned");
  assert.ok(skillMetadata.every((skill) => !skill.filePath.includes("/references/")),
    "references must not become startup skill metadata");
  assert.equal(skillMetadata.filter((skill) => skill.name === "coding-judgement").length, 1);
  assert.equal(skillMetadata.filter((skill) => skill.name === "change-with-evidence").length, 0);
  assert.ok(!JSON.stringify(loader.getSkills()).includes(referenceBody.trim()), "skill body is not metadata");
  const { session, extensionsResult } = await createAgentSession({
    cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
    sessionManager: SessionManager.inMemory(cwd), model: faux.getModel(), tools: ["read"],
  });
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  await session.prompt("Prepare a startup prompt without opening task references.");
  assert.equal(requests.length, 1, session.messages.at(-1)?.errorMessage);
  const prepared = systems(requests[0]).map(getSystemMessageText).join("\n");
  assert.ok(prepared.includes(client.trim()), "native prompt retains the actual client route");
  assert.ok(prepared.includes(shared.trim()), "native prompt expands the authoritative shared rules");
  assert.ok(routes.every(([link]) => prepared.includes(link)), "task references remain Markdown routes");
  for (const paragraph of referenceParagraphs) {
    assert.ok(!prepared.includes(paragraph), "task reference body must not enter the startup prompt");
  }
  assert.equal(session.messages.some((message) => message.role === "toolResult"), false);
  await session.prompt("Explicitly read the Coding judgement reference now.");
  assert.equal(requests.length, 3, "the explicit read and its result reach the offline provider");
  const readResult = requests[2].messages.find((message) => message.role === "toolResult" && message.toolName === "read");
  assert.ok(readResult, "the real native read tool returns the installed reference");
  assert.equal(readResult.isError, false);
  assert.ok(readResult.content.some((block) => block.type === "text" && block.text.includes(reference.trim())));
  await session.prompt("/skill:coding-judgement Rename a local variable.");
  assert.equal(requests.length, 4);
  const codingInvocation = requests[3].messages.filter((message) => message.role === "user").at(-1);
  assert.ok(JSON.stringify(codingInvocation).includes(JSON.stringify(referenceBody.trim()).slice(1, -1)),
    "explicit coding invocation loads the common core and router");
  const architecture = await readFile(join(skillsPath, "architecture-design/SKILL.md"), "utf8");
  const architectureBody = architecture.replace(/^---\n[\s\S]*?\n---\n/, "").trim();
  await session.prompt("/skill:architecture-design Assess this subsystem boundary.");
  assert.equal(requests.length, 5);
  const architectureInvocation = requests[4].messages.filter((message) => message.role === "user").at(-1);
  assert.ok(JSON.stringify(architectureInvocation).includes(JSON.stringify(architectureBody).slice(1, -1)),
    "explicit architecture invocation loads its workflow and coding dependency");
  assert.ok(!JSON.stringify(architectureInvocation).includes("## Develop and test the boundary"),
    "boundary development remains conditional, not command-expanded");
  for (const request of requests) {
    for (const system of systems(request)) {
      assert.ok(!getSystemMessageText(system).includes(reference.trim()), "explicit reading must not auto-include the body");
    }
  }
});

test("installed Pi renders split provenance at the provider after resume and compaction, but not for native forks", async (t) => {
  const { snapshotSession } = await import("../../config/pi-agent/pi-extensions/session-side.ts");
  const root = await mkdtemp(join(tmpdir(), "pi-native-split-origin-"));
  const sessions = [];
  t.after(async () => {
    for (const session of sessions) session.dispose();
    await rm(root, { recursive: true, force: true });
  });
  const cwd = join(root, "project");
  const agentDir = join(root, "agent");
  await Promise.all([cwd, agentDir].map((path) => mkdir(path)));
  const source = SessionManager.create(cwd, join(root, "sessions"));
  source.appendMessage({ role: "user", content: "Inherited goal: work continues in the parent.", timestamp: 1 });
  const sideFile = snapshotSession(source);
  const compacted = SessionManager.open(snapshotSession(source));
  const kept = compacted.appendMessage({ role: "user", content: "Independent review only.", timestamp: 2 });
  compacted.appendCompaction("Summary intentionally omits split provenance.", kept, 100);
  const nativeForkOfSplit = SessionManager.open(sideFile);
  nativeForkOfSplit.createBranchedSession(nativeForkOfSplit.getLeafId());
  const managers = [
    { name: "ordinary", manager: SessionManager.inMemory(cwd), split: false },
    { name: "native-fork-of-split", manager: nativeForkOfSplit, split: false },
    { name: "native-fork", manager: SessionManager.create(cwd, join(root, "sessions"), { parentSession: source.getSessionFile() }), split: false },
    { name: "split-resumed", manager: SessionManager.open(sideFile), split: true },
    { name: "split-compacted-resumed", manager: SessionManager.open(compacted.getSessionFile()), split: true },
  ];
  const faux = fauxProvider({ provider: "native-split-origin", api: "anthropic-messages" });
  const requests = [];
  const capture = (context) => {
    requests.push(structuredClone(context));
    return fauxAssistantMessage("offline split provenance check");
  };
  faux.setResponses(managers.map(() => capture));
  for (const [index, { name, manager, split }] of managers.entries()) {
    const settingsManager = SettingsManager.inMemory({ compaction: { enabled: false }, retry: { enabled: false } });
    const modelRuntime = await ModelRuntime.create({
      credentials: new InMemoryCredentialStore(), modelsPath: null,
      modelsStorePath: join(agentDir, `${name}-models.json`), allowModelNetwork: false, refreshOnCreate: false,
    });
    const loader = new DefaultResourceLoader({
      cwd, agentDir, settingsManager,
      noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
      additionalExtensionPaths: [join(extensionDir, "session-side.ts")],
      extensionFactories: [(pi) => { pi.registerProvider(faux.provider); }],
    });
    await loader.reload();
    assert.deepEqual(loader.getExtensions().errors, []);
    const { session, extensionsResult } = await createAgentSession({
      cwd, agentDir, resourceLoader: loader, settingsManager, modelRuntime,
      sessionManager: manager, model: faux.getModel(), tools: [],
    });
    sessions.push(session);
    assert.deepEqual(extensionsResult.errors, []);
    assert.ok(extensionsResult.extensions.some((extension) => extension.path === join(extensionDir, "session-side.ts")));
    assert.equal(requests.length, index, "loading a split must not start inference");
    await session.prompt("Review only; do not continue the inherited goal.");
    const system = systems(requests.at(-1))[0];
    const rendered = getSystemMessageText(system);
    if (split) {
      assert.ok(system.sections.split_origin.includes(source.getSessionId()), name);
      assert.ok(system.sections.split_origin.includes(source.getSessionFile()), name);
      assert.ok(system.sections.split_origin.includes(
        `read_session({ sessionId: "${source.getSessionId()}" })`), name);
      assert.ok(system.sections.split_origin.includes("different host/guest namespace"), name);
      assert.equal(rendered.split("<split_origin>").length - 1, 1, name);
      assert.ok(rendered.includes("The source session may still be working. Files are shared; subsequent messages are not."), name);
      assert.ok(rendered.includes("Copied history is context, not a work assignment."), name);
      assert.ok(rendered.includes("Follow the current user request; do not resume an inherited goal merely because it appears in the copied conversation."), name);
      assert.ok(rendered.includes("Before mutations or delegated work that may overlap the source session, check the parent's current work."), name);
      assert.ok(rendered.includes("If it is unavailable, establish a distinct assignment with the user first."), name);
      assert.ok(rendered.includes("This check is not required for unrelated read-only investigation or an independently scoped assignment."), name);
      assert.ok(!rendered.includes("Check the parent's current work before writing or delegating."), name);
    } else {
      assert.equal(system.sections.split_origin, undefined, name);
      assert.ok(!rendered.includes("<split_origin>"), name);
    }
  }
  assert.equal(requests.length, managers.length);
});

// These checks protect instruction text and registration, not model compliance.
test("sandbox path warning distinguishes unusable advertised paths from historical provenance", async () => {
  const instructions = await readFile(join(extensionDir, "../../agents/sandbox-AGENTS.md"), "utf8");
  assert.ok(instructions.includes("If a current guest-facing operational path under `/home/jyn` is advertised as usable but is unusable here"));
  assert.ok(instructions.includes("Historical transcripts and provenance may preserve original host paths without being sandbox failures."));
  assert.ok(!instructions.includes("If you see `/home/jyn` in a path, that's a bug in the sandbox."));
});

test("registered ask_user guidelines reserve review packets for consequential or context-heavy questions", async (t) => {
  const root = await mkdtemp(join(tmpdir(), "pi-native-ask-user-guideline-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const loader = new DefaultResourceLoader({
    cwd: root, agentDir: join(root, "agent"),
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: [join(extensionDir, "ask-user.ts")],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const extension = loader.getExtensions().extensions.find(({ path }) => path === join(extensionDir, "ask-user.ts"));
  assert.ok(extension, "the actual ask-user extension must load");
  const tool = extension.tools.get("ask_user");
  assert.ok(tool, "ask_user must be registered");
  assert.ok(tool.definition.promptGuidelines.includes(
    "Use the human-review-packets skill for consequential approvals or questions that require substantial context to judge. Ask simple preference questions, routine confirmations, and requests for missing facts directly."));
});
