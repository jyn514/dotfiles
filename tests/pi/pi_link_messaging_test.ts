import { afterEach, describe, expect, test } from "bun:test";
import { LinkMessaging, type LinkDelivery, type LinkMessagingOptions, type LinkOutcome, type LinkPeer, type LinkResult } from "../../tools/pi-link/messaging";

// This is a transport contract test, not proof of Pi inbox or WebSocket integration.
// The bus uses only the public module methods; roster/socket authority remains here.
class Bus {
  nodes = new Map<string, Node>();
  dropReceipts = false;
  dropWorkers = false;
  add(id: string, name: string, options: Partial<LinkMessagingOptions> = {}): Node {
    const node = new Node(this, id, name, options);
    this.nodes.set(id, node);
    return node;
  }
  peers(): LinkPeer[] {
    return [...this.nodes.values()].filter(n => n.connected).map(n => ({ name: n.name, sessionId: n.id, messagingVersion: n.version }));
  }
  hub(): Node { return this.nodes.get("hub")!; }
  dispose(): void { for (const n of this.nodes.values()) n.link.disconnect(); }
}
class Node {
  link: LinkMessaging;
  inbox: LinkDelivery[] = [];
  admitted: LinkDelivery[] = [];
  sent: unknown[] = [];
  connected = true;
  version: number | undefined = 2;
  hubSupported = true;
  enqueueFails = false;
  constructor(readonly bus: Bus, readonly id: string, public name: string, options: Partial<LinkMessagingOptions>) {
    this.link = new LinkMessaging({
      self: () => ({ name: this.name, sessionId: this.id }),
      role: () => !this.connected ? "disconnected" : this.id === "hub" ? "hub" : "client",
      peers: () => bus.peers(),
      hubSupported: () => this.hubSupported,
      testDeadlineMs: 40,
      sendHub: frame => {
        this.sent.push(structuredClone(frame));
        if (!this.connected) return false;
        bus.hub().link.handleHub(structuredClone(frame), { name: this.name, sessionId: this.id });
        return true;
      },
      sendPeer: (peer, frame) => {
        const target = bus.nodes.get(peer.sessionId);
        if (!target?.connected) return false;
        const type = (frame as any).type;
        if (type === "link_receipt" && bus.dropReceipts) return true;
        if (type === "link_workers" && bus.dropWorkers) return true;
        target.link.handleIncoming(structuredClone(frame));
        return true;
      },
      deliverRoot: message => {
        if (this.enqueueFails) throw new Error("enqueue failed");
        this.inbox.push(message);
      },
      ...options,
    });
  }
  admit(): void {
    for (const message of this.inbox.splice(0)) {
      this.admitted.push(message);
      this.link.recordDelivered(message);
    }
  }
}
function outcomes(result: LinkResult): LinkOutcome[] { return result.details.outcomes as LinkOutcome[]; }
const buses: Bus[] = [];
function setup(): Bus { const bus = new Bus(); buses.push(bus); bus.add("hub", "hub@project"); return bus; }
afterEach(() => { for (const bus of buses.splice(0)) bus.dispose(); });

