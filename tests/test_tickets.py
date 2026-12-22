import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

import discord

from bulmaai.cogs import tickets as cog_module
from bulmaai.cogs.tickets import InlineImageHandler, Rank, TicketsCog, build_overwrites, member_rank
from bulmaai.services import tickets as db
from bulmaai.services.ticket_pages import StoredPage
from bulmaai.services.ticket_intake import TicketIntake, triage_intake
from bulmaai.utils.language import role_languages
from bulmaai.ui import ticket_views as views
from bulmaai.ui import v2
from v2_helpers import sent_message

OWNER_ROLE, ADMIN_ROLE, MOD_ROLE, HELPER_ROLE, TESTER_ROLE = 11, 12, 13, 14, 15
EN_ROLE, ES_ROLE, PT_ROLE = 21, 22, 23
OWNER_ID, STAFF_ID = 100, 200
# The open ticket's button row, in order; every swap of the row (AI toggle, re-open, language) keeps all of it.
CONTROL_IDS = [views.SUMMARY_BUTTON_ID, views.AI_BUTTON_ID, "ticket_btn_close"]
CLOSED_IDS = ["ticket_btn_transcript", "ticket_btn_reopen", views.AUTOCLOSE_BUTTON_ID, "ticket_btn_delete"]

SETTINGS = SimpleNamespace(
    panel_owner_role_ids=(OWNER_ROLE,),
    panel_admin_role_ids=(ADMIN_ROLE,),
    panel_moderator_role_ids=(MOD_ROLE,),
    panel_helper_role_ids=(HELPER_ROLE,),
    ticket_dm_transcript=True,
    ticket_transcript_public_url="https://tickets.example",
    ai_ticket_category_id=1,
    ticket_closed_category_id=2,
    ai_ticket_summary_model="gpt-5-mini",
    announcement_role_en_id=EN_ROLE,
    announcement_role_es_id=ES_ROLE,
    announcement_role_pt_id=PT_ROLE,
)


def walk(item):
    yield item
    for child in getattr(item, "items", None) or getattr(item, "children", None) or []:
        yield from walk(child)


def texts(view):
    return "\n".join(item.content for item in walk(view) if isinstance(item, discord.ui.TextDisplay))


def custom_ids(view):
    return [item.custom_id for item in walk(view) if getattr(item, "custom_id", None)]


