"""解析器分发：给定路径，返回统一结构的 ParsedFile。"""
from __future__ import annotations

import os

from ..models import ParsedFile
from .tabular import parse_csv, parse_sqlite
from .text_formats import parse_json, parse_kv, parse_xml, parse_yaml

PARSER_LABELS = {
    "json": "JSON 配置",
    "yaml": "YAML 配置",
    "ini": "INI 配置",
    "toml": "TOML 配置",
    "kv": "键值文本",
    "xml": "XML 配置",
    "csv": "表格数据",
    "sqlite": "SQLite 数据库",
    "unity": "Unity 资源",
    "unreal": "Unreal 资源包",
}

EXT_MAP: dict[str, str] = {}


def _reg(exts, name):
    for e in exts:
        EXT_MAP[e] = name


_reg((".json", ".jsonc", ".geojson"), "json")
_reg((".yaml", ".yml"), "yaml")
_reg((".xml", ".plist", ".xsd", ".rss", ".svg"), "xml")
_reg((".ini", ".cfg", ".conf", ".properties", ".desktop"), "ini")
_reg((".toml",), "toml")
_reg((".env", ".txt", ".dat", ".sav", ".save"), "kv")
_reg((".csv", ".tsv", ".tab"), "csv")
_reg((".db", ".sqlite", ".sqlite3", ".db3", ".s3db"), "sqlite")
_reg((".asset", ".assets", ".bundle", ".unity3d", ".sharedassets"), "unity")
_reg((".pak", ".utoc", ".ucas"), "unreal")

# 明显不是玩家数据的文件名（避免把引擎/依赖配置误列为可改字段）
SKIP_NAMES = {
    "package.json", "package-lock.json", "manifest.json", "tsconfig.json",
    "settings.json", "launch.json", "tasks.json", "extensions.json",
    "project.json", "dependencies.json", "credits.json", "licenses.json",
    ".gitignore",
}


def parser_for(path: str) -> str | None:
    name = os.path.basename(path).lower()
    if name in SKIP_NAMES:
        return None
    return EXT_MAP.get(os.path.splitext(name)[1].lower())


def parse_file(path: str) -> ParsedFile:
    return _parse_file(path).stamp()


def _parse_file(path: str) -> ParsedFile:
    kind = parser_for(path)
    if not kind:
        return ParsedFile(path, "", error="该文件类型不在支持列表内")
    try:
        if kind == "json":
            return parse_json(path)
        if kind == "yaml":
            return parse_yaml(path)
        if kind == "xml":
            return parse_xml(path)
        if kind in ("ini", "toml", "kv"):
            return parse_kv(path, kind)
        if kind == "csv":
            return parse_csv(path)
        if kind == "sqlite":
            return parse_sqlite(path)
        if kind == "unity":
            from .unity_fmt import parse_unity
            return parse_unity(path)
        if kind == "unreal":
            return ParsedFile(
                path, "unreal", error="Unreal 资源包需要专用解包与密钥，HG 不自动处理",
                meta={"manual": True})
    except Exception as e:
        return ParsedFile(path, kind, error=f"解析异常：{type(e).__name__}: {e}")
    return ParsedFile(path, kind, error="暂未实现的解析器")


__all__ = ["parse_file", "parser_for", "EXT_MAP", "PARSER_LABELS", "SKIP_NAMES"]
