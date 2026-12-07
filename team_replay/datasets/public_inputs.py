"""Anonymous checks for supported public media URLs; never send user credentials."""
import re

import httpx

_EPISODE = re.compile(r"https://www\.xiaoyuzhoufm\.com/episode/[a-fA-F0-9]{24}")
_AUDIO = re.compile(r"""https://[a-zA-Z0-9.-]+\.xyzcdn\.net/[^\s"'<>\\]+?\.(?:m4a|mp3)""")


async def verify_public_inputs(urls):
    episodes = sorted(url for url in urls if _EPISODE.fullmatch(url))[:3]
    if not episodes:
        return []
    verified = []
    async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
        for url in episodes:
            try:
                async with client.stream("GET", url) as page:
                    if page.status_code != 200:
                        continue
                    html = bytearray()
                    async for chunk in page.aiter_bytes(16384):
                        html.extend(chunk)
                        if len(html) > 512 * 1024:
                            break
                match = _AUDIO.search(html.decode(errors="replace"))
                if not match:
                    continue
                async with client.stream("GET", match[0], headers={"Range": "bytes=0-1023"}) as audio:
                    if (audio.status_code in {200, 206}
                            and audio.headers.get("content-type", "").startswith("audio/")
                            and await anext(audio.aiter_raw(1024), b"")):
                        verified.append({"url": url, "verified_anonymous": True,
                                         "episode_http_status": 200, "audio_http_status": audio.status_code})
            except httpx.HTTPError:
                continue
    return verified
