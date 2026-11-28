#set document(title: "Voff in Pi: Active conversations and team overview")
#set page(paper: "a4", margin: 19mm, numbering: "1")
#set text(size: 10.5pt)
#set par(spacing: 0.85em)

= Voff in Pi: Active conversations and team overview

_Interaction specification · Revised design for review_

Pi shows one active conversation: Integrator or an exact managed worker.
Show the team graph below the current conversation's input area, or below its transcript when there is no input area.
When hidden it occupies no rows. There is no permanent team widget or separate worker chooser.
Opening or hiding the graph does not switch conversations.
A focused control determines where the next key goes; the active conversation determines whose transcript you see and who receives a reply.

Use the overview to see who is waiting on whom, distinguish workers with the same role, and switch to the right person without interrupting the team.
Pi continues to own the terminal, the Integrator transcript and editor, and the current session.
The worker manager supplies live conversations, steering, and authoritative team events.
There is no second Pi root, replacement native editor, or separate terminal mode to use the team.

== Walk one live team

+ Start with a draft to Integrator and the cursor in the middle. Press `Alt+G`.
  The graph appears below the native editor and gets focus; Integrator remains active.
+ Read *Integrator → Executive → release QA*. Executive also delegated to accessibility QA, but is not waiting on it.
  Highlight release QA. Nothing has changed about the active transcript or the destination of the Integrator draft.
+ Press Enter to switch to release QA. Read its assignment and transcript, then type a correction in its addressed reply box.
  The graph stays visible below the reply. Press `Alt+G` before sending to reclaim those rows without moving the reply cursor.
  Press Enter to send only to release QA. Executive and Integrator keep running, including any active waits.
+ In release QA's thread, see the worker finish and Executive receive QA's result as separate events.
  To see Integrator receive Executive's result, open Executive's thread.
  That receipt confirms the handoff from Executive, not that it included QA's finding.
+ Press `Alt+G`, highlight Integrator, and press Enter. Press `Alt+G` again to hide the graph and reclaim its rows.
  The original Integrator draft and cursor are restored. Ctrl+R and Tab are still Pi's actions.

The illustrations are static mockups, not captures of running behavior.
Their fixtures show which conversation is active, which control has focus, and what the next key does.

#pagebreak()

== Select a conversation without sending <navigation>

Keep *Active* and *Focus* legible in text. A highlighted worker, the active conversation, and a worker's runtime status are independent.
When the overview has focus, its navigation keys move the highlight. Enter switches to the highlighted exact conversation.
Use Up/Down to move through the stacked cards in display order.
Switching focuses the reply if there is one, including a retained draft. Otherwise focus lands on the worker transcript.
Switching to Integrator focuses Pi's native editor. Switching does not hide the overview or submit a draft.

#figure(
  image("live-team-screens/bottom-widget/screen-2.png", width: 100%, alt: "The graph below Integrator's native editor has focus and highlights Release QA. Integrator's draft is still visible."),
  caption: [Mockup · Navigating the graph does not switch away from Integrator.],
) <select-screen>

#table(
  columns: (auto, 1fr),
  inset: 6pt,
  [*Input*], [*Action*],
  [`Alt+G`], [Show and focus the bottom graph, or hide it and focus the conversation. Do not switch.],
  [`Alt+J` / `Alt+K`], [While the graph is shown, focus the graph below / return to the conversation above. Do not switch or hide it.],
  [Enter on a worker card], [Switch the active conversation and focus its available input; do not send.],
  [Enter in a worker reply], [Submit to the worker named by the reply box.],
)

When returning focus to a conversation already active, keep its draft, cursor, and reading position.
Advertise the action for the focused control; hide or qualify an inactive hint if the same key has a different action there.
The overview does not create a stack of Back actions. `Esc` is unchanged and is not an overview or conversation switch.

#pagebreak()

== Read and reply in the same conversation <worker>

Place the worker's assignment beside its transcript and clearly address its reply.
Do not require a separate Write mode. With a live target and its reply focused, ordinary text is draft input.
A worker that settles stays readable when exact history is available; live steering becomes unavailable, not redirected.
If the exact conversation cannot be opened, show that fact instead of substituting another worker.

