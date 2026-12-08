import re
from urllib.parse import urlsplit

PLATFORMS = ("meet", "zoom", "teams")


def participant_name(platform, name):
    if platform == "teams":
        return name.replace(" (AI)", " AI")
    return name


def meeting_link(platform, link):
    parsed = urlsplit(link)
    host = parsed.hostname or ""
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (443, None)
        or parsed.fragment
        or chr(92) in link
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in link)
    ):
        raise ValueError("Use a full HTTPS meeting invite link.")

    path = parsed.path.rstrip("/")
    if platform == "meet":
        valid = host == "meet.google.com" and re.fullmatch(
            r"/[a-z]{3}-[a-z]{4}-[a-z]{3}", path
        )
    elif platform == "zoom":
        valid = (host == "zoom.us" or host.endswith(".zoom.us")) and re.fullmatch(
            r"/j/[0-9]+", path
        )
    else:
        valid = (
            host in {"teams.microsoft.com", "teams.live.com"}
            or host.endswith(".teams.microsoft.us")
        ) and re.fullmatch(r"/(?:l/meetup-join|meet)/[^/]+(?:/[^/]+)?", path)

    if not valid:
        raise ValueError(f"Use a supported {platform} meeting invite link.")
    return link


def platform_for(link):
    for platform in PLATFORMS:
        try:
            meeting_link(platform, link)
        except ValueError:
            continue
        return platform
    raise ValueError(
        "Use a supported Google Meet, Zoom, or Microsoft Teams HTTPS invite."
    )
