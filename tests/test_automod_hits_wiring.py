import asyncio
import os
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

# cogs.moderation imports services.mod_actions, whose import chain (mod_cases -> database.db)
# calls load_settings() at import time; these need to exist regardless of test run/discovery order.
os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

import discord
from discord.components import _component_factory

from bulmaai.cogs.moderation import _HUMAN_SHAPED_REASONS, _WARN_REASONS, ModerationCog, _Incident, edit_added_files
from bulmaai.services.mod_actions import ActionResult
from bulmaai.services.moderation import ImagePost, ModerationAction, ModerationDecision
from bulmaai.ui.mod_views import QUICK


class Role(int):
    pass


class FakeAttachment:
    def __init__(
        self,
        *,
        filename: str = "scam.png",
        content_type: str = "image/png",
        width: int = 800,
        height: int = 600,
        url: str = "https://cdn.discordapp.com/scam.png",
        proxy_url: str = "https://media.discordapp.net/scam.png",
        size: int = 1024,
        attachment_id: int = 0,
    ) -> None:
        self.id = attachment_id
        self.filename = filename
        self.content_type = content_type
        self.width = width
        self.height = height
        self.url = url
        self.proxy_url = proxy_url
        self.size = size


class FakeLogMessage:
    def __init__(self, message_id: int = 8888) -> None:
        self.id = message_id
        self.components: list = []
        self.edit_calls: list = []

    def show(self, view) -> None:
        self.components = [_component_factory(payload) for payload in view.to_components()]

    async def edit(self, **kwargs) -> None:
        self.edit_calls.append(kwargs)
        if "view" in kwargs:
            self.show(kwargs["view"])


class FakeLogChannel:
    def __init__(self) -> None:
        self.id = 500
        self.sent: list = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        message = FakeLogMessage()
        message.show(kwargs["view"])
        return message


def _guild_and_author(*, author_id: int = 3, guild_id: int = 1):
    me = SimpleNamespace(guild_permissions=SimpleNamespace(moderate_members=True), top_role=Role(5))
    guild = SimpleNamespace(id=guild_id, me=me, owner_id=999, get_channel=lambda _cid: None)

    class Author:
        id = author_id
        mention = f"<@{author_id}>"
        top_role = Role(1)
        guild_permissions = SimpleNamespace(administrator=False)

        async def timeout_for(self, duration, *, reason=None):
            self.timeouts.append((duration, reason))

    author = Author()
    author.guild = guild
    author.timeouts = []
    return guild, author


def _make_message(message_id: int, guild, author, *, channel_id: int = 10, attachments=None):
    return SimpleNamespace(
        id=message_id,
        guild=guild,
        channel=SimpleNamespace(id=channel_id, send=AsyncMock()),
        author=author,
        jump_url=f"https://discord.com/channels/{guild.id}/{channel_id}/{message_id}",
        attachments=attachments or [],
        delete=AsyncMock(),
    )


DEFAULT_SETTINGS = dict(
    moderation_image_burst_timeout_seconds=7 * 24 * 3600,
    moderation_image_burst_purge_seconds=600,
    moderation_image_burst_window_seconds=20,
    moderation_image_burst_count=3,
    moderation_log_channel_id=None,
    moderation_scam_images_enabled=True,
    moderation_disabled_filters=(),
    moderation_scam_images_enforce=False,
    moderation_scam_image_distance=6,
    moderation_scam_image_ai_enabled=False,
)


def _make_cog(*, log_channel: "FakeLogChannel | None" = None, **overrides) -> ModerationCog:
    cog = ModerationCog.__new__(ModerationCog)
    settings_kwargs = dict(DEFAULT_SETTINGS)
    if log_channel is not None:
        settings_kwargs["moderation_log_channel_id"] = 999
    settings_kwargs.update(overrides)
    settings = SimpleNamespace(**settings_kwargs)
    cog.bot = SimpleNamespace(settings=settings, get_channel=lambda _cid: log_channel)
    cog._recent_message_channels = {}
    cog._incidents = {}
    cog._recent_images = {}
    cog._pending_image_bursts = {}
    cog._record_case = AsyncMock()  # not under test here; automod_hits.* is what these tests cover
    return cog


class HitRecordingTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_incident_records_one_hit_and_later_stores_alert_message_id(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        log_channel = FakeLogChannel()
        cog = _make_cog(log_channel=log_channel)
        decision = ModerationDecision(
            action=ModerationAction.DELETE, reason="blocked_domain", domains=("evil.example",)
        )

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=42)) as record_hit,
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()) as update_hit,
            patch("bulmaai.services.mod_actions.perform", AsyncMock()),
        ):
            await cog._apply_decision(message, decision)

        record_hit.assert_awaited_once()
        kwargs = record_hit.call_args.kwargs
        self.assertEqual(kwargs["guild_id"], guild.id)
        self.assertEqual(kwargs["user_id"], author.id)
        self.assertEqual(kwargs["reason"], "blocked_domain")
        self.assertEqual(kwargs["action"], "delete")
        self.assertEqual(kwargs["domains"], ("evil.example",))
        incident = cog._incidents[(guild.id, author.id)]
        self.assertEqual(incident.hit_id, 42)
        update_hit.assert_any_call(42, alert_message_id=8888)

    async def test_second_message_in_the_same_incident_does_not_record_another_hit(self) -> None:
        guild, author = _guild_and_author()
        cog = _make_cog()
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="excessive_emoji")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=42)) as record_hit,
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
        ):
            await cog._apply_decision(_make_message(1, guild, author), decision)
            await cog._apply_decision(_make_message(2, guild, author), decision)

        record_hit.assert_awaited_once()
        incident = cog._incidents[(guild.id, author.id)]
        self.assertEqual(incident.hits, 2)
        self.assertEqual(incident.hit_id, 42)


class DbFailureResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_record_hit_failure_does_not_stop_the_delete(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="excessive_emoji")

        with patch(
            "bulmaai.services.automod_hits.record_hit", AsyncMock(side_effect=RuntimeError("db down"))
        ):
            await cog._apply_decision(message, decision)

        message.delete.assert_awaited_once()
        incident = cog._incidents[(guild.id, author.id)]
        self.assertIsNone(incident.hit_id)
        self.assertEqual(incident.deleted, 1)