class AsyncIter:
    def __init__(self, items):
        self.items = list(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.items:
            raise StopAsyncIteration
        return self.items.pop(0)


class Snow:
    """Hashable stand-in for a Discord role/member (SimpleNamespace can't be a dict key)."""

    def __init__(self, id):
        self.id = id


def member(user_id, *role_ids):
    return SimpleNamespace(id=user_id, roles=[SimpleNamespace(id=role_id) for role_id in role_ids])


def make_ticket(**overrides):
    values = dict(
        ticket_id=42,
        guild_id=1,
        owner_id=OWNER_ID,
        channel_id=900,
        category="bug",
        status="open",
        channel_name="crash-0042",
        language="en",
        control_message_id=77,
        claimed_by=None,
        closed_by=None,
        close_reason=None,
        created_at=None,
        closed_at=None,
    )
    values.update(overrides)
    return db.Ticket(**values)


class SlugTests(unittest.TestCase):
    def test_slug_is_discord_safe(self):
        self.assertEqual(db.sanitize_slug("Crash on Start-up!! 💥", "bug"), "crash-on-start-up")
        self.assertEqual(db.sanitize_slug("¿Qué pasó? Ñandú", "bug"), "que-paso-nandu")
        self.assertEqual(db.sanitize_slug("💥💥", "bug"), "bug")
        self.assertEqual(db.sanitize_slug(None, "help"), "help")
        self.assertLessEqual(len(db.sanitize_slug("a" * 30 + "-" + "b" * 30, "x")), 40)
        self.assertFalse(db.sanitize_slug("a" * 39 + "-bbbb", "x").endswith("-"))

    def test_names_round_trip_the_number(self):
        self.assertEqual(db.open_channel_name("bug", "crash", 42), "bug-crash-0042")
        self.assertEqual(db.open_channel_name("patreon", "patreon-clothing", 228), "patreon-clothing-0228")
        self.assertEqual(db.open_channel_name("contrib", "3d-models-textures-buildings", 231), "contrib-3d-models-textures-0231")
        self.assertEqual(db.open_channel_name("help", "", 7), "help-0007")
        self.assertEqual(db.closed_channel_name(42), "closed-0042")


class RankTests(unittest.TestCase):
    def rank(self, user, owner_id=OWNER_ID):
        return member_rank(user, owner_id, SETTINGS)

    def test_staff_tiers(self):
        for role in (OWNER_ROLE, ADMIN_ROLE, MOD_ROLE):
            self.assertEqual(self.rank(member(STAFF_ID, role)), Rank.MOD)
        self.assertEqual(self.rank(member(STAFF_ID, HELPER_ROLE)), Rank.HELPER)

    def test_non_staff_non_owner_has_no_rank(self):
        self.assertEqual(self.rank(member(OWNER_ID)), Rank.OWNER)
        self.assertEqual(self.rank(member(STAFF_ID)), Rank.NONE)

    def test_only_owner_and_up_may_close(self):
        self.assertLess(Rank.NONE, Rank.OWNER)


class OverwriteTests(unittest.TestCase):
    def test_permission_matrix(self):
        roles = {role_id: Snow(role_id) for role_id in (OWNER_ROLE, ADMIN_ROLE, MOD_ROLE, HELPER_ROLE)}
        guild = SimpleNamespace(default_role=Snow(1), me=Snow(2), get_role=roles.get)
        owner = Snow(OWNER_ID)
        overwrites = build_overwrites(guild, owner, SETTINGS)

        self.assertIs(overwrites[guild.default_role].view_channel, False)

        o = overwrites[owner]
        self.assertEqual((o.view_channel, o.send_messages, o.read_message_history, o.attach_files), (True,) * 4)

        for role_id in (OWNER_ROLE, ADMIN_ROLE, MOD_ROLE):
            m = overwrites[roles[role_id]]
            self.assertEqual((m.view_channel, m.send_messages, m.manage_messages, m.read_message_history), (True,) * 4)
        h = overwrites[roles[HELPER_ROLE]]
        self.assertEqual((h.view_channel, h.send_messages, h.read_message_history), (True,) * 3)
        self.assertIs(h.manage_messages, False)

    def test_mod_only_tickets_leave_helpers_out(self):
        roles = {role_id: Snow(role_id) for role_id in (OWNER_ROLE, ADMIN_ROLE, MOD_ROLE, HELPER_ROLE)}
        guild = SimpleNamespace(default_role=Snow(1), me=Snow(2), get_role=roles.get)
        for closed in (False, True):
            overwrites = build_overwrites(guild, Snow(OWNER_ID), SETTINGS, closed=closed, mod_only=True)
            self.assertNotIn(roles[HELPER_ROLE], overwrites)
            for role_id in (OWNER_ROLE, ADMIN_ROLE, MOD_ROLE):
                self.assertIs(overwrites[roles[role_id]].view_channel, True)
        self.assertTrue(cog_module.is_mod_only("report") and cog_module.is_mod_only("appeal"))
        self.assertFalse(cog_module.is_mod_only("bug") or cog_module.is_mod_only(None) or cog_module.is_mod_only("gone"))

    def test_missing_roles_are_skipped(self):
        guild = SimpleNamespace(default_role=Snow(1), me=Snow(2), get_role=lambda _id: None)
        overwrites = build_overwrites(guild, Snow(OWNER_ID), SETTINGS)
        self.assertEqual(len(overwrites), 3)


class FormTests(unittest.IsolatedAsyncioTestCase):
    async def test_categories_in_panel_order_with_other_last(self):
        self.assertEqual(
            list(views.CATEGORIES),
            ["bug", "patreon", "install", "server", "report", "appeal", "partner", "contribute", "other"],
        )
        options = custom_ids(views.panel_view())
        self.assertEqual(options, [views.PANEL_SELECT_ID])
        select = next(item for item in walk(views.panel_view()) if isinstance(item, discord.ui.Select))
        self.assertEqual([o.value for o in select.options], list(views.CATEGORIES))
        self.assertLessEqual(len(select.options), 25)
        self.assertEqual(select.options[-1].label, "Other")

    def test_only_report_and_appeal_are_mod_only_and_skip_the_ai(self):
        self.assertEqual({k for k, c in views.CATEGORIES.items() if c.mod_only}, {"report", "appeal"})
        self.assertEqual(
            {k for k, c in views.CATEGORIES.items() if not c.ai_reply}, {"report", "appeal", "partner", "contribute"}
        )
        self.assertIn("appeal website", views.CATEGORIES["appeal"].description)

    def test_every_language_has_every_category_and_message(self):
        for language in views.LANGUAGES:
            self.assertEqual(list(views.CATEGORY_TEXT[language]), list(views.CATEGORIES))
            self.assertEqual(set(views.TEXT[language]), set(views.TEXT["en"]))
            for key, category in views.CATEGORIES.items():
                self.assertEqual(len(views.CATEGORY_TEXT[language][key].fields), len(category.fields), (language, key))

    async def test_modals_fit_discord_limits_in_every_language(self):
        for language in views.LANGUAGES:
            for category in views.CATEGORIES.values():
                text = category.text(language)
                modal = views.TicketModal(category, language)
                self.assertEqual(modal.title, text.title)
                self.assertLessEqual(len(modal.title), 45)
                self.assertLessEqual(len(modal.children), 5)
                self.assertLessEqual(len(text.label), 100)
                self.assertLessEqual(len(text.description), 100)
                for field, child, (label, placeholder) in zip(category.fields, modal.children, text.fields):
                    self.assertEqual((child.label, child.item.placeholder), (label, placeholder))
                    self.assertLessEqual(len(child.label), 45, child.label)
                    self.assertLessEqual(len(child.item.placeholder), 100, child.item.placeholder)
                    self.assertIs(child.item.required, field.required)
                    self.assertNotIn(" | ", child.label)

    async def test_the_form_is_in_one_language(self):
        modal = views.TicketModal(views.CATEGORIES["patreon"], "es")
        self.assertEqual(modal.title, "Patreon y acceso beta")
        self.assertEqual([child.label for child in modal.children][1], "Usuario de Minecraft")
        self.assertEqual(views.TicketModal(views.CATEGORIES["patreon"], "xx").language, "en")

    async def test_bug_form_optional_fields(self):
        bug = views.CATEGORIES["bug"]
        optional = {label for field, (label, _) in zip(bug.fields, bug.text("en").fields) if not field.required}
        self.assertEqual(optional, {"Steps to reproduce", "Other mods"})
        payload = views.TicketModal(bug).to_dict()["components"]
        self.assertEqual([c["type"] for c in payload], [discord.ComponentType.label.value] * 5)

    async def test_submitting_a_form_opens_the_ticket_in_its_language_with_english_labels(self):
        modal = views.TicketModal(views.CATEGORIES["other"], "pt")
        modal.children[0].item.value, modal.children[1].item.value = "Ajuda", "  "
        cog = SimpleNamespace(create_ticket=AsyncMock())
        interaction = SimpleNamespace(client=SimpleNamespace(get_cog=lambda name: cog))
        await modal.callback(interaction)
        cog.create_ticket.assert_awaited_once_with(
            interaction, views.CATEGORIES["other"], [("Subject", "Ajuda")], language="pt", reroute=True
        )

    def panel_pick(self, user, ephemeral=False, key="bug"):
        message = SimpleNamespace(flags=discord.MessageFlags(ephemeral=ephemeral), edit=AsyncMock())
        return SimpleNamespace(
            user=user,
            data={"values": [key]},
            message=message,
            channel=make_channel(),
            response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()),
        )

    async def test_one_language_role_opens_the_form_in_it_and_resets_only_the_public_panel(self):
        cog = make_cog()
        for ephemeral in (False, True):  # an ephemeral copy is Bulma's open_ticket offer
            interaction = self.panel_pick(member(OWNER_ID, ES_ROLE), ephemeral)
            await cog.on_panel_select(interaction)
            modal = interaction.response.send_modal.await_args.args[0]
            self.assertEqual((modal.category.key, modal.language, modal.title), ("bug", "es", "Reporte de bug"))
            interaction.response.send_message.assert_not_awaited()
            self.assertEqual(interaction.message.edit.await_count, 0 if ephemeral else 1)

    async def test_no_or_several_language_roles_get_the_language_card_first(self):
        cog = make_cog()
        for roles in ((), (ES_ROLE, PT_ROLE)):
            interaction = self.panel_pick(member(OWNER_ID, *roles), key="report")
            await cog.on_panel_select(interaction)
            interaction.response.send_modal.assert_not_awaited()
            card = interaction.response.send_message.await_args
            self.assertIs(card.kwargs["ephemeral"], True)
            self.assertEqual(custom_ids(card.kwargs["view"]), ["ticket_form:report:en", "ticket_form:report:es", "ticket_form:report:pt"])
            self.assertIn("Pick your language", texts(card.kwargs["view"]))
            self.assertEqual(interaction.message.edit.await_count, 1)

    def test_form_custom_ids_round_trip_and_refuse_unknown_parts(self):
        self.assertEqual(views.form_custom_id("server", "pt"), "ticket_form:server:pt")
        self.assertEqual(views.parse_form_custom_id("ticket_form:server:pt"), (views.CATEGORIES["server"], "pt"))
        for bad in ("ticket_form:server:xx", "ticket_form:nope:en", "ticket_form:server", "ticket_lang:es"):
            self.assertIsNone(views.parse_form_custom_id(bad))

    async def test_a_language_button_opens_the_form_in_that_language_even_after_a_restart(self):
        cog = make_cog()  # a fresh cog: nothing in memory, the custom id carries it all
        card = views.form_language_card(views.CATEGORIES["appeal"])
        interaction = click(member(OWNER_ID), "ticket_form:appeal:pt", card)
        interaction.response.send_modal = AsyncMock()
        await cog.on_interaction(interaction)
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual((modal.category.key, modal.language, modal.title), ("appeal", "pt", "Recorrer de uma punição"))

    async def test_a_broken_language_button_answers_in_the_clickers_language(self):
        cog = make_cog()
        interaction = click(member(OWNER_ID, ES_ROLE), "ticket_form:nope:es", views.form_language_card(views.CATEGORIES["bug"]))
        interaction.response.send_modal = AsyncMock()
        await cog.on_form_language(interaction)
        interaction.response.send_message.assert_awaited_once_with(views.t("es", "failed"), ephemeral=True)
        interaction.response.send_modal.assert_not_awaited()

    async def test_ephemeral_replies_are_in_the_members_language(self):
        self.assertEqual(views.msg_already_open(900, "es"), "Ya tienes un ticket abierto: <#900>. Continúa allí.")
        self.assertEqual(views.msg_already_open(None, "pt"), "Seu ticket ainda está sendo criado. Aguarde um momento.")
        self.assertEqual(views.msg_created("<#900>", "pt"), "✅ Seu ticket está pronto: <#900>")
        prompt = views.ClosePrompt(AsyncMock(), "es")
        self.assertIn("¿Cerrar este ticket?", texts(prompt))
        self.assertNotIn("Close this ticket", texts(prompt))
        self.assertIn("Transcrição do ticket #0042", texts(views.transcript_link_view(42, "https://t/x", "pt")))

    async def test_cards_have_fixed_custom_ids(self):
        self.assertEqual(custom_ids(views.panel_view()), [views.PANEL_SELECT_ID])
        self.assertEqual(custom_ids(views.closed_view(None, None)), CLOSED_IDS)
        for row in (views.control_row(), views.closed_row()):
            self.assertEqual(row.id, views.ACTIONS_ID)

    def test_control_row_is_summary_ai_and_close_without_solved_or_draft(self):
        row = views.control_row(True, "es")
        self.assertEqual(custom_ids(row), CONTROL_IDS)
        summary, ai, close = row.children
        self.assertEqual((close.label, str(close.emoji), close.style), ("Cerrar", "🔒", discord.ButtonStyle.danger))
        self.assertEqual((ai.label, ai.style), ("AI support: On", discord.ButtonStyle.success))
        self.assertEqual((summary.label, str(summary.emoji)), ("Summary", "📋"))
        self.assertFalse({"ticket_btn_solved", "ticket_btn_draft"} & set(custom_ids(row)))

    def test_closed_row_toggle_shows_the_auto_close_state(self):
        off = views.closed_row("https://t/x").get_item(views.AUTOCLOSE_BUTTON_ID)
        on = views.closed_row("https://t/x", auto_close=True).get_item(views.AUTOCLOSE_BUTTON_ID)
        self.assertEqual((off.label, str(off.emoji), off.style), ("Auto-close", "⏱️", discord.ButtonStyle.success))
        self.assertEqual(
            (on.label, str(on.emoji), on.style), ("Keep (cancel auto-close)", "📌", discord.ButtonStyle.secondary)
        )
        row = views.closed_row("https://t/x")
        self.assertEqual([b.label for b in row.children], ["Transcript", "Re-Open", "Auto-close", "Delete"])

    async def test_closed_card_shows_the_deadline_only_when_auto_close_is_on(self):
        when = datetime(2099, 1, 1, tzinfo=timezone.utc)
        on = views.closed_view("<@5>", "✅ Solved.", delete_at=when, url="https://t/x", saving=False)
        self.assertIn("### 🔒 Ticket closed", texts(on))
        self.assertIn("Closed by <@5>.", texts(on))
        self.assertIn("**Reason** ✅ Solved.", texts(on))
        self.assertIn(f"-# 🗑️ Deletes <t:{int(when.timestamp())}:R> unless re-opened.", texts(on))
        self.assertEqual(on.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Keep (cancel auto-close)")
        off = views.closed_view(None, None)
        self.assertNotIn("Deletes", texts(off))
        self.assertEqual(off.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Auto-close")

    async def test_welcome_card_shows_the_request_apart_and_warns_about_pings(self):
        opened = datetime(2026, 1, 1, tzinfo=timezone.utc)
        view = views.welcome_view(
            number=7,
            category=views.CATEGORIES["bug"],
            answers=[("Summary", "boom"), ("Version", "2.2")],
            mention="<@1>",
            language="en",
            opened_at=opened,
            avatar_url="https://cdn.example/a.png",
        )
        greeting, request, lang_row, row = view.children
        self.assertEqual(greeting.colour.value, views.CATEGORIES["bug"].color)
        section = greeting.items[0]
        self.assertIsInstance(section, discord.ui.Section)
        self.assertEqual(section.accessory.url, "https://cdn.example/a.png")
        self.assertIn("## 🎫 #0007 · ⚙️ Game-Breaking Bug", texts(greeting))
        self.assertIn("ping staff", texts(greeting))
        self.assertNotIn("¡Hola", texts(greeting))  # one language only
        self.assertIn("<@1>", texts(greeting))
        self.assertEqual(view.get_item(views.OPENED_ID).content, f"-# Opened <t:{int(opened.timestamp())}:R> · 🇬🇧 English")
        self.assertEqual(texts(request), "-# Summary\n### boom\n**Version**\n2.2")
        self.assertEqual((lang_row.id, custom_ids(lang_row)), (views.LANG_ROW_ID, [views.LANG_SELECT_ID]))
        self.assertEqual(custom_ids(row), CONTROL_IDS)
        self.assertIsNone(view.timeout)

    def test_every_category_has_its_own_color(self):
        colors = {key: category.color for key, category in views.CATEGORIES.items()}
        self.assertEqual(colors["bug"], 0xE74C3C)
        self.assertEqual(colors["other"], 0x95A5A6)
        self.assertEqual(len(set(colors.values())), len(colors))

    async def test_welcome_card_without_an_avatar_has_a_plain_greeting(self):
        view = views.welcome_view(number=7, category=views.CATEGORIES["bug"], answers=[], mention="<@1>", language="en")
        self.assertIsInstance(view.children[0].items[0], discord.ui.TextDisplay)
        self.assertEqual(view.children[0].items[0].id, views.GREETING_ID)

    async def test_translation_goes_below_the_original_which_stays_first(self):
        view = views.welcome_view(
            number=7,
            category=views.CATEGORIES["bug"],
            answers=[("Summary", "se cierra")],
            mention="<@1>",
            language="es",
            translation="-# Summary\n### it crashes",
        )
        original, separator, english = view.children[1].items
        self.assertEqual(original.content, "-# Summary\n### se cierra")
        self.assertIsInstance(separator, discord.ui.Separator)
        self.assertEqual(english.content, "-# 🇬🇧 English translation\n-# Summary\n### it crashes")
        # TicketsCog.on_language reads the request back off the posted card.
        posted = discord.ui.DesignerView.from_message(sent_message(view), timeout=None)
        self.assertEqual(posted.children[1].items[0].content, "-# Summary\n### se cierra")

    async def test_a_long_request_and_its_translation_fit_the_card(self):
        long = "x" * 3000
        view = views.welcome_view(
            number=7,
            category=views.CATEGORIES["bug"],
            answers=[("Summary", long)],
            mention="<@1>",
            language="es",
            translation=long,
        )
        self.assertLessEqual(len(texts(view)), 4000)
        self.assertTrue(view.children[1].items[0].content.startswith("-# Summary"))

    async def test_welcome_card_greets_in_the_ticket_language_and_selects_it(self):
        view = views.welcome_view(number=7, category=views.CATEGORIES["bug"], answers=[], mention="<@1>", language="pt")
        self.assertIn("Olá <@1>!", texts(view.children[0]))
        self.assertIn("Não marque a staff", texts(view.children[0]))
        select = view.get_item(views.LANG_ROW_ID).children[0]
        self.assertEqual([(o.value, o.default) for o in select.options], [("en", False), ("es", False), ("pt", True)])

    async def test_relanguage_welcome_rewrites_the_greeting_and_select_default(self):
        opened = datetime(2026, 1, 1, tzinfo=timezone.utc)
        posted = views.welcome_view(
            number=7,
            category=views.CATEGORIES["bug"],
            answers=[("Summary", "boom")],
            mention="<@1>",
            language="en",
            opened_at=opened,
            avatar_url="https://cdn.example/a.png",
            translation="-# Summary\n### boom",
        )
        view = views.relanguage_welcome(
            discord.ui.DesignerView.from_message(sent_message(posted), timeout=None),
            number=7,
            category=views.CATEGORIES["bug"],
            mention="<@1>",
            language="es",
        )
        self.assertIn("¡Hola <@1>!", view.get_item(views.GREETING_ID).content)
        self.assertNotIn("Hey <@1>", texts(view.children[0]))
        self.assertEqual(view.get_item(views.OPENED_ID).content, f"-# Opened <t:{int(opened.timestamp())}:R> · 🇪🇸 Español")
        self.assertEqual(view.children[1].items[0].content, "-# Summary\n### boom")
        select = view.get_item(views.LANG_ROW_ID).children[0]
        self.assertEqual([o.value for o in select.options if o.default], ["es"])
        self.assertEqual(custom_ids(view.get_item(views.ACTIONS_ID)), CONTROL_IDS)
        self.assertEqual(view.get_item(views.ACTIONS_ID).children[-1].label, "Cerrar")

    async def test_member_dms_are_in_the_ticket_language(self):
        channel = SimpleNamespace(
            guild=SimpleNamespace(icon=None), jump_url="https://discord.com/channels/1/900", mention="<#900>"
        )
        later = datetime(2099, 1, 1, tzinfo=timezone.utc)
        cases = (
            (views.dm_created(42, views.CATEGORIES["bug"], channel, "es"), "Tu ticket ha sido creado", "Abrir ticket"),
            (views.dm_transcript(42, channel.guild, "https://t/x", None, "pt"), "Aqui está a transcrição", "Ver transcrição"),
            (views.dm_transcript(42, channel.guild, "https://t/x", None, "es", "solved"), "**Estado:** ✅ Resuelto", "Ver transcripción"),
            (views.dm_solved(42, channel.guild, "https://t/x", None, later, "es"), "se eliminará", "Ver transcripción"),
            (views.dm_reminder(42, channel, "es"), "⏰ Ticket #0042: tu ticket espera tu respuesta", "Abrir ticket"),
        )
        for view, text, label in cases:
            self.assertIn(text, texts(view))
            self.assertNotIn(" | ", texts(view))
            self.assertIn(label, [item.label for item in walk(view) if isinstance(item, discord.ui.Button)])


class FakeConn:
    def __init__(self, last, active):
        self.last, self.active, self.executed, self.rows = last, active, [], []

    def transaction(self):
        conn = self

        class Tx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return Tx()

    async def fetchval(self, query, *args):
        return self.last if "ticket_counter" in query else self.active

    async def execute(self, query, *args):
        self.executed.append((query, args))

    async def fetchrow(self, query, *args):
        self.rows.append(args)
        keys = db.Ticket.__slots__
        values = dict(zip(keys, [args[0], args[1], args[2], None, args[3], "creating", None, args[4], None, None, None, None, None, None, [], None, True]))
        return values


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return Ctx()


class NumberingTests(unittest.IsolatedAsyncioTestCase):
    async def test_reserve_takes_next_number(self):
        conn = FakeConn(last=41, active=0)
        ticket = await db.reserve_ticket(
            guild_id=1, owner_id=OWNER_ID, category="bug", language="es", pool=FakePool(conn)
        )
        self.assertEqual(ticket.ticket_id, 42)
        self.assertEqual(conn.executed[0][1], (42,))

    async def test_reserve_refuses_at_the_limit_without_burning_a_number(self):
        conn = FakeConn(last=41, active=1)
        ticket = await db.reserve_ticket(
            guild_id=1, owner_id=OWNER_ID, category="bug", language="en", pool=FakePool(conn)
        )
        self.assertIsNone(ticket)
        self.assertEqual(conn.executed, [])


class RecordingPool:
    """Plain pool: records each query and answers fetchrow / fetch with canned data."""

    def __init__(self, row=None, rows=()):
        self.row, self.rows, self.queries = row, list(rows), []

    async def fetchrow(self, query, *args):
        self.queries.append((query, args))
        return self.row

    async def fetch(self, query, *args):
        self.queries.append((query, args))
        return self.rows

    async def execute(self, query, *args):
        self.queries.append((query, args))


def ticket_row(**overrides):
    values = {key: None for key in db.Ticket.__slots__}
    values.update(
        ticket_id=42, guild_id=1, owner_id=OWNER_ID, channel_id=900, category="contribute", status="permanent",
        language="en", created_at=None, closed_periods=[], translate=True,
    )
    values.update(overrides)
    return values


class PermanentTicketTests(unittest.IsolatedAsyncioTestCase):
    async def test_channel_lookup_only_sees_permanent_when_asked(self):
        pool = RecordingPool()
        await db.get_ticket_by_channel(900, pool=pool)
        await db.get_ticket_by_channel(900, permanent=True, pool=pool)
        self.assertNotIn("permanent", pool.queries[0][0])
        self.assertIn("'permanent'", pool.queries[1][0])

    async def test_make_permanent_only_takes_open_tickets(self):
        pool = RecordingPool(row=None)
        self.assertIsNone(await db.make_permanent(900, control_message_id=5, pool=pool))
        query, args = pool.queries[0]
        self.assertIn("status = 'open'", query)
        self.assertEqual(args, (900, 5))
        pool.row = ticket_row()
        ticket = await db.make_permanent(900, control_message_id=5, pool=pool)
        self.assertEqual((ticket.status, ticket.translate), (db.STATUS_PERMANENT, True))

    async def test_set_translate_only_touches_permanent_rows(self):
        pool = RecordingPool(row=ticket_row(translate=False))
        ticket = await db.set_translate(900, False, pool=pool)
        self.assertFalse(ticket.translate)
        self.assertIn("status = 'permanent'", pool.queries[0][0])
        self.assertEqual(pool.queries[0][1], (900, False))
        self.assertIsNone(await db.set_translate(900, True, pool=RecordingPool(row=None)))

    async def test_permanent_translation_map(self):
        pool = RecordingPool(rows=[{"channel_id": 900, "translate": True}, {"channel_id": 901, "translate": False}])
        self.assertEqual(await db.list_permanent_translation(pool=pool), {900: True, 901: False})

    async def test_mark_deleted_includes_permanent_rows(self):
        pool = RecordingPool()
        await db.mark_deleted(900, pool=pool)
        self.assertIn("'permanent'", pool.queries[0][0])


class PermanentCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_row_shows_the_switch_state(self):
        for on, label in ((True, "Translations: On"), (False, "Translations: Off")):
            row = views.permanent_row(on)
            self.assertEqual(row.id, views.ACTIONS_ID)
            (button,) = row.children
            self.assertEqual((button.label, button.custom_id), (label, views.TRANSLATE_BUTTON_ID))
            self.assertEqual(button.style, discord.ButtonStyle.success if on else discord.ButtonStyle.secondary)

    async def test_card_lists_roles_and_count(self):
        view = views.permanent_view(by_mention="<@1>", roles=["<@&10>", "<@&11>"], member_count=7, translate=False)
        text = texts(view)
        self.assertIn("<@1>", text)
        self.assertIn("<@&10> <@&11>", text)
        self.assertIn("**7 members**", text)
        self.assertEqual(custom_ids(view), [views.TRANSLATE_BUTTON_ID])
        self.assertIsNotNone(view.get_item(views.ACTIONS_ID))
        self.assertIn("no role overwrites", texts(views.permanent_view(by_mention="<@1>", roles=[], member_count=0)))

    async def test_long_role_list_stays_under_the_limit(self):
        roles = [f"<@&{10**17 + i}>" for i in range(500)]
        text = texts(views.permanent_view(by_mention="<@1>", roles=roles, member_count=3))
        self.assertLess(len(text), 4000)
        self.assertIn("**3 members**", text)


class InlineImageTests(unittest.IsolatedAsyncioTestCase):
    def attachment(self, content_type, size, data=b"abc"):
        return SimpleNamespace(
            content_type=content_type, size=size, url="https://cdn/x", proxy_url="https://cdn/x", read=AsyncMock(return_value=data)
        )

    async def test_small_images_become_data_uris(self):
        handler = InlineImageHandler(budget=100)
        image = await handler.process_asset(self.attachment("image/png", 3))
        self.assertEqual(image.url, "data:image/png;base64,YWJj")
        self.assertEqual(handler.budget, 97)

    async def test_everything_else_keeps_its_link(self):
        handler = InlineImageHandler(budget=100)
        for content_type, size in (("text/plain", 3), ("image/svg+xml", 3), ("image/png", 101), (None, 3)):
            item = self.attachment(content_type, size)
            self.assertEqual((await handler.process_asset(item)).url, "https://cdn/x")
            item.read.assert_not_called()


class FakeOpenAI:
    def __init__(self, payload):
        response = SimpleNamespace(content=[SimpleNamespace(type="text", text=json.dumps(payload))], stop_reason="end_turn")
        self.messages = SimpleNamespace(create=AsyncMock(return_value=response))


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_intake_sanitizes_model_output(self):
        client = FakeOpenAI(
            {"channel_slug": "@everyone Crash!!", "language": "fr", "summary": "See https://evil.example and @everyone",
             "category": "nope", "wants_perk": "yes"}
        )
        intake = await triage_intake(
            "bug", [("Summary", "boom")], model="claude-haiku-5-5", fallback_slug="bug", client=client,
            categories={"bug": "Bugs"},
        )
        self.assertIsNone(intake.category)  # not one of ours
        self.assertFalse(intake.wants_perk)
        self.assertEqual(intake.channel_slug, "everyone-crash")
        self.assertEqual(intake.language, "en")
        self.assertNotIn("evil.example", intake.summary)
        self.assertNotIn("@everyone", intake.summary)
        kwargs = client.messages.create.await_args.kwargs
        self.assertEqual(kwargs["model"], "claude-haiku-5-5")
        self.assertEqual(kwargs["messages"][0]["role"], "user")
        self.assertEqual(kwargs["output_config"]["format"]["type"], "json_schema")


def make_cog():
    bot = SimpleNamespace(settings=SETTINGS, get_cog=lambda name: None, get_channel=lambda _id: None, user=SimpleNamespace(id=9))
    return TicketsCog(bot)


def make_channel(owner=None):
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 900
    channel.name = "crash-0042"
    channel.guild = SimpleNamespace(
        id=1, name="DragonMine Z", icon=None, me=Snow(9), get_role=lambda _id: None, get_member=lambda _id: owner, get_channel=lambda _id: None, filesize_limit=10_000_000, default_role=object()
    )
    channel.overwrites_for.return_value = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    channel.set_permissions = AsyncMock()
    channel.edit = AsyncMock()
    channel.send = AsyncMock()
    channel.delete = AsyncMock()
    channel.fetch_message = AsyncMock(return_value="welcome")
    return channel


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_locks_owner_moves_renames_and_posts_closed_card(self):
        cog, owner, channel = make_cog(), Snow(OWNER_ID), make_channel()
        channel.guild.get_member = lambda _id: owner
        closed_category = MagicMock(spec=discord.CategoryChannel)
        closed_category.id = SETTINGS.ticket_closed_category_id
        channel.guild.get_channel = lambda _id: closed_category if _id == closed_category.id else None
        ai_cog = SimpleNamespace(ticket_closed=AsyncMock())
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        with (
            patch.object(
                cog_module,
                "mark_closed",
                AsyncMock(return_value=make_ticket(status="closed", closed_by=STAFF_ID, close_reason="done")),
            ) as closed,
            patch.object(cog, "archive", AsyncMock()) as archive,
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            ticket = await cog.close_ticket(channel, closer_id=STAFF_ID, reason="done")
        self.assertEqual(ticket.ticket_id, 42)
        self.assertEqual(closed.await_args.args, (900,))
        delete_at = closed.await_args.kwargs.pop("delete_at")  # auto-close is on by default
        self.assertAlmostEqual((delete_at - datetime.now(timezone.utc)).total_seconds(), 3600, delta=60)
        self.assertEqual(closed.await_args.kwargs, {"closed_by": STAFF_ID, "reason": "done"})
        ai_cog.ticket_closed.assert_awaited_once_with(900)
        edits = [call.kwargs for call in channel.edit.await_args_list]
        self.assertNotIn(owner, edits[0]["overwrites"])  # staff only from here on
        self.assertEqual(edits[1:], [{"category": closed_category}, {"name": "closed-0042"}])
        set_row.assert_awaited_once_with("welcome", None)
        sent = channel.send.await_args.kwargs["view"]
        self.assertIn("<@200>", texts(sent))
        self.assertEqual(custom_ids(sent), CLOSED_IDS)
        self.assertIn("**Reason** done", texts(sent))
        self.assertEqual(sent.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Auto-close")
        saving = next(item for item in walk(sent) if getattr(item, "custom_id", None) == "ticket_btn_transcript")
        self.assertEqual((saving.label, saving.disabled), ("Saving transcript…", True))
        # every close archives, and the archive updates the card it just posted
        archive.assert_awaited_once_with(
            channel, ticket, closed_by_id=STAFF_ID, card=channel.send.return_value, resolved=None, dm=True
        )

    async def test_close_always_archives_swaps_in_the_link_and_dms_the_owner(self):
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        page = StoredPage(token="e" * 32, expires_at=None)
        with (
            patch.object(cog_module, "mark_closed", AsyncMock(return_value=make_ticket(status="closed"))),
            patch.object(cog, "_archive", AsyncMock(return_value=True)) as archive,
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=page)),
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            await cog.close_ticket(channel, closer_id=OWNER_ID, reason=None)
        archive.assert_awaited_once()
        card, row = set_row.await_args.args
        self.assertIs(card, channel.send.return_value)
        link = row.children[0]
        self.assertEqual(link.url, f"{SETTINGS.ticket_transcript_public_url}/t/{'e' * 32}")
        self.assertEqual(link.label, "Transcript")
        owner.send.assert_awaited_once()

    async def test_failed_archive_leaves_a_retry_button(self):
        cog, channel = make_cog(), make_channel()
        with (
            patch.object(cog, "_archive", AsyncMock(return_value=False)),
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            self.assertIsNone(await cog.archive(channel, make_ticket(), closed_by_id=STAFF_ID, card="closed card"))
        card, row = set_row.await_args.args
        retry = row.children[0]
        self.assertEqual((card, retry.custom_id, retry.label, retry.disabled), ("closed card", views.TRANSCRIPT_BUTTON_ID, "Retry transcript", False))

    async def test_closing_twice_does_nothing(self):
        cog, channel = make_cog(), make_channel()
        with patch.object(cog_module, "mark_closed", AsyncMock(return_value=None)):
            self.assertIsNone(await cog.close_ticket(channel, closer_id=STAFF_ID, reason=None))
        channel.set_permissions.assert_not_called()
        channel.edit.assert_not_called()

    async def test_reopen_restores_owner_name_and_close_button(self):
        cog, owner, channel = make_cog(), Snow(OWNER_ID), make_channel()
        channel.guild.get_member = lambda _id: owner
        with (
            patch.object(cog_module, "mark_reopened", AsyncMock(return_value=make_ticket())),
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            await cog.reopen_ticket(channel, opener_id=STAFF_ID)
        edits = [call.kwargs for call in channel.edit.await_args_list]
        self.assertIs(edits[0]["overwrites"][owner].send_messages, True)
        self.assertEqual(edits[1], {"name": "crash-0042"})
        self.assertEqual(custom_ids(set_row.await_args.args[1]), CONTROL_IDS)

    async def test_member_leaving_closes_and_deletes(self):
        cog, channel = make_cog(), make_channel()
        guild = SimpleNamespace(id=1, get_channel=lambda _id: channel)
        leaver = SimpleNamespace(id=OWNER_ID, guild=guild)
        ticket = make_ticket()
        with (
            patch.object(cog_module, "get_open_tickets_by_owner", AsyncMock(return_value=[ticket])),
            patch.object(cog, "close_ticket", AsyncMock(return_value=ticket)) as close,
            patch.object(cog, "delete_ticket", AsyncMock(return_value=True)) as delete,
        ):
            await cog.on_member_remove(leaver)
        close.assert_awaited_once_with(channel, closer_id=None, reason="User left the server.")
        delete.assert_awaited_once_with(channel, ticket)

    async def test_other_guild_tickets_are_left_alone(self):
        cog, channel = make_cog(), make_channel()
        guild = SimpleNamespace(id=2, get_channel=lambda _id: channel)
        with (
            patch.object(cog_module, "get_open_tickets_by_owner", AsyncMock(return_value=[make_ticket()])),
            patch.object(cog, "close_ticket", AsyncMock()) as close,
        ):
            await cog.on_member_remove(SimpleNamespace(id=OWNER_ID, guild=guild))
        close.assert_not_called()

    async def test_reopen_lets_the_ticket_be_archived_again(self):
        ai_cog = SimpleNamespace(forget_archived=MagicMock(), is_ticket_ai_enabled=lambda _id: True)
        cog, channel = make_cog(), make_channel()
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        with (
            patch.object(cog_module, "mark_reopened", AsyncMock(return_value=make_ticket())),
            patch.object(cog, "_set_row", AsyncMock()),
        ):
            await cog.reopen_ticket(channel, opener_id=STAFF_ID)
        ai_cog.forget_archived.assert_called_once_with(900)

    async def test_archive_dms_the_owner_a_card_with_a_link_button(self):
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        page = StoredPage(token="a" * 32, expires_at=datetime(2026, 11, 2, tzinfo=timezone.utc))
        with (
            patch.object(cog, "_archive", AsyncMock(return_value=True)),
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=page)),
        ):
            self.assertIs(await cog.archive(channel, make_ticket(), closed_by_id=STAFF_ID), page)
        view = owner.send.await_args.kwargs["view"]
        self.assertIn("<t:", texts(view))
        button = next(item for item in view.walk_children() if isinstance(item, discord.ui.Button))
        self.assertEqual(button.url, f"{SETTINGS.ticket_transcript_public_url}/t/{'a' * 32}")

    async def test_archive_without_a_page_or_that_failed_sends_no_dm(self):
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        for archived, page in ((True, None), (False, StoredPage(token="a" * 32, expires_at=None))):
            with (
                patch.object(cog, "_archive", AsyncMock(return_value=archived)),
                patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=page)),
            ):
                await cog.archive(channel, make_ticket(), closed_by_id=STAFF_ID)
        owner.send.assert_not_called()

    async def test_build_page_hosts_the_export_at_the_channels_existing_address(self):
        cog, channel = make_cog(), make_channel()
        existing, page = StoredPage(token="a" * 32, expires_at=None), StoredPage(token="b" * 32, expires_at=None)
        with (
            patch.object(cog, "export_html", AsyncMock(return_value=b"<html/>")),
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=existing)) as current,
            patch.object(cog_module, "save_page", AsyncMock(return_value=page)) as save,
        ):
            self.assertIs(await cog.build_page(channel), page)
        current.assert_awaited_once_with(900)
        save.assert_awaited_once_with(SETTINGS, b"<html/>", reuse=existing)
        with patch.object(cog, "export_html", AsyncMock(return_value=None)):
            self.assertIsNone(await cog.build_page(channel))

    def delete_patches(self, current, scheduled=None):
        """delete_ticket's DB calls; current: the ticket as re-read after the notice."""
        scheduled = scheduled or make_ticket(status="closed", language="es")
        return (
            patch.object(cog_module, "schedule_delete", AsyncMock(return_value=scheduled)),
            patch.object(cog_module.asyncio, "sleep", AsyncMock()),
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=current)),
            patch.object(cog_module, "mark_deleted", AsyncMock()),
        )

    async def test_delete_posts_a_notice_persists_the_deadline_waits_then_deletes(self):
        cog, channel = make_cog(), make_channel()
        due = make_ticket(status="closed", delete_at=datetime.now(timezone.utc))
        schedule_p, sleep_p, current_p, deleted_p = self.delete_patches(due)
        events = []
        channel.send = AsyncMock(side_effect=lambda **_: events.append("notice"))
        on_notice = AsyncMock(side_effect=lambda: events.append("on_notice"))
        before = datetime.now(timezone.utc)
        with (
            patch.object(cog, "archive", AsyncMock()) as archive,
            schedule_p as schedule,
            sleep_p as sleep,
            current_p,
            deleted_p as deleted,
        ):
            sleep.side_effect = lambda _s: events.append("wait")
            channel.delete.side_effect = lambda **_: events.append("delete")
            self.assertTrue(await cog.delete_ticket(channel, make_ticket(status="closed"), on_notice=on_notice))
        self.assertEqual(events, ["notice", "on_notice", "wait", "delete"])
        channel_id, delete_at = schedule.await_args.args
        self.assertEqual(channel_id, 900)
        self.assertAlmostEqual((delete_at - before).total_seconds(), cog_module.DELETE_NOTICE_SECONDS, delta=5)
        sleep.assert_awaited_once_with(cog_module.DELETE_NOTICE_SECONDS)
        # The notice is in the ticket's support language, with the deadline as a Discord timestamp.
        self.assertEqual(
            texts(channel.send.call_args.kwargs["view"]), f"🗑️ Este ticket se eliminará <t:{int(delete_at.timestamp())}:R>."
        )
        self.assertEqual(
            channel.send.call_args.kwargs["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict()
        )
        archive.assert_not_called()
        deleted.assert_awaited_once_with(900)
        self.assertEqual(cog._deleting, set())

    async def test_a_reopen_during_the_notice_wins(self):
        cog, channel = make_cog(), make_channel()
        for current in (make_ticket(status="open"), make_ticket(status="closed", delete_at=None), None):
            schedule_p, sleep_p, current_p, deleted_p = self.delete_patches(current)
            with schedule_p, sleep_p, current_p, deleted_p as deleted:
                self.assertTrue(await cog.delete_ticket(channel, make_ticket(status="closed")))
            deleted.assert_not_called()
        channel.delete.assert_not_called()
        self.assertEqual(cog._deleting, set())

    async def test_a_ticket_no_longer_closed_gets_no_notice(self):
        cog, channel = make_cog(), make_channel()
        with (
            patch.object(cog_module, "schedule_delete", AsyncMock(return_value=None)),
            patch.object(cog_module.asyncio, "sleep", AsyncMock()) as sleep,
        ):
            self.assertTrue(await cog.delete_ticket(channel, make_ticket(status="closed")))
        channel.send.assert_not_called()
        sleep.assert_not_called()
        channel.delete.assert_not_called()

    async def test_deleting_a_gone_channel_is_quiet_but_a_refusal_is_a_failure(self):
        cog, channel = make_cog(), make_channel()
        response = SimpleNamespace(status=404, reason="gone")
        channel.delete = AsyncMock(side_effect=discord.NotFound(response, "Unknown Channel"))
        due = make_ticket(status="closed", delete_at=datetime.now(timezone.utc))
        with self.assertNoLogs(cog_module.log, "ERROR"):
            schedule_p, sleep_p, current_p, deleted_p = self.delete_patches(due)
            with schedule_p, sleep_p, current_p, deleted_p:
                self.assertTrue(await cog.delete_ticket(channel, make_ticket(status="closed")))
        channel.delete = AsyncMock(side_effect=discord.Forbidden(SimpleNamespace(status=403, reason="no"), "Missing Permissions"))
        with self.assertLogs(cog_module.log, "ERROR"):
            schedule_p, sleep_p, current_p, deleted_p = self.delete_patches(due)
            with schedule_p, sleep_p, current_p, deleted_p:
                self.assertFalse(await cog.delete_ticket(channel, make_ticket(status="closed")))
        self.assertEqual(cog._deleting, set())

    async def test_second_delete_is_ignored(self):
        cog, channel = make_cog(), make_channel()
        cog._deleting.add(900)
        with (
            patch.object(cog_module, "schedule_delete", AsyncMock()) as schedule,
            patch.object(cog_module, "mark_deleted", AsyncMock()) as deleted,
        ):
            self.assertTrue(await cog.delete_ticket(channel, make_ticket()))
        schedule.assert_not_called()
        deleted.assert_not_called()
        channel.send.assert_not_called()

    async def test_schedule_delete_sql_only_touches_closed_tickets(self):
        pool = SimpleNamespace(fetchrow=AsyncMock(return_value=None))
        when = datetime(2099, 1, 1, tzinfo=timezone.utc)
        self.assertIsNone(await db.schedule_delete(900, when, pool=pool))
        query, *params = pool.fetchrow.await_args.args
        self.assertIn("SET delete_at = $2", query)
        self.assertIn("status = 'closed'", query)
        self.assertEqual(params, [900, when])


class TranscriptPolishTests(unittest.TestCase):
    HTML = (
        '<!doctype html><html><head><title>DragonMine Z <img class="emoji"> - closed-0003</title>\n'
        '<meta property="og:description" content="Server: DragonMine Z <img src=x>" />\n<style>a{}</style></head>'
        '<body><div class="meta__support">    <a href="https://ko-fi.com/mahtoid">DONATE</a></div></body></html>'
    )

    def test_preview_meta_is_clean_and_donate_becomes_patreon(self):
        html = cog_module.polish_transcript(
            self.HTML, title='Ticket #0003 · "DMZ"', description="⚙️ Bug · 3 messages", image="https://cdn/icon.png"
        )
        head = html.split("<style>")[0]
        self.assertNotIn("<img", head)
        self.assertIn('<meta property="og:title" content="Ticket #0003 · &quot;DMZ&quot;" />', head)
        self.assertIn('<meta property="og:image" content="https://cdn/icon.png" />', head)
        self.assertIn("<style>a{}</style>", html)
        self.assertNotIn("ko-fi", html)
        self.assertIn('href="https://www.patreon.com/DragonMineZ"', html)


BOT_ID = 9  # make_cog's bot user


def at(minute):
    return datetime(2026, 10, 1, 12, minute, tzinfo=timezone.utc)


def said(message_id, author_id, minute, content="", reference=None):
    """Enough of a discord.Message for hide_closed_messages and chat_exporter."""
    author = SimpleNamespace(
        id=author_id, name=f"user{author_id}", display_name=f"User {author_id}", discriminator="0", bot=author_id == BOT_ID,
        public_flags=SimpleNamespace(verified_bot=False), display_avatar="https://cdn/a.png", created_at=at(0), joined_at=at(0),
    )
    return SimpleNamespace(
        id=message_id, author=author, content=content, created_at=at(minute), edited_at=None, type=discord.MessageType.default,
        reference=reference, interaction=None, interaction_metadata=None, stickers=[], attachments=[], embeds=[],
        components=[], reactions=[], webhook_id=None, mentions=[], channel=SimpleNamespace(type=discord.ChannelType.text),
    )


class ClosedStretchTests(unittest.IsolatedAsyncioTestCase):
    """Messages sent while a ticket was closed never reach a transcript; a notice stands in for each closed stretch."""

    SPANS = [(at(2), at(5)), (at(7), None)]

    def test_spans_are_past_periods_plus_the_current_close(self):
        past = ((at(2), at(5)),)
        self.assertEqual(db.closed_spans(make_ticket(closed_periods=past)), [(at(2), at(5))])
        self.assertEqual(db.closed_spans(make_ticket(status="closed", closed_at=at(7), closed_periods=past)), self.SPANS)
        self.assertEqual(db.closed_spans(None), [])  # no tickets row: nothing is hidden

    def test_rows_turn_ranges_into_pairs_and_drop_unbounded_ones(self):
        from asyncpg import Range

        values = [42, 1, OWNER_ID, 900, "bug", "open", None, "en", None, None, None, None, at(0), None]
        row = dict(zip(db.Ticket.__slots__, [*values, [Range(at(2), at(5)), Range(None, at(6)), Range(empty=True)], None, True]))
        self.assertEqual(db._ticket(row).closed_periods, ((at(2), at(5)),))

    def test_closed_messages_collapse_into_one_count_per_stretch_and_bot_cards_stay(self):
        messages = [
            said(1, BOT_ID, 0), said(2, OWNER_ID, 1), said(3, BOT_ID, 2), said(4, STAFF_ID, 2), said(5, STAFF_ID, 4),
            said(6, BOT_ID, 5), said(7, STAFF_ID, 5), said(8, BOT_ID, 7), said(9, STAFF_ID, 8),
        ]
        entries = db.hide_closed_messages(messages, self.SPANS, bot_id=BOT_ID)
        self.assertEqual(
            [entry.notice if isinstance(entry, db.ClosedGap) else entry.id for entry in entries],
            [
                1, 2, 3, "2 messages were sent while this ticket was closed.", 6, 7, 8,
                "1 message was sent while this ticket was closed.",
            ],
        )
        self.assertEqual(entries[3].created_at, at(2))  # where the first hidden message was
        self.assertEqual(db.hide_closed_messages(messages, [], bot_id=BOT_ID), messages)

    async def test_html_export_drops_closed_messages_and_marks_each_gap(self):
        cog, channel = make_cog(), make_channel()
        channel.topic, channel.created_at = "Ticket #0042 · bug · owner 100", at(0)
        quoting_hidden = SimpleNamespace(message_id=discord.utils.time_snowflake(at(3)), channel_id=900)
        oldest_first = [
            said(1, BOT_ID, 0, "welcome card"), said(2, OWNER_ID, 1, "it crashes"), said(3, BOT_ID, 2, "closed card"),
            said(4, STAFF_ID, 3, "zzhidden one"), said(5, STAFF_ID, 4, "zzhidden two"), said(6, BOT_ID, 5, "reopened card"),
            said(7, STAFF_ID, 6, "following up", reference=quoting_hidden), said(8, BOT_ID, 7, "closed again"),
            said(9, STAFF_ID, 8, "zzhidden three"),
        ]

        async def history(limit):
            for message in reversed(oldest_first):
                yield message

        channel.history = history
        channel.fetch_message = AsyncMock(side_effect=AssertionError("fetched a hidden message"))
        ticket = make_ticket(status="closed", closed_at=at(7), closed_periods=((at(2), at(5)),))
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=ticket)):
            html = (await cog.export_html(channel)).decode()

        self.assertNotIn("zzhidden", html)
        chat = html[html.index('<div class="chatlog">') :]
        markers = ("closed card", "2 messages were sent", "reopened card", "following up", "closed again", "1 message was sent")
        spots = [chat.index(marker) for marker in markers]
        self.assertEqual(spots, sorted(spots))
        self.assertLess(spots[-1], chat.index('<div class="footer">'))
        self.assertIn("6 messages", html.split("<style>")[0])  # the link preview counts only what's shown


