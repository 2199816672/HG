"""RPG Maker MV 存档用的 lz-string 1.4.4 压缩/解压（纯 Python，无外部依赖）。

算法与 lz-string（WTFPL，Pieroxy）一致，只实现了 MV 需要的 Base64 变体。
"""
from __future__ import annotations

KEY = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
_INDEX = {c: i for i, c in enumerate(KEY)}


def _emit(value: int, bits: int, num_bits: int, state: dict):
    """按低位优先写 num_bits 个 bit，凑满 6 bit 输出一个 Base64 字符。"""
    val, pos, out = state["val"], state["pos"], state["out"]
    for _ in range(num_bits):
        val = (val << 1) | (value & 1)
        value >>= 1
        if pos == bits - 1:          # 原实现先判断再递增，第 6 位才输出
            pos = 0
            out.append(KEY[val])
            val = 0
        else:
            pos += 1
    state["val"], state["pos"] = val, pos


def compress_to_base64(text: str) -> str:
    if text is None:
        return ""
    dictionary: dict[str, int] = {}
    to_create: dict[str, bool] = {}
    w = ""
    enlarge = 2
    dict_size = 3
    num_bits = 2
    state = {"val": 0, "pos": 0, "out": []}

    def emit_marker_one():
        """原实现中 value=1 的 num_bits 位：第一位 1、其余 0（等价于 MSB 的 1）。"""
        val, pos, out = state["val"], state["pos"], state["out"]
        for i in range(num_bits):
            val = (val << 1) | (1 if i == 0 else 0)
            if pos == 5:
                pos = 0
                out.append(KEY[val])
                val = 0
            else:
                pos += 1
        state["val"], state["pos"] = val, pos

    def emit_w():
        nonlocal enlarge, num_bits
        if w in to_create:
            if ord(w[0]) < 256:
                _emit(0, 6, num_bits, state)
                _emit(ord(w[0]), 6, 8, state)
            else:
                emit_marker_one()
                _emit(ord(w[0]), 6, 16, state)
            enlarge -= 1                      # 原实现此分支额外递减一次
            if enlarge == 0:
                enlarge = 1 << num_bits
                num_bits += 1
            del to_create[w]
        else:
            _emit(dictionary[w], 6, num_bits, state)
        enlarge -= 1
        if enlarge == 0:
            enlarge = 1 << num_bits
            num_bits += 1

    for ch in text:
        if ch not in dictionary:
            dictionary[ch] = dict_size
            dict_size += 1
            to_create[ch] = True
        wc = w + ch
        if wc in dictionary:
            w = wc
        else:
            emit_w()
            dictionary[wc] = dict_size
            dict_size += 1
            w = ch
    if w:
        emit_w()
    enlarge -= 1
    if enlarge == 0:
        enlarge = 1 << num_bits
        num_bits += 1
    _emit(2, 6, num_bits, state)
    while True:
        state["val"] <<= 1
        if state["pos"] == 5:
            state["out"].append(KEY[state["val"]])
            break
        state["pos"] += 1
    out = "".join(state["out"])
    return out + "=" * ((4 - len(out) % 4) % 4)


def decompress_from_base64(text: str) -> str | None:
    if not text:
        return "" if text is None else None
    length = len(text)

    class Data:
        val = _INDEX[text[0]]
        pos = 32
        index = 1

    d = Data()
    dictionary: dict[int, str] = {}
    enlarge = 4
    dict_size = 4
    num_bits = 3

    def read(n: int) -> int:
        bits = 0
        power = 1
        maxpower = 1 << n
        while power != maxpower:
            resb = d.val & d.pos
            d.pos >>= 1
            if d.pos == 0:
                d.pos = 32
                d.val = _INDEX[text[d.index]]
                d.index += 1
            bits |= power if resb > 0 else 0
            power <<= 1
        return bits

    nxt = read(2)
    if nxt == 0:
        c = chr(read(8))
    elif nxt == 1:
        c = chr(read(16))
    elif nxt == 2:
        return ""
    else:
        return None
    dictionary[3] = c
    w = c
    result = [c]
    while True:
        if d.index > length:
            return ""
        code = read(num_bits)
        if code == 0:
            dictionary[dict_size] = chr(read(8))
            dict_size += 1
            code = dict_size - 1
            enlarge -= 1
        elif code == 1:
            dictionary[dict_size] = chr(read(16))
            dict_size += 1
            code = dict_size - 1
            enlarge -= 1
        elif code == 2:
            return "".join(result)
        if enlarge == 0:
            enlarge = 1 << num_bits
            num_bits += 1
        if code in dictionary:
            entry = dictionary[code]
        elif code == dict_size:
            entry = w + w[0]
        else:
            return None
        result.append(entry)
        dictionary[dict_size] = w + entry[0]
        dict_size += 1
        enlarge -= 1
        w = entry
        if enlarge == 0:
            enlarge = 1 << num_bits
            num_bits += 1
