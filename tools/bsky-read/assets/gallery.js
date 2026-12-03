const summary = document.querySelector("#summary");
const container = document.querySelector("#posts");

try {
  const response = await fetch("/posts.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const posts = await response.json();
  summary.textContent = `${posts.length} media ${posts.length === 1 ? "post" : "posts"}`;

  for (const post of posts) {
    const article = document.createElement("article");
    const link = document.createElement("a");
    link.href = post.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";

    const previews = mediaPreviews(post.embed);
    if (previews.length) {
      const media = document.createElement("div");
      media.className = "media";
      for (const preview of previews) {
        const image = document.createElement("img");
        image.src = preview.url;
        image.loading = "lazy";
        image.alt = preview.alt;
        media.append(image);
      }
      link.append(media);
    }

    const content = document.createElement("div");
    content.className = "content";
    const byline = document.createElement("div");
    byline.className = "byline";
    const author = document.createElement("span");
    author.textContent = `@${post.author.handle}`;
    const date = document.createElement("time");
    date.dateTime = post.createdAt;
    const parsedDate = new Date(post.createdAt);
    date.textContent = Number.isNaN(parsedDate.getTime()) ? post.createdAt : parsedDate.toLocaleDateString();
    byline.append(author, date);
    content.append(byline);

    const text = document.createElement("p");
    text.textContent = post.text || "View post";
    content.append(text);
    if (post.quotedText?.length) {
      const quotes = document.createElement("div");
      quotes.className = "quotes";
      const label = document.createElement("span");
      label.textContent = "Quoted text";
      quotes.append(label);
      for (const quote of post.quotedText) {
        const quoted = document.createElement("blockquote");
        quoted.textContent = quote;
        quotes.append(quoted);
      }
      content.append(quotes);
    }
    link.append(content);
    article.append(link);
    container.append(article);
  }
} catch (error) {
  summary.textContent = `Could not load posts: ${error.message}`;
}

function mediaPreviews(embed) {
  if (!embed || typeof embed !== "object") return [];
  if (embed.$type === "app.bsky.embed.recordWithMedia#view") return mediaPreviews(embed.media);
  let images = [];
  if (embed.$type === "app.bsky.embed.images#view") images = embed.images;
  if (embed.$type === "app.bsky.embed.gallery#view") {
    images = embed.items.filter(item => item.$type === "app.bsky.embed.gallery#viewImage");
  }
  if (embed.$type === "app.bsky.embed.video#view") images = [embed];
  return images.flatMap(image => {
    const url = image.thumb || image.thumbnail || image.fullsize;
    return url ? [{ url, alt: typeof image.alt === "string" ? image.alt : "" }] : [];
  });
}
