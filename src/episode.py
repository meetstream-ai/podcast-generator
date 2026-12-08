import json
import re
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import urlsplit

import httpx
from meetstream import (
    ConflictError,
    NotFoundError,
    NotReadyError,
    segment_speaker,
    segment_start,
    segment_text,
)

from .bots import RECORDER
from .common import PanelError, markdown, save_text


def download(url, target):
    if not isinstance(url, str) or urlsplit(url).scheme != "https":
        raise PanelError("MeetStream did not return an HTTPS recording link.")
    part = None
    try:
        with httpx.stream("GET", url, timeout=30) as response:
            response.raise_for_status()
            with NamedTemporaryFile(
                dir=target.parent, suffix=".part", delete=False
            ) as output:
                part = Path(output.name)
                for chunk in response.iter_bytes():
                    output.write(chunk)
        if not part.stat().st_size:
            raise PanelError("MeetStream returned an empty recording.")
        part.replace(target)
    except httpx.HTTPError as exc:
        raise PanelError(
            f"Could not download {target.name} ({type(exc).__name__})."
        ) from None
    finally:
        if part is not None:
            part.unlink(missing_ok=True)


def seconds(value):
    if isinstance(value, (int, float)) and isfinite(value) and value >= 0:
        return value
    return None


def word_seconds(word, field):
    stamp = word.get(field)
    return seconds(stamp.get("relative")) if isinstance(stamp, dict) else None


def transcript_rows(segments):
    pieces = []
    for segment in segments:
        speaker = " ".join(segment_speaker(segment).split())
        words = segment.get("words")
        if not isinstance(words, list):
            words = []
        timed = [
            (
                word_seconds(word, "start_timestamp"),
                word_seconds(word, "end_timestamp"),
                " ".join(word.get("text", "").split()),
            )
            for word in words
            if isinstance(word, dict) and isinstance(word.get("text"), str)
        ]
        if (
            timed
            and len(timed) == len(words)
            and all(start is not None for start, _, _ in timed)
        ):
            pieces.extend(
                (start, end or start, speaker, text)
                for start, end, text in timed
                if text
            )
        elif caption := " ".join(segment_text(segment).split()):
            pieces.append((seconds(segment_start(segment)), None, speaker, caption))

    pieces.sort(key=lambda piece: piece[0] if piece[0] is not None else float("inf"))
    rows = []
    last_end = None
    for start, end, speaker, text in pieces:
        if (
            rows
            and rows[-1][1] == speaker
            and last_end is not None
            and start is not None
            and start <= last_end + 3
        ):
            rows[-1][2].append(text)
        else:
            rows.append((start, speaker, [text]))
        last_end = end
    return [(start, speaker, " ".join(parts)) for start, speaker, parts in rows]


