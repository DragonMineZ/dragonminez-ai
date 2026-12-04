import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from bulmaai.cogs.patreon_announcements import PatreonAnnouncementsCog, classify_tier_change
from bulmaai.cogs.patreon_whitelist_flow import PatreonWhitelistFlowCog
from bulmaai.services.patreon_access import PatreonMemberDetails
from bulmaai.services.patreon_members import PatreonMember
from bulmaai.ui.patreon_views import (
    PATREON_WELCOME_VERIFY_CUSTOM_ID,
    welcome_buttons,
)
from bulmaai.ui.patreon_welcome import role_lost_card, welcome_card
from v2_helpers import buttons, text

SUPPORTER, CONTRIBUTOR, BENEFACTOR = 5, 7, 8
CHAT, DOWNLOADS = 1287883800805642351, 123


def _settings(**extra) -> SimpleNamespace:
    values = dict(
        patreon_supporter_role_id=SUPPORTER,
        patreon_contributor_role_id=CONTRIBUTOR,
        patreon_benefactor_role_id=BENEFACTOR,
        patreon_welcome_channel_id=None,
        patreon_onboarding_fallback_channel_id=CHAT,
        dev_jar_download_channel_id=DOWNLOADS,
        patreon_test_user_ids=(),
        panel_guild_id=999,
        PATREON_CREATOR_TOKEN="token",
        PATREON_CAMPAIGN_ID="1",
    )
    values.update(extra)
    return SimpleNamespace(**values)


def _fake_member() -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        mention="<@42>",
        display_name="Bruno",
        display_avatar=SimpleNamespace(url="https://cdn.example/avatar.png"),
        guild=SimpleNamespace(id=999, name="DragonMineZ"),
        roles=[],
    )


def _role(role_id: int = CONTRIBUTOR, name: str = "Contributor") -> SimpleNamespace:
    return SimpleNamespace(id=role_id, mention=f"<@&{role_id}>", name=name)


def _card(tier: str, kind: str = "new", language: str = "en", **kwargs):
    return welcome_card(
        member=_fake_member(),
        role=_role(),
        tier=tier,
        kind=kind,
        language=language,
        chat_channel_id=CHAT,
        downloads_channel_id=DOWNLOADS,
        **kwargs,
    )


def _cog(settings=None) -> PatreonAnnouncementsCog:
    cog = PatreonAnnouncementsCog.__new__(PatreonAnnouncementsCog)
    cog.bot = SimpleNamespace(settings=settings or _settings(), get_guild=lambda _id: None)
    return cog


class PatreonWelcomeButtonsTests(unittest.IsolatedAsyncioTestCase):
    async def test_view_has_verify_button_and_downloads_link(self) -> None:
        buttons = welcome_buttons(downloads_channel_url="https://discord.com/channels/999/123")

        custom_ids = [getattr(button, "custom_id", None) for button in buttons]
        urls = [getattr(button, "url", None) for button in buttons]
        self.assertIn(PATREON_WELCOME_VERIFY_CUSTOM_ID, custom_ids)
        self.assertIn("https://discord.com/channels/999/123", urls)

    async def test_view_without_downloads_url_only_has_verify_button(self) -> None:
        self.assertEqual(len(welcome_buttons(downloads_channel_url=None)), 1)


class TierChangeTests(unittest.TestCase):
    def test_kinds(self) -> None:
        settings = _settings()
        supporter, contributor, benefactor, other = _role(SUPPORTER), _role(CONTRIBUTOR), _role(BENEFACTOR), _role(99)
        self.assertEqual(classify_tier_change([other], [other, contributor], settings), ("new", None, "contributor"))
        self.assertEqual(
            classify_tier_change([supporter], [contributor], settings), ("upgrade", "supporter", "contributor")
        )
        self.assertEqual(
            classify_tier_change([benefactor], [supporter], settings), ("downgrade", "benefactor", "supporter")
        )
        self.assertEqual(classify_tier_change([benefactor], [], settings), ("removed", "benefactor", None))
        self.assertIsNone(classify_tier_change([contributor], [contributor, other], settings))

    def test_unset_supporter_role_is_no_tier(self) -> None:
        self.assertIsNone(classify_tier_change([], [_role(SUPPORTER)], _settings(patreon_supporter_role_id=None)))


