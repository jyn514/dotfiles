#!/bin/sh
# Run the real push wrapper checks in the Rust test binary, swapping only the
# last network hop for a disposable Git repository. Keep libtest output out of
# the Git porcelain stream forwarded to JJ.
set -eu
printf '%s\0' "$@" > "$JJ_PROXY_TEST_GIT_ARGS"
exec 3>&1
exec "$JJ_PROXY_TEST_BINARY" --exact push::tests::local_transport_child --nocapture >&2
