"""
Mod repo client: lists mods from git-hosted mod repos, and installs/updates/uninstalls them.

A repo is any public git repo with an `irrsdk_repo.json` at its root - see
https://github.com/nameonascreen/Default-IRRSDK-Repo for the format.

Repos can be given as:
- `owner/repo` or `owner/repo@branch` (GitHub, defaults to the `main` branch)
- `https://github.com/owner/repo` (optionally `/tree/<branch>`)
- a direct `https://...` URL to an `irrsdk_repo.json`
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import ssl
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from mods_base import MODS_DIR, SETTINGS_DIR, get_ordered_mod_list
from unrealsdk import logging

if TYPE_CHECKING:
    from collections.abc import Callable

    from mods_base import Mod

DEFAULT_REPOS: tuple[str, ...] = ("nameonascreen/Default-IRRSDK-Repo",)
INDEX_FILE_NAME = "irrsdk_repo.json"
SUPPORTED_FORMAT = 1
REPOS_SETTINGS_FILE = SETTINGS_DIR / "mod_repos.json"
BACKUP_DIR = MODS_DIR / ".backup"

USER_AGENT = "IRRSDK-ModManager"
TIMEOUT = 15

RE_GITHUB_SHORT = re.compile(r"^(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)(?:@(?P<branch>[\w./-]+))?$")
RE_GITHUB_URL = re.compile(
    r"^https?://github\.com/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?"
    r"(?:/tree/(?P<branch>[\w./-]+))?/?$",
)


# region Data


@dataclass
class RepoMod:
    """A mod listed in a repo."""

    repo: Repo
    id: str
    name: str
    version: str
    author: str
    description: str
    download_url: str
    sha256: str | None
    size: int | None
    replaces: list[str] = field(default_factory=list[str])

    @property
    def installed_version(self) -> str | None:
        """The installed version of this mod, or None if not installed."""
        return get_installed_version(self.id)

    @property
    def is_installed(self) -> bool:
        return is_installed(self.id)

    @property
    def has_update(self) -> bool:
        installed = self.installed_version
        if installed is None:
            return False
        return version_tuple(self.version) > version_tuple(installed)


@dataclass
class Repo:
    """A mod repo."""

    spec: str
    index_url: str
    is_default: bool
    name: str = ""
    description: str = ""
    mods: list[RepoMod] = field(default_factory=list[RepoMod])
    error: str | None = None
    loaded: bool = False

    @property
    def display_name(self) -> str:
        return self.name or self.spec


# endregion
# region Repo list


def github_parts(spec: str) -> tuple[str, str, str] | None:
    """Gets (owner, repo, branch) if the spec is a GitHub repo."""
    spec = spec.strip()
    if (match := RE_GITHUB_SHORT.match(spec)) or (match := RE_GITHUB_URL.match(spec)):
        return match.group("owner"), match.group("repo"), match.group("branch") or "main"
    return None


def resolve_index_url(spec: str) -> str:
    """
    Gets the URL to download a repo's index from, for a refresh. Blocking.

    GitHub's raw file CDN caches each file for several minutes, so straight after a push the index
    and the mod files it lists can come from different versions (and fail their checksums). For
    GitHub repos, look up the commit the branch is on and read everything from that commit -
    files at a fixed commit never change. Mod downloads are relative to the index, so they get
    pinned too.
    """
    parts = github_parts(spec)
    if parts is None:
        return index_url_for(spec)
    owner, repo, branch = parts
    try:
        sha = (
            http_get(
                f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}",
                accept="application/vnd.github.sha",
            )
            .decode("ascii")
            .strip()
        )
        if re.fullmatch(r"[0-9a-f]{40}", sha):
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{sha}/{INDEX_FILE_NAME}"
        logging.dev_warning(f"[Mod Repos] Unexpected commit lookup result for {spec}: {sha[:80]}")
    except (URLError, OSError, UnicodeDecodeError) as ex:
        # e.g. API rate limiting - the branch URL still works, it might just be a little stale
        logging.dev_warning(f"[Mod Repos] Couldn't look up the latest commit of {spec}: {ex}")
    return index_url_for(spec)


def index_url_for(spec: str) -> str:
    """
    Converts a repo spec into the URL of its index file.

    Args:
        spec: The repo spec, see the module docstring.
    Returns:
        The index URL.
    """
    spec = spec.strip()
    if (match := RE_GITHUB_SHORT.match(spec)) or (match := RE_GITHUB_URL.match(spec)):
        branch = match.group("branch") or "main"
        return (
            f"https://raw.githubusercontent.com/{match.group('owner')}/{match.group('repo')}"
            f"/{branch}/{INDEX_FILE_NAME}"
        )
    if spec.startswith(("https://", "http://")):
        if spec.endswith(".json"):
            return spec
        return spec.rstrip("/") + "/" + INDEX_FILE_NAME
    raise ValueError(f"Not a valid repo: '{spec}'. Use owner/repo or a URL.")


def load_user_repos() -> list[str]:
    """Loads the list of user-added repos."""
    try:
        data = json.loads(REPOS_SETTINGS_FILE.read_text(encoding="utf-8"))
        return [str(r) for r in data.get("repos", [])]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def save_user_repos(repos: list[str]) -> None:
    """Saves the list of user-added repos."""
    REPOS_SETTINGS_FILE.write_text(json.dumps({"repos": repos}, indent=4), encoding="utf-8")


def add_user_repo(spec: str) -> str:
    """
    Adds a user repo.

    Args:
        spec: The repo spec.
    Returns:
        The normalized spec which was added.
    """
    spec = spec.strip()
    index_url_for(spec)  # Validate
    existing = load_user_repos()
    if spec.lower() in {r.lower() for r in (*existing, *DEFAULT_REPOS)}:
        raise ValueError(f"'{spec}' is already in the repo list")
    existing.append(spec)
    save_user_repos(existing)
    return spec


def remove_user_repo(spec: str) -> None:
    """Removes a user repo."""
    if spec.lower() in {r.lower() for r in DEFAULT_REPOS}:
        raise ValueError("The default repo can't be removed")
    existing = load_user_repos()
    remaining = [r for r in existing if r.lower() != spec.lower()]
    if len(remaining) == len(existing):
        raise ValueError(f"'{spec}' isn't in the repo list")
    save_user_repos(remaining)


def all_repo_specs() -> list[tuple[str, bool]]:
    """Gets all repo specs, paired with if they're a default repo."""
    return [(r, True) for r in DEFAULT_REPOS] + [(r, False) for r in load_user_repos()]


