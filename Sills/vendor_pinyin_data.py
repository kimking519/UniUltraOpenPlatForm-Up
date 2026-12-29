# -*- coding: utf-8 -*-
"""供应商拼音转换模块（基于 pypinyin 实时计算 + LRU 缓存，覆盖全量汉字与常见多音字）"""
from functools import lru_cache

try:
    from pypinyin import Style, lazy_pinyin, pinyin as _pypinyin_full
    _HAS_PYPINYIN = True
except Exception:
    _HAS_PYPINYIN = False

# 电子元器件供应商名常见多音字补充（如 晟: sheng/cheng、行: hang/xing、重: chong/zhong、长: chang/zhang、乐: le/yue）
_COMMON_POLYPHONES = {
    "晟": ("sheng", "cheng"),
    "行": ("hang", "xing"),
    "重": ("zhong", "chong"),
    "长": ("chang", "zhang"),
    "乐": ("le", "yue"),
    "厦": ("xia", "sha"),
    "单": ("shan", "dan"),
    "朝": ("chao", "zhao"),
    "盛": ("sheng", "cheng"),
    "和": ("he", "huo"),
    "发": ("fa",),
    "柏": ("bo", "bai"),
    "奇": ("qi", "ji"),
}


@lru_cache(maxsize=4096)
def get_name_pinyin(name: str) -> tuple[str, str]:
    """返回 (全拼串, 首字母串)；若名称含常见多音字，将在后方以空格附加备选读音，兼顾精确匹配与容错。"""
    text = (name or "").strip()
    if not text:
        return "", ""

    if _HAS_PYPINYIN:
        syls = lazy_pinyin(text, style=Style.NORMAL, errors="default")
        clean_syls = []
        for s in syls:
            al = "".join(c for c in str(s).lower() if c.isascii() and c.isalnum())
            if al:
                clean_syls.append(al)
        py_main = "".join(clean_syls)
        ini_main = "".join(s[0] for s in clean_syls if s)

        # 若含常见多音字（如 晟/行/重/长/乐/柏 等），补充备选全拼与首字母，避免多音字漏搜
        alt_pys = []
        alt_inis = []
        for idx, ch in enumerate(text):
            if ch in _COMMON_POLYPHONES and len(_COMMON_POLYPHONES[ch]) > 1:
                for alt_read in _COMMON_POLYPHONES[ch]:
                    # 构造仅替换该字符读音的备选串
                    raw_parts = []
                    for j, ch2 in enumerate(text):
                        if j == idx:
                            raw_parts.append(alt_read)
                        else:
                            p2 = lazy_pinyin(ch2, style=Style.NORMAL, errors="default")
                            raw_parts.append("".join(p2))
                    c2 = ["".join(c for c in str(s).lower() if c.isascii() and c.isalnum()) for s in raw_parts]
                    c2 = [s for s in c2 if s]
                    p_alt = "".join(c2)
                    i_alt = "".join(s[0] for s in c2 if s)
                    if p_alt and p_alt != py_main and p_alt not in alt_pys:
                        alt_pys.append(p_alt)
                    if i_alt and i_alt != ini_main and i_alt not in alt_inis:
                        alt_inis.append(i_alt)

        py_out = " ".join([py_main] + alt_pys) if alt_pys else py_main
        ini_out = " ".join([ini_main] + alt_inis) if alt_inis else ini_main
        return py_out, ini_out

    # 极端无 pypinyin 环境的降级兜底
    al = "".join(c for c in text.lower() if c.isascii() and c.isalnum())
    return al, al[:1]
