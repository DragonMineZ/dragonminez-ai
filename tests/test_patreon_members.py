import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from bulmaai.cogs import tickets as tickets_module
from bulmaai.cogs.patreon_members import PatreonMembersCog
from bulmaai.cogs.tickets import TicketsCog
from bulmaai.services import ai_tools, patreon_members
from bulmaai.services.patreon_members import PatreonMember
from bulmaai.ui import patreon_check
from test_tickets import ES_ROLE, OWNER_ID, SETTINGS, make_channel, member
from v2_helpers import buttons, text

PATRON_ROLE = 31
ELIGIBLE_TIER = "t-saiyan"


def _member_resource(member_id, user_id, status, tiers=()):
    return {
        "id": member_id,
        "type": "member",
        "attributes": {"patron_status": status, "last_charge_date": "2026-11-20T10:00:00.000+00:00",
                       "last_charge_status": "Paid", "next_charge_date": None},
        "relationships": {
            "user": {"data": {"id": user_id, "type": "user"}},
            "currently_entitled_tiers": {"data": [{"id": tier, "type": "tier"} for tier in tiers]},
        },
    }


def _user(user_id, discord_id):
    connections = {"discord": {"user_id": discord_id}} if discord_id else {"discord": None}
    return {"id": user_id, "type": "user", "attributes": {"social_connections": connections}}


PAGE = {
    "data": [
        _member_resource("m1", "u1", "active_patron", [ELIGIBLE_TIER]),
        _member_resource("m2", "u2", "active_patron", [ELIGIBLE_TIER]),  # no Discord connected
        _member_resource("m3", "u3", None),  # free follower
    ],
    "included": [
        _user("u1", "100"),
        _user("u2", None),
        _user("u3", "300"),
        {"id": ELIGIBLE_TIER, "type": "tier", "attributes": {"title": "Saiyan"}},
    ],
}


def _synced(status="active_patron", tiers=(ELIGIBLE_TIER,)):
    return PatreonMember(
        member_id="m1", discord_user_id=OWNER_ID, patron_status=status, tier_ids=tiers, tier_titles=("Saiyan",),
        last_charge_date=datetime(2026, 11, 20, tzinfo=timezone.utc), last_charge_status="Paid", next_charge_date=None,
    )


class ParseTests(unittest.TestCase):
    def test_keeps_only_pledged_members_with_discord_connected(self):
        members = patreon_members.parse_members_page(PAGE)
        self.assertEqual([(m.member_id, m.discord_user_id) for m in members], [("m1", 100)])
        self.assertEqual(members[0].tier_titles, ("Saiyan",))
        self.assertEqual(members[0].last_charge_status, "Paid")

    def test_entitled_needs_active_status_and_an_eligible_tier(self):
        self.assertTrue(patreon_members.is_entitled(_synced(), (ELIGIBLE_TIER,)))
        self.assertFalse(patreon_members.is_entitled(_synced(status="declined_patron"), (ELIGIBLE_TIER,)))
        self.assertFalse(patreon_members.is_entitled(_synced(tiers=("other",)), (ELIGIBLE_TIER,)))
        self.assertFalse(patreon_members.is_entitled(None, (ELIGIBLE_TIER,)))


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_follows_next_links_until_the_last_page(self):
        first = MagicMock(json=lambda: {**PAGE, "links": {"next": "https://patreon.example/next?cursor=abc"}})
        second = MagicMock(json=lambda: {"data": [], "included": []})
        with patch.object(patreon_members, "request", AsyncMock(side_effect=[first, second])) as request:
            members = await patreon_members.fetch_all_members(creator_token="tok", campaign_id="c1")
        self.assertEqual(len(members), 1)
        self.assertIn("/campaigns/c1/members", request.await_args_list[0].args[1])
        self.assertIn("social_connections", request.await_args_list[0].kwargs["params"]["fields[user]"])
        self.assertEqual(request.await_args_list[1].args[1], "https://patreon.example/next?cursor=abc")
        self.assertIsNone(request.await_args_list[1].kwargs["params"])


