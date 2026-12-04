import {
  AppBskyEmbedExternal,
  AppBskyEmbedGallery,
  AppBskyEmbedImages,
  AppBskyEmbedVideo,
  AppBskyEmbedRecord,
  AppBskyEmbedRecordWithMedia,
  AppBskyFeedDefs,
  AppBskyFeedPost,
  AppBskyRichtextFacet,
  type Agent,
} from "@atproto/api";

export type FeedSelection = {
  source: "posts" | "likes";
  terms: string[];
  author?: string;
  mediaOnly: boolean;
  limit?: number;
  sinceMs?: number;
};

type SearchLink = {
  url: string;
  title?: string;
  description?: string;
};

type ReadPost = {
  url: string;
  author: { did: string; handle: string };
  createdAt: string;
  text: string;
  quotedText: string[];
  links: SearchLink[];
  hasMedia: boolean;
};

export type GalleryPost = ReadPost & { embed: AppBskyFeedDefs.PostView["embed"] };

function hasAttachedMedia(embed: AppBskyFeedDefs.PostView["embed"]): boolean {
  if (AppBskyEmbedRecordWithMedia.isView(embed)) embed = embed.media;
  if (AppBskyEmbedImages.isView(embed)) return embed.images.length > 0;
  if (AppBskyEmbedVideo.isView(embed)) return true;
  if (AppBskyEmbedGallery.isView(embed)) return embed.items.some(AppBskyEmbedGallery.isViewImage);
  return false;
}

function readPost(post: AppBskyFeedDefs.PostView, includeQuotes: boolean): ReadPost | undefined {
  if (!AppBskyFeedPost.isRecord(post.record)) return;
  const record = AppBskyFeedPost.validateRecord(post.record);
  if (!record.success) return;
  const quotedText: string[] = [];
  const links = new Map<string, SearchLink[]>();
  const embeds: Array<
    | AppBskyEmbedExternal.View
    | AppBskyEmbedRecord.View
    | AppBskyEmbedRecordWithMedia.View
    | { $type: string }
  > = post.embed ? [post.embed] : [];

  function addLinks(record: AppBskyFeedPost.Record): void {
    for (const facet of record.facets ?? []) {
      for (const feature of facet.features) {
        if (AppBskyRichtextFacet.isLink(feature) && !links.has(feature.uri)) {
          links.set(feature.uri, [{ url: feature.uri }]);
        }
      }
    }
  }

  addLinks(record.value);
  while (embeds.length > 0) {
    const embed = embeds.pop();
    if (AppBskyEmbedExternal.isView(embed)) {
      const { uri, title, description } = embed.external;
      const previews = (links.get(uri) ?? []).filter(link => link.title !== undefined);
      if (!previews.some(link => link.title === title && link.description === description)) {
        previews.push({ url: uri, title, description });
      }
      links.set(uri, previews);
    } else if (AppBskyEmbedRecordWithMedia.isView(embed)) {
      embeds.push(embed.record, embed.media);
    } else if (AppBskyEmbedRecord.isView(embed) && AppBskyEmbedRecord.isViewRecord(embed.record)) {
      if (AppBskyFeedPost.isRecord(embed.record.value)) {
        const quote = AppBskyFeedPost.validateRecord(embed.record.value);
        if (quote.success) {
          quotedText.push(quote.value.text);
          if (includeQuotes) addLinks(quote.value);
        }
      }
      if (includeQuotes) {
        for (const quotedEmbed of embed.record.embeds ?? []) embeds.push(quotedEmbed);
      }
    }
  }

  const rkey = post.uri.slice(post.uri.lastIndexOf("/") + 1);
  return {
    url: `https://bsky.app/profile/${post.author.did}/post/${rkey}`,
    author: { did: post.author.did, handle: post.author.handle },
    createdAt: record.value.createdAt,
    text: record.value.text,
    quotedText,
    links: [...links.values()].flat(),
    hasMedia: hasAttachedMedia(post.embed),
  };
}

function matchesTerms(result: ReadPost, needles: string[], includeQuotes: boolean): boolean {
  const haystack = [
    result.text,
    ...(includeQuotes ? result.quotedText : []),
    ...result.links.flatMap(link => [link.url, link.title ?? "", link.description ?? ""]),
  ].join("\n").toLowerCase();
  return needles.every(needle => haystack.includes(needle));
}

function matchesAuthor(author: ReadPost["author"], selector: string): boolean {
  return selector.startsWith("did:")
    ? author.did === selector
    : author.handle.toLowerCase() === selector.toLowerCase();
}

/** Select from one feed regardless of the output format. */
export async function* readFeed(
  agent: Pick<Agent, "getActorLikes" | "getAuthorFeed">,
  account: string,
  selection: FeedSelection,
  onProgress: (scanned: number, matched: number) => void,
): AsyncGenerator<{ result: ReadPost; embed: GalleryPost["embed"] }> {
  const { source, author, limit, mediaOnly } = selection;
  const publicPosts = source === "posts";
  const sinceMs = publicPosts ? selection.sinceMs : undefined;
  const actor = publicPosts ? author ?? account : account;
  const authorFilter = publicPosts ? actor : author;
  const needles = selection.terms.map(term => term.toLowerCase());
  let cursor: string | undefined;
  let scanned = 0;
  let matched = 0;
  do {
    const page = publicPosts
      ? await agent.getAuthorFeed({ actor, filter: "posts_with_replies", includePins: false, limit: 100, cursor })
      : await agent.getActorLikes({ actor, limit: 100, cursor });
    for (const item of page.data.feed) {
      const { post } = item;
      scanned += 1;
      if ("reason" in item && AppBskyFeedDefs.isReasonRepost(item.reason)) continue;
      if (authorFilter !== undefined && !matchesAuthor(post.author, authorFilter)) continue;
      const result = readPost(post, !publicPosts);
      if (!result) continue;
      if (sinceMs !== undefined) {
        // With pins disabled and reposts skipped, the author feed is descending by
        // sortAt: Bluesky caps the record's creation time at the indexing time.
        const sortAt = Math.min(Date.parse(result.createdAt), Date.parse(post.indexedAt));
        if (!Number.isFinite(sortAt)) continue;
        if (sortAt < sinceMs) {
          onProgress(scanned, matched);
          return;
        }
      }
      if ((mediaOnly && !result.hasMedia) || !matchesTerms(result, needles, !publicPosts)) continue;
      matched += 1;
      yield { result, embed: post.embed };
      if (matched === limit) {
        onProgress(scanned, matched);
        return;
      }
    }
    onProgress(scanned, matched);
    cursor = page.data.cursor;
  } while (cursor);
}

export function formatResult(result: ReadPost): string {
  const lines = [`@${result.author.handle} · ${result.createdAt}`, result.text, result.url];
  for (const quote of result.quotedText) {
    lines.push(...quote.split("\n").map(line => `> ${line}`));
  }
  for (const link of result.links) {
    if (link.title) lines.push(link.title);
    lines.push(link.url);
    if (link.description) lines.push(link.description);
  }
  return lines.join("\n");
}
