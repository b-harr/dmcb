import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
import requests
from bs4 import BeautifulSoup

from dmcb.models.records import PLAYER_DETAIL_COLUMNS
from dmcb.services import basketball_reference, reconciliation, spotrac, sportsws
from dmcb.services.google_sheets import GoogleSheetsService


class TestUtilityConfiguration(unittest.TestCase):
    def test_sheets_service_reads_environment_when_initialized(self):
        with tempfile.TemporaryDirectory() as directory:
            credentials_path = Path(directory) / "credentials.json"
            credentials_path.write_text(
                json.dumps({"client_email": "service@example.test"}),
                encoding="utf-8",
            )
            client = Mock()
            spreadsheet = Mock()
            client.open_by_url.return_value = spreadsheet
            with (
                patch.dict(
                    "os.environ",
                    {
                        "GOOGLE_SHEETS_CREDENTIALS": str(credentials_path),
                        "GOOGLE_SHEETS_URL": "https://example.test/sheet",
                    },
                ),
                patch("dmcb.services.google_sheets.load_dotenv") as load_dotenv,
                patch(
                    "dmcb.services.google_sheets.gspread.service_account",
                    return_value=client,
                ) as service_account,
            ):
                service = GoogleSheetsService()

        load_dotenv.assert_called_once_with()
        service_account.assert_called_once_with(filename=str(credentials_path))
        client.open_by_url.assert_called_once_with("https://example.test/sheet")
        self.assertIs(service.sheet, spreadsheet)
        self.assertEqual(service.service_account_email, "service@example.test")


