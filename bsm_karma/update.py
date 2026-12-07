# BSM Karma Builder
# © Benoit Saint-Moulin - 2026
# Version du fichier : 1.8.0
# Fonction du fichier : Asks GitHub for the latest published version of Karma Builder and compares it with the one running.

# Houdini : 22 (plain Python, also runs without Houdini)
# Called only by the Check for Updates button of the About tab, in a thread. Sends nothing but the request itself.
# The reply is untrusted: size capped, version read with a strict pattern, links kept on the repository.

import json
import re
import urllib.error
import urllib.request

from .config import SCRIPT_VERSION

REPO_URL = "https://github.com/bsm3d/Karma-builder"
RELEASES_PAGE = REPO_URL + "/releases"
LATEST_RELEASE_API = "https://api.github.com/repos/bsm3d/Karma-builder/releases/latest"
# no release published yet: the version of the main branch says what GitHub has
MAIN_CONFIG_URL = "https://raw.githubusercontent.com/bsm3d/Karma-builder/main/bsm_karma/config.py"
USER_AGENT = "Karma-Builder/" + SCRIPT_VERSION
TIMEOUT = 8.0
MAX_REPLY_BYTES = 512 * 1024

VERSION_RE = re.compile(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
CONFIG_VERSION_RE = re.compile(r'^SCRIPT_VERSION = "(\d{1,4}\.\d{1,4}\.\d{1,4})"', re.MULTILINE)


class NotFound(Exception):
    pass

# ------------------------------------------------------------
def _parse_version(text):
    match = VERSION_RE.match(str(text or "").strip())
    return tuple(int(n) for n in match.groups()) if match else None

# ------------------------------------------------------------
def _fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_REPLY_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotFound(url)
        raise
    if len(data) > MAX_REPLY_BYTES:
        raise ValueError("the reply of GitHub is too large")
    return data.decode("utf-8", "replace")

# ------------------------------------------------------------
# ATTENTION -> html_url vient du réseau: only a page of the repository is kept, anything else falls back on the releases page
def _release_link(url):
    url = str(url or "")
    return url if url.startswith(RELEASES_PAGE + "/") and re.match(r"^[A-Za-z0-9:/._-]+$", url) else RELEASES_PAGE

# ------------------------------------------------------------
# Returns a dict: state (newer, same, older, error), latest ("1.8.0" or ""), url, source (release or main), reason.
def check_latest(current=SCRIPT_VERSION, fetch=None):
    fetch = fetch or _fetch
    mine = _parse_version(current)
    answer = {"state": "error", "latest": "", "url": RELEASES_PAGE, "source": "release", "reason": ""}
    try:
        try:
            release = json.loads(fetch(LATEST_RELEASE_API))
            if not isinstance(release, dict):
                raise ValueError("the reply of GitHub is not a release")
            latest = _parse_version(release.get("tag_name"))
            if latest is None:
                raise ValueError("the latest release has no version tag: {}".format(str(release.get("tag_name"))[:40]))
            answer["url"] = _release_link(release.get("html_url"))
        except NotFound:
            answer["source"], answer["url"] = "main", REPO_URL
            match = CONFIG_VERSION_RE.search(fetch(MAIN_CONFIG_URL))
            if not match:
                raise ValueError("no version found on GitHub")
            latest = _parse_version(match.group(1))
    except NotFound:
        answer["reason"] = "nothing found on GitHub"
        return answer
    except urllib.error.HTTPError as exc:
        answer["reason"] = "GitHub answered HTTP {}".format(exc.code)
        return answer
    except urllib.error.URLError as exc:
        answer["reason"] = "no connection ({})".format(str(exc.reason)[:100])
        return answer
    except (OSError, ValueError) as exc:
        answer["reason"] = str(exc).splitlines()[0][:140] if str(exc) else type(exc).__name__
        return answer
    answer["latest"] = "{}.{}.{}".format(*latest)
    if mine is None or latest > mine:
        answer["state"] = "newer"
    else:
        answer["state"] = "same" if latest == mine else "older"
    return answer
