import { readdir, readFile, stat } from "node:fs/promises";
import { join } from "node:path";
import { getAgentDir, parseSessionEntries, type ExtensionAPI, type FileEntry } from "@earendil-works/pi-coding-agent";

const timeZone = "Europe/Amsterdam";
const minute = 60_000;
const hour = 60 * minute;
const dayStartHour = 3;
const continuousGap = 10 * minute;
const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone,
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const calendar = new Intl.DateTimeFormat("en-GB", {
  timeZone,
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "numeric",
  hourCycle: "h23",
});

function amsterdamDayStart(now: number): number {
  const parts = Object.fromEntries(calendar.formatToParts(now).map(({ type, value }) => [type, Number(value)]));
  const utcAnchor = Date.UTC(parts.year, parts.month - 1,
    parts.day - Number(parts.hour < dayStartHour), dayStartHour);
  // 03:00 UTC is on the same local date and on the same side of Amsterdam's
  // clock change as 03:00 local, even on the two daylight-saving change days.
  const offset = (Number(clock.format(utcAnchor).split(":")[0]) - dayStartHour) * hour;
  return utcAnchor - offset;
}

function userMessageTimes(entries: readonly FileEntry[], earliest: number, now: number): number[] {
  return entries.flatMap((entry) => {
    if (entry?.type !== "message" || entry.message?.role !== "user") return [];
    const { timestamp } = entry.message;
    return Number.isFinite(timestamp) && timestamp > earliest && timestamp <= now ? [timestamp] : [];
  });
}

async function ifPresent<T>(read: () => Promise<T>): Promise<T | undefined> {
  try {
    return await read();
  } catch (error) {
    // A fresh profile may have no history; files may also be deleted mid-scan.
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
}

async function savedMessageTimes(earliest: number, now: number): Promise<number[]> {
  const root = join(getAgentDir(), "sessions");
  const projects = await ifPresent(() => readdir(root, { withFileTypes: true }));
  const times: number[] = [];
  for (const project of projects ?? []) {
    if (!project.isDirectory() && !project.isSymbolicLink()) continue;
    const folder = join(root, project.name);
    const files = await ifPresent(() => readdir(folder, { withFileTypes: true }));
    const candidates = (files ?? []).filter((file) =>
      (file.isFile() || file.isSymbolicLink()) && file.name.endsWith(".jsonl"));
    // A resumed session can have today's messages even if it started years ago.
    const recent = await Promise.all(candidates.map(async ({ name }) => {
      const path = join(folder, name);
      const info = await ifPresent(() => stat(path));
      return info?.isFile() && info.mtimeMs >= earliest ? path : undefined;
    }));
    for (const path of recent) {
      if (!path) continue;
      const content = await ifPresent(() => readFile(path, "utf8"));
      if (content !== undefined) {
        for (const timestamp of userMessageTimes(parseSessionEntries(content), earliest, now)) times.push(timestamp);
      }
    }
  }
  return times;
}

function activeDuration(times: number[], dayStart: number): number {
  const timeline = [...new Set(times)].sort((a, b) => a - b);
  let active = 0;
  for (let index = 1; index < timeline.length; index++) {
    const previous = timeline[index - 1];
    const current = timeline[index];
    if (current > dayStart && current - previous < continuousGap) {
      active += current - Math.max(previous, dayStart);
    }
  }
  return active;
}

export default function localTime(pi: ExtensionAPI) {
  pi.on("before_agent_start", async (event, ctx) => {
    if (event.messageType !== "user") return;

    const now = Date.now();
    const dayStart = amsterdamDayStart(now);
    const earliest = dayStart - continuousGap;
    let content = `Local time: ${clock.format(now)} (${timeZone}).`;
    try {
      const times = await savedMessageTimes(earliest, now);
      for (const timestamp of userMessageTimes(ctx.sessionManager.getEntries(), earliest, now)) times.push(timestamp);
      times.push(now); // Pi records the incoming message after this hook.
      const active = activeDuration(times, dayStart);
      if (active > 10 * hour) {
        const minutes = Math.ceil(active / minute);
        content += `\nTime talking to agents since 3 AM: ${Math.floor(minutes / 60)} h ${minutes % 60} min.`;
      }
    } catch (error) {
      // A history read failure should not suppress the clock snapshot or report a false zero.
      ctx.ui.notify(`Could not estimate time talking to Pi agents: ${error instanceof Error ? error.message : String(error)}`, "warning");
    }
    event.systemPromptOptions.sections.local_time = content;
  });
}
