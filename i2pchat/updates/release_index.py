"""
Парсинг страницы релизов WISP и сравнение версий с локальной (файл VERSION).

HTTP к *.i2p: если в окружении нет http_proxy/HTTP_PROXY (и системных прокси из getproxies),
по умолчанию используется локальный прокси I2P ``http://127.0.0.1:4444``.
Переопределение: ``I2PCHAT_UPDATE_HTTP_PROXY`` (пусто / 0 / none / off / direct — без прокси).
"""

from __future__ import annotations

import ipaddress
import os
import platform
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

GITHUB_RELEASES_REPO = "papanya02/wisp"
DEFAULT_DOWNLOADS_PAGE_URL = f"https://github.com/{GITHUB_RELEASES_REPO}/releases"
DEFAULT_RELEASES_PAGE_URL = (
    f"https://api.github.com/repos/{GITHUB_RELEASES_REPO}/releases?per_page=30"
)

# Строго под имена вида WISP-linux-x86_64-v1.0.1.zip (legacy I2PChat-* also accepted)
RELEASE_ZIP_RE = re.compile(
    r"^(?:WISP|I2PChat)-(?P<platform>linux|macOS|windows)-(?P<arch>[A-Za-z0-9_]+)-"
    r"v(?P<version>\d+\.\d+\.\d+)\.zip$"
)

# Грубый поиск кандидатов в HTML (href, текст листинга).
ZIP_CANDIDATE_RE = re.compile(r"(?:WISP|I2PChat)-[^\s\"'<>]+\.zip")

# Верхняя граница размера страницы со списком релизов.
MAX_UPDATE_PAGE_BYTES = 4 * 1024 * 1024

# Типичный HTTP-прокси Java I2P / i2pd (если не задан http_proxy).
_DEFAULT_I2P_HTTP_PROXY = "http://127.0.0.1:4444"


