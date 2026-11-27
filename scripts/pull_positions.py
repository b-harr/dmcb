import os
import sys
import logging
import pandas as pd

base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(base_dir)

from dmcb.services.reconciliation import owner_index
from dmcb.services.sportsws import get_positions

LOG_DIR = os.path.join(".logs")
DATA_DIR = os.path.join("data")
LOG_FILE = "pull_positions.log"
OUTPUT_FILE = "sportsws_positions.csv"

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

log_path = os.path.join(LOG_DIR, LOG_FILE)
output_path = os.path.join(DATA_DIR, OUTPUT_FILE)

logging.basicConfig(
    force=True,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_path, mode="a", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)


def merge_fantasy_owners(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        logging.info("Positions DataFrame is empty, returning as is.")
        return df

    owners = pd.read_csv(os.path.join("data", "dmcb_owners.csv"))
    if owners.empty:
        logging.info("Owners DataFrame is empty, returning positions as is.")
        return df

    merged_df = df.copy()
    if {"Player Key"}.issubset(merged_df.columns) and {"Player Key", "Owner"}.issubset(
        owners.columns
    ):
        owner_lookup, ambiguous_keys = owner_index(owners)
        if ambiguous_keys:
            logging.warning(
                "Skipped owner assignments for ambiguous Player Key(s): %s",
                ", ".join(sorted(ambiguous_keys)),
            )
        merged_df["Player Key"] = merged_df["Player Key"].astype("string").str.strip()
        merged_df["Owner"] = merged_df["Player Key"].map(owner_lookup).fillna("")
    else:
        merged_df["Owner"] = ""

    other_columns = [column for column in merged_df.columns if column != "Owner"]
    return merged_df[other_columns + ["Owner"]]


def save_positions_data(df: pd.DataFrame, output_csv: str) -> None:
    if df is None or df.empty:
        raise ValueError(f"Refusing to save empty positions data to {output_csv}")
    try:
        export_df = df.drop(columns=["Data Source"], errors="ignore")
        export_df.to_csv(output_csv, index=False)
        logging.info(f"Data saved successfully to {output_csv}.")
    except Exception as e:
        logging.exception("Failed to save positions data to %s", output_csv)
        raise RuntimeError(f"Failed to save positions data to {output_csv}") from e


def main():
    positions = get_positions()
    data = merge_fantasy_owners(positions)
    save_positions_data(data, output_path)


if __name__ == "__main__":
    main()
