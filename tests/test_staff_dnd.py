import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

import discord

from bulmaai.cogs import staff_dnd as cog_module


def _message():
    message = MagicMock()
    message.author = MagicMock(spec=discord.Member)
    message.author.bot = False
    message.guild = SimpleNamespace(id=1)
    message.reply = AsyncMock()
    return message


class DndNoticeTests(unittest.IsolatedAsyncioTestCase):
    async def run_listener(self, *, staff_ids, dnd_on, enabled=True):
        cog = cog_module.StaffDndCog(SimpleNamespace(settings=SimpleNamespace(moderation_block_staff_ping=enabled)))
        message = _message()
        with patch.object(cog_module, "pinged_staff_ids", return_value=staff_ids), patch.object(
            cog_module.staff_dnd, "any_on", AsyncMock(return_value=dnd_on)
        ) as any_on:
            await cog.on_message(message)
        return message, any_on

    async def test_ping_of_staff_on_dnd_gets_a_short_no_ping_notice(self):
        message, _ = await self.run_listener(staff_ids=[7], dnd_on=True)
        message.reply.assert_awaited_once()
        kwargs = message.reply.await_args.kwargs
        self.assertEqual(kwargs["delete_after"], cog_module.NOTICE_SECONDS)
        self.assertFalse(kwargs["mention_author"])
        self.assertEqual(kwargs["allowed_mentions"].to_dict()["parse"], [])

    async def test_ping_of_staff_without_dnd_gets_nothing(self):
        message, _ = await self.run_listener(staff_ids=[7], dnd_on=False)
        message.reply.assert_not_called()

    async def test_no_staff_pinged_skips_the_db(self):
        message, any_on = await self.run_listener(staff_ids=[], dnd_on=True)
        any_on.assert_not_called()
        message.reply.assert_not_called()

    async def test_setting_off_does_nothing(self):
        message, any_on = await self.run_listener(staff_ids=[7], dnd_on=True, enabled=False)
        any_on.assert_not_called()
        message.reply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
