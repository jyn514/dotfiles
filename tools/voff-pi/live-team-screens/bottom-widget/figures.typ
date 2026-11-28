#set document(title: "Voff in Pi · Toggleable bottom team graph")
#set page(width: 900pt, height: 590pt, margin: (x: 46pt, top: 31pt, bottom: 27pt), fill: rgb("#10121a"))
#set text(font: "DejaVu Sans", size: 11pt, fill: rgb("#e6e9f2"))
#set par(leading: 0.6em, spacing: 0pt)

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
#let title(n, heading, detail) = [
  #text(size: 9pt, fill: lilac, weight: "bold")[VOFF IN PI / PROPOSED MOCKUPS] #h(1fr) #text(size: 9pt, fill: muted)[#n / 08]
  #v(7pt)
  #text(size: 24pt, weight: "bold", heading)
  #linebreak()
  #text(fill: muted, detail)
  #v(14pt)
]
#let frame(active, focus, body, overview: none, graph-focused: false, width: 100%) = align(center, block(
  width: width, fill: black, stroke: edge, radius: 4pt, clip: true, spacing: 0pt,
)[
  #set align(left)
  #block(width: 100%, fill: field, inset: (x: 14pt, y: 10pt), spacing: 0pt)[
    #accent[ACTIVE: #active] #h(1fr) #soft(if overview == none { [Alt+G  Show team] } else { [Alt+G  Hide team] })
    #linebreak()
    #accent[FOCUS: #focus]
    #if overview != none [#h(1fr)#soft(if graph-focused { [Alt+K  Focus conversation] } else { [Alt+J  Focus team] })]
  ]
  #block(width: 100%, inset: 14pt, spacing: 0pt, body)
  #if overview != none [
    #line(length: 100%, stroke: edge)
    #block(width: 100%, inset: (x: 14pt, y: 10pt), spacing: 0pt, overview)
  ]
])
#let caption(body) = [#v(10pt)#text(size: 10pt, fill: muted, body)]
#let entry(who, message, color: lilac) = [
  #mono(who, size: 9.5pt, color: color, weight: "bold") #linebreak()
  #mono(message) #v(7pt)
]
#let reply(label, draft, focused: true) = block(width: 100%, spacing: 0pt, fill: field,
  stroke: if focused { lilac } else { edge }, radius: 3pt, inset: (x: 10pt, y: 7pt))[
  #mono(label, size: 9pt, color: if focused { lilac } else { muted }, weight: "bold")
  #linebreak()
  #mono(draft)
]
#let node(label, status, color, active: false, cursor: false, width: 100%) = block(
  width: width, inset: (x: 9pt, y: 5pt), radius: 3pt, spacing: 0pt,
  fill: if active { rgb("#272239") } else { field }, stroke: if cursor { lilac } else { edge },
)[#mono([#if cursor [▸ ]#label], weight: "bold") #linebreak() #mono([#if active [Active · ]#status], size: 9pt, color: color)]
#let team(active, cursor: none, settled: false, focused: false) = [
  #accent[Team overview]
  #if focused [#h(1fr)#soft[↑↓ Browse · Enter Switch to #if cursor == "root" {[Integrator]} else {[Release QA]}]]
  #v(5pt)
  #soft(if settled { [No active waits] } else { [Active wait · Integrator → Executive → Release QA] })
  #v(5pt)
  #block(width: 305pt, spacing: 0pt)[
    #node([Integrator], if settled {[Ready]} else {[Waiting on Executive]}, if settled {green} else {amber}, active: active == "root", cursor: focused and cursor == "root", width: 76%)
    #mono[╰─┐]
    #pad(left: 16pt, node([Executive], if settled {[Completed]} else {[Waiting on Release QA]}, if settled {green} else {amber}, width: 90%))
    #pad(left: 16pt, mono[├─┐])
    #pad(left: 37pt, node([Release QA], if settled {[Completed]} else {[Running]}, if settled {green} else {blue}, active: active == "release", cursor: focused and cursor == "release"))
    #pad(left: 16pt, mono[╰─┐])
    #pad(left: 37pt, node([Accessibility QA], [Running in parallel], blue, cursor: cursor == "accessibility"))
  ]
]
#let native(focused: true, roomy: false, settled: false) = [
  #entry([You], [Check startup and accessibility in parallel.])
  #entry([Integrator], if settled { [Executive reported that startup passed with a clean profile.] } else { [Executive is coordinating Release QA and Accessibility QA.] })
  #v(if roomy { 122pt } else { 4pt })
  #reply([Pi editor · Integrator], if focused { [Before publishing, ▏include the launch command.] } else { [Before publishing, include the launch command.] }, focused: focused)
]
#let worker(roomy: false) = [
  #entry([Assignment · Executive], [Smoke-test release startup.])
  #entry([12:10 · Release QA], [The launcher starts. Checking first-run behavior next.])
  #v(if roomy { 122pt } else { 4pt })
  #reply([Reply to Release QA · Enter Send], [Use a clean profile for the startup▏ check.])
]
#let receipts() = [
  #entry([12:11 · You → Release QA], [Use a clean profile for the startup check.])
  #entry([12:12 · Release QA completed], [Startup passed with a clean profile.], color: green)
  #entry([12:13 · Executive received Release QA’s result], [Pi admitted the result in Executive’s conversation.], color: blue)
  #entry([12:14 · Integrator received Executive’s result], [Executive’s result links to the earlier Release QA admission.], color: blue)
]

