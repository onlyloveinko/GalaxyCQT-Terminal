"""界面令牌。不依赖 Qt，颜色和间距只在这里定义一次。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Tokens:
    canvas: str = "#0B0F14"
    panel: str = "#111821"
    raised: str = "#17212D"
    line: str = "#263342"
    text: str = "#E6EDF3"
    muted: str = "#91A0B2"
    dim: str = "#6E7E90"
    positive: str = "#26C281"
    negative: str = "#F05B64"
    accent: str = "#4C9AFF"
    warning: str = "#F0A34A"
    selection: str = "#1A2C44"
    space_2: int = 2
    space_4: int = 4
    space_6: int = 6
    space_8: int = 8
    font_dense: int = 11
    font_ui: int = 12
    font_title: int = 13
    font_sans: str = "Alibaba PuHuiTi 3.0"
    font_mono: str = "Alibaba PuHuiTi 3.0"


TOKENS = Tokens()
