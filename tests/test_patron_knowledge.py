import os
import types
import unittest

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from bulmaai.utils.permissions import can_read_patron_knowledge, is_patron_audience

SETTINGS = types.SimpleNamespace(
    discord_staff_role_ids=(500,), patreon_access_role_ids=(600,), dev_jar_tester_role_ids=(700,)
)


def member(*role_ids):
    return types.SimpleNamespace(roles=[types.SimpleNamespace(id=role_id) for role_id in role_ids])


MEMBERS = {
    "patron": member(1, 600),
    "tester": member(700),
    "staff": member(500),
    "plain": member(1, 2),
    "unknown": None,
}


class PatronKnowledgeAudienceTests(unittest.TestCase):
    def test_only_patrons_testers_and_staff_in_a_ticket_or_dm_may_read_patron_docs(self) -> None:
        for who, target in MEMBERS.items():
            for kind in ("ticket", "dm", "public", None):
                with self.subTest(who=who, kind=kind):
                    expected = who in {"patron", "tester", "staff"} and kind in {"ticket", "dm"}
                    self.assertIs(can_read_patron_knowledge(target, kind, SETTINGS), expected)

    def test_patron_audience_is_the_role_check_alone(self) -> None:
        self.assertEqual(
            {who: is_patron_audience(target, SETTINGS) for who, target in MEMBERS.items()},
            {"patron": True, "tester": True, "staff": True, "plain": False, "unknown": False},
        )


if __name__ == "__main__":
    unittest.main()
