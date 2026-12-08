import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.common import PanelError
from src.launch import main as live_main
from src.session import active_run, forget_run, request_stop


class SessionTests(unittest.TestCase):
    def test_request_from_second_process_handle_stops_only_the_active_run(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            first = Path(directory) / "first"
            second = Path(directory) / "second"
            with active_run(state, first, threading.Event()) as stop:
                self.assertFalse(stop.is_set())
                with (
                    self.assertRaisesRegex(PanelError, "already running"),
                    active_run(state, second, threading.Event()),
                ):
                    self.fail("A second launch acquired the same checkout lock")
                self.assertIsNone(request_stop(state))
                self.assertTrue(stop.wait(0))
            with active_run(state, second, threading.Event()) as stop:
                self.assertFalse(stop.is_set())
            self.assertIsNone(request_stop(state))

    def test_interrupted_run_can_be_recovered_after_lock_is_released(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            output = Path(directory) / "episode"
            with (
                self.assertRaisesRegex(RuntimeError, "terminated"),
                active_run(state, output, threading.Event()),
            ):
                raise RuntimeError("terminated")
            self.assertEqual(request_stop(state), output.resolve())
            forget_run(state, output)
            self.assertIsNone(request_stop(state))

    def test_invalid_pointer_does_not_select_relative_directory(self):
        with TemporaryDirectory() as directory:
            state = Path(directory)
            pointer = state / ".active-panel.json"
            for value in ("relative", "", None):
                pointer.write_text(json.dumps(value))
                with self.assertRaisesRegex(PanelError, "Invalid active run path"):
                    request_stop(state)
                self.assertTrue(pointer.exists())

    def test_stop_is_available_while_editing_topic_catalog(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch("src.launch.ROOT", root),
                active_run(root / "runs", root / "episode", threading.Event()) as stop,
            ):
                self.assertEqual(live_main(["--stop"]), 0)
                self.assertTrue(stop.is_set())

    def test_invalid_live_manifest_keeps_the_recovery_pointer(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            state, old, new = root / "state", root / "meeting", root / "studio"
            with (
                self.assertRaises(RuntimeError),
                active_run(state, old, threading.Event()),
            ):
                raise RuntimeError("interrupted")
            for malformed in (
                None,
                {},
                {"bots": []},
                {"bots": {"host": "id"}, "cleanup_confirmed": "false"},
            ):
                with self.subTest(manifest=malformed):
                    (old / "run.json").write_text(json.dumps(malformed))
                    with (
                        self.assertRaises(PanelError),
                        active_run(state, new, threading.Event()),
                    ):
                        self.fail("An invalid manifest cannot confirm cleanup")
                    self.assertFalse(new.exists())
                    self.assertEqual(request_stop(state), old.resolve())

    def test_new_run_preserves_pending_meeting_cleanup(self):
        with TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            old = Path(directory) / "meeting"
            new = Path(directory) / "studio"
            with (
                self.assertRaises(RuntimeError),
                active_run(state, old, threading.Event()),
            ):
                (old / "run.json").write_text('{"bots":{"moderator":"test"}}')
                raise RuntimeError("interrupted")
            with (
                self.assertRaisesRegex(PanelError, "needs cleanup"),
                active_run(state, new, threading.Event(), recover=False),
            ):
                self.fail("Studio must not replace the pending meeting")
            self.assertEqual(request_stop(state), old.resolve())
            self.assertFalse(new.exists())
            (old / "run.json").write_text(
                '{"bots":{"moderator":"test"},"cleanup_confirmed":true}'
            )
            with active_run(state, new, threading.Event(), recover=False):
                self.assertTrue(new.exists())