describe("legacy group broadcast is retired", () => {
  for (const managed of [false, true]) test(`hub refuses old ${managed ? "worker" : "root"} broadcast`, async () => {
    const bus = setup(); const sender = bus.add("sender", "sender@project");
    const recipient = bus.add("recipient", "recipient@project");
    const frames: unknown[] = [];
    sender.link.handleIncoming = frame => { frames.push(frame); return true; };
    bus.hub().link.handleHub({ type: "link_request", messagingVersion: 2, id: "old-request",
      operation: "broadcast", message: "obsolete", includeSubagents: true,
      ...(managed ? { fromManagedWorker: { ownerSessionId: "outer", workerId: "child", taskName: "worker" } } : {}),
    }, { name: sender.name, sessionId: sender.id });
    expect(frames).toEqual([expect.objectContaining({ type: "link_receipt", id: "old-request",
      outcomes: [expect.objectContaining({ status: "unsupported", reason: "broadcast_removed" })], empty: false })]);
    expect(bus.hub().inbox).toEqual([]);
    expect(recipient.inbox).toEqual([]);
    expect(recipient.sent).toEqual([]);
  });
  test("updated client drops old hub's live group and worker copies", async () => {
    const bus = setup(); let workerCalls = 0;
    const received = bus.add("received", "received@project", { workers: {
      reply: async () => { workerCalls++; return { status: "submitted" }; },
    } });
    const message = { from: bus.hub().name, fromSessionId: "hub", id: "marked", content: "obsolete", broadcast: true };
    received.link.handleIncoming({ type: "link_delivery", messagingVersion: 2, message });
    received.link.handleIncoming({ type: "link_workers", messagingVersion: 2, message, requestId: "old-fanout" });
    received.link.handleIncoming({ type: "link_workers", messagingVersion: 2,
      message: { ...message, broadcast: undefined }, requestId: "unaddressed-worker" });
    received.link.handleIncoming({ type: "link_workers", messagingVersion: 2, message, requestId: "marked-worker",
      workerId: "child", taskName: "child" });
    await Promise.resolve();
    expect(received.inbox).toEqual([]);
    expect(workerCalls).toBe(0);
    expect(received.sent).toEqual([]);
  });
});

describe("delivered-reference reply permission", () => {
  test("direct chats and chained replies route by session through rename and name reuse", async () => {
    const bus = setup(); const a = bus.add("a", "original@project"); const b = bus.add("b", "b@project");
    // Parent legacy chat integration supplies an authoritative author session ID.
    b.link.recordDelivered({ from: a.name, fromSessionId: "a", id: "direct-id", content: "direct" });
    a.name = "renamed@project";
    const impostor = bus.add("impostor", "original@project");
    const first = await b.link.reply({ replyTo: "direct-id", message: "clarify" });
    expect(outcomes(first)).toEqual([{ kind: "root", name: "renamed@project", sessionId: "a", status: "submitted" }]);
    expect(impostor.inbox).toEqual([]);
    a.admit();
    const answer = await a.link.reply({ replyTo: first.details.messageId as string, message: "answer" });
    expect(b.inbox[0]).toMatchObject({ id: answer.details.messageId, replyTo: first.details.messageId, fromSessionId: "a", content: "answer" });
    b.admit();
    const third = await b.link.reply({ replyTo: answer.details.messageId as string, message: "thanks" });
    expect(outcomes(third)[0].sessionId).toBe("a");
    expect(first.details.messageId).not.toBe(answer.details.messageId);
  });
  test("minimal persisted references restore while malformed historical records confer no permission", async () => {
    const bus = setup(); const a = bus.add("a", "a@project");
    a.link.restoreDelivered([null, { id: "malformed", from: "hub@project", content: "" },
      { id: "valid", from: "hub@project", fromSessionId: "hub", content: "" }]);
    expect(outcomes(await a.link.reply({ replyTo: "malformed", message: "no" }))[0].reason).toBe("unknown_reference");
    expect(outcomes(await a.link.reply({ replyTo: "valid", message: "yes" }))[0].status).toBe("submitted");
  });
  test("historical broadcast reference still permits one private reply", async () => {
    const bus = setup(); const a = bus.add("a", "a@project"); const b = bus.add("b", "b@project");
    b.link.restoreDelivered([{ id: "old-broadcast", from: a.name, fromSessionId: a.id, content: "historical", broadcast: true }]);
    const result = await b.link.reply({ replyTo: "old-broadcast", message: "private clarification" });
    expect(outcomes(result)).toEqual([{ kind: "root", name: a.name, sessionId: a.id, status: "submitted" }]);
    expect(a.inbox).toEqual([expect.objectContaining({ replyTo: "old-broadcast", content: "private clarification" })]);
    expect(a.inbox[0].broadcast).toBeUndefined();
    expect(bus.hub().inbox).toEqual([]);
  });
  test.each([
    ["offline", "offline"], ["group", "outside_group"], ["unsupported", "peer_unsupported"],
  ])("reply refuses %s original author without name fallback", async (change, reason) => {
    const bus = setup(); const a = bus.add("a", "old@project"); const b = bus.add("b", "b@project");
    b.link.recordDelivered({ from: a.name, fromSessionId: "a", id: "received", content: "hello" });
    if (change === "offline") a.connected = false;
    if (change === "group") a.name = "new@other";
    if (change === "unsupported") a.version = 0;
    const replacement = bus.add("replacement", "old@project");
    const result = await b.link.reply({ replyTo: "received", message: "reply" });
    expect(outcomes(result)[0].reason).toBe(reason); expect(replacement.inbox).toEqual([]);
  });
  test("unknown UUID never emits a request; disconnect retains references but reset revokes them", async () => {
    const bus = setup(); const a = bus.add("a", "a@project");
    const unknown = await a.link.reply({ replyTo: "guessed", message: "hello" });
    expect(outcomes(unknown)[0].reason).toBe("unknown_reference"); expect(a.sent).toEqual([]);
    expect(unknown.content[0].text).toContain("failed (unknown_reference)");
    expect(unknown.details.error).toBe("unknown_reference");
    expect(unknown.isError).toBe(true);
    a.link.recordDelivered({ from: bus.hub().name, fromSessionId: "hub", id: "received", content: "hello" });
    a.link.disconnect();
    expect(outcomes(await a.link.reply({ replyTo: "received", message: "reply" }))[0].status).toBe("submitted");
    a.link.reset();
    expect(outcomes(await a.link.reply({ replyTo: "received", message: "reply" }))[0].reason).toBe("unknown_reference");
  });
});