class WarnStrikeHitTests(unittest.IsolatedAsyncioTestCase):
    async def test_warn_strike_stores_warn_case_id(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="banned_word", details="matched 'x'")
        result = ActionResult(action="warn", case_id=55)

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=9)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()) as update_hit,
            patch("bulmaai.services.mod_actions.perform", AsyncMock(return_value=result)),
        ):
            await cog._apply_decision(message, decision)

        update_hit.assert_any_call(9, warn_case_id=55)
        incident = cog._incidents[(guild.id, author.id)]
        self.assertFalse(incident.timed_out)

    async def test_warn_strike_escalation_timeout_marks_the_hit_timed_out(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="banned_word")
        escalation = ActionResult(action="timeout", case_id=56)
        result = ActionResult(action="warn", case_id=55, escalation=escalation)

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=9)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()) as update_hit,
            patch("bulmaai.services.mod_actions.perform", AsyncMock(return_value=result)),
        ):
            await cog._apply_decision(message, decision)

        update_hit.assert_any_call(9, warn_case_id=55, timed_out=True)
        incident = cog._incidents[(guild.id, author.id)]
        # A false positive later must be able to undo this escalation too.
        self.assertTrue(incident.timed_out)


class AutomodTimeoutHitTests(unittest.IsolatedAsyncioTestCase):
    async def test_automod_timeout_marks_the_hit_timed_out(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        decision = ModerationDecision(action=ModerationAction.TIMEOUT, reason="link burst", details="5 events in 60s")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=9)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()) as update_hit,
        ):
            await cog._apply_decision(message, decision)

        self.assertTrue(author.timeouts)
        update_hit.assert_any_call(9, timed_out=True, action="timeout")
        incident = cog._incidents[(guild.id, author.id)]
        self.assertTrue(incident.timed_out)


class ScamImageEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def test_skipped_entirely_when_the_list_is_empty(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author, attachments=[FakeAttachment()])
        cog = _make_cog()

        with (
            patch("bulmaai.services.scam_images.is_empty", return_value=True),
            patch("bulmaai.services.scam_images.hash_variants", AsyncMock()) as hash_variants,
        ):
            result = await cog._evaluate_scam_images(message)

        self.assertIsNone(result)
        hash_variants.assert_not_awaited()

    async def test_shadow_mode_match_alerts_without_deleting(self) -> None:
        guild, author = _guild_and_author()
        attachment = FakeAttachment()
        message = _make_message(1, guild, author, attachments=[attachment])
        cog = _make_cog(moderation_scam_images_enforce=False)

        with (
            patch("bulmaai.services.scam_images.is_empty", return_value=False),
            patch("bulmaai.services.scam_images.is_hashable", return_value=True),
            patch("bulmaai.services.scam_images.hash_variants", AsyncMock(return_value=(0x0F0F0F0F0F0F0F0F,))),
            patch.dict("bulmaai.services.scam_images._hashes", {7: 0x0F0F0F0F0F0F0F0F}, clear=True),
            patch("bulmaai.services.scam_images.note_hit", AsyncMock()) as note_hit,
        ):
            result = await cog._evaluate_scam_images(message)

        self.assertIsNotNone(result)
        decision, value = result
        self.assertEqual(value, 0x0F0F0F0F0F0F0F0F)
        self.assertEqual(decision.action, ModerationAction.ALERT)
        self.assertEqual(decision.reason, "scam_image")
        self.assertEqual(decision.scam_hash_id, 7)
        note_hit.assert_awaited_once_with(7)

    async def test_forwarded_images_are_hashed(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        message.snapshots = [SimpleNamespace(message=SimpleNamespace(content="", attachments=[FakeAttachment()]))]
        cog = _make_cog(moderation_scam_images_enforce=True)

        with (
            patch("bulmaai.services.scam_images.is_empty", return_value=False),
            patch("bulmaai.services.scam_images.hash_variants", AsyncMock(return_value=(0x0F0F0F0F0F0F0F0F,))),
            patch.dict("bulmaai.services.scam_images._hashes", {7: 0x0F0F0F0F0F0F0F0F}, clear=True),
            patch("bulmaai.services.scam_images.note_hit", AsyncMock()),
        ):
            result = await cog._evaluate_scam_images(message)

        self.assertIsNotNone(result)
        self.assertEqual(result[0].scam_hash_id, 7)

    async def test_enforce_mode_match_deletes(self) -> None:
        guild, author = _guild_and_author()
        attachment = FakeAttachment()
        message = _make_message(1, guild, author, attachments=[attachment])
        cog = _make_cog(moderation_scam_images_enforce=True)

        with (
            patch("bulmaai.services.scam_images.is_empty", return_value=False),
            patch("bulmaai.services.scam_images.is_hashable", return_value=True),
            patch("bulmaai.services.scam_images.hash_variants", AsyncMock(return_value=(0x0F0F0F0F0F0F0F0F,))),
            patch.dict("bulmaai.services.scam_images._hashes", {7: 0x0F0F0F0F0F0F0F0F}, clear=True),
            patch("bulmaai.services.scam_images.note_hit", AsyncMock()),
        ):
            result = await cog._evaluate_scam_images(message)

        self.assertIsNotNone(result)
        decision, _value = result
        self.assertEqual(decision.action, ModerationAction.DELETE)
        self.assertEqual(decision.reason, "scam_image")


class ScamCheckPrecedenceTests(unittest.TestCase):
    def test_shadow_mode_never_replaces_an_image_burst(self) -> None:
        from bulmaai.cogs.moderation import IMAGE_BURST_REASON, scam_check_applies

        burst = ModerationDecision(action=ModerationAction.TIMEOUT, reason=IMAGE_BURST_REASON)
        self.assertFalse(scam_check_applies(burst, enforcing=False))
        self.assertTrue(scam_check_applies(burst, enforcing=True))
        self.assertTrue(scam_check_applies(ModerationDecision.allow(), enforcing=False))
        link = ModerationDecision(action=ModerationAction.DELETE, reason="blocked_domain")
        self.assertFalse(scam_check_applies(link, enforcing=True))

    def test_a_deleted_scam_sprayed_across_channels_or_in_a_burst_times_out(self) -> None:
        from bulmaai.cogs.moderation import scam_spray

        delete = ModerationDecision(action=ModerationAction.DELETE, reason="scam_image", details="matches #7")
        self.assertIs(scam_spray(delete, 1), delete)
        self.assertEqual(scam_spray(delete, 2).action, ModerationAction.TIMEOUT)
        self.assertEqual(scam_spray(delete, 2).details, "matches #7, posted in 2 channels")
        self.assertEqual(scam_spray(delete, 1, burst=True).action, ModerationAction.TIMEOUT)
        alert = ModerationDecision(action=ModerationAction.ALERT, reason="scam_image")
        self.assertIs(scam_spray(alert, 5, burst=True), alert)

    def test_spread_counts_channels_with_the_same_file(self) -> None:
        from bulmaai.services.moderation import AttachmentInfo, MessageSignal

        cog = _make_cog()
        now = time.monotonic()
        same, other = (2048, 800, 600), (999, 800, 600)
        cog._recent_images = {(1, 3): {
            1: ImagePost(posted_at=now - 300, channel_id=10, signatures=(same,)),
            2: ImagePost(posted_at=now - 900, channel_id=11, signatures=(same,)),  # older than the purge window
            3: ImagePost(posted_at=now, channel_id=12, signatures=(other,)),
            4: ImagePost(posted_at=now, channel_id=13, signatures=(same,)),
        }}
        signal = MessageSignal(guild_id=1, channel_id=13, author_id=3, content="", attachments=(
            AttachmentInfo(filename="image.png", content_type="image/png", size=2048, width=800, height=600),
        ))
        self.assertEqual(cog._spread_channels(signal), 2)


class ScamImageAiTests(unittest.IsolatedAsyncioTestCase):
    def _cog(self, **overrides) -> ModerationCog:
        settings = dict(
            moderation_scam_image_ai_enabled=True,
            moderation_scam_image_ai_member_days=14,
            ai_vision_model="claude-haiku-5-5",
        )
        settings.update(overrides)
        cog = _make_cog(**settings)
        cog._scam_ai_reads = {}
        cog._scam_ai_tasks = set()
        return cog

    def _message(self, *, joined_days_ago: int, images: int = 1, content: str = ""):
        guild, author = _guild_and_author()
        author.joined_at = discord.utils.utcnow() - timedelta(days=joined_days_ago)
        attachments = [FakeAttachment(url=f"https://cdn.discordapp.com/{i}.png") for i in range(images)]
        message = _make_message(1, guild, author, attachments=attachments)
        message.content = content
        return message

    def test_reads_only_newer_members_within_the_per_member_cap(self) -> None:
        cog = self._cog()
        with patch("bulmaai.services.ai_budget.is_paused", return_value=False):
            self.assertEqual(cog._scam_ai_targets(self._message(joined_days_ago=30), frozenset()), [])
            newcomer = self._message(joined_days_ago=1)
            picks = [cog._scam_ai_targets(newcomer, frozenset()) for _ in range(4)]
            self.assertEqual(sum(bool(pick) for pick in picks), 3)
            self.assertEqual(self._cog()._scam_ai_targets(newcomer, frozenset({"scam_image_ai"})), [])
            self.assertTrue(self._cog(moderation_scam_image_ai_member_days=0)._scam_ai_targets(
                self._message(joined_days_ago=900), frozenset()
            ))
        with patch("bulmaai.services.ai_budget.is_paused", return_value=True):
            self.assertEqual(self._cog()._scam_ai_targets(self._message(joined_days_ago=1), frozenset()), [])

    def test_hijacked_old_accounts_are_read_when_the_post_is_scam_shaped(self) -> None:
        with patch("bulmaai.services.ai_budget.is_paused", return_value=False):
            gallery = self._message(joined_days_ago=900, images=6, content="Bro,")
            self.assertEqual(len(self._cog()._scam_ai_targets(gallery, frozenset())), 4)
            for quiet in (
                self._message(joined_days_ago=900, images=1, content=""),
                self._message(joined_days_ago=900, images=3, content="look at my new base, took me three whole days"),
            ):
                self.assertEqual(self._cog()._scam_ai_targets(quiet, frozenset()), [])
            reposted = self._message(joined_days_ago=900, images=1, content="check this out")
            self.assertEqual(len(self._cog()._scam_ai_targets(reposted, frozenset(), spread=2)), 1)

    def test_files_added_by_an_edit_are_read_whoever_posted_them(self) -> None:
        quiet = self._message(joined_days_ago=900, images=1, content="look at my new base, took me three whole days")
        with patch("bulmaai.services.ai_budget.is_paused", return_value=False):
            self.assertEqual(self._cog()._scam_ai_targets(quiet, frozenset()), [])
            self.assertEqual(len(self._cog()._scam_ai_targets(quiet, frozenset(), edit_files=True)), 1)
            capped = self._cog()
            picks = [capped._scam_ai_targets(quiet, frozenset(), edit_files=True) for _ in range(4)]
            self.assertEqual(sum(bool(pick) for pick in picks), 3)
            self.assertEqual(self._cog()._scam_ai_targets(quiet, frozenset({"scam_image_ai"}), edit_files=True), [])
            off = self._cog(moderation_scam_image_ai_enabled=False)
            self.assertEqual(off._scam_ai_targets(quiet, frozenset(), edit_files=True), [])
        with patch("bulmaai.services.ai_budget.is_paused", return_value=True):
            self.assertEqual(self._cog()._scam_ai_targets(quiet, frozenset(), edit_files=True), [])

    def test_forwarded_images_are_read(self) -> None:
        message = self._message(joined_days_ago=1, images=0)
        message.snapshots = [SimpleNamespace(message=SimpleNamespace(content="", attachments=[FakeAttachment()]))]
        with patch("bulmaai.services.ai_budget.is_paused", return_value=False):
            self.assertEqual(len(self._cog()._scam_ai_targets(message, frozenset())), 1)

    async def _check(self, confidence: float, *, spread: int = 0):
        from bulmaai.services.scam_images import AiRead

        cog = self._cog()
        message = self._message(joined_days_ago=1)
        message.add_reaction = AsyncMock()
        incident = SimpleNamespace(hit_id=42)

        async def apply(flagged, decision):
            cog._incidents[(flagged.guild.id, flagged.author.id)] = incident

        cog._apply_decision = AsyncMock(side_effect=apply)
        cog._add_image_hashes = AsyncMock()
        cog._auto_learn = AsyncMock()
        cog._update_hit_best_effort = AsyncMock()
        read = AiRead(scam=True, kind="crypto_casino", confidence=confidence, text="promo code\nWIN50")
        with (
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=b"img")),
            patch("bulmaai.services.scam_images.ai_read", AsyncMock(return_value=read)),
            patch("bulmaai.services.scam_images.dhash", return_value=0xF0F0),
        ):
            await cog._scam_ai_check(message, message.attachments, spread=spread)
        return cog, message, incident

    async def test_sure_scam_posted_in_two_channels_times_out(self) -> None:
        cog, _message, incident = await self._check(0.8, spread=2)

        decision = cog._apply_decision.await_args.args[1]
        self.assertEqual(decision.action, ModerationAction.TIMEOUT)
        self.assertIn("posted in 2 channels", decision.details)
        cog._auto_learn.assert_awaited_once_with(incident)

    async def test_only_the_images_the_ai_picked_are_learned(self) -> None:
        from bulmaai.services.scam_images import AiRead

        cog = self._cog()
        message = self._message(joined_days_ago=900, images=2, content="Bro,")
        incident = SimpleNamespace(hit_id=42)

        async def apply(flagged, decision):
            cog._incidents[(flagged.guild.id, flagged.author.id)] = incident

        cog._apply_decision = AsyncMock(side_effect=apply)
        cog._add_image_hashes = AsyncMock()
        cog._auto_learn = AsyncMock()
        read = AiRead(scam=True, kind="crypto_casino", confidence=0.95, text="WIN50", images=(1,))
        with (
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(side_effect=[b"real", b"scam"])),
            patch("bulmaai.services.scam_images.ai_read", AsyncMock(return_value=read)) as ai_read,
            patch("bulmaai.services.scam_images.dhash", side_effect={b"real": 0xAAAA, b"scam": 0x5555}.get),
        ):
            await cog._scam_ai_check(message, message.attachments)

        self.assertEqual(ai_read.await_args.args[0], [b"real", b"scam"])
        cog._add_image_hashes.assert_awaited_once_with(incident, (0x5555,))

    async def test_a_failed_fetch_still_reads_the_other_images(self) -> None:
        cog = self._cog()
        cog._apply_decision = AsyncMock()
        message = self._message(joined_days_ago=1, images=2)
        with (
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(side_effect=[RuntimeError("cdn"), b"img"])),
            patch("bulmaai.services.scam_images.ai_read", AsyncMock(return_value=None)) as ai_read,
        ):
            await cog._scam_ai_check(message, message.attachments)

        self.assertEqual(ai_read.await_args.args[0], [b"img"])

    async def test_likely_scam_in_two_channels_still_only_alerts(self) -> None:
        cog, _message, _incident = await self._check(0.75, spread=2)

        self.assertEqual(cog._apply_decision.await_args.args[1].action, ModerationAction.ALERT)

    async def test_likely_scam_alerts_and_reacts_for_staff(self) -> None:
        cog, message, incident = await self._check(0.75)

        decision = cog._apply_decision.await_args.args[1]
        self.assertEqual(decision.action, ModerationAction.ALERT)
        self.assertEqual(decision.reason, "scam_image_ai")
        self.assertIn("crypto casino", decision.details)
        self.assertIn("promo code WIN50", decision.details)
        cog._add_image_hashes.assert_awaited_once_with(incident, (0xF0F0,))
        cog._update_hit_best_effort.assert_awaited_once_with(42, message_id=message.id)
        self.assertEqual([call.args[0] for call in message.add_reaction.await_args_list], ["🗑️", "✅"])
        cog._auto_learn.assert_not_awaited()

    async def test_a_near_miss_read_alerts_staff_to_review_and_teach(self) -> None:
        cog, message, incident = await self._check(0.5)

        decision = cog._apply_decision.await_args.args[1]
        self.assertEqual(decision.action, ModerationAction.ALERT)
        self.assertEqual(decision.reason, "scam_image_ai")
        self.assertIn("50% sure", decision.details)
        cog._add_image_hashes.assert_awaited_once_with(incident, (0xF0F0,))
        self.assertEqual([call.args[0] for call in message.add_reaction.await_args_list], ["🗑️", "✅"])
        cog._auto_learn.assert_not_awaited()

    async def test_sure_scam_is_deleted_and_learned_without_reactions(self) -> None:
        cog, message, incident = await self._check(0.8)

        self.assertEqual(cog._apply_decision.await_args.args[1].action, ModerationAction.DELETE)
        cog._add_image_hashes.assert_awaited_once_with(incident, (0xF0F0,))
        cog._auto_learn.assert_awaited_once_with(incident)
        message.add_reaction.assert_not_awaited()

    async def test_unsure_or_clean_reads_do_nothing(self) -> None:
        from bulmaai.services.scam_images import AiRead

        for read in (
            AiRead(scam=True, kind="giveaway", confidence=0.49, text="free"),
            AiRead(scam=False, kind="none", confidence=0.95, text=""),
            None,
        ):
            cog = self._cog()
            cog._apply_decision = AsyncMock()
            message = self._message(joined_days_ago=1)
            with (
                patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=b"img")),
                patch("bulmaai.services.scam_images.ai_read", AsyncMock(return_value=read)),
            ):
                await cog._scam_ai_check(message, message.attachments)
            cog._apply_decision.assert_not_awaited()


