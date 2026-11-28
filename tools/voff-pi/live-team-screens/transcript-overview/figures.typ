#set page(width: 900pt, height: 590pt, margin: (x: 46pt, top: 31pt, bottom: 27pt), fill: rgb("#10121a"))
#set text(font: "DejaVu Sans", size: 11pt, fill: rgb("#e6e9f2"))
#set par(leading: 0.6em)
#let muted = rgb("#aeb7cb")
#let edge = rgb("#384158")
#let field = rgb("#171c29")
#let black = rgb("#0b0e15")
#let lilac = rgb("#c9b8ff")
#let amber = rgb("#ffda91")
#let green = rgb("#9de3bc")
#let blue = rgb("#9dbdff")
#let mono(body, size: 10pt, color: rgb("#e6e9f2"), weight: "regular") = text(font: "DejaVu Sans Mono", size: size, fill: color, weight: weight, body)
#let soft(body) = mono(body, size: 9.4pt, color: muted)
#let accent(body) = mono(body, color: lilac, weight: "bold")
#let top(number, title, description) = [
  #text(size: 9pt, fill: lilac, weight: "bold")[VOFF IN PI  /  PROPOSED MOCKUPS] #h(1fr) #text(size: 9pt, fill: muted)[#number / 15]
  #v(7pt)
  #text(size: 24pt, weight: "bold")[#title]
  #linebreak()
  #text(size: 11pt, fill: muted)[#description]
  #v(14pt)
]
#let frame(active, focus, content, move-focus: none, width: 100%, actions: [Alt+M Actions · Alt+A Questions (0 pending)]) = block(width: width, fill: black, stroke: edge, radius: 4pt, clip: true, spacing: 0pt)[
  #block(width: 100%, fill: field, inset: (x: 14pt, y: 10pt), spacing: 0pt)[
    #set align(left)
    #accent[ACTIVE: #active] #h(1fr) #soft(if move-focus != none { [Alt+G  Hide overview] } else { [Alt+G  Show overview] })
    #linebreak()
    #accent[FOCUS: #focus] #if move-focus != none [#h(1fr)#soft(move-focus)]
    #linebreak()
    #soft(actions)
  ]
  #block(width: 100%, inset: 14pt, spacing: 0pt, content)
]
#let caption(body) = [#v(12pt)#text(size: 10pt, fill: muted, body)]
#let node(label, status, color, active: false, cursor: false, width: 100%) = block(
  width: width, inset: (x: 9pt, y: 6pt), radius: 3pt, spacing: 0pt,
  fill: if active { rgb("#272239") } else { field },
  stroke: if cursor { lilac } else { edge },
)[#mono([#if cursor [▸ ]#label], weight: "bold") #linebreak() #mono([#if active [Active · ]#status], size: 9pt, color: color)]
#let tree(active, cursor: none, settled: false, list-focused: auto) = [
  #accent[Team overview]
  #v(6pt)
  #soft(if list-focused == true or (list-focused == auto and cursor != none) { [↑↓ Browse list · Enter Switch] } else { [Worker list] })
  #v(6pt)
  #if settled [#soft[No active waits]] else [#mono[Integrator → Executive → release QA]]
  #if not settled [#linebreak()#soft[Active wait chain]]
  #v(6pt)
  #node([Integrator], if settled {[Ready]} else {[Waiting on Executive]}, if settled {green} else {amber}, active: active == "root", cursor: cursor == "root", width: 76%)
  #mono[╰─┐]
  #pad(left: 16pt, node([Executive], if settled {[Completed]} else {[Waiting on release QA]}, if settled {green} else {amber}, width: 90%))
  #pad(left: 16pt, mono[├─┐])
  #pad(left: 37pt, node([Release QA], if settled {[Completed]} else {[Running]}, if settled {green} else {blue}, active: active == "release", cursor: cursor == "release"))
  #pad(left: 16pt, mono[╰─┐])
  #pad(left: 37pt, node([Accessibility QA], [Running in parallel], blue, cursor: cursor == "accessibility"))
]
#let entry(who, message, color: lilac) = [
  #mono(who, size: 9.5pt, color: color, weight: "bold") #linebreak()
  #mono(message) #v(6pt)
]
#let reply(body, focused: false, label: [Reply to Release QA]) = block(width: 100%, spacing: 0pt, fill: field,
  stroke: if focused { lilac } else { edge }, radius: 3pt, inset: (x: 10pt, y: 7pt))[
  #mono(label, size: 9pt, color: if focused { lilac } else { muted }, weight: "bold")
  #linebreak()
  #mono(body)
]
#let integrator(focused: false, settled: false, full: false) = [
  #accent[Integrator] #h(1fr) #soft[Native Pi conversation]
  #v(14pt)
  #entry([You], [Check startup and accessibility in parallel.])
  #entry([Integrator], if settled { [Executive reported that startup passed with a clean profile.] } else { [Executive is coordinating release QA and accessibility QA.] })
  #v(if full {151pt} else {116pt})
  #reply(if focused { [Before publishing, ▏include the launch command.] } else { [Before publishing, include the launch command.] }, focused: focused, label: [Pi editor · Integrator])
  #v(7pt)
  #soft[Pi’s normal history, completion, and editing shortcuts]
]
#let release(focused: false, settled: false, full: false) = [
  #accent[Release QA] #h(1fr) #mono(if settled {[COMPLETED]} else {[RUNNING]}, size: 9pt, color: if settled {green} else {blue})
  #v(6pt)
  #soft[Executive assigned: smoke-test release startup.]
  #v(12pt)
  #entry([12:09 · Release QA], [Starting with the existing profile.])
  #entry([12:10 · Release QA], [The launcher starts. Checking first-run behavior next.])
  #if settled [
    #entry([12:11 · You → Release QA], [Use a clean profile for the startup check.])
    #entry([12:12 · Release QA completed], [Startup passed with a clean profile.], color: green)
    #entry([12:13 · Executive received Release QA’s result], [Executive can act on the QA result.], color: blue)
    #entry(if full {[▸ 12:14 · Integrator received Executive’s result]} else {[12:14 · Integrator received Executive’s result]}, [Executive’s result links to the admitted Release QA result.], color: blue)
    #if full [#accent[Enter Open Executive] #soft[ · ↑↓ Select transcript entry]] else [#soft[Reply unavailable · Release QA has finished.]]
  ] else [
    #v(if full {133pt} else {102pt})
    #reply(if focused { [Use a clean profile for the startup▏ check.] } else { [Use a clean profile for the startup check.] }, focused: focused)
    #v(7pt)
    #soft[Enter sends to Release QA.]
  ]
]
#let split(active, thread, cursor: none, settled: false) = [
  #grid(columns: (276pt, 1fr), gutter: 19pt,
    block(width: 100%, height: 336pt, inset: 12pt, stroke: if cursor == none { edge } else { lilac }, radius: 3pt, tree(active, cursor: cursor, settled: settled)),
    block(width: 100%, height: 336pt, inset: 12pt, stroke: edge, radius: 3pt, thread),
  )
]
#top("01", [Start in Integrator’s transcript], [The native Pi draft stays as-is when you show the overview.])
#frame([INTEGRATOR], [PI EDITOR], integrator(focused: true, full: true))
#caption[Alt+G shows and focuses the worker list. Integrator stays active. Esc keeps its existing behavior.]
#pagebreak()
#top("02", [Find release QA], [The overview opens alongside Integrator. Browsing the graph doesn’t change the draft recipient.])
#frame([INTEGRATOR], [WORKER LIST], split("root", integrator(), cursor: "release"), move-focus: [Alt+L  Focus Pi editor])
#caption[With the list focused, ↑/↓ moves the arrow. Enter on Release QA switches the active conversation and focuses its reply.]
#pagebreak()
#top("03", [Write to release QA], [Release QA is now active. Its transcript and reply are together, with the overview still visible.])
#frame([RELEASE QA], [REPLY TO RELEASE QA], split("release", release(focused: true)), move-focus: [Alt+H  Focus worker list])
#caption[Alt+H focuses the list; Alt+L returns to the conversation. Neither changes the active worker or sends the draft.]
#pagebreak()
#top("04", [Give the worker the full terminal], [Only the overview disappears. The release QA reply and insertion point stay where you left them.])
#frame([RELEASE QA], [REPLY TO RELEASE QA], release(focused: true, full: true))
#caption[Keep reading and replying to release QA here. Alt+G brings back the overview; it does not take you to Integrator.]
#pagebreak()
#top("05", [Read both receipts in the worker thread], [Release QA finishing, Executive receiving its result, and Integrator receiving Executive’s result are separate events.])
#frame([RELEASE QA], [RELEASE QA TRANSCRIPT], release(settled: true, full: true))
#caption[The same full-width worker transcript stays active after completion. No separate Timeline screen is needed to read these events.]
#pagebreak()
#top("06", [Switch back to Integrator], [Show the overview again, browse to Integrator, then press Enter to switch.])
#frame([RELEASE QA], [WORKER LIST], split("release", release(settled: true), cursor: "root", settled: true), move-focus: [Alt+L  Focus transcript])
#caption[Enter switches to Integrator. Alt+L focuses the release QA transcript without switching. Alt+G hides the overview.]
#pagebreak()
#top("07", [Resume the original Pi draft], [With Integrator active, hide the overview for the full native transcript and editor.])
#frame([INTEGRATOR], [PI EDITOR], integrator(focused: true, settled: true, full: true))
#caption[The original draft and cursor are restored. Alt+H and Alt+L move focus only with the overview shown; existing Pi bindings win.]
#pagebreak()
#top("08", [Narrow terminal, same toggle], [With less width, stack the overview above the active transcript. Alt+G still gives the worker all the space.])
#align(center, box(frame([RELEASE QA], [REPLY TO RELEASE QA], width: 403pt, move-focus: [Alt+H  Focus worker list], [
  #set align(left)
  #accent[Team overview] #h(1fr) #soft[Worker list]
  #v(7pt)
  #mono[Integrator → Executive → release QA]
  #v(7pt)
  #soft[Integrator] #linebreak()
  #soft[╰─ Executive · waiting] #linebreak()
  #h(15pt)#mono[├─ Release QA · Active] #linebreak()
  #h(15pt)#soft[╰─ Accessibility QA · running in parallel]
  #v(7pt)
  #line(length: 100%, stroke: edge)
  #v(7pt)
  #accent[Release QA] #h(1fr) #soft[RUNNING]
  #linebreak()
  #soft[Assignment: smoke-test release startup.]
  #linebreak()
  #soft[PgUp/PgDn Read transcript without leaving reply]
  #v(7pt)
  #entry([12:10 · Release QA], [The launcher starts. Checking first-run next.])
  #reply([Use a clean profile for the startup▏ check.], focused: true)
  #v(7pt)
  #soft[Enter sends to Release QA.]
])))
#caption[Static mockups of the proposed interaction, not screenshots of the running UI.]
#pagebreak()
#top("09", [Worker finishes before you send], [Release QA remains active. The correction stays with the worker and has not been sent.])
#frame([RELEASE QA], [RETAINED REPLY], [
  #accent[Release QA] #h(1fr) #mono([COMPLETED], size: 9pt, color: green)
  #v(10pt)
  #soft[Executive assigned: smoke-test release startup.]
  #v(13pt)
  #entry([12:10 · Release QA], [The launcher starts. Checking first-run behavior next.])
  #entry([12:12 · Release QA completed], [Startup check finished with the existing profile.], color: green)
  #v(125pt)
  #reply([Use a clean profile for the startup check.], focused: true, label: [Unsent reply to Release QA · retained])
  #v(7pt)
  #accent[y Copy entire reply] #soft[ · Sending unavailable]
])
#caption[Completion does not send the reply or move it to another recipient.]