describe("bounded receipts and owner-only worker boundary", () => {
  test("local author admission failure reports a failed submission", async () => {
    const bus = setup(); const a = bus.add("a", "a@project");
    bus.hub().enqueueFails = true;
    a.link.recordDelivered({ id: "received", from: bus.hub().name, fromSessionId: "hub", content: "hello" });
    expect(outcomes(await a.link.reply({ replyTo: "received", message: "reply" }))[0])
      .toMatchObject({ status: "failed", reason: "root_send_failed" });
  });
  test("unsupported hub is explicit and sends nothing", async () => {
    const bus = setup(); const a = bus.add("a", "a@project"); a.hubSupported = false;
    a.link.recordDelivered({ id: "received", from: bus.hub().name, fromSessionId: "hub", content: "hello" });
    const result = await a.link.reply({ replyTo: "received", message: "reply" });
    expect(outcomes(result)[0]).toMatchObject({ status: "unsupported", reason: "hub_unsupported" });
    expect(result.details.error).toBe("hub_unsupported");
    expect(result.isError).toBe(true);
    expect(result.content[0].text).toContain("unsupported (hub_unsupported)");
    expect(a.sent).toEqual([]);
  });
  test("a reply with a lost receipt still names its single resolved destination", async () => {
    const bus = setup(); const a = bus.add("a", "a@project"); bus.dropReceipts = true;
    a.link.recordDelivered({ id: "received", from: "hub@project", fromSessionId: "hub", content: "hello" });
    const result = await a.link.reply({ replyTo: "received", message: "reply" });
    expect(result.content[0].text).toContain("Reply destination: root hub@project (session hub)");
    expect(result.content[0].text).toContain("Submission outcome is unknown");
    expect(result.details.error).toBe("routing_deadline");
    expect(result.details.messageId).toBeString();
    expect(bus.hub().inbox[0].id).toBe(result.details.messageId);
  });
  test("disconnect resolves pending unknown; abort before send is skipped", async () => {
    const bus = setup(); const a = bus.add("a", "a@project"); bus.dropReceipts = true;
    a.link.recordDelivered({ id: "received", from: bus.hub().name, fromSessionId: "hub", content: "hello" });
    const pending = a.link.reply({ replyTo: "received", message: "reply" }); a.link.disconnect();
    expect(outcomes(await pending)[0]).toMatchObject({ status: "unknown", reason: "disconnected" });
    const abort = new AbortController(); abort.abort();
    expect(outcomes(await a.link.reply({ replyTo: "received", message: "never" }, abort.signal))[0].status).toBe("skipped");
    expect(a.sent).toHaveLength(1);
  });
  test("lost worker receipt reports an unknown outcome only for that worker", async () => {
    const bus = setup(); const owner = bus.add("owner", "owner@project"); bus.dropWorkers = true;
    const receiver = bus.hub();
    receiver.link.recordDelivered({ id: "question", from: owner.name, fromSessionId: owner.id, content: "question",
      fromWorker: { ownerSessionId: owner.id, workerId: "child", taskName: "clarifier" } });
    const result = await receiver.link.reply({ replyTo: "question", message: "answer" });
    expect(outcomes(result)).toEqual([expect.objectContaining({ kind: "worker", workerId: "child",
      status: "unknown", reason: "worker_routing_deadline" })]);
    expect(owner.inbox).toEqual([]);
  });
  test("worker-authored reference answers go only to its manager bridge destination", async () => {
    const bus = setup();
    const answers: Array<{ task: { workerId: string; taskName: string }; message: LinkDelivery }> = [];
    const owner = bus.add("owner", "owner@project", { workers: {
      reply: async (task, message) => { answers.push({ task, message }); return { status: "submitted" }; },
    } });
    // Only parent-authoritative delivered records may carry worker attribution.
    bus.hub().link.recordDelivered({ id: "worker-question", from: owner.name, fromSessionId: owner.id,
      fromWorker: { ownerSessionId: owner.id, taskName: "clarifier", workerId: "clarifier-id" }, content: "question" });
    const result = await bus.hub().link.reply({ replyTo: "worker-question", message: "answer" });
    expect(outcomes(result)).toEqual([{ kind: "worker", name: owner.name, sessionId: owner.id, taskName: "clarifier", workerId: "clarifier-id", status: "submitted" }]);
    expect(answers).toHaveLength(1); expect(answers[0].task).toEqual({ taskName: "clarifier", workerId: "clarifier-id" });
    expect(answers[0].message).toMatchObject({ id: result.details.messageId, replyTo: "worker-question", fromSessionId: "hub" });
    expect(result.content[0].text).toContain("worker clarifier (worker ID clarifier-id; owner owner@project, session owner): submitted");
    expect(owner.inbox).toEqual([]);
  });
  test("worker display-name reuse cannot replace the delivered stable worker ID", async () => {
    const bus = setup();
    const live = { workerId: "new-worker-id", taskName: "reused-task" };
    const attempted: string[] = [];
    const owner = bus.add("owner", "owner@project", { workers: {
      reply: async worker => {
        attempted.push(worker.workerId);
        return worker.workerId === live.workerId
          ? { status: "submitted" }
          : { status: "skipped", reason: "worker_unavailable" };
      },
    } });
    bus.hub().link.recordDelivered({ id: "old-worker-question", from: owner.name, fromSessionId: owner.id,
      fromWorker: { ownerSessionId: owner.id, taskName: live.taskName, workerId: "old-worker-id" }, content: "question" });
    const result = await bus.hub().link.reply({ replyTo: "old-worker-question", message: "answer" });
    expect(attempted).toEqual(["old-worker-id"]);
    expect(outcomes(result)[0]).toMatchObject({ workerId: "old-worker-id", taskName: live.taskName, status: "skipped", reason: "worker_unavailable" });
    expect(owner.inbox).toEqual([]);
  });
  test("name-only historical worker references confer no reply permission", async () => {
    const bus = setup(); const owner = bus.add("owner", "owner@project");
    bus.hub().link.recordDelivered({ id: "name-only", from: owner.name, fromSessionId: owner.id,
      fromWorker: { ownerSessionId: owner.id, taskName: "reused-task" }, content: "question" });
    const result = await bus.hub().link.reply({ replyTo: "name-only", message: "answer" });
    expect(outcomes(result)[0].reason).toBe("unknown_reference");
    expect(owner.inbox).toEqual([]);
  });
  test("absent worker reply bridge is unsupported, never delivered to the owner model", async () => {
    const bus = setup(); const owner = bus.add("owner", "owner@project");
    bus.hub().link.recordDelivered({ id: "worker-question", from: owner.name, fromSessionId: owner.id,
      fromWorker: { ownerSessionId: owner.id, taskName: "clarifier", workerId: "clarifier-id" }, content: "question" });
    const result = await bus.hub().link.reply({ replyTo: "worker-question", message: "answer" });
    expect(outcomes(result)[0]).toMatchObject({ kind: "worker", taskName: "clarifier", status: "unsupported", reason: "worker_integration_unavailable" });
    expect(owner.inbox).toEqual([]);
  });
});