class TestSpotracServices(unittest.TestCase):
    def test_team_contract_parser_handles_missing_pills_and_all_season_values(self):
        table = BeautifulSoup(
            """
            <table><tbody><tr>
              <td data-export="Test Player">
                <a href="/nba/player/_/id/1/test-player">Test Player</a>
                <div class="text-muted">(G, 25)</div>
              </td>
              <td><span class="pill-start">$1,000,000</span></td>
              <td data-export="0"></td>
              <td></td>
            </tr></tbody></table>
            """,
            "html.parser",
        ).table
        parsed = spotrac._extract_team_contracts(table, season_limit=None)
        self.assertEqual(parsed[0][4:], ["$1000000", "$0", None])

    def test_team_scraper_reports_missing_table_with_team_and_url(self):
        with (
            patch.object(
                spotrac.utils,
                "_fetch_page",
                return_value=BeautifulSoup("<html></html>", "html.parser"),
            ),
            self.assertRaisesRegex(
                ValueError,
                r"Spotrac contract tables were not found for team boston-celtics .*spotrac.com",
            ),
        ):
            spotrac.scrape_team("boston-celtics")

    def test_team_scraper_reports_missing_header_with_team_and_url(self):
        page = BeautifulSoup(
            '<table id="dataTable-active"><tbody></tbody></table>',
            "html.parser",
        )
        with (
            patch.object(spotrac.utils, "_fetch_page", return_value=page),
            self.assertRaisesRegex(
                ValueError,
                r"Spotrac contract table is missing its header for team boston-celtics",
            ),
        ):
            spotrac.scrape_team("boston-celtics")

    def test_team_scraper_reads_pending_table(self):
        page = BeautifulSoup(
            """
            <table id="table_pending">
              <thead><tr><th>Player</th><th>2026-27</th></tr></thead>
              <tbody><tr>
                <td data-export="Test Player">
                  <a href="/nba/player/_/id/1/test-player">Test Player</a>
                  <div class="text-muted">(G, 25)</div>
                </td>
                <td><span class="pill-start">$1,000,000</span></td>
              </tr></tbody>
            </table>
            """,
            "html.parser",
        )
        with patch.object(spotrac.utils, "_fetch_page", return_value=page):
            result = spotrac.scrape_team("boston-celtics")

        self.assertEqual(result["Player"].tolist(), ["Test Player"])

    def test_team_scraper_reads_current_spotrac_table_layout(self):
        page = BeautifulSoup(
            """
            <table id="table_active">
              <thead><tr>
                <th>PLAYER (15 + 3 TW)</th><th>Pos</th><th>Age</th>
                <th>TRADE RESTR.</th><th>EXT. ELIG.</th>
                <th>2026-27</th><th>2027-28</th><th>2028-29</th>
              </tr></thead>
              <tbody><tr>
                <td><div class="cap-player-identity">
                  <a class="cap-player-name" href="https://www.spotrac.com/nba/player/_/id/1/test-player">Test Player</a>
                </div></td>
                <td>G</td><td>25</td><td>—</td><td>—</td>
                <td><span class="yv-amt">$1,000,000</span></td>
                <td><span class="yv-fa">UFA</span></td>
                <td><span class="yv-word">Two-Way</span></td>
              </tr></tbody>
            </table>
            """,
            "html.parser",
        )
        with patch.object(spotrac.utils, "_fetch_page", return_value=page):
            result = spotrac.scrape_team("boston-celtics")

        self.assertEqual(
            result.iloc[0].tolist(),
            [
                "Test Player",
                "https://www.spotrac.com/nba/player/_/id/1/test-player",
                "G",
                "25",
                "$1000000",
                "UFA",
                "Two-Way",
            ],
        )

    def test_team_scraper_wraps_malformed_row_with_team_context(self):
        page = BeautifulSoup(
            """
            <table id="dataTable-active">
              <thead><tr><th>Player</th><th>2026-27</th></tr></thead>
              <tbody><tr><td></td><td>$1,000,000</td></tr></tbody>
            </table>
            """,
            "html.parser",
        )
        with (
            patch.object(spotrac.utils, "_fetch_page", return_value=page),
            self.assertRaisesRegex(
                ValueError,
                r"Could not parse Spotrac contracts for team boston-celtics .*contract row 1 is missing the player name",
            ),
        ):
            spotrac.scrape_team("boston-celtics")

    def test_contract_scrape_preserves_all_years_and_displays_latest_five(self):
        source = pd.DataFrame(
            {
                "Player": ["Test Player"],
                "Player Link": ["https://example.test/player"],
                "Position": ["G"],
                "Age": ["25"],
                "2022-23": ["$1"],
                "2023-24": ["$2"],
                "2024-25": ["$3"],
                "2025-26": ["$4"],
                "2026-27": ["$5"],
                "2027-28": ["$6"],
            }
        )

        with patch.object(spotrac, "_scrape_team_with_retries", return_value=source):
            result = spotrac.scrape_contracts(["boston-celtics"])

        self.assertEqual(len(result.season_columns), 6)
        self.assertIn("2022-23", result.all_years.columns)
        self.assertNotIn("2022-23", result.displayed.columns)
        self.assertEqual(
            [column for column in result.displayed if column.startswith("20")],
            ["2023-24", "2024-25", "2025-26", "2026-27", "2027-28"],
        )
        self.assertEqual(result.displayed.iloc[0]["Player Key"], "test-player")
        self.assertEqual(
            result.all_years.iloc[0]["Player Link"], "https://example.test/player"
        )
        self.assertEqual(result.all_years.iloc[0]["Team"], "Boston Celtics")
        self.assertEqual(
            result.all_years.iloc[0]["Team Link"],
            "https://www.spotrac.com/nba/boston-celtics/yearly",
        )
        self.assertEqual(result.all_years.iloc[0]["Position"], "G")
        self.assertEqual(result.all_years.iloc[0]["Age"], "25")

    def test_contract_scrape_rejects_empty_or_unknown_team_selection(self):
        with self.assertRaises(ValueError):
            spotrac.scrape_contracts([])
        with self.assertRaises(ValueError):
            spotrac.scrape_contracts(["not-an-nba-team"])

    def test_player_detail_service_rejects_non_spotrac_urls(self):
        with self.assertRaises(ValueError):
            spotrac.scrape_player_details(["http://localhost/internal"])

    def test_existing_player_scraper_defaults_remain_compatible(self):
        parsed = pd.DataFrame(
            [{"Player": "Test Player", "Player Link": "https://www.spotrac.com/player"}]
        )
        url = "https://www.spotrac.com/nba/player/_/id/12345/test-player"
        with (
            patch.object(
                spotrac.utils,
                "_fetch_page",
                return_value=BeautifulSoup("", "html.parser"),
            ),
            patch.object(
                spotrac,
                "_extract_player_details",
                side_effect=lambda _soup: parsed.copy(),
            ),
        ):
            default_record = spotrac.scrape_player(url)
            app_record = spotrac.scrape_player(url, detail_fields=["Country"])

        self.assertEqual(default_record.iloc[0]["Signed Using"], "NA")
        self.assertEqual(default_record.iloc[0]["Drafted"], "Undrafted")
        self.assertEqual(app_record.iloc[0]["Signed Using"], "")
        self.assertEqual(app_record.iloc[0]["Drafted"], "")
        self.assertEqual(app_record.iloc[0]["Country"], "")

    def test_player_detail_export_has_a_stable_schema(self):
        source = pd.DataFrame(
            [
                {
                    "Player": "Test Player",
                    "Player Link": "https://example.test/player",
                    "Player Key": "test-player",
                    "Signed Using": "UFA",
                    "Drafted": "",
                    "Country": "USA",
                }
            ]
        )
        player_url = "https://www.spotrac.com/nba/player/_/id/12345/test-player"
        with patch.object(spotrac, "scrape_players", return_value=source) as scrape:
            result = spotrac.scrape_player_details([f" {player_url} "])

        self.assertEqual(
            result.columns.tolist(), [*PLAYER_DETAIL_COLUMNS, "Data Source"]
        )
        self.assertEqual(result.iloc[0]["Drafted"], "")
        self.assertEqual(result.iloc[0]["Country"], "USA")
        scrape.assert_called_once()
        self.assertEqual(scrape.call_args.args[0], [player_url])

    def test_player_scraper_reports_missing_identity_with_player_context(self):
        url = "https://www.spotrac.com/nba/player/_/id/12345/test-player"
        with (
            patch.object(
                spotrac.utils,
                "_fetch_page",
                return_value=BeautifulSoup("<html></html>", "html.parser"),
            ),
            self.assertRaisesRegex(
                ValueError,
                r"Could not parse Spotrac player details for 12345-test-player.*expected player identity",
            ),
        ):
            spotrac.scrape_player(url)


