from __future__ import annotations

import logging
import re

import pandas as pd
import requests
from bs4 import BeautifulSoup

from dmcb import utils
from dmcb.models.records import POSITIONS_SOURCE


def _scrape_sportsws_stats() -> pd.DataFrame:
    url = "https://sports.ws/nba/stats"
    try:
        response = requests.get(url, headers=utils.HEADERS, timeout=utils.TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as error:
        logging.error("Error fetching data from %s: %s", url, error)
        raise RuntimeError(
            f"Could not fetch Sports.ws positions from {url}: {error}"
        ) from error

    soup = BeautifulSoup(response.content, "html.parser")
    table = soup.find("table")
    if table is None:
        raise ValueError(f"Sports.ws stats table was not found at {url}.")

    player_data = []
    for row_number, row in enumerate(table.select("tbody tr"), start=1):
        player = row.select_one("td:first-child a")
        if player is None:
            continue
        name = player.get_text(strip=True)
        if name == ".":
            continue
        href = player.get("href")
        link = f"https://sports.ws{href}" if href else ""
        sibling = player.next_sibling
        tail = sibling.strip() if isinstance(sibling, str) else ""
        match = re.search(r",\s*([\w*]+),\s*(\w*)", tail)
        player_key = utils.make_player_key(
            link.replace("https://sports.ws/nba/", "", 1)
        )
        if "placeholder" in player_key.casefold():
            continue
        if not name or match is None:
            raise ValueError(
                f"Could not parse Sports.ws player row {row_number} "
                f"({name or 'unknown player'}) at {url}: expected player name, "
                "team, and position."
            )
        _, position = match.groups()
        if not position:
            logging.warning(
                "Skipping Sports.ws player row %s (%s) at %s: position is missing.",
                row_number,
                name,
                url,
            )
            continue
        player_data.append({"Name": name, "Player Link": link, "Tail": tail})

    columns = ["Name", "Player Link", "Team", "Position"]
    if not player_data:
        return pd.DataFrame(columns=columns)

    frame = pd.DataFrame(player_data)
    frame[["Team", "Position"]] = frame["Tail"].str.extract(r",\s*([\w*]+),\s*(\w+)")
    frame = frame.drop(columns=["Tail"])
    frame = frame[frame["Name"].str.strip().ne(".")]
    frame = frame.dropna(subset=["Name"]).fillna("")
    return frame.reindex(columns=columns)


def _process_sportsws_data(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["Player Key"] = (
        frame["Player Link"]
        .str.replace("https://sports.ws/nba/", "", regex=False)
        .apply(utils.make_player_key)
    )
    columns = ["Name", "Player Link", "Player Key", "Position"]
    frame = frame[
        ~frame["Player Key"].str.contains("placeholder", case=False, na=False)
    ]
    return frame[columns].sort_values(by="Player Key").reset_index(drop=True)


def get_positions() -> pd.DataFrame:
    positions = _process_sportsws_data(_scrape_sportsws_stats())
    if positions.empty:
        raise RuntimeError("Sports.ws returned no player positions.")

    positions = positions.copy()
    positions["Data Source"] = POSITIONS_SOURCE
    return positions
