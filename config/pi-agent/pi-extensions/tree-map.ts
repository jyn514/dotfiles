import { basename } from "node:path";
import type { ExtensionAPI, SessionEntry, SessionTreeNode } from "@earendil-works/pi-coding-agent";
import {
  matchesKey,
  replaceControlCharacters,
  stripTerminalSequences,
  truncateToWidth,
  visibleWidth,
  wrapTextWithAnsi,
} from "@earendil-works/pi-tui";

const branchSpacing = 6;

type PointContent = { node: SessionTreeNode; targetId: string } | { hiddenIds: string[] };

interface Point {
  content: PointContent;
  parent?: Point;
  children: Point[];
  depth: number;
  x: number;
  active: boolean;
}

interface BranchMap {
  levels: Point[][];
  rowAtDepth: number[];
  targets: Map<string, Point>;
  width: number;
  hidden: number;
}

function directorySwitch(entry: SessionEntry): { from: string; to: string } | undefined {
  if (entry.type !== "custom_message" || entry.customType !== "sandbox-handoff") return;
  const details = entry.details;
  if (!details || typeof details !== "object" || !("previousDirectory" in details) || !("currentDirectory" in details)) return;
  const { previousDirectory: from, currentDirectory: to } = details;
  if (typeof from === "string" && from && typeof to === "string" && to && from !== to) return { from, to };
}

function isConversation(node: SessionTreeNode): boolean {
  const entry = node.entry;
  if (entry.type === "branch_summary" || entry.type === "compaction" || entry.type === "custom_message") return true;
  if (entry.type !== "message") return false;
  return entry.message.role === "user" || (
    entry.message.role === "assistant" && entry.message.content.some((part) => part.type === "text" && part.text.trim())
  );
}

// Compress stretches between forks, then assign each tip a column. Each parent
// sits over its children, so independent branches never overlap at the same depth.
function buildMap(
  roots: SessionTreeNode[], active: Set<string>, current: string | null,
  { expanded, selected, revealed }: { expanded?: boolean; selected?: string; revealed?: ReadonlySet<string> } = {},
): BranchMap {
  const points: Point[] = [];
  const levels: Point[][] = [];
  const targets = new Map<string, Point>();
  const pending: Array<{ node: SessionTreeNode; parent?: Point }> = [];
  let hidden = 0;
  let nextTipX = 0;
  const append = (content: PointContent, parent: Point | undefined, onPath: boolean): Point => {
    const depth = parent ? parent.depth + 1 : 0;
    const point: Point = {
      content, parent, children: [], depth, x: 0, active: onPath,
    };
    (levels[depth] ??= []).push(point);
    points.push(point);
    parent?.children.push(point);
    if ("targetId" in content) targets.set(content.targetId, point);
    return point;
  };
  const pushChildren = (children: SessionTreeNode[], parent?: Point) => {
    for (let i = children.length - 1; i >= 0; i--) pending.push({ node: children[i]!, parent });
  };
  pushChildren(roots);
  while (pending.length) {
    const { node: start, parent } = pending.pop()!;
    const stretch: SessionTreeNode[] = [];
    let node = start;
    while (true) {
      if (node.children.length !== 1 || node.label || node.entry.id === current || isConversation(node)) stretch.push(node);
      if (node.children.length !== 1) break;
      node = node.children[0]!;
    }
    // Show the last message as the branch tip, but retain any trailing context when jumping.
    const prior = stretch.at(-2);
    const trailingTip = prior && prior.entry.id !== current && !node.children.length && !node.label && !isConversation(node)
      ? stretch.pop()
      : undefined;
    let previous = parent;
    let skipped: string[] = [];
    let skippedActive = false;
    for (let i = 0; i < stretch.length; i++) {
      const shown = stretch[i]!;
      const id = shown.entry.id;
      const onPath = active.has(id);
      const targetId = (i === stretch.length - 1 ? trailingTip?.entry.id : undefined) ?? id;
      if (!expanded && stretch.length > 5 && i >= 2 && i < stretch.length - 2
        && !shown.label && id !== current && targetId !== selected && !revealed?.has(targetId) && !directorySwitch(shown.entry)) {
        skipped.push(targetId);
        skippedActive ||= onPath;
        continue;
      }
      if (skipped.length) {
        previous = append({ hiddenIds: skipped }, previous, skippedActive);
        hidden += skipped.length;
        skipped = [];
        skippedActive = false;
      }
      previous = append({ node: shown, targetId }, previous, onPath);
    }
    if (node.children.length) {
      pushChildren(node.children, previous);
    } else {
      previous!.x = nextTipX;
      nextTipX += branchSpacing;
    }
  }
  for (let i = points.length - 1; i >= 0; i--) {
    const point = points[i]!;
    const last = point.children.at(-1);
    if (last) {
      point.x = Math.round((point.children[0]!.x + last.x) / 2);
    }
  }
  let row = 0;
  const rowAtDepth = levels.map((level) => {
    const start = row;
    // Straight runs use adjacent rows. A fork needs another row for the crossbar.
    row += level.some((point) => point.children.length > 1) ? 2 : 1;
    return start;
  });
  return { levels, rowAtDepth, targets, width: nextTipX - branchSpacing + 1, hidden };
}

