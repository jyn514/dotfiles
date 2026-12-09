# Send, reply, or clarify

Read before sending a message, replying to a delivered author, or arranging a callback.
Apply the [common authority and identity rules](../SKILL.md) first.
For manager-delivered worker replies, also read [worker integration](workers.md).

## Send a direct message

Use `link_send({ to: "<terminal-name>", message: "..." })` for a direct message.
A typo, offline name, or target outside your group fails the same local check; self-targeting fails too.
Direct-send success on a client means handed to the hub, not confirmed receiver delivery.
Its UUID is `messageId` in the result.

## Reply to a delivered message

Use `link_send({ to: { authorOf: "<full-received-message-id>" }, message: "..." })` to answer a delivered message's author privately.
It resolves the author by session identity, not a remembered mutable name.
Unknown references fail; an unavailable author is never replaced by a fallback recipient.
Named sends remain connected-only.
With the updated manager bridge, an admitted stable worker author can reopen its completed conversation; failed, interrupted, suspended, and paused workers cannot reopen.
A native worker’s current group and connection intent still apply, independently of its owner’s group.
Root delivery references survive reload and resume from admitted transcript messages, but old peers may lack sufficient attribution.
Queued or cleared steering messages grant no reply permission.
Do not supply `inReplyTo` with `authorOf`; the tool supplies the reference and chooses one author.
`link_send.inReplyTo` remains unchecked correlation only; it does not select the recipient.

`link_send` always chooses one recipient. For a correction to your own active subagents, use the manager's `broadcast_subagents` when available.
Do not automatically forward received messages.

## Interpret routing results

`link_send` with `to: { authorOf: messageId }` waits at most five seconds for routing, not a model response.
Inspect `details.outcomes`: the status is `submitted`, `failed`, `skipped`, `unsupported`, or `unknown`.
`details.messageId` is the new message UUID.
Submission is transport acceptance, not model reading or completion.
Do not automatically resend when the submission outcome is unknown.
Old hubs and peers can be unsupported for author-targeted replies.

## Understand incoming delivery and callbacks

Incoming messages are batched in arrival order with full IDs and reply references when available.
Delivery steers a running receiver after current tool calls finish, or starts a turn if idle.
Manual compaction can hold the inbox; a routing receipt does not prove model admission.

If a result or confirmation is needed, request it explicitly.
An ordinary reply is not sent to a peer: use a link tool.
Continue independent work or end your turn while awaiting a callback; do not sleep or poll merely to keep a run alive.
A callback does not prove its sender is idle or has completed other work.

