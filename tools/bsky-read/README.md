# bsky-read

Read public Bluesky posts, search posts liked by `jyn.dev`, or open a gallery of matching media.
Run `bsky-read` with no arguments to see the commands without opening a browser or contacting Bluesky.

Install the locked dependencies from the repository root with Node.js 24 or newer:

```sh
npm ci --prefix tools/bsky-read --ignore-scripts
```

## Read public posts

```sh
bsky-read posts --limit 20
bsky-read posts --since 2026-12-01 --json > posts.jsonl
bsky-read posts --author @writer.example --gallery --limit 12
```

`posts` defaults to `jyn.dev` and requires no sign-in.
It includes replies, but not reposts or the text of parent replies.
Use `--author HANDLE|DID` to read another public author’s posts.
Use `--since YYYY-MM-DD` to read posts and replies from midnight UTC on that date, inclusive.
The command stops when the feed reaches an older post. It uses Bluesky's feed time: the earlier of the post's creation time and the time Bluesky indexed it.

## Search or browse your likes

```sh
bsky-read login
bsky-read likes "higher education" AI
bsky-read likes --author @theotherhappyplace.bsky.social --gallery
bsky-read likes --media-only --json > liked-media.jsonl
```

`login` opens authorization for `jyn.dev` in a browser and saves the read-only likes session under `$XDG_STATE_HOME/bsky-read/`, or `~/.local/state/bsky-read/` if unset.
Run it in an interactive terminal on a machine that can open the local callback in a browser.
`likes` never opens an authorization prompt; if the session is missing or has expired, run `bsky-read login`.
`likes --author` narrows your likes by post author; it does not read that author’s likes.

## Filters and output

Both commands browse when given no search terms.
Every term must occur, ignoring case, in the post text or its link metadata (link URLs, card titles, and card descriptions).
`likes` also searches quoted posts and their links; `posts` includes available quoted text for context but does not search it.
Put a phrase containing spaces in quotes, and use `--` before a term that starts with a dash.
Article bodies are not fetched.

`--limit N` stops at N matches, not N feed entries; without a limit the command reads all pages in feed order.
`--media-only` keeps posts with attached images, video, or image galleries, not link thumbnails or media attached only to a quoted post.
`--gallery` implies `--media-only`, replaces terminal results with a browser gallery, and cannot be combined with `--json`.
The gallery loads only after the search succeeds and does not open if there are no matches.

Terminal results show the author, publication date, text, URL, and available quote and link context.
`--json` prints one object per post with `url`, `author` (`did` and `handle`), `createdAt`, `text`, `quotedText`, `links`, and `hasMedia`.
`createdAt` is the post’s creation time, not the time you liked it.
`text` is the post author’s own text; `quotedText` is an array containing available quoted text separately.
Links have a `url` and may have a `title` and `description`; distinct previews of the same URL are kept.
Progress goes to stderr.
A failed request exits nonzero; any terminal results already printed are partial.
