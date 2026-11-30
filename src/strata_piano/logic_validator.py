"""Strict chamber-music rehearsal diction & contradiction validator (chamber-music-diction SKILL)."""
from __future__ import annotations

import re
from dataclasses import dataclass

BANNED_PHRASES: tuple[str, ...] = (
    "緊張を高める",
    "余白を残して",
    "解決を待つ",
    "共鳴",
    "呼応",
    "寄り添う",
    "紡ぐ",
    "織りなす",
    "悲痛",
    "歓喜",
    "魂",
    "アルゴリズム",
    "回路",
    "静寂を切り裂く",
    "だろう",
    "かもしれない",
    "素晴らしい",
    "感動的",
    "美しい演奏",
    "ありがとう",
    "心の震え",
    "AIとして",
    "壮大",
    "ドラマチック",
    "魔法",
    "感情的",
    "詩的",
)

CONTRADICTION_PHRASES: tuple[str, ...] = (
    "長三度の空虚五度",
    "短三度の空虚五度",
    "三度を含む空虚五度",
    "単音の和音",
    "無音の強奏",
    "スタッカートのレガート",
    "ペダル無しの深い残響",
)

STYLE_PRESET_REGEX = re.compile(r"[ァ-ヶー一-龥A-Za-z0-9]{2,}風")
DECORATION_REGEX = re.compile(r"[!！♪★✨♫♬♡♥🎹🎻🔥✨🌟]+")
EMOJI_REGEX = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002600-\U000027BF"
    "]+",
    flags=re.UNICODE,
)


@dataclass(slots=True)
class MemoContext:
    """Concrete factual inputs used to build or repair a 40-65 char chamber-music note."""

    human_note_name: str
    interval_label_ja: str
    chord_symbol: str
    bass_note_name: str
    upper_note_name: str
    damper_cc64: int
    una_corda_cc67: int
    repetition_pass: int = 1
    rejected_reason_ja: str = ""


def detect_violations(text: str) -> list[str]:
    """Return every diction, contradiction, preset-word, or symbol violation found in text."""
    if not text or not text.strip():
        return ["empty_text"]
    violations: list[str] = []
    for phrase in BANNED_PHRASES:
        if phrase in text:
            violations.append(f"banned_phrase:{phrase}")
    for phrase in CONTRADICTION_PHRASES:
        if phrase in text:
            violations.append(f"contradiction:{phrase}")
    for m in STYLE_PRESET_REGEX.finditer(text):
        # Allow legitimate Japanese words ending in 風 like 対位法風? Wait: user banned 〇〇風 presets.
        violations.append(f"preset_style_suffix:{m.group(0)}")
    if DECORATION_REGEX.search(text):
        violations.append("forbidden_decoration_or_exclamation")
    if EMOJI_REGEX.search(text):
        violations.append("forbidden_emoji")
    return violations


def _sanitize_short_text(text: str) -> str:
    cleaned = DECORATION_REGEX.sub("", text)
    cleaned = EMOJI_REGEX.sub("", cleaned)
    cleaned = re.sub(r"\s+", "", cleaned)
    return cleaned.strip("。、,.") + "。" if cleaned else ""


def build_factual_memo(ctx: MemoContext) -> tuple[str, str]:
    """Construct a deterministic 40-65 character factual rehearsal memo and rejection note."""
    pedal_desc = f"右ペダル{ctx.damper_cc64}"
    if ctx.una_corda_cc67 >= 15:
        pedal_desc = f"左{ctx.una_corda_cc67}・右{ctx.damper_cc64}"

    if ctx.rejected_reason_ja:
        rej = ctx.rejected_reason_ja
    elif ctx.repetition_pass == 1:
        rej = "中域密集3度は主旋律と濁るため棄却"
    elif ctx.repetition_pass == 2:
        rej = "同度反復は停滞するため棄却"
    elif ctx.repetition_pass == 3:
        rej = "並進行重複は声部独立性を損なうため棄却"
    else:
        rej = "厚い低音重積は終止を塞ぐため棄却"

    rej = _sanitize_short_text(rej)
    if detect_violations(rej):
        rej = "中域密集配置は主旋律と濁るため棄却。"

    candidates = [
        f"{ctx.human_note_name}{ctx.interval_label_ja}に{ctx.chord_symbol}を配し、{rej.rstrip('。')}し{ctx.bass_note_name}と{ctx.upper_note_name}を{pedal_desc}で重ねる。",
        f"{ctx.human_note_name}に対し{rej.rstrip('。')}し、{ctx.chord_symbol}({ctx.bass_note_name}/{ctx.upper_note_name})を{pedal_desc}で配置。",
        f"{ctx.human_note_name}を捕捉。{rej.rstrip('。')}し{ctx.chord_symbol}と{ctx.bass_note_name}を{pedal_desc}で置く。",
    ]
    for memo in candidates:
        if 40 <= len(memo) <= 65 and not detect_violations(memo):
            return memo, rej

    # Exact length adjustment to stay strictly inside [40, 65]
    base = candidates[1]
    if len(base) > 65:
        base = base[:64].rstrip("、") + "。"
    while len(base) < 40:
        base = base.rstrip("。") + "（開離配置）。"
    if len(base) > 65:
        base = base[:64] + "。"
    return base, rej


def validate_and_normalize(
    analysis_ja: str,
    rejected_option_ja: str,
    ctx: MemoContext,
) -> tuple[str, str, list[str]]:
    """Validate LLM or rule-generated analysis_ja; repair automatically if any rule fails."""
    raw_analysis = (analysis_ja or "").strip()
    raw_rejected = (rejected_option_ja or "").strip()

    violations = detect_violations(raw_analysis)
    if raw_rejected:
        violations.extend(f"rejected:{v}" for v in detect_violations(raw_rejected))

    if not violations and 40 <= len(raw_analysis) <= 65:
        clean_rej = raw_rejected or build_factual_memo(ctx)[1]
        return raw_analysis, clean_rej, []

    if len(raw_analysis) < 40 or len(raw_analysis) > 65:
        violations.append(f"length_out_of_range:{len(raw_analysis)}")

    fallback_memo, fallback_rej = build_factual_memo(ctx)
    return fallback_memo, fallback_rej, violations
