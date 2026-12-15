"""Skill crystallization — the learning loop.

Clusters accumulated memories ([[storage]]), and for each big-enough cluster asks
the local model to synthesise ONE reusable SKILL.md ([[skills]]). Proposals pass a
quality + grounding gate; when a cluster already maps to a crystallized skill, the
rebuilt version is offered only if it scores STRICTLY HIGHER ("better or revert",
from modelscope/ultron). Fully offline — clustering and the gate are pure-Python
lexical; the one model call per eligible cluster is the only LLM use, and it is
user-triggered. Proposals are returned for the user to accept; nothing is saved
or executed automatically.
"""
import json
import re

from .storage import _mem_tokens

# The model is asked for strict JSON so we can gate before anything is saved.
SKILL_SYNTH_SYS = (
    "You turn a cluster of the user's related notes into ONE reusable skill — a "
    "procedure the assistant can follow next time the same kind of task comes up. "
    "Return ONLY a JSON object, no prose, no code fence: "
    '{"name": "<short title>", "description": "<one line: when to use it>", '
    '"body": "<markdown: a \\"When to use\\" line, then at least 3 numbered steps, '
    'with the concrete commands/paths/specifics and any gotchas from the notes>"}. '
    "Base it STRICTLY on the notes — do not invent facts, commands or values they do "
    "not contain. If the notes do not form one coherent reusable procedure, return {}."
)


def build_user_prompt(cluster: list) -> str:
    notes = "\n".join(f"- ({m.get('kind', 'note')}) {m['text']}" for m in cluster)
    return ("Related notes:\n" + notes +
            "\n\nSynthesise them into one reusable skill as the JSON object.")


def cluster_memories(mems: list, min_size: int = 4, sim: float = 0.4) -> list:
    """Greedy topical clustering by lexical containment: a memory joins a cluster
    when >= `sim` of its content tokens already appear in that cluster. Returns
    clusters (lists of memory dicts) with at least `min_size` members, largest first."""
    items = [(m, _mem_tokens(m.get("text", ""))) for m in mems]
    items = [(m, t) for m, t in items if t]
    clusters = []   # each: {"mems": [...], "tok": set}
    for m, t in items:
        best, best_score = None, 0.0
        for c in clusters:
            score = len(t & c["tok"]) / len(t)      # fraction of THIS note covered
            if score > best_score:
                best, best_score = c, score
        if best is not None and best_score >= sim:
            best["mems"].append(m)
            best["tok"] |= t
        else:
            clusters.append({"mems": [m], "tok": set(t)})
    big = [c["mems"] for c in clusters if len(c["mems"]) >= max(2, int(min_size))]
    big.sort(key=len, reverse=True)
    return big


def parse_proposal(text: str) -> dict:
    """Extract {name, description, body} from the model's JSON reply (tolerant)."""
    s = (text or "").strip()
    if "```" in s:
        s = re.sub(r"^```[a-zA-Z]*\n?|```$", "", s.strip("`\n ")).strip()
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b == -1 or b <= a:
        return {}
    try:
        d = json.loads(s[a:b + 1])
    except Exception:
        return {}
    if not isinstance(d, dict):
        return {}
    name = str(d.get("name") or "").strip()
    desc = str(d.get("description") or "").strip()
    body = str(d.get("body") or "").strip()
    return {"name": name, "description": desc, "body": body} if (name and body) else {}


def _has_structure(body: str) -> bool:
    steps = len(re.findall(r"(?m)^\s*(?:\d+\.|[-*]\s|step\b)", body or "", re.I))
    trigger = bool(re.search(r"when to use|use this|use when|trigger", body or "", re.I))
    return steps >= 3 and trigger


def coverage(cluster: list, body: str) -> float:
    """How much of the source notes' content appears in the skill body — a cheap
    grounding proxy. Low coverage means the model drifted from the notes."""
    src = set()
    for m in cluster:
        src |= _mem_tokens(m.get("text", ""))
    if not src:
        return 0.0
    return len(src & _mem_tokens(body)) / len(src)


def score(cluster: list, name: str, desc: str, body: str) -> float:
    """Single quality number for ranking and better-or-revert comparisons."""
    steps = len(re.findall(r"(?m)^\s*(?:\d+\.|[-*]\s|step\b)", body or "", re.I))
    cov = coverage(cluster, body)
    length = min(len(body or ""), 1500) / 1500.0
    return round(0.45 * cov + 0.35 * min(steps, 6) / 6.0 + 0.20 * length, 4)


def gate(cluster: list, prop: dict, min_coverage: float = 0.5) -> bool:
    body = prop.get("body", "")
    return (len(body) >= 150 and _has_structure(body)
            and coverage(cluster, body) >= float(min_coverage))


def _best_existing(cluster_tok: set, existing_skills: list):
    """The existing skill that best covers this cluster's tokens, and that coverage."""
    best, best_cov = None, 0.0
    for s in existing_skills or []:
        stok = _mem_tokens((s.get("name", "") + " " + s.get("description", "") + " " + s.get("body", "")))
        if not stok:
            continue
        cov = len(cluster_tok & stok) / len(cluster_tok) if cluster_tok else 0.0
        if cov > best_cov:
            best, best_cov = s, cov
    return best, best_cov


def run(mems: list, existing_skills: list, synth_fn, min_size: int = 4,
        min_coverage: float = 0.5, covered_thresh: float = 0.6) -> list:
    """Cluster memories and return skill PROPOSALS (nothing saved).

    synth_fn(system, user) -> model text. Called once per eligible cluster; not
    called at all when there are no clusters, so an idle scan costs no model time.
    Each proposal: {type:'new'|'update', slug?, name, description, body, score,
    coverage, source_ids, source_texts}.
    """
    proposals = []
    for cluster in cluster_memories(mems, min_size=min_size):
        cluster_tok = set()
        for m in cluster:
            cluster_tok |= _mem_tokens(m.get("text", ""))
        existing, cov_by_existing = _best_existing(cluster_tok, existing_skills)
        kind, slug = "new", None
        if existing and cov_by_existing >= covered_thresh:
            if existing.get("source") != "crystallized":
                continue                     # don't override the user's own skills
            kind, slug = "update", existing.get("slug")

        prop = parse_proposal(synth_fn(SKILL_SYNTH_SYS, build_user_prompt(cluster)) or "")
        if not prop or not gate(cluster, prop, min_coverage):
            continue
        new_score = score(cluster, prop["name"], prop["description"], prop["body"])

        if kind == "update":
            old_score = score(cluster, existing.get("name", ""),
                               existing.get("description", ""), existing.get("body", ""))
            if new_score <= old_score:
                continue                     # not strictly better -> revert (keep old)

        proposals.append({
            "type": kind, "slug": slug, "name": prop["name"],
            "description": prop["description"], "body": prop["body"],
            "score": new_score, "coverage": round(coverage(cluster, prop["body"]), 3),
            "source_ids": [m.get("id") for m in cluster],
            "source_texts": [m.get("text", "") for m in cluster],
        })
    return proposals