function verticalNeighbor(point: Point, direction: -1 | 1): Point | undefined {
  return direction === -1 ? point.parent : point.children.find((child) => child.active) ?? point.children[0];
}

function pageNeighbor(map: BranchMap, point: Point, direction: -1 | 1, rows: number): Point {
  const start = map.rowAtDepth[point.depth]!;
  let next: Point | undefined;
  while ((next = verticalNeighbor(point, direction))) {
    point = next;
    if (Math.abs(map.rowAtDepth[point.depth]! - start) >= rows) break;
  }
  return point;
}

function horizontalNeighbor(map: BranchMap, point: Point, direction: -1 | 1, preferredDepth: number): Point | undefined {
  // Choose the neighboring branch at the nearest fork, then find the closest
  // row in it. A descendant's column can be nearer than its parent's column.
  for (let branch: Point | undefined = point; branch; branch = branch.parent) {
    const siblings = branch.parent?.children ?? map.levels[0]!;
    const sibling = siblings[siblings.indexOf(branch) + direction];
    if (!sibling) continue;
    let level = [sibling];
    while (level[0]!.depth < preferredDepth) {
      const deeper = level.flatMap(({ children }) => children);
      if (!deeper.length) break;
      level = deeper;
    }
    return direction === -1 ? level.at(-1) : level[0];
  }

  // At a fork with nothing alongside, Left or Right can enter a child branch.
  return direction === -1 ? point.children.findLast((child) => child.x < point.x)
    : point.children.find((child) => child.x > point.x);
}

function scrollToInclude(offset: number, position: number, size: number, total: number, margin: number): number {
  return Math.max(0, Math.min(total - size, position - margin, Math.max(offset, position - size + margin + 1)));
}

function graphWindow(rows: number[], top: number, cursor: number, budget: number): { top: number; bottom: number } {
  const firstFitting = (last: number) => {
    let first = last;
    while (first > 0 && rows[last]! - rows[first - 1]! < budget) first--;
    return first;
  };
  top = Math.min(firstFitting(rows.length - 1), cursor, Math.max(top, firstFitting(cursor)));
  let bottom = top + 1;
  while (bottom < rows.length && rows[bottom]! - rows[top]! < budget) bottom++;
  return { top, bottom };
}

function marker(point: Point, current: string | null): string {
  if ("hiddenIds" in point.content) return "⋮";
  if (point.content.targetId === current) return "◆";
  const entry = point.content.node.entry;
  if (entry.type === "message" && entry.message.role === "user") return "○";
  if (entry.type === "message" && entry.message.role === "assistant") return "●";
  return "◇";
}

// Which sides a connector touches: left, right, parent (up), child (down).
const connector = [" ", "─", "─", "─", "│", "┘", "└", "┴", "│", "┐", "┌", "┬", "│", "┤", "├", "┼"];

