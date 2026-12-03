"""Runs one operator-requested Rakuten refresh against the same local catalog."""

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path


class PartnerRefresh:
    def __init__(self, database):
        self.database = database
        self.script = Path(__file__).resolve().parent.parent / "rakuten_catalog/server.py"
        self.lock = threading.Lock()
        self.state = {"status": "idle"}

    def status(self):
        with self.lock:
            return {**self.state, "available": self.script.is_file(), "sftp_configured": self.sftp_configured()}

    def sftp_configured(self):
        return bool(re.fullmatch(r"[0-9]+", os.environ.get("BUYGET_RAKUTEN_SFTP_SID", ""))
                    and self.script.with_name("sync_sftp.py").is_file())

    def start(self, action, mid, token):
        if not isinstance(action, str) or action not in ("partnerships", "products", "creatives", "sftp"):
            raise ValueError("Choose a Rakuten data source")
        if action == "sftp" and not self.sftp_configured():
            raise ValueError("Configure Rakuten SFTP and its SID on the server first")
        if action == "sftp" and mid is not None and mid != "" and (
            not isinstance(mid, str) or not re.fullmatch(r"[0-9]{1,20}", mid)
        ):
            raise ValueError("Choose a valid Rakuten advertiser")
        if action in ("products", "creatives") and (not isinstance(mid, str) or not re.fullmatch(r"[0-9]{1,20}", mid)):
            raise ValueError("Choose an active Rakuten advertiser")
        if action != "sftp" and (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{10,4096}", token)):
            raise ValueError("Enter a Rakuten Bearer token for the BuyGet channel")
        if not self.script.is_file():
            raise ValueError("The Rakuten catalog worker is unavailable on this server")
        with self.lock:
            if self.state["status"] == "running":
                return False
            self.state = {"status": "running", "action": action, "mid": mid or "" if action != "partnerships" else "",
                          "started_at": int(time.time())}
            threading.Thread(target=self.run, args=(action, self.state["mid"], token), daemon=True).start()
        return True

    def run(self, action, mid, token):
        environment = os.environ.copy()
        environment.pop("BUYGET_ADMIN_TOKEN", None)
        environment["RAKUTEN_CATALOG_DB"] = str(self.database.resolve())
        try:
            if action == "sftp":
                command = [sys.executable, "-B", str(self.script.with_name("sync_sftp.py")),
                           "--sid", environment["BUYGET_RAKUTEN_SFTP_SID"], "--db", str(self.database.resolve()),
                           "--host", environment.get("BUYGET_RAKUTEN_SFTP_HOST", "rakuten-catalog"),
                           "--remote-dir", environment.get("BUYGET_RAKUTEN_SFTP_DIR", ".")]
                if mid:
                    command.extend(("--merchant", mid))
                response = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=environment, timeout=7200)
                feeds = json.loads(response.stdout)
                status = {"status": "partial" if response.returncode else "complete",
                          "count": sum(feed["status"] == "imported" for feed in feeds),
                          "feeds": [{key: feed.get(key) for key in ("feed", "status", "products", "error")} for feed in feeds]}
            else:
                response = subprocess.run([sys.executable, "-B", str(self.script), "operator-refresh"],
                                      input=json.dumps({"action": action, "mid": mid, "token": token}),
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                      check=True, env=environment, timeout=900)
                result = json.loads(response.stdout)
                status = {"status": "complete" if result["complete"] else "partial", "count": result["count"]}
                if "pages" in result:
                    status["pages"] = result["pages"]
                for key in ("total", "feed_count", "added", "removed"):
                    if key in result:
                        status[key] = result[key]
        except subprocess.TimeoutExpired:
            status = {"status": "error", "error": "Rakuten refresh timed out. The full catalog snapshot remains available."}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            message = ("Check the SFTP host alias, host key, login, remote directory, SID and catalog write permissions."
                       if action == "sftp" else "Check the BuyGet channel token, partner access and catalog write permissions.")
            status = {"status": "error", "error": "Refresh failed. " + message}
        with self.lock:
            self.state.update(status, finished_at=int(time.time()))
