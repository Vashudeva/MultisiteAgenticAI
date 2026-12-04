"""Keeps the website connectors of all enabled sites running (command: msai web).

- starts Ollama if it is not already running (the existing installation named in msai.toml [ollama],
  used read-only; its log and home folder are kept in <MSAI_ROOT>/work);
- starts one connector per site listed in msai.toml [sites] enabled, and restarts it if it stops;
- every few minutes fetches the GitHub repository and pulls new commits (fast-forward only,
  never over local, uncommitted edits);
- restarts a site's connector when its settings or named structures change, all connectors when
  the code changes, and itself when its own code changes.
Stop with Ctrl+C.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from .config import PROJECT_DIR, available_sites, msai_root, shared, site_settings
from .web import log

EXIT_RESTART_SELF = 75          # msai.cmd starts the supervisor again on this code
SELF_FILES = {"supervisor.py", "config.py", "__main__.py", "web.py"}


def enabled_sites() -> list[str]:
    wanted = shared().get("sites", {}).get("enabled") or available_sites()
    out = [s for s in wanted if s in available_sites()]
    for s in wanted:
        if s not in out:
            log(f"msai.toml lists site '{s}', but sites/{s}/settings.toml does not exist; skipped.")
    return out


def _site_files(site: str) -> list[Path]:
    folder = PROJECT_DIR / "sites" / site
    return [folder / "settings.toml", *folder.glob("*.geojson")]


def _watched() -> dict:
    files = list((PROJECT_DIR / "msai_agent").glob("*.py")) + [PROJECT_DIR / "msai.toml"]
    for site in available_sites():
        files += _site_files(site)
    return {f: f.stat().st_mtime_ns for f in files if f.is_file()}


def _llm_url() -> str:
    return shared().get("llm", {}).get("base_url", "http://127.0.0.1:11434/v1").rstrip("/")


def _ollama_up() -> bool:
    try:
        with urllib.request.urlopen(_llm_url() + "/models", timeout=3):
            return True
    except Exception:                                   # noqa: BLE001
        return False


def _start_ollama():
    o = shared().get("ollama", {})
    exe = o.get("exe", "")
    if not exe or not os.path.isfile(exe):
        log(f"Ollama is not running and [ollama] exe was not found ({exe}). Start it yourself.")
        return None
    work = msai_root() / "work"
    home = work / "ollama-home"
    home.mkdir(parents=True, exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NOPRUNE": "1", "USERPROFILE": str(home),
                "HOME": str(home), "TEMP": str(work / "tmp"), "TMP": str(work / "tmp")})
    if o.get("models"):
        env["OLLAMA_MODELS"] = o["models"]
    (work / "web").mkdir(parents=True, exist_ok=True)
    out = open(work / "web" / "ollama.log", "a", encoding="utf-8")
    proc = subprocess.Popen([exe, "serve"], env=env, stdout=out, stderr=subprocess.STDOUT, cwd=str(work))
    for _ in range(30):
        if _ollama_up():
            log("Ollama started.")
            return proc
        time.sleep(1)
    log("Ollama was started but does not answer yet; see work\\web\\ollama.log.")
    return proc


def _git(*args, timeout=120) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    return subprocess.run(["git", "-C", str(PROJECT_DIR), *args], capture_output=True, text=True,
                          timeout=timeout, env=env)


def _pull_updates() -> None:
    if not shutil.which("git") or not (PROJECT_DIR / ".git").exists():
        return
    fetch = _git("fetch", "--quiet", "origin")
    if fetch.returncode != 0:
        log(f"GitHub check failed: {(fetch.stderr or fetch.stdout).strip()[:200]}")
        return
    counts = _git("rev-list", "--left-right", "--count", "HEAD...@{u}")
    if counts.returncode != 0:
        return
    ahead, behind = (int(x) for x in counts.stdout.split())
    if behind == 0:
        return
    if _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        log(f"GitHub has {behind} new commit(s), but this server has unsaved local edits to tracked files. "
            "Commit and push them (or discard them) so the update can be pulled.")
        return
    pull = _git("pull", "--ff-only", "--quiet")
    if pull.returncode == 0:
        log(f"Pulled {behind} update(s) from GitHub: {_git('log', '-1', '--format=%s').stdout.strip()}")
    else:
        log(f"Pull failed: {(pull.stderr or pull.stdout).strip()[:200]}")


def _busy(site: str) -> Path:
    return site_settings(site).work_root / "web" / "busy.flag"


def _wait_idle(sites: list[str], limit_s: int = 600) -> None:
    """Let questions that are being answered finish before a restart (at most limit_s)."""
    start = time.time()
    while any(_busy(s).is_file() for s in sites) and time.time() - start < limit_s:
        time.sleep(5)


class Worker:
    def __init__(self, site: str):
        self.site, self.proc, self.started, self.failures = site, None, 0.0, 0

    def start(self):
        log(f"Starting the website connector for '{self.site}'.")
        env = dict(os.environ, MSAI_SITE=self.site)
        self.proc = subprocess.Popen([sys.executable, "-m", "msai_agent", "web-worker"], cwd=str(PROJECT_DIR), env=env)
        self.started = time.time()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def check(self):
        code = self.proc.poll() if self.proc else 0
        if code is None:
            return
        if code == 3:
            log(f"Connector '{self.site}' asked for a restart (products changed).")
        else:
            self.failures = 1 if time.time() - self.started > 600 else self.failures + 1
            wait = min(300, 20 * self.failures)
            log(f"Connector '{self.site}' stopped (code {code}); restarting in {wait} s.")
            time.sleep(wait)
        self.start()


def main() -> int:
    c = shared().get("web", {})
    git_every = 60 * float(c.get("git_check_minutes", 5))
    sites = enabled_sites()
    if not sites:
        log("No site enabled in msai.toml [sites] enabled.")
        return 1
    ollama = None if _ollama_up() else _start_ollama()
    workers = {s: Worker(s) for s in sites}
    for w in workers.values():
        w.start()
        time.sleep(2)
    watched, last_git, keep_ollama = _watched(), 0.0, False
    log(f"Supervisor running for {', '.join(sites)}. Ctrl+C stops everything.")
    try:
        while True:
            time.sleep(10)
            if git_every > 0 and time.time() - last_git > git_every:
                last_git = time.time()
                _pull_updates()
            now = _watched()
            if now != watched:
                changed = {f for f in set(now) | set(watched) if now.get(f) != watched.get(f)}
                names = {f.name for f in changed}
                log(f"Files changed ({', '.join(sorted(names))}): restarting.")
                code = any(f.parent.name == "msai_agent" or f.name == "msai.toml" for f in changed)
                if code and names & SELF_FILES:
                    _wait_idle(sites)
                    keep_ollama = True
                    return EXIT_RESTART_SELF
                affected = sites if code else [s for s in sites if any(f.parent.name == s for f in changed)]
                _wait_idle(affected)
                for s in affected:
                    workers[s].stop()
                    workers[s].failures = 0
                    workers[s].start()
                watched = now
                continue
            for w in workers.values():
                w.check()
            if ollama is not None and ollama.poll() is not None and not _ollama_up():
                log("Ollama stopped; starting it again.")
                ollama = _start_ollama()
    except KeyboardInterrupt:
        log("Stopping.")
        return 0
    finally:
        for w in workers.values():
            w.stop()
        if not keep_ollama and ollama is not None and ollama.poll() is None:
            ollama.terminate()
