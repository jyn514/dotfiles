# Explain a debugging investigation

Lead with the disputed observation and the strongest conclusion the evidence supports.
Then show the checks that changed that conclusion, not every step in the order you took it.
For each consequential check, say why it was chosen, what was actually observed, and which claim that observation changes.
Keep proposed or unrun checks separate from results.

## Choose a form that makes the inference easier to check

- Use prose or a small table when the reader mainly needs to compare checks, results, and remaining questions.
- Use a little formal logic when an implication could be read backwards or when several premises must hold together.
  Define the symbols for this case and use a strict implication only for a guarantee under the stated premises.
  For a probabilistic prediction, say what was expected and how strongly the result counts against it; don't turn it into a guarantee.
- Use a flowchart when readers need to follow several competing explanations or see where branches share a test.
  Start with observations, not the favored diagnosis.
  Label the transitions: *could explain*, *predicts under these conditions*, and *test found* mean different things.
  Attach each verdict to the exact claim tested, not to the whole branch.

## Example: the service returns an old value

A stale cache hit and an inactive configuration can both explain the original symptom.
A later probe also returned the old value.
The lookup that could have supplied the response missed the cache, and the worker used the new configuration for that request.

If the reader is losing track of the logic, let `S(r)` mean “a stale hit in the request cache supplied the value for request `r`.”
Let `M(r)` mean “the lookup that could have supplied `r`’s response missed that cache.”
Then `∀r (S(r) → ¬M(r))`.
For the probe `p`, we observed `M(p)`, so `¬S(p)`.
That excludes a stale hit from **that cache on that request**, not caching elsewhere or a stale hit in the original incident.
The independently verified active configuration similarly excludes the simple old-configuration explanation for the probe, not the incident.

If the reader needs to see both paths at once, use a small diagram instead:

```text
Later probe: service returned the old value
  ├─ could be explained by → stale hit in the request cache
  │    └─ requires a hit → the relevant lookup missed → excluded for this probe
  └─ could be explained by → worker still using old configuration
       └─ requires old config → probe worker used new config → excluded for this probe
```

End with what remains open.
The probe narrowed the explanations for a reproduced symptom but did not identify its cause or reconstruct the original incident.
If the next useful check is known, name it and explain what its possible results would distinguish.
