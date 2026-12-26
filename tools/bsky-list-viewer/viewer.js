"use strict";

const form = document.querySelector("#selection");
const input = document.querySelector("#list-url");
const load = document.querySelector("#load");
const title = document.querySelector("#list-title");
const source = document.querySelector("#source");
const posts = document.querySelector("#posts");
const status = document.querySelector("#status");
const more = document.querySelector("#more");
const template = document.querySelector("#post");
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

let activeList;
let nextCursor;
let busy = false;

function parseListLink(value) {
  const hint = "Paste a Bluesky list link ending in /lists/… from bsky.app.";
  let url;
  try {
    url = new URL(value);
  } catch {
    throw new Error(hint);
  }
  const path = url.pathname.match(/^\/profile\/([^/]+)\/lists\/([a-zA-Z0-9._~:-]+)\/?$/);
  if (url.origin !== "https://bsky.app" || url.username || url.password || !path ||
      !/^(?:did:[a-z0-9]+:[a-zA-Z0-9.:%_-]+|[a-zA-Z0-9.-]+)$/.test(path[1])) {
    throw new Error(hint);
  }
  return { actor: path[1], key: path[2], url: url.origin + url.pathname };
}

async function bluesky(method, params) {
  const url = new URL("/xrpc/" + method, "https://public.api.bsky.app");
  url.search = new URLSearchParams(params);
  const response = await fetch(url, {
    credentials: "omit",
    signal: AbortSignal.timeout(15000),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(`Bluesky returned HTTP ${response.status}.${error?.message ? " " + error.message : ""}`);
  }
  return response.json();
}

function renderPost({ post, reason }) {
  const { author, record, uri } = post;
  const card = template.content.cloneNode(true);
  if (reason?.$type === "app.bsky.feed.defs#reasonRepost") {
    const repost = card.querySelector(".repost");
    repost.textContent = "Reposted by @" + reason.by.handle;
    repost.hidden = false;
  }
  card.querySelector("strong").textContent = author.displayName || "@" + author.handle;
  if (author.displayName) card.querySelector(".byline span").textContent = "@" + author.handle;
  card.querySelector(".body").textContent = record.text || (post.embed ? "See attachment on Bluesky." : "");
  const link = card.querySelector("a");
  const key = uri.split("/").at(-1);
  link.href = "https://bsky.app/profile/" + encodeURIComponent(author.did) +
    "/post/" + encodeURIComponent(key);
  const date = new Date(record.createdAt);
  link.textContent = Number.isFinite(date.getTime()) ? dateFormat.format(date) + " · Open on Bluesky" :
    "Open on Bluesky";
  return card;
}

async function loadPage(link) {
  if (busy) return;
  busy = true;
  load.setAttribute("aria-disabled", "true");
  more.setAttribute("aria-disabled", "true");
  const selectingList = link !== undefined;
  status.textContent = selectingList ? "Loading list…" : "Loading older posts…";

  try {
    let list = activeList;
    if (selectingList) {
      const { actor, key, url } = parseListLink(link);
      const did = actor.startsWith("did:") ? actor :
        (await bluesky("com.atproto.identity.resolveHandle", { handle: actor })).did;
      const uri = `at://${did}/app.bsky.graph.list/${key}`;
      const { list: details } = await bluesky("app.bsky.graph.getList", { list: uri, limit: 1 });
      list = { uri, url, name: details.name };
    }
    const params = { list: list.uri, limit: 30 };
    if (!selectingList) params.cursor = nextCursor;
    const { feed, cursor } = await bluesky("app.bsky.feed.getListFeed", params);
    const cards = feed.map(renderPost);
    if (selectingList) {
      activeList = list;
      source.href = list.url;
      source.textContent = list.name;
      title.hidden = false;
      posts.replaceChildren();
    }
    posts.append(...cards);
    nextCursor = cursor;
    more.hidden = !nextCursor;
    status.textContent = posts.childElementCount ?
      (nextCursor ? `${posts.childElementCount} entries shown.` : "No more posts returned by Bluesky.") :
      "Bluesky returned no posts for this list.";
  } catch (error) {
    status.textContent = error.name === "TimeoutError" ? "Bluesky did not respond in time. Try again." :
      error instanceof TypeError ? "Could not reach Bluesky. Check your connection and try again." :
      error.message;
  } finally {
    busy = false;
    load.removeAttribute("aria-disabled");
    more.removeAttribute("aria-disabled");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  loadPage(input.value.trim());
});
more.addEventListener("click", () => {
  if (nextCursor) loadPage();
});
// The launcher passes the initial selection in the local page's URL fragment.
const initialList = new URLSearchParams(location.hash.slice(1)).get("list");
if (initialList !== null) input.value = initialList;
loadPage(input.value);
