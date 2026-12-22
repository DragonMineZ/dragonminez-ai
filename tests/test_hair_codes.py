import base64
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bulmaai.services import hair_codes
from bulmaai.services.hair_codes import HairCodeError


def _packed(raw: bytes) -> bytes:
    deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    return deflate.compress(raw) + deflate.flush()


NBT = b"\x0a\x00\x00" + bytes(range(60)) + b"\x00"
HAIR_CODE = "DMZF22:" + base64.urlsafe_b64encode(_packed(NBT)).decode().rstrip("=")


def _base62(data: bytes) -> str:
    number, digits = int.from_bytes(data, "big"), ""
    while number:
        number, digit = divmod(number, 62)
        digits = list(hair_codes.BASE62)[digit] + digits
    return digits


class CheckTests(unittest.TestCase):
    def test_both_formats_pass(self):
        for code in (HAIR_CODE, HAIR_CODE.replace("DMZF", "DMZ"), "DMZF1:" + _base62(_packed(NBT))):
            self.assertEqual(hair_codes.check(code), code)

    def test_cut_off_foreign_or_huge_codes_dont(self):
        bomb = "DMZF22:" + base64.urlsafe_b64encode(_packed(b"\x0a" * (hair_codes.MAX_INFLATED + 1))).decode().rstrip("=")
        not_nbt = "DMZF22:" + base64.urlsafe_b64encode(_packed(b"hello")).decode().rstrip("=")
        for code in ("", "hi", HAIR_CODE[:-4], HAIR_CODE + " x", "DMZF1:a_b", "DMZF5:abc", bomb, not_nbt, "DMZF22:" + "A" * 50_000):
            with self.subTest(code[:20]), self.assertRaises(HairCodeError):
                hair_codes.check(code)


class ResolveTests(unittest.IsolatedAsyncioTestCase):
    async def resolve(self, text, reply=None):
        request = AsyncMock(side_effect=reply) if isinstance(reply, Exception) else AsyncMock(return_value=reply)
        with patch.object(hair_codes, "request", request):
            return await hair_codes.resolve(text), request

    async def test_a_pasted_code_survives_line_breaks_and_editor_links(self):
        wrapped = HAIR_CODE[:20] + "\n  " + HAIR_CODE[20:]
        for text in (wrapped, "https://dragonminez.com/viewer?code=" + HAIR_CODE.replace(":", "%3A") + "&name=x"):
            result, request = await self.resolve(text)
            self.assertEqual(result, (HAIR_CODE, None))
            request.assert_not_awaited()

    async def test_a_hairsalon_link_is_fetched_from_our_site_only(self):
        reply = SimpleNamespace(raise_for_status=MagicMock(), json=lambda: {"code": HAIR_CODE})
        result, request = await self.resolve("look: https://www.dragonminez.com/viewer?id=541&name=Saiyan%20hair", reply)
        self.assertEqual(result, (HAIR_CODE, "https://dragonminez.com/viewer?id=541"))
        self.assertEqual(request.await_args.args, ("GET", "https://dragonminez.com/api/hairs/541"))

    async def test_problems_have_a_message_for_the_member(self):
        for text, reply, key in (("https://dragonminez.com/viewer?id=9", RuntimeError("404"), "hair_not_found"),
                                 ("https://evil.example/viewer?id=9", None, "hair_unreadable"), ("spiky hair", None, "hair_unreadable")):
            with self.subTest(text), self.assertRaises(HairCodeError) as caught:
                await self.resolve(text, reply)
            self.assertEqual(caught.exception.key, key)
