import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from meetstream import MeetStream

from src.agents import MODERATOR, PANELISTS, load_personas, resolve_configs
from src.bots import run_panel
from src.common import PanelError
from src.episode import write_recap
from src.platforms import meeting_link, participant_name


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.saved = []
        self.created = {}
        self.stopped = set()
        self.failure_name = None
        self.kick_live_bot = False
        self.moderator_ready = False
        self.stop = threading.Event()
        self.client = MeetStream(
            api_key="test",
            max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(self.request)),
        )
        self.addCleanup(self.client.close)
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.personas = load_personas("Should teams try a four-day week?", 120)

    def request(self, request):
        route = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, route, body))
        if route == "/mia" and request.method == "GET":
            return httpx.Response(200, json={"agent_configs": self.saved})
        if route == "/mia" and request.method == "POST":
            config_id = f"config-{len(self.saved)}"
            self.saved.append(
                {
                    "AgentConfigID": config_id,
                    "AgentName": body["agent_name"],
                    "Mode": body["mode"],
                    "Agent": body["agent"],
                    "Model": body["model"],
                    "Voice": body["voice"],
                    "Transcriber": body["transcriber"],
                    "WakeWord": body["wake_word"],
                }
            )
            return httpx.Response(200, json={"agent_config_id": config_id})
        if route == "/bots/create_bot":
            if body["bot_name"] == self.failure_name:
                return httpx.Response(400, json={"message": "could not create bot"})
            if not request.headers.get("Idempotency-Key"):
                self.fail("Create Bot omitted the replay key")
            bot_id = f"bot-{len(self.created)}"
            self.created[bot_id] = body["bot_name"]
            return httpx.Response(201, json={"bot_id": bot_id})
        if route.endswith("/status"):
            bot_id = route.split("/")[2]
            status = "Stopped" if bot_id in self.stopped else "InMeeting"
            if (
                self.kick_live_bot
                and self.moderator_ready
                and bot_id == "bot-1"
                and status == "InMeeting"
            ):
                status = "Kicked"
            if self.created[bot_id].startswith("Moderator"):
                self.moderator_ready = True
                if not self.kick_live_bot:
                    self.stop.set()
            return httpx.Response(200, json={"status": status})
        if route.endswith("/remove_bot"):
            self.stopped.add(route.split("/")[2])
            return httpx.Response(202, json={"status": "stopping"})
        raise AssertionError(f"Unexpected request {request.method} {route}")

    def test_reuses_configs_and_refreshes_each_persona_for_a_changed_topic(self):
        first = resolve_configs(self.client, self.personas)
        result = resolve_configs(self.client, self.personas)
        self.assertEqual(first, result)
        self.assertEqual(len(self.saved), 5)
        changed = load_personas("Should campuses ban cars?", 120)
        resolve_configs(self.client, changed)
        self.assertEqual(len(self.saved), 10)
        moderator = self.saved[-1]
        self.assertIn("Should campuses ban cars?", moderator["Model"]["first_message"])
        self.assertTrue(moderator["WakeWord"]["enabled"])
        for config_id in first.values():
            original = next(
                agent for agent in self.saved if agent["AgentConfigID"] == config_id
            )
            self.assertIn(
                "Should teams try a four-day week?", original["Model"]["system_prompt"]
            )

    def test_every_agent_has_a_distinct_wake_word_and_one_spoken_handoff(self):
        def spoken(text):
            return "".join(c.lower() if c.isalnum() else " " for c in text).split()

        cues = {}
        for role, config in self.personas.items():
            self.assertTrue(config["wake_word"]["enabled"])
            self.assertFalse(config["agent"]["enable_interruptions"])
            self.assertEqual(len(config["wake_word"]["words"]), 1)
            cues[role] = config["wake_word"]["words"][0]
        self.assertEqual(len(set(cues.values())), 5)

        greeting = self.personas[MODERATOR]["model"]["first_message"]
        self.assertTrue(
            greeting.endswith("Optimist, take the floor and give your case.")
        )
        for role in PANELISTS:
            model = self.personas[role]["model"]
            self.assertEqual(model["first_message"], "")
            self.assertGreaterEqual(model["max_tokens"], 150)
            self.assertIn("Never repeat your own wake phrase", model["system_prompt"])
            self.assertIn(
                "Moderator, take the floor and continue the panel with this point:",
                model["system_prompt"],
            )
            self.assertIn(
                " ".join(spoken(cues[role])), " ".join(spoken(model["system_prompt"]))
            )
        for role in PANELISTS:
            self.assertIn(
                cues[role],
                " ".join(spoken(self.personas[MODERATOR]["model"]["system_prompt"])),
            )

    def test_rebuttal_claim_follows_receiver_wake_phrase(self):
        moderator = self.personas[MODERATOR]["model"]["system_prompt"]
        for role in ("optimist", "skeptic"):
            self.assertIn(
                f"{role.title()}, take the floor and rebut this claim:", moderator
            )
            self.assertIn(
                "and rebut this claim",
                self.personas[role]["model"]["system_prompt"],
            )
        self.assertIn("My ruling is", moderator)
        self.assertIn("exactly three short sentences", moderator)
        self.assertIn("Thank you for joining the panel.", moderator)

    def test_all_panelists_are_admitted_before_moderator_dispatch(self):
        configs = resolve_configs(self.client, self.personas)
        run_panel(
            self.client,
            self.personas,
            configs,
            "meet",
            "https://meet.google.com/abc-defg-hij",
            self.path,
            self.stop,
            join_timeout=10,
            duration=120,
        )
        creates = [
            body for method, path, body in self.calls if path == "/bots/create_bot"
        ]
        self.assertEqual(
            [body["bot_name"] for body in creates],
            [
                "Panel Recorder (AI)",
                "Optimist (AI)",
                "Skeptic (AI)",
                "Analyst (AI)",
                "Wildcard (AI)",
                "Moderator (AI)",
            ],
        )
        recorder, *panel = creates
        self.assertFalse(recorder["video_required"])
        self.assertIn(
            "meetstream", recorder["recording_config"]["transcript"]["provider"]
        )
        for body in panel:
            self.assertEqual(set(body), {"meeting_link", "bot_name", "agent_config_id"})
        last_create = max(
            i
            for i, (_, route, _) in enumerate(self.calls)
            if route == "/bots/create_bot"
        )
        for bot_id in ("bot-0", "bot-1", "bot-2", "bot-3", "bot-4"):
            self.assertIn(
                ("GET", f"/bots/{bot_id}/status", None), self.calls[:last_create]
            )
        self.assertEqual(self.stopped, self.created.keys())
        self.assertTrue((self.path / "run.json").exists())

    def test_partial_dispatch_stops_every_created_bot(self):
        self.failure_name = "Analyst (AI)"
        configs = resolve_configs(self.client, self.personas)
        with self.assertRaisesRegex(Exception, "could not create bot"):
            run_panel(
                self.client,
                self.personas,
                configs,
                "meet",
                "https://meet.google.com/abc-defg-hij",
                self.path,
                self.stop,
                join_timeout=10,
                duration=120,
                transcribe=False,
            )
        self.assertEqual(self.stopped, {"bot-0", "bot-1"})

    def test_kicked_bot_ends_the_live_panel_and_cleans_up_the_rest(self):
        self.kick_live_bot = True
        configs = resolve_configs(self.client, self.personas)
        with self.assertRaisesRegex(PanelError, "skeptic kicked"):
            run_panel(
                self.client,
                self.personas,
                configs,
                "meet",
                "https://meet.google.com/abc-defg-hij",
                self.path,
                self.stop,
                join_timeout=10,
                duration=120,
                transcribe=False,
            )
        self.assertEqual(self.stopped, self.created.keys())

    def test_platform_links_keep_passcodes_and_reject_other_hosts(self):
        link = "https://org.zoom.us/j/12345678901?pwd=abc"
        self.assertEqual(meeting_link("zoom", link), link)
        self.assertEqual(
            meeting_link("teams", "https://teams.live.com/meet/123?p=abc"),
            "https://teams.live.com/meet/123?p=abc",
        )
        with self.assertRaises(ValueError):
            meeting_link("zoom", "https://zoom.us.example.org/j/12345678901")
        with self.assertRaises(ValueError):
            meeting_link("meet", "https://person@meet.google.com/abc-defg-hij")

    def test_teams_display_names_keep_the_ai_label_without_parentheses(self):
        self.assertEqual(participant_name("teams", "Moderator (AI)"), "Moderator AI")
        self.assertEqual(participant_name("teams", "Moderator AI"), "Moderator AI")
        self.assertEqual(participant_name("meet", "Moderator (AI)"), "Moderator (AI)")

    def test_repeat_collection_preserves_an_edited_recap(self):
        recap = self.path / "recap.md"
        recap.write_text("An edited recap.\n", encoding="utf-8")
        write_recap(
            self.path,
            {"topic": "Test episode", "platform": "meet"},
            [
                (
                    12.0,
                    "Analyst (AI)",
                    "Measure customer response times before and after the change.",
                ),
            ],
        )
        self.assertEqual(recap.read_text(encoding="utf-8"), "An edited recap.\n")
        self.assertIn(
            "Analyst (AI)", (self.path / "transcript.txt").read_text(encoding="utf-8")
        )


if __name__ == "__main__":
    unittest.main()
