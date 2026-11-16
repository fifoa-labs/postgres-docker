"""Test integration-runner diagnostics without a Docker daemon."""
import contextlib
import io
import subprocess
import unittest
from unittest import mock

import integration


class IntegrationHelperTests(unittest.TestCase):
    def test_database_entries_ignore_properties_comments_and_header(self):
        toc = """;
;     dbname: app
; Selected TOC Entries:
10; 1262 16384 DATABASE - app app_admin
11; 0 0 DATABASE PROPERTIES - app app_admin
12; 0 0 COMMENT - DATABASE app app_admin
13; 0 0 TABLE public products app_admin
"""
        self.assertEqual(integration.database_entries(toc),
                         ["10; 1262 16384 DATABASE - app app_admin"])

    def test_empty_selected_listing_has_no_database_entries(self):
        self.assertEqual(integration.database_entries("; TOC Entries: 4\n; Selected TOC Entries:\n;\n"), [])

    def test_subprocess_error_follows_container_logs(self):
        error = subprocess.CalledProcessError(
            1, ["docker", "exec", "test-container", "restore"],
            output="command stdout\n", stderr="ERROR: archive validation failed\n")
        with contextlib.redirect_stderr(io.StringIO()) as output:
            integration.report_failure(error, "LOG: database ready\n")
        text = output.getvalue()
        self.assertLess(text.index("LOG: database ready"), text.index("INTEGRATION FAILED:"))
        self.assertLess(text.index("INTEGRATION FAILED:"), text.index("command stdout"))
        self.assertTrue(text.endswith("ERROR: archive validation failed\n"))

    def test_assertion_error_is_reported_without_container_logs(self):
        with contextlib.redirect_stderr(io.StringIO()) as output:
            integration.report_failure(integration.IntegrationError("round trip differs"))
        self.assertEqual(output.getvalue(), "INTEGRATION FAILED: round trip differs\n")

    def test_failure_output_is_flushed_when_redirected(self):
        with mock.patch("builtins.print") as printer:
            integration.report_failure(integration.IntegrationError("failed"), "container log")
        for call in printer.call_args_list:
            self.assertIs(call.kwargs["flush"], True)


if __name__ == "__main__":
    unittest.main()