#let task(active, focus, title, body, actions: [Alt+M Close Actions · Alt+A Questions (1 pending)], move-focus: none) = {
  let content = [#accent(title) #v(12pt) #block(width: 100%, height: 245pt, body)]
  frame(active, focus, if move-focus == none { content } else {
    grid(columns: (276pt, 1fr), gutter: 19pt,
      block(width: 100%, height: 324pt, inset: 12pt, stroke: edge, radius: 3pt,
        tree("release", cursor: "accessibility", list-focused: false)),
      block(width: 100%, height: 324pt, inset: 12pt, stroke: lilac, radius: 3pt, content),
    )
  }, actions: actions, move-focus: move-focus)
}
#let row(body, selected: false) = block(width: 100%, spacing: 0pt, inset: (x: 8pt, y: 5pt), fill: if selected { field } else { black })[
  #mono([#if selected [▸ ] else [  ]#body], color: if selected { lilac } else { muted })
]

#pagebreak()
#top("10", [Open Actions without switching], [The worker reply stays with Release QA while Actions temporarily uses the conversation area.])
#task([RELEASE QA], [ACTIONS], [Actions], [
  #row([Team history], selected: true)
  #row([Worker context · Release QA])
  #row([Wait details])
  #row([Focus transcript])
  #v(10pt)
  #soft[↑↓ Select action · Enter Open team history]
  #v(9pt)
  #soft[Release QA reply saved · Alt+M returns to the reply]
])
#caption[Alt+M closes Actions. Alt+A opens the existing Questions dialog directly.]

