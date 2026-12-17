"""Command line: python -m iconbot <command>

  run                      start the bot (needs BOT_TOKEN)
  backup PATH              safe copy of the live database
  restore PATH             replace the database with a backup (stop the bot first)
  import-csv FOLDER        load people/timetable/bookings/contacts CSV files
  export-csv FOLDER        write every table as CSV
  import-sheets            same as import-csv, from the Google spreadsheet
  export-sheets            same as export-csv, to the Google spreadsheet
  health                   exit 0 if the bot loop ran recently (Docker health check)
"""

import logging
import os
import sys
import time

from . import storage, tables
from .config import load_camp, load_settings


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    command, args = argv[0], argv[1:]
    settings = load_settings()

    if command == "run":
        if not settings.bot_token:
            print("BOT_TOKEN is not set. See README: create a bot with @BotFather and put the token in .env.")
            return 2
        from .handlers import build_application  # imported here so other commands stay quick

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        logging.getLogger("httpx").setLevel(logging.WARNING)  # its log lines contain the bot token
        conn = storage.connect(settings.db_path)
        app = build_application(settings, conn, load_camp(settings.camp_file))
        app.run_polling()
        return 0

    if command == "health":
        try:
            age = time.time() - os.path.getmtime(settings.heartbeat_file)
            storage.check_file(settings.db_path)
        except (OSError, ValueError) as exc:
            print(f"unhealthy: {exc}")
            return 1
        print(f"heartbeat {age:.0f}s ago")
        return 0 if age < 120 else 1

    if command in ("backup", "restore", "import-csv", "export-csv") and len(args) != 1:
        print(f"Usage: python -m iconbot {command} PATH")
        return 2
    try:
        if command == "backup":
            storage.backup(settings.db_path, args[0])
            print(f"Backed up {settings.db_path} to {args[0]} (integrity check passed)")
        elif command == "restore":
            storage.restore(args[0], settings.db_path)
            print(f"Restored {settings.db_path} from {args[0]}")
        elif command in ("import-csv", "import-sheets"):
            data = tables.read_csv_dir(args[0]) if command == "import-csv" else tables.read_sheets(_spreadsheet(settings))
            problems = tables.import_tables(storage.connect(settings.db_path), data)
            print(f"Imported {', '.join(data) or 'nothing'}")
            print("\n".join(problems) if problems else "No problems found.")
        elif command in ("export-csv", "export-sheets"):
            data = tables.export_tables(storage.connect(settings.db_path))
            if command == "export-csv":
                tables.write_csv_dir(data, args[0])
            else:
                tables.write_sheets(data, _spreadsheet(settings))
            print(f"Exported {', '.join(data)}")
        else:
            print(f"Unknown command {command!r}.\n{__doc__}")
            return 2
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1
    return 0


def _spreadsheet(settings):
    if not (settings.google_credentials_file and settings.google_spreadsheet):
        raise ValueError("Set GOOGLE_CREDENTIALS_FILE and GOOGLE_SPREADSHEET to use Google Sheets.")
    return tables.open_spreadsheet(settings.google_credentials_file, settings.google_spreadsheet)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
