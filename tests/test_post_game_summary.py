import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

import post_game_summary as summary


def game_page(game_id="0022600350", status=3):
    def team(abbr, name, made, attempts, players):
        return {
            "teamTricode": abbr,
            "teamName": name,
            "statistics": {"threePointersMade": made, "threePointersAttempted": attempts},
            "players": players,
        }

    player = {
        "firstName": "Ajay",
        "familyName": "Mitchell",
        "statistics": {"threePointersMade": 1, "threePointersAttempted": 2},
    }
    game = {
        "gameId": game_id,
        "gameStatus": status,
        "homeTeam": team("OKC", "Thunder", 10, 27, [player]),
        "awayTeam": team("TOR", "Raptors", 9, 32, []),
    }
    return {"game": game}


class PostGameSummaryTests(unittest.TestCase):
    def test_extracts_boxscore_from_nba_page(self):
        data = {"props": {"pageProps": game_page()}}
        response = Mock(text=f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>')
        with patch.object(summary.requests, "get", return_value=response):
            stats = summary.get_live_stats("0022600350", "OKC")
        self.assertEqual(stats["team_3p"], {"made": 10, "att": 27, "pct": 37.0})
        self.assertEqual(stats["opp_3p"]["pct"], 28.1)
        self.assertEqual(stats["all_shooters"][0]["name"], "Ajay Mitchell")

    def test_rejects_wrong_game_or_team(self):
        for page, team in [
            (game_page(game_id="another"), "OKC"),
            (game_page(status=1), "OKC"),
            (game_page(), "LAL"),
        ]:
            with self.subTest(team=team, game_id=page["game"]["gameId"]):
                with patch.object(summary, "get_page_props", return_value=page), patch.object(summary.time, "sleep"):
                    with self.assertRaises(RuntimeError):
                        summary.get_live_stats("0022600350", team)

    def test_lookup_failure_is_not_reported_as_no_game(self):
        with patch.object(summary, "get_game_cards_for_date", side_effect=requests.HTTPError("403")):
            with self.assertRaises(requests.HTTPError):
                summary.get_recent_game_id_for_days("OKC", 1)

    def test_missing_page_data_is_an_error(self):
        response = Mock(text="<html></html>")
        with patch.object(summary.requests, "get", return_value=response):
            with self.assertRaisesRegex(ValueError, "did not contain game data"):
                summary.get_page_props("https://www.nba.com/game/example/box-score")

    def test_successful_send_records_game(self):
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(summary, "__file__", os.path.join(directory, "post_game_summary.py")),
                patch.object(summary, "get_recent_game_id", return_value="0022600350"),
                patch.object(summary, "get_page_props", return_value=game_page()),
                patch.object(summary.client, "chat_postMessage") as send,
                patch("sys.argv", ["post_game_summary.py"]),
            ):
                summary.main()
            self.assertIn("Thunder vs Raptors", send.call_args.kwargs["text"])
            with open(os.path.join(directory, "last_notified_game.txt")) as file:
                self.assertEqual(file.read(), "0022600350")

    def test_slack_failure_does_not_record_game(self):
        stats = {
            "matchup": "Thunder vs Raptors",
            "team_3p": {"pct": 37.0, "made": 10, "att": 27},
            "opp_3p": {"name": "Raptors", "pct": 28.1, "made": 9, "att": 32},
            "all_shooters": [{"name": "Ajay Mitchell", "made": 1, "attempts": 2, "pct": 50.0}],
        }
        with tempfile.TemporaryDirectory() as directory:
            notified = os.path.join(directory, "last_notified_game.txt")
            with open(notified, "w") as file:
                file.write("old-game")
            with (
                patch.object(summary, "__file__", os.path.join(directory, "post_game_summary.py")),
                patch.object(summary, "get_recent_game_id", return_value="0022600350"),
                patch.object(summary, "get_live_stats", return_value=stats),
                patch.object(summary.client, "chat_postMessage", side_effect=RuntimeError("Slack failed")),
                patch("sys.argv", ["post_game_summary.py"]),
            ):
                with self.assertRaisesRegex(RuntimeError, "Slack failed"):
                    summary.main()
            with open(notified) as file:
                self.assertEqual(file.read(), "old-game")


if __name__ == "__main__":
    unittest.main()
