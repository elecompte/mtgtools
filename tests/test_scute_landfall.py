"""Scute copies enter fresh without losing existing cohorts or global buffs."""
import os
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask

from tokens import tokens


class ScuteLandfallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"TOKEN_DB": tmp.name + "/tokens.sqlite"})
        env.start()
        self.addCleanup(env.stop)
        app = Flask(__name__, template_folder="../templates")
        app.register_blueprint(tokens)
        self.client = app.test_client()

    def action(self, **data):
        response = self.client.post("/tokens/state", json=data)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def battlefield(self):
        self.action(action="create", types=["scute_swarm"], quantity=2, counters=2)
        self.action(action="next_turn")
        self.action(action="group_action", type="scute_swarm", counters=2,
                    operation="tap", target="ready")
        self.action(action="create", types=["scute_swarm"], quantity=3, counters=1)
        self.action(action="create", types=["insect", "plant"], quantity=2)
        self.action(action="add_buff", types=["scute_swarm"], toughness=1)
        return self.action(action="add_buff", types=["scute_swarm"], ability="haste")

    def test_fresh_copies_preserve_existing_cohorts_and_buffs(self):
        before = self.battlefield()
        after = self.action(action="scute_landfall")
        for group in before["groups"]:
            self.assertIn(group, after["groups"])
        newborn = [g for g in after["groups"]
                   if g["type"] == "scute_swarm" and g["counters"] == 0]
        self.assertEqual(len(newborn), 1)
        self.assertEqual(newborn[0]["quantity"], 5)
        self.assertTrue(newborn[0]["sick"])
        self.assertFalse(newborn[0]["tapped"])
        self.assertEqual(after["buffs"], before["buffs"])
        self.assertEqual(self.client.get("/tokens/state").get_json(), after)
        restored = self.action(action="undo")
        self.assertEqual(restored["groups"], before["groups"])
        self.assertEqual(restored["buffs"], before["buffs"])

    def test_crusade_counters_apply_to_every_creature_including_copies(self):
        before = self.battlefield()
        after = self.action(action="scute_landfall", crusade=True)
        for group in before["groups"]:
            self.assertIn(dict(group, counters=group["counters"] + 5), after["groups"])
        newborn = next(g for g in after["groups"]
                       if g["type"] == "scute_swarm" and g["counters"] == 5)
        self.assertEqual(newborn["quantity"], 5)
        self.assertTrue(newborn["sick"])
        self.assertFalse(newborn["tapped"])
        self.assertEqual(after["buffs"], before["buffs"])

    def test_repeated_landfalls_double_current_server_count(self):
        self.battlefield()
        self.action(action="scute_landfall")
        after = self.action(action="scute_landfall")
        self.assertEqual(sum(g["quantity"] for g in after["groups"]
                             if g["type"] == "scute_swarm"), 20)
        self.assertEqual(sum(g["quantity"] for g in after["groups"]
                             if g["type"] != "scute_swarm"), 4)

    def test_without_scutes_is_a_noop_and_control_is_not_in_overlay(self):
        self.action(action="create", types=["insect"], quantity=2)
        before = self.client.get("/tokens/state").get_json()
        self.assertEqual(self.client.post("/tokens/state", json={
            "action": "scute_landfall", "crusade": True}).status_code, 409)
        self.assertEqual(self.client.get("/tokens/state").get_json(), before)
        self.assertIn('id="scute-landfall"', self.client.get("/tokens").text)
        self.assertNotIn('id="scute-landfall"', self.client.get("/obs/tokens").text)


if __name__ == "__main__":
    unittest.main()