#figure(
  image("live-team-screens/bottom-widget/screen-3.png", width: 100%, alt: "Release QA's reply has focus and the graph remains visible below it."),
  caption: [Mockup · Alt+J focuses the visible graph without changing the reply recipient.],
) <reply-screen>

#figure(
  image("live-team-screens/bottom-widget/screen-4.png", width: 67%, alt: "At narrow width the graph is hidden, and Release QA's reply and mid-line cursor are unchanged."),
  caption: [Mockup · Hiding the graph gives the same conversation all available rows.],
) <full-worker-screen>

Reuse Pi's presentation of Markdown, thinking, messages, and paired tool calls and results where the records support it.
Put the recorded assignment at the start of the worker transcript. Repeat a short preview near the top when space allows.
At any width, Page Up and Page Down scroll the worker transcript, including when the worker reply has focus.
Scrolling does not take focus from the reply or change its text or insertion point. This binding does not apply to Integrator's native editor.
Follow new messages at the tail; when scrolled back, preserve the reading position and indicate new output.
Keep independent drafts, insertion points, and reading positions per conversation within the running session.
The Integrator editor stays native when visible and is preserved, not copied or repurposed, when hidden.
Show a cursor only for a focused editor, and never present Integrator's text as a worker reply.

#pagebreak()

== When a worker finishes before you send

Keep that worker's conversation active. If the reply had focus, keep the unsent text visible and focused as a read-only draft that can be copied.
Replace the send hint with *y Copy entire reply · Sending unavailable*. Enter does nothing; it neither sends nor copies.
In the focused read-only draft, `y` copies the entire unsent text to the system clipboard via Pi, without needing a selection.
Report *Reply copied* only on success. On failure, show the error and keep the text and focus so copying can be retried.
This action does not consume `y` in an editable draft or change Pi's `Ctrl+C` behavior.
Retain the draft with the exact worker throughout the session. Switching back to that worker focuses the retained draft.
Do not move it to another recipient or treat it as a pending send. An already submitted message follows the separate acknowledgement rules under #link(<records>)[Exact identity and steering].

#figure(
  image("live-team-screens/transcript-overview/screen-9.png", width: 100%, alt: "Completed Release QA remains active. The unsent reply is visible as retained text with copying available and sending unavailable."),
  caption: [Mockup · The worker finished while the reply was still a draft.],
)

#pagebreak()

== Keyboard precedence and terminal size <layout>

Keep the effective show/hide action visible in the active transcript; when the overview is shown, show the effective focus action too.
The Voff Alt bindings are configurable. If a binding collides in the native editor, Pi's resolved binding wins there.
Identify the conflict and show how to rebind the Voff action. Do not pick another binding automatically.
Do not take over plain Left/Right, Alt+Left/Right word motion, native paste (including Alt+V where used), history, completion, approvals, dialogs, or abort handling.
`Ctrl+/` Back, `/` jump-to-Integrator, and the old leave-editor chord are not needed by this interaction.
In Pi, `/` retains native slash input. Keep `/voff` as an overview toggle from an empty native prompt.
If the prompt has a draft, the user can save or discard it before clearing the prompt to run `/voff`, or rebind the shortcut for future use.

Keep the full-width conversation above the graph at every terminal width. The graph takes rows, not columns.
Give the graph a scrollable share of the height so the transcript and reply stay usable. Do not squeeze them off-screen as the team grows.
When hidden, remove the graph and all of its rows rather than leaving a wait or status strip.
Keep the graph's visibility and highlight through conversation switches. This must work in regular and fullscreen Pi without changing who owns the terminal or scrollback.

Use stacked cards with delegation connectors at every width.
Up/Down traverses every card in display order, including siblings, without wrapping.
If space is short, scroll the stack or compact the cards before dropping information.
Show the effective keys when the overview has focus. Keep the wait chain readable when the cards scroll.
Bring the highlighted card into view without switching conversations. Resize, redraw, and new activity do not change the highlighted or active identity.

#pagebreak()

== The overview and worker context <team>

