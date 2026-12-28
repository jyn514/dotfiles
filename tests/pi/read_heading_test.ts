import { expect, test } from "bun:test";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { readHeadingWorker, type ReadHeadingInput } from "../../config/pi-agent/pi-extensions/read-heading.ts";

async function withRead(markdown: string, exercise: (read: (input?: Omit<ReadHeadingInput, "path">) => ReturnType<typeof readHeadingWorker>) => Promise<void>) {
  const packageDir = process.env.PI_PACKAGE_DIR;
  if (!packageDir) throw new Error("Installed Pi SDK not found; set PI_PACKAGE_DIR");
  const manifest = await Bun.file(join(packageDir, "package.json")).json();
  const piModule = pathToFileURL(join(packageDir, manifest.exports["."].import)).href;
  const cwd = await mkdtemp(join(tmpdir(), "pi-read-heading-"));
  try {
    await writeFile(join(cwd, "guide.md"), markdown);
    const ctx = {
      cwd, agentDir: cwd, piModule,
      signal: AbortSignal.timeout(5_000), model: null, session: null, onUpdate() {},
    };
    await exercise(input => readHeadingWorker({ path: "guide.md", ...input }, ctx));
  } finally {
    await rm(cwd, { force: true, recursive: true });
  }
}

test("read by heading keeps subsections and ignores headings inside code and quotes", async () => {
  const section = "## Pick\n\nBody\n\n```md\n## Pick\n## Fence\n```\n\n> ## Pick\n\n### Child\nChild body";
  const full = `[x]: https://one.example\n\n[x]: https://two.example\n\n# Guide\n${section}\n\n## Sibling\nSibling body`;
  await withRead(full, async read => {
    const result = await read({ heading: "Pick" });
    expect(result.structuredContent).toBe(`${section}\n`);
    expect(result.content).toEqual([{ type: "text", text: `${section}\n` }]);
    expect((await read()).structuredContent).toBe(full);
    await expect(read({ heading: "Fence" })).rejects.toThrow('Markdown heading "Fence" not found');
  });
});

test("read by heading supports setext and reports missing, duplicate and out-of-section requests", async () => {
  await withRead("Guide\r\n=====\r\n\r\n## Repeat\r\nFirst\r\n\r\n## Repeat\r\nSecond", async read => {
    expect((await read({ heading: "Guide", offset: 2, limit: 1 })).structuredContent).toBe("=====");
    await expect(read({ heading: "Repeat" })).rejects.toThrow("ambiguous");
    await expect(read({ heading: "Guide", offset: 9 })).rejects.toThrow("within heading");
  });
});

test("read accepts a copied Markdown link fragment, including percent-encoded Unicode", async () => {
  const heading = "This'll use _Café_, `read` and [links](https://example.test)!";
  await withRead(`# Intro\n## ${heading}\nBody\n### Child\nDetails\n## Next\nOutside`, async read => {
    const expected = `## ${heading}\nBody\n### Child\nDetails`;
    expect((await read({ heading: "#thisll-use-caf%C3%A9-read-and-links" })).structuredContent).toBe(expected);
    expect((await read({ heading: "#thisll-use-café-read-and-links" })).structuredContent).toBe(expected);
    expect((await read({ heading })).structuredContent).toBe(expected);
    await expect(read({ heading: "#missing" })).rejects.toThrow('Markdown heading anchor "#missing" not found');
    await expect(read({ heading: "#bad%" })).rejects.toThrow("invalid percent encoding");
  });
});

test("anchor numbering spans heading levels and skips anchors already in use", async () => {
  await withRead("# Examples\nfirst\n## Examples-1\nexplicit\n### Examples!\nsecond\n# Examples\nthird", async read => {
    expect((await read({ heading: "#examples-1", offset: 4, limit: 1 })).structuredContent).toBe("explicit");
    expect((await read({ heading: "#examples-2" })).structuredContent).toBe("### Examples!\nsecond");
    expect((await read({ heading: "#examples-3" })).structuredContent).toBe("# Examples\nthird");
    await expect(read({ heading: "Examples" })).rejects.toThrow("ambiguous");
  });
});

