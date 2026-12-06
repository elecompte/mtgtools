"""Historical identities must map to self without weakening import checks."""
import copy
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from flask import Flask

import game_sync as sync


class HistoricalAccountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        connect = sqlite3.connect
        with patch.object(sync.sqlite3, "connect", side_effect=lambda *a, **kw:
                          connect(self.tmp.name + "/sync.sqlite", isolation_level=None)):
            self.db = sync.db_open()
        self.addCleanup(self.db.close)
        for replacement in (
            patch.dict(os.environ, {"CONVOKE_USER_ID": "100", "GAME_SYNC_ACCESS_KEY": "test-key",
                                    "MYTHIC_USERNAME": "test", "MYTHIC_PASSWORD": "test"}),
            patch.object(sync, "db_open", return_value=self.db),
            patch.object(sync, "auth_status", return_value={"mode": "Session saved"}),
            patch.object(sync, "otp_pending", return_value={"ready": False}),
            patch.object(sync.requests, "Session", side_effect=AssertionError("No live API calls")),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.app = Flask(__name__, template_folder="../templates")
        self.app.register_blueprint(sync.game_sync)
        self.client = self.app.test_client()
        self.match = {
            "matchId": "00000000-0000-4000-8000-000000000001", "roomName": "Old game",
            "status": "completed", "format": "commander", "winnerIds": [200],
            "startedAt": "2026-01-01T12:00:00Z", "endedAt": "2026-01-01T13:00:00Z",
            "durationMinutes": 60, "endedOnTurn": 8,
            "players": [{"id": i, "name": "Player " + str(i), "commanderName": "Card " + str(i)}
                        for i in [200, 300, 400, 500]],
        }

    def save(self, aliases):
        return self.client.post("/game-sync/settings", data={
            "grace_hours": "24", "historical_account_ids": aliases},
            auth=("sync", "test-key"), headers={"Origin": "http://localhost"})

    def test_historical_and_current_accounts_qualify(self):
        self.assertEqual(sync.classification(self.match, [], self.db)[0], "Review data")
        self.assertEqual(self.save("200, 200\n100").status_code, 200)
        self.assertEqual(sync.historical_account_ids(self.db), {"200"})
        self.assertEqual(sync.classification(self.match, [], self.db)[0], "Ready for review")
        current = copy.deepcopy(self.match)
        current["players"][0]["id"] = 100
        current["winnerIds"] = [100]
        self.assertEqual(sync.classification(current, [], self.db)[0], "Ready for review")
        with sqlite3.connect(self.tmp.name + "/sync.sqlite") as second:
            self.assertEqual(sync.historical_account_ids(second), {"200"})
        self.save("")
        self.assertEqual(sync.classification(self.match, [], self.db)[0], "Review data")
        self.assertEqual(sync.own_account_ids(self.db), {"100"})

    def test_mapping_uses_existing_self_not_old_username(self):
        self.save("200")
        api = Mock()
        api.call.return_value = [{"id": "self", "isYou": True, "name": "Current name"}]
        with patch.object(sync, "commander", side_effect=lambda api, p: {"name": p["commanderName"]}):
            plan = sync.mapping_plan(api, self.match, self.db)
        self.assertEqual(plan[0]["id"], "self")
        self.assertEqual(plan[0]["target"], "Current name")
        self.assertTrue(all(p["id"] is None for p in plan[1:]))
        api.call.assert_called_once_with("/api/players/get")

    def test_two_self_accounts_and_unknown_accounts_stay_blocked(self):
        self.save("200,300")
        self.assertEqual(sync.classification(self.match, [], self.db)[0], "Review data")
        with self.assertRaisesRegex(ValueError, "Exactly one"):
            sync.mapping_plan(Mock(), self.match, self.db)
        self.save("999")
        self.assertEqual(sync.classification(self.match, [], self.db)[0], "Review data")

    def test_duplicates_and_other_validation_still_apply(self):
        self.save("200")
        duplicate = {"id": "existing", "gameStatus": 3, "notes": "Convoke match " + self.match["matchId"]}
        self.assertEqual(sync.classification(self.match, [duplicate], self.db)[0], "Existing import")
        invalid = copy.deepcopy(self.match)
        invalid["players"][1]["commanderName"] = None
        self.assertEqual(sync.classification(invalid, [], self.db)[0], "Review data")

    def test_invalid_settings_do_not_replace_saved_ids(self):
        self.save("200")
        for invalid in ["The_Count", "0", "-200", "200<script>", "200 " + "9" * 21]:
            self.assertEqual(self.save(invalid).status_code, 400)
            self.assertEqual(sync.historical_account_ids(self.db), {"200"})
        self.assertEqual(self.client.post("/game-sync/settings", data={
            "grace_hours": "24", "historical_account_ids": "300"}).status_code, 401)
        self.assertEqual(sync.historical_account_ids(self.db), {"200"})

    def test_page_explains_account_ids_without_importing(self):
        self.save("200")
        response = self.client.get("/game-sync", auth=("sync", "test-key"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Historical Convoke account IDs", response.data)
        self.assertIn(b">200</textarea>", response.data)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 0)

    def test_game_list_labels_historical_identity_and_offers_review(self):
        self.save("200")
        with patch.object(sync, "source", return_value=[self.match]), patch.object(sync, "Mythic") as api:
            api.return_value.history.return_value = []
            response = self.client.post("/game-sync/check", auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("You · historical account".encode(), response.data)
        self.assertIn(b"Review &amp; Import", response.data)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 0)

    def test_json_review_is_read_only_and_rechecks_eligibility(self):
        self.save("200")
        api = Mock()
        api.history.return_value = []
        api.call.return_value = [{"id": "self", "isYou": True, "name": "Current name"}]
        with patch.object(sync, "source", return_value=[self.match]), patch.object(sync, "Mythic", return_value=api), patch.object(sync, "commander", side_effect=lambda api, p: {"name": p["commanderName"]}):
            response = self.client.post("/game-sync/review", data={"match_id": self.match["matchId"]},
                                        auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost", "Accept": "application/json"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["plan"][0]["id"], "self")
        self.assertEqual(response.json["match"]["matchId"], self.match["matchId"])
        api.call.assert_called_once_with("/api/players/get")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 0)
        self.save("")
        with patch.object(sync, "source", return_value=[self.match]), patch.object(sync, "Mythic", return_value=api):
            response = self.client.post("/game-sync/review", data={"match_id": self.match["matchId"]},
                                        auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost", "Accept": "application/json"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("eligible", response.json["error"])

    def test_batch_count_excludes_missing_data_and_requires_confirmation(self):
        self.save("200")
        missing = copy.deepcopy(self.match)
        missing["matchId"] = "00000000-0000-4000-8000-000000000002"
        missing["players"][1]["commanderName"] = None
        with patch.object(sync, "source", return_value=[self.match, missing]), patch.object(sync, "Mythic") as api:
            api.return_value.history.return_value = []
            response = self.client.post("/game-sync/check", auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost"})
        self.assertIn(b"Import all eligible (1)", response.data)
        with patch.object(sync, "Mythic") as api:
            response = self.client.post("/game-sync/import", data={"match_id": self.match["matchId"]},
                                        auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost", "Accept": "application/json"})
            api.assert_not_called()
        self.assertEqual(response.status_code, 400)
        self.assertIn("Confirm", response.json["error"])

    def test_json_import_verifies_and_returns_reusable_player_mappings(self):
        self.save("200")
        api = Mock()
        api.history.return_value = []
        gid = "00000000-0000-4000-8000-000000000099"
        players = [{"id": "self", "isYou": True, "name": "You"}] + [
            {"id": "opponent-" + str(cid), "convokeUserId": str(cid)} for cid in [300, 400, 500]]
        saved = {}

        def call(path, body=None, **kwargs):
            if path == "/api/players/get":
                return players
            if path == "/api/games/create":
                saved.update(copy.deepcopy(body))
                return gid
            if path in ("/api/games/saveGameTime", "/api/games/savePostGame"):
                saved.update(copy.deepcopy(body))
                return None
            if path == "/api/games/get/" + gid:
                return dict(gameStatus=3, platform=8, gameType=1, gameTimeInMinutes=60,
                            totalTurns=8, isPublic=False, createdOn=self.match["endedAt"],
                            players=[dict(player={"id": p["playerId"]}, turnOrder=p["turnOrder"],
                                          commander=p["commander"], isWinner=p["playerId"] == saved["winner"])
                                     for p in saved["players"]])
            raise AssertionError(path)

        api.call.side_effect = call
        data = {"confirm": "yes", "match_id": self.match["matchId"],
                "order": ["200", "300", "400", "500"], "mapping_200": "self",
                **{"mapping_" + str(cid): "opponent-" + str(cid) for cid in [300, 400, 500]}}
        with patch.object(sync, "source", return_value=[self.match]), patch.object(sync, "Mythic", return_value=api), patch.object(sync, "commander", side_effect=lambda api, p: {"name": p["commanderName"]}), patch.object(sync, "open", side_effect=lambda *a: open(self.tmp.name + "/import.lock", "a"), create=True):
            response = self.client.post("/game-sync/import", data=data, auth=("sync", "test-key"),
                                        headers={"Origin": "http://localhost", "Accept": "application/json"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json["success"], gid)
        self.assertEqual(response.json["mappings"]["300"], "opponent-300")
        self.assertEqual(self.db.execute("SELECT phase FROM ledger").fetchone()[0], "verified")
        self.assertFalse(saved["isPublic"])


if __name__ == "__main__":
    unittest.main()
