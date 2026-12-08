import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import { stripVTControlCharacters } from "node:util";

const packageDir = process.env.PI_PACKAGE_DIR || "/opt/agent-pi/src/packages/coding-agent";
const manifest = JSON.parse(await readFile(join(packageDir, "package.json"), "utf8"));
const { DefaultResourceLoader, SessionManager, SettingsManager } =
  await import(pathToFileURL(resolve(packageDir, manifest.exports["."].import)).href);
const extensionPath = fileURLToPath(new URL("../../config/pi-agent/pi-extensions/tree-map.ts", import.meta.url));

async function openMap(t, manager) {
  const cwd = await mkdtemp(join(tmpdir(), "pi-tree-map-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const loader = new DefaultResourceLoader({
    cwd, agentDir: cwd, settingsManager: SettingsManager.inMemory(),
    noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true,
    additionalExtensionPaths: [extensionPath],
  });
  await loader.reload();
  assert.deepEqual(loader.getExtensions().errors, []);
  const extension = loader.getExtensions().extensions.find(({ path }) => path === extensionPath);
  assert.ok(extension, "installed Pi loaded the extension");
  const ready = Promise.withResolvers();
  const jumps = [];
  const selectKeys = { up: "\x1b[A", down: "\x1b[B", confirm: "\r", cancel: "\x1b" };
  const keys = {
    getKeys: (action) => [action.split(".").at(-1)],
    matches: (input, action) => input === selectKeys[action.split(".").at(-1)],
  };
  const run = extension.commands.get("tree-map").handler("", {
    mode: "tui", sessionManager: manager,
    async navigateTree(id, options) { jumps.push({ id, options }); return { cancelled: false }; },
    ui: {
      custom(factory, options) {
        assert.equal(options.overlay, true);
        return new Promise((done) => {
          ready.resolve(factory({ terminal: { rows: 24 }, requestRender() {} }, { fg: (_color, text) => text }, keys, done));
        });
      },
    },
  });
  const component = await Promise.race([ready.promise, run.then(() => assert.fail("tree map did not open"))]);
  return { frame: (width = 68) => component.render(width).join("\n"), press: (key) => component.handleInput(key), run, jumps };
}

const prompt = (manager, content) => manager.appendMessage({ role: "user", content, timestamp: Date.now() });

test("siblings share graph rows, and Left crosses to the shorter adjacent branch", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "Fix startup?");
  for (let i = 0; i < 10; i++) prompt(manager, `Drop the cache, step ${i}`);
  manager.branch(fork);
  const migration = prompt(manager, "Try a migration instead");
  manager.branch(fork);
  for (let i = 0; i < 10; i++) prompt(manager, `Keep the cache format, step ${i} 例🌿`);
  const map = await openMap(t, manager);
  assert.match(map.frame(), /┌─────┼─────┐/);
  assert.match(map.frame(), /○ {5}○ {5}○/, "all three attempts start on one row");
  assert.match(map.frame(), /\[◆\]/);
  assert.match(map.frame(), /Tab show 12 hidden/);

  map.press("\x1b[D");
  assert.match(map.frame(), /Try a migration instead/);
  assert.match(map.frame(), /You · Reopen in editor/);
  assert.match(map.frame(), /○ {4}\[○\] {4}○/);
  map.press("\x1b[C");
  assert.match(map.frame(), /Keep the cache format, step 9/, "Right returns to the original depth");
  map.press("\x1b[A");
  assert.match(map.frame(), /Keep the cache format, step 8/);
  map.press("\x1b[B");
  assert.match(map.frame(), /Keep the cache format, step 9/);
  map.press("\t");
  assert.match(map.frame(), /Session tree · expanded/);
  assert.doesNotMatch(map.frame(), /⋮/);
  map.press("\t");
  assert.match(map.frame(), /Tab show 12 hidden/);

  map.press("\x1b[D");
  assert.deepEqual(map.jumps, []);
  map.press("\r");
  await map.run;
  assert.deepEqual(map.jumps, [{ id: migration, options: { summarize: false } }]);
});

test("horizontal movement stays level when the neighboring branch forks again below", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "First fork");
  const left = prompt(manager, "Left sibling on this row");
  manager.branch(fork);
  const right = prompt(manager, "Right sibling on this row");
  prompt(manager, "Closer column, but a deeper row");
  manager.branch(right);
  prompt(manager, "Other child of the right sibling");
  manager.branch(left);
  const map = await openMap(t, manager);
  assert.match(map.frame(), /Left sibling on this row/);
  map.press("\x1b[C");
  assert.match(map.frame(), /Right sibling on this row/);
  map.press("\x1b[D");
  assert.match(map.frame(), /Left sibling on this row/);
  map.press("q");
  await map.run;
  assert.deepEqual(map.jumps, []);
});

