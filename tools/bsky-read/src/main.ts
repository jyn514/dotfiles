#!/usr/bin/env node
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { spawn } from "node:child_process";

import { Agent } from "@atproto/api";
import type { Options } from "./cli.ts";
import { formatResult, readFeed, type GalleryPost } from "./search.ts";
import {
  NodeOAuthClient,
  buildAtprotoLoopbackClientMetadata,
  type NodeSavedSession,
  type NodeSavedState,
} from "@atproto/oauth-client-node";

const ME = "jyn.dev";
type CallbackUrl =
  | "http://127.0.0.1/callback"
  | `http://127.0.0.1:${number}/callback`;

const REGISTERED_CALLBACK_URL: CallbackUrl = "http://127.0.0.1/callback";
const LIKES_SCOPE = "rpc:app.bsky.feed.getActorLikes?aud=did:web:api.bsky.app%23bsky_appview";
const SCOPE = `atproto ${LIKES_SCOPE}`;
const STORE_PATH = join(
  process.env.XDG_STATE_HOME ?? join(homedir(), ".local", "state"),
  "bsky-read",
  "oauth.json",
);

type StoreData = {
  states: Record<string, NodeSavedState>;
  sessions: Record<string, NodeSavedSession>;
};

type StoreSection = keyof StoreData;

let pendingWrite = Promise.resolve();

async function loadStore(): Promise<StoreData> {
  try {
    return JSON.parse(await readFile(STORE_PATH, "utf8")) as StoreData;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") {
      return { states: {}, sessions: {} };
    }
    throw error;
  }
}

async function updateStore(
  update: (data: StoreData) => void,
): Promise<void> {
  pendingWrite = pendingWrite.then(async () => {
    const data = await loadStore();
    update(data);
    await mkdir(dirname(STORE_PATH), { mode: 0o700, recursive: true });
    const temporaryPath = `${STORE_PATH}.${process.pid}.tmp`;
    await writeFile(temporaryPath, `${JSON.stringify(data)}\n`, { mode: 0o600 });
    await rename(temporaryPath, STORE_PATH);
  });
  return pendingWrite;
}

function sectionStore<Value>(section: StoreSection) {
  return {
    async set(key: string, value: Value): Promise<void> {
      await updateStore((data) => {
        (data[section] as Record<string, Value>)[key] = value;
      });
    },
    async get(key: string): Promise<Value | undefined> {
      return (await loadStore())[section][key] as Value | undefined;
    },
    async del(key: string): Promise<void> {
      await updateStore((data) => {
        delete data[section][key];
      });
    },
    async clear(): Promise<void> {
      await updateStore((data) => {
        data[section] = {};
      });
    },
  };
}

function createClient(
  callbackUrl: CallbackUrl = REGISTERED_CALLBACK_URL,
): NodeOAuthClient {
  const registeredMetadata = buildAtprotoLoopbackClientMetadata({
    scope: SCOPE,
    redirect_uris: [REGISTERED_CALLBACK_URL],
  });
  return new NodeOAuthClient({
    // RFC 8252 permits an ephemeral port when the registered loopback URI omits
    // one. Keep the client ID stable while giving this invocation its bound URI.
    clientMetadata: {
      ...registeredMetadata,
      redirect_uris: [callbackUrl],
    },
    stateStore: sectionStore<NodeSavedState>("states"),
    sessionStore: sectionStore<NodeSavedSession>("sessions"),
    requestLock: async (_key, fn) => fn(),
  });
}

function openBrowser(url: URL): void {
  const command = process.platform === "darwin" ? "open" : "xdg-open";
  const child = spawn(command, [url.href], {
    detached: true,
    stdio: "ignore",
  });
  const showUrl = () => console.error(`Open this URL in a browser:\n${url.href}`);
  child.once("error", showUrl);
  child.once("exit", code => {
    if (code !== 0) showUrl();
  });
  child.unref();
}

