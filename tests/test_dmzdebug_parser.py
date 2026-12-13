import json
import unittest

from bulmaai.utils.dmzdebug_parser import (
    as_bool,
    as_number,
    detect_format,
    dmz_group,
    looks_like_dmzdebug,
    parse_debug,
    ticks_to_seconds,
)
from bulmaai.utils import dmzdebug_diagnostics as diag


# A representative ALL-scope text dump exercising every block type: NBT leaves,
# nested compounds, lists of compounds, and the hand-written Party/Quests
# sections — with a deliberate client-vs-server party desync.
TEXT_DUMP = """\
##############
## DMZ DEBUG ##
## Goku ##
##############

# Stats:
ENE: 400
PWR: 600
RES: 300
SKP: 200
STR: 500
VIT: 100

# BonusStats:
STR:
  - 0:
    ApplyMultipliers: 1
    Name: zenkai
    Operation: ADDITION
    Value: 50.0

# Resources:
Alignment: -50
CurrentEnergy: 250.0
CurrentPoise: 80.0
CurrentStamina: 120.0
PendingAttributePoints: 3
Release: 100
ReleaseLimit: 100
ZenkaiCount: 2

# Status:
AndroidUpgraded: 1
AuraActive: 1
IsAlive: 0
IsBlocking: 0
IsFused: 1

# Cooldowns:
Drain: 0
SenzuKarin: 200
Zenkai: 40

# Effects:
EffectsList:
  - 0:
    Duration: 200
    Name: poison
    Power: 2.0
  - 1:
    Duration: 100
    Name: regen
    Power: 1.0

# Skills:
SkillsList:
  - 0:
    IsActive: 1
    Level: 3
    MaxLevel: 5
    Name: kaioken
  - 1:
    IsActive: 0
    Level: 1
    MaxLevel: 10
    Name: fly

# Character:
Class: warrior
CurrentForm: ssj2
CurrentFormGroup: ssj
Gender: male
PreviousForm: base
Race: saiyan

# Techniques:
ChargeHolding: 0
ChargingTechniqueId: kamehameha
EquippedSlots:
  Slot0: kamehameha
  Slot1:
  Slot2: galick_gun
SelectedSlot: 0
TechniqueChargePercent: 75.0
TechniqueCharging: 1

# Party:
In party (client view): true
Active party id (client): 11111111-1111-1111-1111-111111111111
Party leader (client): 22222222-2222-2222-2222-222222222222 (Goku)
Party members (client) [2]:
  - 22222222-2222-2222-2222-222222222222 (Goku)
  - 33333333-3333-3333-3333-333333333333 (Vegeta)
Pending invite: none
Server party (PartySavedData): not in a server party
Server PvP enabled: false
Server members [0]:
  (none)

# Quests:
Tracked quest: saiyan_saga:3
Last completed quest: saiyan_saga:2 (status SUCCESS)
Completed [1]:
  - saiyan_saga:2
In progress (accepted) [1]:
  - saiyan_saga:3
Failed [0]:
  (none)

# PlayerQuestData (raw):
difficulty: NORMAL
difficultyChosen: 1
questState:
  quests:
    - 0:
      failureCount: 0
      objectiveRequirements:
        0: 10
        1: 1
      objectives:
        0: 4
        1: 0
      questId: saiyan_saga:3
      rewards:
        0: 0
      status: ACCEPTED
  trackedQuestId: saiyan_saga:3
"""


