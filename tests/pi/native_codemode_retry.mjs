// Run with dev/test-environment node --test tests/pi/native_codemode_retry.mjs.
// For an unbuilt Pi checkout, set PI_PACKAGE_DIR and PI_TEST_SOURCE=1 and preload its source-resolver.
import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";

const packageDir = process.env.PI_PACKAGE_DIR ?? "/opt/agent-pi/src/packages/coding-agent";
const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
const sdkEntry = process.env.PI_TEST_SOURCE ? join(packageDir, "src/index.ts") : resolve(packageDir, manifest.exports["."].import);
const sdk = await import(pathToFileURL(sdkEntry).href);
const require = createRequire(sdkEntry);
let ai;
if (process.env.PI_TEST_SOURCE) {
  ai = await import(pathToFileURL(resolve(packageDir, "../ai/src/index.ts")).href);
} else {
  for (const modules of require.resolve.paths("@earendil-works/pi-ai")) {
    try {
      const directory = join(modules, "@earendil-works/pi-ai");
      const metadata = JSON.parse(await readFile(join(directory, "package.json"), "utf8"));
      ai = await import(pathToFileURL(resolve(directory, metadata.exports["."].import)).href);
      break;
    } catch (error) { if (error.code !== "ENOENT") throw error; }
  }
}
assert.ok(ai?.fauxProvider);
const extensionPath = resolve("config/pi-agent/pi-extensions/codemode-retry.ts");
const output = result => result.content.map(block => block.text ?? "").join("\n");
const call = (name, args, id) => ai.fauxAssistantMessage([ai.fauxToolCall(name, args, { id })], { stopReason: "toolUse" });

