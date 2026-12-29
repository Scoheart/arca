"""Logs CLI validation and forwarding without a running gateway."""

import contextlib
import io
import json
import sys
import unittest
from unittest.mock import AsyncMock, patch

from agw import __main__ as cli


class LogsCliTests(unittest.TestCase):
    def invoke(self, args, result=None, error=None):
        command = AsyncMock(return_value=result or [], side_effect=error)
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", ["agrctl", *args]),
            patch.object(cli.os, "umask"),
            patch.object(cli, "command", command),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                cli.main()
                status = 0
            except SystemExit as exc:
                status = exc.code
        return status, stdout.getvalue(), stderr.getvalue(), command

    def test_no_filters_preserves_original_command(self):
        status, out, err, command = self.invoke(["--json", "logs"], [{"event": "ok"}])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out), [{"event": "ok"}])
        self.assertEqual(err, "")
        command.assert_awaited_once_with("logs", host=None)

    def test_filters_and_timezone_conversion(self):
        ref = "0123456789abcdef"
        status, _, err, command = self.invoke(
            [
                "logs",
                "--agent",
                "synthetic",
                "--limit",
                "2000",
                "--trace",
                ref,
                "--flow",
                ref,
                "--selection",
                ref,
                "--since",
                "1970-01-01T08:00:00+08:00",
                "--before",
                "1970-01-01T00:00:01.234Z",
            ]
        )
        self.assertEqual(status, 0)
        self.assertEqual(err, "")
        command.assert_awaited_once_with(
            "logs",
            host="synthetic",
            limit=2000,
            trace=ref,
            flow=ref,
            selectionRef=ref,
            since=0,
            before=1234,
        )
        status, _, _, command = self.invoke(["logs", "--since", "1234567890123"])
        self.assertEqual(status, 0)
        command.assert_awaited_once_with("logs", host=None, since=1234567890123)

    def test_invalid_arguments_never_echo_input(self):
        marker = "private-synthetic-marker"
        for args in (
            ["logs", "--limit", marker],
            ["logs", "--limit", "0"],
            ["logs", "--limit", "2001"],
            ["logs", "--trace", "ABCDEF0123456789"],
            ["logs", "--flow", marker],
            ["logs", "--selection", marker],
            ["logs", "--since", "2026-12-20T12:00:00"],
            ["logs", "--before", marker],
            ["--json", "logs", "--unknown", marker],
            ["--json=" + marker, "logs"],
            ["--" + marker, "logs"],
            ["logs", "--limit"],
        ):
            with self.subTest(args=args):
                status, out, err, command = self.invoke(args)
                self.assertEqual(status, 2)
                self.assertEqual(out, "")
                self.assertNotIn(marker, err)
                self.assertNotIn("ABCDEF", err)
                command.assert_not_awaited()

    def test_command_errors_are_redacted(self):
        marker = "private-synthetic-marker"
        status, out, err, command = self.invoke(
            ["logs", "--agent", marker], error=RuntimeError(marker)
        )
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertNotIn(marker, err)
        self.assertIn("Could not query logs", err)
        command.assert_awaited_once()
