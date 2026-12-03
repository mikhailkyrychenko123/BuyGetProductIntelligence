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

    def start(self, action, mid, token, ftp=None):
        if not isinstance(action, str) or action not in ("partnerships", "products", "creatives", "sftp", "ftp-check"):
            raise ValueError("Choose a Rakuten data source")
        is_transfer = action in ("sftp", "ftp-check")
        if is_transfer and ftp:
            if not isinstance(ftp, dict) or any(not isinstance(ftp.get(key), str) for key in ("sid", "user", "password")):
                raise ValueError("Enter the Rakuten SID, FTP username and password.")
            if not re.fullmatch(r"[0-9]{1,20}", ftp["sid"]) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", ftp["user"]) or not re.fullmatch(r"[^\x00-\x1f\x7f]{1,512}", ftp["password"]):
                raise ValueError("Check the Rakuten SID, FTP username and password.")
            shared_sid = os.environ.get("BUYGET_RAKUTEN_SFTP_SID")
            if shared_sid and ftp["sid"] != shared_sid:
                raise ValueError("Use the configured shared BuyGet SID for this catalog.")
        if is_transfer and not ftp and not self.sftp_configured():
            raise ValueError("Configure Rakuten SFTP and its SID on the server first")
        if action == "sftp" and mid is not None and mid != "" and (
            not isinstance(mid, str) or not re.fullmatch(r"[0-9]{1,20}", mid)
        ):
            raise ValueError("Choose a valid Rakuten advertiser")
        if action in ("products", "creatives") and (not isinstance(mid, str) or not re.fullmatch(r"[0-9]{1,20}", mid)):
            raise ValueError("Choose an active Rakuten advertiser")
        if not is_transfer and (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{10,4096}", token)):
            raise ValueError("Enter a Rakuten Bearer token for the BuyGet channel")
        if not self.script.is_file():
            raise ValueError("The Rakuten catalog worker is unavailable on this server")
        with self.lock:
            if self.state["status"] == "running":
                return False
            self.state = {"status": "running", "action": action, "mid": mid or "" if action != "partnerships" else "",
                          "started_at": int(time.time())}
            threading.Thread(target=self.run, args=(action, self.state["mid"], token, ftp), daemon=True).start()
        return True

    def run(self, action, mid, token, ftp=None):
        environment = os.environ.copy()
        environment.pop("BUYGET_ADMIN_TOKEN", None)
        environment["RAKUTEN_CATALOG_DB"] = str(self.database.resolve())
        try:
            if action in ("sftp", "ftp-check"):
                if ftp:
                    environment.update(BUYGET_RAKUTEN_SFTP_SID=ftp["sid"],
                                       BUYGET_RAKUTEN_SFTP_HOST="aftp.linksynergy.com",
                                       BUYGET_RAKUTEN_FTP_USER=ftp["user"],
                                       BUYGET_RAKUTEN_FTP_PASSWORD=ftp["password"])
                command = [sys.executable, "-B", str(self.script.with_name("sync_sftp.py")),
                           "--sid", environment["BUYGET_RAKUTEN_SFTP_SID"], "--db", str(self.database.resolve()),
                           "--host", environment.get("BUYGET_RAKUTEN_SFTP_HOST", "rakuten-catalog"),
                           "--remote-dir", environment.get("BUYGET_RAKUTEN_SFTP_DIR", ".")]
                if mid:
                    command.extend(("--merchant", mid))
                if action == "ftp-check":
                    command.append("--check-only")
                response = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=environment, timeout=7200)
                feeds = json.loads(response.stdout)
                status = {"status": "partial" if response.returncode else "complete",
                          "count": sum(feed["status"] in ("imported", "available") for feed in feeds),
                          "feeds": [{key: feed.get(key) for key in ("feed", "status", "products", "error")} for feed in feeds]}
            else:
                response = subprocess.run([sys.executable, "-B", str(self.script), "operator-refresh"],
                                      input=json.dumps({"action": action, "mid": mid, "token": token}),
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                      check=True, env=environment, timeout=900)
                result = json.loads(response.stdout)
                api_errors = {
                    "rakuten_unauthorized": "Rakuten Product Search returned HTTP 401. Paste a fresh Rakuten API access token for the BuyGet publisher channel.",
                    "rakuten_forbidden": "Rakuten Product Search returned HTTP 403. Check that the BuyGet channel has access to Product Search for this advertiser.",
                }
                if result.get("error_code") in api_errors:
                    with self.lock:
                        self.state.update(status="error", error=api_errors[result["error_code"]],
                                          finished_at=int(time.time()))
                    return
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
                       if action in ("sftp", "ftp-check") else "Check the BuyGet channel token, partner access and catalog write permissions.")
            status = {"status": "error", "error": "Refresh failed. " + message}
        with self.lock:
            self.state.update(status, finished_at=int(time.time()))
