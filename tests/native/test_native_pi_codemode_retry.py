"""Exercise the Codemode retry extension against the selected Pi SDK offline."""


def test_pi_codemode_retry(run_native_suite):
    run_native_suite(["node", "--test", "tests/pi/native_codemode_retry.mjs"])