class TestSportswsService(unittest.TestCase):
    def test_positions_scraper_parses_and_sorts_player_data(self):
        response = Mock()
        response.content = b"""
            <table><tbody>
              <tr><td><a href="/nba/z-player">Z Player</a>, BOS, F</td></tr>
              <tr><td><a href="/nba/a-player">A Player</a>, LAL, G</td></tr>
              <tr><td><a href="/nba/placeholder-player">Placeholder</a>, BOS, G</td></tr>
            </tbody></table>
        """
        with patch("dmcb.services.sportsws.requests.get", return_value=response):
            positions = sportsws.get_positions()

        self.assertEqual(positions["Player Key"].tolist(), ["a-player", "z-player"])
        self.assertEqual(positions["Position"].tolist(), ["G", "F"])
        self.assertEqual(positions["Data Source"].tolist(), ["Sports.ws", "Sports.ws"])

    def test_positions_fetch_raises_when_no_players_are_returned(self):
        response = Mock()
        response.content = b"<table><tbody></tbody></table>"
        with (
            patch("dmcb.services.sportsws.requests.get", return_value=response),
            self.assertRaisesRegex(RuntimeError, "returned no player positions"),
        ):
            sportsws.get_positions()

    def test_positions_scraper_reports_missing_table(self):
        response = Mock()
        response.content = b"<html><body>No player table</body></html>"
        with (
            patch("dmcb.services.sportsws.requests.get", return_value=response),
            self.assertRaisesRegex(ValueError, "Sports.ws stats table was not found"),
        ):
            sportsws.get_positions()

    def test_positions_scraper_reports_malformed_player_row(self):
        response = Mock()
        response.content = (
            b"<table><tbody><tr><td><a href='/nba/test-player'>Test Player</a></td>"
            b"</tr></tbody></table>"
        )
        with (
            patch("dmcb.services.sportsws.requests.get", return_value=response),
            self.assertRaisesRegex(
                ValueError,
                r"Could not parse Sports.ws player row 1 \(Test Player\).*team, and position",
            ),
        ):
            sportsws.get_positions()

    def test_positions_scraper_skips_malformed_placeholder_row(self):
        response = Mock()
        response.content = b"""
            <table><tbody>
              <tr><td><a href="/nba/placeholder-01">P. 01</a>, , GFC</td></tr>
              <tr><td><a href="/nba/-">. </a>, , </td></tr>
              <tr><td><a href="/nba/free-agent-player">Free Agent</a>, *FA, </td></tr>
              <tr><td><a href="/nba/test-player">Test Player</a>, BOS, G</td></tr>
            </tbody></table>
        """
        with (
            patch("dmcb.services.sportsws.requests.get", return_value=response),
            self.assertLogs("root", level="WARNING") as logs,
        ):
            positions = sportsws.get_positions()

        self.assertEqual(positions["Player Key"].tolist(), ["test-player"])
        self.assertEqual(positions["Position"].tolist(), ["G"])
        self.assertIn("Free Agent", logs.output[0])

    def test_positions_scraper_reports_network_errors(self):
        with (
            patch(
                "dmcb.services.sportsws.requests.get",
                side_effect=requests.ConnectionError("network unavailable"),
            ),
            self.assertRaisesRegex(RuntimeError, "Could not fetch Sports.ws positions"),
        ):
            sportsws.get_positions()