The graph answers who delegated to whom. Its arrows do not represent waiting, completion, or receipt.
Show live dependencies separately above it. Read *Integrator → Executive → release QA* as “Integrator waits on Executive, which waits on release QA.”
Start with Integrator's chain; also show the highlighted worker's separate chain when it has one.
Distinguish *No active waits* from unavailable wait data. If there is more than fits, show a count and *Alt+M → Wait details* using the effective Actions binding.
Keep ordered group targets together, preserve a recorded *any* or *all* mode, and mark an unrecorded mode unavailable.
In details, show all waits grouped by caller, reasons and ordered targets, with exact links where available.
Mark cycles rather than following them indefinitely. A wait ending does not change the delegation arrows.

Put identity and status on each card. Distinguish same-role workers by recorded name, assignment, or parent context.
Add a stable short identifier when those still collide. Preserve the recorded name rather than replacing it with an alias.
Use both status text and Pi theme color. Keep focus and the active conversation distinguishable from status without color.
Show a clear empty or unavailable state if no team can be shown, and allow hiding the overview without changing conversations.

Attach the worker's full assignment, current activity, parent, incoming and outgoing waits, and attributable feedback to its context.
The transcript shows what was said. A feedback summary identifies the speaker and links to its context; do not infer a verdict from status, a ticket, or prose not recorded as feedback.
If no reason or feedback was recorded, say so. For `wait_agent`, *worker result* is sufficient when there is no more specific reason.
Match TicGit assignments only when unambiguous, show multiple exact matches, and report tracker unavailability separately.
The mockups remove the always-on Inspector, not this information.

The overview reuses Voff's connected cards for delegation, but does not use the arrows to imply live handoffs or returning reviews.
It keeps status on the cards and puts the full assignment, feedback, and receipts where the operator reads the work.
The overview uses the same connected cards below either conversation. Hiding it leaves no separate team display.

== Exact identity and steering <records>

Key cards, highlights, the active conversation, drafts, reply attempts, waits, and activity links by the owning Pi session and exact managed worker ID, not by a displayed name or role.
Keep attribution scoped to the active Pi branch and its workers.
A replacement with the same name never inherits a conversation, draft, link, or reply attempt.
If the active worker becomes unavailable, preserve the identity and show the unavailable state; switching away is an explicit action.

Submitting captures the addressed worker and the draft together. The manager decides admission.
Show pending, queued, handled, started, refused, or unknown as reported. Queued does not mean handled.
While a send is pending, keep navigation and drafting available, but allow only one pending send per worker.
The acknowledgement stays with the submitted attempt, never switches the active conversation, and cannot overwrite a newer draft.
Hiding an overview or switching a conversation does not stop a worker or interrupt its caller.

If the manager refuses a reply, keep its text and reason in a *Refused* row in the exact worker's transcript.
If the manager cannot confirm the outcome, keep the attempted text in a *Delivery unknown* row instead.
In either case, keep the attempted text separate from the editable draft for the rest of the running session.
For example, if reply A is refused after you start draft B, leave B and its cursor untouched and keep A in the *Refused* row.
Use *Actions → Focus transcript* and Up/Down to select an attempt row.
Offer *y Copy attempted reply* on that row. Report success only if Pi copies it, and keep the text on failure.
Attempt rows offer copying, not resubmission or replacement of the editable draft.
If the worker is still steerable, send the new draft normally without resolving the old attempt.

#pagebreak()

== Completion and receipts <receipts>

Show release QA's completion separately from Executive's receipt; the remaining wait can still be *Integrator → Executive*.
Identify each producer and recipient; present receipts as Pi activity, not as speech authored by the displayed worker.

#table(
  columns: (1fr, 1fr),
  inset: 6pt,
  [*Conversation*], [*Events in this example*],
  [Release QA], [Release QA finished. \ Executive received Release QA's result.],
  [Executive], [Executive received Release QA's result. \ Integrator received Executive's result.],
)

A result counts as delivered when Pi admits the wait result or the completion notification into the caller's conversation.
Worker exit, a tool return before admission, a notification attempt, or a ticket moving to review does not count.
The worker manager records an exact occurrence ID, recipient, and known producer for each admission.
Show each direct receipt in team history and in the worker transcripts of its recipient and exact producer.
Keep Integrator's transcript native; use team history to inspect receipts involving Integrator.
Deduplicate by admission ID and use the same active-branch attribution live and after reload.
Two direct receipts let the operator follow the handoffs one conversation at a time; they do not establish that Executive passed along a specific finding.