describe("manager-authoritative worker replies", () => {
  test("child-only reference routes via hub preserving worker identity and private stable-ID answer", async () => {
    const bus = setup(); const author = bus.add("author", "author@project");
    const answers: any[] = [];
    const owner = bus.add("owner", "owner@project", { workers: {
      reply: async (worker, message) => { answers.push({ worker, message }); return { status: "submitted" }; },
    } });
    const reference = { from: author.name, fromSessionId: author.id, id: "child-only", content: "correction" };
    const worker = { workerId: "stable-child", taskName: "reused-display" };
    const question = await owner.link.replyFromWorker(worker, reference, "which case?");
    expect(outcomes(question)[0].status).toBe("submitted");
    expect(author.inbox[0].fromWorker).toEqual({ ...worker, ownerSessionId: owner.id });
    expect(author.inbox[0].answer).toBe(false);
    expect(bus.hub().inbox).toEqual([]); expect(owner.inbox).toEqual([]);
    author.admit();
    const answer = await author.link.reply({ replyTo: question.details.messageId as string, message: "only direct cases" });
    expect(outcomes(answer)[0]).toMatchObject({ workerId: worker.workerId, status: "submitted" });
    expect(answers[0].worker).toEqual(worker);
    expect(owner.inbox).toEqual([]);
  });
  test("worker integration is discovered independently for each private reply", async () => {
    const bus = setup(); let installed = false;
    const owner = bus.add("owner", "owner@project", { workers: () => installed ? { reply: async () => ({ status: "submitted" }) } : undefined });
    const receiver = bus.hub();
    receiver.link.recordDelivered({ id: "question", from: owner.name, fromSessionId: owner.id, content: "question",
      fromWorker: { ownerSessionId: owner.id, workerId: "child", taskName: "clarifier" } });
    expect(outcomes(await receiver.link.reply({ replyTo: "question", message: "first" }))[0])
      .toMatchObject({ status: "unsupported", reason: "worker_integration_unavailable" });
    installed = true;
    expect(outcomes(await receiver.link.reply({ replyTo: "question", message: "second" }))[0].status).toBe("submitted");
    expect(owner.inbox).toEqual([]);
  });
  test("wire worker attribution cannot claim another owner", async () => {
    const bus = setup(); const owner = bus.add("owner", "owner@project");
    bus.hub().link.handleHub({ type: "link_request", messagingVersion: 2, id: "forged-worker", operation: "reply", message: "fake", replyTo: "ref", destination: { name: "hub@project", sessionId: "hub" }, fromWorker: { workerId: "id", taskName: "name", ownerSessionId: "another" } }, { name: owner.name, sessionId: owner.id });
    await Promise.resolve(); expect(bus.hub().inbox).toEqual([]);
  });
});


