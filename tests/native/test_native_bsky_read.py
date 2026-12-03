"""Run the bsky-read offline suite with its supported Node runtime."""


def test_bsky_read(run_native_suite):
    run_native_suite(["npm", "--prefix", "tools/bsky-read", "test"])
