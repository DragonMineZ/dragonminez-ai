import os
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch


os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from bulmaai.services import ai_tools
from bulmaai.services.patreon_access import PatreonMemberDetails
from bulmaai.services.patreon_grants import PatreonGrant, PatreonGrantKind, PatreonLink


def _settings():
    return types.SimpleNamespace(
        dev_jar_patreon_role_ids=(10,),
        dev_jar_tester_role_ids=(20,),
        patreon_access_role_ids=(10,),
        GH_APP_ID="1",
        GH_INSTALLATION_ID="2",
        GH_APP_PRIVATE_KEY_PEM="pem",
        GITHUB_OWNER="DragonMineZ",
        GITHUB_BASE_BRANCH="main",
        bug_report_repo="dragonminez",
        curseforge_project_id=1,
    )


_DEV_JAR = ("dragonminez-2.2.0__abcdef123456.jar", datetime(2026, 9, 28, tzinfo=timezone.utc))


def _curseforge():
    return types.SimpleNamespace(last_processed_at=datetime(2026, 9, 15, tzinfo=timezone.utc))


def _closed(closed_at):
    return {"number": 7, "title": "Crash", "state": "closed", "state_reason": "completed",
            "closed_at": closed_at, "html_url": "https://github.com/x/7"}


class PatreonStatusToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_minimized_status_without_personal_patreon_fields(self) -> None:
        member = types.SimpleNamespace(
            roles=[types.SimpleNamespace(id=10)],
            guild_permissions=types.SimpleNamespace(administrator=False),
        )
        guild = types.SimpleNamespace(get_member=lambda user_id: member if user_id == 123 else None)
        bot = types.SimpleNamespace(settings=_settings(), guilds=[guild])
        link = PatreonLink(
            discord_user_id=123,
            discord_username="goku",
            patreon_user_id="p-secret",
            patreon_member_id="m-secret",
            patreon_full_name="Son Goku",
            patron_status="active_patron",
            tier_ids=("23999392",),
            last_charge_date="2026-09-01",
            entitlement_active=True,
        )
        grant = PatreonGrant(
            owner_discord_user_id=123,
            beneficiary_discord_user_id=456,
            beneficiary_discord_username="vegeta",
            minecraft_username="Vegeta",
            kind=PatreonGrantKind.GIFT,
            active=True,
        )
        with (
            patch.object(ai_tools, "get_patreon_link", AsyncMock(return_value=link)),
            patch.object(ai_tools, "list_active_grants_for_owner", AsyncMock(return_value=[grant])),
            patch.object(ai_tools, "list_active_gifts_for_beneficiary", AsyncMock(return_value=[])),
            patch.object(ai_tools, "get_published_dev_jar_file_name", AsyncMock(return_value="dmz.jar")),
            patch.object(ai_tools, "has_completed_dev_jar_download", AsyncMock(return_value=False)),
        ):
            status = await ai_tools.get_patreon_status("123", _bot_context=bot)

        self.assertTrue(status["has_patreon_discord_role"])
        self.assertTrue(status["can_download_dev_jar"])
        self.assertTrue(status["entitlement_active"])
        self.assertEqual(status["whitelist_entries"], [{"minecraft_username": "Vegeta", "kind": "gift"}])
        self.assertEqual(status["gifts_given"], 1)
        self.assertFalse(status["downloaded_current_dev_jar"])
        self.assertEqual(status["current_dev_jar"], "dmz.jar")
        rendered = repr(status)
        for secret in ("Son Goku", "p-secret", "m-secret", "23999392", "2026-09-01"):
            self.assertNotIn(secret, rendered)