JSON_DUMP = json.dumps(
    {
        "schemaVersion": 1,
        "generatedAt": "2026-07-06T12:34:56Z",
        "mod": {"version": "2.1.3", "mc": "1.20.1", "forge": "47.x"},
        "server": {"dedicated": True},
        "player": {
            "name": "Steve",
            "uuid": "1e5f-uuid",
            "online": True,
            "dimension": "dragonminez:kaio",
            "pos": [12.0, 64.0, -30.0],
        },
        "derived": {
            "battlePower": 1234567.0,
            "level": 42,
            "maxHealth": 800.0,
            "currentForm": "ssj2",
            "currentFormGroup": "ssj",
        },
        "scope": "ALL",
        "party": {
            "client": {
                "inParty": True,
                "partyId": "p-1",
                "leader": {"uuid": "1e5f-uuid", "name": "Steve", "leader": False},
                "members": [{"uuid": "1e5f-uuid", "name": "Steve", "leader": False}],
            },
            "server": {"inParty": False, "members": []},
            "pendingInvite": {"name": "Alex", "uuid": "a1-uuid", "expired": True},
        },
        "quests": {
            "tracked": "saiyan_saga:3",
            "lastCompleted": {"questId": "saiyan_saga:2", "status": "COMPLETED"},
            "completed": ["saiyan_saga:1", "saiyan_saga:2"],
            "inProgress": ["saiyan_saga:3"],
            "failed": [],
        },
        "sections": {
            "Stats": {"STR": 500, "SKP": 200},
            "Character": {"Race": "saiyan"},
            "PlayerQuestData": {
                "questState": {
                    "trackedQuestId": "saiyan_saga:3",
                    "quests": [
                        {
                            "questId": "saiyan_saga:3",
                            "status": "ACCEPTED",
                            "objectives": {"0": 4, "1": 0},
                            "objectiveRequirements": {"0": 10, "1": 1},
                            "rewards": {"0": False},
                        }
                    ],
                }
            },
        },
    }
)


# A 3.0 `/dmz report all` file (dmzdebug/Goku.json), shaped like the mod's DebugReport.build: Gson pretty-printing,
# flat top-level facts, `derived`, and `groups` holding each data group's codec output. The codecs leave out keys at
# their default (DmzDataGroups javadoc), so groups are sparse; `party_runtime` is Codec.unit and always `{}`. ALL also
# writes other namespaces' groups (`myaddon:mana`), which the card must not render.
REPORT_30 = json.dumps(
    {
        "schemaVersion": 1,
        "mod": "dragonminez",
        "modVersion": "3.0.0-alpha.1",
        "loader": "NEOFORGE",
        "player": "Goku",
        "uuid": "4f3a2b1c-0d9e-4f8a-9b7c-6d5e4f3a2b1c",
        "scope": "all",
        "gameTime": 184230,
        "dimension": "minecraft:overworld",
        "derived": {
            "health": 18.5,
            "maxHealth": 40.0,
            "level": 42,
            "battlePower": 1234567.0,
            "maxEnergy": 1000.0,
            "maxStamina": 500.0,
        },
        "groups": {
            "dragonminez:stats": {"str": 500, "res": 300, "vit": 100, "pwr": 600, "ene": 400, "attribute_points": 12},
            "dragonminez:wallet": {"zeni": 15000},
            "dragonminez:progression": {
                "release_max": 50,
                "alignment": 80,
                "difficulty": "heaven_or_hell",
                "visited_dimensions": ["minecraft:overworld"],
                "death_count": 3,
            },
            "dragonminez:identity": {
                "race": "dragonminez:saiyan",
                "gender": "male",
                "class": "dragonminez:warrior",
                "body_type": 1,
                "colors": {"body": ["#FFD3C9", "#572117"], "hair": "#1A1A1A"},
                "hair_id": 2,
            },
            "dragonminez:forms": {
                "owned": ["dragonminez:saiyan/ssgrades/supersaiyan", "dragonminez:saiyan/ssgrades/supersaiyan_grade_2"],
                "active": "dragonminez:saiyan/ssgrades/supersaiyan",
                "selected": "dragonminez:saiyan/ssgrades/supersaiyan_grade_2",
                "stack_selected": "dragonminez:kaioken/x2",
                "masteries": {"dragonminez:saiyan/ssgrades/supersaiyan": 25.0},
                "used_before": ["dragonminez:saiyan/ssgrades/supersaiyan"],
            },
            "dragonminez:skills": {
                "levels": {"dragonminez:fly": 3, "dragonminez:kicontrol": 5, "dragonminez:jump": 1},
                "xp": {"dragonminez:fly": 1200},
                "active": ["dragonminez:fly"],
            },
            "dragonminez:techniques": {
                "unlocked": {
                    "dragonminez:kamehameha": {"kind": "ki", "name": "Kamehameha", "experience": 40, "cooldown_ticks": 100},
                    "dragonminez:dragon_rush": {"kind": "rush", "name": "Dragon Rush"},
                },
                "slots": ["dragonminez:kamehameha", "", "dragonminez:dragon_rush", "", "", "", "", ""],
            },
            "dragonminez:resources": {"energy": 250.0, "stamina": 120.0, "release": 50, "action_charge": 3},
            "dragonminez:cooldowns": {"map": {"dragonminez:senzu": 200, "dragonminez:zenkai": 40}},
            "dragonminez:effects": {
                "named": [
                    {"id": "dragonminez:poison", "power": 2.0, "duration": 200},
                    {"id": "dragonminez:majin_mark", "duration": -1},
                ],
                "secondary": [{"stat": "str", "factor": 1.5, "duration": 600}],
            },
            "dragonminez:bonuses": {"by_stat": {"str": [{"name": "zenkai", "op": "+", "value": 50.0, "apply_multipliers": True}]}},
            "dragonminez:racial": {},
            "dragonminez:growth": {},
            "dragonminez:fusion": {},
            "dragonminez:progress_ledger": {},
            "dragonminez:session": {"charging_ki": True, "flying": True},
            "dragonminez:afterlife": {},
            "dragonminez:quest_log": {
                "entries": [
                    {"quest": "dragonminez:saiyan_saga/raditz", "status": "completed", "objectives": [1], "required": [1],
                     "claimed": [0], "completions": 1, "accepted_tick": 1200},
                    {"quest": "dragonminez:saiyan_saga/nappa", "status": "active", "objectives": [4, 0], "required": [10, 1],
                     "accepted_tick": 150000},
                    {"quest": "dragonminez:side/lost_cat", "status": "failed", "objectives": [0], "required": [1], "failures": 1},
                ],
                "tracked": "dragonminez:saiyan_saga/nappa",
            },
            "dragonminez:party_runtime": {},
            "myaddon:mana": {"mana": 9001, "secret_note": "addon only"},
        },
    },
    indent=2,
)


