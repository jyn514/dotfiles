"""Run the Pi Bun suite and report its results without splitting the process."""

from xml.etree import ElementTree


def test_pi_bun(run_native_suite, tmp_path, request):
    report_path = tmp_path / "bun.xml"
    run_native_suite([
        "bun", "test", "./tests/pi",
        "--reporter=junit", f"--reporter-outfile={report_path}",
    ])
    report = ElementTree.parse(report_path)
    cases = report.findall(".//testcase")
    skipped = [case for case in cases if case.find("skipped") is not None]
    passed = sum(
        case.find("skipped") is None
        and case.find("failure") is None
        and case.find("error") is None
        for case in cases
    )
    lines = [f"Pi Bun: {passed} passed, {len(skipped)} skipped"]
    lines.extend(
        f"  SKIPPED {case.attrib['file']}: {case.attrib['name']}"
        for case in skipped
    )
    # xdist forwards report properties to the controller's terminal summary hook.
    request.node.user_properties.append(("native_suite_summary", "\n".join(lines)))
