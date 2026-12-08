import argparse
import json
import os
import re
import signal
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv
from meetstream import DEFAULT_BASE_URL, MeetStream, MeetStreamError

from .agents import MODERATOR, PANELISTS, load_personas, resolve_configs
from .bots import remove_bots, run_panel
from .common import ROOT, PanelError
from .episode import collect, format_saved
from .platforms import PLATFORMS, meeting_link, participant_name, platform_for
from .session import active_run, forget_run, live_manifest, request_stop


def positive_seconds(value):
    seconds = int(value)
    if seconds <= 0:
        raise argparse.ArgumentTypeError("Supply a positive number of seconds.")
    return seconds


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="launch", description="Launch a five-voice AI panel with MeetStream."
    )
    parser.add_argument(
        "--platform",
        choices=PLATFORMS,
        help="Override platform detection from the invite",
    )
    parser.add_argument("--link", help="Full meeting invite link")
    parser.add_argument("--topic", help="Topic text or a slug from --list-topics")
    parser.add_argument("--list-topics", action="store_true")
    parser.add_argument(
        "--sample", action="store_true", help="Show the illustrative sample report"
    )
    parser.add_argument(
        "--duration",
        type=positive_seconds,
        default=720,
        help="Live time limit in seconds (default 720)",
    )
    parser.add_argument(
        "--join-timeout",
        type=positive_seconds,
        default=180,
        help="Lobby time limit per admission stage (default 180)",
    )
    recording = parser.add_mutually_exclusive_group()
    recording.add_argument(
        "--record", action="store_true", help="Also save an MP4 video"
    )
    recording.add_argument(
        "--no-transcript",
        action="store_true",
        help="Run only the five speakers without a local debate report",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="New output directory for the report and run manifest",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate inputs and show the panel without dispatching",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--collect",
        type=Path,
        metavar="RUN",
        help="Fetch overdue recording and transcript files for a completed run",
    )
    modes.add_argument(
        "--cleanup",
        type=Path,
        metavar="RUN",
        help="Remove bots listed in a run manifest",
    )
    modes.add_argument(
        "--report",
        type=Path,
        metavar="RUN",
        help="Format an existing local transcript without contacting MeetStream",
    )
    modes.add_argument(
        "--stop",
        action="store_true",
        help="Gracefully stop the active panel in this checkout",
    )
    args = parser.parse_args(argv)
    if args.sample:
        print(
            (ROOT / "examples/sample-report.txt").read_text(encoding="utf-8"), end=""
        )
        return 0
    if args.report:
        try:
            manifest = json.loads(
                (args.report / "run.json").read_text(encoding="utf-8")
            )
            format_saved(args.report, manifest)
            return 0
        except (PanelError, OSError, KeyError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    if args.list_topics or not (args.stop or args.cleanup or args.collect):
        try:
            topics = json.loads(
                (ROOT / "topics/topics.json").read_text(encoding="utf-8")
            )
            if not isinstance(topics, dict) or not all(
                isinstance(v, str) for v in topics.values()
            ):
                raise ValueError
        except (OSError, ValueError):
            parser.error("Check topics/topics.json. It must map topic slugs to titles.")
    if args.list_topics:
        for slug, title in topics.items():
            print(f"{slug:22} {title}")
        return 0

    state = ROOT / "runs"
    load_dotenv(ROOT / ".env")
    if args.stop:
        try:
            args.cleanup = request_stop(state)
        except (PanelError, OSError, TypeError, ValueError) as exc:
            print(f"Could not request a stop: {exc}", file=sys.stderr)
            return 1
        if args.cleanup is None:
            return 0
        if not (args.cleanup / "run.json").is_file():
            forget_run(state, args.cleanup)
            if (args.cleanup / "transcript.json").is_file():
                print(f"No active run. Saved dialogue is in {args.cleanup}.")
            else:
                print("The previous launch exited before dispatching bots.")
            return 0
        print("Recovering bots from the interrupted panel.", flush=True)

    recovery = args.collect or args.cleanup
    if not recovery:
        args.link = args.link or os.environ.get("PANEL_LINK")
        args.topic = args.topic or os.environ.get("PANEL_TOPIC")
        if not (args.link and args.topic):
            parser.error(
                "Supply --link and --topic or set PANEL_LINK and PANEL_TOPIC in .env."
            )
        try:
            args.platform = args.platform or platform_for(args.link)
            link = meeting_link(args.platform, args.link)
        except ValueError as exc:
            parser.error(str(exc))
        topic = " ".join(topics.get(args.topic, args.topic).split())
        if not 1 <= len(topic) <= 300:
            parser.error("Supply a topic between 1 and 300 characters.")
        spoken_topic = " ".join(re.findall(r"\w+", topic.casefold()))
        if any(
            f"{role} take the floor" in spoken_topic for role in (*PANELISTS, MODERATOR)
        ):
            parser.error("Keep the panelists' wake phrases out of the episode topic.")
        personas = load_personas(topic, args.duration)
        if args.dry_run:
            print(f"{args.platform} • {topic}")
            for config in personas.values():
                name = participant_name(args.platform, config["agent_name"])
                print(f"  {name} ({config['voice']['voice_id']})")
            if not args.no_transcript:
                recorder = participant_name(args.platform, "Panel Recorder (AI)")
                purpose = "transcript and video" if args.record else "transcript"
                print(f"  {recorder} ({purpose})")
            return 0

    if not os.environ.get("MEETSTREAM_API_KEY", "").strip():
        parser.error("Set MEETSTREAM_API_KEY or add it to .env next to launch.")

    stop = threading.Event()
    previous = {
        sig: signal.signal(sig, lambda *_: stop.set())
        for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        with MeetStream(base_url=DEFAULT_BASE_URL, timeout=12) as client:
            if recovery:
                manifest = live_manifest(recovery)
                if args.collect:
                    collect(client, recovery, manifest, stop)
                else:
                    issue = remove_bots(client, manifest["bots"])
                    if issue:
                        raise PanelError(issue)
                    forget_run(state, recovery)
                    print("All listed bots have left the meeting.")
                return 0

            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            output = args.output or state / f"{stamp}-{args.platform}-{uuid4().hex[:8]}"
            with active_run(state, output, stop) as requested_stop:
                print(f"Run directory {output}", flush=True)
                configs = resolve_configs(client, personas)
                completed = run_panel(
                    client,
                    personas,
                    configs,
                    args.platform,
                    link,
                    output,
                    requested_stop,
                    join_timeout=args.join_timeout,
                    duration=args.duration,
                    record=args.record,
                    transcribe=not args.no_transcript,
                    topic=topic,
                )
            if completed and not args.no_transcript:
                # A first Ctrl+C ends the show. A further signal cancels collection.
                stop.clear()
                manifest = json.loads((output / "run.json").read_text(encoding="utf-8"))
                collect(client, output, manifest, stop)
            return 0 if completed else 130
    except (MeetStreamError, PanelError, OSError, KeyError, ValueError) as exc:
        if isinstance(exc, MeetStreamError):
            # API error bodies may repeat private invite URLs or provider values.
            detail = f"MeetStream {type(exc).__name__}"
            if exc.status:
                detail += f" (HTTP {exc.status})"
            if exc.request_id:
                detail += f", request {exc.request_id}"
            print(detail + ". See quickstart.md.", file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
