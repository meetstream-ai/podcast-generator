import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from src.common import PanelError
from src.http_response import post_bytes
from src.providers import Provider, select_providers
from src.studio_formats import assign_cast


class ProviderTests(unittest.TestCase):
    def test_provider_body_limit_applies_across_chunks(self):
        def respond(request):
            self.assertEqual(request.headers["accept-encoding"], "identity")
            return httpx.Response(200, stream=httpx.ByteStream(b"a" * 65537))

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with self.assertRaisesRegex(PanelError, "size limit"):
                post_bytes(client, "https://provider.test", body={}, limit=65536)
            self.assertEqual(
                len(post_bytes(client, "https://provider.test", body={}, limit=65537)),
                65537,
            )

    def test_anthropic_system_and_key_are_scoped_to_its_endpoint(self):
        def respond(request):
            body = json.loads(request.content)
            if request.url.host == "claude.test":
                self.assertEqual(request.url.path, "/v1/messages")
                self.assertEqual(request.headers["x-api-key"], "private")
                self.assertNotIn("authorization", request.headers)
                self.assertEqual(body["system"], "system")
                self.assertEqual(
                    body["messages"], [{"role": "user", "content": "prompt"}]
                )
                return httpx.Response(
                    200,
                    json={
                        "model": "reported",
                        "stop_reason": "end_turn",
                        "content": [
                            {"type": "thinking", "thinking": "internal"},
                            {"type": "text", "text": "spoken"},
                        ],
                    },
                )
            self.assertNotIn("x-api-key", request.headers)
            self.assertEqual(body["reasoning_effort"], "none")
            self.assertEqual(request.headers["authorization"], "Bearer other")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": "next"}, "finish_reason": "length"}
                    ]
                },
            )

        with (
            patch.dict(os.environ, {"FIRST_KEY": "private", "SECOND_KEY": "other"}),
            httpx.Client(transport=httpx.MockTransport(respond)) as client,
        ):
            first = Provider(
                "a",
                "Claude",
                "chosen",
                "https://claude.test/v1",
                "anthropic",
                "FIRST_KEY",
            )
            other = Provider(
                "b",
                "Other",
                "chosen",
                "https://other.test/v1",
                "chat",
                "SECOND_KEY",
                "none",
            )
            self.assertEqual(
                first.complete(client, "system", "prompt"), ("spoken", True, "reported")
            )
            self.assertEqual(
                other.complete(client, "system", "prompt"), ("next", False, None)
            )

    def test_local_profile_and_hosted_selection(self):
        with TemporaryDirectory() as d:
            config = Path(d) / "providers.json"
            config.write_text(
                json.dumps(
                    {
                        "local": {
                            "name": "Local",
                            "model": "model-a",
                            "base_url": "http://localhost:11434/v1/",
                        },
                        "second": {
                            "name": "Paid",
                            "model": "model-b",
                            "key_env": "TEST_KEY",
                            "base_url": "https://provider.test/v1",
                        },
                    }
                )
            )
            with patch.dict(
                os.environ, {"STUDIO_PROVIDERS_FILE": str(config), "TEST_KEY": ""}
            ):
                profiles = select_providers("local", True)
                cast, routes = assign_cast(profiles, True)
                self.assertEqual(set(cast), {"moderator", "critic", "advocate"})
                self.assertEqual(len(set(routes.values())), 1)
                self.assertEqual(profiles[0].base_url, "http://localhost:11434/v1")
                with self.assertRaisesRegex(PanelError, "exactly one"):
                    select_providers("local,second", True)
                with self.assertRaisesRegex(PanelError, "TEST_KEY"):
                    select_providers("local,second", False)
                with self.assertRaisesRegex(PanelError, "Unknown provider"):
                    select_providers("missing", True)
                with patch.dict(os.environ, {"TEST_KEY": "key"}):
                    self.assertEqual(select_providers(None, True)[0].id, "second")
                    cast, routes = assign_cast(
                        select_providers("second,local", False), False
                    )
                    self.assertEqual(
                        [p.id for p in routes.values()],
                        ["second", "local", "second", "local", "second"],
                    )
                    self.assertEqual(len({s.name for s in cast.values()}), 5)

    def test_remote_profile_with_key_requires_https_even_for_dry_selection(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.json"
            path.write_text(
                json.dumps(
                    {
                        "remote": {
                            "name": "Remote",
                            "model": "demo",
                            "base_url": "http://provider.example/v1",
                            "key_env": "TEST_KEY",
                        }
                    }
                )
            )
            with (
                patch.dict(
                    os.environ,
                    {"STUDIO_PROVIDERS_FILE": str(path), "TEST_KEY": "dummy"},
                ),
                self.assertRaisesRegex(
                    PanelError, "Invalid provider configuration"
                ) as error,
            ):
                select_providers("remote", True)
            self.assertNotIn("dummy", str(error.exception))
