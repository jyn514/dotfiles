import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const packageDir = process.env.PI_PACKAGE_DIR ?? "/opt/agent-pi/src/packages/coding-agent";
const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
const sdk = await import(pathToFileURL(resolve(packageDir, manifest.exports["."].import)).href);
const source = path => fileURLToPath(new URL(`../../${path}`, import.meta.url));

test("session history and goal summaries are visible without declaring the tools", async t => {
  const cwd = await mkdtemp(join(tmpdir(), "pi-deferred-tools-"));
  t.after(() => rm(cwd, { force: true, recursive: true }));
  for (const [key, value] of Object.entries({
    PI_SESSION_SEARCH_ROOT: join(cwd, "sessions"),
    PI_SESSION_SEARCH_CODEX_ROOT: join(cwd, "no-codex-sessions"),
  })) {
    const original = process.env[key];
    t.after(() => {
      if (original === undefined) delete process.env[key];
      else process.env[key] = original;
    });
    process.env[key] = value;
  }
  const history = sdk.SessionManager.create(cwd, join(cwd, "sessions", "--fixture--"));
  history.appendMessage({ role: "user", content: "Deferred tool fixture", timestamp: Date.now() });
  history.ensurePersisted();
  const agentDir = join(cwd, "agent");
  const settingsManager = sdk.SettingsManager.inMemory({ defaultTools: ["+codemode"], cacheWarming: "off" });
  const resourceLoader = new sdk.DefaultResourceLoader({
    cwd, agentDir, settingsManager,
    noContextFiles: true, noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true,
    additionalExtensionPaths: [
      source("config/pi-agent/pi-extensions/session-tools.ts"),
      source("tools/pi-codex-goal/extensions/index.ts"),
    ],
    extensionFactories: [sdk.createCodemodeExtension({ models: false })],
  });
  await resourceLoader.reload();
  const modelRuntime = await sdk.ModelRuntime.create({ authPath: join(agentDir, "auth.json"), modelsPath: null,
    modelsStorePath: join(agentDir, "models-cache.json"), allowModelNetwork: false, refreshOnCreate: false });
  const model = modelRuntime.getModels()[0];
  assert.ok(model);
  const { session, extensionsResult } = await sdk.createAgentSession({
    cwd, agentDir, settingsManager, resourceLoader, modelRuntime, model,
    sessionManager: sdk.SessionManager.inMemory(cwd),
  });
  t.after(() => session.dispose());
  assert.deepEqual(extensionsResult.errors, []);
  const codemode = session.state.tools.find(tool => tool.name === "codemode");
  assert.ok(codemode);
  const summaries = {
    search_sessions: "Find prior Pi and Codex sessions matching a query.",
    read_session: "Read prior Pi or Codex history by file or session ID; list versions when a Codex ID is ambiguous.",
    get_goal: "Inspect the current goal, status, token budget, tokens used, and active elapsed time.",
    create_goal: "Start tracking a long-running goal when explicitly requested.",
    update_goal: "Complete, block, reactivate, or annotate a paused goal.",
  };
  const names = Object.keys(summaries);
  const onDemand = session.systemPrompt.match(/<tools_on_demand>\n([\s\S]*?)\n<\/tools_on_demand>/)?.[1];
  assert.ok(onDemand, "the default prompt lists on-demand tools");
  assert.match(onDemand, /describeTool\(name\)/);
  for (const [name, summary] of Object.entries(summaries)) {
    assert.ok(!session.state.tools.some(tool => tool.name === name), `${name} is not declared to the model`);
    assert.ok(!codemode.description.includes(name), `${name} is not advertised inline`);
    assert.ok(onDemand.split("\n").includes(`- ${name}: ${summary}`), `${name} has a one-line summary`);
  }
  const code = `
for (const name of ${JSON.stringify(names)}) {
  const hit = (await searchTools(name, { limit: 1 }))[0];
  if (hit?.name !== name || !(await describeTool(name))?.includes("args:")) {
    throw new Error("Missing on-demand description for " + name);
  }
}
const hits = await tools.search_sessions({ query: "Deferred tool fixture" });
const transcript = await tools.read_session({ sessionFile: ${JSON.stringify(history.getSessionFile())}, maxMessages: 1 });
if (!hits.includes("Deferred tool fixture") || !transcript.includes("Deferred tool fixture")) throw new Error("Missing history");
await tools.create_goal({ objective: "Verify deferred execution" });
const active = JSON.parse(await tools.get_goal({})).goal;
if (active?.status !== "active") throw new Error("Missing active goal");
await tools.update_goal({ status: "complete" });
return JSON.parse(await tools.get_goal({})).goal;`;
  session.sessionManager.appendMessage({
    role: "assistant", content: [{ type: "toolCall", id: "deferred-check", name: "codemode", arguments: { code } }],
    api: model.api, provider: model.provider, model: model.id, stopReason: "toolUse", timestamp: Date.now(),
    usage: { input: 20, output: 1, cacheRead: 0, cacheWrite: 0, totalTokens: 21,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
  });
  session.refreshContext();
  const result = await codemode.execute("deferred-check", { code }, new AbortController().signal);
  const output = result.content.map(block => block.text).join("\n");
  assert.match(output, /Script completed/);
  assert.match(output, /"status":\s*"complete"/);
  assert.match(output, /Verify deferred execution/);
});
