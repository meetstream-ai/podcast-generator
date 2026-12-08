import fcntl
import json
from contextlib import contextmanager
from pathlib import Path

from .common import PanelError, save_text

LOCK = ".panel.lock"
ACTIVE = ".active-panel.json"
STOP = ".stop-requested"


class StopRequest:
    def __init__(self, signal, path):
        self.signal = signal
        self.path = path

    def is_set(self):
        return self.signal.is_set() or self.path.exists()

    def wait(self, timeout):
        return self.is_set() or self.signal.wait(timeout) or self.is_set()


def own_lock(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def live_manifest(output):
    path = output / "run.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("bots"), dict):
            raise TypeError
        if not isinstance(manifest.get("cleanup_confirmed", False), bool) or not all(
            isinstance(bot_id, str) and bot_id.strip()
            for bot_id in manifest["bots"].values()
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise PanelError(
            f"Invalid meeting manifest in {path}. Restore its bot IDs before retrying cleanup."
        ) from None
    return manifest


@contextmanager
def active_run(state, output, signal, *, recover=True):
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / LOCK).open("a") as lock:
        if not own_lock(lock):
            raise PanelError(
                "A panel is already running in this checkout. Use npm stop first."
            )
        previous = current_output(state)
        if previous and (previous / "run.json").is_file():
            manifest = live_manifest(previous)
            if manifest.get("bots") and not manifest.get("cleanup_confirmed"):
                raise PanelError(
                    f"An interrupted meeting in {previous} still needs cleanup. Run npm stop before starting a new session."
                )
        output.mkdir(mode=0o700, parents=True)
        active = state / ACTIVE
        save_text(active, json.dumps(str(output.resolve())))
        try:
            yield StopRequest(signal, output / STOP)
        except BaseException:
            if not recover:
                active.unlink(missing_ok=True)
            raise
        else:
            active.unlink(missing_ok=True)


def current_output(state):
    try:
        value = json.loads((state / ACTIVE).read_text(encoding="utf-8"))
        if (
            not isinstance(value, str)
            or not Path(value).is_absolute()
            or "\x00" in value
        ):
            raise ValueError
        return Path(value)
    except ValueError:
        raise PanelError(
            f"Invalid active run path in {state / ACTIVE}. Restore the absolute episode directory before retrying."
        ) from None
    except FileNotFoundError:
        return None


def request_stop(state):
    if not state.is_dir():
        print("No active panel in this checkout.")
        return None
    with (state / LOCK).open("a") as lock:
        idle = own_lock(lock)
        output = current_output(state)
        if output is None:
            print("No active panel in this checkout.")
        elif idle:
            return output
        else:
            (output / STOP).touch()
            print("Stop requested. The running command will finish cleanup.")
    return None


def forget_run(state, output):
    if not state.is_dir():
        return
    with (state / LOCK).open("a") as lock:
        if own_lock(lock) and current_output(state) == output.resolve():
            (state / ACTIVE).unlink(missing_ok=True)
