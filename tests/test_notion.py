import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from bulmaai.cogs import bug_reports as bug_cog
from bulmaai.cogs.bug_reports import BugReportsCog
from bulmaai.services import notion, staff_tools
from bulmaai.services.bug_report_ai import BugTriage
from bulmaai.web.core import Tier

PAGE = "0123456789abcdef0123456789abcdef"
PAGE_ID = "01234567-89ab-cdef-0123-456789abcdef"


class BodyTests(unittest.TestCase):
    def test_bug_item_is_an_inbox_mod_bug_with_priority_from_severity(self) -> None:
        body = notion.bug_item(
            "ds-1", title="Crash on load", summary="x" * 3000, severity="critical",
            reporter="goku (Discord)", thread_url="https://discord.com/channels/1/2", github="https://gh/1",
        )
        props = body["properties"]
        self.assertEqual(body["parent"], {"type": "data_source_id", "data_source_id": "ds-1"})
        self.assertEqual(props["Status"], {"status": {"name": "Inbox"}})
        self.assertEqual(props["Type"]["select"]["name"], "Bug")
        self.assertEqual(props["Project"]["select"]["name"], "Mod")
        self.assertEqual(props["Priority"]["select"]["name"], "P0 Critical")
        self.assertEqual(props["GitHub"], {"url": "https://gh/1"})
        self.assertEqual(len(body["children"][0]["paragraph"]["rich_text"][0]["text"]["content"]), 2000)

    def test_unknown_severity_is_normal(self) -> None:
        body = notion.bug_item("d", title="", summary="", severity="weird", reporter="", thread_url="u", github=None)
        self.assertEqual(body["properties"]["Priority"]["select"]["name"], "P2 Normal")
        self.assertNotIn("GitHub", body["properties"])

    def test_item_update_only_sends_what_changed(self) -> None:
        self.assertEqual(notion.item_update(), {"properties": {}})
        self.assertEqual(notion.item_update(status="Done"), {"properties": {"Status": {"status": {"name": "Done"}}}})

    def test_tracker_filter_hides_done_unless_asked(self) -> None:
        self.assertEqual(len(notion.tracker_filter()["and"]), 2)
        self.assertIsNone(notion.tracker_filter(include_done=True))
        self.assertEqual(notion.tracker_filter(status="Done"), {"property": "Status", "status": {"equals": "Done"}})

    def test_flatten_reads_common_property_types(self) -> None:
        self.assertEqual(notion.flatten({"type": "status", "status": {"name": "Inbox"}}), "Inbox")
        self.assertEqual(notion.flatten({"type": "unique_id", "unique_id": {"prefix": "DMZ", "number": 7}}), "DMZ-7")
        self.assertEqual(notion.flatten({"type": "title", "title": [{"plain_text": "A"}, {"plain_text": "B"}]}), "AB")


class ResolveTests(unittest.IsolatedAsyncioTestCase):
    async def test_links_and_ids_resolve_without_a_call(self) -> None:
        with patch.object(notion, "_call", AsyncMock()) as call:
            self.assertEqual(await notion.resolve_page("t", "ds", f"https://www.notion.so/Thing-{PAGE}"), PAGE_ID)
            self.assertEqual(await notion.resolve_page("t", "ds", PAGE_ID), PAGE_ID)
        call.assert_not_awaited()

    async def test_tracker_ids_are_looked_up(self) -> None:
        with patch.object(notion, "_call", AsyncMock(return_value={"results": [{"id": "page-12"}]})) as call:
            self.assertEqual(await notion.resolve_page("t", "ds", "DMZ-12"), "page-12")
        self.assertEqual(call.await_args.args[3]["filter"]["unique_id"], {"equals": 12})
        with patch.object(notion, "_call", AsyncMock(return_value={"results": []})):
            with self.assertRaises(notion.NotionError):
                await notion.resolve_page("t", "ds", "dmz-99")
        with self.assertRaises(notion.NotionError):
            await notion.resolve_page("t", "ds", "the crash one")