# `/dmz report stats Vegeta`: only dragonminez groups of the STATS set, `gravity_state` missing (its module didn't
# register it) and `consumables` written as the error object DebugReport.encode makes when the codec fails.
REPORT_30_STATS = json.dumps(
    {
        "schemaVersion": 1,
        "mod": "dragonminez",
        "modVersion": "3.0.0-alpha.1",
        "loader": "FABRIC",
        "player": "Vegeta",
        "uuid": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
        "scope": "stats",
        "gameTime": 5120,
        "dimension": "dragonminez:kami_lookout",
        "derived": {"health": 20.0, "maxHealth": 20.0, "level": 3, "battlePower": 950.0, "maxEnergy": 120.0, "maxStamina": 80.0},
        "groups": {
            "dragonminez:stats": {"str": 5, "attribute_points": 2},
            "dragonminez:wallet": {},
            "dragonminez:progression": {},
            "dragonminez:resources": {"energy": 120.0},
            "dragonminez:cooldowns": {},
            "dragonminez:effects": {},
            "dragonminez:bonuses": {},
            "dragonminez:growth": {},
            "dragonminez:derived_attributes": {},
            "dragonminez:regeneration": {},
            "dragonminez:consumables": {
                "error": "Unknown registry key in ResourceKey[minecraft:root / minecraft:item]: dragonminez:old_capsule"
            },
            "dragonminez:item_stat_accessories": {},
            "dragonminez:z_soul_state": {},
            "dragonminez:z_soul_capacity": {},
        },
    },
    indent=2,
)


def report_30(**changes) -> str:
    """A minimal 3.0 report (the shape that crashed the 2.x JSON parser: `mod` is a string)."""
    obj = {
        "schemaVersion": 1, "mod": "dragonminez", "modVersion": "3.0.0-alpha.1", "loader": "NEOFORGE",
        "player": "Bob", "uuid": "u-1", "scope": "all", "gameTime": 1, "dimension": "minecraft:overworld",
        "derived": {"health": 20.0, "maxHealth": 20.0}, "groups": {},
    }
    obj.update(changes)
    return json.dumps(obj, indent=2)