class RecentPaymentTests(unittest.IsolatedAsyncioTestCase):
    async def test_last_charge_is_relative_days_without_amounts_or_dates(self) -> None:
        now = datetime.now(timezone.utc)
        details = PatreonMemberDetails(
            patron_status="active_patron", tier_ids=("23999392",), tier_names={"23999392": "Saiyan"},
            currently_entitled_amount_cents=500, lifetime_support_cents=4200, pledge_relationship_start=None,
            last_charge_date=now - timedelta(days=3, hours=1), last_charge_status="Paid",
            next_charge_date=now + timedelta(days=27, hours=1), pledge_cadence="month",
        )
        settings = types.SimpleNamespace(PATREON_CREATOR_TOKEN="t", PATREON_CAMPAIGN_ID="c")
        link = types.SimpleNamespace(patreon_member_id="m-secret")
        with patch.object(ai_tools.PatreonCreatorClient, "fetch_member_details", AsyncMock(return_value=details)) as fetch:
            payment = await ai_tools._recent_payment(settings, link)
        fetch.assert_awaited_once_with("m-secret", timeout=4)
        self.assertEqual(
            payment,
            {"last_charge_days_ago": 3, "last_charge_status": "Paid", "tiers": ["Saiyan"], "next_charge_in_days": 27},
        )

    async def test_no_token_or_failed_lookup(self) -> None:
        link = types.SimpleNamespace(patreon_member_id="m")
        self.assertIsNone(await ai_tools._recent_payment(types.SimpleNamespace(), link))
        settings = types.SimpleNamespace(PATREON_CREATOR_TOKEN="t")
        with patch.object(ai_tools.PatreonCreatorClient, "fetch_member_details", AsyncMock(side_effect=RuntimeError)):
            self.assertEqual(await ai_tools._recent_payment(settings, link), {"lookup_failed": True})


class KnownIssuesToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_drops_pull_requests_and_keeps_compact_fields(self) -> None:
        items = [
            {"number": 1, "title": "Crash on Namek", "state": "open", "labels": [{"name": "bug"}],
             "updated_at": "2026-09-20T10:00:00Z", "html_url": "https://github.com/x/1", "body": "long"},
            {"number": 2, "title": "Fix crash", "state": "closed", "pull_request": {}, "html_url": "https://github.com/x/2"},
        ]
        with (
            patch.object(ai_tools.GitHubService, "search_issues", AsyncMock(return_value=items)) as search,
            patch.object(ai_tools, "get_curseforge_project_state", AsyncMock(return_value=_curseforge())),
            patch.object(ai_tools, "get_published_dev_jar_state", AsyncMock(return_value=_DEV_JAR)),
        ):
            result = await ai_tools.search_known_issues("Namek crash", _bot_context=types.SimpleNamespace(settings=_settings()))

        search.assert_awaited_once_with("Namek crash", per_page=8)
        self.assertEqual(
            result,
            {"issues": [{"number": 1, "title": "Crash on Namek", "state": "open", "labels": ["bug"],
                         "updated_at": "2026-09-20", "url": "https://github.com/x/1"}]},
        )

    async def _search(self, items, *, roles=(), curseforge=None, dev_jar=None, release_error=None):
        member = types.SimpleNamespace(roles=[types.SimpleNamespace(id=role) for role in roles])
        guild = types.SimpleNamespace(get_member=lambda user_id: member if user_id == 123 else None)
        bot = types.SimpleNamespace(settings=_settings(), guilds=[guild])
        curseforge_mock = (
            AsyncMock(side_effect=release_error) if release_error else AsyncMock(return_value=curseforge or _curseforge())
        )
        with (
            patch.object(ai_tools.GitHubService, "search_issues", AsyncMock(return_value=items)),
            patch.object(ai_tools, "get_curseforge_project_state", curseforge_mock),
            patch.object(ai_tools, "get_published_dev_jar_state", AsyncMock(return_value=dev_jar or _DEV_JAR)),
        ):
            return await ai_tools.search_known_issues("x", discord_user_id="123", _bot_context=bot)

    async def test_patron_sees_dev_jar_fix(self) -> None:
        for roles in ((10,), (20,)):
            result = await self._search([_closed("2026-09-25T00:00:00Z")], roles=roles)
            self.assertEqual(result["issues"][0]["fix"], "in_dev_jar")
            self.assertEqual(result["issues"][0]["dev_jar_version"], "2.2.0")

    async def test_non_patron_gets_pending_release_without_dev_jar_details(self) -> None:
        result = await self._search([_closed("2026-09-25T00:00:00Z")], roles=(99,))
        self.assertEqual(result["issues"][0]["fix"], "pending_release")
        rendered = repr(result)
        for leak in ("2.2.0", "dev_jar", "abcdef1", ".jar"):
            self.assertNotIn(leak, rendered)

    async def test_unknown_member_is_not_patron(self) -> None:
        result = await self._search([_closed("2026-09-25T00:00:00Z")], roles=(10,))
        bot = types.SimpleNamespace(settings=_settings(), guilds=[])
        with (
            patch.object(ai_tools.GitHubService, "search_issues", AsyncMock(return_value=[_closed("2026-09-25T00:00:00Z")])),
            patch.object(ai_tools, "get_curseforge_project_state", AsyncMock(return_value=_curseforge())),
            patch.object(ai_tools, "get_published_dev_jar_state", AsyncMock(return_value=_DEV_JAR)),
        ):
            unknown = await ai_tools.search_known_issues("x", discord_user_id="123", _bot_context=bot)
        self.assertEqual(result["issues"][0]["fix"], "in_dev_jar")
        self.assertEqual(unknown["issues"][0]["fix"], "pending_release")

    async def test_fix_after_dev_jar_is_pending_even_for_patrons(self) -> None:
        result = await self._search([_closed("2026-09-29T00:00:00Z")], roles=(10,))
        self.assertEqual(result["issues"][0]["fix"], "pending_release")

    async def test_fix_in_public_release(self) -> None:
        for roles in ((10,), ()):
            result = await self._search([_closed("2026-09-10T00:00:00Z")], roles=roles)
            self.assertEqual(result["issues"][0]["fix"], "in_public_release")
            self.assertNotIn("dev_jar_version", result["issues"][0])

    async def test_not_planned_and_open_issues(self) -> None:
        not_planned = {**_closed("2026-09-10T00:00:00Z"), "state_reason": "not_planned"}
        open_issue = {"number": 3, "title": "Open", "state": "open", "state_reason": None}
        result = await self._search([not_planned, open_issue], roles=(10,))
        self.assertEqual(result["issues"][0]["fix"], "not_fixed")
        self.assertNotIn("fix", result["issues"][1])

    async def test_release_lookup_failure_omits_fix(self) -> None:
        result = await self._search([_closed("2026-09-10T00:00:00Z")], roles=(10,), release_error=RuntimeError("db"))
        self.assertEqual(len(result["issues"]), 1)
        self.assertNotIn("fix", result["issues"][0])

    def test_schema_takes_requester_id_and_is_identity_tool(self) -> None:
        schema = ai_tools.TOOL_SCHEMAS["search_known_issues"]
        self.assertIn("discord_user_id", schema["parameters"]["properties"])
        self.assertIn("search_known_issues", ai_tools.IDENTITY_TOOLS)