def timestamp(start):
    if start is None:
        return "--:--:--"
    minutes, sec = divmod(int(start), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{sec:02}"


def excerpt_for(role, line):
    line = re.split(
        r"\b(?:back to you,?\s+moderator|moderator[,.]?\s+take the floor)\b",
        line,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" ,")
    # Speaker labels can drift across cue boundaries.
    line = re.sub(
        rf"^{re.escape(role)}[,.]?\s+take the floor\b[.!?,]?\s*(?:take the floor\b[.!?,]?\s*)?",
        "",
        line,
        flags=re.IGNORECASE,
    )
    # The recorder can assign the end of the moderator cue to the analyst.
    if role == "Analyst":
        line = re.sub(
            r"^the evidence[,.]?\s+(?=the evidence\b)", "", line, flags=re.IGNORECASE
        )
    # A brief affirmation can follow the last words of the moderator's question.
    line = re.sub(r"^(?:[a-z]{2,10} )?Absolutely[.!]?\s+(?=[A-Z])", "", line)
    sentences = re.split(r"(?<=[.!?])\s+", line)
    if role == "Wildcard":
        for index, sentence in enumerate(sentences):
            if re.match(r"^(what if|imagine|one option)\b", sentence, re.IGNORECASE):
                sentences = sentences[index:]
                break
    sentences = [sentence for sentence in sentences if len(sentence.split()) >= 7]
    if not sentences:
        return ""
    first = sentences[0]
    if len(first.split()) > 55:
        return " ".join(first.split()[:55]).rstrip(".,;:") + "…"
    if len(sentences) > 1 and len((first + " " + sentences[1]).split()) <= 55:
        return first + " " + sentences[1]
    return first


def ruling_section(rows):
    section = ["## Moderator’s ruling", ""]
    ruling = re.compile(r"\bmy ruling is\b", re.IGNORECASE)
    sign_off = re.compile(r"\bthank you for joining the panel\b", re.IGNORECASE)
    moderators = {"moderator (ai)", "moderator ai"}
    for index in range(len(rows) - 1, -1, -1):
        start, speaker, text = rows[index]
        if speaker.casefold() not in moderators:
            continue
        match = ruling.search(text)
        if match is None:
            continue
        for _, next_speaker, next_text in rows[index + 1 :]:
            if next_speaker.casefold() not in moderators:
                break
            text += " " + next_text
        closing = sign_off.search(text, match.end())
        excerpt = text[
            match.start() : closing.start() if closing else len(text)
        ].strip()
        section.extend((f"**{timestamp(start)}** — “{markdown(excerpt)}”", ""))
        if not closing:
            section.extend(("The closing sign-off was not detected.", ""))
        return section
    return section + ["No moderator ruling was detected.", ""]


def write_recap(output, manifest, rows):
    save_text(
        output / "transcript.txt",
        "".join(
            f"[{timestamp(start)}] {speaker}: {line}\n" for start, speaker, line in rows
        ),
    )

    groups = (
        ("Pros", "Optimist"),
        ("Cons", "Skeptic"),
        ("Evidence to look for", "Analyst"),
        ("Alternatives and trade-offs", "Wildcard"),
    )
    topic = markdown(" ".join(manifest["topic"].split()))
    platform = {"meet": "Google Meet", "zoom": "Zoom", "teams": "Microsoft Teams"}.get(
        manifest["platform"], "Meeting"
    )
    brief = [
        f"# {topic}",
        "",
        f"**Platform** {platform}",
        "",
        "Selected quotes are grouped by panel role. Timestamps show elapsed time from the recorder’s start.",
        "",
    ]
    for title, role in groups:
        brief.extend((f"## {title}", ""))
        excerpts = []
        for start, speaker, line in rows:
            normalized = speaker.casefold().replace(" (ai)", " ai")
            if normalized != f"{role.casefold()} ai":
                continue
            excerpt = excerpt_for(role, line)
            if not excerpt:
                continue
            if excerpt.casefold() in {point.casefold() for _, _, point in excerpts}:
                continue
            excerpts.append((start, speaker, excerpt))
            if len(excerpts) == 2:
                break
        if excerpts:
            for start, speaker, excerpt in excerpts:
                brief.append(
                    f"- **{markdown(speaker)} · {timestamp(start)}** — “{markdown(excerpt)}”"
                )
        else:
            brief.append(f"No substantial {role} turn in the transcript.")
        brief.append("")

    brief.extend(ruling_section(rows))
    transcript = ["## Full transcript", ""]
    for start, speaker, text in rows:
        transcript.extend(
            (f"**{timestamp(start)} · {markdown(speaker)}**", "", markdown(text), "")
        )
    if not rows:
        transcript.extend(("No speech was transcribed.", ""))
    save_text(output / "debate.md", "\n".join(brief + transcript), preserve=True)
    save_text(
        output / "recap.md",
        "\n".join(brief + ["[Full speaker transcript](debate.md#full-transcript)", ""]),
        preserve=True,
    )


def format_saved(output, manifest):
    segments = json.loads((output / "transcript.json").read_text(encoding="utf-8"))
    if not isinstance(segments, list) or any(
        not isinstance(segment, dict) for segment in segments
    ):
        raise PanelError("Expected a MeetStream transcript in transcript.json.")
    write_recap(output, manifest, transcript_rows(segments))
    print(f"Debate report available at {output / 'debate.md'}.", flush=True)


def collect(client, output, manifest, stop, timeout=300):
    bot_id = manifest["bots"].get(RECORDER)
    if not bot_id:
        raise PanelError("This run has no transcript recorder.")

    video = output / "episode.mp4"
    transcript = output / "transcript.json"
    formatted = False
    if stop.is_set():
        raise PanelError("Collection interrupted.")
    deadline = monotonic() + timeout
    if not transcript.exists():
        print("Waiting for MeetStream to finish the post-call transcript.", flush=True)

    while True:
        pending = []
        if not transcript.exists():
            try:
                segments = client.transcripts.get_by_bot(bot_id)
                if not isinstance(segments, list) or any(
                    not isinstance(segment, dict) for segment in segments
                ):
                    raise PanelError(
                        "MeetStream returned an unexpected transcript format."
                    )
                save_text(
                    transcript,
                    json.dumps(segments, ensure_ascii=False, indent=2) + "\n",
                    preserve=True,
                )
            except (NotReadyError, NotFoundError):
                pending.append(transcript.name)
            except ConflictError:
                raise PanelError(
                    "MeetStream has no transcript for this recorder. Check whether it entered the meeting."
                ) from None
        if transcript.exists() and not formatted:
            format_saved(output, manifest)
            formatted = True
        if manifest.get("record") and not video.exists():
            try:
                response = client.bots.video(bot_id)
                url = response.get("video_url")
                if url:
                    download(url, video)
                    print(f"Video saved in {video}.", flush=True)
                else:
                    pending.append(video.name)
            except (NotReadyError, NotFoundError):
                pending.append(video.name)
        if not pending:
            return
        if monotonic() >= deadline:
            raise PanelError(
                f"Timed out waiting for {', '.join(pending)}. Retry ./launch --collect '{output}'."
            )
        if stop.wait(min(5, max(0, deadline - monotonic()))):
            raise PanelError(
                f"Collection interrupted. Retry ./launch --collect '{output}'."
            )
