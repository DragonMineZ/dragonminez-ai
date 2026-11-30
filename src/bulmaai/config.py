import json
import os
from collections.abc import Sequence as SequenceABC
from dataclasses import asdict, dataclass
from pathlib import Path
from types import UnionType
from typing import Any, Sequence, Union, get_args, get_origin


def _require_env(name: str) -> str:
    value = _get_env(name)
    if value is None:
        raise RuntimeError(f"{name} is missing. Check .env secrets.")
    return value


def _get_env_int(name: str, default: int | None = None) -> int | None:
    value = _get_env(name)
    if value is None:
        return default
    return int(value)


def _get_env_float(name: str, default: float | None = None) -> float | None:
    value = _get_env(name)
    if value is None:
        return default
    return float(value)


def _get_env_float_default(name: str, default: float) -> float:
    value = _get_env_float(name)
    return default if value is None else value


def _get_env_bool(name: str, default: bool) -> bool:
    value = _get_env(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _get_env_int_list(name: str, default: Sequence[int]) -> tuple[int, ...]:
    value = _get_env(name)
    if value is None:
        return tuple(default)
    parts = [part.strip() for part in value.split(",")]
    return tuple(int(part) for part in parts if part)


def _get_env_str_list(name: str, default: Sequence[str]) -> tuple[str, ...]:
    value = _get_env(name)
    if value is None:
        return tuple(default)
    parts = [part.strip() for part in value.replace("\n", ",").split(",")]
    return tuple(part for part in parts if part)


# Non-secret project config lives in source so `.env` stays secret-only.
DEFAULT_DEV_GUILD_ID: int | None = None
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_INITIAL_EXTENSIONS: Sequence[str] = (
    "bulmaai.cogs.meta",
    "bulmaai.cogs.admin_db",
    "bulmaai.cogs.patreon_whitelist_flow",
    "bulmaai.cogs.ai_tickets",
    "bulmaai.cogs.tickets",
    "bulmaai.cogs.github_cmds",
    "bulmaai.cogs.ai_ann_translation",
    "bulmaai.cogs.message_templates",
    "bulmaai.cogs.log_parser",
    "bulmaai.cogs.log_corpus",
    "bulmaai.cogs.dmzdebug",
    "bulmaai.cogs.moderation",
    "bulmaai.cogs.mod_commands",
    "bulmaai.cogs.mod_interactions",
    "bulmaai.cogs.ban_appeals",
    "bulmaai.cogs.raid_guard",
    "bulmaai.cogs.welcome",
    "bulmaai.cogs.mod_digest",
    "bulmaai.cogs.patreon_announcements",
    "bulmaai.cogs.patreon_members",
    "bulmaai.cogs.curseforge_updates",
    "bulmaai.cogs.release_approval",
    "bulmaai.cogs.dev_jar_downloads",
    "bulmaai.cogs.build_gate",
    "bulmaai.cogs.patch_notes_updates",
    "bulmaai.cogs.bug_reports",
    "bulmaai.cogs.power_level",
    "bulmaai.cogs.ask",
    "bulmaai.cogs.showcase",
    "bulmaai.cogs.self_update",
    "bulmaai.cogs.mod_log_sync",
    "bulmaai.cogs.scheduled_announcements",
    "bulmaai.cogs.console",
    "bulmaai.cogs.mod_case_cards",
    "bulmaai.cogs.presence",
    "bulmaai.cogs.support_info",
    "bulmaai.cogs.support_report",
    "bulmaai.cogs.ai_daily",
    "bulmaai.cogs.knowledge_sync",
    "bulmaai.cogs.devlog",
    "bulmaai.cogs.tags",
    "bulmaai.cogs.mail_inbox",
    "bulmaai.cogs.staff_assistant",
    "bulmaai.cogs.translate",
    "bulmaai.cogs.notion_feed",
)

DEFAULT_AI_MODEL = "claude-haiku-5-5"
# First pass runs on the small model; unsure answers go to the small model at high effort, then the big model.
DEFAULT_AI_SUPPORT_MODEL = "claude-haiku-5-5"
DEFAULT_AI_SUPPORT_ESCALATION_MODEL = "claude-sonnet-5-5"
# Matches the prompt's scale: below 0.6 is guessing, 0.6-0.8 is a reasoned answer that Haiku can send.
DEFAULT_AI_SUPPORT_ESCALATION_CONFIDENCE = 0.6
# Daily token caps per pool (UTC day): small = haiku models, big = everything else.
DEFAULT_AI_DAILY_SMALL_TOKEN_LIMIT = 2_250_000
DEFAULT_AI_DAILY_BIG_TOKEN_LIMIT = 225_000
# Monthly Claude API credit shown on the panel's AI usage page, renewing on this UTC day of the month (1-28).
DEFAULT_AI_MONTHLY_BUDGET_USD = 100.0
DEFAULT_AI_BUDGET_CYCLE_DAY = 1
# Effort of the big-model escalation; low keeps Sonnet's thinking and tool calls short for chat answers.
DEFAULT_AI_SUPPORT_EFFORT = "low"
DEFAULT_AI_SUPPORT_FAST_EFFORT = "low"
# Thinking tokens count against max_tokens, so keep this roomy.
DEFAULT_AI_SUPPORT_MAX_OUTPUT_TOKENS = 8000
DEFAULT_AI_KNOWLEDGE_MAX_RESULTS = 5
DEFAULT_AI_FAQ_SUGGESTION_MODEL = "claude-haiku-5-5"
DEFAULT_AI_FAQ_GENERATED_PATH = "data/knowledge/generated/dragonminez-faq.md"
DEFAULT_WIKI_API_URL = "https://wiki.dragonminez.com/api.php"
DEFAULT_WIKI_BASE_URL = "https://wiki.dragonminez.com/wiki/Special:MyLanguage"
DEFAULT_AI_VISION_MODEL = "claude-haiku-5-5"
DEFAULT_AI_TRANSLATION_MODEL = "claude-haiku-5-5"
DEFAULT_AI_BUGREPORT_MODEL = "claude-haiku-5-5"
DEFAULT_AI_TICKET_SUMMARY_MODEL = "claude-haiku-5-5"

DEFAULT_PGHOST = "localhost"
DEFAULT_PGPORT = 5432
DEFAULT_PGUSER = "dragonminez"
DEFAULT_PGDB = "dragonminez"

DEFAULT_GH_APP_ID = "2824274"
DEFAULT_GH_INSTALLATION_ID = "108888676"
DEFAULT_GITHUB_OWNER = "DragonMineZ"
DEFAULT_GITHUB_REPOS: Sequence[str] = (
    ".github",
    "dragonminez_ai",
    "dragonminez",
    "dragonminez-web",
)
DEFAULT_GITHUB_DEFAULT_REPO = "dragonminez"
DEFAULT_GITHUB_WHITELIST_REPO = ".github"
DEFAULT_GITHUB_BASE_BRANCH = "main"
DEFAULT_GITHUB_WHITELIST_FILE_PATH = "allowed_betatesters.txt"

DEFAULT_PATREON_CAMPAIGN_ID = "12861895"
DEFAULT_PATREON_WELCOME_CHANNEL_ID = 1216435214968950844
DEFAULT_WELCOME_CHANNEL_ID = 1216435214968950844
DEFAULT_MEMBER_ROLE_ID = 1216431620614000730
DEFAULT_PATREON_BOT_USER_ID = 216303189073461248
DEFAULT_PATREON_ACCESS_ROLE_IDS: Sequence[int] = (
    1287877272224665640,
    1287877305259130900,
)
DEFAULT_PATREON_ELIGIBLE_TIER_IDS: Sequence[str] = (
    "23999392",
    "23999460",
)
DEFAULT_PATREON_ADMIN_PING_ROLE_ID = 1309022450671161476
DEFAULT_PATREON_CONTRIBUTOR_ROLE_ID = 1287877272224665640
DEFAULT_PATREON_BENEFACTOR_ROLE_ID = 1287877305259130900
DEFAULT_PATREON_ONBOARDING_FALLBACK_CHANNEL_ID = 1287883800805642351
DEFAULT_PATREON_SUPPORTER_ROLE_ID = 1287877189915906058
DEFAULT_PATREON_OAUTH_REDIRECT_URI = "https://downloads.dragonminez.com/patreon/oauth/callback"
DEFAULT_DISCORD_OAUTH_REDIRECT_URI = "https://downloads.dragonminez.com/beta-access/discord/callback"
DEFAULT_DISCORD_OAUTH_CLIENTID = 1336867824815312906

DEFAULT_AI_SUPPORT_ENABLED = True
DEFAULT_AI_TICKET_CATEGORY_ID = 1262517992982315110
DEFAULT_AI_SUPPORT_ALLOWED_ROLE_IDS: Sequence[int] = (
    *DEFAULT_PATREON_ACCESS_ROLE_IDS,
    1286814599215317034,
)
DEFAULT_AI_SUPPORT_HISTORY_LIMIT = 20
DEFAULT_AI_SUPPORT_TIMEOUT_SECONDS = 70
DEFAULT_AI_SUPPORT_TYPING_LEAD_SECONDS = 0
DEFAULT_AI_SUPPORT_DEBOUNCE_SECONDS = 1.5
DEFAULT_AI_TICKET_RESOLVE_MIN_CONFIDENCE = 0.6
DEFAULT_AI_TICKET_RESOLVE_PROMPT_EXPONENT = 3.0
DEFAULT_AI_STAFF_TASK_USER_IDS: Sequence[int] = (348174141121101824,)  # Bruno; add Shokkoh and Yuseix in the panel
DEFAULT_AI_TICKET_ESCALATION_ROLE_IDS: Sequence[int] = (1341595261960589343,)  # DMZ Helper
DEFAULT_MESSAGE_PRESETS_PATH = "data/message_presets.json"
DEFAULT_ANNOUNCEMENT_SOURCE_CHANNEL_ID = 1260409720733175838
DEFAULT_ANNOUNCEMENT_SPANISH_CHANNEL_ID = 1280350384992288778
DEFAULT_ANNOUNCEMENT_PORTUGUESE_CHANNEL_ID = 1472964446866636892
DEFAULT_RELEASES_CHANNEL_ID = 1216430625431748771
DEFAULT_SNEAK_PEEKS_CHANNEL_ID = 1280350775989637130
DEFAULT_PATREON_ANNOUNCEMENT_CHANNEL_ID = 1490060558110822542
DEFAULT_BOT_RESTART_CHANNEL_ID = 1223439164121419838
DEFAULT_RELEASE_WEBHOOK_ENABLED = True
DEFAULT_RELEASE_WEBHOOK_HOST = "0.0.0.0"
DEFAULT_RELEASE_WEBHOOK_PORT = 8088
DEFAULT_RELEASE_WEBHOOK_PATH = "/dmz-release"
DEFAULT_DEV_JAR_DOWNLOAD_ENABLED = True
DEFAULT_DEV_JAR_DOWNLOAD_CHANNEL_ID = 1516564287210913932
DEFAULT_DEV_JAR_REVIEW_CHANNEL_ID = 1370061119586173070
DEFAULT_DEV_JAR_DOWNLOAD_PUBLIC_BASE_URL: str | None = "https://downloads.dragonminez.com"
DEFAULT_DEV_JAR_DOWNLOAD_UPLOAD_DIR = "/var/www/dragonminez/dev-jars"
DEFAULT_DEV_JAR_DOWNLOAD_WEBHOOK_PATH = "/dmz-dev-jar"
DEFAULT_DEV_JAR_DOWNLOAD_DOWNLOAD_PATH = "/dev-download"
DEFAULT_DEV_JAR_DOWNLOAD_TOKEN_TTL_SECONDS = 5 * 60
DEFAULT_DEV_JAR_ANNOUNCEMENT_CHANNEL_IDS: Sequence[int] = (
    1516564287210913932,
    1453303311330709674,
)
DEFAULT_DEV_JAR_PATREON_ROLE_IDS: Sequence[int] = (
    1287877272224665640,
    1287877305259130900,
)
DEFAULT_DEV_JAR_TESTER_ROLE_IDS: Sequence[int] = (1286814599215317034,)
# Patch notes location moves per release. PATCH_NOTES_FILE_PATH may be a folder
# (the highest-versioned .md inside is used, e.g. PATCH_NOTES-v2.2.md) or a
# specific .md file. Runtime settings, so the panel's settings page repoints without a redeploy.
DEFAULT_PATCH_NOTES_REPO = DEFAULT_GITHUB_DEFAULT_REPO
DEFAULT_PATCH_NOTES_BRANCH = "main"
DEFAULT_PATCH_NOTES_FILE_PATH = "PATCH_NOTES"
DEFAULT_ANNOUNCEMENT_ROLE_EN_ID = 1260413114898317387
DEFAULT_ANNOUNCEMENT_ROLE_ES_ID = 1260413006202802276
DEFAULT_ANNOUNCEMENT_ROLE_PT_ID = 1469153940749680821
DEFAULT_CURSEFORGE_ENABLED = True
DEFAULT_CURSEFORGE_PROJECT_ID = 1136088
DEFAULT_CURSEFORGE_PROJECT_SLUG = "minecraft/mc-mods/dragonminez"
DEFAULT_CURSEFORGE_ANNOUNCEMENT_CHANNEL_ID = DEFAULT_RELEASES_CHANNEL_ID
DEFAULT_CURSEFORGE_POLL_MINUTES = 15
DEFAULT_DISCORD_LOG_FORWARDING_ENABLED = True
DEFAULT_DISCORD_LOG_MIN_LEVEL = "WARNING"
# Hot-reloadable updates on origin are tested and applied on their own; full restarts still wait for Bruno.
DEFAULT_SELF_UPDATE_AUTO_APPLY = True
DEFAULT_MODERATION_ENABLED = True
DEFAULT_MODERATION_LOG_CHANNEL_ID = 1501735528356118528
DEFAULT_MODERATION_EXEMPT_ROLE_IDS: Sequence[int] = ()
DEFAULT_MODERATION_EXCLUDED_CHANNEL_IDS: Sequence[int] = ()
DEFAULT_MODERATION_BLOCKED_DOMAINS: Sequence[str] = ()
DEFAULT_MODERATION_ALLOWED_DOMAINS: Sequence[str] = (
    "discord.com",
    "discord.gg",
    "dragonminez.com",
    "curseforge.com",
    "github.com",
    "patreon.com",
    "youtube.com",
    "youtu.be",
)
DEFAULT_MODERATION_BLOCK_DISCORD_INVITES = False
DEFAULT_MODERATION_IMAGE_BURST_COUNT = 3
DEFAULT_MODERATION_IMAGE_BURST_WINDOW_SECONDS = 20
DEFAULT_MODERATION_IMAGE_BURST_MIN_MESSAGES = 2
DEFAULT_MODERATION_IMAGE_BURST_TIMEOUT_SECONDS = 7 * 24 * 3600
DEFAULT_MODERATION_IMAGE_BURST_PURGE_SECONDS = 10 * 60
DEFAULT_MODERATION_LINK_BURST_COUNT = 5
DEFAULT_MODERATION_LINK_BURST_WINDOW_SECONDS = 60
DEFAULT_PHISHDESTROY_ENABLED = True
DEFAULT_PHISHDESTROY_API_BASE_URL = "https://api.destroy.tools"
DEFAULT_PHISHDESTROY_ACTION = "alert"
DEFAULT_PHISHDESTROY_TIMEOUT_SECONDS = 5
DEFAULT_PHISHDESTROY_SAFE_TTL_SECONDS = 6 * 3600
DEFAULT_PHISHDESTROY_THREAT_TTL_SECONDS = 24 * 3600
DEFAULT_PHISHDESTROY_RECOVERY_INTERVAL_SECONDS = 300

# Power Level (message-based leveling).
DEFAULT_POWER_LEVEL_ENABLED = True
DEFAULT_POWER_LEVEL_EXCLUDED_CHANNEL_IDS: Sequence[int] = ()
# Level -> role id as a JSON object; Settings has no map type, so it rides as a string.
DEFAULT_POWER_LEVEL_ROLE_REWARDS = "{}"
DEFAULT_POWER_LEVEL_LEADERBOARD_SIZE = 10
# Public /ask. Empty allowlist means nowhere, so the command is opt-in per channel.
DEFAULT_ASK_ALLOWED_CHANNEL_IDS: Sequence[int] = ()
DEFAULT_ASK_RATE_LIMIT_WINDOW_SECONDS = 300
DEFAULT_ASK_RATE_LIMIT_MAX_CALLS = 3
# Showcase highlight board.
DEFAULT_SHOWCASE_THRESHOLD = 5
DEFAULT_SHOWCASE_SOURCE_CHANNEL_IDS: Sequence[int] = ()
DEFAULT_SHOWCASE_TARGET_CHANNEL_ID: int | None = None
DEFAULT_SHOWCASE_REACTION_EMOJI = "⭐"
DEFAULT_BUG_REPORTS_ENABLED = True
DEFAULT_BUG_REPORT_FORUM_CHANNEL_ID = 1526421736336265377
DEFAULT_BUG_REPORT_REPO = DEFAULT_GITHUB_DEFAULT_REPO
DEFAULT_BUG_REPORT_POLL_MINUTES = 10
DEFAULT_SETTINGS_OVERRIDES_PATH = "data/settings_overrides.json"

NON_OVERRIDABLE_SETTINGS = {
    "discord_token",
    "anthropic_api_key",
    "POSTGRES_DSN",
    "PGPASSWORD",
    "GH_APP_PRIVATE_KEY_PEM",
    "PATREON_CREATOR_TOKEN",
    "discord_oauth_client_secret",
    "patreon_oauth_client_secret",
    "patreon_webhook_secret",
    "curseforge_api_key",
    "release_webhook_secret",
    "github_push_webhook_secret",
    "dev_jar_download_upload_dir",
    "panel_session_secret",
    "mail_user",
    "mail_password",
    "notion_token",
    "notion_webhook_token",
}

TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}