Use *Actions → Focus transcript* to select receipt rows with Up/Down even if the worker has a reply box.
Show the focused receipt's exact destination beside Enter. *Executive received release QA's result* opens release QA; *Integrator received Executive's result* opens Executive.
Opening a receipt from its own producer's transcript moves to the linked source when available without switching.
Use the graph to open another conversation explicitly, and *Actions → Focus reply* to return to the same draft.
If an old record proves admission but not the producer's identity, keep the receipt and mark *Conversation unavailable*; never link it by name.

#pagebreak()

== Return to native Pi <native>

To switch back, show or focus the graph, highlight Integrator, and press Enter.
The native transcript, draft and cursor are restored. The graph stays below the editor until `Alt+G` hides it.

#figure(
  image("live-team-screens/bottom-widget/screen-7.png", width: 100%, alt: "Integrator is active at full width with the original native Pi draft and same cursor position."),
  caption: [Mockup · Switching to Integrator and hiding the overview are separate actions.],
) <native-screen>

#pagebreak()

== Actions: open, use, and close <secondary>

`Alt+M` opens Actions from either focus region, whether the overview is shown or hidden.
Show the effective binding in the header and apply the same native precedence as the other Voff shortcuts.

Actions takes the active conversation's area temporarily. Keep the *Active* conversation label and name the focused control.
Up/Down browse the chooser; Enter activates the selected action. A task replaces the chooser in the same area; it does not add a pane or another level of Back.
*Focus transcript* and *Focus reply* instead close Actions and focus the named control at its saved position. Show *Focus reply* only when a live or retained reply is available.
`Alt+M` closes the chooser or a Voff task and restores the originating control, reading position, and draft cursor.
If that control was the graph and it is now hidden, focus the active conversation instead.
If the worker settled, restore the retained draft or transcript, not an enabled reply.
Keep task selections when reopening them in the same session.

#figure(
  image("live-team-screens/transcript-overview/screen-10.png", width: 100%, alt: "Release QA remains active. Actions offers team history, worker context, wait details, and focus transcript. Alt+A still opens Questions."),
  caption: [Mockup · Alt+M opens or closes Actions. Alt+A goes directly to Questions.],
)

`Alt+G` leaves the active conversation and any Actions task in place. Showing the graph focuses it; hiding it returns focus to the current control above it.
`Alt+J/K` move focus down to the visible graph and up to the current Actions control without closing the task.
An explicit conversation switch closes the task and focuses the chosen conversation; the graph's visibility does not change.
`Esc` stays unchanged.

Task lists use Up/Down to select and Page Up/Down to scroll. Show the selected row's exact Enter action, if any.
An explicit *Open [worker]* selects that exact conversation and reveals the linked source occurrence when recorded; do not manufacture a source position when only the worker is known.
If the conversation is already active, close Actions and focus its transcript. When the link names only that conversation, keep its reading position.
If no exact conversation is available, retain the row without an open action.
Opening a ticket expands its read-only detail in the same task. Closing the task still returns directly to the originating control; reopening it restores the selected row.

#pagebreak()

== Read team history

*Team history* shows the whole active session's observed activity, not a filter for the conversation you're in. Include delegation and attributable tool or ticket events, latest at the bottom.
Collect activity even while the overview is hidden. On reload, resume, or branch switch, rebuild Pi-backed history from the active branch and attributable worker branches. Reconcile records by occurrence, not guessed names or times. Omit unproven receipts.
Focus the newest row on first opening; subsequent visits restore the row and reading position. Show new events below without jumping.
For example, while replying to release QA, open Team history and highlight *Executive delegated to Accessibility QA*. That leaves release QA active.
Enter on *Open Accessibility QA* switches explicitly to that exact recorded worker. A ticket-only event opens the exact ticket and labels its current state separately from the historical event.

#figure(
  image("live-team-screens/transcript-overview/screen-11.png", width: 100%, alt: "Team history is focused while Release QA stays active. The highlighted unrelated delegation explicitly offers Enter to open Accessibility QA."),
  caption: [Mockup · History is team-wide. Only the labeled Open action switches to a worker.],
)

#pagebreak()

== Inspect a worker or wait without switching