class ScamSprayEndToEndTests(unittest.IsolatedAsyncioTestCase):
    """A hijacked older member posting known scam images, or editing them into a plain message, through
    _inspect_message / on_raw_message_edit."""

    def setUp(self) -> None:
        from unittest.mock import MagicMock

        from bulmaai.services.moderation import ModerationConfig, ModerationState

        self.guild, _ = _guild_and_author()
        author = MagicMock(spec=discord.Member)
        author.id, author.bot, author.guild, author.roles = 3, False, self.guild, []
        author.top_role, author.joined_at = Role(1), discord.utils.utcnow() - timedelta(days=900)
        author.guild_permissions = SimpleNamespace(administrator=False, mention_everyone=False)
        author.timeout_for = AsyncMock()
        self.author = author
        cog = _make_cog(
            moderation_enabled=True,
            moderation_scam_images_enforce=True,
            moderation_filter_rules="",
            moderation_scam_image_ai_enabled=False,
        )
        cog._state, cog._phishdestroy, cog._scam_ai_tasks = ModerationState(), None, set()
        cog._is_exempt = lambda *_: False
        cog._decision_config = lambda *_: ModerationConfig()
        cog._remove_scammer = AsyncMock(return_value=("softban", "softbanned, DM sent"))
        self.cog = cog

    def post(self, message_id: int, channel_id: int, *sizes: int):
        attachments = [
            FakeAttachment(
                size=size, url=f"https://cdn.discordapp.com/{size}.png", attachment_id=message_id * 100 + position
            )
            for position, size in enumerate(sizes)
        ]
        message = _make_message(message_id, self.guild, self.author, channel_id=channel_id, attachments=attachments)
        message.content, message.raw_mentions, message.raw_role_mentions = "Bro,", [], []
        message.edited_at = None
        message.created_at = discord.utils.utcnow()
        return message

    @staticmethod
    def edit(after, before=None):
        """The raw edit event for `after`; `before` is the cached original (None = not in the cache)."""
        after.edited_at = discord.utils.utcnow()
        return SimpleNamespace(new_message=after, cached_message=before)

    async def inspect(self, *events) -> None:
        with (
            patch("bulmaai.services.scam_images.is_empty", return_value=False),
            patch(
                "bulmaai.services.scam_images.hash_variants", AsyncMock(return_value=(0x0F0F0F0F0F0F0F0F,))
            ) as hashed,
            patch.dict("bulmaai.services.scam_images._hashes", {7: 0x0F0F0F0F0F0F0F0F}, clear=True),
            patch("bulmaai.services.scam_images.note_hit", AsyncMock()),
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=42)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
        ):
            self.hashed = hashed
            for event in events:
                if hasattr(event, "new_message"):
                    await self.cog.on_raw_message_edit(event)
                else:
                    await self.cog._inspect_message(event)

    def incident(self):
        return self.cog._incidents[(self.guild.id, self.author.id)]

    async def test_known_scam_reposted_in_a_second_channel_softbans_the_hijacked_account(self) -> None:
        first = self.post(1, 10, 2048)
        await self.inspect(first)
        first.delete.assert_awaited_once()
        self.cog._remove_scammer.assert_not_awaited()

        await self.inspect(self.post(2, 11, 2048))

        self.cog._remove_scammer.assert_awaited_once()
        self.author.timeout_for.assert_not_awaited()
        self.assertEqual(self.incident().decision.action, ModerationAction.TIMEOUT)
        self.assertIn("posted in 2 channels", self.incident().decision.details)

    async def test_a_known_scam_in_an_unconfirmed_burst_is_only_deleted(self) -> None:
        await self.inspect(self.post(1, 10, 100, 200), self.post(2, 10, 300))

        self.author.timeout_for.assert_not_awaited()
        self.assertEqual(self.incident().decision.action, ModerationAction.DELETE)

    async def test_a_known_scam_in_a_confirmed_burst_softbans_at_once(self) -> None:
        await self.inspect(self.post(1, 10, 100, 200), self.post(2, 11, 300))

        self.cog._remove_scammer.assert_awaited_once()
        self.author.timeout_for.assert_not_awaited()
        self.assertIn("in an image burst", self.incident().decision.details)

    async def test_a_known_scam_edited_into_a_plain_message_is_deleted(self) -> None:
        plain = self.post(1, 10)
        await self.inspect(plain)
        plain.delete.assert_not_awaited()

        after = self.post(1, 10, 2048)
        await self.inspect(self.edit(after, before=plain))

        after.delete.assert_awaited_once()

    async def test_a_known_scam_edited_into_an_uncached_message_is_deleted(self) -> None:
        after = self.post(1, 10, 2048)

        await self.inspect(self.edit(after, before=None))

        after.delete.assert_awaited_once()

    async def test_known_scams_edited_into_two_channels_softban_the_account(self) -> None:
        first, second = self.post(1, 10), self.post(2, 11)
        await self.inspect(first, second)

        await self.inspect(self.edit(self.post(1, 10, 2048), before=first))
        self.cog._remove_scammer.assert_not_awaited()
        await self.inspect(self.edit(self.post(2, 11, 2048), before=second))

        self.cog._remove_scammer.assert_awaited_once()
        self.author.timeout_for.assert_not_awaited()
        self.assertIn("posted in 2 channels", self.incident().decision.details)

    async def test_an_edit_that_adds_unknown_images_goes_to_the_ai_check(self) -> None:
        self.cog._scam_ai_targets = MagicMock(return_value=["image"])
        self.cog._scam_ai_check = AsyncMock()
        after = self.post(1, 10, 2048)

        with patch("bulmaai.services.scam_images.match_any", return_value=None):
            await self.inspect(self.edit(after, before=None))
        await asyncio.sleep(0)

        self.cog._scam_ai_targets.assert_called_once()
        self.assertTrue(self.cog._scam_ai_targets.call_args.kwargs["edit_files"])
        self.cog._scam_ai_check.assert_awaited_once()
        self.assertEqual(self.cog._scam_ai_check.await_args.kwargs["spread"], 1)
        after.delete.assert_not_awaited()

    async def test_an_edit_adding_one_unknown_image_is_read_by_the_ai_but_the_same_new_post_is_not(self) -> None:
        settings = self.cog.bot.settings
        settings.moderation_scam_image_ai_enabled, settings.moderation_scam_image_ai_member_days = True, 14
        self.cog._scam_ai_reads, self.cog._scam_ai_check = {}, AsyncMock()
        text = "totally normal message about my new base and how it took me three whole days"
        posted, edited = self.post(1, 10, 2048), self.post(2, 10, 3072)
        posted.content = edited.content = text

        with (
            patch("bulmaai.services.scam_images.match_any", return_value=None),
            patch("bulmaai.services.ai_budget.is_paused", return_value=False),
        ):
            await self.inspect(posted)
            await asyncio.sleep(0)
            self.cog._scam_ai_check.assert_not_awaited()
            await self.inspect(self.edit(edited, before=None))
            await asyncio.sleep(0)

        self.cog._scam_ai_check.assert_awaited_once()
        self.assertEqual(self.cog._scam_ai_check.await_args.args[0], edited)

    async def test_a_typo_fix_on_an_image_message_is_not_checked_as_a_new_post(self) -> None:
        self.cog._scam_ai_targets = MagicMock(return_value=["image"])
        original = self.post(1, 10, 2048)
        after = self.post(1, 10)
        after.attachments, after.content = original.attachments, "Bro, fixed"

        await self.inspect(self.edit(after, before=original))

        self.hashed.assert_not_awaited()
        self.cog._scam_ai_targets.assert_not_called()
        after.delete.assert_not_awaited()

    async def test_edits_that_add_images_count_toward_an_image_burst(self) -> None:
        self.cog._confirm_then_apply_image_burst = AsyncMock()
        first, second = self.post(1, 10), self.post(2, 11)
        await self.inspect(first, second)

        with patch("bulmaai.services.scam_images.match_any", return_value=None):
            await self.inspect(self.edit(self.post(1, 10, 100, 200), before=first))
            self.cog._confirm_then_apply_image_burst.assert_not_awaited()
            await self.inspect(self.edit(self.post(2, 11, 300, 400), before=second))

        self.cog._confirm_then_apply_image_burst.assert_awaited_once()

    async def test_a_files_edit_does_not_count_its_text_a_second_time(self) -> None:
        from bulmaai.services.moderation import ModerationConfig

        self.cog._decision_config = lambda *_: ModerationConfig(fast_message_count=8)
        plain = self.post(1, 10)
        await self.inspect(plain)
        key = (self.guild.id, self.author.id)
        self.assertEqual(len(self.cog._state.fast_message_events[key]), 1)

        await self.inspect(self.edit(self.post(1, 10, 2048), before=plain))

        self.assertEqual(len(self.cog._state.fast_message_events[key]), 1)

    async def test_an_old_uncached_message_being_touched_up_is_not_checked_as_a_new_post(self) -> None:
        after = self.post(1, 10, 2048)
        after.created_at = discord.utils.utcnow() - timedelta(hours=1)

        await self.inspect(self.edit(after, before=None))

        self.hashed.assert_not_awaited()
        after.delete.assert_not_awaited()

    async def test_an_embed_update_of_a_never_edited_message_is_not_checked_as_a_new_post(self) -> None:
        after = self.post(1, 10, 2048)
        event = SimpleNamespace(new_message=after, cached_message=None)

        await self.inspect(event)

        self.hashed.assert_not_awaited()
        after.delete.assert_not_awaited()


