import json
import sys
from time import monotonic, sleep
from uuid import uuid4

from meetstream import MeetStreamError, NotFoundError

from .agents import MODERATOR, PANELISTS
from .common import PanelError, save_text
from .platforms import participant_name

RECORDER = "recorder"
POLL_INTERVAL = 2
DEPARTED = {
    "botnotallowed",
    "botrejected",
    "cancelled",
    "denied",
    "done",
    "error",
    "failed",
    "kicked",
    "mediaexpired",
    "mediaprocessing",
    "notallowed",
    "stopped",
}
DEPARTING = DEPARTED | {"leaving", "recordingpermissiondenied"}
CLEAN_END = {"leaving", "stopped", "mediaprocessing", "done", "mediaexpired"}


def ready(platform, status):
    if platform == "zoom":
        return status in {"recordingpermissionallowed", "recording"}
    return status in {"inmeeting", "recording"}


def poll_status(client, roster, previous):
    for role, bot_id in roster.items():
        status = client.bots.status(bot_id)["status"]
        if previous.get(role) != status:
            print(f"{role.capitalize()} • {status}", flush=True)
            previous[role] = status
    return {role: previous[role].casefold() for role in roster}


def departures(statuses):
    return ", ".join(
        f"{role} {status}" for role, status in statuses.items() if status in DEPARTING
    )


def wait_for_join(client, platform, roster, previous, deadline, stop):
    while not stop.is_set():
        statuses = poll_status(client, roster, previous)
        if issue := departures(statuses):
            raise PanelError(f"Panel lost a bot during admission ({issue}).")
        if all(ready(platform, status) for status in statuses.values()):
            return True
        if monotonic() >= deadline:
            missing = ", ".join(
                role for role, status in statuses.items() if not ready(platform, status)
            )
            raise PanelError(
                f"Timed out waiting for {missing}. Check lobby and recording permissions."
            )
        stop.wait(min(POLL_INTERVAL, max(0, deadline - monotonic())))
    return False


def remove_bots(client, roster, stop_wait=45):
    pending = dict(roster)
    errors = {}
    for role, bot_id in reversed(list(roster.items())):
        try:
            client.bots.remove(bot_id)
        except NotFoundError:
            pending.pop(role)
        except MeetStreamError as exc:
            errors[role] = f"HTTP {exc.status}" if exc.status else type(exc).__name__

    deadline = monotonic() + stop_wait
    while pending:
        for role, bot_id in list(pending.items()):
            try:
                status = client.bots.status(bot_id)["status"].casefold()
                if status in DEPARTED:
                    pending.pop(role)
            except NotFoundError:
                pending.pop(role)
            except MeetStreamError:
                continue
        if not pending or monotonic() >= deadline:
            break
        sleep(min(POLL_INTERVAL, max(0, deadline - monotonic())))

    if pending:
        detail = ", ".join(
            f"{role} ({errors.get(role, 'departure unconfirmed')})" for role in pending
        )
        return f"Could not confirm cleanup for {detail}."
    return None


def run_panel(
    client,
    personas,
    configs,
    platform,
    link,
    output,
    stop,
    *,
    join_timeout,
    duration,
    record=False,
    transcribe=True,
    topic="",
):
    roster = {}
    previous = {}
    run_id = uuid4()
    manifest = {
        "platform": platform,
        "topic": topic,
        "record": record,
        "bots": roster,
        "episode_started": False,
    }

    def save_manifest():
        save_text(output / "run.json", json.dumps(manifest, indent=2) + "\n")

    def dispatch(role):
        body = {"meeting_link": link}
        if role == RECORDER:
            body.update(
                {
                    "bot_name": participant_name(platform, "Panel Recorder (AI)"),
                    "audio_required": True,
                    "video_required": record,
                    "recording_config": {
                        "transcript": {"provider": {"meetstream": {"language": "en"}}},
                    },
                }
            )
            if record:
                body["recording_config"]["video_layout"] = "speaker_view"
        else:
            name = participant_name(platform, personas[role]["agent_name"])
            body.update(bot_name=name, agent_config_id=configs[role])
        result = client.bots.create(body, idempotency_key=f"{run_id}-{role}")
        roster[role] = result["bot_id"]
        save_manifest()
        print(f"{body['bot_name']} dispatched.", flush=True)

    try:
        save_manifest()
        if (transcribe or record) and not stop.is_set():
            dispatch(RECORDER)
        for role in PANELISTS:
            if stop.is_set():
                return False
            dispatch(role)
        deadline = monotonic() + join_timeout
        if not wait_for_join(client, platform, roster, previous, deadline, stop):
            return False

        # MIA's first_message is its join greeting. Admit the moderator last.
        print(
            "Panelists are ready. Admit the moderator to start the opening.", flush=True
        )
        if stop.is_set():
            return False
        dispatch(MODERATOR)
        if not wait_for_join(
            client, platform, roster, previous, monotonic() + join_timeout, stop
        ):
            return False
        manifest["episode_started"] = True
        save_manifest()
        print(
            "Panel is live. Use npm stop or Ctrl+C to end the episode and remove the bots.",
            flush=True,
        )

        deadline = monotonic() + duration
        while monotonic() < deadline and not stop.is_set():
            statuses = poll_status(client, roster, previous)
            if departures(statuses):
                if all(status in CLEAN_END for status in statuses.values()):
                    break
                # Give the platform time to report a room-wide end.
                if all(
                    status not in DEPARTING or status in CLEAN_END
                    for status in statuses.values()
                ):
                    if stop.wait(4):
                        break
                    statuses = poll_status(client, roster, previous)
                    if all(status in CLEAN_END for status in statuses.values()):
                        break
                raise PanelError(f"Panel lost a live bot ({departures(statuses)}).")
            stop.wait(min(POLL_INTERVAL, max(0, deadline - monotonic())))
        return True
    finally:
        issue = remove_bots(client, roster)
        if issue:
            message = f"{issue} Retry with ./launch --cleanup '{output}'."
            if sys.exc_info()[0] is None:
                raise PanelError(message)
            print(message, file=sys.stderr)
        if roster and not issue:
            manifest["cleanup_confirmed"] = True
            save_manifest()
            print("All dispatched bots have left the meeting.", flush=True)
