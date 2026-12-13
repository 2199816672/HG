"""Unity 资源读取（可选能力）。

UnityPy 是可选依赖；不可用时明确退回手工路径，不伪造界面。
序列化文件的回写会涉及 PPtr、类型树与压缩表，风险高，因此这里
一律标记为「只读」，符合 HG「读取覆盖不等于回写覆盖」的能力分级。
"""
from __future__ import annotations

import os

from ..models import Capability, Field, FieldKind, ParsedFile, kind_of
from .base import make_field, read_text

MANUAL_HINT = (
    "Unity 序列化文件的字段回写需要重建类型树与压缩表，HG 不自动改写。"
    "建议使用 UnityPy 脚本针对具体资源导出/导入，或使用对应游戏的存档编辑器；"
    "若数值写在 Assembly-CSharp.dll 的 IL 常量里，请用 dnSpy / ILSpy 定位。"
)


def parse_unity(path: str) -> ParsedFile:
    try:
        import UnityPy  # noqa: F401
    except ImportError:
        return ParsedFile(
            path, "unity", error="未安装 UnityPy，无法读取 Unity 资源",
            capability=Capability.MANUAL, manual_hint=MANUAL_HINT,
            meta={"manual": True, "optional_dep": "UnityPy"})
    try:
        import UnityPy
        env = UnityPy.load(path)
        fields: list[Field] = []
        count = 0
        for obj in env.objects:
            typename = getattr(getattr(obj, "type", None), "name", "")
            if typename not in ("MonoBehaviour", "TextAsset", "GameObject",
                                "MonoScript", "Material"):
                continue
            try:
                tree = obj.read_typetree()
            except Exception:
                continue
            if not isinstance(tree, dict):
                continue
            _walk(path, tree, f"{typename}#{count}", fields)
            count += 1
            if len(fields) >= 2000:
                break
        for f in fields:
            f.writable = False
            f.note = "Unity 序列化资源仅提供只读查看"
        return ParsedFile(
            path, "unity", fields, capability=Capability.READ,
            manual_hint=MANUAL_HINT,
            error="" if fields else "该资源包中没有可展示的标量字段",
            meta={"objects": count, "readonly": True})
    except Exception as e:
        return ParsedFile(path, "unity", error=f"Unity 资源读取失败：{e}",
                          capability=Capability.MANUAL, manual_hint=MANUAL_HINT,
                          meta={"manual": True})


def _walk(path, node, prefix, out):
    if len(out) >= 2000:
        return
    for key, value in node.items():
        logical = f"{prefix}.{key}"
        if isinstance(value, dict):
            _walk(path, value, logical, out)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value[:50]):
                if isinstance(v, (int, float, bool, str)) and not isinstance(v, bool) or isinstance(v, bool):
                    f = make_field(path, "unity", f"{logical}[{i}]", v, None)
                    f.kind = kind_of(v)
                    f.group = os.path.basename(path)
                    f.edit_kind = "binary"
                    out.append(f)
                elif isinstance(v, dict):
                    _walk(path, v, f"{logical}[{i}]", out)
        elif isinstance(value, (int, float, bool, str)) or value is None:
            if value is None:
                continue
            f = make_field(path, "unity", logical, value, None)
            f.kind = kind_of(value)
            f.group = os.path.basename(path)
            f.edit_kind = "binary"
            out.append(f)