# endregion
# region Fetching


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def http_get(url: str, accept: str | None = None) -> bytes:
    """Does a blocking HTTP GET. Should be called in a thread."""
    headers = {"User-Agent": USER_AGENT}
    if accept is not None:
        headers["Accept"] = accept
    request = Request(url, headers=headers)  # noqa: S310
    with urlopen(request, timeout=TIMEOUT, context=_ssl_context()) as resp:  # noqa: S310
        return resp.read()


def parse_index(repo: Repo, raw: bytes) -> None:
    """Parses a downloaded index into the repo object."""
    data = json.loads(raw)
    fmt = int(data.get("format", 1))
    if fmt > SUPPORTED_FORMAT:
        raise ValueError(f"repo uses a newer format ({fmt}) - update IRRSDK")

    repo.name = str(data.get("name", "")) or repo.spec
    repo.description = str(data.get("description", ""))
    repo.mods = []
    for entry in data.get("mods", []):
        try:
            mod_id = str(entry["id"])
            if not re.fullmatch(r"[A-Za-z_][\w]*", mod_id):
                raise ValueError(f"invalid mod id '{mod_id}'")
            repo.mods.append(
                RepoMod(
                    repo=repo,
                    id=mod_id,
                    name=str(entry.get("name", mod_id)),
                    version=str(entry.get("version", "0")),
                    author=str(entry.get("author", "Unknown Author")),
                    description=str(entry.get("description", "")),
                    download_url=urljoin(repo.index_url, str(entry["download"])),
                    sha256=entry.get("sha256"),
                    size=entry.get("size"),
                    replaces=[str(r) for r in entry.get("replaces", [])],
                ),
            )
        except (KeyError, ValueError, TypeError) as ex:
            logging.warning(f"[Mod Repos] Skipping a bad mod entry in {repo.spec}: {ex}")


