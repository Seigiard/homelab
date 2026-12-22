#!/usr/bin/python3
"""Check the local Backrest operation log and Dropbox quota from cron."""

import argparse
import datetime as dt
import fcntl
import json
import os
import sqlite3
import subprocess
import syslog
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path("/opt/homelab/appdata/backrest/data/oplog.sqlite")
STATE = Path.home() / ".local/state/homelab-backrest-alerts"
PLANS = {"Dropbox", "FtpBackup", "Vaults-Dropbox", "Vaults-FtpBackup"}
WEBHOOK = "http://127.0.0.1:8123/api/webhook/homelab-container-drift"
GIB = 1024**3
# Backrest v1.15.1, proto/v1/operations.proto, OperationStatus.
ISSUES = {4: "ошибка", 5: "отмена системой", 6: "отмена пользователем", 7: "предупреждение"}


def operations(db, now):
    alerts = {}
    seen = set()
    start = now.replace(hour=3, minute=0, second=0, microsecond=0)
    rows = db.execute(
        """SELECT id, plan_id, repo_id, status, start_time_ms, snapshot_id
           FROM operations JOIN operation_groups USING (ogid)
           WHERE start_time_ms BETWEEN ? AND ? ORDER BY id""",
        (int((now.timestamp() - 86400) * 1000), int(now.timestamp() * 1000)),
    )
    for oid, plan, repo, status, timestamp, snapshot in rows:
        if status in ISSUES:
            label = plan if plan in PLANS else repo or "система"
            alerts[f"op-{oid}-{status}"] = f"{label} · {ISSUES[status]}, операция {oid}."
        if status == 3 and snapshot and timestamp >= start.timestamp() * 1000:
            seen.add(plan)
    if now.hour >= 5:
        for plan in sorted(PLANS - seen):
            alerts[f"missing-{plan}-{now.date()}"] = f"{plan} · нет успешной ночной копии к 05:00."
    return alerts


def quota(free):
    if type(free) is not int or free < 0:
        raise ValueError("Invalid Dropbox quota")
    if free < 2 * GIB:
        return {"low": f"Dropbox · осталось {free / GIB:.2f} ГиБ из доступной квоты. Порог 2 ГиБ."}
    return {}


def command(*args):
    return subprocess.check_output(args, timeout=60, stderr=subprocess.DEVNULL, text=True)


def notify(message):
    body = json.dumps(
        {"container": "Backrest", "event": "backup", "message": message}, ensure_ascii=False
    )
    command("curl", "-fsS", "--max-time", "15", "-o", "/dev/null", "--json", body, WEBHOOK)


def check(now, state):
    alerts = {}
    try:
        if command("docker", "inspect", "-f", "{{.State.Running}}", "backrest").strip() != "true":
            alerts["offline"] = "Контейнер Backrest остановлен."
    except (OSError, subprocess.SubprocessError):
        alerts["offline"] = "Не удалось проверить контейнер Backrest."
    try:
        with sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True) as db:
            alerts.update(operations(db, now))
    except sqlite3.Error:
        alerts["database"] = "Не удалось прочитать журнал операций Backrest."
    if now.timestamp() - state.get("checked", 0) >= 3600 or now.timestamp() < state.get("checked", 0):
        try:
            free = json.loads(
                command("docker", "exec", "backrest", "rclone", "about", "dropbox:", "--json")
            )["free"]
            quota(free)
            state.update(checked=now.timestamp(), free=free)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
            alerts["quota"] = "Не удалось проверить свободное место в Dropbox."
    if "free" in state and "quota" not in alerts:
        alerts.update(quota(state["free"]))
    return alerts


def deliver(alerts, state, now, send):
    sent = state.get("sent", {})
    fresh = {key: msg for key, msg in alerts.items() if now.timestamp() - sent.get(key, 0) >= 86400}
    if fresh:
        lines = list(fresh.values())
        if len(lines) > 6:
            lines = lines[:6] + [f"Ещё событий: {len(lines) - 6}. Проверьте журнал Backrest."]
        send("\n".join(lines))
        sent.update(dict.fromkeys(fresh, now.timestamp()))
    state["sent"] = {key: sent[key] for key in alerts}


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--test-notification", action="store_true")
    modes.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.test_notification:
        notify("Тест оповещений Backrest. Проверка канала, действий не требуется.")
        return
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = STATE / "state.json"
        state = json.loads(path.read_text()) if args.run and path.exists() else {}
        now = dt.datetime.now(ZoneInfo("Europe/Bratislava"))
        alerts = check(now, state)
        summary = f"alerts={len(alerts)} dropbox_free_bytes={state.get('free', 'unknown')}"
        if args.check:
            print(summary, *alerts.values(), sep="\n")
            return
        deliver(alerts, state, now, notify)
        tmp = STATE / "state.tmp"
        tmp.write_text(json.dumps(state))
        tmp.replace(path)
        syslog.syslog(summary)


if __name__ == "__main__":
    syslog.openlog("homelab-backrest-alerts")
    try:
        main()
    except Exception as exc:
        syslog.syslog(syslog.LOG_ERR, f"Check or notification failed: {type(exc).__name__}")
        raise
