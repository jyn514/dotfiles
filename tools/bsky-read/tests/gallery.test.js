import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

const source = await readFile(new URL("../assets/gallery.js", import.meta.url), "utf8");
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

// Exercise the shipped script with DOM fixtures, not a browser layout engine.
class Element {
  constructor(tagName) { this.tagName = tagName; this.children = []; }
  append(...children) { this.children.push(...children); }
}
async function render(posts, ok = true) {
  const summary = new Element("p");
  const container = new Element("main");
  const document = {
    createElement: tag => new Element(tag),
    querySelector: selector => ({ "#summary": summary, "#posts": container })[selector],
  };
  const fetch = async path => {
    assert.equal(path, "/posts.json");
    return { ok, status: 500, json: async () => posts };
  };
  await new AsyncFunction("fetch", "document", source)(fetch, document);
  return { summary, container };
}
const post = embed => ({
  url: "https://bsky.app/profile/did:example:author/post/1", text: "Own <text>",
  author: { did: "did:example:author", handle: "example.test" },
  createdAt: "2025-01-02T12:00:00Z", quotedText: ["Quoted <text>"], embed,
});
const images = { $type: "app.bsky.embed.images#view", images: [
  { thumb: "https://fixture.invalid/one", alt: "First & image" },
  { fullsize: "https://fixture.invalid/two", alt: "Second image" },
] };

for (const [name, embed, expected] of [
  ["images", images, [["https://fixture.invalid/one", "First & image"], ["https://fixture.invalid/two", "Second image"]]],
  ["wrapped images", { $type: "app.bsky.embed.recordWithMedia#view", media: images, record: { external: { thumb: "https://fixture.invalid/article" } } }, [["https://fixture.invalid/one", "First & image"], ["https://fixture.invalid/two", "Second image"]]],
  ["gallery", { $type: "app.bsky.embed.gallery#view", items: [{ $type: "app.bsky.embed.gallery#viewImage", thumbnail: "https://fixture.invalid/gallery", alt: "Gallery image" }, { $type: "other", thumbnail: "https://fixture.invalid/not-image" }] }, [["https://fixture.invalid/gallery", "Gallery image"]]],
  ["video", { $type: "app.bsky.embed.video#view", thumbnail: "https://fixture.invalid/video", alt: "Video description" }, [["https://fixture.invalid/video", "Video description"]]],
  ["external article", { $type: "app.bsky.embed.external#view", external: { thumb: "https://fixture.invalid/article" } }, []],
  ["missing thumbnail", { $type: "app.bsky.embed.video#view" }, []],
]) {
  test(`${name} renders attached previews and preserves post identity`, async () => {
    const { summary, container } = await render([post(embed)]);
    assert.equal(summary.textContent, "1 media post");
    const [link] = container.children[0].children;
    assert.equal(link.href, post(embed).url);
    assert.equal(link.rel, "noopener noreferrer");
    assert.equal(link.target, "_blank");
    const content = link.children.at(-1);
    const [byline, text, quotes] = content.children;
    assert.equal(byline.children[0].textContent, "@example.test");
    assert.equal(byline.children[1].dateTime, "2025-01-02T12:00:00Z");
    assert.ok(byline.children[1].textContent);
    assert.equal(text.textContent, "Own <text>");
    assert.equal(quotes.children[0].textContent, "Quoted text");
    assert.equal(quotes.children[1].textContent, "Quoted <text>");
    const rendered = expected.length ? link.children[0].children : [];
    assert.deepEqual(rendered.map(image => [image.src, image.alt]), expected);
    assert.ok(rendered.every(image => image.loading === "lazy"));
    assert.equal(link.children.length, expected.length ? 2 : 1);
  });
}

test("empty results and fetch failures are visible", async () => {
  assert.equal((await render([])).summary.textContent, "0 media posts");
  assert.equal((await render([], false)).summary.textContent, "Could not load posts: HTTP 500");
});