function drawCaptions(
  layer: Point[], cells: string[], left: number, paint: (text: string, active: boolean) => string,
): void {
  const captions: Array<{ x: number; active: boolean; label: string }> = [];
  for (const { x, children, content, active } of layer) {
    if (x < left || x >= left + cells.length || !("node" in content)) continue;
    const handoff = directorySwitch(content.node.entry);
    const destination = handoff ? `cd → ${basename(handoff.to) || handoff.to}` : undefined;
    const label = children.length > 1 ? content.node.label : undefined;
    const text = destination && label ? `${destination} · ${label}` : destination ?? label;
    if (!text) continue;
    const caption = singleLine(text);
    if (caption) captions.push({ x, active, label: caption });
  }
  if (!captions.length) return;

  // Reserve bracket space whether or not a node is selected so labels stay put as the cursor moves.
  const occupied = Array<boolean>(cells.length).fill(false);
  for (const { x } of layer) {
    for (let at = Math.max(0, x - left - 1); at <= Math.min(cells.length - 1, x - left + 1); at++) occupied[at] = true;
  }
  const available = (start: number, direction: -1 | 1) => {
    let count = 0;
    for (let at = start; at >= 0 && at < cells.length && !occupied[at]; at += direction) count++;
    return count;
  };

  for (const { x, label, active } of captions) {
    const width = visibleWidth(label);
    const at = x - left;
    const before = available(at - 3, -1);
    const after = available(at + 3, 1);
    const useRight = after >= width || after >= before;
    const room = useRight ? after : before;
    if (room < Math.min(4, width)) continue;
    const text = truncateToWidth(label, room, "…");
    const columns = visibleWidth(text);
    const start = useRight ? at + 3 : at - 2 - columns;
    for (let col = start; col < start + columns; col++) {
      occupied[col] = true;
      cells[col] = "";
    }
    cells[start] = paint(text, active);
    if (start > 0) occupied[start - 1] = true;
    if (start + columns < cells.length) occupied[start + columns] = true;
  }
}

function graphLines(
  map: BranchMap, selected: Point, current: string | null, view: { left: number; top: number; width: number; bottom: number },
  paint: (glyph: string, active: boolean) => string,
): string[] {
  const { left, top, width, bottom } = view;
  const right = left + width;
  const lines: string[] = [];
  for (let depth = top; depth < bottom; depth++) {
    const layer = map.levels[depth]!;
    const nodes = Array<string>(width).fill(" ");
    const needsEdges = depth + 1 < bottom && map.rowAtDepth[depth + 1]! - map.rowAtDepth[depth]! > 1;
    const edges = needsEdges ? Array<string>(width).fill(" ") : undefined;
    for (const point of layer) {
      const at = point.x - left;
      if (at >= 0 && at < width) {
        nodes[at] = paint(marker(point, current), point.active || point === selected);
        if (point === selected) {
          if (at > 0) nodes[at - 1] = paint("[", true);
          if (at < width - 1) nodes[at + 1] = paint("]", true);
        }
      }
      if (!edges || !point.children.length) continue;
      const from = Math.min(point.x, point.children[0]!.x);
      const to = Math.max(point.x, point.children.at(-1)!.x);
      if (from >= right || to < left) continue;
      const childColumns = new Set(point.children.map((child) => child.x));
      const activeChild = point.children.find((child) => child.active);
      for (let x = Math.max(from, left); x <= Math.min(to, right - 1); x++) {
        const mask = Number(x > from) | (Number(x < to) << 1) | (Number(x === point.x) << 2) | (Number(childColumns.has(x)) << 3);
        const onPath = activeChild && x >= Math.min(point.x, activeChild.x) && x <= Math.max(point.x, activeChild.x);
        edges[x - left] = paint(connector[mask]!, !!onPath);
      }
    }
    drawCaptions(layer, nodes, left, paint);
    lines.push(nodes.join(""));
    if (edges) lines.push(edges.join(""));
  }
  return lines;
}

function singleLine(value: string): string {
  return replaceControlCharacters(stripTerminalSequences(value)).trim();
}

function previewText(content: string | Array<{ type: string; text?: string }>): string {
  return singleLine(typeof content === "string" ? content : content
    .flatMap((part) => part.type === "text" ? [part.text] : []).join(" "));
}

