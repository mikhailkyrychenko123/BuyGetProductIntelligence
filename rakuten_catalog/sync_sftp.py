"""Fetch full Rakuten Product Catalog snapshots using a configured OpenSSH host."""

import argparse
import json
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


def sync(host, remote_dir, sid, database):
    with tempfile.TemporaryDirectory(prefix="buyget-rakuten-") as temporary:
        cd = f'cd "{remote_dir}"\n'
        listing = sftp(host, cd + "ls -1\n", temporary)
        pattern = re.compile(rf"[0-9]+_{sid}_mp\.txt(?:\.gz)?")
        names = sorted({line.strip() for line in listing.splitlines() if pattern.fullmatch(line.strip())},
                       key=lambda name: (name.removesuffix(".gz"), not name.endswith(".gz")))
        if not names:
            raise ValueError("No full Product Catalog feeds found for the configured SID.")
        results = []
        with closing(sqlite3.connect(database, timeout=30)) as db:
            with db:
                init_catalog(db)
            for name in names:
                try:
                    sftp(host, cd + f'get "{name}"\n', temporary)
                    with db:
                        mid, count = import_text_feed(db, Path(temporary) / name, skip_current=True)
                    results.append({"feed": name, "merchant": mid, "status": "unchanged" if count is None else "imported",
                                    "products": count})
                except (subprocess.SubprocessError, OSError, EOFError, ValueError, sqlite3.Error) as error:
                    results.append({"feed": name, "status": "failed", "error": str(error)})
                finally:
                    (Path(temporary) / name).unlink(missing_ok=True)
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="rakuten-catalog", help="OpenSSH host alias")
    parser.add_argument("--remote-dir", default=".")
    parser.add_argument("--sid", required=True)
    parser.add_argument("--db", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.host):
        parser.error("Use an OpenSSH host alias")
    if not re.fullmatch(r"[A-Za-z0-9_./ -]+", args.remote_dir):
        parser.error("Invalid remote directory")
    if not re.fullmatch(r"[0-9]+", args.sid) or not args.db.is_file():
        parser.error("Provide a numeric SID and an existing catalog database")
    try:
        results = sync(args.host, args.remote_dir, args.sid, args.db)
    except (subprocess.SubprocessError, OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"SFTP sync failed: {error}\n")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return int(any(item["status"] == "failed" for item in results))


if __name__ == "__main__":
    raise SystemExit(main())