class DetectionTests(unittest.TestCase):
    def test_detects_30_report_as_json(self):
        self.assertEqual(detect_format(REPORT_30), "json")
        self.assertTrue(looks_like_dmzdebug(REPORT_30))
        self.assertTrue(looks_like_dmzdebug(REPORT_30_STATS))

    def test_random_json_with_groups_is_still_ignored(self):
        self.assertFalse(looks_like_dmzdebug('{"groups": {}, "mod": "dragonminez"}'))
        self.assertIsNone(detect_format('{"groups": {}, "mod": "dragonminez"}'))

    def test_detects_text_format(self):
        self.assertEqual(detect_format(TEXT_DUMP), "text")
        self.assertTrue(looks_like_dmzdebug(TEXT_DUMP))

    def test_detects_json_format(self):
        self.assertEqual(detect_format(JSON_DUMP), "json")
        self.assertTrue(looks_like_dmzdebug(JSON_DUMP))

    def test_rejects_unrelated_content(self):
        self.assertIsNone(detect_format("just some random log line\nanother"))
        self.assertFalse(looks_like_dmzdebug("just some random log line"))
        self.assertFalse(looks_like_dmzdebug('{"foo": 1}'))


class TextParserTests(unittest.TestCase):
    def setUp(self):
        self.report = parse_debug(TEXT_DUMP)

    def test_header_player_name(self):
        self.assertEqual(self.report.player_name, "Goku")
        self.assertEqual(self.report.fmt, "text")

    def test_flat_stats_leaves(self):
        stats = self.report.sections["Stats"]
        self.assertEqual(stats["STR"], "500")
        self.assertEqual(stats["ENE"], "400")

    def test_status_booleans_are_stringified(self):
        status = self.report.sections["Status"]
        self.assertEqual(status["IsAlive"], "0")
        self.assertIs(as_bool(status["IsAlive"]), False)
        self.assertIs(as_bool(status["AndroidUpgraded"]), True)

    def test_bonusstats_list_of_compounds(self):
        bonus = self.report.sections["BonusStats"]
        self.assertIn("STR", bonus)
        self.assertIsInstance(bonus["STR"], list)
        self.assertEqual(bonus["STR"][0]["Name"], "zenkai")
        self.assertEqual(bonus["STR"][0]["Value"], "50.0")

    def test_effects_nested_list(self):
        effects = self.report.sections["Effects"]["EffectsList"]
        self.assertEqual(len(effects), 2)
        self.assertEqual(effects[0]["Name"], "poison")
        self.assertEqual(effects[1]["Duration"], "100")

    def test_resources_flat(self):
        res = self.report.sections["Resources"]
        self.assertEqual(res["CurrentEnergy"], "250.0")
        self.assertEqual(res["Alignment"], "-50")
        self.assertEqual(res["ZenkaiCount"], "2")

    def test_skills_list(self):
        skills = self.report.sections["Skills"]["SkillsList"]
        self.assertEqual(len(skills), 2)
        self.assertEqual(skills[0]["Name"], "kaioken")
        self.assertEqual(skills[0]["Level"], "3")
        self.assertIs(as_bool(skills[0]["IsActive"]), True)

    def test_techniques_equipped_slots(self):
        tech = self.report.sections["Techniques"]
        self.assertEqual(tech["EquippedSlots"]["Slot0"], "kamehameha")
        self.assertEqual(tech["EquippedSlots"]["Slot2"], "galick_gun")
        self.assertIs(as_bool(tech["TechniqueCharging"]), True)
        self.assertEqual(tech["TechniqueChargePercent"], "75.0")

    def test_character_forms(self):
        char = self.report.sections["Character"]
        self.assertEqual(char["CurrentFormGroup"], "ssj")
        self.assertEqual(char["CurrentForm"], "ssj2")
        self.assertEqual(char["PreviousForm"], "base")
        self.assertEqual(char["Race"], "saiyan")
        self.assertEqual(char["Class"], "warrior")

    def test_party_client_and_server(self):
        party = self.report.party
        self.assertTrue(party["client"]["in_party"])
        self.assertEqual(len(party["client"]["members"]), 2)
        self.assertEqual(party["client"]["members"][1]["name"], "Vegeta")
        self.assertFalse(party["server"]["in_party"])
        self.assertEqual(party["server"]["members"], [])

    def test_quests_handwritten(self):
        q = self.report.quests
        self.assertEqual(q["tracked"], "saiyan_saga:3")
        self.assertEqual(q["last_completed"], {"quest_id": "saiyan_saga:2", "status": "SUCCESS"})
        self.assertEqual(q["completed"], ["saiyan_saga:2"])
        self.assertEqual(q["in_progress"], ["saiyan_saga:3"])
        self.assertEqual(q["failed"], [])

    def test_playerquestdata_raw_nested(self):
        raw = self.report.sections["PlayerQuestData (raw)"]
        self.assertEqual(raw["difficulty"], "NORMAL")
        quest = raw["questState"]["quests"][0]
        self.assertEqual(quest["questId"], "saiyan_saga:3")
        self.assertEqual(quest["objectives"], {"0": "4", "1": "0"})
        self.assertEqual(quest["objectiveRequirements"], {"0": "10", "1": "1"})
        self.assertEqual(quest["rewards"], {"0": "0"})