# Frozen so read-only after creation
@dataclass(frozen=True)
class Settings:

    discord_token: str
    discord_oauth_client_id: str | None
    discord_oauth_client_secret: str | None
    discord_oauth_redirect_uri: str
    dev_guild_id: int | None
    log_level: str
    initial_extensions: Sequence[str]
    anthropic_api_key: str
    ai_model: str
    ai_support_model: str
    ai_support_escalation_model: str
    ai_support_escalation_confidence: float
    ai_daily_small_token_limit: int
    ai_daily_big_token_limit: int
    ai_monthly_budget_usd: float
    ai_budget_cycle_day: int
    ai_support_effort: str
    ai_support_fast_effort: str
    ai_support_max_output_tokens: int
    ai_knowledge_max_results: int
    ai_faq_suggestion_model: str
    ai_faq_generated_path: str
    wiki_api_url: str
    wiki_base_url: str
    ai_vision_model: str
    ai_translation_model: str
    ai_bugreport_model: str
    bug_reports_enabled: bool
    bug_report_forum_channel_id: int | None
    bug_report_repo: str
    bug_report_poll_minutes: int

    POSTGRES_DSN: str | None
    PGHOST: str
    PGPORT: int | None
    PGUSER: str
    PGPASSWORD: str
    PGDB: str

    GH_APP_ID: str | None
    GH_INSTALLATION_ID: str | None
    GH_APP_PRIVATE_KEY_PEM: str | None
    GITHUB_OWNER: str
    GITHUB_REPOS: Sequence[str]
    GITHUB_DEFAULT_REPO: str
    GITHUB_WHITELIST_REPO: str
    GITHUB_BASE_BRANCH: str
    GITHUB_WHITELIST_FILE_PATH: str

    PATREON_CREATOR_TOKEN: str | None
    PATREON_CAMPAIGN_ID: str | None
    patreon_welcome_channel_id: int | None
    patreon_bot_user_id: int | None
    patreon_announcement_channel_id: int | None
    patreon_access_role_ids: Sequence[int]
    patreon_eligible_tier_ids: Sequence[str]
    patreon_perk_tier_titles: Sequence[str]
    patreon_perk_user_ids: Sequence[int]
    patreon_test_user_ids: Sequence[int]
    patreon_oauth_client_id: str | None
    patreon_oauth_client_secret: str | None
    patreon_oauth_redirect_uri: str
    patreon_webhook_secret: str | None
    patreon_admin_ping_role_id: int | None
    patreon_contributor_role_id: int | None
    patreon_benefactor_role_id: int | None
    patreon_supporter_role_id: int | None
    patreon_onboarding_fallback_channel_id: int | None
    bot_restart_channel_id: int | None
    release_webhook_enabled: bool
    release_webhook_host: str
    release_webhook_port: int
    release_webhook_path: str
    release_webhook_secret: str | None
    dev_jar_download_enabled: bool
    dev_jar_download_channel_id: int | None
    dev_jar_review_channel_id: int | None
    dev_jar_download_public_base_url: str | None
    dev_jar_download_upload_dir: str | None
    dev_jar_download_webhook_path: str
    dev_jar_download_download_path: str
    dev_jar_download_token_ttl_seconds: int
    dev_jar_announcement_channel_ids: Sequence[int]
    dev_jar_patreon_role_ids: Sequence[int]
    dev_jar_tester_role_ids: Sequence[int]
    patch_notes_repo: str
    patch_notes_branch: str
    patch_notes_file_path: str
    ai_support_enabled: bool
    ai_ticket_category_id: int | None
    ai_support_allowed_role_ids: Sequence[int]
    ai_support_history_limit: int
    ai_support_timeout_seconds: int
    ai_support_typing_lead_seconds: int
    ai_support_debounce_seconds: float
    ai_ticket_resolve_min_confidence: float
    ai_ticket_resolve_prompt_exponent: float
    ai_ticket_escalation_role_ids: Sequence[int]
    ai_staff_task_user_ids: Sequence[int]
    ai_ticket_summary_model: str
    message_presets_path: str
    announcement_source_channel_id: int | None
    announcement_spanish_channel_id: int | None
    announcement_portuguese_channel_id: int | None
    releases_channel_id: int | None
    sneak_peeks_channel_id: int | None
    announcement_role_en_id: int | None
    announcement_role_es_id: int | None
    announcement_role_pt_id: int | None
    curseforge_api_key: str | None
    curseforge_enabled: bool
    curseforge_project_id: int
    curseforge_project_slug: str
    curseforge_announcement_channel_id: int | None
    curseforge_poll_minutes: int
    discord_log_forwarding_enabled: bool
    discord_log_min_level: str
    self_update_auto_apply: bool
    moderation_enabled: bool
    moderation_log_channel_id: int | None
    moderation_exempt_role_ids: Sequence[int]
    moderation_excluded_channel_ids: Sequence[int]
    moderation_blocked_domains: Sequence[str]
    moderation_allowed_domains: Sequence[str]
    moderation_block_discord_invites: bool
    moderation_image_burst_count: int
    moderation_image_burst_window_seconds: int
    moderation_image_burst_min_messages: int
    moderation_image_burst_timeout_seconds: int
    moderation_image_burst_purge_seconds: int
    moderation_link_burst_count: int
    moderation_link_burst_window_seconds: int
    phishdestroy_enabled: bool
    phishdestroy_api_base_url: str
    phishdestroy_action: str
    phishdestroy_timeout_seconds: int
    phishdestroy_safe_ttl_seconds: int
    phishdestroy_threat_ttl_seconds: int
    phishdestroy_recovery_interval_seconds: int
    power_level_enabled: bool
    power_level_excluded_channel_ids: Sequence[int]
    power_level_role_rewards: str
    power_level_leaderboard_size: int
    ask_allowed_channel_ids: Sequence[int]
    ask_rate_limit_window_seconds: int
    ask_rate_limit_max_calls: int
    showcase_threshold: int
    showcase_source_channel_ids: Sequence[int]
    showcase_target_channel_id: int | None
    showcase_reaction_emoji: str

    discord_staff_role_ids: Sequence[int] = (1352882775304175668, # DMZ Dev
                                             1309022450671161476, # Community Admin (was DMZ Author)
                                             1216431257660035132, # Founder (was DMZ Owner)
                                             1341595261960589343, # DMZ Helper
                                             1341596685339725885) # Staff role

    # Admin web panel. Owner tier = Bruno, the guild owner or the Founder role. Tiers come from roles only
    # (Discord "Administrator" grants nothing); the Staff role alone is helper, Moderator adds moderator.
    panel_enabled: bool = True
    panel_host: str = "127.0.0.1"
    panel_port: int = 8090
    panel_public_url: str = "https://panel.dragonminez.com"
    panel_guild_id: int = 1216429657273012415  # official DragonMineZ server; the panel only manages this one
    panel_session_secret: str | None = None
    panel_owner_role_ids: Sequence[int] = (1216431257660035132,)  # Founder
    panel_admin_role_ids: Sequence[int] = (1309022450671161476,)  # Community Admin
    panel_moderator_role_ids: Sequence[int] = (1352882775304175668, 1472821034418962573)  # DMZ Dev, Moderator
    panel_helper_role_ids: Sequence[int] = (1341595261960589343, 1341596685339725885)  # DMZ Helper, Staff
    # In-house tickets (cogs/tickets.py); category and archive channel reuse the ai_ticket_* ids.
    # Closed tickets move here; re-opening moves them back to ai_ticket_category_id.
    ticket_closed_category_id: int | None = 1303543643377893466
    # Public channel where the active temporary support info is posted every 24h (cogs/support_info.py).
    support_info_channel_id: int | None = 1567803358432067735
    # Staff channel for a record of every ticket close (owner, summary, transcript link); None turns it off.
    ticket_log_channel_id: int | None = 1567803358432067735
    ticket_dm_transcript: bool = True
    # HTML transcripts are files under ticket_transcript_dir, served at ticket_transcript_public_url/t/<token>
    # (a public hostname on the same cloudflared tunnel as the panel). 0 retention days keeps them forever.
    ticket_transcript_public_url: str = "https://tickets.dragonminez.com"
    ticket_transcript_dir: str = "data/ticket_transcripts"
    ticket_transcript_retention_days: int = 30
    # Analyzed logs and dmzdebug dumps, redacted and viewable for 24h at log_page_public_url/l/<token>
    # (another public hostname on the same tunnel).
    log_page_public_url: str = "https://logs.dragonminez.com"
    log_page_dir: str = "data/log_pages"
    # AI diagnosis on crash-log cards (cogs/log_parser.py): main guild only, never in tickets. Per uploader per
    # rolling 24h; patrons/testers get the patron limit, staff are unlimited, admin-approved (🔍) parses don't count.
    log_ai_enabled: bool = True
    log_ai_daily_limit: int = 3
    log_ai_patron_daily_limit: int = 10
    # Log corpus (cogs/log_corpus.py): every analyzed main-guild log, redacted, announced here with an admin Exclude
    # toggle; None turns the collector off. At the threshold of waiting logs for one DMZ version Bruno is pinged
    # to download them as a .zip (0 = never ping).
    log_corpus_channel_id: int | None = 1350534736795275357
    log_corpus_ping_threshold: int = 20
    # 👍/👎 under the support AI's plain answers outside tickets (ui/ai_feedback); counted in the weekly report.
    ai_answer_feedback_enabled: bool = True
    # A message in a ticket from anyone but its owner, written in another language than the ticket's, gets translated
    # into it; the owner's messages get translated for the staff there (their languages, English before any has
    # written). cogs/ai_tickets._translate_message, ai_translation_model. Name kept: stored panel overrides use it.
    ai_ticket_translate_staff: bool = True
    # Branch of GITHUB_DEFAULT_REPO the support AI reads the mod's configs, commands and lang file from
    # (services/mod_source: the list_mod_files / read_mod_file tools).
    mod_source_branch: str = "main"
    # Private notes on what each push to the mod repo changed (services/code_notes, model code_notes_model); staff
    # read them through /devlog and Staff Bulma's search_code_notes tool.
    code_notes_enabled: bool = True
    code_notes_model: str = "claude-haiku-5-5"
    # One small-model call picks the best knowledge docs out of a wider full-text pool (services/knowledge.search);
    # off, or on any failure, the plain full-text order is used.
    ai_knowledge_rerank: bool = True
    ai_knowledge_rerank_model: str = "claude-haiku-5-5"
    # Staff Bulma (services/staff_store): the Helper+ assistant. Requests per staff member per day; a distill pass
    # rewrites their memory notes after staff_ai_distill_every new vault messages.
    staff_ai_enabled: bool = True
    staff_ai_model: str = "claude-haiku-5-5"
    staff_ai_escalation_model: str = "claude-sonnet-5-5"
    staff_ai_daily_requests: int = 60
    staff_ai_distill_every: int = 50
    welcome_channel_id: int | None = DEFAULT_WELCOME_CHANNEL_ID
    member_role_id: int | None = DEFAULT_MEMBER_ROLE_ID
    member_role_name: str = "Member"

    # Moderation suite (Dyno replacement). Durations use shorthand like 30m / 24h / 3d.
    # Warn ladder: "<active warns>[/<window>]=<timeout duration|kick|ban|ban:<duration>>", comma separated; highest matched step wins.
    moderation_warn_ladder: str = "1=1h, 2=1d, 3=3d, 4=ban:7d"
    # How long the Nth active warn lasts before it expires (the last value covers every warn past the list).
    moderation_warn_expiry: str = "2w, 3w, 4w, 60d"
    moderation_dm_on_action: bool = True
    moderation_reports_channel_id: int | None = None  # empty = the moderation log channel
    # Ban/timeout appeal website (web/routes_appeals.py, cogs/ban_appeals.py) on the appeals host of the panel's tunnel.
    # Staff cards go to appeals_channel_id; None turns the site off. Discord login reuses DISCORD_OAUTH_CLIENT_ID/SECRET.
    appeals_channel_id: int | None = None
    appeals_public_url: str = "https://appeals.dragonminez.com"
    appeals_invite_url: str = ""  # shown on an accepted appeal; empty = no link
    appeals_cooldown_days: int = 30  # after a denial, how long before the same person can appeal again
    # Mailbox mirrored into an admin channel (cogs/mail_inbox.py): new mail is posted with a Reply button that sends from
    # MAIL_USER over SMTP. On only when the channel, MAIL_USER and MAIL_PASSWORD are all set. Ports: IMAP 993, SMTP 465.
    mail_channel_id: int | None = None
    mail_user: str | None = None
    mail_password: str | None = None
    mail_imap_host: str = "imap.hostinger.com"
    # Notion (services/notion): bugs staff confirm (Create issue) become Tracker items, and Staff Bulma's notion_* tools
    # read and write the workspace. On only with NOTION_TOKEN (an internal integration DMZ HQ is shared with).
    notion_token: str | None = None
    notion_tracker_data_source_id: str = "41cb2ae3-2ac2-811e-aab2-000bac58bf46"
    # Tracker items mirrored one-way into this staff forum (cogs/notion_feed) from Notion's webhooks, signed with
    # NOTION_WEBHOOK_TOKEN (the subscription's verification token, logged at INFO on Notion's handshake). None = off.
    notion_forum_channel_id: int | None = 1573958346221027409
    notion_webhook_token: str | None = None
    mail_smtp_host: str = "smtp.hostinger.com"
    moderation_lockdown_channel_ids: Sequence[int] = ()  # empty = every text channel @everyone can talk in
    # Extra automod filters; 0 turns a count/limit off. Banned words accept * wildcards.
    moderation_banned_words: Sequence[str] = ()
    moderation_mass_mention_limit: int = 5
    moderation_block_everyone_ping: bool = True
    moderation_block_staff_ping: bool = True
    moderation_duplicate_count: int = 4
    moderation_duplicate_window_seconds: int = 30
    moderation_fast_message_count: int = 8
    moderation_fast_message_window_seconds: int = 8
    moderation_emoji_limit: int = 15
    moderation_newline_limit: int = 30
    moderation_zalgo_enabled: bool = True
    # Automod filters switched off from the panel's Automod page (ids: services.moderation.FILTER_OFF,
    # plus scam_image and phishdestroy_domain). Their thresholds are kept for when they're turned back on.
    moderation_disabled_filters: Sequence[str] = ()
    # Per-filter exempt channels/roles and action override, JSON written by the panel's Automod page:
    # {"discord_invite": {"action": "alert|delete|warn|timeout", "channels": ["id"], "roles": ["id"]}}.
    moderation_filter_rules: str = ""
    # Anti-raid and join gate. Actions: alert | timeout | kick.
    moderation_raid_join_count: int = 10
    moderation_raid_join_window_seconds: int = 60
    moderation_raid_mode_minutes: int = 10
    moderation_raid_action: str = "timeout"
    moderation_new_account_days: int = 3
    moderation_new_account_action: str = "alert"
    # Scam images: known scam pictures matched by perceptual hash; distance is bits apart out of 64 (lower = stricter).
    moderation_scam_images_enabled: bool = True
    # Shadow mode while the list is new: a match only posts a review alert (Delete & learn / Dismiss).
    moderation_scam_images_enforce: bool = False
    moderation_scam_image_distance: int = 6
    # Weekly digest, Mondays; empty channel = the text channel named staff-general.
    moderation_digest_enabled: bool = True
    moderation_digest_channel_id: int | None = None
    # Build gate: a Java push asks staff-devs before the dev-jar workflow runs. Empty channel = dev_jar_review_channel_id.
    build_gate_enabled: bool = True
    build_gate_channel_id: int | None = None
    build_gate_webhook_path: str = "/dmz-github-push"
    build_gate_workflow: str = "dev-jar-upload.yml"
    build_gate_expire_minutes: int = 60
    build_gate_window_minutes: int = 30
    github_push_webhook_secret: str | None = None


