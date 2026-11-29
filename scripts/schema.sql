-- ============================================================
-- DragonMineZ bot operational schema (idempotent)
-- ============================================================

CREATE TABLE IF NOT EXISTS support_sessions (
    channel_id                 BIGINT PRIMARY KEY,
    openai_conversation_id     TEXT NOT NULL,
    last_response_id           TEXT,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                 TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE support_sessions ADD COLUMN IF NOT EXISTS openai_conversation_id TEXT NOT NULL DEFAULT '';
ALTER TABLE support_sessions ADD COLUMN IF NOT EXISTS last_response_id TEXT;
ALTER TABLE support_sessions ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE support_sessions ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_support_sessions_updated_at
    ON support_sessions (updated_at DESC);

CREATE TABLE IF NOT EXISTS support_ai_traces (
    id                       SERIAL PRIMARY KEY,
    workflow                 TEXT NOT NULL,
    response_id              TEXT,
    openai_conversation_id   TEXT,
    previous_response_id     TEXT,
    model                    TEXT NOT NULL,
    language                 VARCHAR(5),
    channel_id               BIGINT,
    user_id                  BIGINT,
    prompt_cache_key         TEXT,
    file_search_enabled      BOOLEAN NOT NULL DEFAULT FALSE,
    vector_store_ids         TEXT[] NOT NULL DEFAULT '{}',
    tool_names               TEXT[] NOT NULL DEFAULT '{}',
    latency_ms               INTEGER,
    input_tokens             INTEGER,
    output_tokens            INTEGER,
    total_tokens             INTEGER,
    cached_tokens            INTEGER,
    reasoning_tokens         INTEGER,
    reply_text               TEXT,
    input_json               JSONB NOT NULL DEFAULT '[]',
    request_metadata         JSONB NOT NULL DEFAULT '{}',
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS workflow TEXT NOT NULL DEFAULT 'support_question';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS response_id TEXT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS openai_conversation_id TEXT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS previous_response_id TEXT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS model TEXT NOT NULL DEFAULT '';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS language VARCHAR(5);
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS channel_id BIGINT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS user_id BIGINT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS prompt_cache_key TEXT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS file_search_enabled BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS vector_store_ids TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS tool_names TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS latency_ms INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS input_tokens INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS output_tokens INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS total_tokens INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS cached_tokens INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS reasoning_tokens INTEGER;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS reply_text TEXT;
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS input_json JSONB NOT NULL DEFAULT '[]';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS request_metadata JSONB NOT NULL DEFAULT '{}';
ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS idx_support_ai_traces_created_at
    ON support_ai_traces (created_at DESC);

CREATE INDEX IF NOT EXISTS idx_support_ai_traces_response_id
    ON support_ai_traces (response_id);

CREATE INDEX IF NOT EXISTS idx_support_ai_traces_channel_created_at
    ON support_ai_traces (channel_id, created_at DESC);

CREATE TABLE IF NOT EXISTS curseforge_project_state (
    project_id               BIGINT PRIMARY KEY,
    project_slug             TEXT NOT NULL,
    last_processed_file_id   BIGINT,
    last_processed_file_name TEXT,
    last_processed_file_url  TEXT,
    last_processed_at        TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_curseforge_project_state_updated_at
    ON curseforge_project_state (updated_at DESC);

CREATE TABLE IF NOT EXISTS patreon_campaign_state (
    campaign_id              TEXT PRIMARY KEY,
    last_processed_post_id   TEXT,
    last_processed_post_title TEXT,
    last_processed_post_url  TEXT,
    last_processed_at        TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_patreon_campaign_state_updated_at
    ON patreon_campaign_state (updated_at DESC);

CREATE TABLE IF NOT EXISTS patreon_links (
    discord_user_id          BIGINT PRIMARY KEY,
    discord_username         TEXT NOT NULL,
    patreon_user_id          TEXT NOT NULL,
    patreon_member_id        TEXT,
    patreon_full_name        TEXT,
    patron_status            TEXT,
    tier_ids                 TEXT[] NOT NULL DEFAULT '{}',
    last_charge_date         TIMESTAMPTZ,
    entitlement_active       BOOLEAN NOT NULL DEFAULT FALSE,
    linked_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS discord_username TEXT NOT NULL DEFAULT '';
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS patreon_user_id TEXT NOT NULL DEFAULT '';
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS patreon_member_id TEXT;
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS patreon_full_name TEXT;
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS patron_status TEXT;
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS tier_ids TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS last_charge_date TIMESTAMPTZ;
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS entitlement_active BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS linked_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE patreon_links ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS patreon_members (
    member_id                TEXT PRIMARY KEY,
    discord_user_id          BIGINT NOT NULL,
    patron_status            TEXT,
    tier_ids                 TEXT[] NOT NULL DEFAULT '{}',
    tier_titles              TEXT[] NOT NULL DEFAULT '{}',
    last_charge_date         TIMESTAMPTZ,
    last_charge_status       TEXT,
    next_charge_date         TIMESTAMPTZ,
    synced_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_patreon_members_discord_user_id ON patreon_members (discord_user_id);

CREATE TABLE IF NOT EXISTS patreon_role_diffs (
    id          BIGSERIAL PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    counts      JSONB NOT NULL,
    samples     JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_patreon_role_diffs_created_at ON patreon_role_diffs (created_at DESC);

CREATE TABLE IF NOT EXISTS patreon_perk_claims (
    id                       BIGSERIAL PRIMARY KEY,
    discord_user_id          BIGINT NOT NULL,
    perk                     TEXT NOT NULL,
    status                   TEXT NOT NULL DEFAULT 'pending',
    minecraft_username       TEXT NOT NULL DEFAULT '',
    details                  TEXT NOT NULL DEFAULT '',
    ticket_channel_id        BIGINT,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE patreon_perk_claims ADD COLUMN IF NOT EXISTS decided_by BIGINT;
ALTER TABLE patreon_perk_claims ADD COLUMN IF NOT EXISTS notion_page_id TEXT;
ALTER TABLE patreon_perk_claims ADD COLUMN IF NOT EXISTS pr_url TEXT;

-- One live claim per member and perk; a rejected claim frees the perk again.
CREATE UNIQUE INDEX IF NOT EXISTS idx_patreon_perk_claims_live
    ON patreon_perk_claims (discord_user_id, perk) WHERE status <> 'rejected';

CREATE UNIQUE INDEX IF NOT EXISTS idx_patreon_links_patreon_user_id
    ON patreon_links (patreon_user_id);

CREATE INDEX IF NOT EXISTS idx_patreon_links_patreon_member_id
    ON patreon_links (patreon_member_id);

CREATE INDEX IF NOT EXISTS idx_patreon_links_entitlement_active
    ON patreon_links (entitlement_active);

CREATE TABLE IF NOT EXISTS patreon_whitelist_grants (
    id                          BIGSERIAL PRIMARY KEY,
    owner_discord_user_id       BIGINT NOT NULL,
    beneficiary_discord_user_id BIGINT NOT NULL,
    beneficiary_discord_username TEXT NOT NULL,
    minecraft_username          TEXT NOT NULL,
    kind                        TEXT NOT NULL,
    active                      BOOLEAN NOT NULL DEFAULT TRUE,
    source_pr_url               TEXT,
    created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT patreon_whitelist_grants_kind_check
        CHECK (kind IN ('self', 'gift'))
);

ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS owner_discord_user_id BIGINT NOT NULL DEFAULT 0;
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS beneficiary_discord_user_id BIGINT NOT NULL DEFAULT 0;
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS beneficiary_discord_username TEXT NOT NULL DEFAULT '';
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS minecraft_username TEXT NOT NULL DEFAULT '';
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'self';
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS source_pr_url TEXT;
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE patreon_whitelist_grants ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE UNIQUE INDEX IF NOT EXISTS idx_patreon_whitelist_grants_identity
    ON patreon_whitelist_grants (owner_discord_user_id, beneficiary_discord_user_id, kind);

CREATE INDEX IF NOT EXISTS idx_patreon_whitelist_grants_owner_active
    ON patreon_whitelist_grants (owner_discord_user_id, active);

CREATE INDEX IF NOT EXISTS idx_patreon_whitelist_grants_minecraft_username
    ON patreon_whitelist_grants (minecraft_username);


CREATE TABLE IF NOT EXISTS dev_jar_user_downloads (
    discord_user_id BIGINT NOT NULL,
    file_name       TEXT NOT NULL,
    downloaded_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (discord_user_id, file_name)
);

CREATE INDEX IF NOT EXISTS idx_dev_jar_user_downloads_file_name
    ON dev_jar_user_downloads (file_name);

CREATE TABLE IF NOT EXISTS dev_jar_pending_review (
    id                   INTEGER PRIMARY KEY DEFAULT 1,
    channel_id           BIGINT,
    message_id           BIGINT,
    artifact_file_name   TEXT NOT NULL,
    artifact_version     TEXT NOT NULL,
    artifact_commit_sha  TEXT NOT NULL,
    artifact_sha256      TEXT,
    workflow_run_url     TEXT,
    commits              JSONB NOT NULL DEFAULT '[]',
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT dev_jar_pending_review_singleton CHECK (id = 1)
);

CREATE TABLE IF NOT EXISTS dev_jar_published_state (
    id                   INTEGER PRIMARY KEY DEFAULT 1,
    artifact_file_name   TEXT NOT NULL,
    published_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT dev_jar_published_state_singleton CHECK (id = 1)
);

CREATE TABLE IF NOT EXISTS patch_notes_state (
    branch        TEXT NOT NULL,
    file_path     TEXT NOT NULL,
    content_sha   TEXT NOT NULL,
    content       TEXT NOT NULL,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (branch, file_path)
);

CREATE TABLE IF NOT EXISTS bug_reports (
    thread_id          BIGINT PRIMARY KEY,
    guild_id           BIGINT,
    reporter_id        BIGINT,
    triage_message_id  BIGINT,
    repo               TEXT,
    issue_number       INTEGER,
    status             TEXT NOT NULL DEFAULT 'triaged',
    ai_title           TEXT,
    ai_summary         TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT bug_reports_status_check
        CHECK (status IN ('triaged', 'tracked', 'resolved', 'dismissed', 'ticket'))
);

-- 'ticket': the reporter moved the post into a private ticket (the thread is deleted).
ALTER TABLE bug_reports DROP CONSTRAINT IF EXISTS bug_reports_status_check;
ALTER TABLE bug_reports ADD CONSTRAINT bug_reports_status_check
    CHECK (status IN ('triaged', 'tracked', 'resolved', 'dismissed', 'ticket'));

-- The bug's item in the team's Notion Tracker (services/notion_tracker), when one was made.
ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS notion_page_id TEXT;

CREATE INDEX IF NOT EXISTS idx_bug_reports_status
    ON bug_reports (status);

CREATE INDEX IF NOT EXISTS idx_bug_reports_issue
    ON bug_reports (repo, issue_number);

CREATE TABLE IF NOT EXISTS ai_ticket_disabled_channels (
    channel_id   BIGINT PRIMARY KEY,
    disabled_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS member_activity (
    guild_id       BIGINT NOT NULL,
    user_id        BIGINT NOT NULL,
    xp             BIGINT NOT NULL DEFAULT 0,
    level          INTEGER NOT NULL DEFAULT 0,
    last_award_at  TIMESTAMPTZ,
    PRIMARY KEY (guild_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_member_activity_guild_xp
    ON member_activity (guild_id, xp DESC);

CREATE TABLE IF NOT EXISTS showcase_highlights (
    message_id            BIGINT PRIMARY KEY,
    highlight_message_id  BIGINT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE support_ai_traces ADD COLUMN IF NOT EXISTS confidence REAL;

CREATE TABLE IF NOT EXISTS ticket_image_analyses (
    attachment_id            BIGINT PRIMARY KEY,
    channel_id               BIGINT NOT NULL,
    analysis                 TEXT NOT NULL,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ticket_image_analyses_channel
    ON ticket_image_analyses (channel_id);

CREATE TABLE IF NOT EXISTS ticket_transcripts (
    id                       SERIAL PRIMARY KEY,
    channel_id               BIGINT NOT NULL,
    guild_id                 BIGINT,
    channel_name             TEXT,
    requester_id             BIGINT,
    closed_by_id             BIGINT,
    resolved                 BOOLEAN NOT NULL DEFAULT FALSE,
    ai_confidence            REAL,
    message_count            INTEGER NOT NULL DEFAULT 0,
    title                    TEXT,
    problem                  TEXT,
    resolution               TEXT,
    tags                     TEXT[] NOT NULL DEFAULT '{}',
    knowledge_worthy         BOOLEAN NOT NULL DEFAULT FALSE,
    transcript               TEXT NOT NULL DEFAULT '',
    openai_file_id           TEXT,
    closed_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ticket_transcripts_closed_at
    ON ticket_transcripts (closed_at DESC);

-- Hosted HTML transcript: file <ticket_transcript_dir>/<html_token>.html; NULL expiry with a token = kept forever.
ALTER TABLE ticket_transcripts ADD COLUMN IF NOT EXISTS html_token TEXT;
ALTER TABLE ticket_transcripts ADD COLUMN IF NOT EXISTS html_expires_at TIMESTAMPTZ;

CREATE UNIQUE INDEX IF NOT EXISTS idx_ticket_transcripts_html_token
    ON ticket_transcripts (html_token);

CREATE INDEX IF NOT EXISTS idx_ticket_transcripts_channel_id
    ON ticket_transcripts (channel_id);

-- knowledge_docs filename of the closed ticket's knowledge doc (openai_file_id is history only).
ALTER TABLE ticket_transcripts ADD COLUMN IF NOT EXISTS knowledge_filename TEXT;

-- The close summary's support info suggestion ({kind, title, body}); handed to staff review (and cleared) once a
-- staff member turns the closed card's auto-close on.
ALTER TABLE ticket_transcripts ADD COLUMN IF NOT EXISTS support_info JSONB;

-- Support AI knowledge (services/knowledge.py), searched with Postgres full-text search.
-- source: mediawiki (wiki pages), ticket (closed tickets), faq (generated FAQ), local (data/knowledge/*.md).
-- The 'simple' config lets Spanish/Portuguese questions still hit English pages on shared terms.
CREATE TABLE IF NOT EXISTS knowledge_docs (
    filename        TEXT PRIMARY KEY,
    source          TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    url             TEXT,
    content         TEXT NOT NULL,
    content_sha256  TEXT NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    tsv             tsvector GENERATED ALWAYS AS (
        setweight(to_tsvector('english', title), 'A')
        || to_tsvector('english', content)
        || to_tsvector('simple', title || ' ' || content)
    ) STORED
);

CREATE INDEX IF NOT EXISTS idx_knowledge_docs_tsv
    ON knowledge_docs USING GIN (tsv);

CREATE TABLE IF NOT EXISTS panel_audit_log (
    id          BIGSERIAL PRIMARY KEY,
    actor_id    BIGINT NOT NULL,
    action      TEXT NOT NULL,
    target      TEXT,
    details     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_panel_audit_log_created_at
    ON panel_audit_log (created_at DESC);

-- Passive bot logs shown in the web panel (services/panel_logs.py); pruned after 365 days.
CREATE TABLE IF NOT EXISTS panel_logs (
    id          BIGSERIAL PRIMARY KEY,
    level       SMALLINT NOT NULL DEFAULT 20,
    source      TEXT NOT NULL,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    user_id     BIGINT,
    data        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_panel_logs_created_at ON panel_logs (created_at);
CREATE INDEX IF NOT EXISTS idx_panel_logs_source ON panel_logs (source, id DESC);
CREATE INDEX IF NOT EXISTS idx_panel_logs_user ON panel_logs (user_id, id DESC) WHERE user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS mod_cases (
    id                BIGSERIAL PRIMARY KEY,
    guild_id          BIGINT NOT NULL,
    user_id           BIGINT NOT NULL,
    moderator_id      BIGINT,
    action            TEXT NOT NULL,
    reason            TEXT,
    duration_seconds  INTEGER,
    source            TEXT NOT NULL DEFAULT 'panel',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mod_cases_user
    ON mod_cases (guild_id, user_id, created_at DESC);

ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS external_id TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mod_cases_external_id
    ON mod_cases (external_id) WHERE external_id IS NOT NULL;

-- active = FALSE: a deleted warn/note, or a tempban that has been lifted.
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE;
-- Only tempbans set this; Discord lifts timeouts on its own.
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_mod_cases_expiring
    ON mod_cases (expires_at) WHERE active AND expires_at IS NOT NULL;

-- Components V2 case cards: where the card was posted (so it can edit itself when the case ends),
-- the escalation link, the context line frozen at posting time, and who/what ended the case.
-- Timeouts set expires_at too now, so their card flips to "expired" when Discord lifts them.
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS log_channel_id BIGINT;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS log_message_id BIGINT;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS triggered_by BIGINT;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS context TEXT;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS ended_by BIGINT;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ;
ALTER TABLE mod_cases ADD COLUMN IF NOT EXISTS end_note TEXT;

-- Handled automod alerts collapse to a one-liner; the full details live here for "Show details".
CREATE TABLE IF NOT EXISTS mod_alert_cards (
    message_id  BIGINT PRIMARY KEY,
    details     JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Flagged-joiner alerts (raid_guard): recorded the moment the alert is posted, so it's visible in the
-- web panel right away and a bot restart doesn't lose track of the 1h auto-dismiss deadline.
CREATE TABLE IF NOT EXISTS joiner_alerts (
    id                BIGSERIAL PRIMARY KEY,
    guild_id          BIGINT NOT NULL,
    user_id           BIGINT NOT NULL,
    reason            TEXT NOT NULL,
    action_taken      TEXT NOT NULL,
    alert_message_id  BIGINT,
    expires_at        TIMESTAMPTZ NOT NULL,
    outcome           TEXT,
    reviewed_by       BIGINT,
    reviewed_at       TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_joiner_alerts_created
    ON joiner_alerts (guild_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS idx_joiner_alerts_alert
    ON joiner_alerts (alert_message_id) WHERE alert_message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_joiner_alerts_due
    ON joiner_alerts (expires_at) WHERE outcome IS NULL;

-- Build gate (cogs/build_gate.py): a Java push asks staff-devs before the dev-jar workflow runs. Rows are
-- the durable state: the 1h auto-close sweep and the live build-progress tracker both resume from here.
CREATE TABLE IF NOT EXISTS build_requests (
    id          BIGSERIAL PRIMARY KEY,
    repo        TEXT NOT NULL,
    branch      TEXT NOT NULL,
    head_sha    TEXT NOT NULL,
    pusher      TEXT NOT NULL,
    commits     JSONB NOT NULL DEFAULT '[]'::jsonb,
    source      TEXT NOT NULL DEFAULT 'push',
    status      TEXT NOT NULL DEFAULT 'pending',
    channel_id  BIGINT,
    message_id  BIGINT,
    expires_at  TIMESTAMPTZ NOT NULL,
    decided_by  BIGINT,
    decided_at  TIMESTAMPTZ,
    run_id      BIGINT,
    run_url     TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE build_requests ADD COLUMN IF NOT EXISTS changelog TEXT;
ALTER TABLE build_requests ADD COLUMN IF NOT EXISTS preview_message_id BIGINT;

CREATE INDEX IF NOT EXISTS idx_build_requests_created ON build_requests (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_build_requests_open ON build_requests (status) WHERE status IN ('pending', 'building');

-- Channels locked by /lock or a lockdown, with the @everyone overwrites to restore on unlock.
CREATE TABLE IF NOT EXISTS mod_locked_channels (
    channel_id         BIGINT PRIMARY KEY,
    guild_id           BIGINT NOT NULL,
    prev_send          BOOLEAN,
    prev_send_threads  BOOLEAN,
    locked_by          BIGINT,
    locked_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS panel_announcements (
    id            BIGSERIAL PRIMARY KEY,
    author_id     BIGINT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'draft',
    channel_id    BIGINT,
    payload       JSONB NOT NULL DEFAULT '{}'::jsonb,
    send_at       TIMESTAMPTZ,
    message_ids   JSONB,
    error         TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at       TIMESTAMPTZ,
    CONSTRAINT panel_announcements_status_check
        CHECK (status IN ('draft', 'scheduled', 'sending', 'sent', 'failed', 'cancelled'))
);

CREATE INDEX IF NOT EXISTS idx_panel_announcements_due
    ON panel_announcements (send_at)
    WHERE status = 'scheduled';

CREATE INDEX IF NOT EXISTS idx_panel_announcements_history
    ON panel_announcements (created_at DESC)
    WHERE status NOT IN ('draft', 'scheduled');

CREATE INDEX IF NOT EXISTS idx_panel_announcements_drafts
    ON panel_announcements (updated_at DESC)
    WHERE status = 'draft';

-- One row per automod incident. Staff feedback on the alert (False positive / a punitive click)
-- is the tuning signal: per-filter false-positive rates, threshold suggestions, learned scam images.
CREATE TABLE IF NOT EXISTS automod_hits (
    id                BIGSERIAL PRIMARY KEY,
    guild_id          BIGINT NOT NULL,
    user_id           BIGINT NOT NULL,
    reason            TEXT NOT NULL,
    action            TEXT NOT NULL,
    details           TEXT,
    domains           TEXT[] NOT NULL DEFAULT '{}',
    image_hashes      BIGINT[] NOT NULL DEFAULT '{}',
    scam_hash_id      BIGINT,
    warn_case_id      BIGINT,
    timed_out         BOOLEAN NOT NULL DEFAULT FALSE,
    alert_message_id  BIGINT,
    outcome           TEXT,
    reviewed_by       BIGINT,
    reviewed_at       TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_automod_hits_created
    ON automod_hits (guild_id, created_at DESC);

CREATE UNIQUE INDEX IF NOT EXISTS idx_automod_hits_alert
    ON automod_hits (alert_message_id) WHERE alert_message_id IS NOT NULL;

-- Known scam images as 64-bit dHashes (stored signed).
CREATE TABLE IF NOT EXISTS scam_image_hashes (
    id           BIGSERIAL PRIMARY KEY,
    hash         BIGINT NOT NULL UNIQUE,
    source       TEXT NOT NULL,
    added_by     BIGINT,
    note         TEXT,
    hits         INTEGER NOT NULL DEFAULT 0,
    last_hit_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- In-house ticket system (cogs/tickets.py). ticket_counter hands out gapless numbers under a row lock.
CREATE TABLE IF NOT EXISTS ticket_counter (
    id           SMALLINT PRIMARY KEY CHECK (id = 1),
    last_number  BIGINT NOT NULL DEFAULT 0
);

INSERT INTO ticket_counter (id, last_number) VALUES (1, 0) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id           BIGINT PRIMARY KEY,
    guild_id            BIGINT NOT NULL,
    owner_id            BIGINT NOT NULL,
    channel_id          BIGINT,
    category            TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'creating'
                        CHECK (status IN ('creating', 'open', 'closed', 'deleted')),
    channel_name        TEXT,
    language            VARCHAR(5) NOT NULL DEFAULT 'en',
    control_message_id  BIGINT,
    claimed_by          BIGINT,
    closed_by           BIGINT,
    close_reason        TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at           TIMESTAMPTZ,
    deleted_at          TIMESTAMPTZ
);

-- Finished closed stretches (re-open appends one); messages sent in them stay out of transcripts.
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS closed_periods TSTZRANGE[] NOT NULL DEFAULT '{}';

-- Closed as solved: the sweep deletes the channel at delete_at unless the owner re-opens it first.
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS delete_at TIMESTAMPTZ;

-- Someone other than the owner answered and the owner hasn't replied since; the sweep DMs them once per silence.
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS awaiting_owner_since TIMESTAMPTZ;
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS owner_reminded_at TIMESTAMPTZ;

-- /unticket: a permanent channel is no longer a ticket; its row keeps the translations switch.
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS tickets_status_check;
ALTER TABLE tickets ADD CONSTRAINT tickets_status_check
    CHECK (status IN ('creating', 'open', 'closed', 'deleted', 'permanent'));
-- Permanent channels' translations switch.
ALTER TABLE tickets ADD COLUMN IF NOT EXISTS translate BOOLEAN NOT NULL DEFAULT TRUE;

CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_channel_id
    ON tickets (channel_id) WHERE channel_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_tickets_active_owner
    ON tickets (owner_id) WHERE status IN ('creating', 'open');

-- Every update the self-updater applied or tried: hot reloads, full restarts, failed checks.
CREATE TABLE IF NOT EXISTS bot_updates (
    id           BIGSERIAL PRIMARY KEY,
    sha_from     TEXT NOT NULL,
    sha_to       TEXT NOT NULL,
    mode         TEXT NOT NULL,
    result       TEXT NOT NULL,
    duration_ms  INTEGER,
    detail       TEXT,
    applied_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_bot_updates_applied_at
    ON bot_updates (applied_at DESC);

-- Staff-curated support info: temporary known issues (posted daily) and permanent answers, both fed to the support AI.
CREATE TABLE IF NOT EXISTS support_info (
    id                 BIGSERIAL PRIMARY KEY,
    kind               TEXT NOT NULL CHECK (kind IN ('temporary', 'permanent')),
    title              TEXT NOT NULL,
    body               TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('suggested', 'active', 'discarded', 'removed')),
    source             TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'ai', 'feedback')),
    ticket_id          BIGINT,
    expires_at         TIMESTAMPTZ,
    created_by         BIGINT,
    updated_by         BIGINT,
    review_channel_id  BIGINT,
    review_message_id  BIGINT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 'feedback': staff wrote it from the weekly "Answers to fix" card (a 👎 answer, cogs/support_info.py).
ALTER TABLE support_info DROP CONSTRAINT IF EXISTS support_info_source_check;
ALTER TABLE support_info ADD CONSTRAINT support_info_source_check CHECK (source IN ('manual', 'ai', 'feedback'));

CREATE INDEX IF NOT EXISTS idx_support_info_status
    ON support_info (status, created_at DESC);

-- Single row (id = 1): the daily public post of active temporary support info.
CREATE TABLE IF NOT EXISTS support_info_post (
    id          INT PRIMARY KEY CHECK (id = 1),
    channel_id  BIGINT,
    message_id  BIGINT,
    posted_at   TIMESTAMPTZ
);

-- Single row (id = 1): when the weekly staff support report was last saved (cogs/support_report.py).
CREATE TABLE IF NOT EXISTS support_report_posts (
    id          INT PRIMARY KEY CHECK (id = 1),
    posted_at   TIMESTAMPTZ
);

-- One row per weekly support report (cogs/support_report.py), read by the panel's AI page: data holds the numbers,
-- insights the AI's themes, wiki gaps and notes (NULL when that call failed or had nothing to read).
CREATE TABLE IF NOT EXISTS support_reports (
    id          BIGSERIAL PRIMARY KEY,
    since       TIMESTAMPTZ NOT NULL,
    until       TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    data        JSONB NOT NULL,
    insights    JSONB
);

-- One row per AI diagnosis on a crash-log card, for the per-uploader rolling 24h limit (services/log_ai_quota.py).
-- Rows older than 2 days are deleted by the log_parser cog's hourly sweep.
CREATE TABLE IF NOT EXISTS log_ai_uses (
    user_id     BIGINT NOT NULL,
    used_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_log_ai_uses_user_used_at
    ON log_ai_uses (user_id, used_at);

-- Log corpus (services/log_corpus.py): one row per analyzed log (message + stored file name). The redacted files
-- live in data/log_corpus/ until a .zip download (bundled_at) or 60 days, when the log_parser cog's sweep deletes them.
CREATE TABLE IF NOT EXISTS log_corpus_entries (
    message_id         BIGINT NOT NULL,
    filename           TEXT NOT NULL,
    channel_id         BIGINT NOT NULL,
    guild_id           BIGINT NOT NULL,
    dmz_version        TEXT NOT NULL DEFAULT 'unknown',
    notice_message_id  BIGINT,
    excluded           BOOLEAN NOT NULL DEFAULT false,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    bundled_at         TIMESTAMPTZ,
    PRIMARY KEY (message_id, filename)
);

CREATE INDEX IF NOT EXISTS idx_log_corpus_entries_pending
    ON log_corpus_entries (dmz_version, created_at) WHERE bundled_at IS NULL;

-- One row per DMZ version Bruno was already pinged for; a bundle of that version deletes it.
CREATE TABLE IF NOT EXISTS log_corpus_pings (
    dmz_version  TEXT PRIMARY KEY,
    pinged_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Bulma's answer controls (ui/ai_asks, services/ai_asks): one row per answer card that carries them. Clicks and form
-- opens read the spec from here (they work after a restart); the first answer sets answered_at (WHERE answered_at IS NULL).
CREATE TABLE IF NOT EXISTS ai_asks (
    message_id    BIGINT PRIMARY KEY,
    channel_id    BIGINT NOT NULL,
    requester_id  BIGINT NOT NULL,
    spec          JSONB NOT NULL,
    language      TEXT NOT NULL DEFAULT 'en',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    answered_at   TIMESTAMPTZ
);
-- A steps card's current step (0-based; NULL = 0): Done moves it on (WHERE progress = the clicked step).
ALTER TABLE ai_asks ADD COLUMN IF NOT EXISTS progress INT;

-- Thumbs up/down under Bulma's answers (ui/ai_feedback, services/ai_feedback): one row per answer card with the buttons,
-- saved with helpful NULL; the requester's first click sets it (WHERE helpful IS NULL). The weekly report counts them.
CREATE TABLE IF NOT EXISTS ai_feedback (
    message_id    BIGINT PRIMARY KEY,
    channel_id    BIGINT NOT NULL,
    requester_id  BIGINT NOT NULL,
    response_id   TEXT,
    helpful       BOOLEAN,
    language      TEXT NOT NULL DEFAULT 'en',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ai_feedback_created_at ON ai_feedback (created_at);
-- The weekly "Answers to fix" review of 👎 answers (cogs/support_info.py): the first staff click claims the row
-- (WHERE reviewed_at IS NULL); info_id is the support info written from it (NULL when skipped).
ALTER TABLE ai_feedback ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;
ALTER TABLE ai_feedback ADD COLUMN IF NOT EXISTS reviewed_by BIGINT;
ALTER TABLE ai_feedback ADD COLUMN IF NOT EXISTS info_id BIGINT;

-- Private notes on what each push to the mod repo changed (services/code_notes.py); staff only (/devlog and the
-- staff draft's search_code_notes tool), never posted to GitHub and never copied into knowledge_docs.
CREATE TABLE IF NOT EXISTS code_notes (
    sha          TEXT PRIMARY KEY,
    repo         TEXT NOT NULL,
    branch       TEXT NOT NULL DEFAULT '',
    author_login TEXT,
    author_name  TEXT NOT NULL DEFAULT '',
    committed_at TIMESTAMPTZ,
    message      TEXT NOT NULL DEFAULT '',
    note         TEXT NOT NULL,
    files        JSONB NOT NULL DEFAULT '[]'::jsonb,
    paths        TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    tsv          tsvector GENERATED ALWAYS AS (
        to_tsvector('english', message || ' ' || note || ' ' || author_name || ' ' || coalesce(author_login, '') || ' ' || paths)
        || to_tsvector('simple', message || ' ' || note || ' ' || paths)
    ) STORED
);

CREATE INDEX IF NOT EXISTS idx_code_notes_tsv ON code_notes USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_code_notes_committed_at ON code_notes (committed_at DESC);

-- Ban/timeout appeals from the appeals website (web/routes_appeals.py, cogs/ban_appeals.py). One open appeal per user
-- (outcome NULL); staff Accept/Deny claim the row WHERE outcome IS NULL (first click wins). A staff question waits for
-- the user's reply on the status page; card_* is the staff card in appeals_channel_id.
CREATE TABLE IF NOT EXISTS ban_appeals (
    id                BIGSERIAL PRIMARY KEY,
    user_id           BIGINT NOT NULL,
    user_name         TEXT NOT NULL DEFAULT '',
    kind              TEXT NOT NULL CHECK (kind IN ('ban', 'timeout')),
    ban_reason        TEXT,
    punished_at       TIMESTAMPTZ,
    ends_at           TIMESTAMPTZ,
    answers           JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    outcome           TEXT CHECK (outcome IN ('accepted', 'denied')),
    outcome_by        BIGINT,
    outcome_at        TIMESTAMPTZ,
    staff_note        TEXT,
    question          TEXT,
    question_by       BIGINT,
    question_asked_at TIMESTAMPTZ,
    user_reply        TEXT,
    reply_at          TIMESTAMPTZ,
    card_channel_id   BIGINT,
    card_message_id   BIGINT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_ban_appeals_one_open ON ban_appeals (user_id) WHERE outcome IS NULL;
CREATE INDEX IF NOT EXISTS idx_ban_appeals_user ON ban_appeals (user_id, created_at DESC);

-- Mail to the MAIL_USER mailbox mirrored into mail_channel_id (services/mail_inbox.py, cogs/mail_inbox.py). One row per
-- Message-ID (a sha256 stand-in when the header is missing); a row whose card couldn't be posted is deleted so the next
-- poll retries. An admin's reply claims the row WHERE replied_at IS NULL (first wins) and is released if SMTP fails.
CREATE TABLE IF NOT EXISTS mail_messages (
    id              BIGSERIAL PRIMARY KEY,
    message_id      TEXT NOT NULL UNIQUE,
    from_addr       TEXT NOT NULL,
    from_name       TEXT NOT NULL DEFAULT '',
    subject         TEXT NOT NULL DEFAULT '',
    body            TEXT NOT NULL DEFAULT '',
    attachments     JSONB NOT NULL DEFAULT '[]'::jsonb,
    received_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    card_channel_id BIGINT,
    card_message_id BIGINT,
    replied_by      BIGINT,
    replied_at      TIMESTAMPTZ,
    reply_text      TEXT
);

-- AI usage ledger (services/ai_usage.py): one row per Claude call, priced at list prices when recorded. Rows with
-- backfilled = TRUE were copied once from support_ai_traces (support calls only, approximate).
CREATE TABLE IF NOT EXISTS ai_usage (
    id                 BIGSERIAL PRIMARY KEY,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    feature            TEXT NOT NULL,
    model              TEXT NOT NULL,
    input_tokens       INT NOT NULL DEFAULT 0,
    output_tokens      INT NOT NULL DEFAULT 0,
    cache_read_tokens  INT NOT NULL DEFAULT 0,
    cache_write_tokens INT NOT NULL DEFAULT 0,
    web_searches       INT NOT NULL DEFAULT 0,
    cost_usd           NUMERIC(12,6) NOT NULL DEFAULT 0,
    backfilled         BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_created_at ON ai_usage (created_at);

-- /tag: staff-written canned text answers by category (services/tags.py).
CREATE TABLE IF NOT EXISTS tags (
    category    TEXT NOT NULL,
    name        TEXT NOT NULL,
    body        TEXT NOT NULL,
    updated_by  BIGINT,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (category, name)
);

-- Staff Bulma (services/staff_store.py): Helper+ staff onboard once (profile + consent); /bulma forget deletes every
-- staff_* row of theirs. The vault keeps their messages in Member-visible channels; memory notes are distilled from it.
CREATE TABLE IF NOT EXISTS staff_profiles (
    user_id      BIGINT PRIMARY KEY,
    nickname     TEXT NOT NULL,
    language     TEXT,
    timezone     TEXT NOT NULL DEFAULT 'UTC',
    ticket_info  BOOLEAN NOT NULL DEFAULT FALSE,
    consent_at   TIMESTAMPTZ NOT NULL,
    learned_at   TIMESTAMPTZ,
    distilled_at TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS staff_vault (
    message_id BIGINT PRIMARY KEY,
    user_id    BIGINT NOT NULL,
    guild_id   BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    content    TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    edited_at  TIMESTAMPTZ,
    tsv        tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED
);

CREATE INDEX IF NOT EXISTS idx_staff_vault_tsv ON staff_vault USING GIN (tsv);
CREATE INDEX IF NOT EXISTS idx_staff_vault_user_created ON staff_vault (user_id, created_at DESC);

-- source: 'distill' (rewritten by each distill pass) or 'user' (kept until deleted).
CREATE TABLE IF NOT EXISTS staff_memory (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL,
    note       TEXT NOT NULL,
    source     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_staff_memory_user ON staff_memory (user_id);

CREATE TABLE IF NOT EXISTS staff_reminders (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL,
    text       TEXT NOT NULL,
    due_at     TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_staff_reminders_due ON staff_reminders (due_at) WHERE sent_at IS NULL;

-- Actions Bulma proposed, waiting for the staff member's confirm click. The click claims the row
-- (outcome NULL -> 'running', WHERE outcome IS NULL AND expires_at > now()); a sweep marks the rest 'expired'.
-- outcome: running | done | failed | cancelled | expired. origin: discord | mcp.
CREATE TABLE IF NOT EXISTS staff_actions (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL,
    guild_id   BIGINT NOT NULL,
    action     TEXT NOT NULL,
    args       JSONB NOT NULL,
    summary    TEXT NOT NULL,
    origin     TEXT NOT NULL,
    channel_id BIGINT,
    message_id BIGINT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    outcome    TEXT,
    outcome_at TIMESTAMPTZ,
    result     TEXT
);

CREATE INDEX IF NOT EXISTS idx_staff_actions_pending ON staff_actions (expires_at) WHERE outcome IS NULL;

-- One MCP token per staff member; only its sha256 is stored.
CREATE TABLE IF NOT EXISTS staff_mcp_tokens (
    user_id      BIGINT PRIMARY KEY,
    token_hash   TEXT NOT NULL UNIQUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ
);

-- One row per Staff Bulma request, for the per-user daily cap (staff_ai_daily_requests); old rows are purged on insert.
CREATE TABLE IF NOT EXISTS staff_requests (
    user_id    BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_staff_requests_user ON staff_requests (user_id, created_at DESC);

-- Offline eval set for the support AI (services/eval_cases, scripts/support_eval.py). Grows only from staff-vouched
-- sources: tickets staff marked solved, "Answers to fix" answers, approved support info. expected_docs: NULL = not
-- labelled yet, '{}' = labelled and no knowledge doc covers it (a gap). exclude_docs: docs that would leak the answer
-- (the ticket's own knowledge doc), hidden from search while the case runs.
CREATE TABLE IF NOT EXISTS eval_cases (
    id            SERIAL PRIMARY KEY,
    source        TEXT NOT NULL,
    source_ref    TEXT NOT NULL UNIQUE,
    question      TEXT NOT NULL,
    reference     TEXT NOT NULL,
    language      VARCHAR(5) NOT NULL DEFAULT 'en',
    category      TEXT,
    expected_docs TEXT[],
    exclude_docs  TEXT[] NOT NULL DEFAULT '{}',
    labelled_at   TIMESTAMPTZ,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The daily AI metrics are no longer posted to Discord (the panel's AI page shows them).
DROP TABLE IF EXISTS ai_daily_posts;

-- Single row (id = 1): when staff last reset the daily AI token pools from the panel (services/ai_budget.py).
-- Startup seeding counts ai_usage only from max(00:00 UTC, reset_at), so a restart doesn't undo the reset.
CREATE TABLE IF NOT EXISTS ai_budget_reset (
    id        INT PRIMARY KEY CHECK (id = 1),
    reset_at  TIMESTAMPTZ NOT NULL
);

-- Notion Tracker items mirrored into the staff forum (services/notion_feed, cogs/notion_feed): one forum post per item.
-- status/priority/title are what the post last showed, so a webhook can tell what changed; status 'Deleted' = trashed.
CREATE TABLE IF NOT EXISTS notion_posts (
    page_id     TEXT PRIMARY KEY,
    thread_id   BIGINT NOT NULL,
    status      TEXT,
    priority    TEXT,
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
