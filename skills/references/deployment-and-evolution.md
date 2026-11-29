# Deployment and evolution

Use these checks when components update independently, persisted state outlives code, or live work can survive a deployment.
They apply to architecture decisions and operator workflows; they do not require support for version combinations outside the task's requirements.

## Coherent revisions, persistent effects

Apply [Compatibility](code-structure.md#compatibility) to establish what deploys together, persists, or upgrades independently.
Trace required old/new pairs and persisted-data transitions through release order, interrupted migration, and rollback where applicable.
Reverting code may not undo data changes.
Name rollout or migration decisions needed to preserve data or authority before endorsing the boundary; mixed-version support needs an actual requirement.

An [atomic commit](../commit-quality/SKILL.md#atomic-commits) can keep a reader, writer, and their tests coherent without making their operating transitions happen together.
Suppose a writer stores durations in seconds and a reader assumes that unit.
A new format uses explicitly tagged milliseconds; the old reader still interprets the number as seconds.
If all readers and writers can stop for a planned update, coordinated replacement can convert the stored records and replace both executables without supporting concurrent old and new versions.
That removes transitional combinations and code to maintain.
It still needs an interruption policy: conversion can stop halfway, and reinstalling the old reader cannot make converted records mean seconds again.
A coherent revision is useful for reviewing and reverting source; persisted effects have their own recovery conditions.

Change the operating requirement: writes must continue while replicas update separately.
Readers that accept both old seconds records and tagged millisecond records can span that transition.
Once every required reader has that capability, writers can begin emitting the new format without stranding old records or new ones.
Keeping both formats readable can also permit reverting a writer to seconds; it does not make reverting a reader to seconds-only safe after millisecond records exist.
That flexibility costs supported combinations, checks, and transitional code whose removal depends on which readers, writers, and stored records still need it.
Where coordinated replacement meets the operating requirement, the extra flexibility may not earn those costs; where overlap is required, a single source revision cannot remove them.

## Work that outlives replacement

Identity or representation changes also affect live leases, queued work, and resumable operations.
Rewritten issue IDs can orphan a live lease, making ownership appear absent while its worker can still act.
Compare finishing and releasing old work under existing identities with translating live state.
Establish when old consumers can act or resume and which identities they use; an empty queue does not prove old work ended.
Translation must preserve ownership, continuity, and already-delivered effects; restart alone does not establish this.

## What a compatibility signal promises

Define observable guarantees before choosing compatibility signals.
Versions, schemas, fixture digests, and contract tests protect only represented behavior; timing, ordering, errors, effects, and lifecycle can escape them.
Exclude implementation details, mutable contents, and fields that cannot alter those guarantees.
Before replacing exact artifact identity or coordinated deployment with a selective check, compare false acceptance and rejection costs.
Require evidence that accepted variation preserves guarantees and rejection identifies consequential incompatibility.
Otherwise retain matched implementations or coordinated replacement rather than a weak signal or broad equality check.
