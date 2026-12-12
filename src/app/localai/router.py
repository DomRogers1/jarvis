"""Lightweight prompt router.

Decides which model should answer *before* anything is loaded, using only the
prompt text and what we already know about each model (tags, measured tok/s,
whether it is loaded right now). No model inference is involved.
"""
import re

_CODE_RES = [
    (re.compile(r"```"), 3),
    (re.compile(r"Traceback \(most recent call last\)|^\s+at [\w.$]+\(.*\)$|error\s?(CS|C|TS)\d{3,5}", re.M), 3),
    (re.compile(r"^\s*(def |class |import |from \S+ import |#include|public |private |fn |func |package )", re.M), 2),
    (re.compile(r"[\w/\\-]+\.(py|js|jsx|ts|tsx|c|cc|cpp|h|hpp|rs|go|java|kt|cs|rb|php|swift|sql|sh|ps1|bat|json|ya?ml|toml|html|css|ipynb)\b", re.I), 2),
    (re.compile(r"\b(code|coding|program(ming)?|function|method|class|variable|compile[rd]?|debug|bug|refactor|"
                r"stack ?trace|exception|segfault|regex|algorithm|unit tests?|api|endpoint|script|"
                r"repo(sitory)?|git|docker|kubernetes|cmake|makefile|syntax|implement|snippet|library|"
                r"framework|npm|pip|cargo|sql|query)\b", re.I), 1),
    (re.compile(r"\b(python|javascript|typescript|rust|golang|c\+\+|c#|java|kotlin|swift|ruby|php|"
                r"bash|powershell|react|vue|django|flask|fastapi|node(\.js)?|html|css)(?!\w)", re.I), 2),
    (re.compile(r"[{}();]\s*$|=>|::|->|!=|==", re.M), 1),
]

CODING_THRESHOLD = 3


def classify(prompt: str) -> tuple[str, int]:
    score = 0
    for rx, w in _CODE_RES:
        n = len(rx.findall(prompt))
        if n:
            score += w * min(n, 3)
    return ("coding" if score >= CODING_THRESHOLD else "general"), score


def _speed(m: dict) -> float:
    ts = m.get("tok_s")
    if ts:
        return float(ts)
    # Unmeasured: rough guess from size (smaller files are usually faster),
    # with a bonus for MoE models whose active parameters are small.
    gb = m.get("size_bytes", 0) / 1e9 or 99
    moe = 3.0 if re.search(r"a3b|gpt-oss|moe|\d+x\d+b", m.get("filename", ""), re.I) else 1.0
    return moe * 100.0 / gb


def decide(prompt: str, models: list[dict], loaded_id: str | None) -> dict | None:
    """models: [{id, display_name, tags, tok_s, size_bytes, filename}]"""
    if not models:
        return None
    category, score = classify(prompt)
    by_id = {m["id"]: m for m in models}
    loaded = by_id.get(loaded_id) if loaded_id else None

    if category == "coding":
        coders = [m for m in models if "coding" in m.get("tags", [])]
        if coders:
            if loaded and loaded in coders:
                pick, why = loaded, "coding prompt; a coding model is already loaded"
            else:
                pick = max(coders, key=_speed)
                why = "coding prompt; fastest coding model"
        else:
            pick = loaded or max(models, key=_speed)
            why = "coding prompt, but no model is tagged for coding"
    else:
        if loaded:
            pick, why = loaded, "general prompt; using the loaded model (no reload)"
        else:
            general = [m for m in models if "general" in m.get("tags", [])] or models
            pick = max(general, key=_speed)
            why = "general prompt; fastest general model"
    return {"model_id": pick["id"], "category": category, "score": score, "reason": why}
