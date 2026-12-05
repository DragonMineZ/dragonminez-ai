import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from bulmaai.ui.ticket_views import STATUS_SELECT_PREFIX, ticket_log_card
from tests.v2_helpers import buttons, texts


def _ticket():
    return SimpleNamespace(
        ticket_id=7,
        channel_id=900,
        owner_id=111,
        category="bug",
        language="es",
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )


class TicketLogCardTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_summary_and_transcript(self):
        summary = SimpleNamespace(
            title="Crash on load",
            problem="Game crashed",
            resolution="Updated Forge",
            ai_outcome="partly",
            ai_gap="Couldn't read the server's config.",
        )
        view = ticket_log_card(
            _ticket(), closed_by_id=222, message_count=12, summary=summary, url="https://t.example/t/x", status="solved"
        )
        text = "\n".join(texts(view))
        self.assertIn("#0007", text)
        self.assertIn("<@111>", text)
        self.assertIn("<@222>", text)
        self.assertIn("Updated Forge", text)
        self.assertIn("**Status:** ✅ Solved · AI guess, confirm below", text)
        self.assertIn("Bulma helped, staff finished", text)
        self.assertIn("**Couldn't do:** Couldn't read the server's config.", text)
        self.assertNotIn("needs a look", text)
        self.assertEqual([b.url for b in buttons(view)], ["https://t.example/t/x"])
        select = view.get_item(f"{STATUS_SELECT_PREFIX}900")
        self.assertEqual([o.value for o in select.options if o.default], ["solved"])

    async def test_attention_pings_the_closer_first(self):
        view = ticket_log_card(
            _ticket(), closed_by_id=222, message_count=1, summary=None, url=None, status="not_solved", attention_id=222
        )
        self.assertEqual(texts(view)[0], "<@222> this close needs a look.")

    async def test_without_summary_or_page(self):
        view = ticket_log_card(_ticket(), closed_by_id=None, message_count=0, summary=None, url=None)
        text = "\n".join(texts(view))
        self.assertIn("automatic", text)
        self.assertIn("**Status:** unknown, set it below", text)
        self.assertEqual(buttons(view), [])
