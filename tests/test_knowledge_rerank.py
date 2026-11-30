import json
import os
import unittest

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bulmaai.services import ai_budget, knowledge

SETTINGS = SimpleNamespace(
    ai_knowledge_rerank=True,
    ai_knowledge_rerank_model="claude-haiku-5-5",
    ai_daily_small_token_limit=10**9,
)


def rows(count):
    return [
        {"filename": f"d{index}.md", "title": f"Doc {index}", "url": None, "text": f"text of doc {index}"}
        for index in range(count)
    ]


class FakePool:
    def __init__(self, count):
        self.fetch = AsyncMock(return_value=rows(count))


def fake_client(payload=None, error=None):
    text = json.dumps(payload)
    response = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)], usage=None)
    create = AsyncMock(side_effect=error) if error else AsyncMock(return_value=response)
    return SimpleNamespace(messages=SimpleNamespace(create=create))


def names(docs):
    return [doc["filename"] for doc in docs]


class KnowledgeRerankTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        ai_budget.reset()

    async def search(self, client, *, count=10, limit=3, settings=SETTINGS):
        pool = FakePool(count)
        docs = await knowledge.search("how do I fly", limit, pool=pool, settings=settings, client=client)
        return docs, pool

    async def test_reorders_by_the_model_order(self):
        client = fake_client({"order": [7, 2, 5]})
        docs, pool = await self.search(client)
        self.assertEqual(names(docs), ["d7.md", "d2.md", "d5.md"])
        self.assertEqual(pool.fetch.await_args.args[2], knowledge.RERANK_POOL)
        self.assertEqual(client.messages.create.await_args.kwargs["model"], "claude-haiku-5-5")

    async def test_invalid_and_duplicate_indexes_are_ignored_and_filled_in_fts_order(self):
        client = fake_client({"order": [4, 4, 99, -1, 4]})
        docs, _ = await self.search(client)
        self.assertEqual(names(docs), ["d4.md", "d0.md", "d1.md"])

    async def test_client_error_falls_back_to_fts_order(self):
        client = fake_client(error=RuntimeError("api down"))
        with self.assertLogs("bulmaai.services.knowledge", level="INFO"):
            docs, _ = await self.search(client)
        self.assertEqual(names(docs), ["d0.md", "d1.md", "d2.md"])

    async def test_bad_json_falls_back_to_fts_order(self):
        client = fake_client({"nope": 1})
        docs, _ = await self.search(client)
        self.assertEqual(names(docs), ["d0.md", "d1.md", "d2.md"])

    async def test_no_client_call_when_rerank_is_off_missing_or_paused(self):
        off = SimpleNamespace(**{**vars(SETTINGS), "ai_knowledge_rerank": False})
        for settings in (off, None):
            client = fake_client({"order": [5]})
            docs, pool = await self.search(client, count=10, settings=settings)
            self.assertEqual(names(docs), ["d0.md", "d1.md", "d2.md"])
            client.messages.create.assert_not_awaited()
            self.assertEqual(pool.fetch.await_args.args[2], 3)
        client = fake_client({"order": [5]})
        with patch.object(ai_budget, "is_paused", return_value=True):
            docs, pool = await self.search(client)
        self.assertEqual(names(docs), ["d0.md", "d1.md", "d2.md"])
        client.messages.create.assert_not_awaited()
        self.assertEqual(pool.fetch.await_args.args[2], 3)

    async def test_no_client_call_when_candidates_fit_the_limit(self):
        client = fake_client({"order": [1]})
        docs, _ = await self.search(client, count=3)
        self.assertEqual(names(docs), ["d0.md", "d1.md", "d2.md"])
        client.messages.create.assert_not_awaited()

    async def test_excluded_docs_never_reach_the_prompt(self):
        client = fake_client({"order": [0]})
        token = knowledge.EXCLUDED_DOCS.set(frozenset({"d1.md"}))
        try:
            docs, _ = await self.search(client)
        finally:
            knowledge.EXCLUDED_DOCS.reset(token)
        prompt = client.messages.create.await_args.kwargs["messages"][0]["content"]
        self.assertNotIn("Doc 1\n", prompt)
        self.assertNotIn("d1.md", names(docs))


if __name__ == "__main__":
    unittest.main()
