import assert from "node:assert/strict";
import { test } from "node:test";
import { readFeed, formatResult } from "../src/search.ts";

const likes = (agent, account, terms, onProgress, filters = {}) =>
  readFeed(agent, account, { source: "likes", terms, mediaOnly: false, ...filters }, onProgress);
const resultsOf = matches => Array.fromAsync(matches, ({ result }) => result);

function post(text, embed, facets) {
  return {
    uri: "at://did:plc:writer/app.bsky.feed.post/example",
    cid: "fixture-cid",
    author: { did: "did:plc:writer", handle: "writer.example" },
    record: { $type: "app.bsky.feed.post", text, facets, createdAt: "2026-10-01T00:00:00Z" },
    embed,
    indexedAt: "2026-10-01T00:00:00Z",
  };
}

function external(title, description = "") {
  return {
    $type: "app.bsky.embed.external#view",
    external: { uri: "https://example.org/article", title, description },
  };
}

async function collect(posts, terms, filters = {}) {
  const agent = { getActorLikes: async () => ({ data: { feed: posts.map(post => ({ post })) } }) };
  return resultsOf(likes(agent, "me.example", terms, () => {}, filters));
}

const matchingCases = [
  ["plain text without media or viewer metadata", post("Education serves too many masters"), ["education"], true],
  ["case-insensitive substrings", post("Credential factories"), ["CREDENTIAL"], true],
  ["all terms must occur", post("Education and credentials"), ["education", "AI"], false],
  ["literal phrase", post("higher education and AI"), ["higher education"], true],
  ["phrase order matters", post("education is higher priority"), ["higher education"], false],
  ["punctuation is literal, not regex", post("Education and AI"), ["edu.*"], false],
  ["link title", post("Worth a read", external("Education's competing purposes")), ["education"], true],
  ["link description combines with post text", post("AI", external("A post", "Credential factories")), ["AI", "credential"], true],
  ["link URL", post("Interesting", external("Title")), ["example.org/article"], true],
  ["no accidental match in thumbnail URL", post("Unrelated", {
    $type: "app.bsky.embed.external#view",
    external: { uri: "https://example.org/other", title: "Unrelated", description: "", thumb: "https://example.org/education.jpg" },
  }), ["education"], false],
  ["facet URL when no link card exists", post("Read this", undefined, [{
    index: { byteStart: 0, byteEnd: 4 },
    features: [{ $type: "app.bsky.richtext.facet#link", uri: "https://example.org/education" }],
  }]), ["education"], true],
  ["wrapped link card", post("AI", {
    $type: "app.bsky.embed.recordWithMedia#view",
    media: external("Education"),
    record: { $type: "app.bsky.embed.record#view", record: { $type: "app.bsky.embed.record#viewBlocked" } },
  }), ["education", "ai"], true],
  ["quoted post and its link card", post("This!", {
    $type: "app.bsky.embed.record#view",
    record: {
      $type: "app.bsky.embed.record#viewRecord",
      value: { $type: "app.bsky.feed.post", text: "Education", createdAt: "2026-10-01T00:00:00Z" },
      embeds: [external("What AI broke")],
    },
  }), ["education", "ai"], true],
  ["unavailable quote does not stop search", post("Education", {
    $type: "app.bsky.embed.record#view",
    record: { $type: "app.bsky.embed.record#viewNotFound" },
  }), ["education"], true],
];

for (const [name, input, terms, expected] of matchingCases) {
  test(name, async () => {
    const results = await collect([input], terms);
    assert.equal(results.length, expected ? 1 : 0);
    if (expected) {
      assert.equal(results[0].url, "https://bsky.app/profile/did:plc:writer/post/example");
      assert.deepEqual(results[0].author, { did: "did:plc:writer", handle: "writer.example" });
    }
  });
}

test("article metadata replaces the duplicate facet link without fetching the article", async () => {
  const facets = [{ index: { byteStart: 0, byteEnd: 4 }, features: [
    { $type: "app.bsky.richtext.facet#link", uri: "https://example.org/article" },
  ] }];
  const [result] = await collect([post("Read this", external("Education", "Many jobs"), facets)], ["education"]);
  assert.deepEqual(result.links, [{ url: "https://example.org/article", title: "Education", description: "Many jobs" }]);
  assert.equal(formatResult(result), [
    "@writer.example · 2026-10-01T00:00:00Z", "Read this",
    "https://bsky.app/profile/did:plc:writer/post/example",
    "Education", "https://example.org/article", "Many jobs",
  ].join("\n"));
  assert.deepEqual(JSON.parse(JSON.stringify(result)), result);
});