class JsonParserTests(unittest.TestCase):
    def setUp(self):
        self.report = parse_debug(JSON_DUMP)

    def test_metadata(self):
        self.assertEqual(self.report.fmt, "json")
        self.assertEqual(self.report.schema_version, 1)
        self.assertEqual(self.report.player_name, "Steve")
        self.assertEqual(self.report.player_uuid, "1e5f-uuid")
        self.assertTrue(self.report.online)
        self.assertEqual(self.report.mod_version, "2.1.3")
        self.assertTrue(self.report.dedicated)

    def test_derived_and_sections(self):
        self.assertEqual(self.report.derived["battlePower"], 1234567.0)
        self.assertEqual(self.report.sections["Stats"]["STR"], 500)

    def test_party_and_quests_map_to_text_shapes(self):
        party = self.report.party
        self.assertTrue(party["client"]["in_party"])
        self.assertEqual(party["client"]["members"][0]["name"], "Steve")
        self.assertFalse(party["server"]["in_party"])
        self.assertTrue(party["pending_invite"]["expired"])
        quests = self.report.quests
        self.assertEqual(quests["tracked"], "saiyan_saga:3")
        self.assertEqual(quests["last_completed"], {"quest_id": "saiyan_saga:2", "status": "COMPLETED"})
        self.assertEqual(quests["in_progress"], ["saiyan_saga:3"])
        self.assertEqual(len(quests["completed"]), 2)

    def test_malformed_party_and_quests_are_harmless(self):
        report = parse_debug(json.dumps({"schemaVersion": 1, "party": {"client": "x", "server": None}, "quests": {"completed": "x"}}))
        self.assertEqual(report.party["client"]["members"], [])
        self.assertEqual(report.quests["completed"], [])

    def test_newer_schema_warns(self):
        newer = JSON_DUMP.replace('"schemaVersion": 1', '"schemaVersion": 2')
        report = parse_debug(newer)
        self.assertTrue(any("newer than supported" in w for w in report.warnings))


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.text = parse_debug(TEXT_DUMP)
        self.json = parse_debug(JSON_DUMP)

    def test_party_desync_flagged(self):
        flags = diag.detect_party_desync(self.text)
        self.assertTrue(any("no server party" in f for f in flags))

    def test_warnings_dead_and_android(self):
        warnings = diag.collect_warnings(self.text)
        self.assertTrue(any("dead" in w for w in warnings))
        self.assertTrue(any("Battle Power to max" in w for w in warnings))

    def test_active_cooldowns_converted_to_seconds(self):
        cds = dict(diag.summarize_cooldowns(self.text))
        self.assertNotIn("Drain", cds)  # value 0 dropped
        self.assertEqual(cds["SenzuKarin"], 10.0)  # 200 ticks / 20
        self.assertEqual(cds["Zenkai"], 2.0)

    def test_tracked_quest_objectives_text(self):
        obj = diag.tracked_quest_objectives(self.text)
        self.assertEqual(obj["quest_id"], "saiyan_saga:3")
        self.assertEqual(obj["status"], "ACCEPTED")
        self.assertEqual(obj["objectives"], [("0", "4", "10"), ("1", "0", "1")])
        self.assertEqual(obj["unclaimed"], ["0"])

    def test_tracked_quest_objectives_json(self):
        obj = diag.tracked_quest_objectives(self.json)
        self.assertEqual(obj["quest_id"], "saiyan_saga:3")
        self.assertEqual(obj["objectives"], [("0", 4, 10), ("1", 0, 1)])
        self.assertEqual(obj["unclaimed"], ["0"])


