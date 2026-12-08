"""Bound the memory used by a single studio provider response."""

from .common import PanelError


def post_bytes(client, url, *, body, limit, headers=None):
    with client.stream(
        "POST",
        url,
        json=body,
        headers={**(headers or {}), "Accept-Encoding": "identity"},
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise PanelError("The provider returned an unexpected compressed response.")
        content = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            if len(content) + len(chunk) > limit:
                raise PanelError(
                    "The provider response exceeded the size limit for one turn."
                )
            content.extend(chunk)
        return content