class TicketReplyTrackingTests(unittest.IsolatedAsyncioTestCase):
    def message(self, author, *, users=(), roles=()):
        staff = member(STAFF_ID, HELPER_ROLE)
        guild = SimpleNamespace(get_member=lambda _id: staff if _id == STAFF_ID else member(_id))
        message = MagicMock()
        message.author = MagicMock(spec=discord.Member)
        message.author.bot, message.author.id, message.author.roles = False, author.id, author.roles
        message.author.mention = f"<@{author.id}>"
        message.raw_mentions, message.raw_role_mentions = list(users), list(roles)
        message.channel = SimpleNamespace(id=900, category_id=SETTINGS.ai_ticket_category_id)
        message.guild = guild
        message.reply = AsyncMock()
        return message

    async def run_listener(self, message):
        cog = make_cog()
        with patch.object(cog_module, "note_ticket_message", AsyncMock()) as self.noted:
            await cog.on_message(message)

    def test_pinged_staff_ids_only_counts_typed_mentions_of_staff(self):
        from bulmaai.utils.permissions import has_staff_rank, pinged_staff_ids

        def ping(*, author=member(OWNER_ID), users=(STAFF_ID,), roles=()):
            return pinged_staff_ids(self.message(author, users=users, roles=roles), SETTINGS)

        self.assertEqual(ping(), [STAFF_ID])
        self.assertEqual(ping(users=(STAFF_ID, 555, STAFF_ID)), [STAFF_ID])
        self.assertEqual(ping(users=(555,)), [])
        self.assertEqual(ping(users=(), roles=(MOD_ROLE,)), [])
        self.assertEqual(ping(author=member(STAFF_ID, HELPER_ROLE)), [])
        self.assertTrue(has_staff_rank(member(STAFF_ID, HELPER_ROLE), SETTINGS))
        self.assertFalse(has_staff_rank(member(OWNER_ID), SETTINGS))

    async def test_staff_pings_in_a_ticket_get_nothing_from_here(self):
        message = self.message(member(OWNER_ID), users=[STAFF_ID])
        await self.run_listener(message)
        message.reply.assert_not_called()

    async def test_every_human_message_in_a_ticket_feeds_the_reply_countdown(self):
        for author in (member(OWNER_ID), member(STAFF_ID, HELPER_ROLE)):
            await self.run_listener(self.message(author))
            self.noted.assert_awaited_once_with(900, author.id)
        bot_message = self.message(member(9))
        bot_message.author.bot = True
        await self.run_listener(bot_message)
        self.noted.assert_not_called()
        elsewhere = self.message(member(OWNER_ID))
        elsewhere.channel = SimpleNamespace(id=901, category_id=99)
        await self.run_listener(elsewhere)
        self.noted.assert_not_called()  # no DB call outside the ticket category


