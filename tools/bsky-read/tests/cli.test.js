import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmod, copyFile, mkdir, mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { parseOptions } from "../src/cli.ts";

for (const [args, expected] of [
  [[], { command: "help" }],
  [["--help"], { command: "help" }],
  [["posts", "-h"], { command: "help", topic: "posts" }],
  [["login", "--help"], { command: "help", topic: "login" }],
  [["login"], { command: "login" }],
  [["posts"], { command: "read", source: "posts", terms: [], output: "text", mediaOnly: false, author: undefined, limit: undefined }],
  [["posts", "--author", "did:plc:writer", "--limit", "20", "--json"], { command: "read", source: "posts", terms: [], output: "json", mediaOnly: false, author: "did:plc:writer", limit: 20 }],
  [["posts", "--since", "2024-02-29", "--json"], { command: "read", source: "posts", terms: [], output: "json", mediaOnly: false, author: undefined, limit: undefined, sinceMs: Date.UTC(2024, 1, 29) }],
  [["posts", "--since", "1970-01-01"], { command: "read", source: "posts", terms: [], output: "text", mediaOnly: false, author: undefined, limit: undefined, sinceMs: 0 }],
  [["likes", "--author", "@writer.example", "higher education", "AI", "--gallery", "--limit", "1"], { command: "read", source: "likes", terms: ["higher education", "AI"], output: "gallery", mediaOnly: true, author: "writer.example", limit: 1 }],
  [["likes", "--media-only", "--json", "--", "--gallery"], { command: "read", source: "likes", terms: ["--gallery"], output: "json", mediaOnly: true, author: undefined, limit: undefined }],
]) {
  test(`parse ${JSON.stringify(args)}`, () => assert.deepEqual(parseOptions(args), expected));
}

for (const args of [
  ["--posts"], ["education"], ["login", "surprise"], ["likes", "--profile", "writer.example"],
  ["likes", "--gallery", "--json"], ["posts", "--limit", "0"], ["likes", "--limit", "1e2"],
  ["likes", "--limit", "9007199254740992"], ["posts", "--author", "@"], ["posts", "--author"],
  ["posts", "--author", "writer example"], ["posts", "  "],
  ["likes", "--since", "2026-10-01"], ["posts", "--since"], ["posts", "--since", "2026-02-29"],
  ["posts", "--since", "2026-10-01T00:00:00Z"], ["posts", "--since", "2026-10-1"],
]) {
  test(`reject ${JSON.stringify(args)}`, () => assert.throws(() => parseOptions(args)));
}

const sourceWrapper = new URL("../../../bin/bsky-read", import.meta.url);
const wrapperPath = fileURLToPath(sourceWrapper);

