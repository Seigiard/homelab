import datetime as dt
import runpy
import sqlite3
import sys

watch = runpy.run_path(sys.argv[1])
now = dt.datetime(2026, 12, 22, 5, 0, tzinfo=dt.UTC)
db = sqlite3.connect(":memory:")
db.executescript("""
CREATE TABLE operation_groups (ogid INTEGER, plan_id TEXT, repo_id TEXT);
CREATE TABLE operations (id INTEGER, ogid INTEGER, status INTEGER, start_time_ms INTEGER, snapshot_id TEXT);
""")
for i, plan in enumerate(["Dropbox", "FtpBackup", "Vaults-Dropbox", "Vaults-FtpBackup"]):
    db.execute("INSERT INTO operation_groups VALUES (?,?,?)", (i, plan, "repo"))
    db.execute(
        "INSERT INTO operations VALUES (?,?,?,?,?)", (i, i, 3, (now.timestamp() - 5400) * 1000, "abcd")
    )
operations = watch["operations"]
assert not operations(db, now)
db.execute("UPDATE operations SET snapshot_id='' WHERE id=2")
db.execute("UPDATE operations SET status=4 WHERE id=1")
assert len(operations(db, now - dt.timedelta(minutes=1))) == 1
alerts = operations(db, now)
assert any("ошибка" in text and "FtpBackup" in text for text in alerts.values())
assert any("Vaults-Dropbox" in text for text in alerts.values())
assert not watch["quota"](2147483648)
alerts.update(watch["quota"](2147483647))
sent = []
state = {}
for _ in range(2):
    watch["deliver"](alerts, state, now, sent.append)
assert len(sent) == 1 and "ГиБ" in sent[0]
watch["deliver"]({}, state, now, sent.append)
watch["deliver"](alerts, state, now, sent.append)
assert len(sent) == 2
state = {}
try:
    watch["deliver"](alerts, state, now, lambda _: sys.exit(1))
except SystemExit:
    pass
watch["deliver"](alerts, state, now, sent.append)
assert len(sent) == 3
print("PASS Backrest errors, missed backups, quota, deduplication and delivery retry")