class TestBasketballReferenceService(unittest.TestCase):
    def test_stats_uses_basketball_reference_and_adds_derived_columns(self):
        source = pd.DataFrame(
            [
                {
                    "Player": "A Player",
                    "Player Link": "a-link",
                    "Team Link": "team-link",
                },
                {"Player": "League Average", "Player Link": None, "Team Link": None},
            ]
        )
        with patch.object(
            basketball_reference, "scrape_bbref_stats", return_value=source
        ):
            stats = basketball_reference.get_stats(2027)

        self.assertEqual(stats["Player"].tolist(), ["A Player"])
        self.assertEqual(stats.iloc[0]["Data Source"], "Basketball-Reference")
        self.assertEqual(stats.iloc[0]["Player Key"], "a-player")

    def test_stats_raises_when_basketball_reference_returns_no_rows(self):
        with (
            patch.object(
                basketball_reference, "scrape_bbref_stats", return_value=pd.DataFrame()
            ),
            self.assertRaisesRegex(
                RuntimeError, "Basketball-Reference returned no stats"
            ),
        ):
            basketball_reference.get_stats(2027)

    def test_stats_raises_when_basketball_reference_data_lacks_player_column(self):
        with (
            patch.object(
                basketball_reference,
                "scrape_bbref_stats",
                return_value=pd.DataFrame([{"Name": "A Player"}]),
            ),
            self.assertRaisesRegex(ValueError, "missing the Player column"),
        ):
            basketball_reference.get_stats(2027)

    def test_stats_scraper_extracts_player_and_team_links(self):
        soup = BeautifulSoup(
            """
            <table id="totals_stats">
              <thead><tr><th>Rk</th><th>Player</th><th>Pos</th><th>Age</th><th>Tm</th></tr></thead>
              <tbody><tr>
                <th>1</th>
                <td><a href="/players/a/a_player.html">A Player</a></td>
                <td>G</td>
                <td>25</td>
                <td><a href="/teams/BOS/2026.html">BOS</a></td>
              </tr></tbody>
            </table>
            """,
            "html.parser",
        )
        with patch("dmcb.utils._fetch_page", return_value=soup) as fetch_page:
            stats = basketball_reference.scrape_bbref_stats(2026)

        self.assertEqual(
            stats.columns.tolist(),
            ["Player", "Pos", "Age", "Tm", "Player Link", "Team Link"],
        )
        self.assertEqual(stats.iloc[0]["Player"], "A Player")
        self.assertEqual(
            stats.iloc[0]["Player Link"],
            "https://www.basketball-reference.com/players/a/a_player.html",
        )
        self.assertEqual(
            stats.iloc[0]["Team Link"],
            "https://www.basketball-reference.com/teams/BOS/2026.html",
        )
        fetch_page.assert_called_once_with(
            "https://www.basketball-reference.com/leagues/NBA_2026_totals.html"
        )

    def test_stats_scraper_reports_missing_table(self):
        with (
            patch(
                "dmcb.utils._fetch_page",
                return_value=BeautifulSoup("<html></html>", "html.parser"),
            ),
            self.assertRaisesRegex(
                ValueError,
                r"Basketball-Reference stats table 'totals_stats' was not found for season 2026",
            ),
        ):
            basketball_reference.scrape_bbref_stats(2026)

    def test_stats_scraper_reports_missing_header_section(self):
        page = BeautifulSoup(
            '<table id="totals_stats"><tbody></tbody></table>',
            "html.parser",
        )
        with (
            patch("dmcb.utils._fetch_page", return_value=page),
            self.assertRaisesRegex(
                ValueError,
                r"Basketball-Reference stats table is missing its header for season 2026",
            ),
        ):
            basketball_reference.scrape_bbref_stats(2026)

    def test_stats_scraper_reports_malformed_row_with_season_and_url(self):
        page = BeautifulSoup(
            """
            <table id="totals_stats">
              <thead><tr><th>Rk</th><th>Player</th><th>Team</th></tr></thead>
              <tbody><tr><td>A Player</td></tr></tbody>
            </table>
            """,
            "html.parser",
        )
        with (
            patch("dmcb.utils._fetch_page", return_value=page),
            self.assertRaisesRegex(
                ValueError,
                r"Basketball-Reference stats row 1 has 1 cells; expected 2 for season 2026 .*basketball-reference.com",
            ),
        ):
            basketball_reference.scrape_bbref_stats(2026)