test("Pi labels appear beside their fork nodes without displacing either branch", async (t) => {
  const manager = SessionManager.inMemory();
  const root = prompt(manager, "First prompt");
  const left = prompt(manager, "Left fork");
  prompt(manager, "First left choice");
  manager.branch(left);
  prompt(manager, "Second left choice");
  manager.branch(root);
  const right = prompt(manager, "Right fork");
  prompt(manager, "First right choice");
  manager.branch(right);
  const tip = prompt(manager, "Second right choice");
  manager.appendLabelChange(left, "移行 plan");
  manager.appendLabelChange(right, "Cache format alternatives");
  manager.appendLabelChange(tip, "Tip bookmark");
  const map = await openMap(t, manager);
  const forks = map.frame().split("\n").find((line) => line.includes("移行 plan"));
  assert.match(forks, /移行 plan  ○ {11}○  Cache format alternatives/);
  assert.match(map.frame(), /You · Current point · Tip bookmark/);
  assert.doesNotMatch(forks, /Tip bookmark/);

  const narrow = stripVTControlCharacters(map.frame(36));
  assert.match(narrow, /○  移行 pl… ○  Cache fo…/, "both narrow captions clip without overwriting either marker");
  assert.match(narrow, /┌──┴──┐ {5}┌──┴──┐/, "both connectors still align with their forks");
  map.press("\x1b");
  await map.run;
});

test("recorded directory switches are captioned even inside a collapsed stretch", async (t) => {
  const manager = SessionManager.inMemory();
  prompt(manager, "Start");
  manager.appendCustomMessageEntry("sandbox-handoff", "Incomplete notice", false, { currentDirectory: "/src/fake" });
  for (let i = 0; i < 4; i++) prompt(manager, `Before switch ${i}`);
  manager.appendCustomMessageEntry("sandbox-handoff", "Internal instructions for the model", false, {
    previousDirectory: "/src/dotfiles",
    currentDirectory: "/src/flower",
  });
  for (let i = 0; i < 6; i++) prompt(manager, `After switch ${i}`);
  const map = await openMap(t, manager);
  assert.match(map.frame(), /◇  cd → flower/);
  assert.doesNotMatch(map.frame(), /cd → fake/);
  assert.match(map.frame(), /⋮/, "ordinary messages on either side can still collapse");
  map.press("\x1b[H");
  for (let i = 0; i < 3; i++) map.press("j");
  assert.match(map.frame(), /Directory switch/);
  assert.match(map.frame(), /\/src\/dotfiles → \/src\/flower/);
  assert.doesNotMatch(map.frame(), /Internal instructions for the model/);
  map.press("q");
  await map.run;
  assert.deepEqual(map.jumps, []);
});

test("hjkl move the preview like the arrows, and q closes it without jumping", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "First fork");
  prompt(manager, "Left start");
  prompt(manager, "Left tip");
  manager.branch(fork);
  prompt(manager, "Right start");
  const current = prompt(manager, "Right tip");
  const map = await openMap(t, manager);
  assert.match(map.frame(), /Right tip/);
  for (const [key, preview] of [["k", /Right start/], ["h", /Left start/], ["j", /Left tip/], ["l", /Right tip/], ["h", /Left tip/]]) {
    map.press(key);
    assert.match(map.frame(), preview);
  }
  map.press("q");
  await map.run;
  assert.deepEqual(map.jumps, []);
  assert.equal(manager.getLeafId(), current);
});

test("Enter on a gap reveals only that stretch without jumping", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "First fork");
  for (let i = 0; i < 10; i++) prompt(manager, `Other message ${i}`);
  manager.branch(fork);
  const branch = Array.from({ length: 10 }, (_, i) => prompt(manager, `Active message ${i}`));
  const map = await openMap(t, manager);
  map.press("\x1b[A");
  map.press("\x1b[A");
  assert.match(map.frame(), /\[⋮\]/);
  assert.match(map.frame(), /6 hidden messages/);
  assert.match(map.frame(), /Enter expand/);

  map.press("\r");
  assert.deepEqual(map.jumps, []);
  assert.match(map.frame(), /Active message 2/);
  assert.match(map.frame(), /Tab show 6 hidden/, "the other branch stays collapsed");
  assert.match(map.frame(), /Enter jump/);
  map.press("\x1b[B");
  assert.match(map.frame(), /Active message 3/);
  map.press("\r");
  await map.run;
  assert.deepEqual(map.jumps, [{ id: branch[3], options: { summarize: false } }]);
});