#pagebreak()
#top("11", [Read team history without changing recipient], [The list includes activity from workers other than the active conversation.])
#task([RELEASE QA], [TEAM HISTORY], [Team history · Oldest to newest], [
  #row([12:07  Integrator delegated to Executive])
  #row([12:08  Executive delegated to Accessibility QA], selected: true)
  #row([12:09  Executive delegated to Release QA])
  #row([12:10  Release QA started the launch check])
  #v(10pt)
  #soft[↑↓ Select event · PgUp/PgDn Scroll · Enter Open Accessibility QA]
  #v(9pt)
  #soft[Alt+M returns to the Release QA reply without opening another conversation.]
])
#caption[Choosing an exact source is a separate action from browsing history.]

#pagebreak()
// Earlier inline Questions mockups, not part of live-team-spec.typ.
#top("12", [Answer another worker’s question], [The answer names its own recipient. It cannot send the active conversation's saved reply.])
#task([RELEASE QA], [ANSWER TO ACCESSIBILITY QA], [Questions], actions: [Alt+A Close Actions · 1 pending question], [
  #row([Open question · Accessibility QA · Include screen-reader output?])
  #v(6pt)
  #entry([Accessibility QA asks], [Include the full screen-reader output or just the summary?])
  #row([Use option · Include full output])
  #row([Use option · Include summary])
  #row([Open author · Accessibility QA])
  #v(7pt)
  #reply([Include▏ summary], focused: true, label: [Answer to Accessibility QA · Include screen-reader output?])
  #v(8pt)
  #accent[Enter Send displayed answer to Accessibility QA]
  #linebreak()
  #soft[Tab / Shift+Tab Move focus · PgUp/PgDn Read question]
  #v(6pt)
  #soft[Alt+A keeps both drafts and returns to the Release QA reply.]
])
#caption[Choosing a recorded option only prefills the answer. Sending is a separate Enter from the addressed editor.]

