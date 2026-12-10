import io
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from PIL import Image

from bulmaai.services import automod_hits, mod_actions, scam_images
from bulmaai.services.automod_hits import AutomodHit, FilterStats

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def png(pattern: str, *, resize_to=None, fmt="PNG") -> bytes:
    image = Image.new("L", (300, 200))
    for x in range(300):
        for y in range(200):
            if pattern == "gradient":
                value = x * 255 // 300
            elif pattern == "poster":
                value = 230 if 60 < x < 240 and 40 < y < 160 and (x // 25 + y // 20) % 3 == 0 else (x * 3 + y) % 256
            else:
                value = 255 if (x // 30 + y // 30) % 2 else 0
            image.putpixel((x, y), value)
    if resize_to:
        image = image.resize(resize_to)
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


class AiReadTests(unittest.IsolatedAsyncioTestCase):
    async def _read(self, text: str, images=None):
        response = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])
        create = AsyncMock(return_value=response)
        with (
            patch.object(scam_images.ai_client.client.messages, "create", create),
            patch("bulmaai.services.ai_budget.record_response") as record,
        ):
            result = await scam_images.ai_read(images or [png("poster")], model="claude-haiku-5-5")
        record.assert_called_once_with(response, "scam_image_ai")
        self.assertEqual(create.await_args.kwargs["messages"][0]["content"][0]["source"]["media_type"], "image/jpeg")
        self.create = create
        return result

    async def test_one_call_reads_every_decodable_image_up_to_the_cap(self):
        await self._read('{"scam": false, "kind": "none", "confidence": 0.9, "text": ""}', [png("poster"), b"nope", *[png("checker")] * 5])
        content = self.create.await_args.kwargs["messages"][0]["content"]
        self.assertEqual([block["type"] for block in content], ["image"] * 3 + ["text"])

    async def test_picked_images_map_back_to_the_given_positions(self):
        read = await self._read(
            '{"scam": true, "kind": "crypto_casino", "confidence": 0.9, "text": "", "images": [2, 9, 2]}',
            [png("poster"), b"nope", png("checker")],
        )
        self.assertEqual(read.images, (2,))

    async def test_parses_and_clamps_the_answer(self):
        read = await self._read('{"scam": true, "kind": "made_up", "confidence": 3, "text": "WIN50"}')
        self.assertEqual(read, scam_images.AiRead(scam=True, kind="other_scam", confidence=1.0, text="WIN50"))

    async def test_unparsable_answer_is_none(self):
        self.assertIsNone(await self._read("not json"))

    async def test_undecodable_image_skips_the_call(self):
        with patch.object(scam_images.ai_client.client.messages, "create", AsyncMock()) as create:
            self.assertIsNone(await scam_images.ai_read([b"nope"], model="m"))
        create.assert_not_awaited()