async function fixture(t, responses, { rewrite = false } = {}) {
  const root = await mkdtemp(join(tmpdir(), "pi-codemode-retry-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const agentDir = join(root, "agent");
  await mkdir(agentDir);
  const faux = ai.fauxProvider({ provider: "retry-fixture", api: "anthropic-messages" });
  faux.setResponses([...responses, ai.fauxAssistantMessage("Done.")]);
  const events = [];
  let effects = 0;
  const settingsManager = sdk.SettingsManager.inMemory({ defaultTools: ["+codemode"], compaction: { enabled: false }, retry: { enabled: false } });
  const modelRuntime = await sdk.ModelRuntime.create({ credentials: new ai.InMemoryCredentialStore(), modelsPath: null,
    modelsStorePath: join(agentDir, "models.json"), allowModelNetwork: false, refreshOnCreate: false });
  const loader = new sdk.DefaultResourceLoader({ cwd: root, agentDir, settingsManager,
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: [extensionPath],
    extensionFactories: [sdk.createCodemodeExtension({ models: false }), pi => {
      pi.registerProvider(faux.provider);
      pi.registerTool({ name: "retry_fixture_effect", label: "Fixture effect", description: "Record one fixture effect.",
        parameters: { type: "object", properties: {} },
        async execute() { effects++; return { content: [{ type: "text", text: "effect recorded" }], details: {} }; } });
      pi.on("tool_call", event => {
        if (rewrite && event.toolName === "codemode") {
          if (event.toolCallId === "original") event.input.code = event.input.code.replace("before hook", "first failure");
          if (event.parentToolCallId === "retry-one") event.input.code = event.input.code.replace("second failure", "nested rewrite");
        }
        events.push({ name: event.toolName, input: structuredClone(event.input) });
      });
    }],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const { session, extensionsResult } = await sdk.createAgentSession({ cwd: root, agentDir, resourceLoader: loader,
    settingsManager, modelRuntime, model: faux.getModel(), sessionManager: sdk.SessionManager.inMemory(root) });
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  await session.bindExtensions({ onError: error => assert.fail(JSON.stringify(error)) });
  return { session, faux, events, effects: () => effects };
}

// A retry must not be offered when nested calls cannot reach codemode.
test("retry is hidden when codemode is not callable", async t => {
  const { session, faux } = await fixture(t, []);
  const codemodeCallable = session.getCallableToolNames().includes("codemode");
  // Old Pi cannot call even an active codemode; patched Pi can, so deactivate it there.
  session.setActiveToolsByName(codemodeCallable ? ["codemode_retry"] : ["codemode", "codemode_retry"]);
  assert.ok(session.getActiveToolNames().includes("codemode_retry"));
  assert.ok(!session.getCallableToolNames().includes("codemode"));
  let declared;
  faux.setResponses([context => {
    declared = (context.tools ?? []).map(tool => tool.name);
    return ai.fauxAssistantMessage("Done.");
  }]);
  await session.prompt("What tools can you call?");
  assert.ok(!declared.includes("codemode_retry"));
});

test("retry patches the effective failed script across a real offline session", async t => {
  // The expanded script is larger than Pi's nested-call argument recording limit.
  const prelude = `/* ${"x".repeat(9000)} */\n`;
  const source = `${prelude}throw new Error("before hook");`;
  const { session, events } = await fixture(t, [
    call("codemode", { code: source }, "original"),
    call("codemode_retry", { attempt: 1, edits: [{ oldText: "first failure", newText: "second failure" }] }, "retry-one"),
    call("codemode_retry", { attempt: 2, edits: [{ oldText: 'throw new Error("nested rewrite");', newText: 'return "finished";' }] }, "retry-two"),
  ], { rewrite: true });
  if (!session.getCallableToolNames().includes("codemode")) return t.skip("Pi cannot call codemode from an extension");
  await session.prompt("Repair the failed script and run it.");
  const results = session.messages.filter(message => message.role === "toolResult");
  assert.deepEqual(results.map(result => result.toolCallId), ["original", "retry-one", "retry-two"]);
  assert.deepEqual(results.map(result => result.isError), [true, true, false]);
  assert.match(output(results[0]), /first failure/);
  assert.match(output(results[0]), /Retry #1 available/);
  assert.match(output(results[1]), /nested rewrite/);
  assert.match(output(results[1]), /Retry #2 available/);
  assert.match(output(results[2]), /finished/);
  assert.deepEqual(events.filter(event => event.name === "codemode").map(event => event.input.code),
    ['throw new Error("first failure");', 'throw new Error("nested rewrite");', 'return "finished";'].map(code => prelude + code));
});

test("retry refuses effects and invalid edits without running the script again", async t => {
  const source = 'await tools.retry_fixture_effect({}); throw new Error("same same");';
  const { session, faux, events, effects } = await fixture(t, [
    call("codemode", { code: source }, "original"),
    call("codemode_retry", { attempt: 1, edits: [] }, "refused"),
    call("codemode_retry", { attempt: 1, edits: [{ oldText: "missing", newText: "x" }], allowReplay: true }, "missing"),
    call("codemode_retry", { attempt: 1, edits: [{ oldText: "same", newText: "x" }], allowReplay: true }, "ambiguous"),
  ]);
  if (!session.getCallableToolNames().includes("codemode")) return t.skip("Pi cannot call codemode from an extension");
  await session.prompt("Try to repair the script.");
  const results = session.messages.filter(message => message.role === "toolResult");
  assert.deepEqual(results.map(result => result.isError), [true, true, true, true]);
  assert.match(output(results[1]), /retry_fixture_effect \(ok\).*allowReplay/);
  assert.match(output(results[2]), /exactly once/);
  assert.match(output(results[3]), /exactly once/);
  assert.equal(effects(), 1);
  assert.equal(events.filter(event => event.name === "codemode").length, 1);

  faux.setResponses([
    call("codemode_retry", {
      attempt: 1,
      edits: [{ oldText: 'throw new Error("same same");', newText: 'return "repaired";' }],
      allowReplay: true,
    }, "approved"),
    ai.fauxAssistantMessage("Done."),
  ]);
  await session.prompt("Repair the failure and rerun it from the beginning.");
  const replay = session.messages.find(message => message.role === "toolResult" && message.toolCallId === "approved");
  assert.equal(replay.isError, false);
  assert.match(output(replay), /repaired/);
  assert.equal(effects(), 2);
});

test("retry numbers survive reload and select the exact failure on another branch", async t => {
  const { session, faux, events } = await fixture(t, [
    call("codemode", { code: 'store("branch", "base");' }, "base"),
  ]);
  if (!session.getCallableToolNames().includes("codemode")) return t.skip("Pi cannot call codemode from an extension");
  await session.prompt("Make a common ancestor.");
  const ancestor = session.sessionManager.getLeafId();
  faux.setResponses([
    call("codemode", { code: 'store("branch", "old");' }, "old-store"),
    call("codemode", { code: 'return "old source on " + load("branch") + fail();' }, "duplicate-provider-id"),
    ai.fauxAssistantMessage("Done."),
  ]);
  await session.prompt("Run the old branch.");
  const old = session.sessionManager.getEntries().find(entry => entry.type === "message"
    && entry.message.role === "toolResult" && entry.message.toolCallId === "duplicate-provider-id");
  assert.match(output(old.message), /Retry #1 available/);
  session.sessionManager.appendLabelChange(old.id, "old branch");
  assert.equal((await session.navigateTree(ancestor)).cancelled, false);
  await session.reload();
  assert.ok(!session.sessionManager.getBranch().some(entry => entry.id === old.id));

  faux.setResponses([
    call("codemode", { code: 'store("branch", "current");' }, "current-store"),
    ai.fauxAssistantMessage([
      ai.fauxToolCall("codemode", { code: 'return "wrong source on " + load("branch") + fail();' }, { id: "duplicate-provider-id" }),
      ai.fauxToolCall("codemode", { code: 'throw new Error("parallel");' }, { id: "parallel" }),
    ], { stopReason: "toolUse" }),
    call("codemode_retry", { attempt: 9, edits: [] }, "unknown"),
    call("codemode_retry", { attempt: 1, edits: [{ oldText: " + fail()", newText: "" }] }, "cross-branch"),
    ai.fauxAssistantMessage("Done."),
  ]);
  await session.prompt("Retry the old branch here.");
  const results = session.messages.filter(message => message.role === "toolResult");
  const currentFailures = results.filter(result => ["duplicate-provider-id", "parallel"].includes(result.toolCallId));
  assert.deepEqual(currentFailures.map(result => output(result).match(/Retry #(\d+) available/)?.[1]).sort(), ["2", "3"]);
  const missing = results.find(result => result.toolCallId === "unknown");
  assert.equal(missing.isError, true);
  assert.match(output(missing), /Retry #9.*No script ran/);
  const retried = results.find(result => result.toolCallId === "cross-branch");
  assert.equal(retried.isError, false);
  assert.match(output(retried), /another branch \("old branch"\)/);
  assert.match(output(retried), /old source on current/);
  assert.ok(!session.sessionManager.getBranch().some(entry => entry.id === old.id));
  const scripts = events.filter(event => event.name === "codemode");
  assert.equal(scripts.length, 7);
  assert.equal(scripts.at(-1).input.code, 'return "old source on " + load("branch");');
});