class SyncTests(unittest.IsolatedAsyncioTestCase):
    def cog(self):
        return PatreonMembersCog(SimpleNamespace(settings=SimpleNamespace(PATREON_CREATOR_TOKEN="tok", PATREON_CAMPAIGN_ID="c1")))

    async def test_stores_a_full_sync(self):
        with patch.object(patreon_members, "fetch_all_members", AsyncMock(return_value=[_synced()])), \
                patch.object(patreon_members, "replace_all", AsyncMock()) as replace_all:
            self.assertEqual(await self.cog().sync_once(), 1)
        replace_all.assert_awaited_once_with([_synced()])

    async def test_an_empty_or_failed_sync_never_touches_the_stored_list(self):
        for fetch in (AsyncMock(return_value=[]), AsyncMock(side_effect=RuntimeError("503"))):
            with patch.object(patreon_members, "fetch_all_members", fetch), \
                    patch.object(patreon_members, "replace_all", AsyncMock()) as replace_all:
                self.assertIsNone(await self.cog().sync_once())
            replace_all.assert_not_awaited()


class ShadowTests(unittest.IsolatedAsyncioTestCase):
    SETTINGS = SimpleNamespace(
        patreon_supporter_role_id=None, patreon_contributor_role_id=7, patreon_benefactor_role_id=8,
        patreon_test_user_ids=(9,), panel_guild_id=1, dev_jar_tester_role_ids=(50,),
    )

    @staticmethod
    def patron(user_id, titles=("Contributor",), status="active_patron", charge="Paid"):
        return PatreonMember(f"m{user_id}", user_id, status, ("t",), titles, None, charge, None)

    @staticmethod
    def person(user_id, *role_ids):
        return SimpleNamespace(id=user_id, bot=False, roles=[SimpleNamespace(id=r) for r in role_ids])

    def test_role_diffs(self):
        members = [
            self.patron(1),                                   # contributor, has the role: fine
            self.patron(2, ("Benefactor",)),                  # should be benefactor, has contributor
            self.patron(3, charge="Declined"),                # declined: should have nothing, still has the role
            self.patron(4, ("Supporter",)),                   # supporter role not set: can't be checked
            self.patron(5),                                   # tester: skipped
            self.patron(9),                                   # test user: skipped
        ]
        people = [
            self.person(1, 7), self.person(2, 7), self.person(3, 7), self.person(4),
            self.person(5, 50), self.person(9), self.person(6, 8),  # 6: benefactor role, not in Patreon
        ]
        diffs = patreon_members.role_diffs(members, people, self.SETTINGS, skip_role_ids=(50,))
        self.assertEqual(
            [(d.user_id, d.expected, d.actual) for d in diffs],
            [(2, "benefactor", "contributor"), (3, None, "contributor"), (6, None, "benefactor")],
        )
        self.assertEqual(diffs[0].line(), "<@2>: should be benefactor, has contributor")

    async def test_shadow_check_logs_only_when_the_differences_change(self):
        holder = self.person(6, 8)
        guild = SimpleNamespace(get_member=lambda _id: None, get_role=lambda role_id: SimpleNamespace(members=[holder] if role_id == 8 else []))
        cog = PatreonMembersCog(SimpleNamespace(settings=self.SETTINGS, get_guild=lambda _id: guild))
        with patch("bulmaai.cogs.patreon_members.panel_logs.record", AsyncMock()) as record:
            await cog.shadow_check([])
            await cog.shadow_check([])
        record.assert_awaited_once()
        self.assertIn("1 differences", record.await_args.args[1])