class Report30ParserTests(unittest.TestCase):
    def setUp(self):
        self.report = parse_debug(REPORT_30)

    def test_minimal_30_report_parses_instead_of_crashing(self):
        report = parse_debug(report_30())
        self.assertEqual((report.fmt, report.generation), ("json", 3))
        self.assertEqual(report.player_name, "Bob")
        self.assertEqual(report.groups, {})

    def test_metadata(self):
        r = self.report
        self.assertEqual((r.fmt, r.generation, r.schema_version), ("json", 3, 1))
        self.assertEqual((r.mod_version, r.loader), ("3.0.0-alpha.1", "NEOFORGE"))
        self.assertIsNone(r.mc_version)
        self.assertIsNone(r.forge_version)
        self.assertEqual((r.player_name, r.player_uuid), ("Goku", "4f3a2b1c-0d9e-4f8a-9b7c-6d5e4f3a2b1c"))
        self.assertEqual((r.scope, r.game_time, r.dimension), ("all", 184230, "minecraft:overworld"))
        self.assertEqual(r.derived["battlePower"], 1234567.0)
        self.assertEqual(r.sections, {})
        self.assertIsNone(r.party)
        self.assertEqual(r.warnings, [])

    def test_groups_by_id(self):
        self.assertEqual(dmz_group(self.report, "stats")["attribute_points"], 12)
        self.assertEqual(dmz_group(self.report, "party_runtime"), {})
        self.assertIsNone(dmz_group(self.report, "gravity_state"))
        self.assertIn("myaddon:mana", self.report.groups)

    def test_error_group_is_not_read_as_data(self):
        report = parse_debug(REPORT_30_STATS)
        self.assertIn("error", report.groups["dragonminez:consumables"])
        self.assertIsNone(dmz_group(report, "consumables"))

    def test_quest_log_maps_to_the_quests_summary(self):
        quests = self.report.quests
        self.assertEqual(quests["tracked"], "dragonminez:saiyan_saga/nappa")
        self.assertEqual(quests["completed"], ["dragonminez:saiyan_saga/raditz"])
        self.assertEqual(quests["in_progress"], ["dragonminez:saiyan_saga/nappa"])
        self.assertEqual(quests["failed"], ["dragonminez:side/lost_cat"])

    def test_no_quest_log_leaves_quests_empty(self):
        self.assertIsNone(parse_debug(REPORT_30_STATS).quests)

    def test_newer_schema_warns(self):
        report = parse_debug(report_30(schemaVersion=2))
        self.assertTrue(any("newer than supported" in w for w in report.warnings))

    def test_odd_types_are_harmless(self):
        report = parse_debug(report_30(player=7, derived="x", groups={"dragonminez:quest_log": {"entries": "x"}}))
        self.assertIsNone(report.player_name)
        self.assertIsNone(report.derived)
        self.assertEqual(report.quests["completed"], [])

    def test_2x_shapes_stay_generation_2(self):
        self.assertEqual(parse_debug(JSON_DUMP).generation, 2)
        self.assertEqual(parse_debug(TEXT_DUMP).generation, 2)
        self.assertEqual(parse_debug(JSON_DUMP).mc_version, "1.20.1")


