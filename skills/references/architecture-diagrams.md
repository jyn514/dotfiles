# Architecture diagrams

Use the [rendering check](#check-the-story-then-the-rendering) for any diagram the reader will see.
Use the tracing and arrow guidance when the diagram explains dependencies, process boundaries, or interfaces.
Keep the requested diagram format.

## Trace the operation before drawing it

Start with one ordinary operation the reader cares about, such as a CLI command.
Use the [caller-to-result trace](../architecture-design/SKILL.md#trace-the-smallest-complete-solution) to find the entry point,
then check the launch, call, read, and write sites that the figure will depict.
For each boundary, identify the actor, the other endpoint, and what crosses it: a function call, subprocess arguments and stdout, a shared file, or a protocol message.

Distinguish **current behavior**, **behavior exercised by a test or prototype**, and **proposed behavior**.
A test harness that launches two programs belongs in a diagram of the test, not the proposed product.
If the product diagram needs a producer, account for who starts it or which external actor supplies its output.
If that decision is open, mark the missing owner.
Ask the user to settle it when it changes the operation the diagram is meant to explain; don't assign it silently or show an incomplete path as complete.

A separately released library is not necessarily a separate process.
Group code that runs together when showing IPC, including dynamically or statically linked libraries.
Give subprocesses, other services, and files their own visual roles.
Preserve project boundaries when they explain versioning or ownership, but don't use release boundaries as process boundaries.

## Choose the arrow convention

Keep component names in boxes and put interactions on edges.
For example, replacing a checker and its report generator with one box labeled “checker starts generator and reads its report” hides both the subprocess launch and the file handoff.
Keep the two boxes and the file node; shorten labels or reroute the edges before removing a relationship the reader came to see.

- **Dependency or call view:** caller → code it calls or depends on. Label what it requests, not the direction its result travels.
- **Dataflow view:** producer → data or consumer. Label the value that moves. Don't draw a reference to a library as if it were transmitted data.
- **Process and file view:** actor → resource or process it acts on. Label the action: *spawns*, *reads*, *writes*, or *calls*.
  Both the reader and writer can point to the same file; the labels distinguish them.

Use one interpretation per view.
If the direction could be read another way, clarify it with an edge label or a short legend visible to the reader, not just a comment in the diagram source.
If readers need two different views, use separate diagrams rather than changing arrow meaning mid-path.

## Check the story, then the rendering

Follow the arrows in the source as the reader would.
Can you name who starts every process needed for this operation, where each cross-process result goes, and how the consumer gets it?
Is a planned call shown only in the proposed view?
If you replaced a node or removed a launcher, trace the entry point again before rendering.

For a current/proposed pair, keep equivalent actors and interfaces recognizable.
The reader should be able to name what changed, what stayed put, and which new handoff makes the proposal work.
Then check the rendered labels and edges at the intended size.
Check the surface where the reader will see the diagram, including the chat panel for an inline diagram.
At narrow widths, stack flows vertically or split comparisons into diagrams with the same actors and arrow convention.
If you cannot preview the target renderer, use a compact layout and identify the rendering check as unverified.

### Example: replacing a report generator

A test script runs a new generator and then an unchanged checker.
The generator writes a report to disk, and the checker loads it through a linked parser.
In a **test** diagram, the script starts both.
Neither the checker nor the parser calls the generator.

In a **proposed product** diagram where the checker owns generation, the checker spawns the generator, the generator writes the report, and the checker reads it.
Draw the parser inside the checker process and omit the test script.
If the proposed product instead accepts only prebuilt reports, show the report as an external input; the checker does not start a generator at all.
