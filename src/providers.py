"""Direct text generation. The studio owns turn order; profiles own transport."""

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from .common import ROOT, PanelError
from .http_response import post_bytes


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    model: str
    base_url: str
    api: str = "chat"
    key_env: str = ""
    reasoning_effort: str = ""

    def complete(self, client, system, prompt):
        key = os.getenv(self.key_env, "").strip() if self.key_env else ""
        user = {"role": "user", "content": prompt}
        body = {"model": self.model, "messages": [user]}
        if self.api == "anthropic":
            path = "messages"
            headers = {"anthropic-version": "2023-06-01", "x-api-key": key}
            body.update(system=system, max_tokens=2048)
        else:
            path = "chat/completions"
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            body["messages"].insert(0, {"role": "system", "content": system})
            limit = (
                "max_completion_tokens"
                if self.base_url == "https://api.openai.com/v1"
                else "max_tokens"
            )
            body[limit] = 2048
            if self.reasoning_effort:
                body["reasoning_effort"] = self.reasoning_effort
        try:
            payload = post_bytes(
                client,
                f"{self.base_url}/{path}",
                headers=headers,
                body=body,
                limit=1024 * 1024,
            )
            data = json.loads(payload)
            if self.api == "anthropic":
                text = " ".join(
                    block["text"]
                    for block in data["content"]
                    if block["type"] == "text"
                )
                return text, data["stop_reason"] == "end_turn", data.get("model")
            choice = data["choices"][0]
            return (
                choice["message"]["content"],
                choice["finish_reason"] == "stop",
                data.get("model"),
            )
        except httpx.HTTPStatusError as exc:
            raise PanelError(
                f"{self.id} ({self.model}) returned HTTP {exc.response.status_code}. Check the key, credits and model ID."
            ) from None
        except httpx.RequestError:
            raise PanelError(
                f"Could not reach provider {self.id}. Check its base URL and connection."
            ) from None
        except (
            KeyError,
            TypeError,
            IndexError,
            ValueError,
            AttributeError,
            RecursionError,
        ):
            raise PanelError(f"{self.id} returned an unexpected completion.") from None


def select_providers(selection, debate):
    path = Path(os.getenv("STUDIO_PROVIDERS_FILE") or ROOT / "providers.json")
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict) or not config:
            raise ValueError
        profiles = {}
        for ident, fields in config.items():
            profile = Provider(id=ident, **fields)
            if not all(isinstance(value, str) for value in vars(profile).values()):
                raise ValueError
            if (
                not re.fullmatch(r"[\w.-]+", ident)
                or not profile.name.strip()
                or not profile.model.strip()
                or (
                    profile.key_env
                    and not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", profile.key_env)
                )
            ):
                raise ValueError
            url = httpx.URL(profile.base_url)
            local = url.host in {"127.0.0.1", "localhost", "::1"}
            if (
                (
                    url.scheme != "https"
                    and not (url.scheme == "http" and (local or not profile.key_env))
                )
                or not url.host
                or url.userinfo
                or url.query
                or url.fragment
            ):
                raise ValueError
            if profile.api not in {"anthropic", "chat"} or (
                profile.api == "anthropic"
                and (not profile.key_env or profile.reasoning_effort)
            ):
                raise ValueError
            profiles[ident] = replace(profile, base_url=profile.base_url.rstrip("/"))
    except (OSError, ValueError, TypeError, httpx.InvalidURL) as exc:
        raise PanelError(
            f"Invalid provider configuration in {path}. Check the profile fields and base URLs."
        ) from exc

    if selection:
        ids = [ident.strip() for ident in selection.split(",")]
    else:
        ids = [
            p.id
            for p in profiles.values()
            if p.key_env and os.getenv(p.key_env, "").strip()
        ]
        if debate:
            ids = ids[:1]
    if not ids:
        raise PanelError(
            "Configure a model API key or explicitly select a local profile. See providers.json."
        )
    if len(ids) > (1 if debate else 5):
        raise PanelError(
            "Select exactly one provider for debate or up to five for podcast."
        )
    result = []
    for ident in ids:
        if ident not in profiles:
            raise PanelError(
                f"Unknown provider {ident!r}. Available profiles: {', '.join(profiles)}."
            )
        profile = profiles[ident]
        if profile.key_env and not os.getenv(profile.key_env, "").strip():
            raise PanelError(f"Set {profile.key_env} for provider {ident}.")
        result.append(profile)
    return result
