"""Shared paths, user-facing errors and atomic report writes."""

import os
import re
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]


class PanelError(RuntimeError):
    pass


def markdown(text):
    return re.sub(r"([\\[\]*_~\x60])", r"\\\1", escape(text, quote=False))


def save_text(path, content, *, preserve=False):
    if preserve and path.exists():
        return
    with NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", delete=False
    ) as file:
        part = Path(file.name)
        try:
            file.write(content)
            file.flush()
            if preserve:
                os.link(part, path)
            else:
                part.replace(path)
        except FileExistsError:
            if not preserve:
                raise
        finally:
            part.unlink(missing_ok=True)