for (const terms of [["credential"], ["learning"], ["credential", "learning"]]) {
  test(`same-URL cards retain both the liked and quoted metadata: ${terms.join(" + ")}`, async () => {
    const input = post("Two perspectives", {
      $type: "app.bsky.embed.recordWithMedia#view",
      media: external("Credential factories", "Institutional incentives"),
      record: {
        $type: "app.bsky.embed.record#view",
        record: {
          $type: "app.bsky.embed.record#viewRecord",
          value: { $type: "app.bsky.feed.post", text: "A different preview", createdAt: "2026-10-01T00:00:00Z" },
          embeds: [external("Learning", "Student ambitions")],
        },
      },
    });
    const results = await collect([input], terms);
    assert.equal(results.length, 1);
    assert.equal(results[0].text, "Two perspectives");
    assert.deepEqual(results[0].quotedText, ["A different preview"]);
    assert.match(formatResult(results[0]), /\n> A different preview\n/);
    assert.deepEqual(results[0].links.map(link => link.title).sort(), ["Credential factories", "Learning"]);
    assert.equal(new Set(results[0].links.map(link => link.url)).size, 1);
  });
}

test("pagination uses 100-item requests and searches later pages, including after an empty page", async () => {
  const calls = [];
  const progress = [];
  const pages = [
    { feed: [{ post: post("Unrelated") }], cursor: "second" },
    { feed: [], cursor: "third" },
    { feed: [{ post: post("Education", external("AI")) }] },
  ];
  const agent = { getActorLikes: async args => {
    calls.push(args);
    return { data: pages.shift() };
  } };
  const results = await resultsOf(likes(agent, "different.example", ["education", "ai"],
    (...counts) => progress.push(counts)));
  assert.equal(results.length, 1);
  assert.deepEqual(calls, [
    { actor: "different.example", limit: 100, cursor: undefined },
    { actor: "different.example", limit: 100, cursor: "second" },
    { actor: "different.example", limit: 100, cursor: "third" },
  ]);
  assert.deepEqual(progress, [[1, 0], [1, 0], [2, 1]]);
});

test("a later page error propagates after already streamed results", async () => {
  let calls = 0;
  const agent = { getActorLikes: async () => {
    if (calls++ > 0) throw new Error("Rate limit");
    return { data: { feed: [{ post: post("Education") }], cursor: "next" } };
  } };
  const matches = likes(agent, "me.example", ["education"], () => {});
  assert.equal((await matches.next()).value.result.text, "Education");
  await assert.rejects(matches.next(), /Rate limit/);
});

test("unknown records are skipped, and empty feeds complete without matches", async () => {
  assert.deepEqual(await collect([{ ...post("education"), record: { $type: "other.record", text: "education" } }], ["education"]), []);
  assert.deepEqual(await collect([], ["education"]), []);
});