describe("native worker lifecycle locators", () => {
  const locator = { ownerSessionId: "owner", workerId: "stable-worker", taskName: "display-only" };
  const reference = { from: "native@children", fromSessionId: "native-session", id: "native-ping", content: "ping", fromManagedWorker: locator };

  test("connected native authors retain ordinary endpoint routing with an old owner integration", async () => {
    const bus = setup(); const requester = bus.add("requester", "requester@children");
    const owner = bus.add("owner", "owner@owners");
    const child = bus.add("native-session", "renamed@children");
    requester.link.recordDelivered(reference);
    const result = await requester.link.reply({ replyTo: reference.id, message: "ordinary active followup" });
    expect(result.details.operation).toBe("reply");
    expect(outcomes(result)).toEqual([{ kind: "root", name: child.name, sessionId: child.id, status: "submitted" }]);
    expect(child.inbox[0].content).toBe("ordinary active followup");
    expect(owner.inbox).toEqual([]);
  });

  test("offline native control uses only the native callback and does not derive answer policy from correlation", async () => {
    const bus = setup(); const requester = bus.add("requester", "requester@children");
    const calls: any[] = []; let legacyCalls = 0;
    const owner = bus.add("owner", "owner@owners", { workers: {
      reply: async () => { legacyCalls++; return { status: "submitted" }; },
      replyNative: async (worker, message) => { calls.push({ worker, message }); return { status: "unknown", reason: "admission_unknown" }; },
    } });
    requester.link.restoreDelivered([reference]);
    const result = await requester.link.reply({ replyTo: reference.id, message: "new request" });
    expect(result.details.operation).toBe("native_reply");
    expect(outcomes(result)[0]).toMatchObject({ workerId: locator.workerId, status: "unknown", reason: "admission_unknown" });
    expect(calls).toHaveLength(1); expect(legacyCalls).toBe(0);
    expect(calls[0].worker).toEqual({ workerId: locator.workerId, taskName: locator.taskName, nativeSessionId: reference.fromSessionId, nativeName: reference.from });
    expect(calls[0].message.replyTo).toBe(reference.id);
    expect(calls[0].message.answer).toBeUndefined();
    expect(owner.inbox).toEqual([]);
  });

  test("an old integration cannot reinterpret native control as legacy worker delivery", async () => {
    const bus = setup(); const requester = bus.add("requester", "requester@children");
    let calls = 0;
    bus.add("owner", "owner@owners", { workers: { reply: async () => { calls++; return { status: "submitted" }; } } });
    requester.link.recordDelivered(reference);
    expect(outcomes(await requester.link.reply({ replyTo: reference.id, message: "no downgrade" }))[0])
      .toMatchObject({ status: "unsupported", reason: "native_worker_integration_unavailable" });
    expect(calls).toBe(0);
  });

  test("helper attribution cannot become a wake request for its native owner", async () => {
    const bus = setup(); let nativeCalls = 0;
    const outer = bus.add("outer", "outer@owners", { workers: {
      reply: async () => ({ status: "submitted" }),
      replyNative: async () => { nativeCalls++; return { status: "submitted" }; },
    } });
    const ownerLocator = { ownerSessionId: outer.id, workerId: "owner-worker", taskName: "owner" };
    const owner = bus.add("owner", "owner@project", { managedWorker: () => ownerLocator });
    const helper = { workerId: "helper-worker", taskName: "helper" };
    await owner.link.replyFromWorker(helper, { from: bus.hub().name, fromSessionId: bus.hub().id, id: "root-reference", content: "request" }, "helper question");
    const admitted = bus.hub().inbox[0];
    expect(admitted.fromWorker).toEqual({ ...helper, ownerSessionId: owner.id });
    // An extra endpoint locator cannot supersede authoritative helper identity.
    bus.hub().link.recordDelivered({ ...admitted, fromManagedWorker: ownerLocator });
    bus.nodes.delete(owner.id);
    const result = await bus.hub().link.reply({ replyTo: admitted.id, message: "helper answer" });
    expect({ operation: result.details.operation, outcomes: outcomes(result), nativeCalls }).toMatchObject({
      operation: "reply", nativeCalls: 0, outcomes: [{ workerId: helper.workerId, status: "failed", reason: "offline" }],
    });
    expect(admitted.fromManagedWorker).toBeUndefined();
  });

  test("automatic endpoint answers explicitly disable another answer regardless of their correlation", async () => {
    const bus = setup(); const author = bus.add("author", "author@children");
    const child = bus.add("native-session", "native@children", { managedWorker: () => locator });
    const result = await child.link.replyFromEndpoint({ from: author.name, fromSessionId: author.id, id: "request-id", content: "request" }, "private final");
    expect(outcomes(result)[0].status).toBe("submitted");
    expect(author.inbox[0]).toMatchObject({ answer: false, replyTo: "request-id", fromSessionId: child.id, fromManagedWorker: locator });
    expect(bus.hub().inbox).toEqual([]);
  });
});

test("v1 messaging peers cannot silently downgrade worker attribution to a root author", async () => {
  const bus = setup(); const old = bus.add("old", "old@project"); old.version = 1;
  const owner = bus.add("owner", "owner@project");
  const result = await owner.link.replyFromWorker({ workerId: "child", taskName: "child" },
    { from: old.name, fromSessionId: old.id, id: "old-ref", content: "old correction" }, "question");
  expect(outcomes(result)[0]).toMatchObject({ status: "unsupported", reason: "peer_unsupported" });
  expect(old.inbox).toEqual([]);
});