class DHashTests(unittest.TestCase):
    def test_resized_copy_matches_and_different_image_does_not(self):
        known = scam_images.dhash(png("poster"))
        resized = scam_images.dhash_variants(png("poster", resize_to=(150, 100), fmt="JPEG"))  # smaller, re-encoded
        other = scam_images.dhash_variants(png("checker"))
        with patch.dict(scam_images._hashes, {1: known}, clear=True):
            self.assertEqual(scam_images.match_any(resized, 6)[0], 1)
            self.assertIsNone(scam_images.match_any(other, 6))

    def test_flat_hashes_never_match(self):
        with patch.dict(scam_images._hashes, {1: 0}, clear=True):
            self.assertIsNone(scam_images.match_any((0, 1), 6))

    def test_garbage_bytes_are_not_an_image(self):
        self.assertIsNone(scam_images.dhash(b"not an image"))
        self.assertEqual(scam_images.dhash_variants(b"not an image"), ())

    def test_framed_and_edge_cropped_copies_still_match(self):
        original = Image.open(io.BytesIO(png("poster")))
        framed = Image.new("L", (380, 280), 255)
        framed.paste(original, (40, 40))
        cropped = original.crop((30, 20, 270, 180))
        known = scam_images.dhash(png("poster"))
        other = scam_images.dhash(png("gradient"))
        with patch.dict(scam_images._hashes, {1: known, 2: other}, clear=True):
            for copy in (framed, cropped):
                buffer = io.BytesIO()
                copy.save(buffer, format="PNG")
                found = scam_images.match_any(scam_images.dhash_variants(buffer.getvalue()), 6)
                self.assertIsNotNone(found)
                self.assertEqual(found[0], 1)

    def test_db_round_trip_of_high_bit_hashes(self):
        value = (1 << 64) - 5
        self.assertLess(scam_images.to_db(value), 0)
        self.assertEqual(scam_images.from_db(scam_images.to_db(value)), value)

    def test_match_uses_distance_threshold(self):
        with patch.dict(scam_images._hashes, {1: 0b1111, 2: 1 << 40}, clear=True):
            self.assertEqual(scam_images.match(0b0111, max_distance=1), 1)
            self.assertIsNone(scam_images.match(0b0111, max_distance=0))

    def test_small_or_non_image_attachments_are_skipped(self):
        image = SimpleNamespace(content_type="image/png", width=640, height=480)
        self.assertTrue(scam_images.is_hashable(image))
        self.assertFalse(scam_images.is_hashable(SimpleNamespace(content_type="image/png", width=48, height=48)))
        self.assertFalse(scam_images.is_hashable(SimpleNamespace(content_type="text/plain", width=None, height=None)))

    def test_thumbnail_url_keeps_signature_params(self):
        url = scam_images._thumbnail_url("https://media.discordapp.net/a/b.png?ex=1&hm=abc&width=10")
        self.assertIn("ex=1", url)
        self.assertIn("hm=abc", url)
        self.assertIn("width=256", url)
        self.assertNotIn("width=10", url)



class FreshSuggestionTests(unittest.IsolatedAsyncioTestCase):
    settings = SimpleNamespace(moderation_emoji_limit=80)

    async def _run(self, changed_at, recent):
        pool = SimpleNamespace(fetch=AsyncMock(return_value=[{"target": "moderation_emoji_limit", "changed": changed_at}]))
        with patch.object(automod_hits, "get_pool", AsyncMock(return_value=pool)),                 patch.object(automod_hits, "filter_stats", AsyncMock(return_value=recent)):
            return await automod_hits.fresh_suggestions(1, [FilterStats("excessive_emoji", 8, 0, 3)], NOW, self.settings)

    async def test_knob_changed_in_window_is_judged_on_hits_since_the_change(self):
        later = NOW.replace(day=5)
        self.assertEqual(await self._run(later, [FilterStats("excessive_emoji", 2, 0, 0)]), [])
        (again,) = await self._run(later, [FilterStats("excessive_emoji", 4, 0, 3)])
        self.assertEqual((again.current, again.suggested), (80, 85))

    async def test_change_before_the_window_keeps_the_suggestion(self):
        (suggestion,) = await self._run(NOW.replace(year=2025), [])
        self.assertEqual(suggestion.suggested, 85)

class SuggestTests(unittest.TestCase):
    settings = SimpleNamespace(moderation_emoji_limit=70, moderation_zalgo_enabled=True)

    def test_noisy_filter_gets_a_loosening_suggestion(self):
        stats = [FilterStats("excessive_emoji", hits=10, confirmed=1, false_positives=4)]
        (suggestion,) = automod_hits.suggest(stats, self.settings)
        self.assertEqual((suggestion.setting, suggestion.current, suggestion.suggested), ("moderation_emoji_limit", 70, 75))

    def test_quiet_or_rarely_wrong_filters_are_left_alone(self):
        stats = [
            FilterStats("excessive_emoji", hits=100, confirmed=0, false_positives=5),  # 5% FP rate
            FilterStats("zalgo", hits=2, confirmed=0, false_positives=2),  # too few samples
        ]
        self.assertEqual(automod_hits.suggest(stats, self.settings), [])

    def test_list_based_filters_get_a_note(self):
        (suggestion,) = automod_hits.suggest([FilterStats("banned_word", 5, 0, 3)], self.settings)
        self.assertIsNone(suggestion.setting)
        self.assertIn("moderation_banned_words", suggestion.note)


