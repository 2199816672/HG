"""HG 应用内版本检测 / 一键升级（纯逻辑，不依赖 Qt）。

链路：GitHub latest release → 识别 HG-Setup-v*.exe → 下载（可取消、有进度）
→ SHA256 校验 → 退出主程序后由安装程序静默覆盖升级并自动重启。
只访问 HTTPS 的 GitHub 官方域名；不上传本机数据。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

from .version import APP_VERSION, GITHUB_REPO

API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ASSET_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/assets/{{id}}"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
USER_AGENT = "HG-Updater"
TOKEN_ENV_VARS = ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_ACCESS_TOKEN")

SETUP_NAME_RE = re.compile(r"^HG-Setup-v[0-9][0-9A-Za-z.\-]*\.exe\Z", re.I)
SHA256_RE = re.compile(r"\b([0-9a-f]{64})\b", re.I)
DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.I)

_API_HOST = "api.github.com"
_ALLOWED_HOSTS = {"api.github.com", "github.com",
                  "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com"}
_ALLOWED_SUFFIXES = (".github.com", ".githubusercontent.com")


class UpdateError(Exception):
    """可向用户展示的更新错误。"""


class UpdateCancelled(Exception):
    """用户取消下载。"""


def friendly_network_error(exc) -> str:
    text = str(exc or "未知网络错误")
    lowered = text.lower()
    if "timed out" in lowered or "timeout" in lowered:
        return "连接超时，请检查网络后重试"
    if "certificate" in lowered or "ssl" in lowered:
        return "证书校验失败，请检查系统时间或网络代理"
    if "unreachable" in lowered or "resolve" in lowered or "name or service" in lowered:
        return "无法连接更新服务器，请检查网络后重试"
    return text[:180]


def _assert_safe_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise UpdateError("非法的更新地址：仅允许 HTTPS")
    host = (parts.hostname or "").lower()
    if host not in _ALLOWED_HOSTS and not any(
            host.endswith(s) for s in _ALLOWED_SUFFIXES):
        raise UpdateError(f"非法的更新地址：域名不在白名单（{host}）")


def _validate_api_url(url: str) -> None:
    _assert_safe_url(url)
    parts = urlsplit(url)
    if parts.hostname != _API_HOST:
        raise UpdateError("非法的检测地址：域名不在白名单")
    infos = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise UpdateError("更新地址解析到非公网 IP，已拒绝")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_safe_url(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and new.has_header("Authorization"):
            new.remove_header("Authorization")
        return new


_token_lock = threading.Lock()
_token_cache = None


def _find_token() -> str:
    for name in TOKEN_ENV_VARS:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    exe = shutil.which("gh")
    if exe:
        try:
            result = subprocess.run(
                [exe, "auth", "token"], capture_output=True, text=True,
                timeout=6, check=False)
            if result.returncode == 0:
                return (result.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def github_token(refresh: bool = False) -> str:
    global _token_cache
    with _token_lock:
        if refresh or _token_cache is None:
            _token_cache = _find_token()
        return _token_cache


def auth_headers() -> dict:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    token = github_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


@dataclass
class ReleaseInfo:
    version: str
    tag: str
    name: str
    body: str
    page_url: str
    setup_name: str = ""
    setup_url: str = ""
    setup_size: int = 0
    sha256: str = ""
    setup_asset_id: int = 0

    @property
    def has_installer(self) -> bool:
        return bool(self.setup_url and self.setup_name)


def version_tuple(version) -> tuple:
    parts = re.findall(r"\d+", str(version or ""))[:4]
    parts += ["0"] * (4 - len(parts))
    return tuple(int(p) for p in parts)


def is_newer(remote: str, current: str = APP_VERSION) -> bool:
    return bool(remote) and version_tuple(remote) > version_tuple(current)


def parse_sha256_from_notes(body: str, asset_name: str) -> str:
    needle = asset_name.lower()
    for line in str(body or "").splitlines():
        if needle in line.lower():
            match = SHA256_RE.search(line)
            if match:
                return match.group(1).lower()
    return ""


def _http_error(exc) -> str:
    code = getattr(exc, "code", None)
    if code == 404:
        return "找不到发布信息（HTTP 404），新版本可能尚未发布。"
    if code in (401, 403):
        return "GitHub 接口限流或凭据无效，请稍后重试。"
    if code:
        return f"更新服务器返回 HTTP {code}，请稍后重试或打开发布页。"
    return friendly_network_error(exc)


def _payload_via_gh() -> Optional[str]:
    exe = shutil.which("gh")
    if not exe:
        return None
    try:
        result = subprocess.run(
            [exe, "api", f"repos/{GITHUB_REPO}/releases/latest"],
            capture_output=True, text=True, timeout=15, check=False)
        if result.returncode == 0 and (result.stdout or "").strip():
            return result.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def fetch_latest_release(timeout: float = 10, api_url: str = API_URL,
                         opener=None, gh_payload=None) -> ReleaseInfo:
    payload = gh_payload
    if payload is None:
        last_error = None
        for attempt in (0, 1):
            headers = auth_headers()
            req = urllib.request.Request(api_url, headers=headers)
            try:
                _validate_api_url(api_url)
                open_fn = opener or urllib.request.build_opener(
                    _SafeRedirectHandler()).open
                with open_fn(req, timeout=timeout) as resp:
                    payload = resp.read().decode("utf-8", "replace")
                break
            except urllib.error.HTTPError as exc:
                last_error = UpdateError(_http_error(exc))
                if attempt == 0 and exc.code in (401, 403) and headers.get("Authorization"):
                    github_token(refresh=True)
                    continue
                break
            except (UpdateError, urllib.error.URLError, OSError, TimeoutError) as exc:
                last_error = UpdateError(friendly_network_error(exc))
                break
        if payload is None:
            payload = _payload_via_gh()
        if payload is None:
            raise last_error or UpdateError("无法获取版本信息")

    try:
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("不是 JSON 对象")
    except (ValueError, TypeError) as exc:
        raise UpdateError("更新信息格式异常") from exc

    tag = str(data.get("tag_name") or "")
    version = tag.lstrip("vV")
    info = ReleaseInfo(
        version=version, tag=tag,
        name=str(data.get("name") or f"v{version}"),
        body=str(data.get("body") or ""),
        page_url=str(data.get("html_url") or RELEASES_URL))
    for asset in (data.get("assets") or []):
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if not SETUP_NAME_RE.fullmatch(name):
            continue
        info.setup_name = name
        info.setup_url = str(asset.get("browser_download_url") or "")
        try:
            info.setup_size = int(asset.get("size") or 0)
        except (TypeError, ValueError):
            info.setup_size = 0
        try:
            info.setup_asset_id = int(asset.get("id") or 0)
        except (TypeError, ValueError):
            info.setup_asset_id = 0
        digest = str(asset.get("digest") or "")
        match = DIGEST_RE.match(digest)
        info.sha256 = match.group(1).lower() if match else \
            parse_sha256_from_notes(info.body, name)
        break
    return info


def installer_url(info: ReleaseInfo) -> str:
    if info.setup_asset_id and github_token():
        return ASSET_API.format(id=info.setup_asset_id)
    return info.setup_url


def download_headers() -> dict:
    headers = {"User-Agent": USER_AGENT}
    token = github_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["Accept"] = "application/octet-stream"
    return headers


def update_dir() -> Path:
    path = Path(tempfile.gettempdir()) / "HG-Updates"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_download_path(info: ReleaseInfo) -> Path:
    name = Path(info.setup_name).name
    if not SETUP_NAME_RE.fullmatch(name):
        raise UpdateError("安装包文件名不合法，已取消下载")
    return update_dir() / name


def download_file(url: str, dest: Path, progress_cb: Optional[Callable] = None,
                  cancel: Optional[threading.Event] = None,
                  timeout: float = 30, chunk_size: int = 256 * 1024,
                  opener=None, headers=None, expected_size: int = 0) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    _assert_safe_url(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    open_fn = opener or urllib.request.build_opener(_SafeRedirectHandler()).open
    try:
        with open_fn(req, timeout=timeout) as resp, open(part, "wb") as out:
            raw_total = (getattr(resp, "headers", {}) or {}).get("Content-Length")
            try:
                total = int(raw_total or 0)
            except (TypeError, ValueError):
                total = 0
            total = total or int(expected_size or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateCancelled()
                block = resp.read(chunk_size)
                if not block:
                    break
                out.write(block)
                done += len(block)
                if progress_cb:
                    progress_cb(done, total)
        if cancel is not None and cancel.is_set():
            raise UpdateCancelled()
        os.replace(part, dest)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_download(path: Path, expected: str) -> Optional[bool]:
    if not expected:
        return None
    return file_sha256(path).lower() == str(expected).lower()


def check_update() -> dict:
    result = {"has_update": False, "current": APP_VERSION, "latest": "",
              "url": "", "error": None, "info": None}
    try:
        info = fetch_latest_release()
        result.update(latest=info.tag or info.version, url=info.page_url,
                      has_update=is_newer(info.version, APP_VERSION), info=info)
    except Exception as exc:
        result["error"] = f"检测失败：{friendly_network_error(exc)}"
    return result


_pending_lock = threading.Lock()
_pending_install: Optional[str] = None


def queue_install(path) -> None:
    global _pending_install
    with _pending_lock:
        _pending_install = str(path)


def consume_pending_install() -> Optional[str]:
    global _pending_lock
    with _pending_lock:
        path, _pending_install = _pending_install, None
    return path


def launch_installer(path, restart: bool = True) -> None:
    path = Path(path)
    if not path.is_file():
        raise UpdateError(f"安装包不存在：{path}")
    args = [str(path), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]
    if restart:
        args.append("/RESTARTAPP=1")
    flags = 0
    if sys.platform == "win32":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    subprocess.Popen(args, cwd=str(path.parent), close_fds=True,
                     creationflags=flags, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
