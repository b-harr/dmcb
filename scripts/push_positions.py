import os
import sys
import logging
import pandas as pd

base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(base_dir)

from dmcb.services.google_sheets import GoogleSheetsService
from dmcb.config import AppConfig

LOG_DIR = os.path.join(".logs")
DATA_DIR = os.path.join("data")
LOG_FILE = "push_positions.log"
INPUT_FILE = "sportsws_positions.csv"

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

log_path = os.path.join(LOG_DIR, LOG_FILE)
input_path = os.path.join(DATA_DIR, INPUT_FILE)

logging.basicConfig(
    force=True,
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_path, mode="a", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)

NUMERIC_COLUMNS = ["PTS", "TRB", "AST", "STL", "BLK", "TOV", "PF", "G", "MP"]


def load_positions(input_csv: str) -> pd.DataFrame:
    if not os.path.exists(input_csv):
        raise FileNotFoundError(f"Input positions CSV does not exist: {input_csv}")
    try:
        df = pd.read_csv(input_csv)
        logging.info(f"Loaded positions data from {input_csv}.")
        return df
    except Exception as e:
        raise RuntimeError(f"Failed to load positions data from {input_csv}") from e


def update_sheets(df: pd.DataFrame, sheet: str) -> None:
    if df.replace(r"^\s*$", pd.NA, regex=True).dropna(how="all").empty:
        raise ValueError(
            f"Refusing to clear Google Sheets '{sheet}' with empty positions data"
        )

    try:
        timestamp = logging.Formatter("%(asctime)s").format(
            logging.LogRecord("", 0, "", 0, "", [], None)
        )

        sheets_manager = GoogleSheetsService()
        write_df = df.drop(columns=["Owner"]) if "Owner" in df.columns else df
        write_df = write_df.replace(
            [pd.NA, None, float("inf"), float("-inf")], ""
        ).fillna("")
        timestamp_row = [
            f"Last updated {timestamp} by {sheets_manager.service_account_email} "
            f"from {os.path.basename(__file__)}"
        ]
        write_values = [
            timestamp_row,
            write_df.columns.tolist(),
            *write_df.values.tolist(),
        ]

        sheets_manager.backup_before_write(
            sheet, write_values, AppConfig.backup_directory()
        )
        sheets_manager.clear_data(sheet)
        logging.info("Cleared existing data in Google Sheets '%s'.", sheet)

        sheets_manager.write_data([timestamp_row], sheet, cell="A1")
        logging.info("Timestamp added to Google Sheets.")
        sheets_manager.write_data(
            [write_df.columns.tolist()] + write_df.values.tolist(), sheet, cell="A2"
        )
        logging.info(f"Data successfully written to the '{sheet}' sheet.")
    except Exception as e:
        logging.exception("Failed to update Google Sheets '%s'", sheet)
        raise RuntimeError(f"Failed to update Google Sheets '{sheet}'") from e


def main():
    df = load_positions(input_path)
    update_sheets(df, "Positions")
    print(df)


if __name__ == "__main__":
    logging.info(f"Script execution started: {__file__}")
    main()
    logging.info(f"Script execution completed: {__file__}")
