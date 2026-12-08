"""Offline English topic dictation and explicit spoken confirmation."""

import re
import subprocess
import sys
from shutil import which

from .common import PanelError


def confirm_topic(speak, listen, kind="podcast"):
    candidate = ""
    misses = 0
    while misses < 3:
        if candidate:
            speak(
                f"I heard: {candidate}. Start the {kind}? Say yes, no to try again, or cancel."
            )
        else:
            speak(f"What topic would you like for the {kind}?")
        heard = " ".join(listen().split())
        command = re.sub(r"[^\w\s]", "", heard.casefold()).strip()
        if command in {"cancel", "stop", "never mind", "nevermind"}:
            return None
        if candidate:
            if command in {"yes", "yes please", f"yes start the {kind}"}:
                return candidate
            if command in {"no", "no thanks", "try again"}:
                candidate = ""
                misses = 0
                continue
        elif 0 < len(heard) <= 300:
            candidate = heard
            misses = 0
            continue
        elif len(heard) > 300:
            speak("Please shorten the topic to 300 characters or fewer.")
        misses += 1
    speak("I couldn't confirm the topic. Stopping here.")
    return None


def decode_utterance(decoder, endpoint, frames):
    """Consume 16 kHz mono PCM frames until a pause. Discard cut-off speech."""
    decoder.start_utt()
    try:
        for frame in frames:
            speech = endpoint.process(frame)
            if speech:
                decoder.process_raw(speech, False, False)
                if not endpoint.in_speech:
                    break
        else:
            return ""
    finally:
        decoder.end_utt()
    hypothesis = decoder.hyp()
    return hypothesis.hypstr if hypothesis else ""


def spoken_topic(kind):
    try:
        import sounddevice as sd
        from pocketsphinx import Decoder, Endpointer
    except (ImportError, OSError) as exc:
        raise PanelError(
            "Voice input needs the voice dependencies and PortAudio. See the voice setup in quickstart.md."
        ) from exc

    program = "say" if sys.platform == "darwin" else "espeak-ng"
    if not which(program):
        raise PanelError(f"Install {program} for spoken prompts, or pass --topic.")
    try:
        sd.check_input_settings(channels=1, dtype="int16", samplerate=16000)
    except sd.PortAudioError as exc:
        raise PanelError(
            "No usable default microphone. Check the input device and microphone permission, or pass --topic."
        ) from exc
    decoder = Decoder(samprate=16000, loglevel="ERROR")

    def speak(prompt):
        print(prompt, flush=True)
        try:
            subprocess.run([program, "--", prompt], check=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PanelError(f"{program} could not play the spoken prompt.") from exc

    def listen():
        endpoint = Endpointer(sample_rate=16000, window=0.6, ratio=0.75)
        size = endpoint.frame_bytes // 2
        try:
            with sd.RawInputStream(
                samplerate=16000, channels=1, dtype="int16", blocksize=size
            ) as stream:
                print("Listening…", flush=True)

                def frames():
                    for frame_index in range(int(25 / endpoint.frame_length)):
                        frame, overflow = stream.read(size)
                        if overflow:
                            return
                        yield bytes(frame)
                        if (
                            not endpoint.in_speech
                            and frame_index * endpoint.frame_length >= 8
                        ):
                            return

                return decode_utterance(decoder, endpoint, frames())
        except sd.PortAudioError as exc:
            raise PanelError(
                "Microphone capture failed. Check input device permissions and try again."
            ) from exc

    return confirm_topic(speak, listen, kind)
