"""Write studio transcripts and show notes after each completed turn."""

import json

from .common import markdown, save_text
from .studio_formats import CAST, SHOW


def save_json(path, data):
    save_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def clock(seconds):
    if seconds is None:
        return "—"
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02}:{seconds:02}"


def write_episode(output, episode):
    save_json(output / "transcript.json", episode)
    title = markdown(episode["topic"])
    debate = episode.get("mode") == "debate"
    seats = episode.get("cast")
    if not seats:
        # Original transcripts identified the four guests by brand.
        seats = {k: {"name": v.name} for k, v in CAST.items()}
        seats.update(
            {v.name.lower(): {"name": v.name} for k, v in CAST.items() if k != "host"}
        )
        seats = {
            k: v
            for k, v in seats.items()
            if any(t["role"] == k for t in episode["turns"])
        }

    status = (
        "Scripted demo. Dialogue was supplied."
        if episode["demo"]
        else "One dialogue model plays all debate roles."
        if debate
        else "Five AI speakers."
    )
    chapters = []
    transcript = [f"# {title}", "", f"{SHOW} · {status}", ""]
    if not episode["complete"]:
        transcript.extend(("Partial episode. Generation has not completed.", ""))
    for turn in episode["turns"]:
        timestamp = clock(turn.get("start_seconds"))
        if not chapters or chapters[-1][1] != turn["chapter"]:
            chapters.append((timestamp, turn["chapter"]))
            transcript.extend((f"## {turn['chapter']}", ""))
        transcript.extend(
            (
                f"**{timestamp} · {markdown(seats[turn['role']]['name'])}**",
                "",
                markdown(turn["text"]),
                "",
            )
        )
    notes = [f"# {title}", "", f"{SHOW} · {status}", ""]
    if not episode["complete"]:
        notes.extend(("Partial episode. Generation has not completed.", ""))
    if episode.get("audio"):
        audio = episode["audio"]
        notes.extend(
            (
                f"[Listen to the episode](episode.mp3) · {clock(audio['duration_seconds'])}",
                "",
            )
        )
    notes.extend(("## Chapters", ""))
    notes.extend(f"- {stamp} · {chapter}" for stamp, chapter in chapters)
    if debate:
        for turn in episode["turns"]:
            if turn["chapter"] in {"Pros", "Cons", "Verdict"}:
                notes.extend(("", f"## {turn['chapter']}", "", markdown(turn["text"])))
    elif episode["turns"] and episode["turns"][-1].get("closing"):
        notes.extend(
            ("", "## One thing to try", "", markdown(episode["turns"][-1]["text"]))
        )
    notes.extend(("", "## Cast", ""))
    for seat in seats.values():
        item = markdown(seat["name"]) + " (AI)"
        if seat.get("provider"):
            item += f" · {markdown(seat['provider'])} / {markdown(seat['model'])}"
        notes.append(f"- {item}")
    notes.extend(("", "[Full speaker transcript](transcript.md)", ""))
    save_text(output / "transcript.md", "\n".join(transcript))
    save_text(output / "show-notes.md", "\n".join(notes))
