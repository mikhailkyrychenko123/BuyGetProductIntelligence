"""Fetch full Rakuten Product Catalog snapshots using SFTP or password-based FTP."""

import argparse
import ftplib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from catalog import import_text_feed, init_catalog


def sftp(host, commands, directory):
    return subprocess.run(
        ["sftp", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=15",
         "-b", "-", host],
        cwd=directory, input=commands, encoding="utf-8", capture_output=True,
        timeout=1800, check=True,
    ).stdout


def ftp_transfer(host, remote_dir, destination=None):
    with ftplib.FTP(host, timeout=90) as client:
        client.login(os.environ["BUYGET_RAKUTEN_FTP_USER"], os.environ["BUYGET_RAKUTEN_FTP_PASSWORD"])
        client.cwd(remote_dir)
        if destination is None:
            return client.nlst()
        with destination.open("wb") as output:
            client.retrbinary(f"RETR {destination.name}", output.write)


def sync(host, remote_dir, sid, database, merchant=None, check_only=False):
    with tempfile.TemporaryDirectory(prefix="buyget-rakuten-") as temporary:
        cd = f'cd "{remote_dir}"\n'
        use_ftp = bool(os.environ.get("BUYGET_RAKUTEN_FTP_USER"))
        listing = ftp_transfer(host, remote_dir) if use_ftp else sftp(host, cd + "ls -1\n", temporary).splitlines()
        pattern = re.compile(rf"[0-9]+_{sid}_mp\.txt(?:\.gz)?")
        names = sorted({line.strip() for line in listing if pattern.fullmatch(line.strip())},
                       key=lambda name: (name.removesuffix(".gz"), not name.endswith(".gz")))
        if merchant:
            names = [name for name in names if name.split("_", 1)[0] == merchant]
        if not names:
            raise ValueError("No full Product Catalog feeds found for the configured SID.")
        if check_only:
            return [{"feed": name, "status": "available"} for name in names]
        results = []
        with closing(sqlite3.connect(database, timeout=30)) as db:
            with db:
                init_catalog(db)
                db.execute("""CREATE TABLE IF NOT EXISTS rakuten_sync_results (
                    feed TEXT PRIMARY KEY, merchant TEXT NOT NULL, status TEXT NOT NULL,
                    checked_at TEXT NOT NULL, detail TEXT NOT NULL)""")
            for name in names:
                mid = name.split("_", 1)[0]
                try:
                    if use_ftp:
                        ftp_transfer(host, remote_dir, Path(temporary) / name)
                    else:
                        sftp(host, cd + f'get "{name}"\n', temporary)
                    with db:
                        mid, count = import_text_feed(db, Path(temporary) / name, skip_current=True)
                    results.append({"feed": name, "merchant": mid, "status": "unchanged" if count is None else "imported",
                                    "products": count})
                except (subprocess.SubprocessError, OSError, EOFError, ValueError, sqlite3.Error, ftplib.Error) as error:
                    detail = ("Download failed" if isinstance(error, (subprocess.SubprocessError, ftplib.Error, OSError))
                              else "Catalog database update failed" if isinstance(error, sqlite3.Error) else "Feed validation failed")
                    results.append({"feed": name, "merchant": mid, "status": "failed", "error": detail})
                finally:
                    (Path(temporary) / name).unlink(missing_ok=True)
                with db:
                    db.execute("""INSERT OR REPLACE INTO rakuten_sync_results
                        VALUES (?,?,?,datetime('now'),?)""",
                        (name, mid, results[-1]["status"], results[-1].get("error", "")))
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="rakuten-catalog", help="OpenSSH host alias")
    parser.add_argument("--remote-dir", default=".")
    parser.add_argument("--sid", required=True)
    parser.add_argument("--merchant", help="Only import this Rakuten MID")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.host):
        parser.error("Use an OpenSSH host alias")
    if not re.fullmatch(r"[A-Za-z0-9_./ -]+", args.remote_dir):
        parser.error("Invalid remote directory")
    if not re.fullmatch(r"[0-9]+", args.sid) or not args.db.is_file():
        parser.error("Provide a numeric SID and an existing catalog database")
    if args.merchant and not re.fullmatch(r"[0-9]{1,20}", args.merchant):
        parser.error("Provide a numeric Rakuten merchant ID")
    try:
        results = sync(args.host, args.remote_dir, args.sid, args.db, args.merchant, args.check_only)
    except (subprocess.SubprocessError, OSError, ValueError, sqlite3.Error, ftplib.Error) as error:
        parser.exit(1, f"SFTP sync failed: {error}\n")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return int(any(item["status"] == "failed" for item in results))


if __name__ == "__main__":
    raise SystemExit(main())