#pagebreak()
#top("13", [Check with the owner without resending], [An uncertain attempt stays visible even when there are no confirmed pending questions.])
#task([RELEASE QA], [CHECK QUESTION OWNER], [Questions · Outcome unknown], actions: [Alt+A Close Actions · 0 pending · 1 needs check], [
  #row([Open question · Accessibility QA · Include screen-reader output? · Unknown])
  #v(12pt)
  #reply([Include summary], label: [Attempted answer to Accessibility QA · Sending unavailable])
  #v(10pt)
  #accent[Enter Check with Accessibility QA’s question owner]
  #linebreak()
  #soft[Recovered from the question queue after reload. Checking does not resend.]
  #v(9pt)
  #soft[Alt+A returns to the Release QA reply.]
])
#caption[Closing the task does not resolve or replay an uncertain send.]

#pagebreak()
#top("14", [Inspect another worker without switching], [Open Worker context with Accessibility QA highlighted while Release QA is active.])
#task([RELEASE QA], [WORKER CONTEXT], [Worker context · Accessibility QA], move-focus: [Alt+H  Focus worker list], [
  #entry([Assignment from Executive], [Check keyboard and screen-reader access during first run.])
  #soft[Running · Parent: Executive · No active waits on this worker]
  #v(9pt)
  #entry([Recorded feedback · Executive], [Include the focus order in the summary.])
  #row([Open recorded feedback · Accessibility QA], selected: true)
  #row([Open ticket · Accessibility smoke test])
  #v(9pt)
  #soft[Enter Open Accessibility QA at the recorded feedback]
  #linebreak()
  #soft[Alt+M returns to the worker list; Release QA remains active.]
])
#caption[The context follows the worker named in the chooser, not the draft recipient.]

#pagebreak()
#top("15", [Read the waits without switching], [Group waits by caller. Delegating to two workers does not mean waiting on both.])
#task([RELEASE QA], [WAIT DETAILS], [Wait details · All callers], [
  #row([Integrator · waiting for worker result])
  #pad(left: 18pt, row([Executive · Open conversation]))
  #row([Executive · waiting for worker result])
  #pad(left: 18pt, row([Release QA · Open conversation], selected: true))
  #v(10pt)
  #soft[↑↓ Select caller or target · Enter Open Release QA]
  #linebreak()
  #soft[Alt+M returns to the same control without opening a worker.]
])
#caption[Accessibility QA is running, but it does not appear as a target of these waits.]