class EntitlementDiffTests(unittest.IsolatedAsyncioTestCase):
    SETTINGS = SimpleNamespace(
        patreon_access_role_ids=(31,), patreon_eligible_tier_ids=("t",), patreon_test_user_ids=(9,),
        dev_jar_tester_role_ids=(50,), panel_guild_id=1,
    )

    @staticmethod
    def patron(user_id, status="active_patron", tiers=("t",)):
        return PatreonMember(f"m{user_id}", user_id, status, tiers, (), None, "Paid", None)

    @staticmethod
    def person(user_id, *role_ids, bot=False):
        return SimpleNamespace(id=user_id, bot=bot, roles=[SimpleNamespace(id=r) for r in role_ids])

    def guild(self, people, chunked=True):
        return SimpleNamespace(members=people, chunked=chunked)

    def diff(self, members, people, **kw):
        return patreon_members.entitlement_diff(
            members, self.guild(people, **kw), self.SETTINGS, skip_role_ids=self.SETTINGS.dev_jar_tester_role_ids
        )

    def test_every_category(self):
        members = [
            self.patron(1),                         # entitled, has role: fine
            self.patron(2),                         # entitled, no role -> missing_role
            self.patron(3),                         # entitled, not in server -> not_in_server
            self.patron(4, "declined_patron"),      # has role, not entitled
            self.patron(5, tiers=("other",)),       # has role, wrong tier -> not entitled
        ]
        people = [
            self.person(1, 31), self.person(2), self.person(4, 31), self.person(5, 31),
            self.person(6, 31),                     # has role, no synced row -> not_connected
            self.person(7, 31, 50),                 # tester: skipped
            self.person(9, 31),                     # test user: skipped
            self.person(8, 31, bot=True),           # bots ignored
        ]
        diff = self.diff(members, people)
        self.assertEqual(
            diff["samples"],
            {"missing_role": ["2"], "not_connected": ["6"], "not_entitled": ["4", "5"], "not_in_server": ["3"]},
        )
        counts = diff["counts"]
        self.assertEqual(
            (counts["missing_role"], counts["extra_role"], counts["not_connected"], counts["not_entitled"],
             counts["not_in_server"], counts["skipped_testers"]),
            (1, 3, 1, 2, 1, 2),
        )
        self.assertEqual(counts["not_entitled_by_status"], {"declined_patron": 1, "active_patron": 1})

    def test_incomplete_cache_is_skipped(self):
        self.assertIsNone(self.diff([self.patron(1)], []))
        self.assertIsNone(self.diff([self.patron(1)], [self.person(1, 31)], chunked=False))

    def test_samples_are_capped(self):
        people = [self.person(i, 31) for i in range(1000, 1300)]
        diff = self.diff([], people)
        self.assertEqual(diff["counts"]["not_connected"], 300)
        self.assertEqual(len(diff["samples"]["not_connected"]), patreon_members.SAMPLE_LIMIT)

    async def test_snapshot_stores_without_touching_anything(self):
        holder = self.person(6, 31)
        guild = self.guild([holder])
        bot = SimpleNamespace(settings=self.SETTINGS, get_guild=lambda _id: guild)
        cog = PatreonMembersCog(bot)
        with patch.object(patreon_members, "store_role_diff", AsyncMock()) as store:
            diff = await cog.entitlement_snapshot([])
        store.assert_awaited_once_with(diff)
        self.assertEqual(diff["counts"]["not_connected"], 1)
        with patch.object(patreon_members, "store_role_diff", AsyncMock()) as store:
            bot.get_guild = lambda _id: self.guild([])
            self.assertIsNone(await cog.entitlement_snapshot([]))
        store.assert_not_awaited()

    async def test_store_prunes_old_snapshots(self):
        conn = SimpleNamespace(execute=AsyncMock(), transaction=MagicMock())
        conn.transaction.return_value.__aenter__ = AsyncMock()
        conn.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
        acquire = MagicMock()
        acquire.__aenter__ = AsyncMock(return_value=conn)
        acquire.__aexit__ = AsyncMock(return_value=False)
        pool = SimpleNamespace(acquire=lambda: acquire)
        with patch.object(patreon_members, "get_pool", AsyncMock(return_value=pool)):
            await patreon_members.store_role_diff({"counts": {"a": 1}, "samples": {"b": ["1"]}})
        insert, delete = conn.execute.await_args_list
        self.assertIn("INSERT INTO patreon_role_diffs", insert.args[0])
        self.assertEqual(json.loads(insert.args[1]), {"a": 1})
        self.assertIn("DELETE FROM patreon_role_diffs", delete.args[0])
        self.assertEqual(delete.args[1], patreon_members.DIFF_RETENTION_DAYS)

    async def test_history_decodes_json(self):
        now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        pool = SimpleNamespace(
            fetchrow=AsyncMock(return_value={"created_at": now, "counts": '{"a": 1}', "samples": {"b": ["1"]}}),
            fetch=AsyncMock(return_value=[{"created_at": now, "counts": '{"a": 1}'}]),
        )
        with patch.object(patreon_members, "get_pool", AsyncMock(return_value=pool)):
            data = await patreon_members.role_diff_history(14)
        self.assertEqual(data["latest"]["counts"], {"a": 1})
        self.assertEqual(data["history"][0]["counts"], {"a": 1})