*Worker context* names the worker it will show. From the graph it uses the exact highlighted card; from the conversation it uses the exact active worker.
If neither refers to a worker, show *No worker selected* and leave the action unavailable.
Focus the first context section when opening. Scroll the assignment, parent, activity, waits and attributed feedback in place; Up/Down select any source or ticket actions.
A feedback link opens its recorded source conversation and occurrence. An exact ticket match opens that ticket's detail; distinct matches are separate actions.
Distinguish no recorded feedback from unavailable records, and no ticket match from an unavailable tracker.

#figure(
  image("live-team-screens/bottom-widget/screen-8.png", width: 89%, alt: "Accessibility QA context has focus above the graph, while Release QA remains active and Accessibility QA stays highlighted below."),
  caption: [Mockup · Alt+M returns to the originating graph without switching conversations.],
)

*Wait details* opens all authoritative waits grouped by caller, not only the active worker's waits.
Focus the first caller and follow the recorded target order within each group. Give each identifiable caller and target an exact conversation action.
Show the reason and group mode when recorded, or mark the mode unavailable. Mark cycles and keep *No active waits* distinct from unavailable data.
Reading a wait does not change the highlighted or active worker. Alt+M closes either task and restores the original focus.

#figure(
  image("live-team-screens/transcript-overview/screen-15.png", width: 93%, alt: "Wait details groups waits by caller. The selected Release QA target has an explicit Enter Open Release QA action."),
  caption: [Mockup · Accessibility QA is not an awaited target.],
)

#pagebreak()

== Answer questions in the existing UI <question-flow>

`Alt+A` opens the question queue's existing Pi dialog for the active session, without going through Actions or switching conversations.
Show *Alt+A Questions* with the queue's pending count, even when the graph is hidden.
Distinguish zero pending, queue unavailable, and Questions disabled.
Show any outcomes the queue reports as needing a check, even if the pending count is zero.
The queue owns the question list, answer form, dispatch, and recovery. An unknown outcome is not permission to resend.

Use the same dialog entry point from the native editor and from Voff controls.
While the dialog is open, yield input and drawing to Pi without changing the active conversation or editing its reply.
When it closes, restore the control that was focused before `Alt+A`, with its draft, cursor, and reading position.
When Voff is disabled, keep the existing Questions shortcut.

#pagebreak()

== Ownership and acceptance <acceptance>

Pi owns the terminal, native transcript and editor, session and branch, trust, and runtime operations.
The worker manager owns identity, live state, waits, and admission records.
The question queue owns its dialog, answer authority, dispatch, and recovery.
TicGit owns ticket state.
The UI owns arrangement, highlights, active conversation, focus, reading positions, drafts, and the presentation of reply attempts.
It does not keep a second store of team or question events.
Voff's renderer draws the supplied delegation graph. Navigation uses those same identified nodes and their rendered rows.
The renderer does not resolve identities, infer waits, or steer workers.
Use the session-scoped team endpoint for initial and subsequent data. Bind late observations and replies to the originating session and operation.

Keep the grouped wait mode unavailable unless the producer records it.
TicGit `0c0978` tracks exact legacy attribution, unknown question outcomes, and launcher evidence.

=== Switch the visible conversation, not the runtime

Use the existing `TeamEndpoint.conversation(workerId)` for the worker's transcript and `observe()` to refresh it from live observations.
Send a worker reply through `steer(workerId, text)`; the manager routes it to the exact live worker over its existing RPC connection.
Do not use `/resume` to switch the active conversation: it disposes the outgoing runtime, which must keep running here.
No new RPC method or public Pi API is required for the full-width switch.

Use Pi's existing `ctx.ui.custom({ overlay: true })` to show a full-width worker transcript and composer while the native Integrator transcript and editor stay in place.
Return by closing the worker view and restoring focus to the existing native editor, not by replaying the draft into another editor.
When a Pi dialog takes focus, stop drawing the worker overlay so it does not cover the dialog.
Keep the worker view mounted and restore the same control when the dialog closes.
Capture the submitted attempt before Pi's editor clears its text.
The manager's acknowledgement updates the attempt separately from any new draft.

=== Mount the same graph below either conversation