test("paging follows the branch, Home previews the root, and End returns to the current point", async (t) => {
  const manager = SessionManager.inMemory();
  const root = prompt(manager, "First prompt of the session");
  prompt(manager, "Alternate branch");
  manager.branch(root);
  const chain = Array.from({ length: 40 }, (_, i) => prompt(manager, `Main branch, message ${i}`));
  manager.branch(chain[33]);
  const map = await openMap(t, manager);
  map.press("\t");
  assert.match(map.frame(), /Main branch, message 33\b/);
  map.press("\x1b[5~");
  assert.match(map.frame(), /Main branch, message 19\b/, "a page moves by the graph's 14 available rows");
  map.press("\x1b[6~");
  assert.match(map.frame(), /Main branch, message 33\b/);
  map.press("\x1b[H");
  assert.match(map.frame(), /First prompt of the session/);
  map.press("\x1b[6~");
  assert.match(map.frame(), /Main branch, message 12\b/, "paging down through the fork follows the active branch");
  map.press("\x1b[H");
  map.press("\x1b[D");
  assert.match(map.frame(), /Alternate branch/);
  map.press("\x1b[F");
  assert.match(map.frame(), /\[◆\]/);
  assert.match(map.frame(), /Main branch, message 33\b/, "End selects the current point, not the last stored message");
  assert.deepEqual(map.jumps, []);
  map.press("\x1b");
  await map.run;
  assert.equal(manager.getLeafId(), chain[33]);
});

test("straight runs fit on adjacent rows without losing the fork above them", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "First fork");
  prompt(manager, "Short branch");
  manager.branch(fork);
  for (let i = 0; i < 10; i++) prompt(manager, `Long branch, message ${i}`);
  const map = await openMap(t, manager);
  map.press("\t");
  const frame = map.frame();
  assert.match(frame, /┌──┴──┐/, "the first fork still fits when all ten messages are shown");
  assert.doesNotMatch(frame, /more ↑/);
  const graph = frame.split("\n").slice(2, 14);
  assert.equal(graph.filter((row) => row.includes("○")).length, 10);
  assert.equal(graph.at(-2).indexOf("○"), graph.at(-1).indexOf("◆"), "the final two nodes share a column");
  map.press("\x1b");
  await map.run;
});

test("narrow viewport pans with the cursor instead of stacking branches", async (t) => {
  const manager = SessionManager.inMemory();
  const fork = prompt(manager, "Find an approach");
  const targets = [];
  for (let i = 0; i < 12; i++) {
    manager.branch(fork);
    targets.push(prompt(manager, `Attempt ${i}`));
  }
  const map = await openMap(t, manager);
  assert.match(map.frame(38), /more ←/);
  assert.match(map.frame(38), /Attempt 11/);
  for (let i = 0; i < 11; i++) map.press("\x1b[D");
  assert.match(map.frame(38), /more →/);
  assert.match(map.frame(38), /\[○\] {4}○/);
  assert.match(map.frame(38), /Attempt 0\b/);
  map.press("\r");
  await map.run;
  assert.deepEqual(map.jumps, [{ id: targets[0], options: { summarize: false } }]);
});

test("trailing bookkeeping does not hide the current message, and Esc leaves it alone", async (t) => {
  const manager = SessionManager.inMemory();
  const message = prompt(manager, "Review the cache plan");
  const tail = manager.appendCustomEntry("fixture", {});
  const map = await openMap(t, manager);
  assert.match(map.frame(), /You · Current point/);
  assert.match(map.frame(), /Review the cache plan/);
  assert.doesNotMatch(map.frame(), /Session checkpoint/);
  map.press("\x1b");
  await map.run;
  assert.deepEqual(map.jumps, []);
  assert.equal(manager.getLeafId(), tail);

  manager.branch(message);
  const rewound = await openMap(t, manager);
  assert.match(rewound.frame(), /You · Current point/);
  assert.match(rewound.frame(), /Review the cache plan/);
  rewound.press("\r");
  await rewound.run;
  assert.deepEqual(rewound.jumps, []);
});
