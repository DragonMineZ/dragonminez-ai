import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bulmaai.cogs.dmzdebug import DmzDebugCog, build_card, summary_for_ai
from bulmaai.services import log_pages
from bulmaai.utils.dmzdebug_parser import parse_debug

from test_dmzdebug_parser import JSON_DUMP, REPORT_30, REPORT_30_STATS, TEXT_DUMP, report_30
from v2_helpers import buttons, section, text, texts


def _field(view, name_fragment):
    if name_fragment == "Player":  # identity sits under the title
        return texts(view)[0]
    return section(view, name_fragment)


class BuildCardTextTests(unittest.IsolatedAsyncioTestCase):  # py-cord views need a running loop
    async def asyncSetUp(self):
        self.card = build_card(parse_debug(TEXT_DUMP), "Goku.log", file_size=1024)

    def test_title_has_player(self):
        self.assertIn("## 🐉 Goku", texts(self.card)[0])

    def test_core_stats_rendered(self):
        stats = _field(self.card, "Stats")
        self.assertIn("Strength", stats)
        self.assertIn("500", stats)
        self.assertNotIn("JSON", stats)

    def test_identity_shows_race_and_class(self):
        player = _field(self.card, "Player")
        self.assertIn("saiyan", player)
        self.assertIn("warrior", player)

    def test_resources_rendered(self):
        res = _field(self.card, "Resources")
        self.assertIsNotNone(res)
        self.assertIn("Energy", res)
        self.assertIn("Zenkai", res)

    def test_state_shows_dead_and_active_flags(self):
        state = _field(self.card, "State")
        self.assertIn("Dead", state)
        self.assertIn("Fused", state)
        self.assertIn("Aura on", state)

    def test_skills_rendered(self):
        skills = _field(self.card, "Skills")
        self.assertIn("kaioken", skills)
        self.assertIn("3/5", skills)

    def test_techniques_rendered(self):
        tech = _field(self.card, "Techniques")
        self.assertIn("kamehameha", tech)
        self.assertIn("Charging", tech)

    def test_party_desync_surfaced(self):
        party = _field(self.card, "Party")
        self.assertIn("Desync detected", party)

    def test_warnings_panel(self):
        warnings = _field(self.card, "Warnings")
        self.assertIsNotNone(warnings)
        self.assertIn("dead", warnings)

    def test_quest_objectives_shown(self):
        quests = _field(self.card, "Quests")
        self.assertIn("saiyan_saga:3", quests)
        self.assertIn("4/10", quests)

    def test_card_fits_the_v2_text_limit(self):
        self.assertLessEqual(sum(map(len, texts(self.card))), 4000)
        self.assertTrue(texts(self.card)[-1].startswith("-# 📄 Goku.log"))


# The v2.2 dump prints SNBT values: 1b booleans, 0.0f/5.0d numbers.
NBT_DUMP = """##############
## DMZ DEBUG ##
## Vegeta ##
##############

# Resources:
CurrentEnergy: 44020.0f
TrainingPointsD: 5291005.0d

# Status:
IsAlive: 1b
TailVisible: 1b
IsStunned: 0b

# Character:
CurrentForm: supersaiyan4
CurrentFormGroup: supersaiyan
SelectedStackForm: x2
SelectedStackFormGroup: kaioken
FormMasteries:
  supersaiyan:supersaiyan2: 100.0d
  godritual:supersaiyangodritual: 0.0d
"""


class BuildCardNbtTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.report = parse_debug(NBT_DUMP)
        self.card = build_card(self.report, "Vegeta.log", page_url="https://logs.example/l/" + "a" * 32)

    def test_snbt_values_read_as_numbers_and_flags(self):
        self.assertIn("**Energy** 44,020", _field(self.card, "Resources"))
        self.assertIn("**TP** 5,291,005", _field(self.card, "Resources"))
        state = _field(self.card, "State")
        self.assertIn("Alive", state)
        self.assertIn("Tail visible", state)
        self.assertNotIn("Stunned", state)

    def test_forms_show_stack_and_masteries_below_100(self):
        forms = _field(self.card, "Forms")
        self.assertIn("`kaioken` / `x2` (selected)", forms)
        self.assertIn("1/2 at 100", forms)
        self.assertIn("godritual:supersaiyangodritual", forms)

    def test_full_dump_button_links_the_page(self):
        self.assertEqual([b.url for b in buttons(self.card)], ["https://logs.example/l/" + "a" * 32])

    def test_ai_summary_is_plain_text_of_the_sections(self):
        summary = summary_for_ai(self.report)
        self.assertIn("Vegeta", summary)
        self.assertIn("supersaiyan4", summary)
        self.assertLessEqual(len(summary), 2000)


class BuildCardJsonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.card = build_card(parse_debug(JSON_DUMP), "Steve.json", file_size=2048)

    def test_title_has_player(self):
        self.assertIn("## 🐉 Steve", texts(self.card)[0])

    def test_identity_has_versions(self):
        player = _field(self.card, "Player")
        self.assertIn("2.1.3", player)
        self.assertIn("dragonminez:kaio", player)

    def test_derived_battlepower(self):
        stats = _field(self.card, "Stats")
        self.assertIn("BP", stats)
        self.assertIn("1,234,567", stats)

    def test_quest_objectives_from_json(self):
        quests = _field(self.card, "Quests")
        self.assertIn("4/10", quests)

    def test_party_desync_from_json(self):
        party = _field(self.card, "Party")
        self.assertIn("Desync detected", party)
        self.assertIn("EXPIRED", party)

    def test_quest_counts_from_json(self):
        quests = _field(self.card, "Quests")
        self.assertIn("Tracked: `saiyan_saga:3`", quests)
        self.assertIn("2 completed", quests)

    async def test_no_crash_without_party(self):
        dump = json.loads(JSON_DUMP)
        del dump["party"]
        card = build_card(parse_debug(json.dumps(dump)), "Steve.json")
        self.assertIsNone(_field(card, "Party"))


class BuildCard30Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.report = parse_debug(REPORT_30)
        self.card = build_card(self.report, "Goku.json", file_size=4096, page_url="https://logs.example/l/" + "b" * 32)

    def test_title_and_identity(self):
        player = _field(self.card, "Player")
        self.assertIn("## 🐉 Goku", player)
        self.assertIn("🧬 `saiyan` · `warrior` · `male`", player)
        self.assertIn("🆔 `4f3a2b1c-0d9e-4f8a-9b7c-6d5e4f3a2b1c`", player)
        self.assertIn("⚙️ mod `3.0.0-alpha.1` · loader `NEOFORGE`", player)
        self.assertNotIn("MC", player)
        self.assertNotIn("Forge", player)
        self.assertIn("🌍 minecraft:overworld", player)
        self.assertIn("🔎 Scope: `all`", player)

    def test_stats_with_ap_and_derived(self):
        stats = _field(self.card, "Stats")
        self.assertIn("Ki Power", stats)
        self.assertIn("600", stats)
        self.assertIn("🎯 **AP** 12 unspent", stats)
        self.assertIn("⚡ **BP** 1,234,567", stats)
        self.assertIn("📈 **Lvl** 42", stats)
        self.assertIn("HP 18.5/40 / EN 1,000 / ST 500", stats)

    def test_resources_wallet_and_progression(self):
        res = _field(self.card, "Resources")
        self.assertIn("**Energy** 250/1,000", res)
        self.assertIn("**Stamina** 120/500", res)
        self.assertIn("**Zeni** 15,000", res)
        self.assertIn("**Alignment** 80", res)
        self.assertIn("**Difficulty** `heaven_or_hell`", res)
        self.assertIn("**Deaths** 3", res)

    def test_state(self):
        state = _field(self.card, "State")
        self.assertIn("Alive", state)
        self.assertIn("Charging Ki", state)
        self.assertIn("Flying", state)
        self.assertNotIn("Android", state)

    def test_forms(self):
        forms = _field(self.card, "Forms")
        self.assertIn("Current: `saiyan/ssgrades/supersaiyan`", forms)
        self.assertIn("Selected: `saiyan/ssgrades/supersaiyan_grade_2`", forms)
        self.assertIn("Stack: `kaioken/x2` (selected)", forms)
        self.assertIn("2 owned", forms)
        self.assertIn("`saiyan/ssgrades/supersaiyan` 25", forms)

    def test_skills_and_techniques(self):
        skills = _field(self.card, "Skills")
        self.assertIn("⭐`fly` 3", skills)
        self.assertIn("`kicontrol` 5", skills)
        tech = _field(self.card, "Techniques")
        self.assertIn("0:`kamehameha` · 2:`dragon_rush`", tech)
        self.assertIn("2 unlocked (1 ki · 1 rush)", tech)

    def test_modifiers(self):
        mods = _field(self.card, "Active Modifiers")
        self.assertIn("poison (200t)", mods)
        self.assertIn("majin_mark (permanent)", mods)
        self.assertIn("str ×1.5 (600t)", mods)
        self.assertIn("senzu 10.0s", mods)
        self.assertIn("**Bonuses on:** str", mods)

    def test_quests(self):
        quests = _field(self.card, "Quests")
        self.assertIn("Tracked: `dragonminez:saiyan_saga/nappa`", quests)
        self.assertIn("1 completed", quests)
        self.assertIn("1 failed", quests)
        self.assertIn("4/10", quests)

    def test_no_party_warnings_or_unknown_groups(self):
        self.assertIsNone(_field(self.card, "Party"))
        self.assertIsNone(_field(self.card, "Warnings"))
        self.assertNotIn("mana", text(self.card))
        self.assertNotIn("addon only", text(self.card))

    def test_fits_and_links_the_page(self):
        self.assertLessEqual(sum(map(len, texts(self.card))), 4000)
        self.assertTrue(texts(self.card)[-1].startswith("-# 📄 Goku.json"))
        self.assertEqual([b.url for b in buttons(self.card)], ["https://logs.example/l/" + "b" * 32])

    def test_ai_summary(self):
        summary = summary_for_ai(self.report)
        self.assertTrue(summary.startswith("DragonMineZ 3.0 /dmz report of player Goku"))
        self.assertIn("saiyan", summary)
        self.assertIn("BP", summary)
        self.assertIn("dragonminez:saiyan_saga/nappa", summary)
        self.assertNotIn("/dmzdebug", summary)
        self.assertLessEqual(len(summary), 2000)

    def test_2x_summary_still_names_dmzdebug(self):
        self.assertTrue(summary_for_ai(parse_debug(JSON_DUMP)).startswith("/dmzdebug dump of player Steve"))