class PatreonWelcomeCardTests(unittest.IsolatedAsyncioTestCase):  # py-cord views need a running loop
    async def test_supporter_card_has_no_beta_steps_or_buttons(self) -> None:
        view = _card("supporter")
        card_text = text(view)
        self.assertIn("starts at **Contributor**", card_text)
        self.assertIn(f"<#{CHAT}>", card_text)
        self.assertNotIn("/patreon beta-access", card_text)
        self.assertEqual(buttons(view), [])

    async def test_contributor_card_walks_through_beta(self) -> None:
        view = _card("contributor")
        card_text = text(view)
        for expected in ("/patreon beta-access", f"<#{DOWNLOADS}>", "/patreon gift", "staff upload the builds"):
            self.assertIn(expected, card_text)
        self.assertNotIn("Claim a perk", card_text)
        self.assertEqual(
            [b.label for b in buttons(view)], ["Verify & Get Beta Access", "Open Downloads Channel"]
        )

    async def test_benefactor_card_has_the_perks_guide(self) -> None:
        card_text = text(_card("benefactor"))
        self.assertIn("🎨 Claim a perk", card_text)
        self.assertIn("NPC skin", card_text)

    async def test_downgrade_to_supporter_says_beta_ends(self) -> None:
        self.assertIn("beta whitelist", text(_card("supporter", kind="downgrade")))
        self.assertIn("You're now Supporter", text(_card("supporter", kind="downgrade")))

    async def test_spanish_and_portuguese(self) -> None:
        es = _card("contributor", language="es")
        self.assertIn("Te damos la bienvenida", text(es))
        self.assertEqual(buttons(es)[0].label, "Verificar y obtener acceso beta")
        self.assertIn("Boas-vindas", text(_card("contributor", language="pt")))

    async def test_role_lost_card(self) -> None:
        view = role_lost_card(role=_role(), tier="contributor", language="en")
        self.assertIn("Connected apps", text(view))
        self.assertIn("beta access isn't affected", text(view))
        self.assertEqual(buttons(view)[0].url, "https://www.patreon.com/settings/apps")


class PatreonWelcomeSendTests(unittest.IsolatedAsyncioTestCase):
    async def test_closed_dms_post_the_guide_in_the_welcome_channel_pinging_only_the_member(self) -> None:
        cog = _cog(_settings(patreon_welcome_channel_id=55))
        chat = SimpleNamespace(send=AsyncMock())
        welcome = SimpleNamespace(send=AsyncMock())
        cog._resolve_channel = AsyncMock(side_effect=lambda channel_id: {CHAT: chat, 55: welcome}.get(channel_id))
        member = _fake_member()
        member.send = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403), "closed"))

        await cog._send_patreon_welcome(member, _role(), tier="contributor", kind="new")

        chat.send.assert_not_awaited()
        self.assertEqual(welcome.send.await_count, 2)
        fallback = welcome.send.await_args.kwargs
        self.assertIn("<@42>", text(fallback["view"]))
        self.assertIn("couldn't DM you", text(fallback["view"]))
        self.assertIn(f"<#{CHAT}>", text(fallback["view"]))
        mentions = fallback["allowed_mentions"]
        self.assertEqual([u.id for u in mentions.users], [42])
        self.assertFalse(mentions.everyone)
        self.assertFalse(mentions.roles)

    async def test_delivered_dm_has_no_ping_and_upgrade_posts_the_public_card(self) -> None:
        cog = _cog(_settings(patreon_welcome_channel_id=55))
        welcome = SimpleNamespace(send=AsyncMock())
        cog._resolve_channel = AsyncMock(side_effect=lambda channel_id: welcome if channel_id == 55 else None)
        member = _fake_member()
        member.send = AsyncMock()

        await cog._send_patreon_welcome(member, _role(), tier="benefactor", kind="upgrade")

        welcome.send.assert_awaited_once()
        self.assertNotIn("<@42>", text(member.send.await_args.kwargs["view"]))

    async def test_downgrade_posts_no_public_card(self) -> None:
        cog = _cog(_settings(patreon_welcome_channel_id=55))
        welcome = SimpleNamespace(send=AsyncMock())
        cog._resolve_channel = AsyncMock(return_value=welcome)
        member = _fake_member()
        member.send = AsyncMock()

        await cog._send_patreon_welcome(member, _role(SUPPORTER, "Supporter"), tier="supporter", kind="downgrade")

        welcome.send.assert_not_called()
        member.send.assert_awaited_once()


