import { expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { heldToolFiles, providerCallsFile } from "./held-tool-extension.ts";
import { heldExtension, jsonl, productionIndex, sourceRpc, until } from "./source-runtime.ts";

const sourceTest = test.skipIf(!process.env.PI_TEST_CORE_TSCONFIG);

sourceTest("a root can steer only its own live workers without Pi-Link", async () => {
  const { getRunsDir, SUBAGENT_DIR } = await import("../core.ts");
  const cwd = mkdtempSync(join(process.env.PI_TEST_OWNED_ROOT!, "broadcast-"));
  const template = "source-broadcast";
  const templateFile = join(SUBAGENT_DIR, "agents", `${template}.md`);
  mkdirSync(join(SUBAGENT_DIR, "agents"), { recursive: true });
  writeFileSync(templateFile, `---\nname: ${template}\nextensions: ${heldExtension}, ${productionIndex}\n---\n`);
  const aFile = join(cwd, "a.jsonl");
  const bFile = join(cwd, "b.jsonl");
  const a = sourceRpc(cwd, aFile, false, [productionIndex]);
  const b = sourceRpc(cwd, bFile, false, [productionIndex]);
  const markers: string[] = [];
  async function tool(peer: typeof a, name: string, args: Record<string, unknown>) {
    await until(async () => !(await peer.request({ type: "get_state" })).isStreaming, `idle before ${name}`);
    const start = peer.records.length;
    await peer.request({ type: "prompt", message: `invoke-tool:${JSON.stringify({ name, args })}` });
    const result = () => peer.records.slice(start).find(event => event.type === "tool_execution_end" && event.toolName === name);
    await until(() => Boolean(result()), `${name} returns`);
    expect(result().isError, JSON.stringify(result().result)).not.toBe(true);
    return result().result;
  }
  async function worker(peer: typeof a, task_name: string) {
    const marker = join(cwd, task_name);
    markers.push(marker);
    await tool(peer, "spawn_agent", { task_name, agent_type: template, message: `hold-tool:${marker}` });
    await until(() => existsSync(heldToolFiles(marker).started), `${task_name} reaches its held tool`);
    const parentId = (await peer.request({ type: "get_state" })).sessionId;
    const info = (readdirSync(getRunsDir(), { recursive: true }) as string[])
      .filter(name => name.endsWith(".info.json"))
      .map(name => JSON.parse(readFileSync(join(getRunsDir(), name), "utf8")))
      .find(info => info.parentSessionId === parentId && info.taskName === task_name);
    expect(info).toBeDefined();
    return { marker, file: info.sessionFile as string };
  }
  const seenInProvider = (file: string, message: string) => jsonl(providerCallsFile(file))
    .some(call => call.text === message);
  try {
    const empty = await tool(a, "broadcast_subagents", { message: "Nobody is running" });
    expect(empty.details.outcomes).toEqual([]);
    expect(empty.content[0].text).toBe("No active subagents.");
    const own = [await worker(a, "one"), await worker(a, "two")];
    const foreign = await worker(b, "foreign");
    const message = "Stop inventory work; keep your local changes.";
    const result = await tool(a, "broadcast_subagents", { message });
    expect(result.details.outcomes).toEqual([
      { task_name: "/one", status: "queued" },
      { task_name: "/two", status: "queued" },
    ]);
    expect(result.content[0].text).toContain("does not establish that the worker read or acted");
    for (const { marker, file } of [...own, foreign]) {
      expect(seenInProvider(file, message)).toBe(false);
      const tools = jsonl(providerCallsFile(file))[0].tools;
      expect(tools).toContain("steer_subagent");
      expect(tools).not.toContain("broadcast_subagents");
      writeFileSync(heldToolFiles(marker).release, "finish held tool");
    }
    await until(() => own.every(({ file }) => seenInProvider(file, message)), "both owned workers read the correction after the tool boundary");
    await tool(a, "wait_agent", { until: "all" });
    await tool(b, "wait_agent", { until: "all" });
    expect(seenInProvider(foreign.file, message)).toBe(false);
    expect(seenInProvider(bFile, message)).toBe(false);
    const completed = await tool(a, "broadcast_subagents", { message: "Do not reopen" });
    expect(completed.details.outcomes).toEqual([]);
    expect(own.some(({ file }) => seenInProvider(file, "Do not reopen"))).toBe(false);
  } finally {
    for (const marker of markers) writeFileSync(heldToolFiles(marker).release, "cleanup");
    await Promise.all([a.close(), b.close()]);
    rmSync(templateFile, { force: true });
    rmSync(cwd, { force: true, recursive: true });
  }
}, 30000);