const imageEmbed = {
  $type: "app.bsky.embed.images#view",
  images: [{ thumb: "https://example.org/thumb", fullsize: "https://example.org/full", alt: "Art" }],
};
const mediaCases = [
  ["plain text", undefined, false],
  ["attached image", imageEmbed, true],
  ["empty image list", { $type: "app.bsky.embed.images#view", images: [] }, false],
  ["attached video", { $type: "app.bsky.embed.video#view", cid: "fixture", playlist: "https://example.org/video.m3u8" }, true],
  ["image gallery", { $type: "app.bsky.embed.gallery#view", items: [
    { $type: "app.bsky.embed.gallery#viewImage", thumbnail: "https://example.org/thumb", fullsize: "https://example.org/full", alt: "Art", aspectRatio: { width: 1, height: 1 } },
  ] }, true],
  ["empty gallery", { $type: "app.bsky.embed.gallery#view", items: [] }, false],
  ["link thumbnail", { ...external("Art"), external: { ...external("Art").external, thumb: "https://example.org/thumb" } }, false],
  ["quoted image without own media", {
    $type: "app.bsky.embed.record#view",
    record: {
      $type: "app.bsky.embed.record#viewRecord",
      value: { $type: "app.bsky.feed.post", text: "Art", createdAt: "2026-10-01T00:00:00Z" },
      embeds: [imageEmbed],
    },
  }, false],
  ["own image alongside quote", {
    $type: "app.bsky.embed.recordWithMedia#view",
    media: imageEmbed,
    record: { $type: "app.bsky.embed.record#view", record: { $type: "app.bsky.embed.record#viewBlocked" } },
  }, true],
  ["own link card alongside quote", {
    $type: "app.bsky.embed.recordWithMedia#view",
    media: external("Art"),
    record: { $type: "app.bsky.embed.record#view", record: { $type: "app.bsky.embed.record#viewBlocked" } },
  }, false],
];
for (const [name, embed, hasMedia] of mediaCases) {
  test(`media classification and filter: ${name}`, async () => {
    const input = post("Art", embed);
    const [unfiltered] = await collect([input], ["art"]);
    assert.equal(unfiltered.hasMedia, hasMedia);
    const filtered = await collect([input], ["art"], { mediaOnly: true });
    assert.equal(filtered.length, hasMedia ? 1 : 0);
  });
}

test("no terms exports all liked posts for downstream jq filtering", async () => {
  const results = await collect([post("Text"), post("Art", imageEmbed)], []);
  assert.equal(results.length, 2);
  assert.equal(results.filter(result => result.hasMedia).length, 1);
  assert.deepEqual(results[0].author, { did: "did:plc:writer", handle: "writer.example" });
});

for (const author of ["writer.example", "WRITER.EXAMPLE", "did:plc:writer"]) {
  test(`--author ${author} filters the user's likes, not the author's likes`, async () => {
    const calls = [];
    const foreign = { ...post("Art", imageEmbed), author: { did: "did:plc:someone", handle: "someone.example" } };
    const matching = post("My favorite art", imageEmbed);
    if (author.startsWith("did:")) matching.author.handle = "renamed.example";
    const pages = [
      { feed: [foreign, post("Unrelated", imageEmbed), post("Art without media")].map(post => ({ post })), cursor: "next" },
      { feed: [{ post: matching }], cursor: "unused" },
    ];
    const agent = {
      getAuthorFeed: () => assert.fail("A likes search must use the user's likes"),
      getActorLikes: async args => {
        calls.push(args);
        assert.ok(pages.length > 0);
        return { data: pages.shift() };
      },
    };
    const selected = await Array.fromAsync(likes(agent, "me.example", ["art"], () => {},
      { author, limit: 1, mediaOnly: true }));
    assert.equal(selected.length, 1);
    assert.equal(selected[0].result.text, "My favorite art");
    assert.deepEqual(selected[0].embed, imageEmbed);
    assert.deepEqual(calls, [undefined, "next"].map(cursor => ({ actor: "me.example", limit: 100, cursor })));
  });
}

test("public posts include unliked replies, exclude reposts and quote text, and stop at the match limit", async () => {
  const calls = [];
  const progress = [];
  const reply = post("My education reply", {
    $type: "app.bsky.embed.recordWithMedia#view",
    media: imageEmbed,
    record: {
      $type: "app.bsky.embed.record#view",
      record: {
        $type: "app.bsky.embed.record#viewRecord",
        value: { $type: "app.bsky.feed.post", text: "Someone else's text", createdAt: "2026-10-01T00:00:00Z" },
      },
    },
  });
  const foreign = { ...reply, author: { did: "did:plc:other", handle: "other.example" } };
  const pages = [
    { feed: [
      { post: reply, reason: { $type: "app.bsky.feed.defs#reasonRepost" } },
      { post: foreign },
      { post: { ...reply, record: { ...reply.record, text: "Someone replied" } } },
      { post: post("Education without media") },
    ], cursor: "second" },
    { feed: [{ post: reply, reply: {} }], cursor: "unused" },
  ];
  const agent = { getAuthorFeed: async args => {
    calls.push(args);
    assert.ok(pages.length > 0, "must not request another page after reaching the limit");
    return { data: pages.shift() };
  } };
  const [result, ...rest] = await resultsOf(readFeed(agent, "me.example",
    { source: "posts", author: "writer.example", terms: ["education"], mediaOnly: true, limit: 1 },
    (...counts) => progress.push(counts)));
  assert.deepEqual(rest, []);
  assert.equal(result.text, "My education reply");
  assert.equal(result.createdAt, "2026-10-01T00:00:00Z");
  assert.deepEqual(result.quotedText, ["Someone else's text"]);
  assert.match(formatResult(result), /^@writer\.example · 2026-10-01T00:00:00Z\nMy education reply\n/);
  assert.deepEqual(calls, [undefined, "second"].map(cursor => ({
    actor: "writer.example", filter: "posts_with_replies", includePins: false, limit: 100, cursor,
  })));
  assert.deepEqual(progress, [[4, 0], [5, 1]]);
});

