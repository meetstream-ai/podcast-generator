import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from src.common import ROOT
from src.podcast import main


class StudioModeTests(unittest.TestCase):
    def test_demo_uses_local_speech_unless_cloud_narration_is_requested(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            copytree(ROOT / "examples", root / "examples")
            for mode, options, expected in (
                ("podcast", [], "macos"),
                ("debate", ["--debate"], "macos"),
                ("cloud", ["--voice-engine", "openai"], "openai"),
            ):
                with (
                    self.subTest(mode=mode),
                    patch.dict(os.environ, {"OPENAI_API_KEY": "fixture"}, clear=True),
                    patch("src.podcast.ROOT", root),
                    patch("src.podcast.sys.platform", "darwin"),
                    patch(
                        "src.podcast.render_audio", return_value={"duration_seconds": 1}
                    ) as render,
                    redirect_stdout(StringIO()),
                ):
                    self.assertEqual(
                        main(["--demo", "--output", str(root / mode), *options]), 0
                    )
                    self.assertEqual(render.call_args.args[3], expected)

    def run_studio(self, directory, argv, env, responder):
        client = httpx.Client(transport=httpx.MockTransport(responder))
        with (
            patch.dict(os.environ, env, clear=True),
            patch("src.podcast.ROOT", directory),
            patch("src.podcast.httpx.Client", return_value=client),
            redirect_stdout(StringIO()),
            redirect_stderr(StringIO()),
        ):
            return main(
                [
                    *argv,
                    "--topic",
                    "Should teams set quiet hours?",
                    "--output",
                    str(directory / "out"),
                    "--transcript-only",
                ]
            )

    def test_npm_debate_short_form_uses_one_profile_despite_other_keys(self):
        requests = []

        def respond(request):
            requests.append(request)
            n = len(requests)
            body = json.loads(request.content)
            self.assertEqual(
                len(json.loads(body["messages"][-1]["content"])["conversation"]), n - 1
            )
            return httpx.Response(
                200,
                json={
                    "model": "claude-reported",
                    "content": [
                        {
                            "type": "text",
                            "text": "A small team could try this rule for two weeks, review missed calls each morning, and decide together whether the gain justifies the cost.",
                        }
                    ],
                    "stop_reason": "end_turn",
                },
            )

        with TemporaryDirectory() as temp:
            d = Path(temp)
            env = {
                "npm_config_debate": "true",
                "DEBATE_PROVIDER": "anthropic",
                "ANTHROPIC_API_KEY": "one",
                "OPENAI_API_KEY": "another",
            }
            self.assertEqual(self.run_studio(d, [], env, respond), 0)
            self.assertEqual(len(requests), 6)
            self.assertEqual({r.url.host for r in requests}, {"api.anthropic.com"})
            episode = json.loads((d / "out/transcript.json").read_text())
            self.assertTrue(episode["complete"])
            self.assertEqual({t["provider"] for t in episode["turns"]}, {"anthropic"})
            for section in ("Pros", "Cons", "Verdict"):
                self.assertIn(f"## {section}", (d / "out/show-notes.md").read_text())

    def test_failed_podcast_keeps_saved_turn_and_releases_marker(self):
        calls = []

        def respond(request):
            calls.append(request)
            if len(calls) > 1:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "Today we will ask whether quiet hours can protect a small team while leaving someone available for genuinely urgent work."
                            },
                            "finish_reason": "stop",
                        }
                    ]
                },
            )

        with TemporaryDirectory() as temp:
            d = Path(temp)
            env = {
                "npm_config_multi": "true",
                "PODCAST_PROVIDERS": "openai,xai",
                "OPENAI_API_KEY": "a",
                "XAI_API_KEY": "b",
            }
            # Storyteller (seat five) also uses the first profile in a two-profile rotation.
            self.assertEqual(self.run_studio(d, ["agent", "podcast"], env, respond), 1)
            episode = json.loads((d / "out/transcript.json").read_text())
            self.assertFalse(episode["complete"])
            self.assertEqual(episode["mode"], "multi-agent-podcast")
            self.assertEqual(len(episode["turns"]), 1)
            self.assertFalse((d / "runs/.active-panel.json").exists())

    def test_mismatched_demo_stops_before_creating_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "examples").mkdir()
            (root / "examples/podcast-demo.json").write_text(
                '{"topic":"test","turns":["too few"]}'
            )
            stderr = StringIO()
            with (
                patch("src.podcast.ROOT", root),
                redirect_stderr(stderr),
                self.assertRaises(SystemExit),
            ):
                main(["--demo", "--transcript-only"])
            self.assertIn("one spoken line per scheduled turn", stderr.getvalue())
            self.assertFalse((root / "runs").exists())