def hit(**overrides) -> AutomodHit:
    values = dict(
        id=7, guild_id=1, user_id=5, reason="banned_word", action="delete", details=None, domains=(),
        image_hashes=(), scam_hash_id=None, warn_case_id=None, timed_out=False, alert_message_id=99,
        outcome=None, created_at=NOW,
    )
    values.update(overrides)
    return AutomodHit(**values)


class FeedbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_false_positive_undoes_warn_timeout_and_scam_hash(self):
        moderator = SimpleNamespace(id=2)
        bot = SimpleNamespace()
        with (
            patch("bulmaai.services.automod_hits.set_outcome", AsyncMock(return_value=True)),
            patch("bulmaai.services.mod_actions.end_case", AsyncMock(return_value=object())) as deactivate,
            patch("bulmaai.services.mod_actions.perform", AsyncMock()) as perform,
            patch("bulmaai.services.scam_images.remove", AsyncMock(return_value=True)) as remove,
            patch("bulmaai.services.scam_images.remove_by_note", AsyncMock(return_value=2)) as unlearn,
        ):
            undone = await automod_hits.mark_false_positive(
                bot, SimpleNamespace(id=1), hit(warn_case_id=3, timed_out=True, scam_hash_id=4), moderator
            )
        self.assertEqual(len(undone), 4)
        self.assertIn("2 auto-learned image(s) unlearned", undone)
        unlearn.assert_awaited_once_with("automod hit #7 (auto)")
        deactivate.assert_awaited_once_with(bot, 1, 3, ended_by=2, note="false positive")
        self.assertEqual(perform.await_args.kwargs["action"], "untimeout")
        remove.assert_awaited_once_with(4)

    async def test_false_positive_is_idempotent_and_reports_failed_untimeout(self):
        with patch("bulmaai.services.automod_hits.set_outcome", AsyncMock(return_value=False)):
            self.assertEqual(
                await automod_hits.mark_false_positive(None, SimpleNamespace(id=1), hit(), SimpleNamespace(id=2)),
                ["already marked as a false positive"],
            )
        with (
            patch("bulmaai.services.automod_hits.set_outcome", AsyncMock(return_value=True)),
            patch("bulmaai.services.mod_actions.perform", AsyncMock(side_effect=mod_actions.ModActionError("gone", 404))),
            patch("bulmaai.services.scam_images.remove_by_note", AsyncMock(return_value=0)),
        ):
            undone = await automod_hits.mark_false_positive(None, SimpleNamespace(id=1), hit(timed_out=True), SimpleNamespace(id=2))
        self.assertEqual(undone, ["timeout not removed: gone"])

    async def test_image_burst_auto_learn_tags_rows_for_unlearning(self):
        add = AsyncMock(return_value=1)
        with patch("bulmaai.services.scam_images.add", add):
            self.assertEqual(await automod_hits.auto_learn(7, (11, 22), bot_id=99), 2)
        self.assertEqual(
            [call.kwargs["note"] for call in add.await_args_list], ["automod hit #7 (auto)", "automod hit #7 (auto)"]
        )

    async def test_only_an_explicit_learn_adds_scam_images(self):
        add = AsyncMock(return_value=1)
        with (
            patch("bulmaai.services.automod_hits.set_outcome", AsyncMock(side_effect=[True, False])),
            patch("bulmaai.services.scam_images.add", add),
        ):
            self.assertEqual(await automod_hits.mark_confirmed(hit(image_hashes=(11, 12)), 2), 0)  # a ban click
            # Learn still works after an earlier confirmation (outcome already set).
            self.assertEqual(await automod_hits.mark_confirmed(hit(image_hashes=(11, 12)), 2, learn=True), 2)
        self.assertEqual(add.await_count, 2)
        self.assertEqual(add.await_args.kwargs["source"], "learned")

    async def test_update_hit_rejects_unknown_columns(self):
        with self.assertRaises(ValueError):
            await automod_hits.update_hit(1, outcome="confirmed")


if __name__ == "__main__":
    unittest.main()