class CheckCardTests(unittest.IsolatedAsyncioTestCase):  # py-cord views need a running loop
    def test_diagnosis(self):
        tiers = (ELIGIBLE_TIER,)
        self.assertEqual(patreon_check.diagnose(has_role=True, member=None, eligible_tier_ids=tiers), patreon_check.HAS_ROLE)
        self.assertEqual(patreon_check.diagnose(has_role=False, member=None, eligible_tier_ids=tiers), patreon_check.NOT_FOUND)
        self.assertEqual(patreon_check.diagnose(has_role=False, member=_synced(), eligible_tier_ids=tiers),
                         patreon_check.ENTITLED_NO_ROLE)
        self.assertEqual(patreon_check.diagnose(has_role=False, member=_synced("declined_patron"), eligible_tier_ids=tiers),
                         patreon_check.NOT_ENTITLED)

    async def test_ticket_button_only_after_a_check_again(self):
        first = patreon_check.check_card(patreon_check.NOT_ENTITLED, _synced("declined_patron"), "es", rechecked=False)
        self.assertIn("tu último pago fue rechazado", text(first))
        self.assertEqual([(b.label, b.custom_id) for b in buttons(first)], [("Revisar de nuevo", "patreon_recheck:es")])
        again = patreon_check.check_card(patreon_check.NOT_FOUND, None, "en", rechecked=True)
        self.assertEqual([b.custom_id for b in buttons(again)], ["patreon_recheck:en", "patreon_ticket:en:not_found"])
        entitled = patreon_check.check_card(patreon_check.ENTITLED_NO_ROLE, _synced(), "en", rechecked=False)
        self.assertIn("(Saiyan)", text(entitled))

    def test_ticket_custom_id_round_trip(self):
        self.assertEqual(patreon_check.parse_ticket_custom_id("patreon_ticket:pt:has_role"), ("pt", "has_role"))
        self.assertEqual(patreon_check.parse_ticket_custom_id("patreon_ticket:pt:bogus"), ("pt", ""))


