# Tool and command use

## Version-sensitive CLI questions

Read the installed command's built-in help before answering a version-sensitive CLI question.

## Remote source and GitHub metadata

Clone remote source with `git clone --depth 1` into a temporary directory instead of reading it through `gh api`.
Use the `gh` CLI for other GitHub metadata to avoid REST rate limits.
Use GraphQL only for metadata that `gh` does not otherwise expose.

## File copying and validation

### File copying

When copying an existing file for direct modification, use `cp` and verify the copy with `cmp` or an equivalent check instead of reconstructing it.

### Validation

Do not treat `git diff --check` as correctness evidence.
When validation strategy is unclear, read [Testing with evidence](testing.md).

## Choosing languages

Avoid shell scripts unless the code is trivial process spawning.
When an existing shell wrapper starts owning structured data, reconsider the language for the whole wrapper before adding another helper.
Calling `jq` to serialize one request can still be simple argument passing.
If the wrapper needs an HTML parser to extract headings and update page metadata, prefer moving the wrapper to that language over adding a helper.

Use Clojure, Rust, or TypeScript according to the domain.
Use another language when the project needs a library or tool specific to that language ecosystem.
Use `uv`, not `venv` or direct `pip`, for Python projects.

## Configuration and daemons

After changing configuration, verify that the running application loaded it before interpreting test results.
When diagnosing a daemon, check the running process's executable and version, not only the installed version.

## Inspection output

Before searching a whole tree, name the fact you need and start with the file most likely to establish it.
To check a TypeScript dependency’s public API, start with the installed package’s `.d.ts` declarations rather than searching all of `node_modules`.

When a broad search is useful, cap line length as well as the number of matches.
Even one matching line from a source map can overwhelm the output.

Treat repeated output truncation as a signal to change the inspection approach.
Filter irrelevant output, use bounded reads when you need the details yourself, or delegate a large reading task when a worker can return findings and source references.
Do not repeat substantially the same oversized request.

## Cargo builds across revisions

When comparing Rust revisions, isolate Cargo’s build state for each revision. With shared build state, `--manifest-path` can point to the right checkout while Cargo reuses the wrong executable. The sandbox separates build state by workspace path; if your environment does not, or you swap revisions at the same path, use separate build and target directories. Keep `CARGO_HOME` shared for dependency downloads.

Use separate `CARGO_TARGET_DIR`s if you need to keep and invoke both binaries directly. Separate build directories alone still let Cargo overwrite the shared final executable path.

If a binary behaves like the wrong revision or a test reads the wrong checkout, retry with fresh build and target directories before debugging the source.

## Log and packet collection

Before collecting logs or packets, narrow the filter to the endpoints or component under investigation.
If broader capture is needed to find an unknown source, bound it by time or count, then narrow it.

## Arguments and ad-hoc scripts

Protect arguments beginning with `--` from option parsing, usually with `--` or an option such as `rg -e` that explicitly accepts the value.
Put multiline ad-hoc scripts in temporary files instead of embedding them in a shell command.