#title("01", [Start in the native conversation], [Nothing team-related occupies a row until you ask for it.])
#frame([INTEGRATOR], [PI EDITOR], native(roomy: true))
#caption[Alt+G shows the team graph below the editor and focuses it. It does not change the recipient.]

#pagebreak()
#title("02", [Show the original team graph below the editor], [Find Release QA while the native transcript and draft remain visible.])
#frame([INTEGRATOR], [TEAM GRAPH], native(focused: false), overview: team("root", cursor: "release", focused: true), graph-focused: true)
#caption[Card edges show delegation. The wait line only identifies the current wait chain. Enter on Release QA switches; Alt+K returns to the editor without switching.]

#pagebreak()
#title("03", [Switch to Release QA without hiding the graph], [The worker transcript and addressed reply replace Integrator’s visible conversation.])
#frame([RELEASE QA], [REPLY], worker(), overview: team("release"))
#caption[Enter now sends to Release QA. Alt+J focuses the graph again without moving the reply cursor.]

#pagebreak()
#title("04", [Hide the graph to give the reply all the space], [At narrow width, the same toggle removes the whole graph.])
#frame([RELEASE QA], [REPLY], worker(roomy: true), width: 475pt)
#caption[Release QA and the mid-line reply stay active. There is no replacement status strip. Enter sends the correction only to Release QA.]

#pagebreak()
#title("05", [Read the completion and separate receipts], [Executive explicitly carries forward Release QA’s admission ID in this example.])
#frame([RELEASE QA], [TRANSCRIPT], [
  #receipts()
  #accent[Enter Open Executive] #h(12pt) #soft[↑↓ Select transcript entry]
])
#caption[Completion is not a receipt. The selected receipt opens its exact producer.]

#pagebreak()
#title("06", [Show the graph again to switch back], [Release QA remains active while Integrator is highlighted below it.])
#frame([RELEASE QA], [TEAM GRAPH], [
  #entry([12:13 · Executive received Release QA’s result], [Pi admitted the result in Executive’s conversation.], color: blue)
  #entry([12:14 · Integrator received Executive’s result], [Executive’s result links to the earlier Release QA admission.], color: blue)
], overview: team("release", cursor: "root", settled: true, focused: true), graph-focused: true)
#caption[Enter switches to Integrator. Alt+G hides the graph and stays in Release QA.]

#pagebreak()
#title("07", [Return to the exact native draft], [After switching to Integrator, Alt+G hides the graph without switching again.])
#frame([INTEGRATOR], [PI EDITOR], native(roomy: true, settled: true))
#caption[The native draft, cursor, and editing keys are unchanged.]

#pagebreak()
#title("08", [Inspect Accessibility QA without switching], [Open Worker context from the highlighted card. Release QA stays active.])
#frame([RELEASE QA], [WORKER CONTEXT], [
  #entry([Worker context · Accessibility QA], [Assignment from Executive: Check keyboard and screen-reader access.])
  #entry([Recorded feedback · Executive], [Include the focus order in the summary.])
  #accent[▸ Recorded feedback] #h(12pt) #soft[Enter Open Accessibility QA at the source]
  #v(5pt)
  #soft[Alt+M Close Actions · Return to the team graph]
], overview: team("release", cursor: "accessibility"))
#caption[The team graph remains below the active area. The context has focus, so Enter follows its selected link rather than switching from the graph.]