class EditAddedFilesTests(unittest.TestCase):
    @staticmethod
    def message(*ids: int, edited: bool = True, age_seconds: float = 5):
        attachments = [FakeAttachment(attachment_id=i) for i in ids]
        return SimpleNamespace(
            attachments=attachments,
            edited_at=object() if edited else None,
            created_at=discord.utils.utcnow() - timedelta(seconds=age_seconds),
        )

    def test_cached_original_decides_by_attachment_id(self) -> None:
        def check(before, after) -> bool:
            return edit_added_files(before, after, max_age=600)

        self.assertTrue(check(self.message(), self.message(7)))
        self.assertTrue(check(self.message(1), self.message(1, 2)))
        self.assertTrue(check(self.message(1), self.message(2)))
        self.assertFalse(check(self.message(1, 2), self.message(1, 2)))
        self.assertFalse(check(self.message(1, 2), self.message(1)))
        self.assertFalse(check(self.message(), self.message()))
        self.assertTrue(check(self.message(), self.message(7, age_seconds=86400)))

    def test_without_the_original_a_young_edited_message_with_files_counts(self) -> None:
        def check(after) -> bool:
            return edit_added_files(None, after, max_age=600)

        self.assertTrue(check(self.message(5)))
        self.assertTrue(check(self.message(5, age_seconds=599)))
        self.assertFalse(check(self.message()))
        self.assertFalse(check(self.message(5, edited=False)))
        self.assertFalse(check(self.message(5, age_seconds=601)))


