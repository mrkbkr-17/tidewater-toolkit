"""Amazon RDS's facts, as an example of what a tool hands in, and to hold the setup file against the one RDS made by itself
(rds-files.json, made by its own code before the shared one; rds-permissions.json is its permission file)."""

import json
from pathlib import Path

from tidewater_toolkit.setup import MANAGE, OPERATE, VIEW, Facts, Level, Made, count, how_many

HERE = Path(__file__).parent
RULES = json.loads((HERE / "rds-permissions.json").read_text(encoding="utf-8"))
SEES = "It sees each database’s address and main user name, never a password."
STOPS = "The role can start and stop every database in this account and region, also one your app needs right now."


def look(aws, connection, out_of_time):
    ask = aws.client("rds", connection.region).describe_db_instances
    n, more = count(ask, "DBInstances", out_of_time, sent="Marker", got="Marker", MaxRecords=100)
    return how_many(n, more, "database", "databases", connection.region)


FACTS = Facts(
    id="rds", name="Amazon RDS", short="RDS", things="databases",
    shows="See every database, whether it is backed up, how fast its disk fills and what it costs a month.",
    can=(("See every database", "How busy it is, how full, and what it costs a month."),),
    cannot=(("See what is in your databases", "Not at any level. It never signs in to one."),),
    monthly="Under $1 for 20 databases",
    made=(Made("AWS charges a month", "Under $1 for reading 20 databases every hour"),),
    stays="Your databases and their backups stay, also those Tidewater made, and go on costing money until you delete them.",
    region_question="Which region are your databases in?",
    region_lead="Tidewater sees the databases of that region only, and AWS keeps the setup there.",
    levels=(
        Level("look", VIEW, "It sees your databases and what they cost. It can’t change anything.",
              f"The role can only look. {SEES}", tuple(RULES["look"])),
        Level("start-stop-backup", OPERATE, "Everything in “View”, and it starts, stops and backs up databases.",
              f"{STOPS} {SEES}", tuple(RULES["start_stop_backup_adds"])),
        Level("everything", MANAGE, "Everything in “Operate”, and it changes settings and restores backups.",
              f"{STOPS} AWS has one permission for all changes. {SEES}", tuple(RULES["everything_adds"]))),
    suggested="start-stop-backup",
    test_calls={"rds": ("DescribeDBInstances",)}, look=look, sees="Sees your databases", not_seen="Could not read your databases",
    ready=True)