class BugReportHookTests(unittest.IsolatedAsyncioTestCase):
    def _cog(self, token: str | None = "secret"):
        cog = BugReportsCog.__new__(BugReportsCog)
        cog.bot = SimpleNamespace()
        cog.settings = SimpleNamespace(notion_token=token, notion_tracker_data_source_id="ds-1")
        cog._notion_tasks = set()
        return cog

    async def _drain(self, cog) -> None:
        await asyncio.gather(*cog._notion_tasks)

    async def test_confirmed_bug_becomes_a_tracker_item_once(self) -> None:
        cog = self._cog()
        interaction = SimpleNamespace(guild=SimpleNamespace(get_member=lambda _id: None), guild_id=1)
        report = SimpleNamespace(notion_page_id=None, reporter_id=42, guild_id=1, thread_id=9)
        triage = BugTriage(is_bug=True, title="Crash", summary="NPE", severity="high", affected_area="")
        with patch.object(notion, "create_page", AsyncMock(return_value={"id": "page-1"})) as create, \
                patch.object(bug_cog, "set_notion_page", AsyncMock()) as store:
            cog._notion(cog._notion_create(interaction, report, triage, "https://gh/5"))
            await self._drain(cog)
            report.notion_page_id = "page-1"
            cog._notion(cog._notion_create(interaction, report, triage, "https://gh/5"))
            await self._drain(cog)
        create.assert_awaited_once()
        body = create.await_args.args[1]
        self.assertEqual(body["properties"]["GitHub"], {"url": "https://gh/5"})
        self.assertEqual(body["properties"]["Reported by"]["rich_text"][0]["text"]["content"], "Discord user 42")
        store.assert_awaited_once_with(9, "page-1")

    async def test_final_statuses_reach_notion_and_others_do_not(self) -> None:
        cog = self._cog()
        report = SimpleNamespace(notion_page_id="page-1")
        with patch.object(bug_cog, "set_status", AsyncMock()), \
                patch.object(bug_cog, "get_bug_report", AsyncMock(return_value=report)), \
                patch.object(notion, "update_page", AsyncMock()) as update:
            await cog._set_status(9, "resolved")
            await cog._set_status(9, "dismissed")
            await cog._set_status(9, "tracked")
            await self._drain(cog)
        self.assertEqual(sorted(call.kwargs["status"] for call in update.await_args_list), ["Done", "Won't do"])

    async def test_nothing_runs_without_a_token(self) -> None:
        cog = self._cog(token=None)
        with patch.object(bug_cog, "set_status", AsyncMock()) as set_status:
            await cog._set_status(9, "resolved")
        set_status.assert_awaited_once_with(9, "resolved")
        self.assertEqual(cog._notion_tasks, set())

    async def test_notion_failure_never_raises(self) -> None:
        cog = self._cog()
        with patch.object(bug_cog, "get_bug_report", AsyncMock(side_effect=RuntimeError("db down"))):
            await cog._notion_update(9, status="Done")