Use Pi's `ctx.ui.setWidget()` with `placement: "belowEditor"` for the native conversation.
Give the native graph keyboard focus with a zero-row overlay; mount the same graph below the reply in the full-width worker overlay.

A disposable prototype used both placements in regular and fullscreen Pi.
With a scripted `TeamEndpoint`, it exercised graph focus, exact-ID reply submission, a Pi dialog taking and returning focus, and restoration of the original native draft and insertion point.
The worker reply and graph stayed visible at short, narrow size, and hiding the graph preserved the reply cursor.
Native transcript output that arrived while the worker view was open was visible on return.
The prototype did not verify exact terminal scrollback, live worker delivery, the final key conflict policy, or Actions.

#pagebreak()

== Before replacing the previous preview

First exercise the full-width switch and send against the real manager in regular and fullscreen Pi with deterministic workers.
Then exercise the normal trusted launcher without changing the default setup during review.
Capture the running product, not just the mockups.

+ At wide and narrow widths, distinguish two live QA workers under Executive. Read the live chain and show that only release QA is awaited.
  Reach both siblings with Up/Down in the stacked cards. At short height keep the input and a usable portion of the transcript visible.
  Exercise a grouped or cross-branch wait, unavailable data, and offscreen workers without changing selection or delegation edges.
+ From a mid-line native draft, show the overview, browse without switching, select release QA, and type a reply.
  Check the graph remains visible and the worker reply has focus. Hide the graph and check that all its rows return without moving the reply cursor, then send.
  Show the graph again, use Alt+J/K without hiding, switching, or sending, and switch explicitly back to Integrator.
  Verify the original native draft and cursor, Ctrl+R, Tab, word motion, paste, Esc, and dialogs.
  With a nonempty draft, verify a conflicting shortcut runs Pi's action and Voff identifies how to rebind; check `/voff` from an empty prompt.
+ At narrow width, read the assignment and earlier transcript with the reply in progress; verify the reply and cursor do not move.
  Let the worker finish before Enter. Verify Enter neither sends nor copies. Switch away and back, press `y`, and check the clipboard contains the entire retained text.
  With clipboard access unavailable, verify the draft is retained and Voff reports the failure without claiming it copied.
+ Check exact delivery with sibling and ancestor isolation. Switch away before acknowledgement.
  Exercise a settled target, same-name replacement, and session switch during a pending reply.
  Submit reply A and start draft B to the same worker before A's acknowledgement. Verify Enter does not send B while A is pending.
  Refuse A: verify the *Refused* row retains its text and reason, copying gets only A, and B's text and cursor stay untouched.
  Lose A's acknowledgement in a second run: verify *Delivery unknown* stays with A, offers copy but no Retry, and B can still send.
+ Observe direct receipts from both `wait_agent` and admitted completion notifications.
  Verify worker completion is separate from admission and Integrator's receipt of Executive's result stays out of release QA's thread.
  Check for the same attribution before and after reload, with branch filtering and exact-producer navigation for duplicate labels.
+ With a mid-line release QA reply, open history, context, and wait details in turn and close each with `Alt+M`.
  Verify focus, draft, and reading position restore, including after toggling the overview with a task open.
  From graph focus inspect the highlighted sibling without switching, and verify exact-source links with duplicate display names.
+ While drafting to release QA, press `Alt+A` to open the existing Questions UI directly.
  Answer a question from a different worker and close the dialog using its own controls.
  Verify the answer goes to that question's owner, and the same worker draft, cursor, reading position, and focus return.
  Check that Voff distinguishes zero pending, queue unavailable, disabled, and reported unknown outcomes without offering a resend action.
  Verify the native Questions shortcut still works with Voff disabled.
+ Verify unavailable tracker state, narrow keyboard access, normal trusted launch, and clean exit.

Review the graph below the conversation at wide and narrow terminal sizes, and the same conversation with no graph or team strip.
A reviewer should be able to tell who is awaited, which conversation is active, where the next key goes, and how to return without guessing at a mode.
Retain Voff's recognizable branching cards while keeping waits and receipts distinct.
Resolve remaining review findings and judge the interaction as a whole before implementing the revision.
The earlier four-pane, compact-dock, and Rust-RPC layouts are not alternative implementations to build in parallel.