class PanelCheckTests(unittest.IsolatedAsyncioTestCase):
    def cog(self, token="tok"):
        settings = SimpleNamespace(
            **vars(SETTINGS), PATREON_CREATOR_TOKEN=token, patreon_access_role_ids=(PATRON_ROLE,),
            patreon_eligible_tier_ids=(ELIGIBLE_TIER,), patreon_perk_tier_titles=(),
        )
        bot = SimpleNamespace(settings=settings, get_cog=lambda name: None, get_channel=lambda _id: None, user=SimpleNamespace(id=9))
        return TicketsCog(bot)

    def pick(self, user, dm_error=None):
        user.send = AsyncMock(
            side_effect=dm_error, return_value=SimpleNamespace(jump_url="https://discord.com/channels/@me/1/2")
        )
        return SimpleNamespace(
            user=user,
            data={"values": ["patreon"]},
            message=SimpleNamespace(flags=discord.MessageFlags(ephemeral=False), edit=AsyncMock()),
            channel=make_channel(),
            response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock(), defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    async def test_patreon_pick_dms_the_check_in_the_members_language(self):
        interaction = self.pick(member(OWNER_ID, ES_ROLE))
        with patch.object(patreon_members, "has_synced", AsyncMock(return_value=True)), \
                patch.object(patreon_members, "get_member_by_discord", AsyncMock(return_value=_synced())):
            await self.cog().on_panel_select(interaction)
        interaction.response.send_modal.assert_not_awaited()
        dm = interaction.user.send.await_args.kwargs["view"]
        self.assertIn("patrocinador activo (Saiyan)", text(dm))
        self.assertEqual([b.custom_id for b in buttons(dm)], ["patreon_recheck:es"])  # no ticket yet
        reply = interaction.followup.send.await_args
        self.assertIn("https://discord.com/channels/@me/1/2", reply.args[0])
        self.assertIs(reply.kwargs["ephemeral"], True)
        self.assertEqual(interaction.message.edit.await_count, 1)  # the public panel is still reset

    async def test_closed_dms_ask_to_open_them_and_try_again(self):
        forbidden = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Cannot send messages")
        interaction = self.pick(member(OWNER_ID, ES_ROLE), dm_error=forbidden)
        with patch.object(patreon_members, "has_synced", AsyncMock(return_value=True)), \
                patch.object(patreon_members, "get_member_by_discord", AsyncMock(return_value=None)):
            await self.cog().on_panel_select(interaction)
        self.assertIn("Mensajes directos", interaction.followup.send.await_args.args[0])
        interaction.response.send_modal.assert_not_awaited()

    async def test_members_with_the_role_are_told_so(self):
        interaction = self.pick(member(OWNER_ID, ES_ROLE, PATRON_ROLE))
        with patch.object(patreon_members, "has_synced", AsyncMock(return_value=True)), \
                patch.object(patreon_members, "get_member_by_discord", AsyncMock(return_value=None)):
            await self.cog().on_panel_select(interaction)
        self.assertIn("Ya tienes el rol de Patreon", text(interaction.user.send.await_args.kwargs["view"]))

    async def test_check_again_refreshes_and_reads_roles_off_the_ticket_server(self):
        cog = self.cog()
        server_member = member(OWNER_ID, PATRON_ROLE)
        guild = SimpleNamespace(get_member=lambda user_id: server_member if user_id == OWNER_ID else None)
        members_cog = SimpleNamespace(refresh=AsyncMock())
        cog.bot.get_cog = lambda name: members_cog if name == "PatreonMembersCog" else None
        cog.bot.get_channel = lambda _id: SimpleNamespace(guild=guild)
        cog.settings.ai_ticket_category_id = 77
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=OWNER_ID), data={"custom_id": "patreon_recheck:en"},
            edit_original_response=AsyncMock(),
        )

        async def run(_interaction, _working, work, failed=None):
            await work()

        with patch.object(patreon_members, "has_synced", AsyncMock(return_value=True)), \
                patch.object(patreon_members, "get_member_by_discord", AsyncMock(return_value=None)), \
                patch.object(tickets_module, "while_busy", run):
            await cog.on_patreon_recheck(interaction)
        members_cog.refresh.assert_awaited_once()
        view = interaction.edit_original_response.await_args.kwargs["view"]
        self.assertIn("You already have the Patreon role", text(view))
        self.assertEqual([b.custom_id for b in buttons(view)], ["patreon_recheck:en", "patreon_ticket:en:has_role"])

    async def test_still_need_help_opens_the_form_with_the_check_noted(self):
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=OWNER_ID), data={"custom_id": "patreon_ticket:pt:not_found"},
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        await self.cog().on_patreon_ticket(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual((modal.category.key, modal.language), ("patreon", "pt"))
        self.assertEqual(modal.note[0], "Patreon check")
        self.assertIn("not_found", modal.note[1])

    async def test_without_patreon_data_the_form_opens_as_before(self):
        cases = (
            ("", AsyncMock(return_value=True)),  # no creator token
            ("tok", AsyncMock(return_value=False)),  # never synced
            ("tok", AsyncMock(side_effect=RuntimeError("db down"))),
        )
        for token, has_synced in cases:
            interaction = self.pick(member(OWNER_ID, ES_ROLE))
            with patch.object(patreon_members, "has_synced", has_synced), \
                    patch.object(patreon_members, "get_member_by_discord", AsyncMock(return_value=None)):
                await self.cog(token).on_panel_select(interaction)
            modal = interaction.response.send_modal.await_args.args[0]
            self.assertEqual((modal.category.key, modal.language), ("patreon", "es"))
            interaction.response.send_message.assert_not_awaited()

    async def test_other_categories_skip_the_check(self):
        interaction = self.pick(member(OWNER_ID, ES_ROLE))
        interaction.data = {"values": ["bug"]}
        with patch.object(tickets_module.patreon_members, "has_synced", AsyncMock()) as has_synced:
            await self.cog().on_panel_select(interaction)
        has_synced.assert_not_awaited()
        interaction.response.send_modal.assert_awaited_once()


class StatusToolTests(unittest.TestCase):
    def test_membership_summary(self):
        settings = SimpleNamespace(patreon_eligible_tier_ids=(ELIGIBLE_TIER,))
        self.assertEqual(ai_tools._membership_summary(None, settings), {"discord_connected_in_patreon": False})
        self.assertEqual(
            ai_tools._membership_summary(_synced(), settings),
            {"discord_connected_in_patreon": True, "patron_status": "active_patron", "tiers": ["Saiyan"],
             "entitled_to_patron_role": True, "last_charge_status": "Paid"},
        )