class StaffToolTests(unittest.IsolatedAsyncioTestCase):
    def _ctx(self, token: str | None = "secret"):
        return SimpleNamespace(
            settings=SimpleNamespace(notion_token=token, notion_tracker_data_source_id="ds-1"),
            tier=Tier.HELPER, member=SimpleNamespace(id=5), guild=SimpleNamespace(id=1), origin="discord",
        )

    async def test_case_history_names_the_moderator(self) -> None:
        mod = SimpleNamespace(display_name="sinorox")
        ctx = self._ctx()
        ctx.guild = SimpleNamespace(id=1, get_member=lambda uid: mod if uid == 42 else None)
        ctx.bot = SimpleNamespace(get_user=lambda uid: None)
        cases = [
            SimpleNamespace(id=1, action="ban", reason="x", moderator_id=42, source="discord", created_at=None, active=True),
            SimpleNamespace(id=2, action="verbal", reason="y", moderator_id=9, source="automod", created_at=None, active=True),
            SimpleNamespace(id=3, action="warn", reason="z", moderator_id=77, source="panel", created_at=None, active=True),
        ]
        with patch.object(staff_tools, "_find_user", AsyncMock(return_value=(5, None, "taco"))),                 patch.object(staff_tools.mod_cases, "list_cases", AsyncMock(return_value=cases)):
            result = await staff_tools._case_history({"user": "5"}, ctx)
        self.assertEqual([c["moderator"] for c in result["cases"]], ["sinorox (42)", "automod", "unknown (77)"])

    async def test_reads_run_at_once(self) -> None:
        with patch.object(notion, "query_tracker", AsyncMock(return_value=[{"title": "Crash"}])) as query:
            result = await staff_tools.run_tool("notion_tracker", {"status": "in progress"}, self._ctx())
        self.assertEqual(result, {"items": [{"title": "Crash"}]})
        self.assertEqual(query.await_args.kwargs["status"], "In progress")

    async def test_writes_are_only_proposed(self) -> None:
        areas = AsyncMock(return_value=("Social media", "Events", "Configs"))
        with patch.object(notion, "tracker_areas", areas), \
                patch.object(staff_tools.staff_store, "create_action", AsyncMock(return_value=3)) as create, \
                patch.object(notion, "create_page", AsyncMock()) as notion_create:
            result = await staff_tools.run_tool(
                "notion_create_item",
                {"title": "Shockbyte code", "type": "task", "priority": "P1", "area": "events, social MEDIA, events"},
                self._ctx(),
            )
        self.assertEqual(result["pending_action"], 3)
        notion_create.assert_not_awaited()
        stored = create.await_args.args[3]
        self.assertEqual((stored["item_type"], stored["priority"]), ("Task", "P1 High"))
        self.assertEqual(stored["areas"], ["Events", "Social media"])
        self.assertEqual(stored["area_options"], ["Social media", "Events", "Configs"])
        self.assertIn("Events, Social media, P1 High", create.await_args.args[4])
        self.assertIn("notion_create_item", staff_tools.ACTION_TOOLS)

    async def test_unknown_area_is_refused_with_the_list(self) -> None:
        with patch.object(notion, "tracker_areas", AsyncMock(return_value=("Events",))), \
                patch.object(staff_tools.staff_store, "create_action", AsyncMock()) as create:
            result = await staff_tools.run_tool("notion_create_item", {"title": "x", "area": "Moon"}, self._ctx())
        self.assertIn("Events", result["error"])
        create.assert_not_awaited()

    def test_dropdown_edits_copy_and_only_take_offered_options(self) -> None:
        stored = {"title": "x", "item_type": "Task", "project": None, "areas": [], "priority": None,
                  "area_options": ["Social media", "Events"]}
        picked = staff_tools.edit_notion_create(stored, "project", ["Community"])
        self.assertEqual(picked["project"], "Community")
        self.assertIsNone(stored["project"])
        both = staff_tools.edit_notion_create(stored, "areas", ["Events", "Social media"])
        self.assertEqual(both["areas"], ["Social media", "Events"])
        self.assertEqual(staff_tools.edit_notion_create(both, "areas", [])["areas"], [])
        for field, values in (("project", ["Moon"]), ("areas", ["Moon"]), ("priority", []), ("title", ["y"])):
            with self.assertRaises(ValueError):
                staff_tools.edit_notion_create(stored, field, values)
        self.assertFalse(staff_tools.notion_create_ready(picked))
        self.assertTrue(staff_tools.notion_create_ready({**picked, "priority": "P2 Normal"}))

    async def test_confirmed_create_needs_project_and_priority_and_sends_areas(self) -> None:
        member = SimpleNamespace(id=7, display_name="Bruno")
        settings = SimpleNamespace(notion_token="secret", notion_tracker_data_source_id="ds-1",
                                   notion_owner_ids=("9=other", " 7 = notion-bruno "))
        args = {"title": "Post video", "item_type": "Content", "project": "Community", "areas": ["Social media"],
                "priority": None, "summary": "", "area_options": ["Social media"]}
        with patch.object(notion, "create_page", AsyncMock(return_value={"url": "https://notion.so/n"})) as create:
            with self.assertRaises(ValueError):
                await staff_tools._execute_notion("notion_create_item", args, settings, member)
            create.assert_not_awaited()
            await staff_tools._execute_notion("notion_create_item", {**args, "priority": "P2 Normal"}, settings, member)
        props = create.await_args.args[1]["properties"]
        self.assertEqual(props["Area"], {"multi_select": [{"name": "Social media"}]})
        self.assertEqual(props["Priority"]["select"]["name"], "P2 Normal")
        self.assertEqual(props["Owner"], {"people": [{"id": "notion-bruno"}]})
        self.assertIsNone(staff_tools.notion_owner(settings, 8))

    async def test_tracker_areas_are_read_once_and_cached(self) -> None:
        notion._AREAS.clear()
        source = {"properties": {"Area": {"type": "multi_select", "multi_select": {"options": [
            {"name": "Social media"}, {"name": "Events"}, {"name": ""}]}}}}
        with patch.object(notion, "_call", AsyncMock(return_value=source)) as call:
            first = await notion.tracker_areas("secret", "ds-1")
            second = await notion.tracker_areas("secret", "ds-1")
        self.assertEqual(first, ("Social media", "Events"))
        self.assertEqual(second, first)
        call.assert_awaited_once_with("secret", "GET", "/data_sources/ds-1")
        notion._AREAS.clear()

    async def test_bad_option_and_missing_token_are_errors(self) -> None:
        bad = await staff_tools.run_tool("notion_tracker", {"status": "Shipped"}, self._ctx())
        self.assertIn("must be one of", bad["error"])
        off = await staff_tools.run_tool("notion_search", {"query": "x"}, self._ctx(token=None))
        self.assertIn("isn't connected", off["error"])

    async def test_confirmed_update_runs_on_notion(self) -> None:
        member = SimpleNamespace(display_name="Bruno")
        args = {"page_id": "p1", "label": "DMZ-3", "status": "Done", "priority": None, "title": None}
        settings = SimpleNamespace(notion_token="secret", notion_tracker_data_source_id="ds-1")
        with patch.object(notion, "update_page", AsyncMock(return_value={"id": "p1", "url": "https://notion.so/p1"})) as update:
            text = await staff_tools._execute_notion("notion_update_item", args, settings, member)
        update.assert_awaited_once_with("secret", "p1", status="Done", priority=None, title=None)
        self.assertIn("https://notion.so/p1", text)

    async def test_agent_question_is_only_proposed(self) -> None:
        agents = [{"id": "a1", "name": "Planner", "description": "", "status": "active"}]
        with patch.object(notion, "list_agents", AsyncMock(return_value=agents)), \
                patch.object(staff_tools.staff_store, "create_action", AsyncMock(return_value=4)) as create, \
                patch.object(notion, "ask_agent", AsyncMock()) as ask:
            result = await staff_tools.run_tool("notion_ask_agent", {"message": "What's due this week?"}, self._ctx())
        self.assertEqual(result["pending_action"], 4)
        ask.assert_not_awaited()
        self.assertEqual(create.await_args.args[3]["agent_id"], "a1")

    async def test_qa_agent_answers_at_once_only_when_set(self) -> None:
        ctx = self._ctx()
        off = await staff_tools.run_tool("notion_ask", {"question": "World Raids?"}, ctx)
        self.assertIn("notion_qa_agent_id", off["error"])
        ctx.settings.notion_qa_agent_id = "qa1"
        answer = {"status": "completed", "reply": "Planned for 3.1.", "session_id": "s"}
        with patch.object(notion, "ask_agent", AsyncMock(return_value=answer)) as ask:
            result = await staff_tools.run_tool("notion_ask", {"question": "World Raids?"}, ctx)
        self.assertEqual(result, {"answer": "Planned for 3.1."})
        ask.assert_awaited_once_with("secret", "qa1", "World Raids?")

    async def test_no_shared_agent_explains_the_setup(self) -> None:
        with patch.object(notion, "list_agents", AsyncMock(return_value=[])):
            result = await staff_tools.run_tool("notion_ask_agent", {"message": "hi"}, self._ctx())
        self.assertIn("Agent access", result["error"])

    async def test_confirmed_agent_question_returns_its_answer(self) -> None:
        args = {"agent_id": "a1", "agent_name": "Planner", "message": "hi"}
        settings = SimpleNamespace(notion_token="secret", notion_tracker_data_source_id="ds-1")
        answer = {"status": "completed", "reply": "Two releases.", "session_id": "s1"}
        with patch.object(notion, "ask_agent", AsyncMock(return_value=answer)):
            text = await staff_tools._execute_notion("notion_ask_agent", args, settings, SimpleNamespace(display_name="B"))
        self.assertEqual(text, "Planner:\nTwo releases.")


class AgentApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_is_polled_then_agent_messages_are_joined(self) -> None:
        replies = [
            {"object": "session", "id": "s1", "status": "queued"},
            {"status": "in_progress"},
            {"status": "completed"},
            {"results": [
                {"type": "agent.message", "content": [{"type": "text", "text": "Hello"}]},
                {"type": "agent.message", "content": [{"type": "text", "text": " there"}, {"type": "file"}]},
            ]},
        ]
        with patch.object(notion, "_call", AsyncMock(side_effect=replies)) as call, \
                patch.object(notion, "AGENT_POLL_SECONDS", 0):
            answer = await notion.ask_agent("t", "a1", "hi")
        self.assertEqual(answer, {"status": "completed", "reply": "Hello\n\nthere", "session_id": "s1"})
        self.assertTrue(all(each.kwargs.get("version") == notion.AGENT_VERSION for each in call.await_args_list))

    async def test_database_link_falls_back_to_its_data_source(self) -> None:
        replies = [
            notion.NotionError("not a data source"),
            {"data_sources": [{"id": "ds-9"}]},
            {"title": [{"plain_text": "Releases"}], "properties": {"Name": {"type": "title"}}},
            {"results": [{"id": "p1", "url": "u", "properties": {}}]},
        ]
        with patch.object(notion, "_call", AsyncMock(side_effect=replies)) as call:
            result = await notion.query_database("t", f"https://notion.so/x-{PAGE}", text="3.0")
        self.assertEqual(result["database"], "Releases")
        body = call.await_args_list[-1].args[3]
        self.assertEqual(body["filter"], {"property": "Name", "title": {"contains": "3.0"}})
        self.assertEqual(call.await_args_list[-1].args[2], "/data_sources/ds-9/query")


if __name__ == "__main__":
    unittest.main()