class RepoCache:
    """Holds the fetched repos, refreshing them in a background thread."""

    repos: list[Repo]
    is_refreshing: bool
    last_refresh: float
    # time.time() of the last refresh, for showing when it was
    last_wall_refresh: float
    _lock: threading.Lock
    _listeners: list[Callable[[], None]]

    def __init__(self) -> None:
        self.repos = []
        self.is_refreshing = False
        self.last_refresh = 0
        self.last_wall_refresh = 0
        self._lock = threading.Lock()
        self._listeners = []

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Adds a callback run (on the refresh thread) whenever a refresh finishes."""
        self._listeners.append(callback)

    def refresh(self) -> None:
        """Starts refreshing all repos in a background thread. Does nothing if already running."""
        with self._lock:
            if self.is_refreshing:
                return
            self.is_refreshing = True
        threading.Thread(target=self._refresh_thread, name="irrsdk_repo_refresh", daemon=True).start()

    def _refresh_thread(self) -> None:
        repos: list[Repo] = []
        for spec, is_default in all_repo_specs():
            try:
                repo = Repo(spec=spec, index_url=index_url_for(spec), is_default=is_default)
            except ValueError as ex:
                repos.append(Repo(spec=spec, index_url="", is_default=is_default, error=str(ex)))
                continue
            try:
                repo.index_url = resolve_index_url(spec)
                parse_index(repo, http_get(repo.index_url))
                repo.loaded = True
            except (URLError, OSError) as ex:
                repo.error = f"couldn't download: {getattr(ex, 'reason', ex)}"
            except (ValueError, json.JSONDecodeError) as ex:
                repo.error = f"bad index: {ex}"
            except Exception as ex:  # noqa: BLE001
                repo.error = str(ex)
                logging.dev_warning(traceback.format_exc())
            if repo.error:
                logging.warning(f"[Mod Repos] {spec}: {repo.error}")
            repos.append(repo)

        with self._lock:
            self.repos = repos
            self.is_refreshing = False
            self.last_refresh = time.monotonic()
            self.last_wall_refresh = time.time()

        for callback in list(self._listeners):
            try:
                callback()
            except Exception:  # noqa: BLE001
                logging.dev_warning(traceback.format_exc())

    def all_mods(self) -> list[RepoMod]:
        """Gets all mods from all loaded repos. Earlier repos win on duplicate ids."""
        seen: set[str] = set()
        out: list[RepoMod] = []
        for repo in self.repos:
            for mod in repo.mods:
                if mod.id in seen:
                    continue
                seen.add(mod.id)
                out.append(mod)
        return out


cache = RepoCache()


# endregion
# region Installed mods


def version_tuple(version: str) -> tuple[int, ...]:
    """Converts a version string into a comparable tuple."""
    parts = re.findall(r"\d+", version)
    return tuple(int(p) for p in parts) or (0,)


def installed_paths(mod_id: str) -> list[Path]:
    """Gets all installed copies of a mod (folder and/or .sdkmod)."""
    return [p for p in (MODS_DIR / mod_id, MODS_DIR / f"{mod_id}.sdkmod") if p.exists()]


def is_installed(mod_id: str) -> bool:
    return bool(installed_paths(mod_id))


def find_loaded_mod(mod_id: str) -> Mod | None:
    """Finds the loaded mod object for a module id, if it's loaded."""
    for mod in get_ordered_mod_list():
        settings_file = getattr(mod, "settings_file", None)
        if settings_file is not None and Path(settings_file).stem == mod_id:
            return mod
    return None


def get_installed_version(mod_id: str) -> str | None:
    """Gets the installed version of a mod, or None if it's not installed."""
    if not is_installed(mod_id):
        return None
    loaded = find_loaded_mod(mod_id)
    if loaded is not None:
        return loaded.version
    return "unknown"