test("standalone IDs before a heading follow it and stop at the next ID group", async () => {
  const section = "## Dated section\nDetails\n### Child\nMore";
  const markdown = `# Guide\n\n<a id="current-staged-stack"></a>\n\n<a id='Current-Café'></a>\n${section}\n\n<a id="next"></a>\n\n### Anchored child\nOutside\n## Sibling\nOutside`;
  await withRead(markdown, async read => {
    for (const heading of ["#current-staged-stack", "#Current-Caf%C3%A9"]) {
      expect((await read({ heading })).structuredContent).toBe(`${section}\n`);
      expect((await read({ heading, offset: 7, limit: 1 })).structuredContent).toBe("Details");
      await expect(read({ heading, offset: 11 })).rejects.toThrow("within heading");
    }
    expect((await read({ heading: "#next" })).structuredContent).toBe("### Anchored child\nOutside");
    expect((await read({ heading: "#dated-section" })).structuredContent).toContain("### Anchored child");
  });
});

test("standalone IDs before prose stop at the next ID or the enclosing heading's sibling", async () => {
  const markdown = ["# Guide", "## Routes", "", '<a id="first"></a>', "", "First route",
    '<a id="second"></a>', "", "Second route", "### Details", "More", "## Sibling", "Outside"].join("\n");
  await withRead(markdown, async read => {
    expect((await read({ heading: "#first" })).structuredContent).toBe("First route");
    expect((await read({ heading: "#second" })).structuredContent).toBe("Second route\n### Details\nMore");
  });
});

test("standalone IDs ignore lookalikes and preserve generated heading anchors", async () => {
  const markdown = ["# Existing", "Heading body", "", "```html", '<a id="fenced"></a>', "```", "",
    '> <a id="quoted"></a>', "", '    <a id="indented"></a>', "", '<!-- <a id="comment"></a> -->', "",
    'Inline <a id="inline"></a> text', "", '<a id="existing"></a>', "", "Other body"].join("\n");
  await withRead(markdown, async read => {
    for (const id of ["fenced", "quoted", "indented", "comment", "inline"]) {
      await expect(read({ heading: `#${id}` })).rejects.toThrow("not found");
    }
    expect((await read({ heading: "#existing" })).structuredContent).toBe(markdown);
  });
});

test("a byte-limited preview can skip an oversized line and continue inside the section", async () => {
  const longLine = "é".repeat(30_000);
  await withRead(`# Target\n${longLine}\nRest\n# Sibling`, async read => {
    const oversized = await read({ heading: "Target", offset: 2, limit: 1 });
    expect(oversized.structuredContent).toBe(longLine);
    expect(oversized.content[0]).toMatchObject({ text: expect.stringContaining("same heading and offset=3") });
    expect((await read({ heading: "Target", offset: 3 })).content).toEqual([{ type: "text", text: "Rest" }]);
  });
});

test("preview continuation keeps the heading and never recommends reading past the section", async () => {
  const rows = Array.from({ length: 2050 }, (_, i) => `Line ${i + 1}`);
  await withRead(["Intro", "# Target", ...rows, "# Sibling", "Outside"].join("\n"), async read => {
    const first = await read({ heading: "Target" });
    expect(first.details?.truncation?.truncated).toBe(true);
    expect(first.content[0]).toMatchObject({ text: expect.stringContaining("same heading and offset=2002") });
    expect(first.structuredContent).toBe(["# Target", ...rows].join("\n"));
    const rest = await read({ heading: "Target", offset: 2002 });
    expect(rest.content).toEqual([{ type: "text", text: rows.slice(1999).join("\n") }]);
    const limited = await read({ heading: "Target", limit: 1 });
    expect(limited.structuredContent).toBe("# Target");
    expect(limited.content[0]).toMatchObject({ text: expect.stringContaining("same heading and offset=3") });
  });
});