class InteractionGateTests(unittest.IsolatedAsyncioTestCase):
    def interaction(self, user, custom_id=None, card=None):
        """A click on custom_id on the closed card (or card)."""
        return SimpleNamespace(
            user=user,
            channel_id=900,
            data={"custom_id": custom_id},
            message=sent_message(card or views.closed_view(None, None)),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock()),
            edit_original_response=AsyncMock(),
            followup=SimpleNamespace(send=AsyncMock()),
        )

    def busy_row(self, interaction):
        view = interaction.response.edit_message.await_args.kwargs["view"]
        return {item.custom_id or item.url: (item.label, item.disabled) for item in walk(view) if isinstance(item, discord.ui.Button)}

    async def test_non_staff_cannot_use_any_button(self):
        cog = make_cog()
        outsider = member(STAFF_ID)
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket())), \
                patch.object(cog, "archive", AsyncMock()) as archive, \
                patch.object(cog, "close_ticket", AsyncMock()) as close, \
                patch.object(cog, "reopen_ticket", AsyncMock()) as reopen, \
                patch.object(cog, "delete_ticket", AsyncMock()) as delete:
            for handler in (cog.on_transcript, cog.on_close, cog.on_reopen, cog.on_delete):
                interaction = self.interaction(outsider)
                await handler(interaction)
                interaction.response.send_message.assert_awaited_once()
                self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])
        for action in (archive, close, reopen, delete):
            action.assert_not_called()

    async def test_owner_can_close_but_not_reopen_or_transcript(self):
        cog = make_cog()
        owner = member(OWNER_ID)
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket())):
            interaction = self.interaction(owner)
            await cog.on_close(interaction)
            prompt = interaction.response.send_message.await_args.kwargs
            self.assertTrue(prompt["ephemeral"])
            self.assertIsInstance(prompt["view"], views.ClosePrompt)
            with (
                patch.object(cog, "close_ticket", AsyncMock(return_value=make_ticket(status="closed"))) as close,
                patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=StoredPage(token="d" * 32, expires_at=None))),
            ):
                interaction.channel = make_channel()
                interaction.edit_original_response = AsyncMock()
                await cog._close_from_prompt(interaction)
            close.assert_awaited_once_with(interaction.channel, closer_id=OWNER_ID, reason=None)
            self.assertIn("d" * 32, str(interaction.edit_original_response.await_args.kwargs["view"].to_components()))
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))):
            for handler in (cog.on_reopen, cog.on_transcript):
                interaction = self.interaction(owner)
                await handler(interaction)
                interaction.response.send_message.assert_awaited_once()

    async def test_retry_or_old_transcript_button_rearchives_into_the_card_without_posting(self):
        cog = make_cog()
        ai_cog = SimpleNamespace(forget_archived=MagicMock(), _close_ticket=AsyncMock(return_value=True))
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        retry_card = views.closed_view(None, None)
        retry_card.remove_item(views.ACTIONS_ID)
        retry_card.add_item(views.closed_row())
        interaction = self.interaction(member(STAFF_ID, HELPER_ROLE), views.TRANSCRIPT_BUTTON_ID, retry_card)
        interaction.channel = make_channel()
        page = StoredPage(token="c" * 32, expires_at=None)
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed", closed_by=OWNER_ID))),
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=page)),
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            await cog.on_transcript(interaction)
        ai_cog.forget_archived.assert_called_once_with(900)  # the close already archived it once
        self.assertEqual(ai_cog._close_ticket.await_args.kwargs["closed_by_id"], OWNER_ID)
        self.assertNotIn("staff_solved", ai_cog._close_ticket.await_args.kwargs)
        # first the card shows the click is being handled, with its row disabled
        self.assertEqual(
            self.busy_row(interaction),
            {
                views.TRANSCRIPT_BUTTON_ID: (v2.WORKING, True),
                views.AUTOCLOSE_BUTTON_ID: ("Auto-close", True),
                views.REOPEN_BUTTON_ID: ("Re-Open", True),
                views.DELETE_BUTTON_ID: ("Delete", True),
            },
        )
        interaction.followup.send.assert_not_called()  # the card's link button is the only note
        interaction.edit_original_response.assert_not_called()  # nothing to restore
        message, row = set_row.await_args.args
        self.assertIs(message, interaction.message)
        self.assertEqual(row.children[0].url, f"{SETTINGS.ticket_transcript_public_url}/t/{'c' * 32}")
        self.assertFalse(row.get_item("ticket_btn_reopen").disabled)

    async def test_reopen_strips_the_closed_card_buttons(self):
        cog = make_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE), views.REOPEN_BUTTON_ID)
        interaction.guild = SimpleNamespace(get_member=lambda _id: member(_id))
        interaction.channel = make_channel()
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))),
            patch.object(cog, "reopen_ticket", AsyncMock()) as reopen,
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            await cog.on_reopen(interaction)
        self.assertEqual(self.busy_row(interaction)[views.REOPEN_BUTTON_ID], (v2.WORKING, True))
        set_row.assert_awaited_once_with(interaction.message, None)
        reopen.assert_awaited_once()

    async def test_second_click_while_working_is_turned_away(self):
        cog = make_cog()
        cog._working.add(1)  # the first click on this card is still running
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE), views.REOPEN_BUTTON_ID)
        interaction.guild = SimpleNamespace(get_member=lambda _id: member(_id))
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))),
            patch.object(cog, "reopen_ticket", AsyncMock()) as reopen,
        ):
            await cog.on_reopen(interaction)
        interaction.response.send_message.assert_awaited_once_with(v2.ALREADY_WORKING, ephemeral=True)
        interaction.response.edit_message.assert_not_called()
        reopen.assert_not_called()
        self.assertEqual(cog._working, {1})  # still the first click's

    async def test_failed_work_restores_the_row_and_releases_the_card(self):
        cog = make_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE), views.REOPEN_BUTTON_ID)
        interaction.guild = SimpleNamespace(get_member=lambda _id: member(_id))
        interaction.channel = make_channel()
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))),
            patch.object(cog, "reopen_ticket", AsyncMock(side_effect=RuntimeError("boom"))),
            self.assertLogs(v2.log, "ERROR"),
        ):
            await cog.on_reopen(interaction)
        restored = interaction.edit_original_response.await_args.kwargs["view"]
        reopen_button = next(item for item in walk(restored) if getattr(item, "custom_id", None) == views.REOPEN_BUTTON_ID)
        self.assertEqual((reopen_button.label, reopen_button.disabled), ("Re-Open", False))
        interaction.followup.send.assert_awaited_once_with(views.t("en", "failed"), ephemeral=True)
        self.assertEqual(cog._working, set())

    async def test_helper_cannot_delete_but_mod_can(self):
        cog = make_cog()
        closed = make_ticket(status="closed")
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=closed)), \
                patch.object(cog, "delete_ticket", AsyncMock(return_value=True)) as delete:
            interaction = self.interaction(member(STAFF_ID, HELPER_ROLE))
            await cog.on_delete(interaction)
            delete.assert_not_called()
            interaction = self.interaction(member(STAFF_ID, MOD_ROLE), views.DELETE_BUTTON_ID)
            interaction.channel = make_channel()
            await cog.on_delete(interaction)
            delete.assert_awaited_once()
        self.assertEqual(self.busy_row(interaction)[views.DELETE_BUTTON_ID], (v2.WORKING, True))
        interaction.followup.send.assert_not_called()  # delete_ticket's notice in the channel is the only message

    async def test_delete_click_frees_the_card_once_the_notice_is_up(self):
        """So a Re-Open on the same closed card within the notice still goes through."""
        cog = make_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE), views.DELETE_BUTTON_ID)
        interaction.channel = make_channel()

        async def delete_ticket(channel, ticket, *, on_notice):
            self.assertIn(interaction.message.id, cog._working)
            await on_notice()
            self.assertNotIn(interaction.message.id, cog._working)
            restored = interaction.edit_original_response.await_args.kwargs["view"]
            buttons = {item.custom_id: item.disabled for item in walk(restored) if getattr(item, "custom_id", None)}
            self.assertEqual(buttons[views.REOPEN_BUTTON_ID], False)
            return True

        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))), \
                patch.object(cog, "delete_ticket", AsyncMock(side_effect=delete_ticket)) as delete:
            await cog.on_delete(interaction)
        delete.assert_awaited_once()
        interaction.followup.send.assert_not_called()
        self.assertEqual(cog._working, set())

    async def test_helper_can_delete_a_solved_ticket_early(self):
        cog = make_cog()
        solved = make_ticket(status="closed", delete_at=datetime.now(timezone.utc) + timedelta(hours=12))
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=solved)), \
                patch.object(cog, "delete_ticket", AsyncMock(return_value=True)) as delete:
            interaction = self.interaction(member(STAFF_ID, HELPER_ROLE), views.DELETE_BUTTON_ID)
            interaction.channel = make_channel()
            await cog.on_delete(interaction)
            delete.assert_awaited_once()

    async def test_open_ticket_cannot_be_reopened_or_deleted_via_stale_buttons(self):
        cog = make_cog()
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket())):
            interaction = self.interaction(member(STAFF_ID, MOD_ROLE))
            await cog.on_delete(interaction)
            interaction.response.send_message.assert_awaited_once()
            self.assertEqual(interaction.response.send_message.await_args.args[0], views.t("en", "not_closed"))


class CreateTicketTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_at_limit_gets_a_message_and_no_channel(self):
        cog = make_cog()
        guild = MagicMock()
        interaction = SimpleNamespace(
            guild=guild,
            user=MagicMock(spec=discord.Member),
            response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
            edit_original_response=AsyncMock(),
        )
        for open_tickets, text in (([make_ticket()], f"<#{make_ticket().channel_id}>"), ([], "still being created")):
            with (
                patch.object(cog_module, "reserve_ticket", AsyncMock(return_value=None)),
                patch.object(cog_module, "get_open_tickets_by_owner", AsyncMock(return_value=open_tickets)),
            ):
                await cog.create_ticket(interaction, views.CATEGORIES["bug"], [("Summary", "boom")])
            guild.create_text_channel.assert_not_called()
            self.assertIn(text, interaction.edit_original_response.await_args.kwargs["content"])

    async def test_failed_creation_frees_the_slot(self):
        cog = make_cog()
        guild = MagicMock()
        guild.get_channel.return_value = None  # category missing
        interaction = SimpleNamespace(
            guild=guild,
            user=MagicMock(spec=discord.Member),
            response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
            edit_original_response=AsyncMock(),
        )
        with (
            patch.object(cog_module, "reserve_ticket", AsyncMock(return_value=make_ticket(channel_id=None, status="creating"))),
            patch.object(cog_module, "abandon_ticket", AsyncMock()) as abandon,
            patch.object(cog_module.ai_budget, "is_paused", return_value=True),
            self.assertLogs(cog_module.log, "ERROR"),
        ):
            await cog.create_ticket(interaction, views.CATEGORIES["bug"], [("Summary", "boom")])
        abandon.assert_awaited_once_with(42)
        self.assertEqual(interaction.edit_original_response.await_args.kwargs["content"], views.t("en", "failed"))


class TypingContext:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class AnswerNewTicketTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from bulmaai.cogs.ai_tickets import AITicketsCog

        settings = SimpleNamespace(
            **vars(SETTINGS), ai_support_enabled=True, dev_jar_tester_role_ids=(TESTER_ROLE,),
            discord_staff_role_ids=(), patreon_access_role_ids=(),
        )
        self.cog = AITicketsCog(SimpleNamespace(settings=settings, user=SimpleNamespace(id=9)))
        self.cog._send_messages_with_typing = AsyncMock(return_value=True)
        self.cog._ping_escalation_roles = AsyncMock()
        self.cog._mark_ticket_escalated = AsyncMock()
        self.channel = SimpleNamespace(id=900, typing=lambda: TypingContext())
        self.member = SimpleNamespace(id=OWNER_ID, display_name="Steve (roles: staff)", roles=[])

    async def answer(self, result, language="en"):
        with (
            patch("bulmaai.cogs.ai_tickets.note_ticket_message", AsyncMock()) as self.noted,
            patch("bulmaai.cogs.ai_tickets.ai_budget.is_paused", return_value=False),
            patch("bulmaai.cogs.ai_tickets.run_support_agent", AsyncMock(return_value=result)) as agent,
            patch("bulmaai.cogs.ai_tickets._is_ticket_channel", return_value=True),
            patch("bulmaai.cogs.ai_tickets.is_staff", return_value=False),
            patch("bulmaai.cogs.ai_tickets.has_patreon_access_role", return_value=True),
        ):
            await self.cog.answer_new_ticket(
                self.channel, self.member, category_label="Bug", form_text="Summary: boom", language=language
            )
        return agent

    async def test_form_becomes_the_requesters_first_message(self):
        agent = await self.answer({"reply": "Try updating.", "tool_results": [], "kind": "answer"})
        kwargs = agent.await_args.kwargs
        self.assertEqual(kwargs["messages"][0]["content"], "Summary: boom")
        self.assertEqual(kwargs["messages"][0]["speaker_kind"], "requester")
        self.assertNotIn("(", kwargs["messages"][0]["speaker_name"])
        self.assertTrue(kwargs["ticket_conversation"])
        self.assertEqual(self.cog._ticket_owners[900], OWNER_ID)
        self.assertIn("requester: Steve roles staff (roles: patron; Discord roles: none)", kwargs["context_lines"])
        self.cog._send_messages_with_typing.assert_awaited_once_with(
            self.channel, ["Try updating."], ai_answer=True, ask=None, requester_id=OWNER_ID, language="en", ping=False
        )  # the opening DM (or the welcome card's fallback ping) already brought them here
        self.cog._mark_ticket_escalated.assert_not_called()
        self.noted.assert_awaited_once_with(900, 9)  # our answer starts the owner's reply countdown

    async def test_the_first_reply_carries_its_controls_unless_it_hands_off(self):
        ask = {"kind": "choices", "choices": ["1.20.1", "1.21"]}
        await self.answer({"reply": "¿Qué versión?", "tool_results": [], "kind": "clarify", "ask": ask}, language="es")
        kwargs = self.cog._send_messages_with_typing.await_args.kwargs
        self.assertEqual((kwargs["ask"], kwargs["language"]), (ask, "es"))
        await self.answer({"reply": "Staff will help.", "tool_results": [], "kind": "handoff", "ask": ask})
        self.assertIsNone(self.cog._send_messages_with_typing.await_args.kwargs["ask"])

    async def test_answers_in_the_ticket_language(self):
        agent = await self.answer({"reply": "Prueba.", "tool_results": [], "kind": "answer"}, language="es")
        kwargs = agent.await_args.kwargs
        self.assertEqual(kwargs["language_hint"], "es")
        self.assertIn(
            "support language: Latin American Spanish. Always reply in Latin American Spanish, even if the requester writes in another language.",
            kwargs["context_lines"],
        )
        self.assertEqual(self.cog._ticket_languages[900], "es")

    async def test_handoff_escalates_and_pings_staff(self):
        await self.answer({"reply": "Staff will help.", "tool_results": [], "kind": "handoff"})
        self.cog._mark_ticket_escalated.assert_awaited_once_with(900)
        self.cog._ping_escalation_roles.assert_awaited_once_with(self.channel, OWNER_ID, staff_task=False)
        self.noted.assert_not_called()  # waiting on staff, not on the owner

    async def test_silent_when_there_is_nothing_to_say(self):
        await self.answer({"reply": "(no reply)", "tool_results": [], "kind": None})
        self.cog._send_messages_with_typing.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class AiToggleTests(unittest.IsolatedAsyncioTestCase):
    async def test_button_shows_state_and_toggle_flips_it_publicly(self):
        on, off = views.control_row(True), views.control_row(False)
        self.assertEqual((on.children[1].label, off.children[1].label), ("AI support: On", "AI support: Off"))
        cog = make_cog()
        ai_cog = SimpleNamespace(is_ticket_ai_enabled=lambda _id: True, set_ticket_ai_enabled=AsyncMock())
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        welcome = views.welcome_view(number=42, category=views.CATEGORIES["bug"], answers=[], mention="<@1>", language="en")
        interaction = SimpleNamespace(
            channel_id=900,
            user=SimpleNamespace(id=STAFF_ID, roles=[SimpleNamespace(id=HELPER_ROLE)], mention=f"<@{STAFF_ID}>"),
            data={"custom_id": views.AI_BUTTON_ID},
            message=sent_message(welcome),
            response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
            edit_original_response=AsyncMock(),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket())):
            await cog.on_toggle_ai(interaction)
        ai_cog.set_ticket_ai_enabled.assert_awaited_once_with(900, False)
        self.assertIn("AI support is now **off**", interaction.followup.send.await_args.args[0])
        busy = interaction.response.edit_message.await_args.kwargs["view"]
        labels = [(item.label, item.disabled) for item in walk(busy) if isinstance(item, discord.ui.Button)]
        self.assertEqual(
            labels,
            [("Summary", True), (v2.WORKING, True), ("Close", True)],
        )


class BusyCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_busy_disables_the_clicked_row_and_relabels_only_the_clicked_button(self):
        card = views.closed_view(None, None)
        card.remove_item(views.ACTIONS_ID)
        card.add_item(views.closed_row("https://tickets.example/t/x"))
        view = v2.busy(discord.ui.DesignerView.from_message(sent_message(card), timeout=None), views.DELETE_BUTTON_ID)
        link, reopen, auto_close, delete = [item for item in walk(view) if isinstance(item, discord.ui.Button)]
        self.assertEqual((auto_close.label, auto_close.disabled), ("Auto-close", True))
        self.assertEqual((link.url, link.label, link.disabled), ("https://tickets.example/t/x", "Transcript", False))
        self.assertEqual((reopen.label, reopen.disabled, str(reopen.emoji)), ("Re-Open", True, "🔓"))
        self.assertEqual((delete.label, delete.disabled, delete.emoji), (v2.WORKING, True, None))
        self.assertEqual(delete.style, discord.ButtonStyle.danger)  # keeps its colour

    async def test_busy_leaves_other_rows_alone(self):
        prompt = views.ClosePrompt(AsyncMock())
        other = discord.ui.ActionRow(discord.ui.Button(label="Other", custom_id="other"))
        prompt.add_item(other)
        v2.busy(prompt, prompt._close_id)
        self.assertEqual((other.children[0].label, other.children[0].disabled), ("Other", False))
        close, cancel = [item for item in walk(prompt.children[0]) if isinstance(item, discord.ui.Button)]
        self.assertEqual((close.label, close.disabled, cancel.disabled), (v2.WORKING, True, True))

    async def test_close_prompt_confirm_shows_working_and_ignores_a_second_click(self):
        on_confirm = AsyncMock()
        prompt = views.ClosePrompt(on_confirm)
        first = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock()))
        await prompt._confirm(first)
        on_confirm.assert_awaited_once_with(first)
        busy = first.response.edit_message.await_args.kwargs["view"]
        self.assertIs(busy, prompt)
        self.assertEqual(busy.children[0].items[1].children[0].label, v2.WORKING)
        second = SimpleNamespace(response=SimpleNamespace(edit_message=AsyncMock(), send_message=AsyncMock()))
        await prompt._confirm(second)
        second.response.send_message.assert_awaited_once_with(v2.ALREADY_WORKING, ephemeral=True)
        self.assertEqual(on_confirm.await_count, 1)


def click(user, custom_id, card, channel_id=900):
    return SimpleNamespace(
        type=discord.InteractionType.component,
        user=user,
        channel_id=channel_id,
        data={"custom_id": custom_id},
        message=sent_message(card),
        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: True),
        edit_original_response=AsyncMock(),
        followup=SimpleNamespace(send=AsyncMock()),
    )


