import {
  defineTool,
  getAgentDir,
  loadSkills,
  truncateHead,
  type ExtensionAPI,
} from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { registerRoutedTool } from "../../../libexec/pi-tool-execution.ts";
import { validateSkillResult } from "./validate-skill-worker.ts";

export function createValidateSkillTool() {
  const agentDir = getAgentDir();
  return defineTool({
    name: "validate_skill",
    label: "Validate skill",
    description: "Check whether Pi can load a SKILL.md file. Returns loaded, name, and Pi's diagnostics. Text output is limited to 2000 lines or 50KB; full diagnostics remain in result details.",
    promptSnippet: "Check whether Pi can load a skill file",
    parameters: Type.Object({
      path: Type.String({ minLength: 1, description: "Path to SKILL.md, relative to the current working directory or absolute" }),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      return validateSkillResult(params, ctx.cwd, agentDir, { loadSkills, truncateHead });
    },
  });
}

export default function validateSkill(pi: ExtensionAPI): void {
  registerRoutedTool(pi, createValidateSkillTool(), {
    guest: {
      module: new URL("./validate-skill-worker.ts", import.meta.url).href,
      export: "validateSkillWorker",
    },
    sandboxDefault: "guest",
  });
}