def _synced(status: str = "active_patron", charge: str = "Paid") -> PatreonMember:
    return PatreonMember("m1", 42, status, ("t1",), ("Contributor",), None, charge, None)


def _details(status: str, charge: str, tiers=("t1",)) -> PatreonMemberDetails:
    return PatreonMemberDetails(
        patron_status=status, tier_ids=tiers, tier_names={}, currently_entitled_amount_cents=None,
        lifetime_support_cents=None, pledge_relationship_start=None, last_charge_date=None,
        last_charge_status=charge, next_charge_date=None, pledge_cadence=None,
    )


class RoleLostTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, details: PatreonMemberDetails):
        cog = _cog()
        member = _fake_member()
        member.send = AsyncMock()
        client = SimpleNamespace(fetch_member_details=AsyncMock(return_value=details))
        with (
            patch("bulmaai.services.patreon_members.get_member_by_discord", AsyncMock(return_value=_synced())),
            patch("bulmaai.cogs.patreon_announcements.PatreonCreatorClient", return_value=client),
            patch("bulmaai.cogs.patreon_announcements.panel_logs.record", AsyncMock()) as record,
        ):
            await cog._check_lost_role(member, _role(), "contributor")
        return member, record

    async def test_paying_patron_gets_the_fix_and_a_panel_note(self) -> None:
        member, record = await self._run(_details("active_patron", "Paid"))
        member.send.assert_awaited_once()
        self.assertIn("Connected apps", text(member.send.await_args.kwargs["view"]))
        record.assert_awaited_once()

    async def test_declined_or_former_patron_gets_nothing(self) -> None:
        for details in (_details("active_patron", "Declined"), _details("former_patron", "Paid")):
            member, record = await self._run(details)
            member.send.assert_not_called()
            record.assert_not_called()


class PatreonWelcomeVerifyButtonTests(unittest.IsolatedAsyncioTestCase):
    async def test_verify_button_opens_username_modal(self) -> None:
        sent_modals: list[object] = []

        async def send_modal(modal) -> None:
            sent_modals.append(modal)

        cog = PatreonWhitelistFlowCog.__new__(PatreonWhitelistFlowCog)
        interaction = SimpleNamespace(
            type=discord.InteractionType.component,
            data={"custom_id": PATREON_WELCOME_VERIFY_CUSTOM_ID},
            response=SimpleNamespace(send_modal=send_modal),
        )

        await cog.on_interaction(interaction)

        self.assertEqual(len(sent_modals), 1)

    async def test_link_command_and_bulmas_offer_send_the_same_answer(self) -> None:
        cog = PatreonWhitelistFlowCog.__new__(PatreonWhitelistFlowCog)
        ctx = SimpleNamespace(
            defer=AsyncMock(), author=SimpleNamespace(id=1), followup=SimpleNamespace(send=AsyncMock())
        )
        await cog._handle_link_patreon_command(ctx)
        ctx.defer.assert_awaited_once_with(ephemeral=True)
        ctx.followup.send.assert_awaited_once_with("Use `/patreon link` inside the DragonMineZ server.", ephemeral=True)

        cog.bot = SimpleNamespace(settings=SimpleNamespace())
        member = MagicMock(spec=discord.Member)
        followup = SimpleNamespace(send=AsyncMock())
        with (
            patch("bulmaai.cogs.patreon_whitelist_flow.has_patreon_access_role", return_value=True),
            patch.object(PatreonWhitelistFlowCog, "_send_patreon_oauth_prompt", AsyncMock()) as prompt,
        ):
            await cog.send_link_prompt(member, followup)
        prompt.assert_awaited_once_with(member, followup, ephemeral=True, language="en")
        followup.send.assert_not_called()

    async def test_other_component_interactions_are_ignored(self) -> None:
        cog = PatreonWhitelistFlowCog.__new__(PatreonWhitelistFlowCog)
        interaction = SimpleNamespace(
            type=discord.InteractionType.component,
            data={"custom_id": "something_else"},
            response=SimpleNamespace(),
        )

        await cog.on_interaction(interaction)


if __name__ == "__main__":
    unittest.main()
