import { test, expect } from "bun:test";
import { copyFileSync, cpSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { getAgentDir } from "@earendil-works/pi-coding-agent";
import { AgentManager, getAgentDefinition } from "../core.ts";
import { jsonl, sourceRpc, until } from "./source-runtime.ts";
import { providerCallsFile } from "./held-tool-extension.ts";

// The faux provider checks which guidance reaches roots and workers; it does
// not establish whether the model follows the guidance.
const sourceTest = test.skipIf(!process.env.PI_TEST_CORE_TSCONFIG);
const root = resolve(import.meta.dir, "../../..");
const read = (path: string) => readFileSync(path, "utf8");
const roles = ["coordination", "integration", "strategist", "builder", "qa", "designer", "parent", "luna", "archivist"];
const copy = (source: string, destination: string) => {
  copyFileSync(source, destination);
  expect(read(destination)).toBe(read(source));
};

sourceTest("roots and workers receive their respective policies and only the selected handoff", async () => {
  const agentDir = getAgentDir();
  const templates = join(agentDir, "pi-codex-subagents/agents");
  const sharedDir = join(process.env.HOME!, ".agents");
  mkdirSync(templates, { recursive: true });
  mkdirSync(sharedDir, { recursive: true });
  copy(join(root, "config/pi-agent/AGENTS.md"), join(agentDir, "AGENTS.md"));
  copy(join(root, "config/pi-agent/ROOT.md"), join(agentDir, "ROOT.md"));
  copy(join(root, "config/agents/shared-agents.md"), join(sharedDir, "shared.md"));
  cpSync(join(root, "skills"), join(sharedDir, "skills"), { recursive: true });
  const templateSource = join(root, "config/pi-agent/pi-codex-subagents/agents");
  for (const file of readdirSync(templateSource)) copy(join(templateSource, file), join(templates, file));
  expect(getAgentDefinition("executive")).toBeUndefined();
  for (const role of ["builder", "qa", "integration", "coordination", "designer", "archivist", "parent"]) {
    expect(getAgentDefinition(role)?.questions).toBeTruthy();
  }
  const includes = join(root, "config/pi-agent/pi-extensions/pi-instruction-includes.ts");
  writeFileSync(join(agentDir, "settings.json"), JSON.stringify({
    packages: [join(root, "tools/pi-codex-subagents")], extensions: [includes],
  }));
  const roleFile = join(agentDir, "pi-codex-subagents/SYSTEM.md");
  const userRole = "USER_OWNED_ROLE_CONTEXT\n@role-extra.md\n";
  writeFileSync(roleFile, userRole);
  writeFileSync(join(agentDir, "pi-codex-subagents/role-extra.md"), "USER_NESTED_ROLE_INCLUDE\n");
  const cwd = join(process.env.PI_TEST_OWNED_ROOT!, "consumer");
  mkdirSync(cwd);
  writeFileSync(join(cwd, "AGENTS.md"), "USER_PROJECT_CONTEXT\n");
  const commonPath = join(sharedDir, "skills/delegation/SKILL.md");
  const common = read(commonPath).trim();
  const agentsRoute = read(join(agentDir, "AGENTS.md")).trim();
  const rootRoute = read(join(agentDir, "ROOT.md")).trim();
  const shared = read(join(sharedDir, "shared.md")).trim();
  const workerRules = read(join(root, "config/pi-agent/pi-extensions/worker.md")).trim();
  expect(agentsRoute).not.toContain("~/.agents/skills/delegation/SKILL.md");
  const roleSources = [
    { name: "coordination", marker: "COORDINATION_ROLE_VARIATION" },
    { name: "integration", marker: "INTEGRATION_ROLE_VARIATION" },
  ].map(({ name, marker }) => {
    const path = join(templates, `${name}.md`);
    const body = getAgentDefinition(name)!.prompt!;
    return { name, path, body, marker };
  });
  const manager = new AgentManager({ modelResponseTimeoutMs: 20000 });
  const parentSessionId = "coordination-delivery";
  const rootFile = join(cwd, "root.jsonl");
  const peer = sourceRpc(cwd, rootFile, false, [], {
    PI_TEST_CAPTURE_CONTEXT: "1", PI_SUBAGENT_ID: "",
  });
  const checkSharedRoute = (prompt: string) => {
    expect(prompt).toContain(agentsRoute);
    expect(prompt).toContain(shared);
    expect(prompt).toContain("USER_PROJECT_CONTEXT");
    expect(prompt).toContain("<name>delegation</name>");
    expect(prompt).toContain(commonPath);
    expect(prompt).not.toContain(common);
    for (const { body, marker } of roleSources) {
      expect(prompt).not.toContain(body);
      expect(prompt).not.toContain(marker);
    }
  };
  const previousCapture = process.env.PI_TEST_CAPTURE_CONTEXT;
  process.env.PI_TEST_CAPTURE_CONTEXT = "1";
  try {
    await peer.request({ type: "prompt", message: "Inspect the assigned outcome." });
    await until(() => peer.records.filter(record => record.type === "agent_settled").length === 1,
      "configured root captures direct-task context");
    const firstRoot = jsonl(providerCallsFile(rootFile))[0];
    checkSharedRoute(firstRoot.systemPrompt);
    expect(firstRoot.systemPrompt).toContain(rootRoute);
    expect(firstRoot.systemPrompt).not.toContain("USER_OWNED_ROLE_CONTEXT");
    expect(firstRoot.systemPrompt).not.toContain(workerRules);

    // Authority-only changes must not turn a read route into an automatic include.
    const commonMarker = "COMMON_AUTHORITY_VARIATION";
    writeFileSync(commonPath, `${common}\n\n${commonMarker}\n`);
    for (const { path, marker } of roleSources) {
      writeFileSync(path, `${read(path).trim()}\n\n${marker}\n`);
    }
    await peer.request({ type: "prompt", message: "Inspect the assigned outcome." });
    await until(() => peer.records.filter(record => record.type === "agent_settled").length === 2,
      "root keeps guidance on demand after authorities change");
    const nextRoot = jsonl(providerCallsFile(rootFile))[1];
    checkSharedRoute(nextRoot.systemPrompt);
    expect(nextRoot.systemPrompt).not.toContain(commonMarker);

    // Exercise the shared read route without attributing a loading decision to the faux provider.
    await peer.request({ type: "prompt", message: `invoke-tool:${JSON.stringify({ name: "read", args: { path: commonPath } })}` });
    await until(() => peer.records.filter(record => record.type === "agent_settled").length === 3,
      "native read reaches delegation");
    const last = jsonl(providerCallsFile(rootFile)).at(-1);
    const results = last.messages.filter((message: any) => message.role === "toolResult" && message.toolName === "read");
    const text = results.flatMap((message: any) => message.content)
      .filter((part: any) => part.type === "text").map((part: any) => part.text).join("\n");
    expect(text).toContain(read(commonPath).trim());
    expect(text).toContain(commonMarker);
    expect(last.systemPrompt).not.toContain(commonMarker);

    for (const selection of [...roles, undefined]) {
      const task = selection ?? "omitted";
      await manager.spawnAgent({ task_name: task, agent_type: selection, message: "Inspect the assigned outcome.", cwd,
        projectTrusted: false, parentSessionId, inheritedProvider: "faux", inheritedModelId: "faux-1", inheritedThinking: "medium" });
      await until(() => manager.getAgentInfo(task, parentSessionId).status === "completed", `${task} child completes`);
      const info = manager.getAgentInfo(task, parentSessionId);
      const calls = jsonl(providerCallsFile(info.sessionFile));
      expect(calls).toHaveLength(1);
      const call = calls[0];
      checkSharedRoute(call.systemPrompt);
      expect(call.systemPrompt).toContain("USER_OWNED_ROLE_CONTEXT");
      expect(call.systemPrompt).toContain("USER_NESTED_ROLE_INCLUDE");
      expect(call.systemPrompt).not.toContain(rootRoute);
      expect(call.systemPrompt).not.toContain(commonMarker);
      expect(call.systemPrompt.split(workerRules)).toHaveLength(2);
      const definition = selection ? getAgentDefinition(selection)! : undefined;
      const assignment = "Inspect the assigned outcome.";
      const handoff = definition?.questions
        ? [`Assignment:\n${assignment}`, `Role questions:\n${definition.questions}`, definition.prompt]
        : [definition?.prompt, assignment];
      expect(call.text).toBe(handoff.filter(Boolean).join("\n\n"));
      for (const { name, marker } of roleSources) {
        expect(call.text.includes(marker)).toBe(selection === name);
      }
      expect(call.text).not.toContain(commonMarker);
      expect(call.tools).toContain("spawn_agent");
      expect(read(roleFile)).toBe(userRole);
      expect(read(join(cwd, "AGENTS.md"))).toBe("USER_PROJECT_CONTEXT\n");
      expect(info.thinking).toBe(definition?.thinking ?? "medium");
      expect(info.model).toBe(definition?.provider && definition.model ? `${definition.provider}:${definition.model}` : "faux:faux-1");
    }

    // Exercise the named roles through a real peer handoff. The faux provider
    // scripts the finding, so this tests delivery and retained context, not QA judgment.
    const spawn = (task_name: string, agent_type: string, message: string) =>
      manager.spawnAgent({ task_name, agent_type, message, cwd, projectTrusted: false,
        parentSessionId, inheritedProvider: "faux", inheritedModelId: "faux-1", inheritedThinking: "medium" });
    const repairAssignment = "Own the component repair and return the candidate to verify.";
    await spawn("repair", "builder", `${repairAssignment}\nfixture-return-handoff-candidate`);
    const result = await manager.waitAgent(parentSessionId, ["repair"]);
    const candidate = result.event?.finalResponse;
    expect(candidate).toBe("demo-revision-17");
    const repair = manager.getAgentInfo("repair", parentSessionId);
    const finding = `${candidate}: run demo inspect; expected queued, observed delivered.`;
    await spawn("verify", "qa", `Independently verify ${candidate} against the consumer contract.\n`
      + `invoke-tool:${JSON.stringify({ name: "peer_send", args: { target: repair.id, message: finding } })}`);
    const verify = manager.getAgentInfo("verify", parentSessionId);
    await until(() => manager.getAgentInfo("verify", parentSessionId).status === "completed", "QA returns evidence");
    await until(() => jsonl(providerCallsFile(repair.sessionFile)).length > 1, "original builder receives peer evidence");
    const repairFollowUp = jsonl(providerCallsFile(repair.sessionFile)).at(-1)!;
    expect(JSON.stringify(repairFollowUp.messages)).toContain(repairAssignment);
    expect(JSON.stringify(repairFollowUp.messages)).toContain(finding);
    expect(repairFollowUp.text).not.toContain(getAgentDefinition("qa")!.questions!);
    expect(jsonl(providerCallsFile(verify.sessionFile))[0].text).toContain(getAgentDefinition("qa")!.questions!);
    expect(manager.getAgentInfo("repair", parentSessionId).id).toBe(repair.id);
  } finally {
    if (previousCapture === undefined) delete process.env.PI_TEST_CAPTURE_CONTEXT;
    else process.env.PI_TEST_CAPTURE_CONTEXT = previousCapture;
    await peer.close();
    await manager.shutdown();
  }
}, 60000);