test("bare and scoped help work through the wrapper without dependencies or state", async () => {
  const root = await mkdtemp(join(tmpdir(), "bsky-read-cli-"));
  try {
    const bin = join(root, "bin");
    const src = join(root, "tools", "bsky-read", "src");
    const home = join(root, "home");
    await Promise.all([mkdir(bin), mkdir(src, { recursive: true }), mkdir(home)]);
    const wrapper = join(bin, "bsky-read");
    await copyFile(sourceWrapper, wrapper);
    await chmod(wrapper, 0o755);
    await copyFile(new URL("../src/cli.ts", import.meta.url), join(src, "cli.ts"));
    const env = { ...process.env, HOME: home, XDG_STATE_HOME: join(home, "state") };
    for (const [args, expected] of [
      [[], /Commands:\n  posts/], [["--help"], /Commands:\n  posts/],
      [["posts", "--help"], /--since YYYY-MM-DD.*midnight UTC/],
      [["likes", "--help"], /--author HANDLE\|DID/], [["login", "-h"], /read-only access/],
    ]) {
      const result = spawnSync(wrapper, args, { env, encoding: "utf8", timeout: 10_000 });
      assert.equal(result.status, 0, result.stderr);
      assert.match(result.stdout, expected);
      if (args[0] === "likes") assert.doesNotMatch(result.stdout, /--since/);
      assert.equal(result.stderr, "");
    }
    const invalid = spawnSync(wrapper, ["posts", "--json", "--gallery"], { env, encoding: "utf8", timeout: 10_000 });
    assert.equal(invalid.status, 1);
    assert.equal(invalid.stdout, "");
    assert.equal(invalid.stderr, "--gallery cannot be combined with --json.\nSee bsky-read --help for usage.\n");
    assert.deepEqual(await readdir(home), []);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test("posts --since filters a JSON export through the wrapper", () => {
  const preload = new URL("./fixtures/public-feed.mjs", import.meta.url).href;
  const result = spawnSync(wrapperPath, ["posts", "--since", "2026-10-01", "--json"], {
    env: { ...process.env, NODE_OPTIONS: `--import=${preload}`, BSKY_FIXTURE_LATER_ERROR: "yes" }, encoding: "utf8", timeout: 10_000,
  });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(result.stdout.trim().split("\n").map(line => JSON.parse(line).text), ["A drawing"]);
});

test("gallery and JSON select the same media; a failed scan does not open a gallery", () => {
  const preload = new URL("./fixtures/public-feed.mjs", import.meta.url).href;
  const run = (args, fixture = {}) => spawnSync(wrapperPath, ["posts", "draw", ...args], {
    env: { ...process.env, NODE_OPTIONS: `--import=${preload}`, ...fixture },
    encoding: "utf8", timeout: 10_000,
  });
  const exported = run(["--media-only", "--json"]);
  assert.equal(exported.status, 0, exported.stderr);
  const json = JSON.parse(exported.stdout);
  assert.equal(json.text, "A drawing");
  assert.equal(json.hasMedia, true);

  const gallery = run(["--gallery"], { BSKY_FIXTURE_OPEN_GALLERY: "yes" });
  assert.equal(gallery.status, 0, gallery.stderr);
  assert.equal(gallery.stdout, "");
  const cards = JSON.parse(gallery.stderr.match(/^Gallery payload: (.+)$/m)[1]);
  assert.equal(cards.length, 1);
  const [{ embed, ...card }] = cards;
  assert.deepEqual(card, json);
  assert.equal(embed.images[0].alt, "A blue square");

  const failedGallery = run(["--gallery"], { BSKY_FIXTURE_LATER_ERROR: "yes" });
  assert.equal(failedGallery.status, 1);
  assert.equal(failedGallery.stdout, "");
  assert.match(failedGallery.stderr, /Could not finish reading posts:/);
  assert.doesNotMatch(failedGallery.stderr, /Gallery payload:|already printed/);

  const partialExport = run(["--media-only", "--json"], { BSKY_FIXTURE_LATER_ERROR: "yes" });
  assert.equal(partialExport.status, 1);
  assert.deepEqual(JSON.parse(partialExport.stdout), json);
  assert.match(partialExport.stderr, /Results already printed are partial/);
});

test("likes output never launches authorization; login requires an interactive terminal", async () => {
  const root = await mkdtemp(join(tmpdir(), "bsky-read-auth-"));
  try {
    const env = { ...process.env, HOME: root, XDG_STATE_HOME: join(root, "state") };
    for (const [args, message] of [
      [["likes", "--json"], "Likes require authorization. Run bsky-read login in your terminal."],
      [["likes", "--gallery"], "Likes require authorization. Run bsky-read login in your terminal."],
      [["login"], "Run bsky-read login in an interactive terminal."],
    ]) {
      const result = spawnSync(wrapperPath, args, { env, input: "", encoding: "utf8", timeout: 10_000 });
      assert.equal(result.status, 1, result.stderr);
      assert.equal(result.stdout, "");
      assert.equal(result.stderr, `${message}\n`);
    }
    assert.deepEqual(await readdir(root), []);
    const state = join(env.XDG_STATE_HOME, "bsky-read");
    await mkdir(state, { recursive: true });
    await writeFile(join(state, "oauth.json"), JSON.stringify({
      states: {}, sessions: { "did:plc:fixture": { tokenSet: { scope: "atproto" } } },
    }));
    const incomplete = spawnSync(wrapperPath, ["likes", "--json"], { env, input: "", encoding: "utf8", timeout: 10_000 });
    assert.equal(incomplete.status, 1);
    assert.equal(incomplete.stdout, "");
    assert.equal(incomplete.stderr, "Likes require authorization. Run bsky-read login in your terminal.\n");
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
