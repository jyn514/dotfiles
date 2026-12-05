---
name: workstation-hardening
description: >-
  Assess and improve a developer workstation or local host that stores or invokes sensitive credentials or capabilities.
  Use for broad workstation-hardening requests, same-uid process isolation, launcher secret handling,
  hardware-token workflows, PAM or sudo trade-offs, SSH key posture, Secure Boot, encrypted-disk limits,
  and other host hardening choices. For broad requests, establish a concrete local threat model before choosing controls.
  Not for web application review, network perimeter design, incident response, or a generic checklist with no named asset.
---

# Workstation hardening

Reduce the path by which the named attacker can reach the named local capability.

## Require a threat model before acting

Do not recommend or apply a hardening control until you can state:

- the local asset or capability at risk;
- the plausible attacker and what makes that attacker plausible here;
- the concrete path from attacker to asset;
- why that path matters under the user's goals;
- the friction or recovery constraint that could change the choice.

If the user asks for general hardening, narrow it into one or more concrete threat models first.
Read-only inventory that helps form the model is fine.
Do not turn that inventory into a checklist of controls to apply by default.
If the model cannot be inferred from the request and available evidence, ask focused questions.
Pause only the dependent hardening work.
Do not collapse same-uid code execution, password replay, remote login, physical access, and hardware-token loss into “local attacker.”
If the user corrects the credential source or access path, discard conclusions built on the old path and inspect the new one.

Read [the control map](references/control-map.md) after the asset and attacker are clear.
It helps choose a control class without turning the task into a baseline checklist.

## Inspect the real path

Inspect the launcher, secret source, file modes, process environment, service state, PAM stack, SSH configuration, boot chain, and enrolled hardware keys that actually participate in the path.
Include session copies and offline caches that expose the named asset.
Revoking a credential or protecting one browser profile does not remove mail or attachments cached elsewhere.
Use the smallest read-only probe that can distinguish the live behavior from a plausible alternative.
For host services, EFI state, or other facts hidden by sandboxing, request an unsandboxed read-only check before drawing a conclusion.

Treat installed, configured, loaded, and effective as different states.
A package on disk, an enabled service, or a written config file does not establish that the relevant boundary is active in the current boot or session.
Verify the consumer that matters: the running service, the real session root, the active PAM stack, or the firmware state.

## Choose the smallest matching control

Prefer the smallest supported control that blocks the current attacker path and fits the user’s friction budget.
Do not recommend a control because it sounds stronger in the abstract.
Explain what path it blocks, what path remains, and what user cost it adds.
Label general hygiene separately from controls that protect the named capability directly.

Some distinctions recur:

For same-uid isolation, first decide whether the goal is to protect one named target or to impose a rule across the whole uid.
A target-specific boundary can attach to one launcher, executable, or service.
A user-wide sibling rule must cover the full set of processes and peer operations that the chosen mechanism uses to decide access.
Transition-based confinement usually has to cover the relevant launch paths.
Operation-based mediation usually has to cover the relevant read or trace hooks.
For AppArmor specifically, a target-only profile does not block ordinary unconfined same-uid readers because AppArmor skips the ptrace cross-check for an unconfined tracer.
Do not treat that shape as a target boundary unless the reader side is also confined.
For a user-wide sibling rule, prefer operation-based mediation when the kernel hook can express the denied read or trace directly.
Treat launch-tree allowlists as fragile.
If the design names trusted session roots, such as `user@.service`, ssh, mosh, or a display manager, inspect the live session tree before rollout and show that every required root is covered.
Missing one root can both break legitimate sessions and leave an uncovered path.
Do not present a target-specific confinement mechanism as a user-wide boundary unless that coverage has been shown.

- same-uid secret exposure needs a same-uid boundary such as a separate account or mediated `/proc` and ptrace access;
  file mode `0600` and `hidepid` do not solve same-uid reads by themselves;
- password replay can justify hardware-backed authentication;
  removing a password fallback also changes lockout and recovery behavior;
- physical boot tampering needs a verified boot chain such as signed UKIs under Secure Boot;
  disk encryption alone leaves mutable unencrypted boot components outside that guarantee.

Before a broad host control such as a `/proc` mount option, login or session-root policy, or user-wide LSM rule, verify the exact attacker action first.
If the candidate does not block that read, trace, login, or boot path in a representative case, stop before accepting its broader host cost.

When several mechanisms remain plausible, record the current goal, observed facts, unknowns, candidate mechanisms, and rejected mechanisms before continuing.
Do the same when a failed candidate starts to expand the search.
Use that record to compare the next option against the original threat model rather than against the last failure.

When the user rejects the stronger boundary, state the residual exposure precisely and continue with the best remaining option.
Use [work-selection](../work-selection/SKILL.md) before adding another substantive prerequisite, workaround, or hardening layer.
Use [human-review-packets](../human-review-packets/SKILL.md) before asking the user to approve a lockout-prone auth change or firmware-key enrollment.

## Keep public and private state separate