async function authorize() {
  let client: NodeOAuthClient;
  let callbackUrl: CallbackUrl;
  const callback = Promise.withResolvers<
    Awaited<ReturnType<NodeOAuthClient["callback"]>>
  >();
  const server = createServer(async (request, response) => {
    try {
      const url = new URL(request.url ?? "/", callbackUrl);
      if (url.pathname !== "/callback") {
        response.writeHead(404).end("Not found\n");
        return;
      }
      const result = await client.callback(url.searchParams, {
        redirect_uri: callbackUrl,
      });
      response.writeHead(200, { "content-type": "text/plain" });
      response.end("Authorization complete. You may close this window.\n");
      server.close();
      callback.resolve(result);
    } catch (error) {
      response.writeHead(500).end("Authorization failed.\n");
      server.close();
      callback.reject(error);
    }
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.removeListener("error", reject);
      resolve();
    });
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    server.close();
    throw new Error("Could not determine OAuth callback port");
  }

  callbackUrl = `http://127.0.0.1:${address.port}/callback`;
  client = createClient(callbackUrl);
  try {
    const url = await client.authorize(ME, {
      redirect_uri: callbackUrl,
      state: randomUUID(),
    });
    console.error("Waiting for Bluesky authorization in your browser...");
    openBrowser(url);
    return (await callback.promise).session;
  } catch (error) {
    server.close();
    throw error;
  }
}

async function restoreLikesSession() {
  const stored = await loadStore();
  const did = Object.keys(stored.sessions).find(did => {
    const granted = stored.sessions[did].tokenSet.scope.split(" ");
    return SCOPE.split(" ").every(scope => granted.includes(scope));
  });
  if (!did) throw new Error("Likes require authorization. Run bsky-read login in your terminal.");
  try {
    return await createClient().restore(did);
  } catch (error) {
    throw new Error(`Could not restore Bluesky authorization: ${errorMessage(error)}\nIf access has expired, run bsky-read login.`);
  }
}

async function showGallery(posts: GalleryPost[]): Promise<void> {
  const assetDirectory = new URL("../assets/", import.meta.url);
  const [html, script, style] = await Promise.all([
    readFile(new URL("gallery.html", assetDirectory)),
    readFile(new URL("gallery.js", assetDirectory)),
    readFile(new URL("gallery.css", assetDirectory)),
  ]);
  const postsJson = Buffer.from(JSON.stringify(posts));
  const assets = new Map([
    ["/", { contentType: "text/html; charset=utf-8", body: html }],
    ["/gallery.js", { contentType: "text/javascript; charset=utf-8", body: script }],
    ["/gallery.css", { contentType: "text/css; charset=utf-8", body: style }],
    ["/posts.json", { contentType: "application/json", body: postsJson }],
  ]);
  let closeTimer: ReturnType<typeof setTimeout>;
  let loaded = false;
  const server = createServer((request, response) => {
    const pathname = request.url ?? "/";
    const asset = assets.get(pathname);
    if (!asset) {
      response.writeHead(404).end("Not found\n");
      return;
    }
    response.writeHead(200, {
      "content-type": asset.contentType,
      "content-length": asset.body.length,
      "cache-control": "no-store",
    });
    response.end(asset.body);
    if (pathname === "/posts.json" && !loaded) {
      loaded = true;
      clearTimeout(closeTimer);
      closeTimer = setTimeout(() => server.close(), 10_000).unref();
    }
  });
  server.once("close", () => clearTimeout(closeTimer));

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.removeListener("error", reject);
      resolve();
    });
  });
  const address = server.address();
  if (!address || typeof address === "string") {
    server.close();
    throw new Error("Could not determine gallery port");
  }
  const url = new URL(`http://127.0.0.1:${address.port}/`);
  closeTimer = setTimeout(() => server.close(), 60_000).unref();
  console.error(`Gallery: ${posts.length} posts at ${url.href}`);
  openBrowser(url);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export async function main(options: Exclude<Options, { command: "help" }>): Promise<void> {
  if (options.command === "login") {
    if (!process.stdin.isTTY) throw new Error("Run bsky-read login in an interactive terminal.");
    await authorize();
    console.error("Bluesky likes authorization saved.");
    return;
  }
  const agent = options.source === "posts"
    ? new Agent({ service: "https://public.api.bsky.app" })
    : new Agent(await restoreLikesSession());
  const gallery: GalleryPost[] | undefined = options.output === "gallery" ? [] : undefined;
  let printed = 0;
  try {
    const matches = readFeed(agent, ME, options, (scanned, matched) => {
      console.error(`scanned ${scanned} feed entries; found ${matched} matches`);
    });
    for await (const { result, embed } of matches) {
      if (gallery) {
        gallery.push({ ...result, embed });
      } else {
        console.log(options.output === "json" ? JSON.stringify(result) : `${formatResult(result)}\n`);
        printed += 1;
      }
    }
  } catch (error) {
    const partial = printed > 0 ? "\nResults already printed are partial." : "";
    throw new Error(`Could not finish reading ${options.source}: ${errorMessage(error)}${partial}`);
  }
  if (gallery) {
    if (gallery.length > 0) await showGallery(gallery);
    else console.error("No matching media posts; no gallery opened.");
  }
}