def _get_env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name, default)
    if value is None:
        return None
    value = value.strip()
    return value if value else None


def _settings_overrides_path() -> Path:
    configured = Path(DEFAULT_SETTINGS_OVERRIDES_PATH)
    if configured.is_absolute():
        return configured
    return Path(__file__).resolve().parents[2] / configured


def _build_settings_from_env() -> Settings:
    token = _require_env("DISCORD_TOKEN")
    anthropic_api_key = _require_env("ANTHROPIC_API_KEY")

    PGDSN = _get_env("PGDSN")
    PGPASSWORD = _get_env("PGPASSWORD")

    GH_APP_PRIVATE_KEY_PEM = _require_env("GH_APP_PRIVATE_KEY_PEM")

    PATREON_CREATOR_TOKEN = _get_env("PATREON_CREATOR_TOKEN")
    DISCORD_OAUTH_CLIENT_SECRET = _get_env("DISCORD_OAUTH_CLIENT_SECRET")
    PATREON_OAUTH_CLIENT_SECRET = _get_env("PATREON_OAUTH_CLIENT_SECRET")
    PATREON_WEBHOOK_SECRET = _get_env("PATREON_WEBHOOK_SECRET")
    CURSEFORGE_API_KEY = _get_env("CURSEFORGE_API_KEY")

    return Settings(
        discord_token=token,
        discord_oauth_client_id=_get_env("DISCORD_OAUTH_CLIENT_ID") or DEFAULT_DISCORD_OAUTH_CLIENTID,
        discord_oauth_client_secret=DISCORD_OAUTH_CLIENT_SECRET,
        panel_session_secret=_get_env("PANEL_SESSION_SECRET"),
        mail_user=_get_env("MAIL_USER"),
        mail_password=_get_env("MAIL_PASSWORD"),
        notion_token=_get_env("NOTION_TOKEN"),
        notion_webhook_token=_get_env("NOTION_WEBHOOK_TOKEN"),
        discord_oauth_redirect_uri=(
            _get_env("DISCORD_OAUTH_REDIRECT_URI", DEFAULT_DISCORD_OAUTH_REDIRECT_URI)
            or DEFAULT_DISCORD_OAUTH_REDIRECT_URI
        ),
        dev_guild_id=DEFAULT_DEV_GUILD_ID,
        log_level=DEFAULT_LOG_LEVEL,
        initial_extensions=DEFAULT_INITIAL_EXTENSIONS,
        anthropic_api_key=anthropic_api_key,
        ai_model=_get_env("AI_MODEL", DEFAULT_AI_MODEL) or DEFAULT_AI_MODEL,
        ai_support_model=(
            _get_env("AI_SUPPORT_MODEL", DEFAULT_AI_SUPPORT_MODEL)
            or DEFAULT_AI_SUPPORT_MODEL
        ),
        ai_support_escalation_model=(
            _get_env("AI_SUPPORT_ESCALATION_MODEL", DEFAULT_AI_SUPPORT_ESCALATION_MODEL)
            or DEFAULT_AI_SUPPORT_ESCALATION_MODEL
        ),
        ai_support_escalation_confidence=_get_env_float_default(
            "AI_SUPPORT_ESCALATION_CONFIDENCE",
            DEFAULT_AI_SUPPORT_ESCALATION_CONFIDENCE,
        ),
        ai_daily_small_token_limit=_get_env_int(
            "AI_DAILY_SMALL_TOKEN_LIMIT", DEFAULT_AI_DAILY_SMALL_TOKEN_LIMIT
        ),
        ai_daily_big_token_limit=_get_env_int(
            "AI_DAILY_BIG_TOKEN_LIMIT", DEFAULT_AI_DAILY_BIG_TOKEN_LIMIT
        ),
        ai_monthly_budget_usd=_get_env_float_default("AI_MONTHLY_BUDGET_USD", DEFAULT_AI_MONTHLY_BUDGET_USD),
        ai_budget_cycle_day=_get_env_int("AI_BUDGET_CYCLE_DAY", DEFAULT_AI_BUDGET_CYCLE_DAY),
        ai_support_effort=(
            _get_env("AI_SUPPORT_EFFORT", DEFAULT_AI_SUPPORT_EFFORT)
            or DEFAULT_AI_SUPPORT_EFFORT
        ),
        ai_support_fast_effort=(
            _get_env("AI_SUPPORT_FAST_EFFORT", DEFAULT_AI_SUPPORT_FAST_EFFORT)
            or DEFAULT_AI_SUPPORT_FAST_EFFORT
        ),
        ai_support_max_output_tokens=(
            _get_env_int(
                "AI_SUPPORT_MAX_OUTPUT_TOKENS",
                DEFAULT_AI_SUPPORT_MAX_OUTPUT_TOKENS,
            )
            or DEFAULT_AI_SUPPORT_MAX_OUTPUT_TOKENS
        ),
        ai_knowledge_max_results=(
            _get_env_int(
                "AI_KNOWLEDGE_MAX_RESULTS",
                DEFAULT_AI_KNOWLEDGE_MAX_RESULTS,
            )
            or DEFAULT_AI_KNOWLEDGE_MAX_RESULTS
        ),
        ai_faq_suggestion_model=(
            _get_env("AI_FAQ_SUGGESTION_MODEL", DEFAULT_AI_FAQ_SUGGESTION_MODEL)
            or DEFAULT_AI_FAQ_SUGGESTION_MODEL
        ),
        ai_faq_generated_path=(
            _get_env("AI_FAQ_GENERATED_PATH", DEFAULT_AI_FAQ_GENERATED_PATH)
            or DEFAULT_AI_FAQ_GENERATED_PATH
        ),
        wiki_api_url=_get_env("WIKI_API_URL", DEFAULT_WIKI_API_URL) or DEFAULT_WIKI_API_URL,
        wiki_base_url=(
            _get_env("WIKI_BASE_URL", DEFAULT_WIKI_BASE_URL) or DEFAULT_WIKI_BASE_URL
        ),
        ai_vision_model=(
            _get_env("AI_VISION_MODEL", DEFAULT_AI_VISION_MODEL)
            or DEFAULT_AI_VISION_MODEL
        ),
        ai_translation_model=(
            _get_env("AI_TRANSLATION_MODEL", DEFAULT_AI_TRANSLATION_MODEL)
            or DEFAULT_AI_TRANSLATION_MODEL
        ),
        ai_bugreport_model=(
            _get_env("AI_BUGREPORT_MODEL", DEFAULT_AI_BUGREPORT_MODEL)
            or DEFAULT_AI_BUGREPORT_MODEL
        ),
        bug_reports_enabled=_get_env_bool("BUG_REPORTS_ENABLED", DEFAULT_BUG_REPORTS_ENABLED),
        bug_report_forum_channel_id=_get_env_int(
            "BUG_REPORT_FORUM_CHANNEL_ID",
            DEFAULT_BUG_REPORT_FORUM_CHANNEL_ID,
        ),
        bug_report_repo=(
            _get_env("BUG_REPORT_REPO", DEFAULT_BUG_REPORT_REPO) or DEFAULT_BUG_REPORT_REPO
        ),
        bug_report_poll_minutes=(
            _get_env_int("BUG_REPORT_POLL_MINUTES", DEFAULT_BUG_REPORT_POLL_MINUTES)
            or DEFAULT_BUG_REPORT_POLL_MINUTES
        ),
        POSTGRES_DSN=PGDSN,
        PGHOST=DEFAULT_PGHOST,
        PGPORT=DEFAULT_PGPORT,
        PGUSER=DEFAULT_PGUSER,
        PGPASSWORD=PGPASSWORD,
        PGDB=DEFAULT_PGDB,
        GH_APP_ID=DEFAULT_GH_APP_ID,
        GH_INSTALLATION_ID=DEFAULT_GH_INSTALLATION_ID,
        GH_APP_PRIVATE_KEY_PEM=GH_APP_PRIVATE_KEY_PEM,
        GITHUB_OWNER=DEFAULT_GITHUB_OWNER,
        GITHUB_REPOS=DEFAULT_GITHUB_REPOS,
        GITHUB_DEFAULT_REPO=DEFAULT_GITHUB_DEFAULT_REPO,
        GITHUB_WHITELIST_REPO=DEFAULT_GITHUB_WHITELIST_REPO,
        GITHUB_BASE_BRANCH=DEFAULT_GITHUB_BASE_BRANCH,
        GITHUB_WHITELIST_FILE_PATH=DEFAULT_GITHUB_WHITELIST_FILE_PATH,
        PATREON_CREATOR_TOKEN=PATREON_CREATOR_TOKEN,
        PATREON_CAMPAIGN_ID=(
            _get_env("PATREON_CAMPAIGN_ID", DEFAULT_PATREON_CAMPAIGN_ID)
            or DEFAULT_PATREON_CAMPAIGN_ID
        ),
        patreon_welcome_channel_id=_get_env_int(
            "PATREON_WELCOME_CHANNEL_ID",
            DEFAULT_PATREON_WELCOME_CHANNEL_ID,
        ),
        patreon_bot_user_id=_get_env_int(
            "PATREON_BOT_USER_ID",
            DEFAULT_PATREON_BOT_USER_ID,
        ),
        patreon_announcement_channel_id=_get_env_int(
            "PATREON_ANNOUNCEMENT_CHANNEL_ID",
            DEFAULT_PATREON_ANNOUNCEMENT_CHANNEL_ID,
        ),
        patreon_access_role_ids=_get_env_int_list(
            "PATREON_ACCESS_ROLE_IDS",
            DEFAULT_PATREON_ACCESS_ROLE_IDS,
        ),
        patreon_eligible_tier_ids=_get_env_str_list(
            "PATREON_ELIGIBLE_TIER_IDS",
            DEFAULT_PATREON_ELIGIBLE_TIER_IDS,
        ),
        patreon_perk_tier_titles=_get_env_str_list("PATREON_PERK_TIER_TITLES", ("Benefactor",)),
        patreon_perk_user_ids=_get_env_int_list("PATREON_PERK_USER_IDS", (403023260012249089,)),  # Yuseix
        patreon_test_user_ids=_get_env_int_list("PATREON_TEST_USER_IDS", ()),
        patreon_oauth_client_id=_get_env("PATREON_OAUTH_CLIENT_ID"),
        patreon_oauth_client_secret=PATREON_OAUTH_CLIENT_SECRET,
        patreon_oauth_redirect_uri=DEFAULT_PATREON_OAUTH_REDIRECT_URI,
        patreon_webhook_secret=PATREON_WEBHOOK_SECRET,
        patreon_admin_ping_role_id=_get_env_int(
            "PATREON_ADMIN_PING_ROLE_ID",
            DEFAULT_PATREON_ADMIN_PING_ROLE_ID,
        ),
        patreon_contributor_role_id=_get_env_int(
            "PATREON_CONTRIBUTOR_ROLE_ID",
            DEFAULT_PATREON_CONTRIBUTOR_ROLE_ID,
        ),
        patreon_benefactor_role_id=_get_env_int(
            "PATREON_BENEFACTOR_ROLE_ID",
            DEFAULT_PATREON_BENEFACTOR_ROLE_ID,
        ),
        patreon_supporter_role_id=_get_env_int("PATREON_SUPPORTER_ROLE_ID", DEFAULT_PATREON_SUPPORTER_ROLE_ID),
        patreon_onboarding_fallback_channel_id=_get_env_int(
            "PATREON_ONBOARDING_FALLBACK_CHANNEL_ID",
            DEFAULT_PATREON_ONBOARDING_FALLBACK_CHANNEL_ID,
        ),
        bot_restart_channel_id=_get_env_int(
            "BOT_RESTART_CHANNEL_ID",
            DEFAULT_BOT_RESTART_CHANNEL_ID,
        ),
        release_webhook_enabled=_get_env_bool(
            "RELEASE_WEBHOOK_ENABLED",
            DEFAULT_RELEASE_WEBHOOK_ENABLED,
        ),
        release_webhook_host=(
            _get_env("RELEASE_WEBHOOK_HOST", DEFAULT_RELEASE_WEBHOOK_HOST)
            or DEFAULT_RELEASE_WEBHOOK_HOST
        ),
        release_webhook_port=(
            _get_env_int("RELEASE_WEBHOOK_PORT", DEFAULT_RELEASE_WEBHOOK_PORT)
            or DEFAULT_RELEASE_WEBHOOK_PORT
        ),
        release_webhook_path=(
            _get_env("RELEASE_WEBHOOK_PATH", DEFAULT_RELEASE_WEBHOOK_PATH)
            or DEFAULT_RELEASE_WEBHOOK_PATH
        ),
        release_webhook_secret=_get_env("DMZ_RELEASE_BOT_WEBHOOK_SECRET"),
        github_push_webhook_secret=_get_env("GITHUB_PUSH_WEBHOOK_SECRET"),
        dev_jar_download_enabled=_get_env_bool(
            "DEV_JAR_DOWNLOAD_ENABLED",
            DEFAULT_DEV_JAR_DOWNLOAD_ENABLED,
        ),
        dev_jar_download_channel_id=_get_env_int(
            "DEV_JAR_DOWNLOAD_CHANNEL_ID",
            DEFAULT_DEV_JAR_DOWNLOAD_CHANNEL_ID,
        ),
        dev_jar_review_channel_id=_get_env_int(
            "DEV_JAR_REVIEW_CHANNEL_ID",
            DEFAULT_DEV_JAR_REVIEW_CHANNEL_ID,
        ),
        dev_jar_download_public_base_url=_get_env(
            "DEV_JAR_DOWNLOAD_PUBLIC_BASE_URL",
            DEFAULT_DEV_JAR_DOWNLOAD_PUBLIC_BASE_URL,
        ),
        dev_jar_download_upload_dir=(
            _get_env("DEV_JAR_DOWNLOAD_UPLOAD_DIR", DEFAULT_DEV_JAR_DOWNLOAD_UPLOAD_DIR)
            or DEFAULT_DEV_JAR_DOWNLOAD_UPLOAD_DIR
        ),
        dev_jar_download_webhook_path=(
            _get_env("DEV_JAR_DOWNLOAD_WEBHOOK_PATH", DEFAULT_DEV_JAR_DOWNLOAD_WEBHOOK_PATH)
            or DEFAULT_DEV_JAR_DOWNLOAD_WEBHOOK_PATH
        ),
        dev_jar_download_download_path=(
            _get_env("DEV_JAR_DOWNLOAD_DOWNLOAD_PATH", DEFAULT_DEV_JAR_DOWNLOAD_DOWNLOAD_PATH)
            or DEFAULT_DEV_JAR_DOWNLOAD_DOWNLOAD_PATH
        ),
        dev_jar_download_token_ttl_seconds=(
            _get_env_int(
                "DEV_JAR_DOWNLOAD_TOKEN_TTL_SECONDS",
                DEFAULT_DEV_JAR_DOWNLOAD_TOKEN_TTL_SECONDS,
            )
            or DEFAULT_DEV_JAR_DOWNLOAD_TOKEN_TTL_SECONDS
        ),
        dev_jar_announcement_channel_ids=_get_env_int_list(
            "DEV_JAR_ANNOUNCEMENT_CHANNEL_IDS",
            DEFAULT_DEV_JAR_ANNOUNCEMENT_CHANNEL_IDS,
        ),
        dev_jar_patreon_role_ids=_get_env_int_list(
            "DEV_JAR_PATREON_ROLE_IDS",
            DEFAULT_DEV_JAR_PATREON_ROLE_IDS,
        ),
        dev_jar_tester_role_ids=_get_env_int_list(
            "DEV_JAR_TESTER_ROLE_IDS",
            DEFAULT_DEV_JAR_TESTER_ROLE_IDS,
        ),
        patch_notes_repo=(
            _get_env("PATCH_NOTES_REPO", DEFAULT_PATCH_NOTES_REPO)
            or DEFAULT_PATCH_NOTES_REPO
        ),
        patch_notes_branch=(
            _get_env("PATCH_NOTES_BRANCH", DEFAULT_PATCH_NOTES_BRANCH)
            or DEFAULT_PATCH_NOTES_BRANCH
        ),
        patch_notes_file_path=(
            _get_env("PATCH_NOTES_FILE_PATH", DEFAULT_PATCH_NOTES_FILE_PATH)
            or DEFAULT_PATCH_NOTES_FILE_PATH
        ),
        ai_support_enabled=_get_env_bool("AI_SUPPORT_ENABLED", DEFAULT_AI_SUPPORT_ENABLED),
        ai_ticket_category_id=_get_env_int("AI_TICKET_CATEGORY_ID", DEFAULT_AI_TICKET_CATEGORY_ID),
        ai_support_allowed_role_ids=_get_env_int_list(
            "AI_SUPPORT_ALLOWED_ROLE_IDS",
            DEFAULT_AI_SUPPORT_ALLOWED_ROLE_IDS,
        ),
        ai_support_history_limit=_get_env_int("AI_SUPPORT_HISTORY_LIMIT", DEFAULT_AI_SUPPORT_HISTORY_LIMIT) or DEFAULT_AI_SUPPORT_HISTORY_LIMIT,
        ai_support_timeout_seconds=_get_env_int("AI_SUPPORT_TIMEOUT_SECONDS", DEFAULT_AI_SUPPORT_TIMEOUT_SECONDS) or DEFAULT_AI_SUPPORT_TIMEOUT_SECONDS,
        ai_support_typing_lead_seconds=_get_env_int("AI_SUPPORT_TYPING_LEAD_SECONDS", DEFAULT_AI_SUPPORT_TYPING_LEAD_SECONDS) or DEFAULT_AI_SUPPORT_TYPING_LEAD_SECONDS,
        ai_support_debounce_seconds=_get_env_float_default(
            "AI_SUPPORT_DEBOUNCE_SECONDS",
            DEFAULT_AI_SUPPORT_DEBOUNCE_SECONDS,
        ),
        ai_ticket_resolve_min_confidence=_get_env_float_default("AI_TICKET_RESOLVE_MIN_CONFIDENCE", DEFAULT_AI_TICKET_RESOLVE_MIN_CONFIDENCE),
        ai_ticket_resolve_prompt_exponent=_get_env_float_default("AI_TICKET_RESOLVE_PROMPT_EXPONENT", DEFAULT_AI_TICKET_RESOLVE_PROMPT_EXPONENT),
        ai_staff_task_user_ids=_get_env_int_list("AI_STAFF_TASK_USER_IDS", DEFAULT_AI_STAFF_TASK_USER_IDS),
        ai_ticket_escalation_role_ids=_get_env_int_list("AI_TICKET_ESCALATION_ROLE_IDS", DEFAULT_AI_TICKET_ESCALATION_ROLE_IDS),
        ticket_closed_category_id=_get_env_int("TICKET_CLOSED_CATEGORY_ID", 1303543643377893466),
        support_info_channel_id=_get_env_int("SUPPORT_INFO_CHANNEL_ID", 1567803358432067735),
        ticket_log_channel_id=_get_env_int("TICKET_LOG_CHANNEL_ID", 1567803358432067735),
        welcome_channel_id=_get_env_int("WELCOME_CHANNEL_ID", DEFAULT_WELCOME_CHANNEL_ID),
        member_role_id=_get_env_int("MEMBER_ROLE_ID", DEFAULT_MEMBER_ROLE_ID),
        member_role_name=_get_env("MEMBER_ROLE_NAME", "Member") or "Member",
        ticket_dm_transcript=_get_env_bool("TICKET_DM_TRANSCRIPT", True),
        ticket_transcript_public_url=_get_env("TICKET_TRANSCRIPT_PUBLIC_URL", "https://tickets.dragonminez.com")
        or "https://tickets.dragonminez.com",
        ticket_transcript_dir=_get_env("TICKET_TRANSCRIPT_DIR", "data/ticket_transcripts") or "data/ticket_transcripts",
        ticket_transcript_retention_days=_get_env_int("TICKET_TRANSCRIPT_RETENTION_DAYS", 30) or 0,
        log_page_public_url=_get_env("LOG_PAGE_PUBLIC_URL", "https://logs.dragonminez.com") or "https://logs.dragonminez.com",
        log_page_dir=_get_env("LOG_PAGE_DIR", "data/log_pages") or "data/log_pages",
        log_ai_enabled=_get_env_bool("LOG_AI_ENABLED", True),
        log_ai_daily_limit=_get_env_int("LOG_AI_DAILY_LIMIT", 3) or 0,
        log_ai_patron_daily_limit=_get_env_int("LOG_AI_PATRON_DAILY_LIMIT", 10) or 0,
        log_corpus_channel_id=_get_env_int("LOG_CORPUS_CHANNEL_ID", 1350534736795275357),
        log_corpus_ping_threshold=_get_env_int("LOG_CORPUS_PING_THRESHOLD", 20) or 0,
        ai_ticket_summary_model=_get_env("AI_TICKET_SUMMARY_MODEL", DEFAULT_AI_TICKET_SUMMARY_MODEL) or DEFAULT_AI_TICKET_SUMMARY_MODEL,
        message_presets_path=_get_env("MESSAGE_PRESETS_PATH", DEFAULT_MESSAGE_PRESETS_PATH) or DEFAULT_MESSAGE_PRESETS_PATH,
        announcement_source_channel_id=_get_env_int(
            "ANNOUNCEMENT_SOURCE_CHANNEL_ID",
            DEFAULT_ANNOUNCEMENT_SOURCE_CHANNEL_ID,
        ),
        announcement_spanish_channel_id=_get_env_int(
            "ANNOUNCEMENT_SPANISH_CHANNEL_ID",
            DEFAULT_ANNOUNCEMENT_SPANISH_CHANNEL_ID,
        ),
        announcement_portuguese_channel_id=_get_env_int(
            "ANNOUNCEMENT_PORTUGUESE_CHANNEL_ID",
            DEFAULT_ANNOUNCEMENT_PORTUGUESE_CHANNEL_ID,
        ),
        releases_channel_id=_get_env_int(
            "RELEASES_CHANNEL_ID",
            DEFAULT_RELEASES_CHANNEL_ID,
        ),
        sneak_peeks_channel_id=_get_env_int(
            "SNEAK_PEEKS_CHANNEL_ID",
            DEFAULT_SNEAK_PEEKS_CHANNEL_ID,
        ),
        announcement_role_en_id=_get_env_int(
            "ANNOUNCEMENT_ROLE_EN_ID",
            DEFAULT_ANNOUNCEMENT_ROLE_EN_ID,
        ),
        announcement_role_es_id=_get_env_int(
            "ANNOUNCEMENT_ROLE_ES_ID",
            DEFAULT_ANNOUNCEMENT_ROLE_ES_ID,
        ),
        announcement_role_pt_id=_get_env_int(
            "ANNOUNCEMENT_ROLE_PT_ID",
            DEFAULT_ANNOUNCEMENT_ROLE_PT_ID,
        ),
        curseforge_api_key=CURSEFORGE_API_KEY,
        curseforge_enabled=_get_env_bool("CURSEFORGE_ENABLED", DEFAULT_CURSEFORGE_ENABLED),
        curseforge_project_id=(
            _get_env_int("CURSEFORGE_PROJECT_ID", DEFAULT_CURSEFORGE_PROJECT_ID)
            or DEFAULT_CURSEFORGE_PROJECT_ID
        ),
        curseforge_project_slug=(
            _get_env("CURSEFORGE_PROJECT_SLUG", DEFAULT_CURSEFORGE_PROJECT_SLUG)
            or DEFAULT_CURSEFORGE_PROJECT_SLUG
        ),
        curseforge_announcement_channel_id=_get_env_int(
            "CURSEFORGE_ANNOUNCEMENT_CHANNEL_ID",
            DEFAULT_CURSEFORGE_ANNOUNCEMENT_CHANNEL_ID,
        ),
        curseforge_poll_minutes=(
            _get_env_int("CURSEFORGE_POLL_MINUTES", DEFAULT_CURSEFORGE_POLL_MINUTES)
            or DEFAULT_CURSEFORGE_POLL_MINUTES
        ),
        discord_log_forwarding_enabled=_get_env_bool(
            "DISCORD_LOG_FORWARDING_ENABLED",
            DEFAULT_DISCORD_LOG_FORWARDING_ENABLED,
        ),
        self_update_auto_apply=_get_env_bool("SELF_UPDATE_AUTO_APPLY", DEFAULT_SELF_UPDATE_AUTO_APPLY),
        discord_log_min_level=(
            _get_env("DISCORD_LOG_MIN_LEVEL", DEFAULT_DISCORD_LOG_MIN_LEVEL)
            or DEFAULT_DISCORD_LOG_MIN_LEVEL
        ),
        moderation_enabled=_get_env_bool("MODERATION_ENABLED", DEFAULT_MODERATION_ENABLED),
        moderation_log_channel_id=_get_env_int(
            "MODERATION_LOG_CHANNEL_ID",
            DEFAULT_MODERATION_LOG_CHANNEL_ID,
        ),
        moderation_exempt_role_ids=_get_env_int_list(
            "MODERATION_EXEMPT_ROLE_IDS",
            DEFAULT_MODERATION_EXEMPT_ROLE_IDS,
        ),
        moderation_excluded_channel_ids=_get_env_int_list(
            "MODERATION_EXCLUDED_CHANNEL_IDS",
            DEFAULT_MODERATION_EXCLUDED_CHANNEL_IDS,
        ),
        moderation_blocked_domains=_get_env_str_list(
            "MODERATION_BLOCKED_DOMAINS",
            DEFAULT_MODERATION_BLOCKED_DOMAINS,
        ),
        moderation_allowed_domains=_get_env_str_list(
            "MODERATION_ALLOWED_DOMAINS",
            DEFAULT_MODERATION_ALLOWED_DOMAINS,
        ),
        moderation_block_discord_invites=_get_env_bool(
            "MODERATION_BLOCK_DISCORD_INVITES",
            DEFAULT_MODERATION_BLOCK_DISCORD_INVITES,
        ),
        moderation_image_burst_count=(
            _get_env_int(
                "MODERATION_IMAGE_BURST_COUNT",
                DEFAULT_MODERATION_IMAGE_BURST_COUNT,
            )
            or DEFAULT_MODERATION_IMAGE_BURST_COUNT
        ),
        moderation_image_burst_window_seconds=(
            _get_env_int(
                "MODERATION_IMAGE_BURST_WINDOW_SECONDS",
                DEFAULT_MODERATION_IMAGE_BURST_WINDOW_SECONDS,
            )
            or DEFAULT_MODERATION_IMAGE_BURST_WINDOW_SECONDS
        ),
        moderation_image_burst_min_messages=(
            _get_env_int(
                "MODERATION_IMAGE_BURST_MIN_MESSAGES",
                DEFAULT_MODERATION_IMAGE_BURST_MIN_MESSAGES,
            )
            or DEFAULT_MODERATION_IMAGE_BURST_MIN_MESSAGES
        ),
        moderation_image_burst_timeout_seconds=(
            _get_env_int(
                "MODERATION_IMAGE_BURST_TIMEOUT_SECONDS",
                DEFAULT_MODERATION_IMAGE_BURST_TIMEOUT_SECONDS,
            )
            or DEFAULT_MODERATION_IMAGE_BURST_TIMEOUT_SECONDS
        ),
        moderation_image_burst_purge_seconds=(
            _get_env_int(
                "MODERATION_IMAGE_BURST_PURGE_SECONDS",
                DEFAULT_MODERATION_IMAGE_BURST_PURGE_SECONDS,
            )
            or DEFAULT_MODERATION_IMAGE_BURST_PURGE_SECONDS
        ),
        moderation_link_burst_count=(
            _get_env_int(
                "MODERATION_LINK_BURST_COUNT",
                DEFAULT_MODERATION_LINK_BURST_COUNT,
            )
            or DEFAULT_MODERATION_LINK_BURST_COUNT
        ),
        moderation_link_burst_window_seconds=(
            _get_env_int(
                "MODERATION_LINK_BURST_WINDOW_SECONDS",
                DEFAULT_MODERATION_LINK_BURST_WINDOW_SECONDS,
            )
            or DEFAULT_MODERATION_LINK_BURST_WINDOW_SECONDS
        ),
        phishdestroy_enabled=_get_env_bool(
            "PHISHDESTROY_ENABLED",
            DEFAULT_PHISHDESTROY_ENABLED,
        ),
        phishdestroy_api_base_url=(
            _get_env("PHISHDESTROY_API_BASE_URL", DEFAULT_PHISHDESTROY_API_BASE_URL)
            or DEFAULT_PHISHDESTROY_API_BASE_URL
        ),
        phishdestroy_action=(
            _get_env("PHISHDESTROY_ACTION", DEFAULT_PHISHDESTROY_ACTION)
            or DEFAULT_PHISHDESTROY_ACTION
        ),
        phishdestroy_timeout_seconds=(
            _get_env_int("PHISHDESTROY_TIMEOUT_SECONDS", DEFAULT_PHISHDESTROY_TIMEOUT_SECONDS)
            or DEFAULT_PHISHDESTROY_TIMEOUT_SECONDS
        ),
        phishdestroy_safe_ttl_seconds=(
            _get_env_int("PHISHDESTROY_SAFE_TTL_SECONDS", DEFAULT_PHISHDESTROY_SAFE_TTL_SECONDS)
            or DEFAULT_PHISHDESTROY_SAFE_TTL_SECONDS
        ),
        phishdestroy_threat_ttl_seconds=(
            _get_env_int("PHISHDESTROY_THREAT_TTL_SECONDS", DEFAULT_PHISHDESTROY_THREAT_TTL_SECONDS)
            or DEFAULT_PHISHDESTROY_THREAT_TTL_SECONDS
        ),
        phishdestroy_recovery_interval_seconds=(
            _get_env_int(
                "PHISHDESTROY_RECOVERY_INTERVAL_SECONDS",
                DEFAULT_PHISHDESTROY_RECOVERY_INTERVAL_SECONDS,
            )
            or DEFAULT_PHISHDESTROY_RECOVERY_INTERVAL_SECONDS
        ),
        power_level_enabled=_get_env_bool("POWER_LEVEL_ENABLED", DEFAULT_POWER_LEVEL_ENABLED),
        power_level_excluded_channel_ids=_get_env_int_list(
            "POWER_LEVEL_EXCLUDED_CHANNEL_IDS",
            DEFAULT_POWER_LEVEL_EXCLUDED_CHANNEL_IDS,
        ),
        power_level_role_rewards=(
            _get_env("POWER_LEVEL_ROLE_REWARDS", DEFAULT_POWER_LEVEL_ROLE_REWARDS)
            or DEFAULT_POWER_LEVEL_ROLE_REWARDS
        ),
        power_level_leaderboard_size=(
            _get_env_int("POWER_LEVEL_LEADERBOARD_SIZE", DEFAULT_POWER_LEVEL_LEADERBOARD_SIZE)
            or DEFAULT_POWER_LEVEL_LEADERBOARD_SIZE
        ),
        ask_allowed_channel_ids=_get_env_int_list(
            "ASK_ALLOWED_CHANNEL_IDS",
            DEFAULT_ASK_ALLOWED_CHANNEL_IDS,
        ),
        ask_rate_limit_window_seconds=(
            _get_env_int("ASK_RATE_LIMIT_WINDOW_SECONDS", DEFAULT_ASK_RATE_LIMIT_WINDOW_SECONDS)
            or DEFAULT_ASK_RATE_LIMIT_WINDOW_SECONDS
        ),
        ask_rate_limit_max_calls=(
            _get_env_int("ASK_RATE_LIMIT_MAX_CALLS", DEFAULT_ASK_RATE_LIMIT_MAX_CALLS)
            or DEFAULT_ASK_RATE_LIMIT_MAX_CALLS
        ),
        showcase_threshold=(
            _get_env_int("SHOWCASE_THRESHOLD", DEFAULT_SHOWCASE_THRESHOLD)
            or DEFAULT_SHOWCASE_THRESHOLD
        ),
        showcase_source_channel_ids=_get_env_int_list(
            "SHOWCASE_SOURCE_CHANNEL_IDS",
            DEFAULT_SHOWCASE_SOURCE_CHANNEL_IDS,
        ),
        showcase_target_channel_id=_get_env_int(
            "SHOWCASE_TARGET_CHANNEL_ID",
            DEFAULT_SHOWCASE_TARGET_CHANNEL_ID,
        ),
        showcase_reaction_emoji=(
            _get_env("SHOWCASE_REACTION_EMOJI", DEFAULT_SHOWCASE_REACTION_EMOJI)
            or DEFAULT_SHOWCASE_REACTION_EMOJI
        ),
    )