class LatestReleasesToolTests(unittest.IsolatedAsyncioTestCase):
    async def _releases(self, roles):
        member = types.SimpleNamespace(roles=[types.SimpleNamespace(id=role) for role in roles])
        guild = types.SimpleNamespace(get_member=lambda user_id: member if user_id == 123 else None)
        settings = types.SimpleNamespace(
            **vars(_settings()), patch_notes_repo="r", patch_notes_branch="main", patch_notes_file_path="notes.md"
        )
        curseforge = types.SimpleNamespace(
            last_processed_file_name="dmz-2.1.jar", last_processed_file_url="https://cf/x", last_processed_at=None
        )
        with (
            patch.object(ai_tools, "get_curseforge_project_state", AsyncMock(return_value=curseforge)),
            patch.object(ai_tools, "get_published_dev_jar_file_name", AsyncMock(return_value=_DEV_JAR[0])),
            patch.object(ai_tools, "get_patch_notes_state", AsyncMock(return_value=None)),
        ):
            return await ai_tools.get_latest_releases(
                discord_user_id="123", _bot_context=types.SimpleNamespace(settings=settings, guilds=[guild])
            )

    async def test_dev_jar_only_for_patrons_and_testers(self) -> None:
        for roles in ((10,), (20,)):
            result = await self._releases(roles)
            self.assertEqual(result["current_dev_jar_for_patrons"]["version"], "2.2.0")
        result = await self._releases((99,))
        self.assertEqual(result["latest_public_release"]["file"], "dmz-2.1.jar")
        for leak in ("2.2.0", "dev_jar", "abcdef1"):
            self.assertNotIn(leak, repr(result))

    def test_is_identity_tool(self) -> None:
        self.assertIn("discord_user_id", ai_tools.TOOL_SCHEMAS["get_latest_releases"]["parameters"]["properties"])
        self.assertIn("get_latest_releases", ai_tools.IDENTITY_TOOLS)


class PrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_account_data_is_only_fetched_when_the_conversation_is_about_it(self) -> None:
        with (
            patch.object(ai_tools, "get_latest_releases", AsyncMock(return_value={"v": 1})) as releases,
            patch.object(ai_tools, "get_patreon_status", AsyncMock(return_value={"linked": True})) as status,
            patch.object(ai_tools, "get_user_bug_reports", AsyncMock(side_effect=RuntimeError("db"))),
        ):
            plain = await ai_tools.build_prefetch_lines(bot=object(), user_id=1, text="how do I transform")
            account = await ai_tools.build_prefetch_lines(
                bot=object(), user_id=1, text="I pay on Patreon but can't get the dev jar, bug?"
            )

        self.assertEqual(plain, ['releases: {"v": 1}'])
        status.assert_awaited_once()
        self.assertEqual(status.await_args.args, ("1",))
        self.assertEqual(account, ['releases: {"v": 1}', 'requester_account: {"linked": true}'])
        self.assertFalse(releases.await_args_list[0].kwargs["include_patch_notes"])

    async def test_ticket_account_is_fetched_once_and_reused(self) -> None:
        ai_tools._account_cache.clear()
        with (
            patch.object(ai_tools, "get_latest_releases", AsyncMock(return_value={})),
            patch.object(ai_tools, "get_patreon_status", AsyncMock(return_value={"linked": True})) as status,
        ):
            first = await ai_tools.build_prefetch_lines(bot=object(), user_id=1, text="hi", account_key=(9, 1))
            second = await ai_tools.build_prefetch_lines(bot=object(), user_id=1, text="thanks", account_key=(9, 1))
        status.assert_awaited_once()
        self.assertIn('requester_account: {"linked": true}', first)
        self.assertEqual(first, second)


def _ns(**kwargs):
    return types.SimpleNamespace(**kwargs)


class ServerChannelsToolTests(unittest.IsolatedAsyncioTestCase):
    def _server(self, member_role_ids):
        everyone, patron, staff = _ns(id=1, name="@everyone"), _ns(id=10, name="Patron"), _ns(id=99, name="Staff")
        member = _ns(id=123, roles=[_ns(id=i) for i in member_role_ids])

        def channel(cid, name, viewers):
            def permissions_for(who):
                ids = {r.id for r in who.roles} if hasattr(who, "roles") else {who.id}
                return _ns(view_channel=bool(ids & viewers))
            msg = _ns(author=_ns(display_name="Shokkoh"), content="welcome patrons")

            async def pins():
                return [msg]

            async def history(limit):
                yield msg

            return _ns(id=cid, name=name, type="text", category=None, topic=None,
                       permissions_for=permissions_for, pins=pins, history=history)

        channels = [channel(5, "general", {1}), channel(6, "patron-chat", {10}), channel(7, "staff", {99})]
        guild = _ns(default_role=everyone, roles=[everyone, patron, staff], channels=channels,
                    get_member=lambda uid: member if uid == 123 else None)
        member.guild = guild
        return _ns(settings=_settings(), guilds=[guild])

    async def test_lists_public_and_perk_channels_but_never_staff_ones(self) -> None:
        result = await ai_tools.server_channels(None, "123", _bot_context=self._server([]))
        by_name = {c["name"]: c for c in result["channels"]}
        self.assertEqual(set(by_name), {"general", "patron-chat"})
        self.assertEqual(by_name["patron-chat"]["only_for_roles"], ["Patron"])
        self.assertNotIn("only_for_roles", by_name["general"])

    async def test_reads_a_perk_channel_only_for_members_who_can_see_it(self) -> None:
        outsider = await ai_tools.server_channels("6", "123", _bot_context=self._server([]))
        self.assertNotIn("recent_oldest_first", outsider)
        patron = await ai_tools.server_channels("<#6>", "123", _bot_context=self._server([10]))
        self.assertEqual(patron["recent_oldest_first"], ["Shokkoh: welcome patrons"])
        staff = await ai_tools.server_channels("7", "123", _bot_context=self._server([]))
        self.assertIn("error", staff)

    def test_is_an_identity_lookup(self) -> None:
        self.assertIn("server_channels", ai_tools.IDENTITY_TOOLS)
        self.assertIn("server_channels", ai_tools.LOOKUP_TOOL_NAMES)


if __name__ == "__main__":
    unittest.main()