Public configuration can track generic hardware-token support, generic launcher plumbing, reusable policy names, generic service names, and operator docs.
Keep machine-local secret names, ciphertext, serial numbers, secret-specific service names, recovery data, and admin URLs or paths in local state unless the user explicitly wants them published.
Document local rotation and recovery beside the local state that needs it.

## Verify the boundary

Verify the control at the attacker’s observation point.
For same-uid isolation, test the actual sibling read or trace path from the real session tree.
For LSM or service changes, confirm the kernel or service loaded the policy after the required reboot, reload, or relogin.
For PAM or hardware-token changes, inspect the real stack order and confirm a recovery path before removing a fallback.
For Secure Boot, verify firmware state and the signed boot artifact that will actually run.
If the threat model includes a person with firmware setup access, treat a firmware admin password and external-boot settings as separate controls.
Secure Boot being enabled does not prove it is hard to disable.

For a broad host control, also test representative allowed behavior and rollback.
A rule that blocks the attacker path can still break login, parent debugging, session services, ssh, tmux, or reboot recovery.

Do not claim a control works when only the configuration step is complete.
State what remains unverified until the reload boundary has happened.

## Worked choices

### A launcher exports a secret into a child process

If the concern is same-uid malware, a locked secret store and `0600` files stop being relevant once the launcher has already placed the secret in memory.
Inspect whether a sibling can read or trace that process.
If it can, prefer a real same-uid boundary first.
If the user keeps one account, use the best supported mediation available, shorten secret lifetime where practical, disable avoidable dumps, and keep the residual exposure to the target process explicit.

### A trusted app needs private on-disk data

A trusted browser needs its cookies, but unrelated same-uid programs must not read them.
The goal is to protect the browser's data from those readers, not to restrict its legitimate desktop and file access.
Peer authentication or file ownership may depend on the existing uid and primary gid.
Changing them can break integrations even when a smaller file-access boundary would suffice.

On Linux, one option is a root-owned parent directory that grants traversal only to an app-private group.
The contained data can remain owned by the ordinary user while the browser receives that group as a supplementary group.
Grant it only through a trusted launch path, such as a fixed service; keep it out of both the account's persistent groups and the login session.
If process-read exceptions trust ancestors, the untrusted launch requester must not become a trusted ancestor of the browser.

Verify the launch routes actually used, including URL/MIME handlers—not just the CLI and desktop icon.
Inspect the selected handler's `Exec`, then confirm that the resulting process uses the intended credentials and profile.

The directory boundary does not by itself block reads through memory, open file descriptors, or `/proc`.
Verify those paths independently from the ordinary session, and check that the real credential and desktop integrations still work.
Direct children inherit the group unless a later launch boundary changes credentials.
State whether those children are trusted or remain an accepted exposure.
Choose this combination only when it fits the named attacker path and interoperability constraints, not as a default hardening layer.

### A user wants fresh hardware presence for sudo

First distinguish replay of a stolen password from code already running under the user’s uid.
A hardware-backed PAM path can stop password replay.
It does not prove that the command asking for the touch is benign, because malicious code under the same uid can wait for the same touch and piggyback on it.
Before removing password fallback, count enrolled recovery paths and make the lockout consequence concrete.

### An encrypted laptop still has mutable boot files

If `/boot` is outside the encrypted volume, an attacker with physical access can replace code that runs before the disk unlock prompt.
Use Secure Boot only with the signed artifact that contains the kernel, initramfs, and command line that will actually boot.
Check the current boot loader and artifact layout before choosing the enrollment path.
If the attacker can open firmware setup, decide separately whether Secure Boot must also be hard to disable.
That may require a firmware admin password and external-boot restrictions.

### A launcher needs to migrate an encrypted credential to a new hardware key

Keep the old ciphertext, its matching identity file, and the key that decrypts it usable for rollback until the launcher completes a fresh authenticated request with the installed replacement pair.
Confirm the destination slot is unused before generating a key. Test the new identity with dummy data before decrypting the real credential.

When the tool supports encrypting to a public recipient, use it for the encryption side of a streaming conversion. Passing an identity instead can make encryption open the same token that decryption is using, even when the keys occupy different slots.
Keep plaintext out of files and terminal output. Check both exit statuses before trusting the staged ciphertext: encryption can succeed on empty or partial input after decryption fails.
Verify that the staged file uses the intended encryption and that the new key decrypts it before cutover. If the launcher reads two separate files, do not run it with only one replaced.

Re-encryption protects the new ciphertext, not copies of the old ciphertext. If the plaintext is a revocable credential and an old copy may be exposed, decide separately whether to rotate it. Verify the replacement works before revoking the old credential when both can coexist.
Do not erase the old hardware key until you know which other ciphertext still depends on it.

## Finish

Report the observed facts, the chosen control, the effective state, the remaining exposure, and any recovery step the user still needs.
Keep the assessment tied to the named attacker path rather than expanding into unrelated hardening.

This skill must trigger for “can sibling processes read the token my launcher passes to a local tool?”
It must trigger for “should I remove password fallback from sudo if I use a YubiKey?”
It must trigger for “does Secure Boot still matter if my disk is encrypted?”
It must not trigger for “review this web app for XSS” or “scan my cloud account for exposed keys.”
