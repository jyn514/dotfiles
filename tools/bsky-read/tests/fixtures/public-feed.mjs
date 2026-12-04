// Exercise the real CLI and renderer payload without a network or local socket.
import assert from "node:assert/strict";
import childProcess from "node:child_process";
import { EventEmitter } from "node:events";
import http from "node:http";
import { syncBuiltinESMExports } from "node:module";

const image = {
  $type: "app.bsky.embed.images#view",
  images: [{ thumb: "https://example.test/preview", fullsize: "https://example.test/full", alt: "A blue square" }],
};
const author = { did: "did:plc:fixture", handle: "jyn.dev" };
const post = (key, text, embed, createdAt = "2026-10-01T00:00:00Z") => ({
  post: {
    author, cid: "bafyreicvfls5etffs43tucncrjbryerybdnv6sv3iwzex5sqgkvftphvnq",
    uri: `at://${author.did}/app.bsky.feed.post/${key}`,
    record: { $type: "app.bsky.feed.post", text, createdAt },
    indexedAt: "2026-10-01T00:00:00Z", embed,
  },
});

globalThis.fetch = async (input) => {
  const url = new URL(input instanceof Request ? input.url : input);
  assert.equal(url.origin + url.pathname, "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed");
  assert.equal(url.searchParams.get("actor"), "jyn.dev");
  if (url.searchParams.has("cursor")) return Response.json({ error: "UpstreamFailure", message: "Simulated upstream failure" }, { status: 502 });
  return Response.json({
    feed: [post("image", "A drawing", image), post("plain", "Drawing notes", undefined, "2026-09-30T23:59:59Z")],
    ...(process.env.BSKY_FIXTURE_LATER_ERROR ? { cursor: "second" } : {}),
  });
};

let galleryRequest;
let galleryServer;
http.createServer = (listener) => {
  assert.equal(process.env.BSKY_FIXTURE_OPEN_GALLERY, "yes", "only an explicit and successful gallery may listen");
  galleryRequest = listener;
  galleryServer = new EventEmitter();
  galleryServer.listen = (_port, host, listening) => {
    assert.equal(host, "127.0.0.1");
    listening();
  };
  galleryServer.address = () => ({ port: 43210 });
  galleryServer.close = () => galleryServer.emit("close");
  return galleryServer;
};
childProcess.spawn = (_opener, [url]) => {
  assert.equal(url, "http://127.0.0.1:43210/");
  let status;
  galleryRequest({ url: "/posts.json" }, {
    writeHead(code) { status = code; return this; },
    end(body) {
      assert.equal(status, 200);
      process.stderr.write(`Gallery payload: ${body}\n`);
    },
  });
  galleryServer.close();
  const child = new EventEmitter();
  child.unref = () => {};
  return child;
};
syncBuiltinESMExports();