def _backup(path: Path) -> None:
    """Moves an installed mod into the backup folder (which the mod loader ignores)."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.move(str(path), str(dest))


@dataclass
class InstallResult:
    mod_id: str
    loaded: bool
    message: str


def unload(mod_id: str) -> bool:
    """
    Fully unloads a mod from the running game, so it can be removed or replaced without a restart.

    Disables it and removes it from the mod list (which removes its hooks, keybinds and commands),
    then forgets its python modules and import path, so importing it again gets a fresh copy.
    Must be called on the game thread.

    Returns:
        True if anything was loaded.
    """
    import zipimport  # noqa: PLC0415

    from mods_base import deregister_mod  # noqa: PLC0415

    was_loaded = False
    for mod in list(get_ordered_mod_list()):
        settings_file = getattr(mod, "settings_file", None)
        if settings_file is not None and Path(settings_file).stem == mod_id:
            was_loaded = True
            try:
                deregister_mod(mod)
            except Exception:  # noqa: BLE001
                logging.dev_warning(traceback.format_exc())

    for name in [n for n in sys.modules if n == mod_id or n.startswith(mod_id + ".")]:
        was_loaded = True
        del sys.modules[name]

    sdkmod = str(MODS_DIR / f"{mod_id}.sdkmod")
    for entry in [p for p in sys.path if Path(p) == Path(sdkmod)]:
        sys.path.remove(entry)
    for key in [k for k in sys.path_importer_cache if k.startswith(sdkmod)]:
        del sys.path_importer_cache[key]
    cache = getattr(zipimport, "_zip_directory_cache", None)
    if cache is not None:
        for key in [k for k in cache if str(k).startswith(sdkmod)]:
            del cache[key]

    import importlib  # noqa: PLC0415

    importlib.invalidate_caches()
    return was_loaded


def download(mod: RepoMod) -> Path:
    """
    Downloads and verifies a mod into a temporary file next to where it'll go. Blocking - call in a
    thread.

    Returns:
        The downloaded file.
    """
    data = http_get(mod.download_url)
    if mod.sha256 is not None and hashlib.sha256(data).hexdigest().lower() != mod.sha256.lower():
        raise ValueError("download failed its integrity check - try again later")
    tmp = MODS_DIR / f"{mod.id}.sdkmod.download"
    tmp.write_bytes(data)
    return tmp


def apply_install(mod: RepoMod, downloaded: Path) -> InstallResult:
    """
    Swaps a downloaded mod in, unloading the old copy (and anything it replaces) and loading the
    new one, without a restart. Must be called on the game thread.
    """
    target = MODS_DIR / f"{mod.id}.sdkmod"
    # Updating keeps the mod's settings; a fresh install always starts from defaults (disabled)
    is_update = is_installed(mod.id)

    unload(mod.id)
    for path in installed_paths(mod.id):
        if path != target:
            _backup(path)
    if not is_update:
        forget_settings(mod.id)

    # Mods this one replaces get uninstalled
    for old_id in mod.replaces:
        if old_id != mod.id and is_installed(old_id):
            uninstall(old_id)

    downloaded.replace(target)

    if load_installed(mod.id):
        if is_update:
            message = f"Updated {mod.name} to {mod.version}."
        else:
            message = f"Installed {mod.name}. Enable it on the Installed tab."
        return InstallResult(mod.id, loaded=True, message=message)
    return InstallResult(
        mod.id,
        loaded=False,
        message=f"{mod.name} was installed, but failed to load - check the console.",
    )


def load_installed(mod_id: str) -> bool:
    """
    Imports a freshly installed mod. Must be called on the game thread.

    Returns:
        True if it loaded.
    """
    import importlib  # noqa: PLC0415

    sdkmod = MODS_DIR / f"{mod_id}.sdkmod"
    if sdkmod.exists() and str(sdkmod) not in sys.path:
        sys.path.append(str(sdkmod))
    importlib.invalidate_caches()
    try:
        importlib.import_module(mod_id)
    except Exception:  # noqa: BLE001
        logging.error(f"[Mod Repos] Failed to load {mod_id}")
        traceback.print_exc()
        return False
    return True


def forget_settings(mod_id: str) -> None:
    """Deletes a mod's saved settings."""
    with contextlib.suppress(FileNotFoundError):
        (SETTINGS_DIR / f"{mod_id}.json").unlink()


def uninstall(mod_id: str) -> None:
    """
    Uninstalls a mod: unloads it from the running game, moves its files to the backup folder, and
    forgets its settings. Must be called on the game thread.
    """
    unload(mod_id)
    for path in installed_paths(mod_id):
        _backup(path)
    forget_settings(mod_id)


# endregion
# region Console commands


def _print_repos() -> None:
    for spec, is_default in all_repo_specs():
        logging.info(f"  {spec}{' (default)' if is_default else ''}")


def irrsdk_repo_command(line: str, _cmd_len: int) -> None:
    args = line.split()[1:]
    if not args or args[0] in {"list", "ls"}:
        logging.info("Mod repos:")
        _print_repos()
        logging.info("Usage: irrsdk_repo add <owner/repo or url> | remove <repo> | list")
        return
    action, rest = args[0], " ".join(args[1:])
    try:
        if action == "add" and rest:
            spec = add_user_repo(rest)
            logging.info(f"Added repo {spec}. It'll show up on the Browse tab.")
            cache.refresh()
        elif action in {"remove", "rm"} and rest:
            remove_user_repo(rest)
            logging.info(f"Removed repo {rest}.")
            cache.refresh()
        else:
            logging.error("Usage: irrsdk_repo add <owner/repo or url> | remove <repo> | list")
    except ValueError as ex:
        logging.error(str(ex))


def register_commands() -> None:
    from unrealsdk.commands import add_command, remove_command  # noqa: PLC0415

    remove_command("irrsdk_repo")
    add_command("irrsdk_repo", irrsdk_repo_command)


# endregion

__all__: tuple[str, ...] = (
    "DEFAULT_REPOS",
    "Repo",
    "RepoMod",
    "cache",
    "apply_install",
    "download",
    "load_installed",
    "unload",
    "uninstall",
    "add_user_repo",
    "remove_user_repo",
    "register_commands",
)