class TestContractReconciliation(unittest.TestCase):
    def test_numeric_amounts_compare_equal_and_status_values_remain_distinct(self):
        spotrac_data = pd.DataFrame(
            [
                {
                    "Player": "One Player",
                    "Player Key": "one-player",
                    "Team": "Boston Celtics",
                    "2026-27": "$1,000,000",
                    "2027-28": "UFA",
                }
            ]
        )
        existing = pd.DataFrame(
            [
                {
                    "Player": "One Player",
                    "Player Key": "one-player",
                    "Team": "Boston Celtics",
                    "2026-27": "1000000",
                    "2027-28": "RFA",
                },
                {
                    "Player": "Unselected Player",
                    "Player Key": "unselected-player",
                    "Team": "Miami Heat",
                    "2026-27": "5",
                },
            ]
        )
        owners = pd.DataFrame(
            [{"Player": "One Player", "Player Key": "one-player", "Owner": "GM"}]
        )

        result = reconciliation.compare_contracts(
            spotrac_data, existing, owners, selected_teams=["boston-celtics"]
        )
        statuses = dict(zip(result["Season"], result["Status"]))
        self.assertEqual(statuses["2027-28"], "Changed")
        self.assertNotIn("2026-27", statuses)
        self.assertNotIn("Unchanged", result["Status"].tolist())
        self.assertNotIn("unselected-player", result["Player Key"].tolist())
        self.assertEqual(result["Owner Match"].tolist(), ["GM"])
        self.assertEqual(reconciliation.format_contract_value("$1,000,000"), "$1000000")

    def test_missing_and_unmatched_records_are_explicit(self):
        spotrac_data = pd.DataFrame(
            [{"Player": "New Player", "Player Key": "new-player", "2026-27": "$8"}]
        )
        existing = pd.DataFrame(
            [{"Player": "Old Player", "Player Key": "old-player", "2026-27": "$9"}]
        )
        result = reconciliation.compare_contracts(
            spotrac_data, existing, pd.DataFrame(columns=["Player Key", "Owner"])
        )

        statuses = dict(zip(result["Player Key"], result["Status"]))
        self.assertEqual(statuses["new-player"], "Signed")
        self.assertEqual(statuses["old-player"], "Waived")
        self.assertEqual(result["Owner Match"].tolist(), ["", ""])

    def test_comparison_classifies_missing_values_and_extensions(self):
        spotrac_data = pd.DataFrame(
            [
                {
                    "Player": "Extended Player",
                    "Player Key": "extended-player",
                    "2026-27": "$11",
                    "2027-28": "$12",
                },
                {
                    "Player": "Blank Player",
                    "Player Key": "blank-player",
                    "2026-27": "",
                },
                {
                    "Player": "Missing Spotrac",
                    "Player Key": "missing-spotrac",
                    "2026-27": "",
                },
            ]
        )
        existing = pd.DataFrame(
            [
                {
                    "Player": "Extended Player",
                    "Player Key": "extended-player",
                    "2026-27": "$10",
                    "2027-28": "",
                },
                {
                    "Player": "Blank Player",
                    "Player Key": "blank-player",
                    "2026-27": "",
                },
                {
                    "Player": "Missing Spotrac",
                    "Player Key": "missing-spotrac",
                    "2026-27": "$13",
                },
            ]
        )

        result = reconciliation.compare_contracts(
            spotrac_data, existing, pd.DataFrame(columns=["Player Key", "Owner"])
        )
        statuses = {
            (row["Player Key"], row["Season"]): row["Status"]
            for row in result.to_dict("records")
        }

        self.assertEqual(statuses[("extended-player", "2026-27")], "Changed")
        self.assertEqual(statuses[("extended-player", "2027-28")], "Extended")
        self.assertNotIn(("blank-player", "2026-27"), statuses)
        self.assertEqual(statuses[("missing-spotrac", "2026-27")], "Changed")
        self.assertNotIn("Unchanged", result["Status"].tolist())

    def test_comparison_keeps_oldest_five_seasons_and_sorts_by_key_then_season(self):
        seasons = [
            "2019-20",
            "2020-21",
            "2021-22",
            "2022-23",
            "2023-24",
            "2024-25",
            "2025-26",
        ]
        spotrac_data = pd.DataFrame(
            [
                {
                    "Player": "Z Player",
                    "Player Key": "z-player",
                    **{season: "$2" for season in seasons},
                },
                {
                    "Player": "A Player",
                    "Player Key": "a-player",
                    **{season: "$2" for season in seasons},
                },
            ]
        )
        existing = pd.DataFrame(
            [
                {
                    "Player": "Z Player",
                    "Player Key": "z-player",
                    **{season: "$1" for season in seasons},
                },
                {
                    "Player": "A Player",
                    "Player Key": "a-player",
                    **{season: "$1" for season in seasons},
                },
            ]
        )

        result = reconciliation.compare_contracts(
            spotrac_data, existing, pd.DataFrame(columns=["Player Key", "Owner"])
        )

        self.assertEqual(
            result["Season"].drop_duplicates().tolist(),
            seasons[:5],
        )
        self.assertEqual(
            result[["Player Key", "Season"]].values.tolist(),
            [
                [key, season]
                for key in ["a-player", "z-player"]
                for season in seasons[:5]
            ],
        )
        self.assertNotIn("Unchanged", result["Status"].tolist())

    def test_contract_comparison_ignores_older_seasons_outside_spotrac_projection(self):
        spotrac_data = pd.DataFrame(
            [{"Player": "Player", "Player Key": "player", "2026-27": "$11"}]
        )
        existing = pd.DataFrame(
            [
                {
                    "Player": "Player",
                    "Player Key": "player",
                    "2025-26": "$9",
                    "2026-27": "$10",
                }
            ]
        )
        result = reconciliation.compare_contracts(
            spotrac_data, existing, pd.DataFrame(columns=["Player Key", "Owner"])
        )
        self.assertEqual(result["Season"].tolist(), ["2026-27"])

    def test_duplicate_player_keys_are_flagged_as_ambiguous(self):
        spotrac_data = pd.DataFrame(
            [
                {"Player": "Duplicate", "Player Key": "duplicate", "2026-27": "$1"},
                {"Player": "Duplicate", "Player Key": "duplicate", "2026-27": "$2"},
            ]
        )
        result = reconciliation.compare_contracts(
            spotrac_data, pd.DataFrame(), pd.DataFrame()
        )
        self.assertEqual(result["Status"].tolist(), ["Ambiguous"])

    def test_write_plan_preserves_owner_skips_missing_and_appends_new_keys(self):
        headers = [
            "Player",
            "Player Link",
            "Player Key",
            "Team",
            "Team Link",
            "Position",
            "Age",
            "2026-27",
            "2027-28",
            "2028-29",
            "2029-30",
            "2030-31",
            "Owner",
        ]
        raw_sheet = [
            headers,
            [
                "Existing Player",
                "old-link",
                "existing-player",
                "Boston Celtics",
                "old-team-link",
                "G",
                "25",
                "$1000000",
                "$1500000",
                "",
                "",
                "",
                "Existing Owner",
            ],
        ]
        scraped = pd.DataFrame(
            [
                {
                    "Player": "Existing Player",
                    "Player Link": "old-link",
                    "Player Key": "existing-player",
                    "Team": "Boston Celtics",
                    "Team Link": "old-team-link",
                    "Position": "G",
                    "Age": "25",
                    "2026-27": "$1,000,000",
                    "2027-28": "$2,000,000",
                    "2028-29": "",
                },
                {
                    "Player": "New Player",
                    "Player Link": "new-link",
                    "Player Key": "new-player",
                    "Team": "Boston Celtics",
                    "Team Link": "team-link",
                    "Position": "F",
                    "Age": "22",
                    "2026-27": "$3,000,000",
                },
            ]
        )
        owners = pd.DataFrame(
            [
                {"Player Key": "existing-player", "Owner": "Existing Owner"},
                {"Player Key": "new-player", "Owner": "New Owner"},
            ]
        )

        plan = reconciliation.build_sheet_write_plan(scraped, raw_sheet, owners)

        self.assertEqual(
            [(update.cell, update.value) for update in plan.updates],
            [("I2", "$2000000")],
        )
        self.assertEqual(len(plan.append_rows), 1)
        self.assertEqual(plan.append_start_row, 3)
        self.assertEqual(plan.append_rows[0][12], "New Owner")
        self.assertEqual(plan.append_rows[0][7], "$3000000")

    def test_write_plan_reports_duplicate_sheet_keys_instead_of_guessing(self):
        headers = [
            "Player",
            "Player Link",
            "Player Key",
            "Team",
            "Team Link",
            "Position",
            "Age",
            "2026-27",
            "2027-28",
            "2028-29",
            "2029-30",
            "2030-31",
            "Owner",
        ]
        raw_sheet = [
            headers,
            ["Player", "", "same-player", "", "", "", "", "$1", "", "", "", "", "GM A"],
            ["Player", "", "same-player", "", "", "", "", "$2", "", "", "", "", "GM B"],
        ]
        scraped = pd.DataFrame(
            [{"Player": "Player", "Player Key": "same-player", "2026-27": "$3"}]
        )
        plan = reconciliation.build_sheet_write_plan(
            scraped, raw_sheet, pd.DataFrame(columns=["Player Key", "Owner"])
        )
        self.assertEqual(plan.updates, [])
        self.assertEqual(plan.ambiguous_keys, ["same-player"])

    def test_sheet_backup_is_a_timestamped_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            backup = GoogleSheetsService.save_backup(
                [["Player", "Owner"], ["Test Player", "GM"]], temporary
            )
            with backup.open(newline="", encoding="utf-8") as file:
                rows = list(csv.reader(file))

        self.assertEqual(rows[1], ["Test Player", "GM"])
        self.assertTrue(backup.name.startswith("contracts-"))
        self.assertEqual(backup.suffix, ".csv")

    def test_pre_write_backup_saves_current_sheet_and_outgoing_data(self):
        service = GoogleSheetsService.__new__(GoogleSheetsService)
        service.read_data = Mock(return_value=[["Existing"], ["Sheet value"]])

        with tempfile.TemporaryDirectory() as temporary:
            before_path, outgoing_path = service.backup_before_write(
                "Contract Types",
                [["Timestamp"], ["Player"], ["New Player"]],
                temporary,
            )
            with before_path.open(newline="", encoding="utf-8") as file:
                before_rows = list(csv.reader(file))
            with outgoing_path.open(newline="", encoding="utf-8") as file:
                outgoing_rows = list(csv.reader(file))

        self.assertEqual(before_rows, [["Existing"], ["Sheet value"]])
        self.assertEqual(outgoing_rows, [["Timestamp"], ["Player"], ["New Player"]])
        self.assertTrue(before_path.name.startswith("Contract-Types-before-"))
        self.assertTrue(outgoing_path.name.startswith("Contract-Types-outgoing-"))
        timestamp = before_path.stem.removeprefix("Contract-Types-before-")
        self.assertEqual(
            outgoing_path.stem.removeprefix("Contract-Types-outgoing-"), timestamp
        )
        service.read_data.assert_called_once_with("Contract Types")

    def test_sheets_write_aborts_if_sheet_changed_after_preview(self):
        class Worksheet:
            def __init__(self):
                self.updated = False

            def get_all_values(self):
                return [["Player Key"], ["player"]]

            def batch_update(self, *_args, **_kwargs):
                self.updated = True

        class Manager:
            def __init__(self):
                self.sheet = Worksheet()

            def get_worksheet(self, _name):
                return self.sheet

        service = GoogleSheetsService.__new__(GoogleSheetsService)
        service.sheet = Manager()
        service.get_worksheet = service.sheet.get_worksheet
        plan = reconciliation.SheetWritePlan(
            updates=[reconciliation.CellUpdate("A2", "updated")]
        )

        with self.assertRaisesRegex(RuntimeError, "changed after the write preview"):
            service.apply_write_plan(
                plan, expected_sheet_values=[["Player Key"], ["old"]]
            )
        self.assertFalse(service.sheet.sheet.updated)

    def test_sheets_service_writes_and_clears_canonical_ranges(self):
        worksheet = Mock()
        service = GoogleSheetsService.__new__(GoogleSheetsService)
        service.get_worksheet = Mock(return_value=worksheet)

        service.write_data([["value"]], sheet="Contracts", cell="A1")
        service.clear_range(sheet="Types", range="A:E")

        worksheet.update.assert_called_once_with("A1", [["value"]])
        worksheet.batch_clear.assert_called_once_with(["A:E"])

    def test_owned_tab_uses_confirmed_owner_and_player_columns(self):
        service = GoogleSheetsService.__new__(GoogleSheetsService)
        service.read_data = lambda _worksheet: [
            ["Owner", "Unused", "Unused", "Player"],
            ["GM", "", "", "Test Player"],
        ]
        owners = service.read_owners()
        self.assertEqual(owners.iloc[0]["Owner"], "GM")
        self.assertEqual(owners.iloc[0]["Player Key"], "test-player")


if __name__ == "__main__":
    unittest.main()