def load_settings_overrides() -> dict[str, Any]:
    path = _settings_overrides_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def save_settings_overrides(overrides: dict[str, Any]) -> None:
    path = _settings_overrides_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8")


def get_editable_setting_names() -> tuple[str, ...]:
    names = [
        name
        for name in Settings.__annotations__
        if name not in NON_OVERRIDABLE_SETTINGS
    ]
    return tuple(sorted(names))


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    origin = get_origin(annotation)
    if origin not in {Union, UnionType}:
        return annotation, False
    args = tuple(arg for arg in get_args(annotation) if arg is not type(None))
    if not args:
        return annotation, False
    if len(args) == 1:
        return args[0], True
    return annotation, False


def _parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in TRUE_VALUES:
        return True
    if lowered in FALSE_VALUES:
        return False
    raise ValueError("Expected a boolean value: true/false, yes/no, on/off, or 1/0.")


def _parse_sequence(value: str, *, item_type: type) -> tuple[Any, ...]:
    stripped = value.strip()
    if not stripped:
        return tuple()

    items: list[Any]
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, list):
        items = parsed
    else:
        normalized = stripped.replace("\r", "\n")
        parts: list[str] = []
        for line in normalized.split("\n"):
            parts.extend(segment.strip() for segment in line.split(","))
        items = [part for part in parts if part]

    if item_type is int:
        return tuple(int(item) for item in items)
    return tuple(str(item).strip() for item in items if str(item).strip())