class Diagnostics30Tests(unittest.TestCase):
    def test_full_report_has_no_warnings(self):
        report = parse_debug(REPORT_30)
        self.assertEqual(diag.collect_warnings(report), [])
        self.assertEqual(diag.detect_party_desync(report), [])

    def test_scope_missing_group_and_error_group(self):
        warnings = diag.collect_warnings(parse_debug(REPORT_30_STATS))
        self.assertEqual(len(warnings), 2)
        self.assertIn("`dragonminez:consumables` could not be encoded", warnings[0])
        self.assertIn("dragonminez:old_capsule", warnings[0])
        self.assertEqual(warnings[1], "Scope `stats` should include but is missing: `dragonminez:gravity_state`")

    def test_scope_lists_match_the_mod(self):
        self.assertNotIn("all", diag.REPORT_SCOPE_GROUPS)
        self.assertEqual(len(diag.REPORT_SCOPE_GROUPS["stats"]), 15)
        self.assertEqual(len(diag.REPORT_SCOPE_GROUPS["character"]), 13)
        self.assertEqual(len(diag.REPORT_SCOPE_GROUPS["techniques"]), 5)
        self.assertEqual(len(diag.REPORT_SCOPE_GROUPS["quests"]), 12)

    def test_character_scope_report_without_its_groups(self):
        warnings = diag.collect_warnings(parse_debug(report_30(scope="character")))
        self.assertEqual(len(warnings), 1)
        self.assertIn("`dragonminez:identity`", warnings[0])
        self.assertIn("`dragonminez:fusion_state`", warnings[0])

    def test_dead_spirit_and_no_character(self):
        report = parse_debug(report_30(
            derived={"health": 0.0, "maxHealth": 20.0},
            groups={"dragonminez:identity": {"gender": "male"}, "dragonminez:afterlife": {"alive": False}},
        ))
        warnings = diag.collect_warnings(report)
        self.assertIn("Player is dead (health 0).", warnings)
        self.assertIn("Player is dead (`afterlife` alive: false), a spirit.", warnings)
        self.assertTrue(any("No character yet" in w for w in warnings))

    def test_error_text_cannot_break_out_of_its_code_span(self):
        report = parse_debug(report_30(groups={"x:y": {"error": "bad `value` " + "z" * 300}}))
        warning = diag.collect_warnings(report)[0]
        self.assertEqual(warning.count("`"), 4)
        self.assertLess(len(warning), 260)

    def test_cooldowns_from_the_cooldowns_group(self):
        cds = dict(diag.summarize_cooldowns(parse_debug(REPORT_30)))
        self.assertEqual(cds, {"dragonminez:senzu": 10.0, "dragonminez:zenkai": 2.0})

    def test_tracked_quest_objectives_from_quest_log(self):
        obj = diag.tracked_quest_objectives(parse_debug(REPORT_30))
        self.assertEqual(obj["quest_id"], "dragonminez:saiyan_saga/nappa")
        self.assertEqual(obj["status"], "active")
        self.assertEqual(obj["objectives"], [("0", 4, 10), ("1", 0, 1)])
        self.assertEqual(obj["unclaimed"], [])

    def test_untracked_falls_back_to_the_first_active_quest(self):
        report = parse_debug(report_30(groups={"dragonminez:quest_log": {"entries": [
            {"quest": "a", "status": "completed", "objectives": [1], "required": [1]},
            {"quest": "b", "status": "active", "objectives": [2], "required": [5]},
        ]}}))
        self.assertEqual(diag.tracked_quest_objectives(report)["objectives"], [("0", 2, 5)])


class ValueHelperTests(unittest.TestCase):
    def test_as_bool(self):
        self.assertIs(as_bool("1"), True)
        self.assertIs(as_bool("0"), False)
        self.assertIs(as_bool(True), True)
        self.assertIsNone(as_bool("saiyan"))

    def test_as_number(self):
        self.assertEqual(as_number("250.0"), 250.0)
        self.assertEqual(as_number(42), 42.0)
        self.assertIsNone(as_number("abc"))
        self.assertIsNone(as_number(True))

    def test_ticks_to_seconds(self):
        self.assertEqual(ticks_to_seconds("40"), 2.0)
        self.assertEqual(ticks_to_seconds(10), 0.5)
        self.assertIsNone(ticks_to_seconds("x"))


class RobustnessTests(unittest.TestCase):
    def test_empty_section_is_harmless(self):
        dump = (
            "##############\n## DMZ DEBUG ##\n## Bob ##\n##############\n\n"
            "# BonusStats:\n(empty)\n\n"
            "# Stats:\nSTR: 1\n"
        )
        report = parse_debug(dump)
        self.assertEqual(report.sections["BonusStats"], {})
        self.assertEqual(report.sections["Stats"]["STR"], "1")

    def test_missing_sections_do_not_crash(self):
        dump = "##############\n## DMZ DEBUG ##\n## Bob ##\n##############\n\n# Character:\nRace: namekian\n"
        report = parse_debug(dump)
        self.assertEqual(report.sections["Character"]["Race"], "namekian")
        self.assertIsNone(report.party)
        self.assertEqual(diag.detect_party_desync(report), [])

    def test_empty_string_leaf_is_not_a_container(self):
        dump = (
            "##############\n## DMZ DEBUG ##\n## Bob ##\n##############\n\n"
            "# Techniques:\nChargingTechniqueId: \nSelectedSlot: 3\n"
        )
        report = parse_debug(dump)
        tech = report.sections["Techniques"]
        self.assertEqual(tech["ChargingTechniqueId"], "")
        self.assertEqual(tech["SelectedSlot"], "3")


if __name__ == "__main__":
    unittest.main()