function describe(entry: SessionEntry): { kind: string; text: string; editsPrompt?: boolean } {
  if (entry.type === "branch_summary") return { kind: "Branch summary", text: singleLine(entry.summary) };
  if (entry.type === "compaction") return { kind: "Compaction", text: singleLine(entry.summary) };
  if (entry.type === "custom_message") {
    const handoff = directorySwitch(entry);
    if (handoff) return { kind: "Directory switch", text: singleLine(`${handoff.from} → ${handoff.to}`), editsPrompt: true };
    return { kind: "Custom message", text: previewText(entry.content), editsPrompt: true };
  }
  if (entry.type !== "message") return { kind: "Session checkpoint", text: "" };
  const { message } = entry;
  if (message.role === "user" || message.role === "assistant") {
    return { kind: message.role === "user" ? "You" : "Assistant", text: previewText(message.content), editsPrompt: message.role === "user" };
  }
  return { kind: message.role === "toolResult" ? "Tool activity" : "Session checkpoint", text: "" };
}

export default function treeMap(pi: ExtensionAPI) {
  pi.registerCommand("tree-map", {
    description: "See conversation branches and jump to a point",
    handler: async (_args, ctx) => {
      if (ctx.mode !== "tui") return;
      const roots = ctx.sessionManager.getTree();
      if (!roots.length) {
        ctx.ui.notify("No conversation to map yet", "info");
        return;
      }
      const current = ctx.sessionManager.getLeafId();
      const active = new Set(ctx.sessionManager.getBranch().map((entry) => entry.id));
      const overview = buildMap(roots, active, current);
      const target = await ctx.ui.custom<string | undefined>((tui, theme, keys, done) => {
        let expanded = false;
        let map = overview;
        let cursor = (current ? map.targets.get(current) : undefined) ?? map.levels[0]![0]!;
        let top = 0;
        let left = 0;
        let preferredDepth = cursor.depth;
        let pageRows = 1;
        const revealed = new Set<string>();
        const rebuild = (selected: string) => {
          map = buildMap(roots, active, current, { expanded, selected, revealed });
          cursor = map.targets.get(selected)!;
          preferredDepth = cursor.depth;
        };

        return {
          render(width) {
            const height = tui.terminal.rows;
            const framed = width >= 24 && height >= 12;
            const innerWidth = framed ? width - 2 : width;
            const previewRows = height >= 14 ? 3 : height >= 9 ? 1 : 0;
            const fixedRows = (framed ? 2 : 0) + (previewRows ? previewRows + 2 : 0) + (height >= 9 ? 3 : 2);
            pageRows = Math.max(1, height - fixedRows);
            const window = graphWindow(map.rowAtDepth, top, cursor.depth, pageRows);
            top = window.top;
            // Leave room for selection brackets even when the map pans to an edge.
            const margin = innerWidth >= 3 ? 1 : 0;
            const graphWidth = innerWidth - 2 * margin;
            const centered = map.width <= graphWidth;
            left = centered
              ? -Math.floor((graphWidth - map.width) / 2)
              : scrollToInclude(left, cursor.x, graphWidth, map.width, Math.min(2, Math.floor((graphWidth - 1) / 2)));
            const horizontal = [left > 0 ? "←" : "", left + graphWidth < map.width ? "→" : ""].join("");
            const vertical = [top > 0 ? "↑" : "", window.bottom < map.levels.length ? "↓" : ""].join("");
            const more = horizontal || vertical ? ` · more ${horizontal}${vertical}` : "";
            const lines = [
              theme.fg("accent", ` Session tree · ${expanded ? "expanded" : "overview"}${more}`),
              ...graphLines(map, cursor, current, { left: left - margin, width: innerWidth, ...window },
                (glyph, onPath) => theme.fg(onPath ? "accent" : "dim", glyph)),
            ];
            const selection = cursor.content;
            const onGap = "hiddenIds" in selection;
            if (previewRows) {
              let heading, text;
              if (onGap) {
                const count = selection.hiddenIds.length;
                heading = `⋮ · ${count} hidden ${count === 1 ? "message" : "messages"}`;
                text = "Press Enter to reveal this stretch.";
              } else {
                const { node, targetId } = selection;
                const description = describe(node.entry);
                const action = targetId === current ? "Current point"
                  : description.editsPrompt && targetId === node.entry.id ? "Reopen in editor" : "Resume here";
                const label = node.label ? ` · ${singleLine(node.label)}` : "";
                heading = `${description.kind} · ${action}${label}`;
                text = description.text;
              }
              lines.push(theme.fg("dim", ` ── ${heading}`));
              const contentWidth = Math.max(1, innerWidth - 2);
              const preview = wrapTextWithAnsi(truncateToWidth(text, contentWidth * previewRows, "…"), contentWidth);
              for (let i = 0; i < previewRows; i++) {
                const line = preview[i] ?? "";
                lines.push(` ${i === previewRows - 1 && preview.length > previewRows ? truncateToWidth(`${line}…`, contentWidth, "…") : line}`);
              }
              const tab = expanded ? "Tab collapse" : map.hidden ? `Tab show ${map.hidden} hidden` : "Tab expand";
              lines.push(theme.fg("dim", ` ${tab} · ○ you ● reply ◆ current`));
            }
            lines.push(theme.fg("muted", ` arrows/hjkl  Enter ${onGap ? "expand" : "jump"}  q/Esc close`));
            if (height >= 9) lines.push(theme.fg("muted", " PgUp/Dn page  Home root  End current"));
            const body = lines.map((line) => truncateToWidth(line, innerWidth, "…", true));
            if (!framed) return body;
            const border = (text: string) => theme.fg("border", text);
            return [
              border(`╭${"─".repeat(innerWidth)}╮`),
              ...body.map((line) => border("│") + line + border("│")),
              border(`╰${"─".repeat(innerWidth)}╯`),
            ];
          },
          handleInput(data) {
            const point = cursor.content;
            if (matchesKey(data, "q") || matchesKey(data, "escape") || keys.matches(data, "tui.select.cancel")) {
              return done(undefined);
            }
            if (matchesKey(data, "enter") || keys.matches(data, "tui.select.confirm")) {
              if ("targetId" in point) return done(point.targetId);
              for (const id of point.hiddenIds) revealed.add(id);
              rebuild(point.hiddenIds[0]!);
            } else if (matchesKey(data, "tab")) {
              expanded = !expanded;
              if (!expanded) revealed.clear();
              rebuild("targetId" in point ? point.targetId : point.hiddenIds[0]!);
            } else {
              let next: Point | undefined;
              const horizontal = matchesKey(data, "left") || matchesKey(data, "h") ? -1
                : matchesKey(data, "right") || matchesKey(data, "l") ? 1 : 0;
              if (horizontal) {
                next = horizontalNeighbor(map, cursor, horizontal, preferredDepth);
              } else if (matchesKey(data, "home")) {
                next = cursor;
                while (next.parent) next = next.parent;
              } else if (matchesKey(data, "end")) {
                if (current) next = map.targets.get(current);
              } else if (matchesKey(data, "pageUp") || keys.matches(data, "tui.select.pageUp")) {
                next = pageNeighbor(map, cursor, -1, pageRows);
              } else if (matchesKey(data, "pageDown") || keys.matches(data, "tui.select.pageDown")) {
                next = pageNeighbor(map, cursor, 1, pageRows);
              } else if (matchesKey(data, "k") || matchesKey(data, "up") || keys.matches(data, "tui.select.up")) {
                next = verticalNeighbor(cursor, -1);
              } else if (matchesKey(data, "j") || matchesKey(data, "down") || keys.matches(data, "tui.select.down")) {
                next = verticalNeighbor(cursor, 1);
              }
              if (!next) return;
              cursor = next;
              if (!horizontal) preferredDepth = cursor.depth;
            }
            tui.requestRender();
          },
          invalidate() {},
        };
      }, { overlay: true, overlayOptions: { width: Math.max(76, overview.width + 4) } });
      if (target === undefined || target === ctx.sessionManager.getLeafId()) return;
      try {
        const result = await ctx.navigateTree(target, { summarize: false });
        if (result.cancelled) ctx.ui.notify("Tree jump cancelled", "info");
      } catch (error) {
        ctx.ui.notify(error instanceof Error ? error.message : String(error), "error");
      }
    },
  });
}
