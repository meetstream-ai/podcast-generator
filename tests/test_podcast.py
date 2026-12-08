import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from src.common import PanelError
from src.podcast import clean_turn, complete_turn
from src.providers import Provider
from src.studio_formats import AGENDA, CAST, assign_cast
from src.studio_output import write_episode

SPEECH = (
    "That has a real cost for the team. I'd try a smaller change first and see "
    "whether it actually saves people time."
)


class PodcastTests(unittest.TestCase):
    def test_reasoning_prefix_is_excluded_from_spoken_turn(self):
        self.assertEqual(
            clean_turn("<think>private reasoning</think>" + SPEECH), SPEECH
        )
        self.assertEqual(clean_turn("<think>unfinished " + SPEECH), "")
        self.assertEqual(clean_turn("<think>private reasoning</think>"), "")

    def test_all_five_models_receive_the_prior_conversation_in_order(self):
        providers = [
            Provider(k, v.name, f"{k}-model", f"https://{k}.test/v1")
            for k, v in CAST.items()
        ]
        cast, routes = assign_cast(providers, False)
        requests = []
        transcript = []

        def reply(request):
            body = json.loads(request.content)
            requests.append(body)
            self.assertEqual(request.url.host, body["model"].split("-")[0] + ".test")
            return httpx.Response(
                200,
                json={
                    "model": body["model"],
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": SPEECH}}
                    ],
                },
            )

        with httpx.Client(transport=httpx.MockTransport(reply)) as client:
            for chapter, turns in AGENDA:
                for role, cue in turns:
                    result = complete_turn(
                        client, routes[role], cast, role, cue, "Quiet hours", transcript
                    )
                    sent = requests[-1]
                    self.assertEqual(sent["model"], routes[role].model)
                    context = json.loads(sent["messages"][-1]["content"])[
                        "conversation"
                    ]
                    self.assertEqual(
                        [turn["speaker"] for turn in context],
                        [CAST[turn["role"]].name for turn in transcript],
                    )
                    self.assertTrue(all(turn["text"] == SPEECH for turn in context))
                    transcript.append({"role": role, "chapter": chapter, **result})

        self.assertEqual(len({request["model"] for request in requests}), 5)
        self.assertEqual(transcript[0]["role"], "host")
        self.assertEqual(transcript[-1]["role"], "host")

    def test_truncated_or_mislabeled_turn_is_retried_but_never_used(self):
        calls = []

        def reply(request):
            calls.append(json.loads(request.content))
            text = SPEECH if len(calls) == 2 else f"OpenAI: {SPEECH}"
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": text}}
                    ],
                },
            )

        with httpx.Client(transport=httpx.MockTransport(reply)) as client:
            turn = complete_turn(
                client,
                Provider("hermes", "Hermes", "hermes3", "http://localhost/v1"),
                CAST,
                "storyteller",
                "React to this",
                "Quiet hours",
                [],
            )
        self.assertEqual(turn["text"], SPEECH)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["model"], "hermes3")

    def test_provider_error_does_not_expose_response_body_or_switch_models(self):
        calls = []

        def reply(request):
            calls.append(request)
            return httpx.Response(401, text="private provider details")

        with (
            httpx.Client(transport=httpx.MockTransport(reply)) as client,
            self.assertRaisesRegex(PanelError, r"anthropic .* HTTP 401") as error,
        ):
            complete_turn(
                client,
                Provider(
                    "anthropic",
                    "Claude",
                    "test-model",
                    "https://api.anthropic.com/v1",
                    "anthropic",
                ),
                CAST,
                "observer",
                "Open",
                "A topic",
                [],
            )
        self.assertEqual(len(calls), 1)
        self.assertNotIn("private provider details", str(error.exception))

    def test_show_notes_use_rendered_timestamps_and_label_demo(self):
        episode = {
            "topic": "Which [notes] should we read?",
            "demo": True,
            "complete": True,
            "turns": [
                {
                    "role": "host",
                    "chapter": "One thing to try",
                    "closing": True,
                    "text": SPEECH,
                    "start_seconds": 82.3,
                }
            ],
            "audio": {"duration_seconds": 100},
        }
        with TemporaryDirectory() as dir_name:
            output = Path(dir_name)
            write_episode(output, episode)
            notes = (output / "show-notes.md").read_text()
            transcript = (output / "transcript.md").read_text()
            self.assertIn("Scripted demo. Dialogue was supplied.", notes)
            self.assertIn("01:22 · One thing to try", notes)
            self.assertIn("01:22 · OpenAI", transcript)
            self.assertIn("[Listen to the episode](episode.mp3)", notes)
            self.assertNotIn("gpt-4.1-mini", notes)