class ScamImageReasonClassificationTests(unittest.TestCase):
    def test_scam_image_is_not_human_shaped_or_a_warn_reason(self) -> None:
        # scam_image is spam-shaped: it must keep the long escalation timeout and never trigger
        # a warn strike, unlike the human-authored filters.
        self.assertNotIn("scam_image", _HUMAN_SHAPED_REASONS)
        self.assertNotIn("scam_image", _WARN_REASONS)


class ImageBurstHashStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirmed_burst_stores_image_hashes_on_the_hit(self) -> None:
        from bulmaai.cogs import moderation as moderation_cog

        self.addCleanup(
            setattr, moderation_cog, "IMAGE_BURST_CONFIRM_SECONDS", moderation_cog.IMAGE_BURST_CONFIRM_SECONDS
        )
        moderation_cog.IMAGE_BURST_CONFIRM_SECONDS = 0.01

        guild, author = _guild_and_author()
        attachment1 = FakeAttachment(filename="a.png")
        attachment2 = FakeAttachment(filename="b.png")
        message1 = _make_message(1, guild, author, channel_id=10, attachments=[attachment1])
        message2 = _make_message(2, guild, author, channel_id=11, attachments=[attachment2])

        cog = _make_cog(log_channel=FakeLogChannel())
        now = time.monotonic()
        cog._recent_images = {
            (guild.id, author.id): {
                0: ImagePost(posted_at=now, channel_id=10, signatures=((1, 1, 1),)),
                1: ImagePost(posted_at=now, channel_id=11, signatures=((2, 2, 2),)),
            }
        }
        decision = ModerationDecision(action=ModerationAction.TIMEOUT, reason="image burst", details="3 images")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=77)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()) as update_hit,
            patch("bulmaai.services.scam_images.is_hashable", return_value=True),
            patch("bulmaai.services.scam_images.hash_attachment", AsyncMock(side_effect=[111, 222])),
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=b"fake-bytes")),
        ):
            await asyncio.gather(
                cog._confirm_then_apply_image_burst(message1, decision),
                cog._confirm_then_apply_image_burst(message2, decision),
            )

        hash_updates = [call for call in update_hit.await_args_list if "image_hashes" in call.kwargs]
        self.assertTrue(hash_updates, "expected an update_hit(image_hashes=...) call")
        self.assertEqual(hash_updates[0].args[0], 77)
        self.assertEqual(set(hash_updates[0].kwargs["image_hashes"]), {111, 222})
        incident = cog._incidents[(guild.id, author.id)]
        self.assertEqual(set(incident.image_hashes), {111, 222})
        self.assertFalse(incident.auto_learned, "a burst the AI didn't call a scam is never learned")


class QuickActionsViewTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_image_alert_uses_falsepos_not_dismiss(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        incident = _Incident(
            decision=ModerationDecision(action=ModerationAction.DELETE, reason="blocked_domain"),
            first_message=message,
        )

        buttons = ModerationCog._quick_action_buttons_for(incident)

        self.assertEqual(
            [button.custom_id for button in buttons],
            [f"{QUICK}:timeout:{author.id}", f"{QUICK}:ban:{author.id}", f"{QUICK}:falsepos:{author.id}"],
        )

    async def test_timed_out_incident_offers_untimeout(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        incident = _Incident(
            decision=ModerationDecision(action=ModerationAction.TIMEOUT, reason="link burst"),
            first_message=message,
            timed_out=True,
        )

        buttons = ModerationCog._quick_action_buttons_for(incident)

        self.assertEqual(
            [button.custom_id for button in buttons],
            [f"{QUICK}:untimeout:{author.id}", f"{QUICK}:ban:{author.id}", f"{QUICK}:falsepos:{author.id}"],
        )

    async def test_image_alert_offers_learn_with_the_flagged_message_as_its_target(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(5, guild, author, channel_id=20, attachments=[FakeAttachment()])
        incident = _Incident(
            decision=ModerationDecision(action=ModerationAction.DELETE, reason="scam_image"),
            first_message=message,
        )

        buttons = ModerationCog._quick_action_buttons_for(incident)

        self.assertEqual(
            [button.custom_id for button in buttons],
            [
                f"{QUICK}:timeout:{author.id}",
                f"{QUICK}:ban:{author.id}",
                f"{QUICK}:learn:{author.id}:20:5",
                f"{QUICK}:falsepos:{author.id}",
            ],
        )


def _texts(components) -> list[str]:
    return [c.content for c in ModerationCog._walk_components(components) if getattr(c, "content", None)]


class ImageAlertPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_send_log_uploads_previews_and_shows_them_in_a_gallery(self) -> None:
        guild, author = _guild_and_author()
        attachments = [
            FakeAttachment(filename="scam.png", url="https://cdn/1.png"),
            FakeAttachment(filename="scam.png", url="https://cdn/2.png"),
        ]
        message = _make_message(1, guild, author, channel_id=10, attachments=attachments)
        log_channel = FakeLogChannel()
        cog = _make_cog(log_channel=log_channel)
        decision = ModerationDecision(
            action=ModerationAction.DELETE,
            reason="scam_image",
            details="matches known scam image #7 (2 bits apart)",
        )

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=1)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=b"bytes")) as fetch_preview,
            patch.object(ModerationCog, "_user_snapshot", AsyncMock(return_value="snap")),
        ):
            await cog._apply_decision(message, decision)

        self.assertEqual(fetch_preview.await_count, 2)
        sent_kwargs = log_channel.sent[0]
        self.assertEqual([f.filename for f in sent_kwargs["files"]], ["scam.png", "1_scam.png"])
        gallery = next(c for c in ModerationCog._walk_components(self._components(sent_kwargs)) if getattr(c, "items", None))
        self.assertEqual(
            [item.media.url for item in gallery.items], ["attachment://scam.png", "attachment://1_scam.png"]
        )
        container = sent_kwargs["view"].children[0]
        custom_ids = [child.custom_id for child in container.get_item(902).children]
        self.assertNotIn(f"{QUICK}:learn:{author.id}:10:1", custom_ids)  # the message is already deleted
        self.assertIn(f"{QUICK}:falsepos:{author.id}", custom_ids)

    @staticmethod
    def _components(sent_kwargs):
        return [_component_factory(payload) for payload in sent_kwargs["view"].to_components()]

    async def test_failed_preview_fetch_still_sends_the_alert(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author, attachments=[FakeAttachment()])
        log_channel = FakeLogChannel()
        cog = _make_cog(log_channel=log_channel)
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="scam_image")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=1)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=None)),
            patch.object(ModerationCog, "_user_snapshot", AsyncMock(return_value="snap")),
        ):
            await cog._apply_decision(message, decision)

        self.assertEqual(len(log_channel.sent), 1)
        self.assertNotIn("files", log_channel.sent[0])

    async def test_debounced_update_carries_the_gallery_forward(self) -> None:
        from bulmaai.cogs import moderation as moderation_cog

        self.addCleanup(
            setattr, moderation_cog, "LOG_UPDATE_DEBOUNCE_SECONDS", moderation_cog.LOG_UPDATE_DEBOUNCE_SECONDS
        )
        moderation_cog.LOG_UPDATE_DEBOUNCE_SECONDS = 0

        guild, author = _guild_and_author()
        message = _make_message(1, guild, author, attachments=[FakeAttachment(filename="scam.png")])
        log_channel = FakeLogChannel()
        cog = _make_cog(log_channel=log_channel)
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="scam_image")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=1)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=b"bytes")),
            patch.object(ModerationCog, "_user_snapshot", AsyncMock(return_value="snap-once")),
        ):
            await cog._apply_decision(message, decision)

        incident = cog._incidents[(guild.id, author.id)]
        self.assertEqual(ModerationCog._existing_gallery(incident), ("attachment://scam.png",))

        incident.revision = 1  # pretend a follow-up hit landed, the way _schedule_log_update would
        await cog._flush_log_update(incident)

        self.assertEqual(len(incident.log_message.edit_calls), 1)
        edit_kwargs = incident.log_message.edit_calls[0]
        self.assertNotIn("files", edit_kwargs)
        self.assertNotIn("attachments", edit_kwargs)
        self.assertEqual(ModerationCog._existing_gallery(incident), ("attachment://scam.png",))
        self.assertIn("snap-once", _texts(incident.log_message.components))  # the snapshot is reused

    async def test_alert_card_quotes_the_message_and_has_no_jump_link(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author, attachments=[FakeAttachment()])
        message.content = "free nitro\nhttps://evil.example/x @everyone"
        log_channel = FakeLogChannel()
        cog = _make_cog(log_channel=log_channel)
        decision = ModerationDecision(action=ModerationAction.DELETE, reason="blocked_domain")

        with (
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=1)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
            patch("bulmaai.services.scam_images.fetch_preview", AsyncMock(return_value=None)),
            patch.object(ModerationCog, "_user_snapshot", AsyncMock(return_value="👤 **bob** (`3`)")),
        ):
            await cog._apply_decision(message, decision)

        texts = _texts([_component_factory(p) for p in log_channel.sent[0]["view"].to_components()])
        joined = "\n".join(texts)
        self.assertNotIn("Jump to message", joined)
        self.assertNotIn(message.jump_url, joined)
        self.assertIn("### 🚨 Moderation Alert · blocked_domain", texts[0])
        self.assertIn("👤 **bob** (`3`)", texts)
        quote = next(t for t in texts if t.startswith("> "))
        self.assertIn("> free nitro", quote)
        self.assertNotIn("://", quote)  # defanged
        self.assertTrue(quote.endswith("-# 1 attachment"))

    async def test_user_snapshot_survives_a_database_failure(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        cog.bot.settings.moderation_warn_ladder = "2/7d=24h"

        with patch("bulmaai.services.mod_cases.list_cases", AsyncMock(side_effect=OSError("down"))):
            text = await cog._user_snapshot(message)

        self.assertTrue(text.startswith("👤 **"))
        self.assertNotIn("prior case", text)

    async def test_user_snapshot_shows_cases_and_the_warn_ladder(self) -> None:
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author)
        cog = _make_cog()
        cog.bot.settings.moderation_warn_ladder = "2/7d=24h, 5/30d=3d"

        with (
            patch("bulmaai.services.mod_cases.list_cases", AsyncMock(return_value=[object(), object()])),
            patch("bulmaai.services.mod_cases.count_active_since", AsyncMock(return_value=1)),
        ):
            text = await cog._user_snapshot(message)

        self.assertIn("2 prior cases", text)
        self.assertIn("`▰▱` 1/2 warns in 7d", text)


