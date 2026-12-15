#!/bin/sh
# shellcheck disable=SC2329 # The production functions appended by the test call these fixtures.
exists() { test -x "$GLIDE_TEST_BIN/$1"; }
install_arch_repo_or_aur glide-browser-bin glide-browser-bin
exit "$?"
