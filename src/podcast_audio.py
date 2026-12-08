import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from imageio_ffmpeg import get_ffmpeg_exe

from .common import PanelError
from .http_response import post_bytes

RATE = 24000
SPEECH_URL = "https://api.openai.com/v1/audio/speech"
LOUDNESS = "I=-16:TP=-1.5:LRA=8"


def run_audio(command):
    try:
        result = subprocess.run(command, check=False, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        raise PanelError(f"Could not run {Path(command[0]).name}.") from None
    if result.returncode:
        raise PanelError(
            f"{Path(command[0]).name} could not render the audio. Check the installed voices and FFmpeg."
        )
    return result


def speech(client, engine, speaker, text, directory, ffmpeg):
    if engine in {"macos", "espeak"}:
        if engine == "macos":
            clip = directory / "voice.aiff"
            command = [
                "say",
                "-v",
                speaker.mac_voice,
                "-r",
                "168",
                "-o",
                str(clip),
                "--",
                text,
            ]
        else:
            clip = directory / "voice.wav"
            voices = {
                "alloy": "en-us",
                "ash": "en-gb",
                "coral": "en+f3",
                "onyx": "en+m3",
                "nova": "en+f4",
            }
            command = [
                "espeak-ng",
                "-v",
                voices[speaker.voice],
                "-s",
                "168",
                "-w",
                str(clip),
                "--",
                text,
            ]
        run_audio(command)
        return run_audio(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(clip),
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-f",
                "s16le",
                "-",
            ]
        ).stdout
    try:
        return post_bytes(
            client,
            SPEECH_URL,
            limit=16 * 1024 * 1024,
            body={
                "model": "gpt-4o-mini-tts",
                "voice": speaker.voice,
                "input": text,
                "response_format": "pcm",
                "instructions": "Speak as a relaxed, engaged podcast participant. Vary pace naturally, with light emphasis and clean enunciation.",
            },
        )
    except httpx.HTTPStatusError as exc:
        raise PanelError(
            f"OpenAI speech returned HTTP {exc.response.status_code}. Check the API key and credits."
        ) from None
    except httpx.RequestError:
        raise PanelError("Could not reach OpenAI speech.") from None


def loudness(ffmpeg, source, *, pcm=False):
    args = ["-f", "s16le", "-ar", str(RATE), "-ac", "1"] if pcm else []
    log = run_audio(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            *args,
            "-i",
            str(source),
            "-af",
            f"loudnorm={LOUDNESS}:print_format=json",
            "-f",
            "null",
            "-",
        ]
    ).stderr.decode("utf-8", errors="replace")
    match = re.search(r'\{\s*"input_i"[^}]+\}', log)
    if not match:
        raise PanelError("FFmpeg did not report episode loudness.")
    return json.loads(match.group())


def render_audio(output, turns, cast, engine, key, stop):
    try:
        ffmpeg = get_ffmpeg_exe()
    except RuntimeError:
        raise PanelError(
            "FFmpeg is unavailable. Set IMAGEIO_FFMPEG_EXE to an installed FFmpeg executable."
        ) from None
    with TemporaryDirectory(dir=output) as temporary:
        directory = Path(temporary)
        combined = directory / "episode.pcm"
        frames = 0
        timings = []
        chapter = None
        with (
            combined.open("wb") as file,
            httpx.Client(
                headers={"Authorization": f"Bearer {key}"}, timeout=75
            ) as client,
        ):
            for turn in turns:
                if stop.is_set():
                    return None
                if frames:
                    gap = RATE // 2 if turn["chapter"] != chapter else RATE // 4
                    file.write(b"\0\0" * gap)
                    frames += gap
                chapter = turn["chapter"]
                speaker = cast[turn["role"]]
                pcm = speech(client, engine, speaker, turn["text"], directory, ffmpeg)
                if len(pcm) < RATE or len(pcm) % 2:
                    raise PanelError(
                        f"Speech synthesis returned incomplete audio for {speaker.name}."
                    )
                timings.append(frames / RATE)
                file.write(pcm)
                frames += len(pcm) // 2

        if stop.is_set():
            return None
        measured = loudness(ffmpeg, combined, pcm=True)
        normalize = (
            f"loudnorm={LOUDNESS}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
            f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
            f":offset={measured['target_offset']}:linear=true"
        )
        result = directory / "episode.mp3"
        run_audio(
            [
                ffmpeg,
                "-v",
                "error",
                "-f",
                "s16le",
                "-ar",
                str(RATE),
                "-ac",
                "1",
                "-i",
                str(combined),
                "-af",
                normalize,
                "-ar",
                "44100",
                "-ac",
                "1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "112k",
                str(result),
            ]
        )
        final = loudness(ffmpeg, result)
        integrated, peak = float(final["input_i"]), float(final["input_tp"])
        if not (-17 <= integrated <= -15 and peak <= -1):
            raise PanelError(
                f"Episode audio missed the mastering target ({integrated} LUFS, {peak} dBTP)."
            )
        if stop.is_set():
            return None
        for turn, start in zip(turns, timings):
            turn["start_seconds"] = round(start, 3)
        result.replace(output / result.name)
        return {
            "duration_seconds": round(frames / RATE, 3),
            "sample_rate": 44100,
            "channels": 1,
            "integrated_lufs": integrated,
            "true_peak_dbtp": peak,
            "voice_engine": engine,
        }