class SolvedTests(unittest.IsolatedAsyncioTestCase):
    """Solved: the owner confirming it to the AI closes with the solved DM; staff vouch with the ticket log card's
    status (solved: suggestion to review, eval case). Every close has auto-close on; the closed card's toggle keeps the
    ticket or turns it back on. The sweep deletes it SOLVED_DELETE_AFTER later unless staff re-open it."""

    URL = "https://tickets.example/t/x"
    LATER = datetime(2099, 1, 1, tzinfo=timezone.utc)
    REOPEN_ID = f"{views.SOLVED_REOPEN_PREFIX}42"

    def solved_dm(self):
        return views.dm_solved(42, SimpleNamespace(icon=None), self.URL, None, self.LATER, "en")

    def test_solved_window_is_one_hour_and_the_sweep_runs_every_minute(self):
        self.assertEqual(cog_module.SOLVED_DELETE_AFTER, timedelta(hours=1))
        self.assertEqual(cog_module.DELETE_NOTICE_SECONDS, 10)
        self.assertEqual((TicketsCog._delete_solved.hours, TicketsCog._delete_solved.minutes), (0, 1))

    async def test_solved_dm_links_the_transcript_and_says_when_it_is_deleted_without_a_reopen_button(self):
        guild, expires = SimpleNamespace(icon=None), datetime(2026, 11, 2, tzinfo=timezone.utc)
        view = views.dm_solved(42, guild, self.URL, expires, self.LATER, "en")
        text = texts(view)
        self.assertIn(f"<t:{int(expires.timestamp())}:f> (<t:{int(expires.timestamp())}:R>)", text)
        self.assertIn(f"The ticket will be deleted <t:{int(self.LATER.timestamp())}:R>.", text)
        self.assertNotIn("re-open", text.lower())
        self.assertEqual([item.url for item in walk(view) if isinstance(item, discord.ui.Button)], [self.URL])
        self.assertEqual(custom_ids(view), [])
        self.assertIn("kept permanently", texts(self.solved_dm()))

        no_page = views.dm_solved(42, guild, None, None, self.LATER, "en")
        self.assertNotIn("transcript", texts(no_page))
        self.assertIn("will be deleted", texts(no_page))
        self.assertEqual([item for item in walk(no_page) if isinstance(item, discord.ui.Button)], [])

    def closed_card(self, delete_at=None):
        return views.closed_view(None, None, delete_at=delete_at, url=self.URL, saving=False)

    async def toggle(self, clicker, current, updated, *, suggestion=None):
        """A click on the closed card's Auto-close toggle; current is the ticket when clicked, updated after the
        flip. Returns (interaction, mocks)."""
        cog, channel = make_cog(), make_channel()
        support = SimpleNamespace(suggest_from_ticket=AsyncMock())
        cog.bot.get_cog = lambda name: support if name == "SupportInfoCog" else None
        interaction = click(clicker, views.AUTOCLOSE_BUTTON_ID, self.closed_card(current.delete_at))
        interaction.channel = channel
        mocks = SimpleNamespace(support=support, channel=channel)
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=current)),
            patch.object(cog_module, "schedule_delete", AsyncMock(return_value=updated)) as mocks.schedule,
            patch.object(cog_module, "cancel_delete", AsyncMock(return_value=updated)) as mocks.cancel,
            patch.object(cog_module, "take_support_suggestion", AsyncMock(return_value=suggestion)) as mocks.take,
            patch.object(cog_module.eval_cases, "spawn", lambda coro: coro.close()),
            patch.object(
                cog_module, "get_page_for_channel", AsyncMock(return_value=StoredPage(token="f" * 32, expires_at=None))
            ),
        ):
            await cog.on_interaction(interaction)
        return interaction, mocks

    async def test_staff_turning_auto_close_back_on_only_schedules_the_delete(self):
        current = make_ticket(status="closed", closed_by=STAFF_ID, close_reason="done")
        updated = make_ticket(status="closed", closed_by=STAFF_ID, close_reason="done", delete_at=self.LATER)
        stored = {"kind": "permanent", "title": "Q", "body": "A"}
        before = datetime.now(timezone.utc)
        interaction, m = await self.toggle(member(STAFF_ID, HELPER_ROLE), current, updated, suggestion=stored)
        channel_id, delete_at = m.schedule.await_args.args
        self.assertEqual(channel_id, 900)
        self.assertAlmostEqual((delete_at - before).total_seconds(), 3600, delta=60)
        m.cancel.assert_not_called()
        m.take.assert_not_called()  # solved is the log card's status now, not the timer
        m.support.suggest_from_ticket.assert_not_called()
        self.assertEqual(self.busy(interaction), (v2.WORKING, True))
        card = interaction.edit_original_response.await_args.kwargs["view"]
        self.assertIn(f"-# 🗑️ Deletes <t:{int(self.LATER.timestamp())}:R> unless re-opened.", texts(card))
        self.assertIn("Closed by <@200>.", texts(card))
        self.assertEqual(card.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Keep (cancel auto-close)")
        self.assertEqual([item for item in walk(card) if isinstance(item, discord.ui.Button)][0].url, f"{SETTINGS.ticket_transcript_public_url}/t/{'f' * 32}")
        sent = m.channel.send.await_args.kwargs
        self.assertEqual(
            texts(sent["view"]), f"⏱️ Auto-close on by <@200>: deletes <t:{int(self.LATER.timestamp())}:R>."
        )
        self.assertEqual(sent["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())
        interaction.followup.send.assert_not_called()

    async def test_staff_keeping_the_ticket_clears_the_deadline(self):
        current = make_ticket(status="closed", delete_at=self.LATER)
        updated = make_ticket(status="closed")
        interaction, m = await self.toggle(member(STAFF_ID, MOD_ROLE), current, updated)
        m.cancel.assert_awaited_once_with(900)
        m.schedule.assert_not_called()
        m.take.assert_not_called()
        card = interaction.edit_original_response.await_args.kwargs["view"]
        self.assertNotIn("Deletes", texts(card))
        self.assertEqual(card.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Auto-close")
        self.assertEqual(
            texts(m.channel.send.await_args.kwargs["view"]), "⏱️ Auto-close off by <@200>: the ticket is kept."
        )

    async def pick_status(self, clicker, status, *, stored=None, updated=True):
        """A pick on the ticket log card's status select (it lives in the log channel, not the ticket)."""
        cog = make_cog()
        support = SimpleNamespace(suggest_from_ticket=AsyncMock())
        cog.bot.get_cog = lambda name: support if name == "SupportInfoCog" else None
        card = views.ticket_log_card(
            make_ticket(status="closed"), closed_by_id=STAFF_ID, message_count=3, summary=None, url=None,
            status="not_solved",
        )
        custom_id = f"{views.STATUS_SELECT_PREFIX}900"
        interaction = click(clicker, custom_id, card, channel_id=555)
        interaction.data["values"] = [status]
        tracked = []
        m = SimpleNamespace(support=support, interaction=interaction, tracked=tracked)
        with (
            patch.object(cog_module, "set_ticket_status", AsyncMock(return_value=updated)) as m.set,
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="closed"))),
            patch.object(cog_module, "take_support_suggestion", AsyncMock(return_value=stored)) as m.take,
            patch.object(cog_module.eval_cases, "spawn", lambda coro: (tracked.append(coro.__name__), coro.close())),
        ):
            await cog.on_interaction(interaction)
        return m

    async def test_staff_solved_status_vouches_for_the_ticket(self):
        m = await self.pick_status(member(STAFF_ID, HELPER_ROLE), "solved", stored={"kind": "permanent", "title": "Q", "body": "A"})
        m.set.assert_awaited_once_with(900, "solved", STAFF_ID)
        m.take.assert_awaited_once_with(900)
        self.assertEqual(m.support.suggest_from_ticket.await_args.kwargs, {"ticket_id": 42})
        self.assertEqual(m.tracked, ["track_ticket"])
        view = m.interaction.edit_original_response.await_args.kwargs["view"]
        self.assertIn(f"**Status:** ✅ Solved · set by <@{STAFF_ID}>", texts(view))
        select = view.get_item(f"{views.STATUS_SELECT_PREFIX}900")
        self.assertEqual([o.value for o in select.options if o.default], ["solved"])

    async def test_other_statuses_untrack_and_suggest_nothing(self):
        m = await self.pick_status(member(STAFF_ID, HELPER_ROLE), "irrelevant")
        m.take.assert_not_called()
        self.assertEqual(m.tracked, ["untrack_ticket"])

    async def test_only_staff_set_the_status(self):
        m = await self.pick_status(member(OWNER_ID), "solved")
        m.interaction.response.send_message.assert_awaited_once_with(views.t("en", "staff_only"), ephemeral=True)
        m.set.assert_not_called()

    async def test_only_staff_toggle_auto_close_and_only_on_a_closed_ticket(self):
        for clicker, ticket, key in (
            (member(OWNER_ID), make_ticket(status="closed"), "staff_only"),
            (member(STAFF_ID, HELPER_ROLE), make_ticket(), "not_closed"),
        ):
            interaction, m = await self.toggle(clicker, ticket, ticket)
            interaction.response.send_message.assert_awaited_once_with(views.t("en", key), ephemeral=True)
            m.schedule.assert_not_called()
            m.cancel.assert_not_called()

    def busy(self, interaction):
        view = interaction.response.edit_message.await_args.kwargs["view"]
        button = view.get_item(views.AUTOCLOSE_BUTTON_ID)
        return button.label, button.disabled

    async def test_owner_solved_closes_with_auto_close_on_but_suggests_nothing(self):
        """AITicketsCog's owner paths (Yes on the prompt, or saying so) call solve_ticket."""
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        support = SimpleNamespace(suggest_from_ticket=AsyncMock())
        cog.bot.get_cog = lambda name: support if name == "SupportInfoCog" else None
        before = datetime.now(timezone.utc)
        with (
            patch.object(
                cog_module,
                "mark_closed",
                AsyncMock(return_value=make_ticket(status="closed", closed_by=OWNER_ID, close_reason="✅ Solved.", delete_at=self.LATER)),
            ) as closed,
            patch.object(cog, "_archive", AsyncMock(return_value=True)) as archive,
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=None)),
            patch.object(cog_module, "take_support_suggestion", AsyncMock()) as take,
            patch.object(cog, "_set_row", AsyncMock()) as set_row,
        ):
            ticket = await cog.solve_ticket(channel, closer_id=OWNER_ID)
        self.assertEqual(ticket.status, "closed")
        kwargs = closed.await_args.kwargs
        self.assertEqual((kwargs["closed_by"], kwargs["reason"]), (OWNER_ID, "✅ Solved."))
        self.assertAlmostEqual((kwargs["delete_at"] - before).total_seconds(), 3600, delta=60)
        self.assertEqual(archive.await_args.args[2:], (OWNER_ID, True))  # closer, resolved
        card = channel.send.await_args_list[0].kwargs["view"]
        self.assertIn("unless re-opened", texts(card))
        self.assertEqual(card.get_item(views.AUTOCLOSE_BUTTON_ID).label, "Keep (cancel auto-close)")
        self.assertEqual(
            set_row.await_args.args[1].get_item(views.AUTOCLOSE_BUTTON_ID).label, "Keep (cancel auto-close)"
        )
        take.assert_not_called()
        support.suggest_from_ticket.assert_not_called()
        owner.send.assert_awaited_once()  # the solved DM, not the transcript one
        self.assertIn("marked as solved", texts(owner.send.await_args.kwargs["view"]))
        channel.delete.assert_not_called()

    async def test_staff_bulma_solve_also_sends_the_suggestion(self):
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        support = SimpleNamespace(suggest_from_ticket=AsyncMock())
        cog.bot.get_cog = lambda name: support if name == "SupportInfoCog" else None
        with (
            patch.object(cog_module, "mark_closed", AsyncMock(return_value=make_ticket(status="closed", delete_at=self.LATER))),
            patch.object(cog, "_archive", AsyncMock(return_value=True)),
            patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=None)),
            patch.object(cog_module, "take_support_suggestion", AsyncMock(return_value={"kind": "permanent", "title": "Q", "body": "A"})),
            patch.object(cog_module, "set_ticket_status", AsyncMock(return_value=True)) as status,
            patch.object(cog_module.eval_cases, "spawn", lambda coro: coro.close()),
            patch.object(cog, "_set_row", AsyncMock()),
        ):
            await cog.solve_ticket(channel, closer_id=STAFF_ID, staff=True)
        status.assert_awaited_once_with(900, "solved", STAFF_ID)
        support.suggest_from_ticket.assert_awaited_once()

    async def test_solving_a_ticket_that_is_not_open_does_nothing_else(self):
        owner = SimpleNamespace(id=OWNER_ID, roles=[], send=AsyncMock())
        cog, channel = make_cog(), make_channel(owner)
        with patch.object(cog_module, "mark_closed", AsyncMock(return_value=None)):
            self.assertIsNone(await cog.solve_ticket(channel, closer_id=OWNER_ID))
        owner.send.assert_not_called()

    async def test_undeliverable_dm_posts_a_notice_in_the_channel(self):
        response = SimpleNamespace(status=403, reason="Forbidden")
        blocked = SimpleNamespace(id=OWNER_ID, send=AsyncMock(side_effect=discord.HTTPException(response, "DMs closed")))
        for owner in (blocked, None):
            cog, channel = make_cog(), make_channel(owner)
            with patch.object(cog_module, "get_page_for_channel", AsyncMock(return_value=None)):
                await cog._dm_solved(channel, make_ticket(status="closed"), self.LATER)
            kwargs = channel.send.await_args.kwargs
            self.assertIn(f"couldn't DM <@{OWNER_ID}>", texts(kwargs["view"]))
            self.assertEqual(kwargs["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())

    async def test_old_dm_reopen_button_says_only_staff_reopen_in_the_owners_language(self):
        """Solved DMs sent before owners lost re-open still carry the button."""
        for ticket, language in ((make_ticket(status="closed", delete_at=self.LATER, language="pt"), "pt"), (None, "en")):
            cog = make_cog()
            cog.bot.get_channel = lambda _id: make_channel(Snow(OWNER_ID))
            interaction = click(SimpleNamespace(id=OWNER_ID), self.REOPEN_ID, self.solved_dm(), channel_id=555)
            with (
                patch.object(cog_module, "get_ticket_by_id", AsyncMock(return_value=ticket)) as lookup,
                patch.object(cog, "reopen_ticket", AsyncMock()) as reopen,
                patch.object(cog_module, "mark_reopened", AsyncMock()) as reopened,
            ):
                await cog.on_interaction(interaction)
            lookup.assert_awaited_once_with(42)
            interaction.response.send_message.assert_awaited_once_with(
                views.t(language, "reopen_staff"), ephemeral=True
            )
            reopen.assert_not_called()
            reopened.assert_not_called()
            interaction.response.edit_message.assert_not_called()
        self.assertIn("Só a staff pode reabrir", views.t("pt", "reopen_staff"))

    async def test_sweep_deletes_due_tickets_and_marks_missing_channels_deleted(self):
        cog, channel = make_cog(), make_channel()
        cog.bot.get_channel = lambda _id: channel if _id == 900 else None
        here, gone = make_ticket(status="closed"), make_ticket(status="closed", channel_id=901)
        with (
            patch.object(cog_module, "list_due_solved", AsyncMock(return_value=[here, gone])),
            patch.object(cog, "delete_ticket", AsyncMock(return_value=True)) as delete,
            patch.object(cog_module, "mark_deleted", AsyncMock()) as deleted,
        ):
            await cog._delete_solved()
        delete.assert_awaited_once_with(channel, here)
        deleted.assert_awaited_once_with(901)

    async def test_on_interaction_routes_the_solved_buttons(self):
        cog = make_cog()
        for custom_id, name in ((self.REOPEN_ID, "on_solved_reopen"), (views.AUTOCLOSE_BUTTON_ID, "on_autoclose")):
            interaction = click(member(OWNER_ID), custom_id, self.solved_dm())
            with patch.object(cog, name, AsyncMock()) as handler:
                await cog.on_interaction(interaction)
            handler.assert_awaited_once_with(interaction)

    async def test_reopen_sql_clears_the_deadline_and_refuses_expired_tickets(self):
        pool = SimpleNamespace(fetchrow=AsyncMock(return_value=None))
        await db.mark_reopened(900, pool=pool)
        query = pool.fetchrow.await_args.args[0]
        self.assertIn("delete_at = NULL", query)
        self.assertIn("(delete_at IS NULL OR delete_at > now())", query)
        await db.mark_closed(900, closed_by=STAFF_ID, reason=None, delete_at=self.LATER, pool=pool)
        self.assertEqual(pool.fetchrow.await_args.args[-1], self.LATER)


class SupportLanguageTests(unittest.IsolatedAsyncioTestCase):
    """Per-ticket support language: language roles at creation, the welcome select and the picker."""

    def test_role_languages_in_en_es_pt_order(self):
        self.assertEqual(role_languages(member(1, PT_ROLE, HELPER_ROLE, EN_ROLE), SETTINGS), ["en", "pt"])
        self.assertEqual(role_languages(member(1, HELPER_ROLE), SETTINGS), [])
        unset = SimpleNamespace(announcement_role_en_id=None, announcement_role_es_id=ES_ROLE, announcement_role_pt_id=None)
        self.assertEqual(role_languages(member(1, EN_ROLE, ES_ROLE), unset), ["es"])

    async def create(self, *role_ids, language=None, category="bug", translation=None, team_only=False, fits=None,
                     wants_perk=False, offered=False, reroute=True):
        cog = make_cog()
        owner = MagicMock(spec=discord.Member)
        owner.id, owner.mention = OWNER_ID, f"<@{OWNER_ID}>"
        owner.roles = [SimpleNamespace(id=role_id) for role_id in role_ids]
        owner.send = AsyncMock()
        owner.display_avatar = SimpleNamespace(url="https://cdn.example/a.png")
        channel = make_channel()
        channel.mention, channel.jump_url = "<#900>", "https://discord.com/channels/1/900"
        welcome = SimpleNamespace(id=77, pin=AsyncMock())
        channel.send = AsyncMock(return_value=welcome)
        pin_notice = SimpleNamespace(type=discord.MessageType.pins_add, author=SimpleNamespace(id=9), delete=AsyncMock())
        channel.history = lambda limit: AsyncIter([pin_notice])
        guild = MagicMock()
        guild.get_channel.return_value = MagicMock(spec=discord.CategoryChannel)
        guild.create_text_channel = AsyncMock(return_value=channel)
        interaction = SimpleNamespace(
            guild=guild,
            user=owner,
            response=SimpleNamespace(defer=AsyncMock(), is_done=lambda: False),
            edit_original_response=AsyncMock(),
        )
        ai_cog = SimpleNamespace(answer_new_ticket=AsyncMock(), set_ticket_ai_enabled=AsyncMock())
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        intake = TicketIntake(channel_slug="crash", language="pt", summary="", category=fits, wants_perk=wants_perk)
        with (
            patch.object(cog_module, "reserve_ticket", AsyncMock(return_value=make_ticket(channel_id=None, status="creating"))) as reserve,
            patch.object(cog_module, "attach_channel", AsyncMock()) as attach,
            patch.object(cog_module, "build_overwrites", return_value={}) as overwrites,
            patch.object(cog, "_triage", AsyncMock(return_value=intake)),
            patch.object(cog, "_offer_perk", AsyncMock(return_value=offered)) as offer,
            patch.object(cog, "_translate_request", AsyncMock(return_value=translation)) as translate,
        ):
            await cog.create_ticket(
                interaction, views.CATEGORIES[category], [("Summary", "boom")], language=language, team_only=team_only,
                reroute=reroute,
            )
        return SimpleNamespace(
            mod_only=overwrites.call_args.kwargs["mod_only"],
            replies=[call.kwargs["content"] for call in interaction.edit_original_response.await_args_list],
            reserve=reserve.await_args.kwargs["language"],
            attach=attach.await_args.kwargs["language"],
            category=attach.await_args.kwargs["category"],
            offer=offer,
            answer=(call := ai_cog.answer_new_ticket.await_args) and call.kwargs["language"],
            ai_off=[c.args for c in ai_cog.set_ticket_ai_enabled.await_args_list],
            sends=channel.send.await_args_list,
            dm=texts(owner.send.await_args.kwargs["view"]),
            created=guild.create_text_channel.await_args,
            owner=owner,
            welcome=welcome,
            pin_notice=pin_notice,
            translate=translate,
        )

    async def test_channel_name_and_topic_are_short(self):
        made = await self.create(EN_ROLE)
        args, kwargs = made.created
        self.assertEqual(args[0], "bug-crash-0042")
        self.assertEqual(kwargs["topic"], f"⚙️ Game-Breaking Bug · Ticket #0042 · {made.owner.mention}")

    async def test_a_misfiled_request_opens_in_the_fitting_category_with_its_answers(self):
        made = await self.create(EN_ROLE, category="contribute", fits="patreon")
        self.assertEqual((made.category, made.created.args[0]), ("patreon", "patreon-crash-0042"))
        self.assertIn("boom", texts(made.sends[0].kwargs["view"]))
        self.assertIn("**Patreon & Beta Access** instead of Contributing", texts(made.sends[1].kwargs["view"]))
        self.assertEqual(made.ai_off, [])  # Contributing starts with the AI off, Patreon doesn't
        self.assertEqual(made.answer, "en")

    async def test_the_category_stays_when_it_fits_or_must(self):
        for category, fits, reroute in (
            ("bug", "bug", True), ("bug", None, True), ("report", "other", True), ("bug", "patreon", False),
        ):
            with self.subTest(category=category, fits=fits):
                made = await self.create(EN_ROLE, category=category, fits=fits, reroute=reroute)
                self.assertEqual(made.category, category)
                self.assertEqual(len(made.sends), 1)

    async def test_a_perk_request_gets_the_claim_button_instead_of_an_ai_answer(self):
        made = await self.create(EN_ROLE, category="contribute", fits="patreon", wants_perk=True, offered=True)
        made.offer.assert_awaited_once()
        self.assertIsNone(made.answer)
        made = await self.create(EN_ROLE, category="patreon", wants_perk=True, offered=False)
        self.assertEqual(made.answer, "en")  # nothing to claim: the AI answers
        made = await self.create(EN_ROLE, category="patreon", wants_perk=True, team_only=True)
        made.offer.assert_not_awaited()

    async def test_the_welcome_card_is_pinned_and_the_pin_notice_removed(self):
        made = await self.create(EN_ROLE)
        made.welcome.pin.assert_awaited_once()
        made.pin_notice.delete.assert_awaited_once()
        view = made.sends[0].kwargs["view"]
        self.assertEqual(view.children[0].colour.value, views.CATEGORIES["bug"].color)
        self.assertEqual(view.children[0].items[0].accessory.url, "https://cdn.example/a.png")
        self.assertIn("-# Opened <t:", texts(view))

    async def test_the_request_is_translated_alongside_the_triage(self):
        made = await self.create(ES_ROLE, translation="-# Summary\n### it crashes")
        made.translate.assert_awaited_once()
        request = made.sends[0].kwargs["view"].children[1]
        self.assertEqual(request.items[0].content, "-# Summary\n### boom")
        self.assertEqual(request.items[2].content, "-# 🇬🇧 English translation\n-# Summary\n### it crashes")

    async def test_team_only_tickets_get_no_ai_answer_and_the_ai_off(self):
        made = await self.create(EN_ROLE, category="patreon", team_only=True)
        self.assertIsNone(made.answer)
        self.assertEqual(made.ai_off, [(900, False)])

    async def test_one_language_role_sets_the_ticket_language(self):
        made = await self.create(ES_ROLE)
        self.assertEqual((made.reserve, made.attach, made.answer), ("es", "es", "es"))
        self.assertIn("¡Hola <@100>!", texts(made.sends[0].kwargs["view"]))
        self.assertIn("Tu ticket ha sido creado", made.dm)
        self.assertEqual(len(made.sends), 1)  # no picker

    async def test_without_language_roles_the_form_language_decides(self):
        made = await self.create()
        self.assertEqual((made.attach, made.answer), ("pt", "pt"))
        self.assertEqual(len(made.sends), 1)

    async def test_several_language_roles_use_the_form_language_without_a_picker(self):
        made = await self.create(PT_ROLE, EN_ROLE)
        self.assertEqual((made.attach, made.answer), ("pt", "pt"))  # the welcome card's select switches it
        self.assertEqual(len(made.sends), 1)

    async def test_the_forms_language_is_the_ticket_language_and_skips_the_picker(self):
        for roles in ((), (PT_ROLE, EN_ROLE)):  # no role: no text detection; several: no in-ticket picker
            made = await self.create(*roles, language="es")
            self.assertEqual((made.reserve, made.attach, made.answer), ("es", "es", "es"))
            self.assertEqual(len(made.sends), 1)
            self.assertIn("¡Hola <@100>!", texts(made.sends[0].kwargs["view"]))
            self.assertEqual(made.replies, ["🎫 Creando tu ticket…", "✅ Tu ticket está listo: <#900>"])

    async def test_mod_only_categories_open_without_helpers_and_without_a_first_ai_answer(self):
        made = await self.create(EN_ROLE, language="en", category="report")
        self.assertIs(made.mod_only, True)
        self.assertIsNone(made.answer)
        self.assertEqual(made.ai_off, [(900, False)])  # AI off for good in mod-only tickets
        normal = await self.create(EN_ROLE, language="en")
        self.assertIs(normal.mod_only, False)
        self.assertEqual(normal.ai_off, [])

    def welcome_message(self):
        welcome = views.welcome_view(number=42, category=views.CATEGORIES["bug"], answers=[], mention="<@100>", language="en")
        return sent_message(welcome, message_id=77)

    async def change(self, user, custom_id, values=None, *, updated=None):
        cog, channel = make_cog(), make_channel()
        welcome = self.welcome_message()
        channel.fetch_message = AsyncMock(return_value=welcome)
        ai_cog = SimpleNamespace(forget_ticket_language=MagicMock(), answer_picked_ticket=AsyncMock())
        cog.bot.get_cog = lambda name: ai_cog if name == "AITicketsCog" else None
        card = views.language_set("en") if custom_id != views.LANG_SELECT_ID else None
        interaction = click(user, custom_id, card) if card else SimpleNamespace(
            user=user,
            channel_id=900,
            data={"custom_id": custom_id},
            message=welcome,
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            edit_original_response=AsyncMock(),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        if values is not None:
            interaction.data["values"] = values
        interaction.user.mention = f"<@{user.id}>"
        interaction.channel = channel
        with (
            patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket())),
            patch.object(cog_module, "set_language", AsyncMock(return_value=updated)) as set_language,
        ):
            await cog.on_language(interaction)
        return SimpleNamespace(
            interaction=interaction, channel=channel, welcome=welcome, set_language=set_language, ai_cog=ai_cog
        )

    async def test_owner_changes_the_language_from_the_welcome_select(self):
        done = await self.change(member(OWNER_ID), views.LANG_SELECT_ID, ["es"], updated=make_ticket(language="es"))
        done.set_language.assert_awaited_once_with(900, "es")
        done.ai_cog.forget_ticket_language.assert_called_once_with(900)
        edited = done.welcome.edit.await_args.kwargs["view"]
        self.assertIn("¡Hola <@100>!", texts(edited))
        self.assertEqual([o.value for o in edited.get_item(views.LANG_ROW_ID).children[0].options if o.default], ["es"])
        notice = done.channel.send.await_args.kwargs
        self.assertIn("🌐 Idioma de soporte cambiado a Español por <@100>.", texts(notice["view"]))
        self.assertEqual(notice["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())
        done.ai_cog.answer_picked_ticket.assert_not_awaited()  # only the new-ticket picker holds the first answer

    async def test_staff_picks_from_the_picker_and_it_turns_into_a_confirmation(self):
        staff = SimpleNamespace(id=STAFF_ID, roles=[SimpleNamespace(id=HELPER_ROLE)])
        done = await self.change(staff, "ticket_lang:pt", updated=make_ticket(language="pt"))
        done.set_language.assert_awaited_once_with(900, "pt")
        confirmation = done.interaction.edit_original_response.await_args.kwargs["view"]
        self.assertEqual(texts(confirmation), "🌐 Idioma do suporte: Português.")
        self.assertIn("Olá <@100>!", texts(done.welcome.edit.await_args.kwargs["view"]))  # fetched and rewritten
        done.channel.send.assert_not_awaited()  # the confirmation is the only notice
        done.ai_cog.answer_picked_ticket.assert_awaited_once_with(
            done.channel, OWNER_ID, category_label=views.CATEGORIES["bug"].name, form_text="-# No details given.",
            language="pt",
        )

    async def test_others_cannot_change_the_language(self):
        done = await self.change(member(555), views.LANG_SELECT_ID, ["es"])
        done.interaction.response.send_message.assert_awaited_once_with(views.t("en", "no_permission"), ephemeral=True)

    async def test_others_are_refused_in_their_own_language(self):
        done = await self.change(member(555, PT_ROLE), views.LANG_SELECT_ID, ["es"])
        done.interaction.response.send_message.assert_awaited_once_with(views.t("pt", "no_permission"), ephemeral=True)
        done.set_language.assert_not_called()

    async def test_on_interaction_routes_the_language_controls(self):
        cog = make_cog()
        for custom_id in (views.LANG_SELECT_ID, "ticket_lang:es"):
            interaction = click(member(OWNER_ID), custom_id, views.language_set("en"))
            with patch.object(cog, "on_language", AsyncMock()) as handler:
                await cog.on_interaction(interaction)
            handler.assert_awaited_once_with(interaction)

    async def test_set_language_sql_only_touches_open_tickets(self):
        pool = SimpleNamespace(fetchrow=AsyncMock(return_value=None))
        self.assertIsNone(await db.set_language(900, "es", pool=pool))
        self.assertIn("status = 'open'", pool.fetchrow.await_args.args[0])
        self.assertEqual(pool.fetchrow.await_args.args[1:], (900, "es"))


class OwnerReminderTests(unittest.IsolatedAsyncioTestCase):
    """A ticket waiting on its owner for OWNER_REMINDER_HOURS DMs them once."""

    async def test_reply_tracking_sql_writes_only_when_the_state_flips(self):
        pool = SimpleNamespace(execute=AsyncMock())
        await db.note_ticket_message(900, OWNER_ID, pool=pool)
        query, *args = pool.execute.await_args.args
        self.assertEqual(args, [900, OWNER_ID])
        self.assertIn("CASE WHEN owner_id = $2 THEN NULL ELSE now() END", query)
        self.assertIn("(owner_id = $2 AND awaiting_owner_since IS NOT NULL)", query)
        self.assertIn("(owner_id <> $2 AND awaiting_owner_since IS NULL)", query)
        self.assertIn("status = 'open'", query)

    async def test_claim_sql_takes_each_silence_once(self):
        pool = SimpleNamespace(fetch=AsyncMock(return_value=[]))
        self.assertEqual(await db.claim_owner_reminders(12, pool=pool), [])
        query, hours = pool.fetch.await_args.args
        self.assertEqual(hours, 12)
        self.assertIn("SET owner_reminded_at = now()", query)
        self.assertIn("owner_reminded_at IS NULL", query)
        self.assertIn("awaiting_owner_since <= now() - make_interval(hours => $1)", query)

    async def test_reopen_restarts_the_countdown(self):
        pool = SimpleNamespace(fetchrow=AsyncMock(return_value=None))
        await db.mark_reopened(900, pool=pool)
        self.assertIn("awaiting_owner_since = NULL, owner_reminded_at = NULL", pool.fetchrow.await_args.args[0])

    async def sweep(self, owner, tickets):
        cog, channel = make_cog(), make_channel(owner)
        channel.jump_url = "https://discord.com/channels/1/900"
        channel.category_id = SETTINGS.ai_ticket_category_id
        cog.bot.get_channel = lambda _id: channel if _id == 900 else None
        with (
            patch.object(cog_module, "claim_owner_reminders", AsyncMock(return_value=tickets)) as claim,
            patch.object(cog_module, "list_inactive_tickets", AsyncMock(return_value=[])) as inactive,
        ):
            await cog._remind_owners()
        claim.assert_awaited_once_with(cog_module.OWNER_REMINDER_HOURS)
        inactive.assert_awaited_once_with(cog_module.INACTIVE_CLOSE_HOURS)  # same loop

    async def test_sweep_dms_the_owner_in_the_ticket_language(self):
        owner = SimpleNamespace(id=OWNER_ID, send=AsyncMock())
        await self.sweep(owner, [make_ticket(language="es"), make_ticket(channel_id=901)])
        owner.send.assert_awaited_once()  # the ticket whose channel is gone is skipped
        dm = owner.send.await_args.kwargs["view"]
        self.assertIn("⏰ Ticket #0042: tu ticket espera tu respuesta", texts(dm))
        self.assertIn("https://discord.com/channels/1/900", [item.url for item in walk(dm) if isinstance(item, discord.ui.Button)])

    async def test_closed_dms_are_only_logged_at_info(self):
        response = SimpleNamespace(status=403, reason="Forbidden")
        owner = SimpleNamespace(id=OWNER_ID, send=AsyncMock(side_effect=discord.HTTPException(response, "DMs closed")))
        with self.assertLogs(cog_module.log, "INFO") as logs:
            await self.sweep(owner, [make_ticket()])
        self.assertEqual([record.levelname for record in logs.records], ["INFO"])

    def test_reminder_dm_says_the_ticket_closes_after_24h_in_every_language(self):
        for language, words in (("en", "24 hours"), ("es", "24 horas"), ("pt", "24 horas")):
            self.assertIn(words, views.t(language, "reminder"))
        self.assertIn("se cerrará automáticamente", views.t("es", "reminder"))
        self.assertIn("será fechado automaticamente", views.t("pt", "reminder"))

    async def test_inactive_sql_waits_24h_after_the_reminder_of_a_running_silence(self):
        pool = SimpleNamespace(fetch=AsyncMock(return_value=[]))
        self.assertEqual(await db.list_inactive_tickets(24, pool=pool), [])
        query, hours = pool.fetch.await_args.args
        self.assertEqual(hours, 24)
        self.assertEqual(cog_module.INACTIVE_CLOSE_HOURS, 24)
        self.assertIn("status = 'open'", query)
        self.assertIn("awaiting_owner_since IS NOT NULL", query)
        self.assertIn("owner_reminded_at <= now() - make_interval(hours => $1)", query)
        self.assertNotIn("UPDATE", query)  # read only; mark_closed is the claim

    async def test_inactive_close_skips_moved_channels_and_hands_off_categories(self):
        cog = make_cog()
        moved, kept = make_channel(), make_channel()
        moved.category_id = 777  # staff moved it out of the tickets category
        kept.category_id = SETTINGS.ai_ticket_category_id
        channels = {900: moved, 901: kept}
        cog.bot.get_channel = channels.get
        tickets = [make_ticket(), make_ticket(channel_id=901, category="contribute")]
        with (
            patch.object(cog_module, "list_inactive_tickets", AsyncMock(return_value=tickets)),
            patch.object(cog, "close_ticket", AsyncMock()) as close,
            patch.object(cog_module, "mark_deleted", AsyncMock()) as deleted,
        ):
            await cog._close_inactive()
        close.assert_not_awaited()
        deleted.assert_not_awaited()

    async def test_reminders_skip_moved_channels_and_hands_off_categories(self):
        cog, owner = make_cog(), Snow(OWNER_ID)
        owner.send = AsyncMock()
        moved, kept = make_channel(owner), make_channel(owner)
        moved.category_id = 777
        kept.category_id = SETTINGS.ai_ticket_category_id
        cog.bot.get_channel = {900: moved, 901: kept}.get
        tickets = [make_ticket(), make_ticket(channel_id=901, category="contribute")]
        with (
            patch.object(cog_module, "claim_owner_reminders", AsyncMock(return_value=tickets)),
            patch.object(cog, "_close_inactive", AsyncMock()),
        ):
            await cog._remind_owners()
        owner.send.assert_not_awaited()

    async def test_inactive_tickets_close_by_the_bot_with_auto_close_on(self):
        cog, channel = make_cog(), make_channel()
        channel.category_id = SETTINGS.ai_ticket_category_id
        cog.bot.get_channel = lambda _id: channel if _id == 900 else None
        here, gone = make_ticket(), make_ticket(channel_id=901)
        before = datetime.now(timezone.utc)
        with (
            patch.object(cog_module, "list_inactive_tickets", AsyncMock(return_value=[here, gone])),
            patch.object(cog, "close_ticket", AsyncMock(return_value=make_ticket(status="closed"))) as close,
            patch.object(cog_module, "mark_deleted", AsyncMock()) as deleted,
        ):
            await cog._close_inactive()
        close.assert_awaited_once()
        self.assertIs(close.await_args.args[0], channel)
        kwargs = close.await_args.kwargs
        self.assertIsNone(kwargs["closer_id"])
        self.assertEqual(kwargs["reason"], "💤 Closed for inactivity: no reply within 24h of the reminder.")
        self.assertAlmostEqual((kwargs["delete_at"] - before).total_seconds(), 3600, delta=60)
        self.assertNotIn("resolved", kwargs)  # the summary decides
        self.assertNotIn("dm", kwargs)  # the owner gets the usual transcript DM
        deleted.assert_awaited_once_with(901)

    async def test_an_inactive_close_that_fails_does_not_stop_the_others(self):
        cog, channel = make_cog(), make_channel()
        channel.category_id = SETTINGS.ai_ticket_category_id
        cog.bot.get_channel = lambda _id: channel
        with (
            patch.object(cog_module, "list_inactive_tickets", AsyncMock(return_value=[make_ticket(), make_ticket()])),
            patch.object(cog, "close_ticket", AsyncMock(side_effect=[RuntimeError("boom"), None])) as close,
            self.assertLogs(cog_module.log, "ERROR"),
        ):
            await cog._close_inactive()
        self.assertEqual(close.await_count, 2)

    async def test_auto_close_service_sql(self):
        pool = SimpleNamespace(fetchrow=AsyncMock(return_value=None), execute=AsyncMock(), fetchval=AsyncMock(return_value=None))
        self.assertIsNone(await db.cancel_delete(900, pool=pool))
        query = pool.fetchrow.await_args.args[0]
        self.assertIn("SET delete_at = NULL", query)
        self.assertIn("status = 'closed'", query)

        pool.execute.return_value = "UPDATE 1"
        self.assertTrue(await db.set_ticket_status(900, "solved", STAFF_ID, pool=pool))
        query, *args = pool.execute.await_args.args
        self.assertEqual(args, [900, "solved", STAFF_ID])
        self.assertIn("resolved = ($2 = 'solved')", query)
        self.assertIn("SELECT max(id) FROM ticket_transcripts WHERE channel_id = $1", query)
        pool.execute.return_value = "UPDATE 0"
        self.assertFalse(await db.set_ticket_status(900, "solved", STAFF_ID, pool=pool))

        await db.store_assessment(900, "not_solved", "handed_off", "", pool=pool)
        query, *args = pool.execute.await_args.args
        self.assertEqual(args, [900, "not_solved", "handed_off", None])
        self.assertIn("status_by = NULL", query)

        suggestion = SimpleNamespace(kind="permanent", title="Q", body="A")
        await db.store_support_suggestion(900, suggestion, pool=pool)
        query, *args = pool.execute.await_args.args
        self.assertIn("support_info = $2::jsonb", query)
        self.assertEqual(args, [900, json.dumps({"kind": "permanent", "title": "Q", "body": "A"})])
        await db.store_support_suggestion(900, None, pool=pool)
        self.assertEqual(pool.execute.await_args.args[1:], (900, None))

        self.assertIsNone(await db.take_support_suggestion(900, pool=pool))
        query = pool.fetchval.await_args.args[0]
        self.assertIn("SET support_info = NULL", query)
        self.assertIn("RETURNING old.support_info", query)
        pool.fetchval.return_value = json.dumps({"kind": "temporary", "title": "T", "body": "B"})
        self.assertEqual(await db.take_support_suggestion(900, pool=pool), {"kind": "temporary", "title": "T", "body": "B"})


class RequestTranslationTests(unittest.IsolatedAsyncioTestCase):
    """The request card's English translation for staff (TicketsCog._translate_request)."""

    ANSWERS = [("Summary", "se cierra al abrir el mundo")]

    async def run_translate(self, language="es", result=None, error=None, paused=False):
        cog = make_cog()
        cog.bot.settings = SimpleNamespace(
            **vars(SETTINGS), ai_translation_model="claude-haiku-5-5", ai_support_timeout_seconds=30,
            moderation_banned_words=(), moderation_blocked_domains=(), wiki_base_url="https://wiki.example",
        )
        translate = AsyncMock(return_value=result if result is not None else {}, side_effect=error)
        with (
            patch.object(cog_module, "translate_owner_text", translate),
            patch.object(cog_module.ai_budget, "is_paused", return_value=paused),
        ):
            out = await cog._translate_request(self.ANSWERS, make_ticket(language=language))
        return out, translate

    async def test_a_non_english_request_is_translated_into_english_in_one_call(self):
        out, translate = await self.run_translate(result={"en": "-# Summary\n### it crashes when opening the world"})
        self.assertEqual(out, "-# Summary\n### it crashes when opening the world")
        translate.assert_awaited_once()
        self.assertEqual(translate.await_args.args, (views.request_text(self.ANSWERS), "es", ["en"]))
        self.assertEqual(translate.await_args.kwargs["model"], "claude-haiku-5-5")

    async def test_english_paused_or_failed_means_no_translation(self):
        for kwargs in ({"language": "en"}, {"paused": True}):
            out, translate = await self.run_translate(**kwargs)
            self.assertIsNone(out)
            translate.assert_not_called()
        with self.assertLogs(cog_module.log, "ERROR"):
            out, _ = await self.run_translate(error=RuntimeError("api down"))
        self.assertIsNone(out)
        self.assertIsNone((await self.run_translate(result={}))[0])

    async def test_the_translation_is_screened_and_its_mentions_defused(self):
        out, _ = await self.run_translate(result={"en": "ping @everyone now"})
        self.assertNotIn("@everyone", out)
        self.assertIn("everyone", out)


def fake_role(role_id, position):
    role = MagicMock(spec=discord.Role)
    role.id, role.position, role.mention = role_id, position, f"<@&{role_id}>"
    return role


class PermanentAccessTests(unittest.TestCase):
    def test_lists_only_roles_that_can_view_highest_first_and_counts_human_members(self):
        channel = make_channel()
        everyone = channel.guild.default_role
        low, high, denied, unset = fake_role(1, 2), fake_role(2, 9), fake_role(3, 5), fake_role(4, 7)
        channel.overwrites = {
            everyone: discord.PermissionOverwrite(view_channel=True),
            low: discord.PermissionOverwrite(view_channel=True),
            high: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            denied: discord.PermissionOverwrite(view_channel=False),
            unset: discord.PermissionOverwrite(send_messages=True),
            Snow(5): discord.PermissionOverwrite(view_channel=True),  # a member, not a role
        }
        channel.members = [SimpleNamespace(bot=False), SimpleNamespace(bot=True), SimpleNamespace(bot=False)]
        self.assertEqual(cog_module.permanent_access(channel), (["<@&2>", "<@&1>"], 2))


class UnticketTests(unittest.IsolatedAsyncioTestCase):
    CATEGORY = SimpleNamespace(id=5, name="Contributors")
    OLD_CATEGORY = SimpleNamespace(id=1, name="Tickets")

    def setup_flow(self, claim="claimed"):
        """A cog whose collaborators all log into self.calls, so the order of the flow can be asserted."""
        self.calls = []
        cog = make_cog()
        channel = make_channel()
        channel.category = self.OLD_CATEGORY
        channel.overwrites, channel.members = {}, []
        channel.mention = "<#900>"
        self.card = SimpleNamespace(id=555, delete=AsyncMock(side_effect=lambda: self.calls.append("card_deleted")))
        self.welcome = SimpleNamespace(
            unpin=AsyncMock(side_effect=lambda **_: self.calls.append("welcome_unpinned")),
            delete=AsyncMock(side_effect=lambda: self.calls.append("welcome_deleted")),
        )
        channel.edit = AsyncMock(side_effect=lambda **kw: self.calls.append(("edit", kw["category"])))
        channel.send = AsyncMock(side_effect=lambda **_: self.calls.append("card_sent") or self.card)
        channel.fetch_message = AsyncMock(return_value=self.welcome)
        self.ai = SimpleNamespace(
            ticket_closed=AsyncMock(side_effect=lambda _id: self.calls.append("ai_closed")),
            set_permanent_channel=MagicMock(side_effect=lambda *a: self.calls.append(("ai_permanent", *a))),
        )
        cog.bot.get_cog = lambda name: self.ai if name == "AITicketsCog" else None
        cog._pin_welcome = AsyncMock(side_effect=lambda *a: self.calls.append("pinned"))
        result = make_ticket(status="permanent") if claim == "claimed" else None
        self.claim = AsyncMock(side_effect=lambda *a, **kw: self.calls.append("claimed") or result)
        return cog, channel

    async def run_flow(self, cog, channel):
        by = SimpleNamespace(mention="<@7>")
        with patch.object(cog_module, "make_permanent", self.claim):
            return await cog.make_permanent_channel(channel, make_ticket(), self.CATEGORY, by)

    async def test_flow_order_moves_first_claims_then_swaps_the_cards(self):
        cog, channel = self.setup_flow()
        message = await self.run_flow(cog, channel)
        self.assertEqual(
            self.calls,
            [("edit", self.CATEGORY), "ai_closed", "card_sent", "claimed",
             "welcome_unpinned", "welcome_deleted", "pinned", ("ai_permanent", 900, True)],
        )
        channel.fetch_message.assert_awaited_once_with(77)  # the old welcome card (control_message_id)
        self.claim.assert_awaited_once_with(900, control_message_id=555)
        cog._pin_welcome.assert_awaited_once_with(channel, self.card)
        self.assertEqual(channel.send.await_args.kwargs["allowed_mentions"].users, False)
        self.assertEqual(message, "✅ <#900> is now a permanent channel in **Contributors**.")

    async def test_a_lost_claim_removes_the_card_and_moves_back(self):
        cog, channel = self.setup_flow(claim=None)
        message = await self.run_flow(cog, channel)
        self.assertEqual(
            self.calls, [("edit", self.CATEGORY), "ai_closed", "card_sent", "claimed", "card_deleted", ("edit", self.OLD_CATEGORY)]
        )
        self.assertIn("no longer open", message)
        channel.fetch_message.assert_not_called()
        cog._pin_welcome.assert_not_called()
        self.ai.set_permanent_channel.assert_not_called()

    async def test_a_failed_move_changes_nothing_else(self):
        cog, channel = self.setup_flow()
        channel.edit = AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=403, reason="no"), "Missing Permissions"))
        with self.assertLogs(cog_module.log, "WARNING"):
            message = await self.run_flow(cog, channel)
        self.assertIn("Nothing changed", message)
        channel.send.assert_not_called()
        self.claim.assert_not_called()
        self.ai.ticket_closed.assert_not_called()

    async def test_a_failed_card_moves_the_channel_back_without_claiming(self):
        cog, channel = self.setup_flow()
        channel.send = AsyncMock(side_effect=discord.HTTPException(SimpleNamespace(status=500, reason="x"), "boom"))
        with self.assertLogs(cog_module.log, "ERROR"):
            message = await self.run_flow(cog, channel)
        self.assertIn("Nothing changed", message)
        self.claim.assert_not_called()
        self.assertEqual(self.calls, [("edit", self.CATEGORY), "ai_closed", ("edit", self.OLD_CATEGORY)])

    async def test_a_welcome_card_that_is_already_gone_does_not_stop_the_rest(self):
        cog, channel = self.setup_flow()
        channel.fetch_message = AsyncMock(side_effect=discord.NotFound(SimpleNamespace(status=404, reason="x"), "gone"))
        message = await self.run_flow(cog, channel)
        self.assertIn("is now a permanent channel", message)
        self.assertEqual(self.calls[-2:], ["pinned", ("ai_permanent", 900, True)])

    async def test_without_the_ai_cog_the_flow_still_runs(self):
        cog, channel = self.setup_flow()
        cog.bot.get_cog = lambda name: None
        self.assertIn("is now a permanent channel", await self.run_flow(cog, channel))

    async def run_command(self, *, admin=True, ticket="open", category=None, channel=None):
        cog, text_channel = self.setup_flow()
        ctx = SimpleNamespace(
            author=SimpleNamespace(mention="<@7>"), channel=channel or text_channel, channel_id=900,
            respond=AsyncMock(), defer=AsyncMock(),
        )
        row = make_ticket(status=ticket) if ticket else None
        with patch.object(cog_module, "is_admin", return_value=admin), \
                patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=row)), \
                patch.object(cog, "make_permanent_channel", AsyncMock(return_value="done")) as flow:
            await cog.unticket.callback(cog, ctx, category or self.CATEGORY)
        return ctx, flow

    async def test_refusals_are_ephemeral_and_change_nothing(self):
        cases = {
            "Only admins": dict(admin=False),
            "isn't a ticket channel": dict(ticket=None),
            "This isn't a ticket channel": dict(channel=SimpleNamespace(id=900)),
            "Re-open": dict(ticket="closed"),
            "ticket categories": dict(category=SimpleNamespace(id=SETTINGS.ai_ticket_category_id, name="x")),
            "isn't one of the ticket categories": dict(category=SimpleNamespace(id=SETTINGS.ticket_closed_category_id, name="x")),
        }
        for expected, kwargs in cases.items():
            with self.subTest(expected):
                ctx, flow = await self.run_command(**kwargs)
                flow.assert_not_called()
                ctx.defer.assert_not_called()
                ctx.respond.assert_awaited_once()
                self.assertTrue(ctx.respond.await_args.kwargs["ephemeral"])

    async def test_an_admin_on_an_open_ticket_runs_the_flow_and_gets_its_answer_privately(self):
        ctx, flow = await self.run_command()
        ctx.defer.assert_awaited_once_with(ephemeral=True)
        flow.assert_awaited_once()
        ctx.respond.assert_awaited_once_with("done", ephemeral=True)