class BuildCard30ScopeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.report = parse_debug(REPORT_30_STATS)
        self.card = build_card(self.report, "Vegeta.json")

    def test_warnings_name_the_error_and_missing_groups(self):
        warnings = _field(self.card, "Warnings")
        self.assertIn("`dragonminez:consumables` could not be encoded", warnings)
        self.assertIn("missing: `dragonminez:gravity_state`", warnings)
        self.assertIn("could not be encoded", summary_for_ai(self.report))

    def test_only_the_scope_blocks_render(self):
        self.assertIn("Strength", _field(self.card, "Stats"))
        self.assertIn("**Energy** 120/120", _field(self.card, "Resources"))
        self.assertIn("**Zeni** 0", _field(self.card, "Resources"))
        for absent in ("Forms", "Skills", "Techniques", "Quests", "Party"):
            self.assertIsNone(_field(self.card, absent), absent)
        self.assertNotIn("🧬", _field(self.card, "Player"))

    async def test_dead_player_card(self):
        card = build_card(parse_debug(report_30(derived={"health": 0.0}, groups={"dragonminez:identity": {}})), "Bob.json")
        self.assertIn("Dead", _field(card, "State"))
        warnings = _field(card, "Warnings")
        self.assertIn("Player is dead (health 0).", warnings)
        self.assertIn("No character yet", warnings)


class PublishPage30Tests(unittest.IsolatedAsyncioTestCase):
    async def test_page_uses_the_same_redaction_and_3_0_facts(self):
        cog = DmzDebugCog(SimpleNamespace(settings=SimpleNamespace()))
        save = AsyncMock(return_value="https://logs.example/l/" + "c" * 32)
        with patch.object(log_pages, "redact", wraps=log_pages.redact) as redact, \
                patch.object(log_pages, "render", wraps=log_pages.render) as render, \
                patch.object(log_pages, "save", save):
            url = await cog._publish_page(REPORT_30, "Goku.json", parse_debug(REPORT_30))
        self.assertEqual(url, "https://logs.example/l/" + "c" * 32)
        redact.assert_called_once_with(REPORT_30)
        self.assertEqual(dict(render.call_args.kwargs["facts"]), {
            "Player": "Goku", "Race": "dragonminez:saiyan", "Class": "dragonminez:warrior",
            "Form": "dragonminez:saiyan/ssgrades/supersaiyan",
        })


if __name__ == "__main__":
    unittest.main()