test("the feed-time cutoff is inclusive and stops before requesting an older page", async () => {
  const datedPost = (text, createdAt, indexedAt) => {
    const input = post(text);
    return { post: { ...input, indexedAt, record: { ...input.record, createdAt } }, reply: {} };
  };
  const pages = [
    { feed: [
      { ...datedPost("Old post reposted recently", "2026-09-01T00:00:00Z", "2026-09-01T00:00:00Z"),
        reason: { $type: "app.bsky.feed.defs#reasonRepost", indexedAt: "2026-10-02T00:00:00Z" } },
      datedPost("Later in UTC", "2026-09-30T23:30:00-01:00", "2026-10-01T01:00:00Z"),
      datedPost("At cutoff", "2026-10-01T00:00:00Z", "2026-10-01T01:00:00Z"),
    ], cursor: "second" },
    { feed: [
      datedPost("Future-dated but indexed at cutoff", "2026-10-03T00:00:00Z", "2026-10-01T00:00:00Z"),
      datedPost("Future-dated but indexed before cutoff", "2026-10-03T00:00:00Z", "2026-09-30T23:59:59Z"),
    ], cursor: "older" },
  ];
  const cursors = [];
  const agent = { getAuthorFeed: async ({ cursor }) => {
    cursors.push(cursor);
    return { data: pages.shift() };
  } };
  const results = await resultsOf(readFeed(agent, "writer.example", {
    source: "posts", mediaOnly: false, terms: [], sinceMs: Date.UTC(2026, 9, 1),
  }, () => {}));
  assert.deepEqual(cursors, [undefined, "second"]);
  assert.deepEqual(results.map(result => result.text), ["Later in UTC", "At cutoff", "Future-dated but indexed at cutoff"]);
});

test("a failed public feed page propagates after previously streamed posts", async () => {
  const agent = { getAuthorFeed: async ({ cursor }) => {
    if (cursor) throw new Error("Public AppView unavailable");
    return { data: { feed: [{ post: post("First post") }], cursor: "second" } };
  } };
  const posts = readFeed(agent, "writer.example", { source: "posts", terms: [], mediaOnly: false }, () => {});
  assert.equal((await posts.next()).value.result.text, "First post");
  await assert.rejects(posts.next(), /Public AppView unavailable/);
});

test("public quote context is returned but does not contribute matches", async () => {
  const quoted = post("My comment", {
    $type: "app.bsky.embed.record#view",
    record: {
      $type: "app.bsky.embed.record#viewRecord",
      value: { $type: "app.bsky.feed.post", text: "Quoted observation", createdAt: "2026-10-01T00:00:00Z" },
      embeds: [external("Different headline")],
    },
  });
  const agent = { getAuthorFeed: async () => ({ data: { feed: [{ post: quoted }] } }) };
  for (const term of ["observation", "headline"]) {
    assert.deepEqual(await resultsOf(readFeed(agent, "writer.example",
      { source: "posts", terms: [term], mediaOnly: false }, () => {})), []);
  }
  const [result] = await resultsOf(readFeed(agent, "writer.example",
    { source: "posts", terms: ["comment"], mediaOnly: false }, () => {}));
  assert.equal(result.text, "My comment");
  assert.deepEqual(result.quotedText, ["Quoted observation"]);
  assert.deepEqual(result.links, []);
});
