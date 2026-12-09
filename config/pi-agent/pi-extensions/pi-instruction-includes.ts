import { readFile, realpath, stat } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

type ContextFile = { path: string; content: string };

const decoder = new TextDecoder("utf-8", { fatal: true });
const workerPath = fileURLToPath(new URL("./worker.md", import.meta.url));

async function readUtf8(path: string): Promise<string> {
  const metadata = await stat(path);
  if (!metadata.isFile()) throw new Error(`instruction include is not a file: ${path}`);

  // Files can change without changing size or mtime; reread on every expansion.
  try {
    return decoder.decode(await readFile(path));
  } catch (error) {
    throw new Error(`instruction include is not valid UTF-8: ${path}`, { cause: error });
  }
}

function includesIn(content: string): string[] {
  const includes: string[] = [];
  let fence: string | undefined;

  for (const line of content.split(/\r?\n/)) {
    const opening = line.match(/^\s*(`{3,}|~{3,})/);
    if (opening) {
      const marker = opening[1][0];
      if (!fence) fence = marker;
      else if (fence === marker) fence = undefined;
      continue;
    }
    if (fence) continue;

    const directive = line.match(/^\s*@([^\s].*?)\s*$/);
    if (directive) includes.push(directive[1]);
  }
  return includes;
}

async function expandFile(
  path: string,
  stack: string[],
): Promise<string> {
  let canonical: string;
  try {
    canonical = await realpath(path);
  } catch (error) {
    throw new Error(`instruction include does not exist: ${path}`, { cause: error });
  }

  const cycleAt = stack.indexOf(canonical);
  if (cycleAt !== -1) {
    throw new Error(`instruction include cycle: ${[...stack.slice(cycleAt), canonical].join(" -> ")}`);
  }

  const content = await readUtf8(canonical);
  const children: string[] = [];
  for (const include of includesIn(content)) {
    const target = include.startsWith("~/")
      ? resolve(homedir(), include.slice(2))
      : resolve(dirname(canonical), include);
    children.push(await expandFile(target, [...stack, canonical]));
  }

  return [`<!-- instruction include: ${canonical} -->`, content, ...children].join("\n\n");
}

export async function expandInstructionFile(path: string): Promise<string> {
  return expandFile(path, []);
}

export async function expandInstructionIncludes(
  contextFiles: ContextFile[],
  _cwd: string,
): Promise<string[]> {
  const expanded: string[] = [];

  for (const contextFile of contextFiles) {
    for (const include of includesIn(contextFile.content)) {
      const target = include.startsWith("~/")
        ? resolve(homedir(), include.slice(2))
        : resolve(dirname(contextFile.path), include);
      expanded.push(await expandFile(target, []));
    }
  }
  return expanded;
}

/** Read the bundle's current ROOT and include inputs for a turn or checkpoint.
 * The caller supplies base context files. Read/include failures propagate before
 * generation; managed children omit ROOT using the same rule as normal turns.
 */
export async function prepareInstructionContext(baseFiles: ContextFile[], cwd: string) {
  const rootPath = resolve(getAgentDir(), "ROOT.md");
  const contextFiles = baseFiles.filter((file) => resolve(file.path) !== rootPath);
  if (!process.env.PI_SUBAGENT_ID) {
    try {
      contextFiles.push({ path: rootPath, content: await readUtf8(rootPath) });
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
  }
  const expanded = await expandInstructionIncludes(contextFiles, cwd);
  if (process.env.PI_SUBAGENT_ID) expanded.push(await expandInstructionFile(workerPath));
  return { contextFiles, rootPath, expanded };
}

export default function instructionIncludes(pi: ExtensionAPI) {
  pi.on("before_agent_start", async (event) => {
    const { contextFiles, expanded } = await prepareInstructionContext(event.systemPromptOptions.contextFiles, event.systemPromptOptions.cwd);
    event.systemPromptOptions.contextFiles = contextFiles;
    if (expanded.length === 0) {
      delete event.systemPromptOptions.sections.instruction_includes;
      return;
    }

    event.systemPromptOptions.sections.instruction_includes =
      `## Expanded instruction includes\n\n${expanded.join("\n\n")}`;
  });
}
