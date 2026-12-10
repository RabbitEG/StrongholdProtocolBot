"""Bounded, versioned decision guidance for the local Stronghold bot."""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / ".agents" / "skills" / "stronghold-decision-analysis"
PUBLIC_PRIORS = SKILL_DIR / "references" / "domain-priors.json"
PRIVATE_PRIORS = ROOT / "data" / "domain-priors.local.json"
LOG = logging.getLogger(__name__)
MAX_PRIORS = 4
_MAX_BYTES = 24_000
_EVIDENCE_KINDS = {"user_experience", "community_guide", "experiment_default", "coverage_gap"}
_EXPERIMENT_KEYS = {
    "primary_layers", "secondary_layers", "secondary_layer_sweep", "primary_members", "secondary_members",
    "representative_aegir_layers",
}
_PATCH_HINT = re.compile(r"(?<!\d)\d{1,3}\.\d{1,3}\.\d{1,3}(?!\d)")
_SEQUENCE_HINT = re.compile(r"序列\s*(IV|III|II|I|[一二三四1-4])(?![IV\d])", re.IGNORECASE)
_SEQUENCES = {"1": "I", "2": "II", "3": "III", "4": "IV", "一": "I", "二": "II", "三": "III", "四": "IV"}


def read_decision_skill() -> str:
    try:
        content = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RuntimeError("无法读取卫戍协议领域决策技能文件") from exc
    _, boundary, body = content.partition("\n---\n")
    if not content.startswith("---\n") or not boundary or not body.strip():
        raise RuntimeError("卫戍协议领域决策技能文件缺少正文")
    return body.strip()


def _normalized(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def _sequence(text: str) -> str:
    value = _normalized(text).upper()
    return _SEQUENCES.get(value, value)


def _load(path: Path, *, private: bool) -> dict:
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError("priors file too large")
        bundle = json.loads(raw)
        if not isinstance(bundle, dict) or bundle.get("schema_version") != 1:
            raise ValueError("invalid priors schema")
        return bundle
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        LOG.warning("Ignoring malformed %s decision priors", "private" if private else "public")
        return {}


def _experiment(row: dict) -> dict:
    values = row.get("experiment")
    if row["evidence_kind"] != "experiment_default" or not isinstance(values, dict):
        return {}
    result = {}
    for key in sorted(_EXPERIMENT_KEYS & values.keys()):
        value = values[key]
        numbers = value if isinstance(value, list) else [value]
        if 1 <= len(numbers) <= 5 and all(type(number) is int and 0 <= number <= 10_000 for number in numbers):
            result[key] = value
    return result


def decision_priors(
    question: str,
    *,
    version: str | None,
    sequence: str | None = None,
    group_id: str | None = None,
    path: str | Path | None = None,
) -> list[dict]:
    """Select a few relevant summaries. Private entries require a matching group."""
    if not version or any(hint != version for hint in _PATCH_HINT.findall(question)):
        return []
    text = _normalized(question[:2500])
    requested_sequences = {_sequence(item) for item in _SEQUENCE_HINT.findall(text)}
    relevant_sequence = _sequence(sequence) if sequence else None
    matches: dict[str, tuple[tuple[int, int], dict]] = {}
    local_path = Path(path or os.getenv("STRONGHOLD_DOMAIN_PRIORS") or PRIVATE_PRIORS).expanduser()
    for private, source in ((False, PUBLIC_PRIORS), (True, local_path)):
        if private and not group_id:
            continue
        bundle = _load(source, private=private)
        candidate_sequence = bundle.get("sequence")
        if bundle.get("patch") != version or not isinstance(candidate_sequence, str):
            continue
        normalized_sequence = _sequence(candidate_sequence)
        if relevant_sequence and normalized_sequence != relevant_sequence:
            continue
        if requested_sequences - {normalized_sequence}:
            continue
        if private and (not bundle.get("group_id") or str(bundle["group_id"]) != group_id):
            continue
        rows = bundle.get("priors")
        if not isinstance(rows, list):
            continue
        for row in rows[:64]:
            if not isinstance(row, dict):
                continue
            entry_id, kind, statement, terms = (row.get(key) for key in ("id", "evidence_kind", "statement", "match_any"))
            if (
                not isinstance(entry_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", entry_id)
                or not isinstance(kind, str) or kind not in _EVIDENCE_KINDS
                or (kind == "user_experience" and not private)
                or not isinstance(statement, str) or not statement.strip()
                or not isinstance(terms, list)
            ):
                continue
            normalized_terms = {
                _normalized(term) for term in terms[:24] if isinstance(term, str) and 2 <= len(term.strip()) <= 30
            }
            score = sum(len(term) for term in normalized_terms if len(term) >= 2 and term in text)
            if not score:
                continue
            output = {"id": entry_id, "evidence_kind": kind, "statement": " ".join(statement.split())[:310]}
            experiment = _experiment(row)
            if experiment:
                output["experiment"] = experiment
            rank = (int(private), score)
            if entry_id not in matches or rank > matches[entry_id][0]:
                matches[entry_id] = (rank, output)
    return [entry for _, entry in sorted(matches.values(), key=lambda item: item[0], reverse=True)[:MAX_PRIORS]]