def _coerce_setting_value(field_name: str, raw_value: str) -> Any:
    annotation = Settings.__annotations__[field_name]
    target_type, allows_none = _unwrap_optional(annotation)
    lowered = raw_value.strip().lower()
    if allows_none and lowered in {"none", "null"}:
        return None

    origin = get_origin(target_type)
    if origin in {list, tuple, SequenceABC}:
        item_args = get_args(target_type)
        item_type = item_args[0] if item_args else str
        return _parse_sequence(raw_value, item_type=item_type)
    if target_type is bool:
        return _parse_bool(raw_value)
    if target_type is int:
        return int(raw_value.strip())
    if target_type is float:
        return float(raw_value.strip())
    return raw_value.strip()


def format_setting_value(value: Any) -> str:
    serializable = list(value) if isinstance(value, tuple) else value
    return json.dumps(serializable, ensure_ascii=False)


def set_setting_override(field_name: str, raw_value: str) -> Any:
    if field_name not in get_editable_setting_names():
        raise KeyError(field_name)
    overrides = load_settings_overrides()
    overrides[field_name] = _coerce_setting_value(field_name, raw_value)
    save_settings_overrides(overrides)
    return overrides[field_name]


def reset_setting_override(field_name: str) -> None:
    if field_name not in get_editable_setting_names():
        raise KeyError(field_name)
    overrides = load_settings_overrides()
    overrides.pop(field_name, None)
    save_settings_overrides(overrides)


def load_settings(*, include_overrides: bool = True) -> Settings:
    settings = _build_settings_from_env()
    if not include_overrides:
        return settings

    overrides = load_settings_overrides()
    merged = asdict(settings)
    for field_name in get_editable_setting_names():
        if field_name in overrides:
            merged[field_name] = overrides[field_name]
    return Settings(**merged)
