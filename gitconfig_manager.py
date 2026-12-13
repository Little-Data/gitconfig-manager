#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Git 身份切换器

在图形界面里读取 / 修改全局 .gitconfig 中的 user.name 与 user.email，
并把多组常用的 name / email 保存在程序目录的 config.ini 中，随时一键切换。

依赖：Python 3.8+（tkinter）。若系统安装了 git，则优先通过 git config 读写，
否则直接解析并编辑 ~/.gitconfig 文件。
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
import sys
import tkinter as tk
import tkinter.font as tkfont
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox, ttk
from typing import NamedTuple
from urllib.parse import quote, unquote

APP_TITLE = "Git 身份与代理切换器"
if getattr(sys, "frozen", False):  # PyInstaller 打包后使用 exe 所在目录
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = APP_DIR / "config.ini"
SETTINGS_SECTION = "settings"
PROXY_PREFIX = "proxy:"
RESERVED_LABELS = {"settings", "default"}

CONFIG_HEADER = (
    "; Git 身份切换器配置文件\n"
    "; 每个 [节] 就是一个可切换的身份方案，节名即方案名称。\n"
    "; [proxy:名称] 形式的节保存常用代理方案（address = 代理地址，可选 username / password）。\n"
    "; 可直接手工编辑，保存后在程序里点“刷新”即可。\n"
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


# ---------------------------------------------------------------------------
# git / .gitconfig 读写
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def git_executable() -> str:
    return shutil.which("git") or ""


def _run_git(args) -> subprocess.CompletedProcess:
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return subprocess.run(
        [git_executable(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        **kwargs,
    )


def gitconfig_path() -> Path:
    """全局 .gitconfig 的位置。"""
    env_path = os.environ.get("GIT_CONFIG_GLOBAL")
    if env_path:
        return Path(os.path.expanduser(env_path)).resolve()
    home = Path(os.path.expanduser("~"))
    classic = home / ".gitconfig"
    if os.name == "nt" or classic.exists():
        return classic
    xdg = home / ".config" / "git" / "config"
    return xdg if xdg.exists() else classic


def _decode_gitconfig(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    return text[1:] if text.startswith("\ufeff") else text


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        body = value[1:-1]
        out, escaped = [], False
        for ch in body:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            else:
                out.append(ch)
        if escaped:
            out.append("\\")
        return "".join(out)
    return value


def _quote(value: str) -> str:
    if re.search(r'[#;"\\]', value) or value != value.strip():
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def _split_key(key: str) -> tuple[str, str]:
    """把 user.name 拆成 (user, name)；不含点的键默认属于 [user]。"""
    if "." in key:
        section, name = key.split(".", 1)
        return section.strip().lower(), name.strip().lower()
    return "user", key.strip().lower()


def _scan_gitconfig(text: str, section: str = "user"):
    """返回 (lines, 该节最后一次出现的标题行下标, {键: 最后一次出现的行下标})。"""
    lines = text.splitlines()
    current = None
    header = None
    key_lines: dict[str, int] = {}
    for idx, line in enumerate(lines):
        m = SECTION_RE.match(line)
        if m:
            current = m.group(1).strip().lower()
            if current == section:
                header = idx
            continue
        if current != section:
            continue
        stripped = line.strip()
        if not stripped or stripped[0] in "#;":
            continue
        if "=" in line:
            key = line.split("=", 1)[0].strip().lower()
        else:
            parts = stripped.split(None, 1)
            key = parts[0].lower() if parts else ""
        if key:
            key_lines[key] = idx
    return lines, header, key_lines


def read_gitconfig_key(key: str) -> str:
    """直接从文件读取（git 不可用时的后备方案）。"""
    path = gitconfig_path()
    if not path.exists():
        return ""
    section, name = _split_key(key)
    text = _decode_gitconfig(path.read_bytes())
    lines, header, key_lines = _scan_gitconfig(text, section)
    if header is None or name not in key_lines:
        return ""
    line = lines[key_lines[name]]
    if "=" in line:
        return _unquote(line.split("=", 1)[1])
    parts = line.strip().split(None, 1)
    return _unquote(parts[1]) if len(parts) > 1 else ""


def write_gitconfig_key(key: str, value: str) -> None:
    """直接把键值写进 .gitconfig（会自动保留其他内容）。"""
    path = gitconfig_path()
    section, name = _split_key(key)
    text = _decode_gitconfig(path.read_bytes()) if path.exists() else ""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines, header, key_lines = _scan_gitconfig(text, section)
    new_line = f"\t{name} = {_quote(value)}"

    if header is None:
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            lines.append("")
        lines.extend([f"[{section}]", new_line])
    elif name in key_lines:
        lines[key_lines[name]] = new_line
    else:
        insert_at = header + 1
        idx = insert_at
        while idx < len(lines) and not SECTION_RE.match(lines[idx]):
            if lines[idx].strip():
                insert_at = idx + 1
            idx += 1
        lines.insert(insert_at, new_line)

    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(newline.join(lines) + newline)


def read_git_config(key: str) -> str:
    if git_executable():
        proc = _run_git(["config", "--global", "--get", key])
        if proc.returncode == 0:
            return proc.stdout.strip()
        return ""
    return read_gitconfig_key(key)


def set_git_config(key: str, value: str) -> None:
    if git_executable():
        proc = _run_git(["config", "--global", key, value])
        if proc.returncode == 0:
            return
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"git config 执行失败：{detail or '未知错误'}")
    write_gitconfig_key(key, value)


def is_valid_email(value: str) -> bool:
    return bool(EMAIL_RE.match(value)) and not value.startswith("@") and not value.endswith("@")


# ---------------------------------------------------------------------------
# 代理地址：校验、读写与系统检测
# ---------------------------------------------------------------------------

PROXY_SCHEMES = ("http", "https", "socks", "socks4", "socks4a", "socks5", "socks5h")
DIRECT_VALUES = {"", "none", "direct", "off", "no", "direct://"}
HOST_PORT_RE = re.compile(
    r"^(?:[^@\s/]+@)?(?:\[[0-9a-fA-F:]+\]|[^\s/:@]+)(?::\d{1,5})?$"
)
PROXY_ENV_NAMES = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)


def normalize_proxy(value: str) -> str:
    """把 127.0.0.1:7890 之类的地址补全协议；空值 / none 表示直连。"""
    value = (value or "").strip()
    if value.lower() in DIRECT_VALUES:
        return ""
    if "://" not in value:
        return "http://" + value
    return value


def is_valid_proxy(value: str) -> bool:
    value = (value or "").strip()
    if value.lower() in DIRECT_VALUES:
        return True
    if "://" in value:
        scheme, rest = value.split("://", 1)
        if scheme.strip().lower() not in PROXY_SCHEMES:
            return False
        value = rest
    return bool(HOST_PORT_RE.match(value))


def _with_scheme(address: str, scheme: str = "http") -> str:
    address = address.strip()
    if "://" in address:
        return address
    return f"{scheme}://{address}"


def proxy_scheme(value: str) -> str:
    """取代理地址的协议，缺省按 http 处理。

    注意：这里指的是 git 与代理之间的通信协议，不是目标仓库的协议。
    """
    value = (value or "").strip()
    if "://" in value:
        return value.split("://", 1)[0].strip().lower()
    return "http"


def split_proxy_credentials(value: str) -> tuple[str, str, str]:
    """把 http://user:pass@host:port 拆成 (http://host:port, user, pass)。"""
    value = (value or "").strip()
    if not value:
        return "", "", ""
    prefix = ""
    rest = value
    if "://" in value:
        scheme, rest = value.split("://", 1)
        prefix = scheme + "://"
    if "@" not in rest:
        return value, "", ""
    userinfo, host = rest.rsplit("@", 1)
    if not host:
        return value, "", ""
    if ":" in userinfo:
        username, password = userinfo.split(":", 1)
    else:
        username, password = userinfo, ""
    return f"{prefix}{host}", unquote(username), unquote(password)


def build_proxy_url(address: str, username: str = "", password: str = "") -> str:
    """把地址与用户名 / 密码拼成带认证信息的代理 URL。"""
    address = (address or "").strip()
    username = (username or "").strip()
    if not address or not username:
        return address
    prefix = ""
    rest = address
    if "://" in address:
        scheme, rest = address.split("://", 1)
        prefix = scheme + "://"
    userinfo = quote(username, safe="")
    if password:
        userinfo += ":" + quote(password, safe="")
    return f"{prefix}{userinfo}@{rest}"


def unset_gitconfig_key(key: str) -> None:
    """从 .gitconfig 删除一个键（保留其他内容）。"""
    section, name = _split_key(key)
    path = gitconfig_path()
    if not path.exists():
        return
    text = _decode_gitconfig(path.read_bytes())
    newline = "\r\n" if "\r\n" in text else "\n"
    lines, _, key_lines = _scan_gitconfig(text, section)
    if name not in key_lines:
        return
    del lines[key_lines[name]]

    # 该节已经没有其它键时，把节标题也一并去掉
    _, header, remaining = _scan_gitconfig("\n".join(lines), section)
    if header is not None and not remaining:
        del lines[header]
        if 0 < header < len(lines) and not lines[header].strip() and not lines[header - 1].strip():
            del lines[header]

    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(newline.join(lines) + newline)


def unset_git_config(key: str) -> None:
    if git_executable():
        proc = _run_git(["config", "--global", "--unset", key])
        if proc.returncode in (0, 5):  # 5 表示该键本来就不存在
            return
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"git config --unset 执行失败：{detail or '未知错误'}")
    unset_gitconfig_key(key)


def read_git_proxy() -> str:
    return read_git_config("http.proxy")


def apply_git_proxy(address: str, username: str = "", password: str = "") -> str:
    """写入 git 代理；空地址表示清除全部代理。

    git 只读取 http.proxy（以及 http.<url>.proxy），它对 http:// 和 https://
    仓库地址同时生效。代理地址里的 http:// / socks5:// 只是与代理通信的协议，
    不改变作用范围，所以这里统一写入 http.proxy。遗留的 https.proxy 会被清除，
    以免界面上显示一个 git 根本不读的键。
    """
    value = normalize_proxy(build_proxy_url(address, username, password))
    if not value:
        unset_git_config("http.proxy")
        unset_git_config("https.proxy")
        return ""

    set_git_config("http.proxy", value)
    unset_git_config("https.proxy")
    return value


def detect_git_proxies() -> list[tuple[str, str]]:
    items = []
    http_proxy = read_git_config("http.proxy")
    if http_proxy:
        items.append(("git 配置 http.proxy", http_proxy))
    if git_executable():
        proc = _run_git(["config", "--global", "--get-regexp", r"^http\..*\.proxy$"])
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[0] not in ("http.proxy", "https.proxy"):
                    items.append((f"git 配置 {parts[0]}", parts[1].strip()))
    return items


def detect_env_proxies() -> list[tuple[str, str]]:
    items = []
    seen = set()
    for name in PROXY_ENV_NAMES:
        value = os.environ.get(name)
        if not value or not value.strip():
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append((f"环境变量 {name}", value.strip()))
    return items


def detect_windows_proxies() -> list[tuple[str, str]]:
    """读取 Windows 的 Internet 选项中配置的代理（注册表 WinINET）。"""
    items = []
    if os.name != "nt":
        return items
    try:
        import winreg
    except ImportError:
        return items

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            def query(name):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return None

            enabled = bool(query("ProxyEnable"))
            server = str(query("ProxyServer") or "")
            pac = str(query("AutoConfigURL") or "")
    except OSError:
        return items

    if pac:
        items.append(("系统设置 - 自动配置脚本", pac))
    if server:
        tag = "系统设置" if enabled else "系统设置（当前已关闭）"
        if "=" in server:
            for part in server.split(";"):
                part = part.strip()
                if "=" not in part:
                    continue
                scheme, addr = part.split("=", 1)
                scheme = scheme.strip().lower()
                addr = addr.strip()
                if not addr:
                    continue
                prefix = "socks5" if scheme.startswith("socks") else "http"
                items.append((f"{tag} - {scheme}", _with_scheme(addr, prefix)))
        else:
            items.append((f"{tag} - HTTP/HTTPS", _with_scheme(server)))
    return items


def detect_macos_proxies() -> list[tuple[str, str]]:
    """读取 macOS 系统代理（scutil --proxy）。"""
    items = []
    if sys.platform != "darwin":
        return items
    try:
        proc = subprocess.run(
            ["scutil", "--proxy"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return items
    if proc.returncode != 0:
        return items

    data = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            name, value = line.split(":", 1)
            data[name.strip()] = value.strip()

    for scheme, prefix in (("HTTP", "http"), ("HTTPS", "http"), ("SOCKS", "socks5")):
        if data.get(f"{scheme}Enable") == "1" and data.get(f"{scheme}Proxy"):
            host = data[f"{scheme}Proxy"]
            port = data.get(f"{scheme}Port", "")
            address = f"{host}:{port}" if port else host
            items.append((f"系统设置 - {scheme}", _with_scheme(address, prefix)))
    pac = data.get("ProxyAutoConfigURLString")
    if pac:
        items.append(("系统设置 - 自动配置脚本", pac))
    return items


def detect_linux_proxies() -> list[tuple[str, str]]:
    """读取 GNOME 桌面代理（gsettings），其他桌面环境主要依赖环境变量。"""
    items = []
    if not sys.platform.startswith("linux") or not shutil.which("gsettings"):
        return items

    def gsettings_get(schema: str, key: str) -> str:
        try:
            proc = subprocess.run(
                ["gsettings", "get", schema, key],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            return ""
        return proc.stdout.strip().strip("'")

    mode = gsettings_get("org.gnome.system.proxy", "mode")
    if mode == "none":
        return items
    if mode == "auto":
        url = gsettings_get("org.gnome.system.proxy", "autoconfig-url")
        if url:
            items.append(("系统设置 - 自动配置脚本", url))
        return items

    for schema, label, prefix in (
        ("org.gnome.system.proxy.http", "HTTP", "http"),
        ("org.gnome.system.proxy.https", "HTTPS", "http"),
        ("org.gnome.system.proxy.socks", "SOCKS", "socks5"),
    ):
        host = gsettings_get(schema, "host")
        if not host:
            continue
        port = gsettings_get(schema, "port")
        address = f"{host}:{port}" if port and port != "0" else host
        items.append((f"系统设置 - {label}", _with_scheme(address, prefix)))

    return items


def detect_proxies() -> list[tuple[str, str]]:
    """汇总 git、环境变量与操作系统的代理设置。"""
    items = []
    for detector in (
        detect_git_proxies,
        detect_env_proxies,
        detect_windows_proxies,
        detect_macos_proxies,
        detect_linux_proxies,
    ):
        try:
            items.extend(detector())
        except Exception:  # noqa: BLE001 - 单项检测失败不影响其他来源
            continue

    result = []
    seen = set()
    for source, value in items:
        key = (source, value)
        if key in seen:
            continue
        seen.add(key)
        result.append((source, value))
    return result


UI_FONT_FAMILY = "TkDefaultFont"


def preferred_font_family(root=None) -> str:
    """挑选一个支持中文的界面字体。"""
    global UI_FONT_FAMILY
    if UI_FONT_FAMILY and UI_FONT_FAMILY != "TkDefaultFont":
        return UI_FONT_FAMILY
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()
    for candidate in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI",
                      "PingFang SC", "Hiragino Sans GB", "STHeiti",
                      "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei",
                      "WenQuanYi Zen Hei", "Droid Sans Fallback"):
        if candidate in families:
            UI_FONT_FAMILY = candidate
            return candidate
    try:
        UI_FONT_FAMILY = tkfont.nametofont("TkDefaultFont").actual("family")
    except tk.TclError:
        UI_FONT_FAMILY = "TkDefaultFont"
    return UI_FONT_FAMILY


def dpi_scale(root) -> float:
    """当前显示缩放比例（96 DPI = 1.0）。"""
    try:
        return max(1.0, root.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        return 1.0


def open_path(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(f"文件不存在：{path}")
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# ---------------------------------------------------------------------------
# config.ini 中的方案存储
# ---------------------------------------------------------------------------

class ProxyProfile(NamedTuple):
    """config.ini 里的一条代理方案。"""

    label: str
    address: str
    username: str = ""
    password: str = ""

    def url(self) -> str:
        return build_proxy_url(self.address, self.username, self.password)


class ProfileStore:
    """config.ini 读写：每个 [节] 保存一组 name / email。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.parser = configparser.ConfigParser(interpolation=None)
        self.load()

    # -- 基础 ---------------------------------------------------------------
    def load(self) -> None:
        self.parser = configparser.ConfigParser(interpolation=None)
        if self.path.exists():
            try:
                self.parser.read(self.path, encoding="utf-8-sig")
            except (configparser.Error, UnicodeDecodeError) as exc:
                raise RuntimeError(f"config.ini 解析失败：{exc}") from exc
        if not self.parser.has_section(SETTINGS_SECTION):
            self.parser.add_section(SETTINGS_SECTION)
        if not self.path.exists():
            self._write()

    def _write(self) -> None:
        sections = [SETTINGS_SECTION] + [
            s for s in self.parser.sections() if s != SETTINGS_SECTION
        ]
        chunks = [CONFIG_HEADER]
        for section in sections:
            chunks.append(f"[{section}]")
            for key, value in self.parser[section].items():
                chunks.append(f"{key} = {value}")
            chunks.append("")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(chunks)
        if os.name == "nt":
            text = text.replace("\n", "\r\n")
        with open(self.path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    # -- 方案 ---------------------------------------------------------------
    def profiles(self) -> list[tuple[str, str, str]]:
        result = []
        for section in self.parser.sections():
            lowered = section.lower()
            if lowered == SETTINGS_SECTION or lowered.startswith(PROXY_PREFIX):
                continue
            result.append(
                (
                    section,
                    self.parser.get(section, "name", fallback=""),
                    self.parser.get(section, "email", fallback=""),
                )
            )
        return result

    def get(self, label: str) -> tuple[str, str]:
        if not self.parser.has_section(label):
            raise KeyError(label)
        return (
            self.parser.get(label, "name", fallback=""),
            self.parser.get(label, "email", fallback=""),
        )

    def save_profile(self, label: str, name: str, email: str, old_label: str = "") -> None:
        last = self.last_profile()
        if old_label and old_label != label and self.parser.has_section(old_label):
            self._rename_section(old_label, label)
            if last == old_label:
                self.parser.set(SETTINGS_SECTION, "last", label)
        if not self.parser.has_section(label):
            self.parser.add_section(label)
        self.parser.set(label, "name", name)
        self.parser.set(label, "email", email)
        self._write()

    def _rename_section(self, old: str, new: str) -> None:
        """重命名节并保持各节原有顺序。"""
        rebuilt = configparser.ConfigParser(interpolation=None)
        for section in self.parser.sections():
            target = new if section == old else section
            rebuilt.add_section(target)
            for key, value in self.parser[section].items():
                rebuilt.set(target, key, value)
        self.parser = rebuilt

    def delete_profile(self, label: str) -> None:
        if self.parser.has_section(label):
            self.parser.remove_section(label)
            if self.last_profile() == label:
                self.parser.set(SETTINGS_SECTION, "last", "")
            self._write()

    def last_profile(self) -> str:
        label = self.parser.get(SETTINGS_SECTION, "last", fallback="").strip()
        if label and not self.parser.has_section(label):
            return ""
        return label

    def set_last_profile(self, label: str) -> None:
        self.parser.set(SETTINGS_SECTION, "last", label)
        self._write()

    # -- 代理方案 -----------------------------------------------------------
    def proxy_profiles(self) -> list[ProxyProfile]:
        result = []
        for section in self.parser.sections():
            if section.lower().startswith(PROXY_PREFIX):
                result.append(self._read_proxy_section(section))
        return result

    def _read_proxy_section(self, section: str) -> ProxyProfile:
        label = section[len(PROXY_PREFIX):]
        address = self.parser.get(section, "address", fallback="").strip()
        username = self.parser.get(section, "username", fallback="").strip()
        password = self.parser.get(section, "password", fallback="")
        # 兼容手工写成 http://user:pass@host:port 的旧配置
        base, embedded_user, embedded_pass = split_proxy_credentials(address)
        if embedded_user and not username:
            address, username, password = base, embedded_user, embedded_pass
        return ProxyProfile(label, address, username, password)

    def get_proxy(self, label: str) -> ProxyProfile:
        section = PROXY_PREFIX + label
        if not self.parser.has_section(section):
            raise KeyError(label)
        return self._read_proxy_section(section)

    def save_proxy(self, label: str, address: str, username: str = "",
                   password: str = "", old_label: str = "") -> None:
        section = PROXY_PREFIX + label
        old_section = PROXY_PREFIX + old_label if old_label else ""
        base, embedded_user, embedded_pass = split_proxy_credentials(address)
        if embedded_user and not username:
            address, username, password = base, embedded_user, embedded_pass

        last = self.last_proxy()
        if old_section and old_section != section and self.parser.has_section(old_section):
            self._rename_section(old_section, section)
            if last == old_label:
                self.parser.set(SETTINGS_SECTION, "last_proxy", label)
        if not self.parser.has_section(section):
            self.parser.add_section(section)
        self.parser.set(section, "address", address.strip())
        self.parser.set(section, "username", username.strip())
        self.parser.set(section, "password", password)
        self._write()

    def delete_proxy(self, label: str) -> None:
        section = PROXY_PREFIX + label
        if self.parser.has_section(section):
            self.parser.remove_section(section)
            if self.last_proxy() == label:
                self.parser.set(SETTINGS_SECTION, "last_proxy", "")
            self._write()

    def last_proxy(self) -> str:
        label = self.parser.get(SETTINGS_SECTION, "last_proxy", fallback="").strip()
        if label and not self.parser.has_section(PROXY_PREFIX + label):
            return ""
        return label

    def set_last_proxy(self, label: str) -> None:
        self.parser.set(SETTINGS_SECTION, "last_proxy", label)
        self._write()


# ---------------------------------------------------------------------------
# 新增 / 编辑方案对话框
# ---------------------------------------------------------------------------

class ProfileDialog(tk.Toplevel):
    def __init__(self, parent, title, *, label="", name="", email="",
                 taken_labels=(), original_label=""):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self._taken = {lbl.casefold() for lbl in taken_labels}
        self._original = original_label

        body = ttk.Frame(self, padding=(18, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        self.var_label = tk.StringVar(value=label)
        self.var_name = tk.StringVar(value=name)
        self.var_email = tk.StringVar(value=email)
        self.error_var = tk.StringVar(value="")

        ttk.Label(body, text="方案名称").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_label = ttk.Entry(body, textvariable=self.var_label, width=38)
        self.entry_label.grid(row=0, column=1, sticky="ew", pady=6)

        ttk.Label(body, text="user.name").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_name = ttk.Entry(body, textvariable=self.var_name, width=38)
        self.entry_name.grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Label(body, text="user.email").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_email = ttk.Entry(body, textvariable=self.var_email, width=38)
        self.entry_email.grid(row=2, column=1, sticky="ew", pady=6)

        hint = ttk.Label(
            body,
            text="提示：方案名称仅用于本程序，可随意取名，例如“公司”“个人”。",
            foreground="#6b7280",
        )
        hint.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.error_label = ttk.Label(body, textvariable=self.error_var, foreground="#b00020")
        self.error_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="取消", width=9, command=self._cancel).pack(side="right")
        ttk.Button(buttons, text="确定", width=9, style="Accent.TButton",
                   command=self._ok).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.update_idletasks()
        self._center(parent)
        self.grab_set()
        self.entry_label.focus_set()
        self.entry_label.selection_range(0, "end")
        self.wait_window(self)

    def _center(self, parent) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        self.geometry(f"+{px + (pw - width) // 2}+{py + (ph - height) // 3}")

    def _ok(self) -> None:
        label = self.var_label.get().strip()
        name = self.var_name.get().strip()
        email = self.var_email.get().strip()

        if not label:
            return self._fail("请填写方案名称。", self.entry_label)
        if label.casefold() in RESERVED_LABELS:
            return self._fail("“settings”和“default”是保留名称，请换一个。", self.entry_label)
        if label.casefold().startswith(PROXY_PREFIX):
            return self._fail("方案名称不能以 proxy: 开头（这是代理方案的保留前缀）。", self.entry_label)
        if label.casefold() in self._taken and label != self._original:
            return self._fail(f"已存在同名方案“{label}”，请换一个名称。", self.entry_label)
        if any(ch in label for ch in "[]\r\n"):
            return self._fail("方案名称不能包含方括号或换行符。", self.entry_label)
        if not name:
            return self._fail("请填写 user.name。", self.entry_name)
        if not is_valid_email(email):
            return self._fail("user.email 格式不正确，例如 name@example.com。", self.entry_email)

        self.result = (label, name, email)
        self.destroy()

    def _fail(self, message: str, widget) -> None:
        self.error_var.set(message)
        widget.focus_set()
        try:
            widget.select_range(0, "end")
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


# ---------------------------------------------------------------------------
# 代理设置窗口
# ---------------------------------------------------------------------------

class ProxyPresetDialog(tk.Toplevel):
    """新增 / 编辑常用代理方案。"""

    def __init__(self, parent, title, *, label="", address="", username="",
                 password="", taken_labels=(), original_label=""):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result = None
        self._taken = {lbl.casefold() for lbl in taken_labels}
        self._original = original_label

        address, embedded_user, embedded_pass = split_proxy_credentials(address)
        if embedded_user and not username:
            username, password = embedded_user, embedded_pass

        body = ttk.Frame(self, padding=(18, 16))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)

        self.var_label = tk.StringVar(value=label)
        self.var_address = tk.StringVar(value=address)
        self.var_username = tk.StringVar(value=username)
        self.var_password = tk.StringVar(value=password)
        self.var_show_password = tk.BooleanVar(value=False)
        self.error_var = tk.StringVar(value="")

        ttk.Label(body, text="方案名称").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_label = ttk.Entry(body, textvariable=self.var_label, width=40)
        self.entry_label.grid(row=0, column=1, sticky="ew", pady=6)

        ttk.Label(body, text="代理地址").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_address = ttk.Entry(body, textvariable=self.var_address, width=40)
        self.entry_address.grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Label(body, text="用户名").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_username = ttk.Entry(body, textvariable=self.var_username, width=40)
        self.entry_username.grid(row=2, column=1, sticky="ew", pady=6)

        ttk.Label(body, text="密码").grid(row=3, column=0, sticky="w", padx=(0, 12), pady=6)
        self.entry_password = ttk.Entry(
            body, textvariable=self.var_password, width=40, show="*"
        )
        self.entry_password.grid(row=3, column=1, sticky="ew", pady=6)
        ttk.Checkbutton(
            body,
            text="显示密码",
            variable=self.var_show_password,
            command=self._toggle_password,
        ).grid(row=3, column=2, sticky="w", padx=(8, 0))

        ttk.Label(
            body,
            text="支持 http://host:port、socks5://host:port；用户名和密码可留空；"
                 "地址留空表示直连（不使用代理）。",
            foreground="#6b7280",
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))

        ttk.Label(body, textvariable=self.error_var, foreground="#b00020").grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="取消", width=9, command=self._cancel).pack(side="right")
        ttk.Button(buttons, text="确定", width=9, style="Accent.TButton",
                   command=self._ok).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        self.update_idletasks()
        self._center(parent)
        self.grab_set()
        self.entry_label.focus_set()
        self.entry_label.selection_range(0, "end")
        self.wait_window(self)

    def _toggle_password(self) -> None:
        self.entry_password.configure(show="" if self.var_show_password.get() else "*")

    def _center(self, parent) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        self.geometry(f"+{px + (pw - width) // 2}+{py + (ph - height) // 3}")

    def _ok(self) -> None:
        label = self.var_label.get().strip()
        address = self.var_address.get().strip()
        username = self.var_username.get().strip()
        password = self.var_password.get()

        if not label:
            return self._fail("请填写方案名称。", self.entry_label)
        if any(ch in label for ch in "[]\r\n"):
            return self._fail("方案名称不能包含方括号或换行符。", self.entry_label)
        if label.casefold().startswith(PROXY_PREFIX):
            return self._fail("方案名称不能以 proxy: 开头。", self.entry_label)
        if label.casefold() in self._taken and label != self._original:
            return self._fail(f"已存在同名代理方案“{label}”，请换一个名称。", self.entry_label)

        address, embedded_user, embedded_pass = split_proxy_credentials(address)
        if embedded_user and not username:
            username, password = embedded_user, embedded_pass
        if not is_valid_proxy(address):
            return self._fail(
                "代理地址格式不正确，例如 127.0.0.1:7890 或 socks5://127.0.0.1:1080。",
                self.entry_address,
            )
        if "\r" in username + password or "\n" in username + password:
            return self._fail("用户名和密码不能包含换行符。", self.entry_password)

        self.result = (label, address, username, password)
        self.destroy()

    def _fail(self, message: str, widget) -> None:
        self.error_var.set(message)
        widget.focus_set()
        try:
            widget.select_range(0, "end")
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


class ProxyWindow(tk.Toplevel):
    """查看 / 设置 git 代理，并检测系统与环境变量里的代理。"""

    def __init__(self, app):
        super().__init__(app.master)
        self.app = app
        self.store = app.store
        self.scale = dpi_scale(self)
        self.font_family = preferred_font_family(self)
        self.detect_rows: dict[str, tuple[str, str]] = {}
        self.preset_rows: dict[str, str] = {}

        self.title("Git 代理设置")
        self.transient(app.master)
        self.geometry(f"{int(800 * self.scale)}x{int(780 * self.scale)}")
        self.minsize(int(720 * self.scale), int(700 * self.scale))

        self.var_http = tk.StringVar()
        self.var_address = tk.StringVar()
        self.var_username = tk.StringVar()
        self.var_password = tk.StringVar()
        self.var_show_password = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="就绪")

        self._build_ui()
        self.refresh_all()
        self.update_idletasks()
        self._center(app.master)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())

    # -- 界面 ---------------------------------------------------------------
    def _build_ui(self) -> None:
        pad = int(14 * self.scale)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        current = ttk.LabelFrame(self, text=" 当前 git 代理 ", padding=(14, 10))
        current.grid(row=0, column=0, sticky="ew", padx=pad, pady=(pad, 0))
        current.columnconfigure(1, weight=1)

        ttk.Label(current, text="http.proxy（http / https 共用）", foreground="#4b5563").grid(
            row=0, column=0, sticky="w", padx=(0, 14), pady=3
        )
        ttk.Label(current, textvariable=self.var_http, font=(self.font_family, 11, "bold")).grid(
            row=0, column=1, sticky="w", pady=3
        )
        ttk.Button(current, text="刷新", width=8, command=self.refresh_all).grid(
            row=0, column=2, sticky="e", padx=(14, 0)
        )

        setting = ttk.LabelFrame(self, text=" 设置代理 ", padding=(14, 10))
        setting.grid(row=1, column=0, sticky="ew", padx=pad, pady=(12, 0))
        setting.columnconfigure(1, weight=1)

        ttk.Label(setting, text="代理地址").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.address_entry = ttk.Entry(setting, textvariable=self.var_address)
        self.address_entry.grid(row=0, column=1, sticky="ew")
        ttk.Button(setting, text="应用到 git", style="Accent.TButton",
                   command=self.apply_address).grid(row=0, column=2, padx=(8, 0))
        ttk.Button(setting, text="清除代理", command=self.clear_proxy).grid(
            row=0, column=3, padx=(8, 0)
        )

        ttk.Label(setting, text="用户名").grid(row=1, column=0, sticky="w", padx=(0, 10),
                                             pady=(8, 0))
        self.username_entry = ttk.Entry(setting, textvariable=self.var_username)
        self.username_entry.grid(row=1, column=1, sticky="ew", pady=(8, 0))

        ttk.Label(setting, text="密码").grid(row=2, column=0, sticky="w", padx=(0, 10),
                                           pady=(6, 0))
        self.password_entry = ttk.Entry(setting, textvariable=self.var_password, show="*")
        self.password_entry.grid(row=2, column=1, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(
            setting,
            text="显示密码",
            variable=self.var_show_password,
            command=self._toggle_password,
        ).grid(row=2, column=2, sticky="w", padx=(8, 0), pady=(6, 0))

        ttk.Label(
            setting,
            text="地址里的 http:// / socks5:// 表示与代理通信的协议；git 统一写入 http.proxy，"
                 "http:// 与 https:// 仓库都会生效。留空或填 none 表示直连；"
                 "账号密码会以明文写入 .gitconfig。",
            foreground="#6b7280",
            wraplength=int(700 * self.scale),
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(8, 0))

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=2, column=0, sticky="nsew", padx=pad, pady=(12, 0))
        self._build_detect_tab()
        self._build_preset_tab()

        status = ttk.Frame(self)
        status.grid(row=3, column=0, sticky="ew", padx=pad, pady=(10, pad))
        status.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(status, textvariable=self.status_var, foreground="#4b5563")
        self.status_label.grid(row=0, column=0, sticky="w")
        ttk.Button(status, text="关闭", command=self._close).grid(row=0, column=1)

    def _build_detect_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(10, 10))
        self.notebook.add(tab, text="系统与 git 检测")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)

        wrap = ttk.Frame(tab)
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        self.detect_tree = ttk.Treeview(
            wrap, columns=("source", "address"), show="headings", selectmode="browse"
        )
        self.detect_tree.heading("source", text="来源", anchor="w")
        self.detect_tree.heading("address", text="代理地址", anchor="w")
        self.detect_tree.column("source", width=int(320 * self.scale), anchor="w", stretch=False)
        self.detect_tree.column("address", width=int(620 * self.scale), anchor="w")
        self.detect_tree.grid(row=0, column=0, sticky="nsew")

        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.detect_tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        hbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.detect_tree.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self.detect_tree.configure(yscrollcommand=bar.set, xscrollcommand=hbar.set)
        self.detect_tree.bind("<Double-1>", lambda _e: self.fill_from_detect())

        actions = ttk.Frame(tab)
        actions.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="重新检测", command=self.refresh_detect).pack(side="left")
        ttk.Button(actions, text="填入地址框", command=self.fill_from_detect).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="直接应用选中代理", command=self.apply_from_detect).pack(
            side="left", padx=(8, 0)
        )

    def _build_preset_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(10, 10))
        self.notebook.add(tab, text="常用代理（config.ini）")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)

        wrap = ttk.Frame(tab)
        wrap.grid(row=0, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        self.preset_tree = ttk.Treeview(
            wrap, columns=("state", "label", "address"), show="headings", selectmode="browse"
        )
        self.preset_tree.heading("state", text="状态", anchor="center")
        self.preset_tree.heading("label", text="方案名称", anchor="w")
        self.preset_tree.heading("address", text="代理地址", anchor="w")
        self.preset_tree.column("state", width=int(90 * self.scale), anchor="center", stretch=False)
        self.preset_tree.column("label", width=int(180 * self.scale), anchor="w", stretch=False)
        self.preset_tree.column("address", width=int(560 * self.scale), anchor="w")
        self.preset_tree.grid(row=0, column=0, sticky="nsew")

        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.preset_tree.yview)
        bar.grid(row=0, column=1, sticky="ns")
        hbar = ttk.Scrollbar(wrap, orient="horizontal", command=self.preset_tree.xview)
        hbar.grid(row=1, column=0, sticky="ew")
        self.preset_tree.configure(yscrollcommand=bar.set, xscrollcommand=hbar.set)
        self.preset_tree.bind("<Double-1>", lambda _e: self.apply_preset())

        actions = ttk.Frame(tab)
        actions.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="应用选中代理", style="Accent.TButton",
                   command=self.apply_preset).pack(side="left")
        ttk.Button(actions, text="新增", width=8, command=self.add_preset).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="编辑", width=8, command=self.edit_preset).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="删除", width=8, command=self.delete_preset).pack(
            side="left", padx=(8, 0)
        )

    # -- 刷新 ---------------------------------------------------------------
    def refresh_all(self) -> None:
        try:
            self.store.load()
        except RuntimeError as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
        self.refresh_detect()
        self.refresh_current()
        self.refresh_presets()

    def refresh_current(self) -> None:
        try:
            http_proxy = read_git_proxy()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取 git 代理失败：\n{exc}", parent=self)
            http_proxy = ""
        self.var_http.set(http_proxy or "（未设置）")

    def refresh_detect(self) -> None:
        for item in self.detect_tree.get_children():
            self.detect_tree.delete(item)
        self.detect_rows.clear()
        try:
            rows = detect_proxies()
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"检测代理失败：\n{exc}", parent=self)
            rows = []

        for index, (source, value) in enumerate(rows):
            iid = f"d{index}"
            self.detect_rows[iid] = (source, value)
            self.detect_tree.insert("", "end", iid=iid, values=(source, value))

        if not rows:
            self.set_status("未检测到系统或 git 代理设置。")
        else:
            self.set_status(f"检测到 {len(rows)} 条代理设置。")

    def refresh_presets(self) -> None:
        selected = self.selected_preset()
        for item in self.preset_tree.get_children():
            self.preset_tree.delete(item)
        self.preset_rows.clear()

        try:
            http_proxy = read_git_proxy()
        except Exception:  # noqa: BLE001
            http_proxy = ""
        current = normalize_proxy(http_proxy)

        last = self.store.last_proxy()
        for index, profile in enumerate(self.store.proxy_profiles()):
            iid = f"p{index}"
            self.preset_rows[iid] = profile.label
            if current and normalize_proxy(profile.url()) == current:
                state = "当前"
            elif profile.label == last:
                state = "上次使用"
            else:
                state = ""
            shown = build_proxy_url(profile.address, profile.username, "")
            self.preset_tree.insert("", "end", iid=iid, values=(state, profile.label, shown))

        if selected:
            for iid, label in self.preset_rows.items():
                if label == selected:
                    self.preset_tree.selection_set(iid)
                    self.preset_tree.focus(iid)
                    break
        elif self.preset_rows:
            first = next(iter(self.preset_rows))
            self.preset_tree.selection_set(first)
            self.preset_tree.focus(first)

    def set_status(self, text: str, tone: str = "info") -> None:
        colors = {
            "info": "#4b5563",
            "success": "#0f7a33",
            "error": "#b00020",
            "warn": "#b45309",
        }
        self.status_var.set(text)
        self.status_label.configure(foreground=colors.get(tone, colors["info"]))

    # -- 操作 ---------------------------------------------------------------
    def _toggle_password(self) -> None:
        self.password_entry.configure(show="" if self.var_show_password.get() else "*")

    def _fill_address_fields(self, value: str) -> None:
        """把带认证信息的地址拆到地址 / 用户名 / 密码三个输入框。"""
        base, username, password = split_proxy_credentials(value)
        self.var_address.set(base)
        self.var_username.set(username)
        self.var_password.set(password)

    def apply_address(self) -> None:
        address = self.var_address.get().strip()
        username = self.var_username.get().strip()
        password = self.var_password.get()

        base, embedded_user, embedded_pass = split_proxy_credentials(address)
        if embedded_user:
            if not username:
                username, password = embedded_user, embedded_pass
            address = base
            self.var_address.set(address)

        if not is_valid_proxy(address):
            messagebox.showerror(
                APP_TITLE,
                "代理地址格式不正确，例如 127.0.0.1:7890 或 socks5://127.0.0.1:1080。",
                parent=self,
            )
            return
        try:
            value = apply_git_proxy(address, username, password)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"写入 git 代理失败：\n{exc}", parent=self)
            self.set_status("写入失败。", tone="error")
            return

        self.refresh_detect()
        self.refresh_current()
        self.refresh_presets()
        if not value:
            self.set_status("已清除 git 代理设置（改为直连）。", tone="success")
            self.app.set_status("已清除 git 代理设置。", tone="success")
            return

        self.set_status(
            f"已设置 http.proxy：{value}（http:// 与 https:// 仓库都会使用）",
            tone="success",
        )
        self.app.set_status("git 代理已设置（http 与 https 仓库都生效）", tone="success")

    def clear_proxy(self) -> None:
        self.var_address.set("")
        self.var_username.set("")
        self.var_password.set("")
        self.apply_address()

    def _selected_detect_value(self) -> str:
        selection = self.detect_tree.selection()
        if not selection:
            return ""
        source, value = self.detect_rows.get(selection[0], ("", ""))
        if "自动配置" in source:
            messagebox.showinfo(
                APP_TITLE,
                "这条是自动配置脚本（PAC）地址，需要下载脚本后按规则使用，不能直接当代理。",
                parent=self,
            )
            return ""
        return value

    def fill_from_detect(self) -> None:
        value = self._selected_detect_value()
        if not value:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一条代理设置。", parent=self)
            return
        self._fill_address_fields(value)
        self.address_entry.focus_set()
        self.address_entry.select_range(0, "end")
        self.set_status(f"已填入地址：{self.var_address.get()}")

    def apply_from_detect(self) -> None:
        value = self._selected_detect_value()
        if not value:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一条代理设置。", parent=self)
            return
        self._fill_address_fields(value)
        self.apply_address()

    def selected_preset(self) -> str:
        selection = self.preset_tree.selection()
        if not selection:
            return ""
        return self.preset_rows.get(selection[0], "")

    def apply_preset(self) -> None:
        label = self.selected_preset()
        if not label:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一个代理方案。", parent=self)
            return
        try:
            profile = self.store.get_proxy(label)
        except KeyError:
            messagebox.showwarning(APP_TITLE, "该代理方案已不存在，请刷新后重试。", parent=self)
            return
        self.var_address.set(profile.address)
        self.var_username.set(profile.username)
        self.var_password.set(profile.password)
        self.apply_address()
        try:
            self.store.set_last_proxy(label)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"写入 config.ini 失败：\n{exc}", parent=self)
        self.refresh_presets()
        self.set_status(f"已应用代理方案“{label}”。", tone="success")

    def add_preset(self) -> None:
        dialog = ProxyPresetDialog(
            self, "新增代理方案",
            address=self.var_address.get().strip(),
            username=self.var_username.get().strip(),
            password=self.var_password.get(),
            taken_labels=[p.label for p in self.store.proxy_profiles()],
        )
        if dialog.result:
            label, address, username, password = dialog.result
            if not self._save_preset(label, address, username, password):
                return
            self.refresh_presets()
            self._select_preset(label)
            self.set_status(f"已新增代理方案“{label}”。", tone="success")

    def edit_preset(self) -> None:
        label = self.selected_preset()
        if not label:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一个代理方案。", parent=self)
            return
        profile = self.store.get_proxy(label)
        dialog = ProxyPresetDialog(
            self, "编辑代理方案",
            label=label, address=profile.address,
            username=profile.username, password=profile.password,
            taken_labels=[p.label for p in self.store.proxy_profiles() if p.label != label],
            original_label=label,
        )
        if dialog.result:
            new_label, new_address, new_user, new_pass = dialog.result
            if not self._save_preset(new_label, new_address, new_user, new_pass,
                                     old_label=label):
                return
            self.refresh_presets()
            self._select_preset(new_label)
            self.set_status(f"已保存代理方案“{new_label}”。", tone="success")

    def delete_preset(self) -> None:
        label = self.selected_preset()
        if not label:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一个代理方案。", parent=self)
            return
        if not messagebox.askyesno(
            APP_TITLE,
            f"确定删除代理方案“{label}”吗？\n（只会从 config.ini 移除，不影响当前 git 代理设置。）",
            parent=self,
        ):
            return
        try:
            self.store.delete_proxy(label)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"写入 config.ini 失败：\n{exc}", parent=self)
            return
        self.refresh_presets()
        self.set_status(f"已删除代理方案“{label}”。", tone="success")

    def _save_preset(self, label: str, address: str, username: str = "",
                     password: str = "", old_label: str = "") -> bool:
        try:
            self.store.save_proxy(label, address, username, password, old_label=old_label)
            return True
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"写入 config.ini 失败：\n{exc}", parent=self)
            self.set_status("config.ini 写入失败，请检查文件权限。", tone="error")
            return False

    def _select_preset(self, label: str) -> None:
        for iid, value in self.preset_rows.items():
            if value == label:
                self.preset_tree.selection_set(iid)
                self.preset_tree.focus(iid)
                self.preset_tree.see(iid)
                return

    def _center(self, parent) -> None:
        width, height = self.winfo_width(), self.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - width) // 2
        y = py + max(0, (ph - height) // 3)
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def _close(self) -> None:
        self.app.proxy_window = None
        self.destroy()


# ---------------------------------------------------------------------------
# 主界面
# ---------------------------------------------------------------------------

class GitConfigManager(ttk.Frame):
    def __init__(self, master: tk.Tk, config_path: Path = DEFAULT_CONFIG_PATH):
        scale = dpi_scale(master)
        super().__init__(master, padding=(int(14 * scale), int(12 * scale)))
        self.master = master
        self.config_path = Path(config_path)
        self.store = ProfileStore(self.config_path)
        self.current_name = ""
        self.current_email = ""
        self.row_labels: dict[str, str] = {}
        self.proxy_window = None
        self.font_family = preferred_font_family(master)
        self.scale = dpi_scale(master)

        self.var_name = tk.StringVar()
        self.var_email = tk.StringVar()
        self.var_path = tk.StringVar()
        self.status_var = tk.StringVar(value="就绪")

        self._build_ui()
        self._bootstrap()

    # -- 构建界面 -----------------------------------------------------------
    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        # 当前配置卡片
        top = ttk.LabelFrame(self, text=" 当前 Git 配置 ", padding=(14, 10))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="user.name", foreground="#4b5563").grid(
            row=0, column=0, sticky="w", padx=(0, 14), pady=3
        )
        ttk.Label(top, textvariable=self.var_name, font=(self.font_family, 11, "bold")).grid(
            row=0, column=1, sticky="w", pady=3
        )
        ttk.Button(top, text="刷新", width=8, command=self.reload).grid(
            row=0, column=2, sticky="e", rowspan=2, padx=(14, 0)
        )

        ttk.Label(top, text="user.email", foreground="#4b5563").grid(
            row=1, column=0, sticky="w", padx=(0, 14), pady=3
        )
        ttk.Label(top, textvariable=self.var_email, font=(self.font_family, 11)).grid(
            row=1, column=1, sticky="w", pady=3
        )

        ttk.Label(top, text="配置文件", foreground="#4b5563").grid(
            row=2, column=0, sticky="w", padx=(0, 14), pady=(8, 0)
        )
        ttk.Label(
            top, textvariable=self.var_path, foreground="#6b7280", font=(self.font_family, 9)
        ).grid(row=2, column=1, columnspan=2, sticky="w", pady=(8, 0))

        # 方案列表
        mid = ttk.LabelFrame(self, text=" 身份方案（config.ini） ", padding=(10, 10))
        mid.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        mid.columnconfigure(0, weight=1)
        mid.rowconfigure(0, weight=1)

        tree_wrap = ttk.Frame(mid)
        tree_wrap.grid(row=0, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        columns = ("state", "label", "name", "email")
        self.tree = ttk.Treeview(
            tree_wrap, columns=columns, show="headings", selectmode="browse"
        )
        self.tree.heading("state", text="状态")
        self.tree.heading("label", text="方案名称")
        self.tree.heading("name", text="user.name")
        self.tree.heading("email", text="user.email")
        self.tree.column("state", width=int(78 * self.scale), anchor="center", stretch=False)
        self.tree.column("label", width=int(170 * self.scale), anchor="w", stretch=False)
        self.tree.column("name", width=int(200 * self.scale), anchor="w")
        self.tree.column("email", width=int(280 * self.scale), anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.tag_configure("active", background="#e7f6ea")

        scrollbar = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<Double-1>", lambda _e: self.apply_selected())
        self.tree.bind("<Return>", lambda _e: self.apply_selected())
        self.tree.bind("<Button-3>", self._popup_menu)
        self.tree.bind("<Button-2>", self._popup_menu)
        self.tree.bind("<Control-Button-1>", self._popup_menu)

        actions = ttk.Frame(mid)
        actions.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(actions, text="应用选中方案", style="Accent.TButton",
                   command=self.apply_selected).pack(side="left")
        ttk.Button(actions, text="新建方案", command=self.add_profile).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="编辑", width=8, command=self.edit_profile).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="删除", width=8, command=self.delete_profile).pack(
            side="left", padx=(8, 0)
        )
        ttk.Separator(actions, orient="vertical").pack(
            side="left", fill="y", padx=12, pady=2
        )
        ttk.Button(
            actions, text="从当前配置新建", command=self.add_from_current
        ).pack(side="left")

        # 底部状态栏
        bottom = ttk.Frame(self)
        bottom.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        bottom.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(bottom, textvariable=self.status_var, foreground="#4b5563")
        self.status_label.grid(row=0, column=0, sticky="w")
        ttk.Button(bottom, text="代理设置", command=self.open_proxy).grid(
            row=0, column=1, padx=(8, 0)
        )
        ttk.Button(bottom, text="打开 config.ini", command=self.open_config_ini).grid(
            row=0, column=2, padx=(8, 0)
        )
        ttk.Button(bottom, text="打开 .gitconfig", command=self.open_gitconfig).grid(
            row=0, column=3, padx=(8, 0)
        )

        self.master.bind("<F5>", lambda _e: self.reload())
        self.master.bind("<Control-n>", lambda _e: self.add_profile())
        self.master.bind("<Command-n>", lambda _e: self.add_profile())
        self.tree.bind("<Delete>", lambda _e: self.delete_profile())

        # 右键菜单
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="应用此方案", command=self.apply_selected)
        self.menu.add_command(label="编辑", command=self.edit_profile)
        self.menu.add_command(label="删除", command=self.delete_profile)

    def _popup_menu(self, event) -> None:
        row = self.tree.identify_row(event.y)
        if not row:
            return
        self.tree.selection_set(row)
        self.tree.focus(row)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    # -- 启动与刷新 ---------------------------------------------------------
    def _bootstrap(self) -> None:
        self.refresh_current()
        if not self.store.profiles():
            if self.current_name and self.current_email:
                if self._save_config(
                    self.store.save_profile, "默认", self.current_name, self.current_email
                ):
                    self.refresh_tree()
                    self.set_status("已把当前 git 身份保存为方案“默认”。", tone="success")
            elif not git_executable():
                self.set_status("未检测到 git 命令，将直接读写 .gitconfig 文件。", tone="warn")
            else:
                self.set_status("尚未添加任何方案，点“新建方案”开始吧。")
        else:
            note = "" if git_executable() else "（未检测到 git，将直接编辑 .gitconfig）"
            self.set_status("就绪。双击方案即可应用。" + note)

    def reload(self) -> None:
        try:
            self.store.load()
        except RuntimeError as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self.master)
            return
        self.refresh_current()
        self.set_status("已重新读取当前 git 配置与 config.ini。")

    def refresh_current(self) -> None:
        try:
            name = read_git_config("user.name")
            email = read_git_config("user.email")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取 git 配置失败：{exc}", parent=self.master)
            name = email = ""
        self.current_name, self.current_email = name, email
        self.var_name.set(name or "（未设置）")
        self.var_email.set(email or "（未设置）")
        self.var_path.set(str(gitconfig_path()))
        self.refresh_tree()

    def refresh_tree(self) -> None:
        selected = self.selected_label()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.row_labels.clear()

        last = self.store.last_profile()
        for index, (label, name, email) in enumerate(self.store.profiles()):
            iid = f"row{index}"
            self.row_labels[iid] = label
            is_current = (
                bool(name or email)
                and name == self.current_name
                and email.lower() == self.current_email.lower()
            )
            state = "当前" if is_current else ("上次使用" if label == last else "")
            self.tree.insert(
                "", "end", iid=iid,
                values=(state, label, name, email),
                tags=("active",) if is_current else (),
            )

        if selected:
            for iid, label in self.row_labels.items():
                if label == selected:
                    self.tree.selection_set(iid)
                    self.tree.focus(iid)
                    break
        elif not self.tree.selection() and self.row_labels:
            first = next(iter(self.row_labels))
            self.tree.selection_set(first)
            self.tree.focus(first)

    def set_status(self, text: str, tone: str = "info") -> None:
        colors = {
            "info": "#4b5563",
            "success": "#0f7a33",
            "error": "#b00020",
            "warn": "#b45309",
        }
        self.status_var.set(text)
        color = colors.get(tone, colors["info"])
        if tone != "error" and not git_executable():
            color = colors["warn"]
        self.status_label.configure(foreground=color)

    # -- 选中与操作 ---------------------------------------------------------
    def selected_label(self) -> str:
        selection = self.tree.selection()
        if not selection:
            return ""
        return self.row_labels.get(selection[0], "")

    def _require_selection(self) -> str:
        label = self.selected_label()
        if not label:
            messagebox.showinfo(APP_TITLE, "请先在列表中选中一个方案。", parent=self.master)
        return label

    def apply_selected(self) -> None:
        label = self._require_selection()
        if not label:
            return
        try:
            name, email = self.store.get(label)
        except KeyError:
            messagebox.showwarning(APP_TITLE, "该方案已不存在，请刷新后重试。", parent=self.master)
            return
        if not name or not email:
            messagebox.showwarning(
                APP_TITLE, f"方案“{label}”的 name 或 email 为空，请先编辑补全。", parent=self.master
            )
            return

        try:
            set_git_config("user.name", name)
            set_git_config("user.email", email)
            self.store.set_last_profile(label)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"写入 git 配置失败：\n{exc}", parent=self.master)
            self.set_status("应用失败。", tone="error")
            return

        self.refresh_current()
        actual_name = read_git_config("user.name")
        actual_email = read_git_config("user.email")
        if actual_name == name and actual_email.lower() == email.lower():
            self.set_status(f"已应用“{label}”：{name} <{email}>", tone="success")
        else:
            self.set_status("写入后读取结果与预期不一致，请检查 .gitconfig 权限。", tone="error")

    def _save_config(self, action, *args, **kwargs) -> bool:
        """保存 config.ini，失败时提示而不是抛出异常。"""
        try:
            action(*args, **kwargs)
            return True
        except OSError as exc:
            messagebox.showerror(
                APP_TITLE, f"写入 config.ini 失败：\n{exc}", parent=self.master
            )
            self.set_status("config.ini 写入失败，请检查文件权限。", tone="error")
            return False

    def add_profile(self) -> None:
        dialog = ProfileDialog(
            self.master, "新建身份方案",
            taken_labels=[p[0] for p in self.store.profiles()],
        )
        if dialog.result:
            label, name, email = dialog.result
            if not self._save_config(self.store.save_profile, label, name, email):
                return
            self.refresh_tree()
            self.select_label(label)
            self.set_status(f"已新增方案“{label}”。", tone="success")

    def add_from_current(self) -> None:
        if not self.current_name and not self.current_email:
            messagebox.showinfo(
                APP_TITLE, "当前 .gitconfig 里没有可用的 user.name / user.email。", parent=self.master
            )
            return
        dialog = ProfileDialog(
            self.master, "从当前配置新建方案",
            name=self.current_name, email=self.current_email,
            taken_labels=[p[0] for p in self.store.profiles()],
        )
        if dialog.result:
            label, name, email = dialog.result
            if not self._save_config(self.store.save_profile, label, name, email):
                return
            self.refresh_tree()
            self.select_label(label)
            self.set_status(f"已把当前配置保存为方案“{label}”。", tone="success")

    def edit_profile(self) -> None:
        label = self._require_selection()
        if not label:
            return
        name, email = self.store.get(label)
        dialog = ProfileDialog(
            self.master, "编辑身份方案",
            label=label, name=name, email=email,
            taken_labels=[p[0] for p in self.store.profiles() if p[0] != label],
            original_label=label,
        )
        if dialog.result:
            new_label, new_name, new_email = dialog.result
            if not self._save_config(
                self.store.save_profile, new_label, new_name, new_email, old_label=label
            ):
                return
            self.refresh_tree()
            self.select_label(new_label)
            self.set_status(f"已保存方案“{new_label}”。", tone="success")

    def delete_profile(self) -> None:
        label = self._require_selection()
        if not label:
            return
        if not messagebox.askyesno(
            APP_TITLE, f"确定删除方案“{label}”吗？\n（只会从 config.ini 移除，不影响当前 git 配置。）",
            parent=self.master,
        ):
            return
        if not self._save_config(self.store.delete_profile, label):
            return
        self.refresh_tree()
        self.set_status(f"已删除方案“{label}”。", tone="success")

    def select_label(self, label: str) -> None:
        for iid, value in self.row_labels.items():
            if value == label:
                self.tree.selection_set(iid)
                self.tree.focus(iid)
                self.tree.see(iid)
                return

    # -- 打开文件 -----------------------------------------------------------
    def open_config_ini(self) -> None:
        try:
            open_path(self.config_path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc), parent=self.master)

    def open_gitconfig(self) -> None:
        try:
            open_path(gitconfig_path())
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, str(exc), parent=self.master)

    def open_proxy(self) -> None:
        if self.proxy_window is not None and self.proxy_window.winfo_exists():
            self.proxy_window.lift()
            self.proxy_window.focus_set()
            return
        self.proxy_window = ProxyWindow(self)


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------

def setup_style(root: tk.Tk) -> None:
    style = ttk.Style(root)
    scale = dpi_scale(root)
    for theme in ("vista", "winnative", "aqua", "clam", "default"):
        try:
            style.theme_use(theme)
            break
        except tk.TclError:
            continue

    family = preferred_font_family(root)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            font = tkfont.nametofont(name)
            font.configure(family=family, size=10)
        except tk.TclError:
            pass

    style.configure("TButton", padding=(int(10 * scale), int(5 * scale)))
    style.configure("Accent.TButton", font=(family, 10, "bold"))
    style.configure("Treeview", rowheight=int(30 * scale), font=(family, 10))
    style.configure("Treeview.Heading", font=(family, 10, "bold"))
    style.configure("TLabelframe.Label", font=(family, 10, "bold"))


def main() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法启动图形界面：{exc}", file=sys.stderr)
        print("请在有桌面环境的系统中运行，并确认已安装 tkinter。", file=sys.stderr)
        return

    root.title(APP_TITLE)
    scale = dpi_scale(root)
    root.geometry(f"{int(920 * scale)}x{int(620 * scale)}")
    root.minsize(int(840 * scale), int(560 * scale))
    setup_style(root)

    try:
        app = GitConfigManager(root)
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror(APP_TITLE, f"程序启动失败：\n{exc}")
        root.destroy()
        return
    app.pack(fill="both", expand=True)

    # 居中显示
    root.update_idletasks()
    x = (root.winfo_screenwidth() - root.winfo_width()) // 2
    y = (root.winfo_screenheight() - root.winfo_height()) // 3
    root.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    root.mainloop()


if __name__ == "__main__":
    main()