def _url_is_i2p_host(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.endswith(".i2p")


def _is_loopback_proxy(proxy_url: str) -> bool:
    """True only if the proxy points at a loopback address (local I2P proxy)."""
    host = (urlparse(proxy_url).hostname or "").strip().lower()
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _configured_http_proxy_url() -> str:
    """The HTTP proxy configured via environment / system settings, if any."""
    proxies = urllib.request.getproxies()
    candidate = proxies.get("http") or proxies.get("https") or ""
    if candidate:
        return candidate
    for key in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = (os.environ.get(key) or "").strip()
        if value:
            return value
    return ""


def _env_http_proxy_explicit() -> bool:
    return bool(_configured_http_proxy_url())


def _opener_for_update_fetch(
    url: str, *, proxy_url: Optional[str] = None
) -> Callable[..., object]:
    """Select a URL opener, keeping ``.i2p`` update checks off the clearnet.

    For ``.i2p`` hosts the request MUST go through an I2P HTTP proxy on
    loopback. A clearnet system/env proxy (or direct connection with clearnet
    DNS) would leak the ``.i2p`` lookup and the fact that this host runs
    WISP, so such proxies are ignored and the default local I2P proxy
    (127.0.0.1:4444) is used instead. Only an explicit
    ``I2PCHAT_UPDATE_HTTP_PROXY`` (or ``proxy_url``) can override this, and for
    ``.i2p`` it must itself be a loopback proxy.
    """
    raw = (
        proxy_url
        if proxy_url is not None
        else (os.environ.get("I2PCHAT_UPDATE_HTTP_PROXY") or "").strip()
    )
    low = raw.lower()
    is_i2p = _url_is_i2p_host(url)

    if low in ("0", "none", "off", "direct", "false"):
        # Explicit opt-out of proxying. For clearnet URLs this is fine; for
        # .i2p it means "no proxy" (the caller has taken responsibility, e.g. a
        # transparent I2P setup) — we honor the explicit request.
        return urllib.request.urlopen
    if raw:
        if is_i2p and not _is_loopback_proxy(raw):
            raise ValueError(
                "Refusing to fetch a .i2p update page through a non-loopback "
                "proxy (would leak the lookup to the clearnet). Point "
                "I2PCHAT_UPDATE_HTTP_PROXY at your local I2P HTTP proxy."
            )
        handler = urllib.request.ProxyHandler({"http": raw, "https": raw})
        return urllib.request.build_opener(handler).open

    if not is_i2p:
        return urllib.request.urlopen

    # .i2p with no explicit override: only honor a *loopback* system/env proxy
    # (a local I2P proxy); otherwise force the default local I2P proxy so a
    # clearnet system proxy can never see the .i2p request.
    configured = _configured_http_proxy_url()
    proxy = configured if configured and _is_loopback_proxy(configured) else _DEFAULT_I2P_HTTP_PROXY
    handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    return urllib.request.build_opener(handler).open


def releases_page_url() -> str:
    raw = (os.environ.get("I2PCHAT_RELEASES_PAGE_URL") or "").strip()
    return raw if raw else DEFAULT_RELEASES_PAGE_URL


def downloads_page_url() -> str:
    """Page a person opens to download a build.

    The default check reads the GitHub releases API. The button opens the
    human releases page of the same repository. A custom ``.i2p`` listing
    still gets the ``#downloads`` anchor.
    """
    override = (os.environ.get("I2PCHAT_RELEASES_PAGE_URL") or "").strip()
    if not override:
        return DEFAULT_DOWNLOADS_PAGE_URL
    if "#" in override or "github.com" in override or "api.github.com" in override:
        if "api.github.com" in override:
            return DEFAULT_DOWNLOADS_PAGE_URL
        return override
    return override.rstrip("/") + "/#downloads"


def expected_artifact_prefix() -> Optional[str]:
    """
    Префикс имени ZIP без версии, например WISP-linux-x86_64.
    None — неподдерживаемая комбинация ОС/архитектуры.
    """
    plat = sys.platform
    machine = platform.machine().lower()
    if plat == "linux":
        if machine in ("x86_64", "amd64"):
            return "WISP-linux-x86_64"
        if machine in ("aarch64", "arm64"):
            return "WISP-linux-aarch64"
        return None
    if plat == "darwin":
        if machine == "arm64":
            return "WISP-macOS-arm64"
        if machine == "x86_64":
            return "WISP-macOS-x64"
        return None
    if plat == "win32":
        if machine in ("amd64", "x86_64", "arm64"):
            return "WISP-windows-x64"
        return None
    return None


def parse_version_tuple(version: str) -> tuple[int, int, int]:
    parts = version.strip().split(".")
    if len(parts) != 3:
        raise ValueError(f"expected major.minor.patch, got {version!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def compare_version_strings(a: str, b: str) -> int:
    """-1 если a < b, 0 если равны, 1 если a > b."""
    ta, tb = parse_version_tuple(a), parse_version_tuple(b)
    if ta < tb:
        return -1
    if ta > tb:
        return 1
    return 0


def iter_unique_zip_candidates(html: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for m in ZIP_CANDIDATE_RE.finditer(html):
        name = m.group(0)
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def parse_valid_release_rows(html: str) -> list[tuple[str, str, tuple[int, int, int]]]:
    """Список (filename, version_str, version_tuple) для валидных имён."""
    rows: list[tuple[str, str, tuple[int, int, int]]] = []
    for name in iter_unique_zip_candidates(html):
        m = RELEASE_ZIP_RE.match(name)
        if not m:
            continue
        vs = m.group("version")
        try:
            vt = parse_version_tuple(vs)
        except ValueError:
            continue
        rows.append((name, vs, vt))
    return rows


def find_latest_for_prefix(
    html: str, artifact_prefix: str
) -> Optional[tuple[str, str]]:
    """
    Максимальная версия среди файлов, чьё имя начинается с ``artifact_prefix-v``.
    Возвращает (version_str, filename) или None.
    """
    best_vt: Optional[tuple[int, int, int]] = None
    best: Optional[tuple[str, str]] = None
    prefix_with_v = f"{artifact_prefix}-v"
    for filename, vs, vt in parse_valid_release_rows(html):
        if not filename.startswith(prefix_with_v):
            continue
        if best_vt is None or vt > best_vt:
            best_vt = vt
            best = (vs, filename)
    return best


def fetch_releases_page(
    url: str,
    *,
    timeout: float = 45.0,
    opener: Optional[Callable[..., object]] = None,
    proxy_url: Optional[str] = None,
) -> str:
    """
    GET страницы. opener — для тестов (например urllib.request.build_opener с моком).
    """
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "WISP-update-check/1.0",
            "Accept": "application/vnd.github+json",
        },
        method="GET",
    )
    op = (
        opener
        if opener is not None
        else _opener_for_update_fetch(url, proxy_url=proxy_url)
    )
    with op(req, timeout=timeout) as resp:  # type: ignore[misc]
        # A release listing is a few hundred KiB at most; the server (or
        # whoever sits on the path to it) does not get to fill memory.
        raw = resp.read(MAX_UPDATE_PAGE_BYTES + 1)
    if isinstance(raw, bytes) and len(raw) > MAX_UPDATE_PAGE_BYTES:
        raise ValueError("Update page is unexpectedly large")
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


@dataclass
class UpdateCheckResult:
    """Результат проверки обновлений (без Qt)."""

    ok: bool
    kind: str
    message: str
    remote_version: Optional[str] = None
    remote_filename: Optional[str] = None


def check_for_updates_sync(
    current_version: str,
    *,
    page_url: Optional[str] = None,
    timeout: float = 45.0,
    opener: Optional[Callable[..., object]] = None,
    proxy_url: Optional[str] = None,
) -> UpdateCheckResult:
    """
    Скачивает страницу, ищет ZIP для текущей платформы, сравнивает с current_version.
    """
    prefix = expected_artifact_prefix()
    if prefix is None:
        return UpdateCheckResult(
            ok=False,
            kind="unsupported",
            message=(
                "Automatic update check is not available for this OS/CPU combination. "
                "Open the downloads page and pick a build manually."
            ),
        )

    url = page_url if page_url is not None else releases_page_url()
    via_i2p = _url_is_i2p_host(url)
    try:
        html = fetch_releases_page(
            url, timeout=timeout, opener=opener, proxy_url=proxy_url
        )
    except urllib.error.HTTPError as e:
        hint = (
            "Ensure I2P is running; for .i2p the app uses http://127.0.0.1:4444 "
            "when no http_proxy is set. Check the proxy port in your router settings."
            if via_i2p
            else "GitHub could not be reached. Check the network connection."
        )
        return UpdateCheckResult(
            ok=False,
            kind="network",
            message=f"HTTP error while fetching release page ({e.code}). {hint}",
        )
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        hint = (
            "Ensure I2P is running. If the HTTP proxy is not on 127.0.0.1:4444, set "
            "http_proxy or I2PCHAT_UPDATE_HTTP_PROXY to your I2P HTTP proxy URL."
            if via_i2p
            else "Check the network connection to GitHub."
        )
        return UpdateCheckResult(
            ok=False,
            kind="network",
            message=f"Could not reach the release page ({reason}). {hint}",
        )
    except TimeoutError:
        hint = (
            "Ensure I2P is running and the HTTP proxy is configured."
            if via_i2p
            else "GitHub did not answer in time."
        )
        return UpdateCheckResult(
            ok=False,
            kind="network",
            message=f"Request timed out. {hint}",
        )
    except OSError as e:
        return UpdateCheckResult(
            ok=False,
            kind="network",
            message=f"Network error: {e}",
        )

    latest = find_latest_for_prefix(html, prefix)
    if latest is None:
        return UpdateCheckResult(
            ok=True,
            kind="no_artifact",
            message=(
                f"No release file found for this platform (expected prefix {prefix}). "
                f"You can still open the releases page: {downloads_page_url()}"
            ),
        )

    remote_ver, remote_name = latest
    try:
        cmp = compare_version_strings(current_version.strip(), remote_ver)
    except ValueError:
        return UpdateCheckResult(
            ok=False,
            kind="bad_local_version",
            message=f"Invalid local version string: {current_version!r}",
        )

    if cmp >= 0:
        return UpdateCheckResult(
            ok=True,
            kind="up_to_date",
            message=f"You are up to date (v{current_version.strip()}).",
            remote_version=remote_ver,
            remote_filename=remote_name,
        )

    return UpdateCheckResult(
        ok=True,
        kind="update_available",
        message=(
            f"A newer release is available: v{remote_ver} "
            f"(you have v{current_version.strip()}).\n{downloads_page_url()}"
        ),
        remote_version=remote_ver,
        remote_filename=remote_name,
    )
