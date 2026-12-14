"""Anonymous, bounded downloads of pinned release assets."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import BinaryIO

import httpx

from quotemem.agent.proxy import provider_options

from .archive import PACKS, Pack, Refusal

HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def download(pack: Pack, file: BinaryIO, check: Callable[[], None]) -> None:
    """Resume at the retained length or replace it when the server ignores Range."""
    if pack != PACKS.get(pack.name) or not pack.url.startswith(
        "https://github.com/QuoteMem/QuoteMem/releases/download/"
    ):
        raise Refusal("refused")
    done = file.seek(0, os.SEEK_END)
    if done == pack.size:
        return
    if done > pack.size:
        raise Refusal("checksum")
    headers = {"Accept-Encoding": "identity"}
    if done:
        headers["Range"] = f"bytes={done}-"
    initial = httpx.URL(pack.url)
    url = initial
    with httpx.Client(**provider_options({"timeout": 10.0})) as client:
        for _ in range(5):
            check()
            # A new bare request for every hop. Never forward cookies, credentials,
            # page headers, a referrer or a machine-specific user agent.
            response = client.send(
                httpx.Request("GET", url, headers=headers), stream=True, follow_redirects=False
            )
            try:
                if response.has_redirect_location:
                    url = url.join(response.headers["location"])
                    if (
                        url.scheme != initial.scheme
                        or url.host not in HOSTS
                        or url.port is not None
                        or url.userinfo
                        or url.fragment
                    ):
                        raise Refusal("refused")
                    continue
                if response.status_code == 200:
                    done = 0
                    file.seek(0)
                    file.truncate()
                elif response.status_code == 206 and done:
                    if response.headers.get("content-range") != (
                        f"bytes {done}-{pack.size - 1}/{pack.size}"
                    ):
                        raise Refusal("refused")
                else:
                    raise Refusal("network")
                length = response.headers.get("content-length")
                if (
                    length is not None
                    and length != str(pack.size - done)
                    or response.headers.get("content-encoding", "identity")
                    != headers["Accept-Encoding"]
                ):
                    raise Refusal("refused")
                for chunk in response.iter_raw():
                    check()
                    if len(chunk) > pack.size - done:
                        raise Refusal("refused")
                    file.write(chunk)
                    file.flush()
                    done += len(chunk)
                if done != pack.size:
                    raise Refusal("network")
                return
            finally:
                response.close()
    raise Refusal("refused")
