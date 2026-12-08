import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx

from src.podcast import main
from src.voice_topic import confirm_topic


class VoiceTopicTests(unittest.TestCase):
    def test_readback_and_correction(self):
        prompts = []
        heard = iter(["a wrong topic", "no", "four day weeks", "yes, but wait", "yes"])
        self.assertEqual(
            confirm_topic(prompts.append, heard.__next__), "four day weeks"
        )
        self.assertIn("a wrong topic", prompts[1])
        self.assertIn("four day weeks", prompts[-1])

    def test_silence_uncertainty_and_cancellation(self):
        for utterances in (
            ["", "", ""],
            ["topic", "", "maybe", "not yes"],
            ["cancel"],
            ["topic", "cancel"],
            ["a" * 301, "cancel"],
        ):
            with self.subTest(utterances=utterances):
                self.assertIsNone(
                    confirm_topic(lambda _: None, iter(utterances).__next__)
                )

    def test_studio_generates_only_after_confirmed_topic(self):
        for decision in ("cancel", "yes"):
            self.check_studio_decision(decision)

    def check_studio_decision(self, decision):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "result"
            confirmed = False

            def voice(kind):
                nonlocal confirmed
                self.assertEqual(kind, "podcast")
                self.assertFalse(out.exists())
                topic = confirm_topic(
                    lambda _: None, iter(["quiet hours", decision]).__next__
                )
                confirmed = topic is not None
                return topic

            def reply(request):
                self.assertTrue(confirmed)
                brief = json.loads(
                    json.loads(request.content)["messages"][-1]["content"]
                )
                self.assertEqual(brief["topic"], "quiet hours")
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {
                                    "content": "Quiet hours give a small team more time to focus while still allowing someone to pick up the phone during emergencies."
                                },
                            }
                        ]
                    },
                )

            with (
                patch.dict(
                    os.environ,
                    {
                        "PODCAST_PROVIDERS": "openai",
                        "OPENAI_API_KEY": "test",
                        "PODCAST_TOPIC": "old default",
                    },
                    clear=True,
                ),
                patch("src.podcast.ROOT", root),
                patch("src.podcast.spoken_topic", side_effect=voice),
                patch(
                    "src.podcast.httpx.Client",
                    return_value=httpx.Client(transport=httpx.MockTransport(reply)),
                ) as create_client,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(
                    main(["--voice-topic", "--transcript-only", "--output", str(out)]),
                    0,
                )
            if decision == "yes":
                self.assertEqual(
                    len(json.loads((out / "transcript.json").read_text())["turns"]),
                    11,
                )
            else:
                self.assertFalse(out.exists())
                create_client.assert_not_called()

    def test_conflicting_flags_fail_before_microphone(self):
        for extra in (["--topic", "x"], ["--demo"]):
            with (
                patch("src.podcast.spoken_topic", new_callable=Mock) as mic,
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                try:
                    main(["--voice-topic", *extra])
                finally:
                    mic.assert_not_called()