class TranslateToggleTests(unittest.IsolatedAsyncioTestCase):
    def interaction(self, user):
        card = views.permanent_view(by_mention="<@1>", roles=[], member_count=3, translate=True)
        return SimpleNamespace(
            type=discord.InteractionType.component, user=user, channel_id=900,
            data={"custom_id": views.TRANSLATE_BUTTON_ID}, message=sent_message(card),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock(), edit_message=AsyncMock()),
            edit_original_response=AsyncMock(), followup=SimpleNamespace(send=AsyncMock()),
        )

    def setup_cog(self):
        cog = make_cog()
        self.ai = SimpleNamespace(set_permanent_channel=MagicMock())
        cog.bot.get_cog = lambda name: self.ai if name == "AITicketsCog" else None
        return cog

    async def test_non_permanent_channel_is_refused(self):
        cog = self.setup_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE))
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=None)):
            await cog.on_translate_toggle(interaction)
        self.assertEqual(interaction.response.send_message.await_args.args[0], views.t("en", "not_ticket"))

    async def test_only_moderators_may_flip_it(self):
        cog = self.setup_cog()
        permanent = make_ticket(status="permanent")
        for user in (member(STAFF_ID, HELPER_ROLE), member(OWNER_ID), member(STAFF_ID)):
            interaction = self.interaction(user)
            with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=permanent)), \
                    patch.object(cog_module, "set_translate", AsyncMock()) as flip:
                await cog.on_translate_toggle(interaction)
            flip.assert_not_called()
            self.assertEqual(interaction.response.send_message.await_args.args[0], views.t("en", "mod_only"))
            self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])
        self.ai.set_permanent_channel.assert_not_called()

    async def test_flip_follows_the_db_row_in_the_ai_cog_the_button_and_the_channel(self):
        cog = self.setup_cog()
        interaction = self.interaction(SimpleNamespace(id=STAFF_ID, roles=[SimpleNamespace(id=MOD_ROLE)], mention="<@200>"))
        on, off = make_ticket(status="permanent", translate=True), make_ticket(status="permanent", translate=False)
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=on)), \
                patch.object(cog_module, "set_translate", AsyncMock(return_value=off)) as flip:
            await cog.on_translate_toggle(interaction)
        flip.assert_awaited_once_with(900, False)
        self.ai.set_permanent_channel.assert_called_once_with(900, False)
        view = interaction.edit_original_response.await_args.kwargs["view"]
        button = [item for item in walk(view) if isinstance(item, discord.ui.Button)]
        self.assertEqual([(b.label, b.disabled) for b in button], [("Translations: Off", False)])
        self.assertEqual(interaction.followup.send.await_args.args[0], "🌐 Translations are now **off** (by <@200>).")
        self.assertEqual(interaction.followup.send.await_args.kwargs["allowed_mentions"].users, False)

    async def test_a_ticket_that_stopped_being_permanent_restores_the_card_and_says_it_failed(self):
        cog = self.setup_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE))
        with patch.object(cog_module, "get_ticket_by_channel", AsyncMock(return_value=make_ticket(status="permanent"))), \
                patch.object(cog_module, "set_translate", AsyncMock(return_value=None)):
            await cog.on_translate_toggle(interaction)
        self.ai.set_permanent_channel.assert_not_called()
        interaction.followup.send.assert_awaited_once()
        self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])

    async def test_the_button_is_routed_by_its_custom_id(self):
        cog = self.setup_cog()
        interaction = self.interaction(member(STAFF_ID, MOD_ROLE))
        with patch.object(TicketsCog, "on_translate_toggle", AsyncMock()) as handler:
            await cog.on_interaction(interaction)
        handler.assert_awaited_once()
