import hashlib
import json

from .common import ROOT

PANELISTS = ("optimist", "skeptic", "analyst", "wildcard")
MODERATOR = "moderator"

SECTIONS = {
    "mode": "Mode",
    "model": "Model",
    "voice": "Voice",
    "transcriber": "Transcriber",
    "agent": "Agent",
    "wake_word": "WakeWord",
}


def load_personas(topic, duration):
    spoken_topic = topic if topic.endswith((".", "?", "!")) else topic + "."
    personas = {}
    for role in (*PANELISTS, MODERATOR):
        config = json.loads(
            (ROOT / "personas" / f"{role}.json").read_text(encoding="utf-8")
        )
        # Standby agents may only hear the end cue, so every persona gets the topic.
        model = config["model"]
        model["system_prompt"] = (
            model["system_prompt"]
            .replace("{duration}", str(duration))
            .replace("{topic}", topic)
        )
        model["first_message"] = model["first_message"].replace(
            "{spoken_topic}", spoken_topic
        )
        personas[role] = config
    return personas


def resolve_configs(client, personas):
    saved = client.mia.list().get("agent_configs") or []
    result = {}
    for role, config in personas.items():
        fingerprint = hashlib.sha256(
            json.dumps(config, sort_keys=True).encode()
        ).hexdigest()[:16]
        name = f"AI Panel / {config['agent_name']} [{fingerprint}]"
        for remote in saved:
            if remote.get("AgentName") != name:
                continue
            if all(
                all(
                    (remote.get(field) or {}).get(key) == value
                    for key, value in config[section].items()
                )
                if isinstance(config[section], dict)
                else remote.get(field) == config[section]
                for section, field in SECTIONS.items()
            ):
                result[role] = remote["AgentConfigID"]
                break
        else:
            request = {**config, "agent_name": name}
            response = client.mia.create(request)
            result[role] = response["agent_config_id"]
    return result
