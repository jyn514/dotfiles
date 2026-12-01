"""Show results from native suites that pytest runs as single items."""


def pytest_terminal_summary(terminalreporter):
    summaries = [
        value
        for report in terminalreporter.stats.get("passed", ())
        for name, value in report.user_properties
        if name == "native_suite_summary"
    ]
    if summaries:
        terminalreporter.section("Native test results")
        for summary in summaries:
            for line in summary.splitlines():
                terminalreporter.write_line(line)
