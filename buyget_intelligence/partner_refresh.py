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
            return {**self.state, "available": self.script.is_file()}

    def start(self, action, mid, token):
        if not isinstance(action, str) or action not in ("partnerships", "products", "creatives"):
            raise ValueError("Choose a Rakuten data source")
        if action != "partnerships" and (not isinstance(mid, str) or not re.fullmatch(r"[0-9]{1,20}", mid)):
            raise ValueError("Choose an active Rakuten advertiser")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{10,4096}", token):
            raise ValueError("Enter a Rakuten Bearer token for the BuyGet channel")
        if not self.script.is_file():
            raise ValueError("The Rakuten catalog worker is unavailable on this server")
        with self.lock:
            if self.state["status"] == "running":
                return False
            self.state = {"status": "running", "action": action, "mid": mid if action != "partnerships" else "",
                          "started_at": int(time.time())}
            threading.Thread(target=self.run, args=(action, self.state["mid"], token), daemon=True).start()
        return True

    def run(self, action, mid, token):
        environment = os.environ.copy()
        environment.pop("BUYGET_ADMIN_TOKEN", None)
        environment["RAKUTEN_CATALOG_DB"] = str(self.database.resolve())
        try:
            response = subprocess.run([sys.executable, "-B", str(self.script), "operator-refresh"],
                                      input=json.dumps({"action": action, "mid": mid, "token": token}),
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                      check=True, env=environment, timeout=900)
            result = json.loads(response.stdout)
            status = {"status": "complete" if result["complete"] else "partial", "count": result["count"]}
            if "pages" in result:
                status["pages"] = result["pages"]
        except subprocess.TimeoutExpired:
            status = {"status": "error", "error": "Rakuten refresh timed out. The full catalog snapshot remains available."}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            status = {"status": "error", "error": "Refresh failed. Check the BuyGet channel token, partner access and catalog write permissions."}
        with self.lock:
            self.state.update(status, finished_at=int(time.time()))