if __name__ == "__main__":
    unittest.main()


class RemoveScammerTests(unittest.IsolatedAsyncioTestCase):
    """A scam spray softbans after a recovery DM with a rejoin link; no DM means a permanent ban."""

    def setUp(self) -> None:
        self.calls: list[str] = []
        me = SimpleNamespace(guild_permissions=SimpleNamespace(ban_members=True), top_role=Role(5))
        self.guild = SimpleNamespace(id=1, name="DMZ", me=me, owner_id=999)
        self.guild.ban = AsyncMock(side_effect=lambda *a, **k: self.calls.append("ban"))
        self.guild.unban = AsyncMock(side_effect=lambda *a, **k: self.calls.append("unban"))
        author = SimpleNamespace(id=3, top_role=Role(1), guild=self.guild, timeout_for=AsyncMock())
        author.guild_permissions = SimpleNamespace(administrator=False)
        self.message = SimpleNamespace(author=author, guild=self.guild, channel=SimpleNamespace())
        self.cog = _make_cog(appeals_invite_url="https://discord.gg/dmz")
        self.decision = SimpleNamespace(reason="scam_image")

    async def remove(self, dm_sent: bool):
        async def dm(member, text, button):
            self.calls.append("dm")
            self.text = text
            return dm_sent

        with (
            patch("bulmaai.cogs.moderation.user_language", return_value="en"),
            patch("bulmaai.services.mod_actions._dm", dm),
        ):
            return await self.cog._remove_scammer(self.message, self.decision)

    async def test_dm_goes_out_before_the_softban_with_a_rejoin_link(self) -> None:
        action, status = await self.remove(dm_sent=True)

        self.assertEqual(action, "softban")
        self.assertEqual(self.calls, ["dm", "ban", "unban"])
        self.assertIn("https://discord.gg/dmz", self.text)
        self.assertIn("recover", self.text)

    async def test_closed_dms_mean_a_permanent_ban(self) -> None:
        action, status = await self.remove(dm_sent=False)

        self.assertEqual(action, "ban")
        self.assertEqual(self.calls, ["dm", "ban"])
        self.assertIn("DMs closed", status)


class BurstScamCheckTests(unittest.IsolatedAsyncioTestCase):
    """A confirmed image burst gets the scam AI's read: only a sure scam is softbanned and learned."""

    async def run_burst(self, verdict):
        from bulmaai.cogs import moderation as moderation_cog

        self.addCleanup(
            setattr, moderation_cog, "IMAGE_BURST_CONFIRM_SECONDS", moderation_cog.IMAGE_BURST_CONFIRM_SECONDS
        )
        moderation_cog.IMAGE_BURST_CONFIRM_SECONDS = 0.01
        guild, author = _guild_and_author()
        message = _make_message(1, guild, author, channel_id=10, attachments=[FakeAttachment(filename="a.png")])
        cog = _make_cog(moderation_scam_image_ai_enabled=True)
        cog._filters_off = lambda *_: frozenset()
        now = time.monotonic()
        cog._recent_images = {
            (guild.id, author.id): {
                0: ImagePost(posted_at=now, channel_id=10, signatures=((1, 1, 1),)),
                1: ImagePost(posted_at=now, channel_id=11, signatures=((2, 2, 2),)),
            }
        }
        cog._ai_scam_verdict = AsyncMock(return_value=verdict)
        cog._remove_scammer = AsyncMock(return_value=("softban", "softbanned, DM sent"))
        cog._timeout_member = AsyncMock(return_value=(True, "7d"))
        cog._purge_recent_messages = AsyncMock(return_value=set())
        cog._auto_learn = AsyncMock()
        burst = ModerationDecision(action=ModerationAction.TIMEOUT, reason="image burst", details="3 images")
        with (
            patch("bulmaai.services.ai_budget.is_paused", return_value=False),
            patch("bulmaai.services.automod_hits.record_hit", AsyncMock(return_value=77)),
            patch("bulmaai.services.automod_hits.update_hit", AsyncMock()),
            patch("bulmaai.services.scam_images.is_hashable", return_value=True),
            patch("bulmaai.services.scam_images.hash_attachment", AsyncMock(return_value=111)),
        ):
            await cog._confirm_then_apply_image_burst(message, burst)
        return cog

    async def test_a_burst_the_ai_is_sure_about_is_softbanned_and_learned(self) -> None:
        scam = ModerationDecision(action=ModerationAction.DELETE, reason="scam_image_ai", details="AI reads a scam")
        cog = await self.run_burst((scam, (555,)))

        cog._remove_scammer.assert_awaited_once()
        cog._timeout_member.assert_not_awaited()
        cog._auto_learn.assert_awaited_once()

    async def test_a_burst_the_ai_is_unsure_about_only_times_out(self) -> None:
        unsure = ModerationDecision(action=ModerationAction.ALERT, reason="scam_image_ai", details="maybe")
        cog = await self.run_burst((unsure, (555,)))

        cog._remove_scammer.assert_not_awaited()
        cog._timeout_member.assert_awaited_once()
        cog._auto_learn.assert_not_awaited()

    async def test_a_burst_with_no_scam_only_times_out(self) -> None:
        cog = await self.run_burst(None)

        cog._remove_scammer.assert_not_awaited()
        cog._timeout_member.assert_awaited_once()
        cog._auto_learn.assert_not_awaited()
