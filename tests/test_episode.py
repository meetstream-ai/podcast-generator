import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
from meetstream import MeetStream

from src.common import PanelError
from src.episode import collect, transcript_rows, write_recap


class EpisodeTests(unittest.TestCase):
    def test_invalid_transcript_is_not_cached_and_collection_can_retry(self):
        replies = iter([[None], []])
        client = SimpleNamespace(
            transcripts=SimpleNamespace(get_by_bot=lambda _: next(replies))
        )
        with self.assertRaisesRegex(PanelError, "unexpected transcript"):
            collect(client, self.output, self.manifest, threading.Event(), timeout=0)
        self.assertFalse((self.output / "transcript.json").exists())
        collect(client, self.output, self.manifest, threading.Event(), timeout=0)
        self.assertTrue((self.output / "debate.md").exists())

    def test_malformed_word_timing_uses_segment_fallback(self):
        for words in (123, [{"text": "Hello", "start_timestamp": "unknown"}]):
            segment = {
                "speaker": "Guest",
                "start_time": 2,
                "text": "Hello",
                "words": words,
            }
            self.assertEqual(transcript_rows([segment]), [(2, "Guest", "Hello")])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        self.manifest = {
            "topic": "Should schools use AI tutors?",
            "platform": "meet",
            "bots": {"recorder": "r"},
            "record": False,
        }

    def test_audio_only_collection_writes_local_debate_with_pros_cons_and_transcript(
        self,
    ):
        rows = [
            {
                "speaker": "Optimist (AI)",
                "start_time": 21,
                "transcript": "Tutors could give more pupils a chance to practice.",
            },
            {
                "speaker": "Skeptic (AI)",
                "start_time": 39,
                "transcript": "An inaccurate answer could reinforce a pupil's misconception.",
            },
            {
                "speaker": "Analyst AI",
                "start_time": 51,
                "transcript": "Compare gains against classes taught without automated tutors.",
            },
        ]
        client = SimpleNamespace(transcripts=SimpleNamespace(get_by_bot=lambda _: rows))
        collect(client, self.output, self.manifest, threading.Event(), timeout=0)
        report = (self.output / "debate.md").read_text()
        self.assertIn("## Pros", report)
        self.assertIn("## Cons", report)
        self.assertIn("## Evidence to look for", report)
        self.assertIn("## Full transcript", report)
        self.assertIn("00:00:39", report)
        self.assertIn("An inaccurate answer", report)
        self.assertIn("Compare gains", report)
        self.assertTrue((self.output / "transcript.json").exists())
        self.assertFalse((self.output / "episode.mp4").exists())

    def test_participant_keyed_transcript_interleaves_speakers_by_time(self):
        def word(text, start):
            return {
                "text": text,
                "start_timestamp": {"relative": start},
                "end_timestamp": {"relative": start + 0.5},
            }

        segments = [
            {
                "participant": {"name": "Optimist AI"},
                "words": [word("First turn.", 3), word("Third turn.", 12)],
            },
            {"participant": {"name": "Skeptic AI"}, "words": [word("Second turn.", 8)]},
        ]
        self.assertEqual(
            transcript_rows(segments),
            [
                (3, "Optimist AI", "First turn."),
                (8, "Skeptic AI", "Second turn."),
                (12, "Optimist AI", "Third turn."),
            ],
        )

    def test_successful_empty_transcript_has_an_explicit_empty_report(self):
        client = SimpleNamespace(transcripts=SimpleNamespace(get_by_bot=lambda _: []))
        collect(client, self.output, self.manifest, threading.Event(), timeout=0)
        self.assertIn(
            "No speech was transcribed.", (self.output / "debate.md").read_text()
        )

    def test_local_report_preserves_an_edited_recap_and_escapes_transcript_markup(self):
        (self.output / "recap.md").write_text("Edited by the host.")
        write_recap(
            self.output, self.manifest, [(3, "Guest", "<script>example</script>")]
        )
        report = (self.output / "debate.md").read_text()
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("<script>", report)
        self.assertEqual((self.output / "recap.md").read_text(), "Edited by the host.")

    def test_post_call_transcript_polls_202_then_writes_report(self):
        requests = []

        def respond(request):
            requests.append(request.url.path)
            if len(requests) == 1:
                return httpx.Response(202, json={"message": "Processing"})
            return httpx.Response(
                200,
                json=[
                    {
                        "speaker": "Skeptic AI",
                        "start_time": 26,
                        "transcript": "The downside is the time needed to check all automated notes.",
                    },
                ],
            )

        transport = httpx.MockTransport(respond)
        with MeetStream(
            api_key="test", http_client=httpx.Client(transport=transport)
        ) as client:
            stop = SimpleNamespace(is_set=lambda: False, wait=lambda seconds: False)
            collect(client, self.output, self.manifest, stop, timeout=2)
        self.assertEqual(requests, ["/api/v1/bots/r/get_transcript"] * 2)
        self.assertIn("The downside", (self.output / "debate.md").read_text())

    def test_missing_transcript_returns_actionable_error(self):
        transport = httpx.MockTransport(
            lambda _: httpx.Response(409, json={"message": "no transcript"})
        )
        with (
            MeetStream(
                api_key="test", http_client=httpx.Client(transport=transport)
            ) as client,
            self.assertRaisesRegex(PanelError, "Check whether it entered the meeting"),
        ):
            collect(client, self.output, self.manifest, threading.Event(), timeout=0)
        self.assertFalse((self.output / "transcript.json").exists())

    def test_pending_video_keeps_the_completed_text_report(self):
        def respond(request):
            if request.url.path.endswith("/get_video"):
                return httpx.Response(202, json={"message": "Video still processing"})
            return httpx.Response(
                200,
                json=[
                    {
                        "speaker": "Analyst AI",
                        "start_time": 51,
                        "transcript": "Compare gains against classes taught without automated tutors.",
                    },
                ],
            )

        transport = httpx.MockTransport(respond)
        manifest = dict(self.manifest, record=True)
        stop = threading.Event()
        with (
            MeetStream(
                api_key="test", http_client=httpx.Client(transport=transport)
            ) as client,
            self.assertRaisesRegex(PanelError, "episode.mp4"),
        ):
            collect(client, self.output, manifest, stop, timeout=0)
        self.assertIn("Compare gains", (self.output / "debate.md").read_text())
        self.assertFalse((self.output / "episode.mp4").exists())

    def test_reports_keep_the_spoken_cue_in_the_transcript_only(self):
        handoff = "Moderator, take the floor and continue the panel."
        write_recap(
            self.output,
            self.manifest,
            [
                (
                    15.0,
                    "Optimist (AI)",
                    "Optimist take the floor Personal feedback gives learners more chances to improve. "
                    + handoff,
                ),
                (
                    22.0,
                    "Analyst (AI)",
                    "the evidence The evidence needed is a comparison with ordinary tutoring.",
                ),
            ],
        )
        report = (self.output / "debate.md").read_text()
        brief, transcript = report.split("## Full transcript")
        self.assertIn("gives learners more chances", brief)
        self.assertNotIn(handoff, brief)
        self.assertNotIn("take the floor", brief)
        self.assertIn("Optimist take the floor", transcript)
        self.assertIn(handoff, transcript)
        self.assertNotIn("the evidence The evidence", brief)
        self.assertIn("The evidence needed is a comparison", brief)
        self.assertIn("the evidence The evidence", transcript)

    def test_report_distinguishes_a_missing_partial_and_completed_ruling(self):
        marker = "My ruling is that both proposals need a fair trial."
        cases = [
            ([(6, "Guest", marker)], "No moderator ruling was detected."),
            ([(6, "Moderator AI", marker)], "The closing sign-off was not detected."),
            (
                [
                    (6, "Moderator (AI)", marker),
                    (10, "Moderator (AI)", "Thank you for joining the panel."),
                ],
                marker,
            ),
        ]
        for index, (rows, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                output = self.output / str(index)
                output.mkdir()
                write_recap(output, self.manifest, rows)
                brief = (output / "recap.md").read_text()
                self.assertIn("## Moderator’s ruling", brief)
                self.assertIn(expected, brief)
                if index == 2:
                    self.assertNotIn("The closing sign-off was not detected.", brief)
