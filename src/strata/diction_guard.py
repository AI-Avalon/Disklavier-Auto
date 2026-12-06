"""Chamber-music diction sanitizer: bans AI poetry, exclamations, emojis, and music theory contradictions."""
from __future__ import annotations

import re

BANNED_PHRASES: tuple[str, ...] = (
    "緊張を高める",
    "余白を残して",
    "解決を待つ",
    "共鳴",
    "呼応し",
    "寄り添う",
    "紡ぐ",
    "織りなす",
    "悲痛",
    "歓喜",
    "魂",
    "アルゴリズム",
    "回路",
    "静寂を切り裂く",
    "素晴らしい",
    "感動的",
    "美しい演奏",
    "ありがとう",
    "心の震え",
    "AIとして",
    "長三度の空虚五度",
    "短三度の空虚五度",
    "三度を含む空虚五度",
    "単音の和音",
    "無音の強奏",
    "スタッカートのレガート",
    "ペダル無しの深い残響",
)

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002600-\U000027BF"
    "\u266A\u266B\u2605\u2606\u2728"
    "]+",
    flags=re.UNICODE,
)


def validate_diction(text: str) -> list[str]:
    """Return list of diction violations found in Japanese text."""
    violations: list[str] = []
    for phrase in BANNED_PHRASES:
        if phrase in text:
            violations.append(f"banned_phrase:{phrase}")
    if "!" in text or "！" in text:
        violations.append("exclamation_mark")
    if _EMOJI_RE.search(text):
        violations.append("emoji_or_decorative_symbol")
    return violations


def sanitize_diction(text: str, fallback: str = "旋律の音域と拍節を検出し、低音バスと開離和声で支持する。") -> str:
    """Clean or replace text if it contains any banned AI-poem terms, exclamations, or emojis."""
    cleaned = text.replace("！", "。").replace("!", "。")
    cleaned = _EMOJI_RE.sub("", cleaned).strip()
    if not cleaned or validate_diction(cleaned):
        return fallback
    return cleaned
