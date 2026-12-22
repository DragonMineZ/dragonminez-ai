"""Hair codes from our HairSalon website (dragonminez.com): read a pasted code, a .txt or a published hair's link.

The website and the 3.0 mod share one format: a prefix, then a raw-deflated NBT compound in URL-safe base64 (22) or
base62 (1). check() is the mod's own HairCodeFormat.codeProblem, so a code cut off while pasting never gets through."""

import base64
import re
import zlib
from urllib.parse import unquote

from bulmaai.services.http import request

HAIR_API = "https://dragonminez.com/api/hairs/{id}"
HAIR_PAGE = "https://dragonminez.com/viewer?id={id}"
MAX_CODE = 40_000  # the longest on HairSalon is about 25,000; a Java string constant holds 65,535
MAX_INFLATED = 1 << 21
NBT_COMPOUND = 10
BASE62 = {c: i for i, c in enumerate("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")}

_CODE = re.compile(r"(DMZF?(22|1)):([A-Za-z0-9_-]+)")
_LINK = re.compile(r"dragonminez\.com/\S*[?&]id=(\d{1,9})\b", re.IGNORECASE)


class HairCodeError(ValueError):
    """key: the message for it in ui/patreon_perks.TEXT."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def check(code: str) -> str:
    """The code itself when the 3.0 mod can read it, else HairCodeError."""
    match = _CODE.fullmatch(code)
    if match is None or len(code) > MAX_CODE:
        raise HairCodeError("hair_unreadable")
    version, body = match.group(2), match.group(3)
    inflater = zlib.decompressobj(-zlib.MAX_WBITS)
    try:
        if version == "22":
            packed = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        else:
            number = 0
            for char in body:
                number = number * 62 + BASE62[char]
            packed = number.to_bytes((number.bit_length() + 7) // 8, "big")
        raw = inflater.decompress(packed, MAX_INFLATED)
    except (ValueError, KeyError, zlib.error):
        raise HairCodeError("hair_unreadable") from None
    if not inflater.eof or raw[:1] != bytes([NBT_COMPOUND]):
        raise HairCodeError("hair_unreadable")
    return code


async def resolve(text: str) -> tuple[str, str | None]:
    """(code, HairSalon page or None) from what someone pasted: a published hair's link, or a code."""
    text = unquote(text)
    if link := _LINK.search(text):
        hair_id = int(link.group(1))
        try:
            reply = await request("GET", HAIR_API.format(id=hair_id), timeout=10)
            reply.raise_for_status()
            code = str(reply.json()["code"])
        except Exception:
            raise HairCodeError("hair_not_found") from None
        return check("".join(code.split())), HAIR_PAGE.format(id=hair_id)
    match = _CODE.search("".join(text.split()))
    if match is None:
        raise HairCodeError("hair_unreadable")
    return check(match.group(0)), None
