"""Offline, read-only publication gate for statement measurements and rules.

This checks documentary prerequisites, conservative direction and consistency;
it does not certify PDF transcription, legal doctrine, fund data or membership.
Hashes prove which local bytes were checked, not that their assertions are true.
No network, PIT writes, export writes, or historical publication-date inference
is performed. ``fetched_at`` is the observed availability bound when an explicit
``published_at`` is absent; a statement's period date is never availability.

Run with ``python -m saglama_engine.engine.publication --help``. JSON goes to
stdout; exit 1 means STOP-SHIP (integrity finding, or any finding with
``--strict``). Historical/reported rules remain untouched.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from ..ir import talimat
from .beyan_siniri import beyanli, faaliyet_geliri_baglar
from .dipnot import Lexicon, build_evidence, is_lexicon_file, load_notes, notes_path_for, parse_lexicon
from .fon_etiketi import fon_etiketlerini_uygula
from .errors import EngineError, RulesetError
from .faaliyet import is_faaliyet_sozlugu, load_sozluk as load_faaliyet_sozlugu
from .okuma import load_okuma_eksikleri, okuma_durumu
from .rulesets import parse_ruleset
from .screens import STATUS_ORDER, compute_olcum
from .statements import parse_statement, special_year_label, special_year_of

_ROOT = Path(__file__).resolve().parents[4]
_PIPELINE = _ROOT / "saglama" / "pipeline"
_SHA = re.compile(r"[0-9a-fA-F]{64}\Z")
_TIMESTAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\Z"
)


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.utcoffset() is not None else None
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _period(value: Any) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _number(value: Any) -> Decimal | None:
    if isinstance(value, dict):
        value = value.get("total", value.get("value"))
    if isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


# --------------------------------------------------------------------------- #
# Policy vs integrity (owner decision 2026-09-05):
# INTEGRITY findings (hash/source/recomputation/contract/count mismatches) block
# publication. POLICY findings describe known methodological limits that the
# product discloses on every page (unknown KAFİF 4B/D/G/J components, the
# dividend-based purification helper, legacy source clocks, an issuer-side unit
# conflict that leaves TRY amounts null, a parser-cache version behind the
# installed parser). They are recorded in the report and surfaced in the
# candidate's export_report, but they do not stop the release. ``--strict``
# restores the research behaviour where every finding blocks.
# --------------------------------------------------------------------------- #
POLICY_CODES = frozenset({
    "POSITIVE_NUMERATOR_B_UNPROVEN",
    "PUBLISHED_POSITIVE_NUMERATOR_UNPROVEN",
    "PURIFICATION_METHOD_UNSUPPORTED",
    "PURIFICATION_WITHOUT_MEASUREMENT",
    "TIMESTAMP_MISSING_OR_INVALID",
    "SOURCE_UNIT_CONFLICT",
    "PARSER_CACHE_STALE",
    "RULE_QUOTE_REPORTED",
    "RULE_PRIMARY_SOURCE_UNVERIFIED",
    "DEDUCTION_BOUND_UNLABELED",
})


@dataclass(frozen=True)
class PublicationFinding:
    code: str
    path: str
    sha256: str | None
    detail: str
    ticker: str | None = None
    period: str | None = None
    severity: str = "STOP-SHIP"

    @property
    def blocking(self) -> bool:
        return self.severity == "STOP-SHIP"


@dataclass
class PublicationAudit:
    decision_at: str
    counts: dict[str, int] = field(default_factory=dict)
    findings: list[PublicationFinding] = field(default_factory=list)
    files: list[dict[str, str]] = field(default_factory=list)

    strict: bool = False

    @property
    def blocked(self) -> bool:
        """STOP-SHIP: any integrity finding; in strict mode any finding at all."""
        if self.strict:
            return bool(self.findings)
        return any(f.blocking for f in self.findings)

    @property
    def policy_findings(self) -> list[PublicationFinding]:
        return [f for f in self.findings if not f.blocking]

    def to_dict(self) -> dict[str, Any]:
        return {
            "audit_version": "2",
            "evidence_status": "VERIFIED",
            "evidence_scope": "Local file/hash and contract checks only; no primary-text attestation.",
            "scope": "Parsed statement candidates, published stock measurements, executable rule evidence.",
            "decision_at": self.decision_at,
            "strict": self.strict,
            "blocked": self.blocked,
            "policy_mode": "strict: every finding blocks" if self.strict
                           else "integrity findings block; policy findings are disclosed, not blocking",
            "counts": self.counts,
            "finding_counts": dict(sorted(Counter(f.code for f in self.findings).items())),
            "integrity_finding_count": sum(1 for f in self.findings if f.blocking),
            "policy_finding_count": len(self.policy_findings),
            "files": self.files,
            "findings": [asdict(f) for f in self.findings],
        }


class _Audit:
    def __init__(self, repo_root: Path, raw_dirs: Sequence[Path], decision: datetime,
                 notes_dir: Path | None = None, curated_dir: Path | None = None):
        self.root = repo_root.resolve()
        # the curated list of incomplete reads (engine/okuma.py): the recomputation
        # derives each screen's read state, and so its certainty, as the exporter did
        self.okuma_eksikleri = load_okuma_eksikleri(Path(curated_dir)) if curated_dir is not None else []
        self.decision = decision
        self.report = PublicationAudit(decision.isoformat())
        self.hashes: dict[Path, str] = {}
        # note evidence (data/parsed/notes) + the lexicon found next to the rulesets:
        # the recomputation must see exactly what the exporter saw
        self.notes_dir = Path(notes_dir).resolve() if notes_dir is not None else None
        self.kafif_dir = self.notes_dir.parent / "kafif" if self.notes_dir is not None else None      # the read forms lie beside the notes
        self.lexicon: Lexicon | None = None
        self.by_name: dict[str, list[Path]] = defaultdict(list)
        self.by_sha: dict[str, list[Path]] = defaultdict(list)
        self.raw_files: list[Path] = []
        self.rule_objects: dict[str, Any] = {}
        self.rule_sources: dict[str, list[dict[str, Any]]] = {}
        self.manifest_fetches: dict[str, list[Any]] = defaultdict(list)
        self.indexed_all = False
        for raw in sorted({Path(p).resolve() for p in raw_dirs}):
            if not raw.is_dir():
                self.add("RAW_DIRECTORY_MISSING", raw, "Configured raw evidence directory is missing.")
                continue
            self.raw_files.extend(p for p in sorted(raw.rglob("*")) if p.is_file())
        self.raw_files = sorted(set(self.raw_files))
        manifests = [p for p in self.raw_files if p.name.endswith("manifest.json")]
        self.report.counts["raw_manifest_files"] = len(manifests)
        for path in self.raw_files:
            self.by_name[path.name].append(path)
        for path in manifests:
            data = self.read(path, manifest=True)
            if data is None:
                continue
            entries = data.get("entries", data.get("documents", []))
            if not isinstance(entries, list):
                self.add("MANIFEST_INVALID", path, "entries/documents must be a list.")
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                sha = entry.get("sha256")
                filename = entry.get("file", entry.get("name"))
                if isinstance(sha, str) and _SHA.fullmatch(sha) and isinstance(filename, str):
                    candidate = path.parent / filename
                    if candidate.is_file():
                        self.by_sha[sha.lower()].append(candidate.resolve())
                        if entry.get("http_status", 200) == 200:
                            self.manifest_fetches[sha.lower()].append(entry.get("fetched_at"))

    def digest(self, path: Path) -> str | None:
        path = path.resolve()
        if path not in self.hashes:
            try:
                with path.open("rb") as handle:
                    self.hashes[path] = hashlib.file_digest(handle, "sha256").hexdigest()
            except OSError:
                return None
        return self.hashes[path]

    def add(self, code: str, path: Path, detail: str, ticker: str | None = None,
            period: str | None = None) -> None:
        self.report.findings.append(PublicationFinding(
            code, str(path.resolve()), self.digest(path), detail, ticker, period,
            severity="POLICY" if code in POLICY_CODES else "STOP-SHIP",
        ))

    def read(self, path: Path, *, rules: bool = False, manifest: bool = False) -> dict[str, Any] | None:
        try:
            text = path.read_text(encoding="utf-8")
            value = yaml.safe_load(text) if rules else json.loads(text)
            if manifest and isinstance(value, list):
                # Existing curated-source archives store their fetch records as a bare list.
                value = {"entries": value}
            if not isinstance(value, dict):
                raise ValueError("top level must be an object")
            self.digest(path)
            return value
        except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
            self.add("FILE_UNREADABLE", path, str(exc))
            return None

    def time(self, value: Any, field_name: str, path: Path, ticker: str | None = None,
             period: str | None = None, *, limit: datetime | None = None) -> datetime | None:
        result = _timestamp(value)
        if result is None:
            self.add("TIMESTAMP_MISSING_OR_INVALID", path,
                     f"{field_name} requires an exact timezone-aware timestamp with seconds; got {value!r}.",
                     ticker, period)
        elif result > (limit or self.decision):
            self.add("KNOWN_AT_TIME_VIOLATION", path,
                     f"{field_name}={result.isoformat()} is after decision {(limit or self.decision).isoformat()}.",
                     ticker, period)
        return result

    def source(self, source: Any, path: Path, ticker: str | None, period: str | None,
               limit: datetime) -> str | None:
        if not isinstance(source, dict):
            self.add("SOURCE_MISSING", path, "Source must be an object.", ticker, period)
            return None
        fetched = self.time(source.get("fetched_at"), "source.fetched_at", path, ticker, period, limit=limit)
        published = None
        if "published_at" in source:
            published = self.time(source["published_at"], "source.published_at", path, ticker, period, limit=limit)
        if fetched and published and published > fetched:
            self.add("SOURCE_TIME_ORDER_INVALID", path, "published_at is after fetched_at.", ticker, period)
        end = _period(period)
        if end and fetched and end > fetched.date():
            self.add("PERIOD_AFTER_FETCH", path, "Statement period ends after source was fetched.", ticker, period)
        sha = source.get("sha256")
        if not isinstance(sha, str) or not _SHA.fullmatch(sha):
            self.add("SOURCE_HASH_MISSING_OR_INVALID", path, "Source requires a full SHA-256 digest.", ticker, period)
            return None
        sha = sha.lower()
        manifest_fetches = self.manifest_fetches.get(sha, [])
        if fetched and manifest_fetches and fetched not in [_timestamp(v) for v in manifest_fetches]:
            self.add("SOURCE_FETCH_MANIFEST_MISMATCH", path,
                     "Declared fetched_at does not match any exact successful archived fetch for this hash.", ticker, period)
        filename = source.get("file", source.get("path"))
        candidates: list[Path] = []
        if isinstance(filename, str) and filename:
            ref = Path(filename)
            direct = [ref] if ref.is_absolute() else [path.parent / ref, self.root / ref]
            direct = [p.resolve() for p in direct if p.is_file()]
            if direct:
                if any(self.digest(p) == sha for p in direct):
                    return sha
                self.add("SOURCE_HASH_MISMATCH", path,
                         f"Explicit source file {filename!r} does not match declared sha256={sha}.", ticker, period)
                return sha
            candidates.extend(self.by_name.get(ref.name, []))
        candidates.extend(self.by_sha.get(sha, []))
        if any(self.digest(p) == sha for p in candidates):
            return sha
        # Relocated/raw files without manifests are resolved by content, never URL guessing.
        if not self.indexed_all:
            for candidate in self.raw_files:
                actual = self.digest(candidate)
                if actual:
                    self.by_sha[actual].append(candidate)
            self.indexed_all = True
        if any(self.digest(p) == sha for p in self.by_sha.get(sha, [])):
            return sha
        self.add("SOURCE_FILE_UNRESOLVED", path,
                 f"No readable local source matches sha256={sha}; file={filename!r}.", ticker, period)
        return sha

    def sources(self, values: Any, path: Path, ticker: str, period: str | None,
                limit: datetime) -> set[str]:
        if not isinstance(values, list) or not values:
            self.add("SOURCE_MISSING", path, "Measurement requires a nonempty sources list.", ticker, period)
            return set()
        return {sha for value in values if (sha := self.source(value, path, ticker, period, limit))}

    def parsed(self, directory: Path) -> dict[str, list[dict[str, Any]]]:
        files = sorted(directory.glob("*.json"))
        self.report.counts.update(parsed_input_files=len(files), parsed_candidates=0, parsed_rejected=0)
        if not directory.is_dir():
            self.add("PARSED_DIRECTORY_MISSING", directory, "Parsed input directory is missing.")
        statements: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for path in files:
            data = self.read(path)
            if data is None:
                continue
            ticker = str(data.get("ticker", "")).upper()
            if not ticker:
                self.add("TICKER_MISSING", path, "Parsed statement has no ticker.")
            ir = "line_items" in data and "captions" not in data
            eligible = not ir or data.get("parse_confidence") == "full"
            self.report.counts["parsed_candidates" if eligible else "parsed_rejected"] += 1
            end_text = data.get("period_end", data.get("statement_date"))
            end = _period(end_text)
            label = data.get("period_label")
            if not label and end:
                label = f"{end.year}/" + ({3: "3A", 6: "6A", 9: "9A", 12: "Yıllık"}.get(end.month, f"{end.month:02d}"))
                if data.get("fiscal_note") and re.fullmatch(r"\d{4}/\d{2}", str(data.get("period", ""))):
                    label = special_year_label(data["period"], data.get("period_span"))
                if "-" not in label:
                    label = special_year_of(ticker, str(end_text)[:10]) or label
            record = {"path": path, "data": data, "period": end_text, "label": label,
                      "eligible": eligible, "hashes": set()}
            statements[ticker].append(record)
            if not eligible:
                continue  # An explicitly rejected parse may safely remain in the archive.
            if ir:
                from ..ir.parse import PARSER_VERSION

                if data.get("parser_version") != PARSER_VERSION:
                    self.add("PARSER_CACHE_STALE", path,
                             f"parser_version={data.get('parser_version')!r}; rerun fixed installed parser {PARSER_VERSION!r} on the pinned raw bytes.", ticker, end_text)
                if "bolumler" not in data:
                    self.add("SECTION_CHECK_MISSING", path,
                             "The balance sheet's lines were not checked against its totals (ir/bolumler.py); a lost debt line would pass unseen.", ticker, end_text)
            if end is None:
                self.add("STATEMENT_PERIOD_INVALID", path, "Statement period must be exact YYYY-MM-DD.", ticker)
            elif end > self.decision.date():
                self.add("KNOWN_AT_TIME_VIOLATION", path, "Statement period is after decision time.", ticker, end_text)
            decision = self.decision
            for time_key in ("parsed_at", "decision_at"):
                if time_key in data:
                    stamp = self.time(data[time_key], time_key, path, ticker, end_text)
                    if stamp:
                        decision = min(decision, stamp)
            values = [data.get("source")] if ir else data.get("sources")
            record["hashes"] = self.sources(values, path, ticker, end_text, decision)
            record["sources"] = values
            adjustments = data.get("adjustments") or {}
            b = adjustments.get("B") if isinstance(adjustments, dict) else None
            if not isinstance(b, dict) or b.get("exhaustive") is not True or _number(b) is None or _number(b) < 0:
                self.add("POSITIVE_NUMERATOR_B_UNPROVEN", path,
                         "B adds to (B+C-D)/E. Missing/non-exhaustive B cannot be assumed zero or advertised as an upper bound; prove complete B before publication.",
                         ticker, end_text)
            if not isinstance(data.get("line_items" if ir else "captions"), dict):
                self.add("STATEMENT_SHAPE_INVALID", path, "Statement requires captions or line_items mapping.", ticker, end_text)
            if "unit_conflict" in data and not isinstance(data["unit_conflict"], bool):
                self.add("STATEMENT_SHAPE_INVALID", path,
                         "unit_conflict must be an explicit boolean; truthy values cannot suppress known TRY amounts.", ticker, end_text)
            warnings = data.get("warnings", []) or []
            if not isinstance(warnings, list):
                self.add("STATEMENT_SHAPE_INVALID", path, "warnings must be a list.", ticker, end_text)
                warnings = []
            if data.get("unit_conflict") is True or any("conflicting unit" in str(w).casefold() for w in warnings):
                self.add("SOURCE_UNIT_CONFLICT", path,
                         "Conflicting source units can mix scales across statement pages; null TRY amounts do not prove that the published ratio uses one consistent scale.", ticker, end_text)
            if any("WITHOUT amounts" in str(w) for w in warnings):
                self.add("UNREADABLE_CAPTION", path, "Parser saw a caption without readable amounts; unknown is not zero.", ticker, end_text)
            try:
                record["statement"] = parse_statement(data, str(path))
            except (EngineError, ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
                self.add("STATEMENT_ENGINE_REJECTED", path, str(exc), ticker, end_text)
        return statements

    def rules(self, directory: Path) -> set[str]:
        paths = sorted(set(directory.glob("*.yaml")) | set(directory.glob("*.yml")))
        self.report.counts.update(ruleset_files=len(paths), executable_rules=0)
        if not paths:
            self.add("RULESETS_MISSING", directory, "No ruleset files found.")
        versions: set[str] = set()
        faaliyet_sozlugu: Path | None = None
        tkbb_raw: dict[str, Any] | None = None
        for path in paths:
            raw = self.read(path, rules=True)
            if raw is None:
                continue
            if is_faaliyet_sozlugu(raw):
                # the activity-screen lexicon (engine/faaliyet.py): rule DATA quoting the
                # ruleset, validated against tkbb_current once the loop has read it
                faaliyet_sozlugu = path
                self.report.counts["activity_lexicon_files"] = self.report.counts.get("activity_lexicon_files", 0) + 1
                continue
            if raw.get("ruleset_id") == "tkbb_current":
                tkbb_raw = raw
            if is_lexicon_file(raw):
                # the dipnot lexicon lives next to the rulesets; it is rule DATA the
                # recomputation needs, not a ruleset with screens
                self.report.counts["lexicon_files"] = self.report.counts.get("lexicon_files", 0) + 1
                try:
                    self.lexicon = parse_lexicon(raw, path)
                except (EngineError, ValueError, TypeError, KeyError, AttributeError) as exc:
                    self.add("LEXICON_ENGINE_REJECTED", path, str(exc))
                continue
            if not raw.get("ruleset_id") or not raw.get("version"):
                self.add("RULESET_IDENTITY_MISSING", path, "ruleset_id and version are required.")
            else:
                versions.add(f"{raw['ruleset_id']}@{raw['version']}")
            sources = raw.get("sources") or {}
            screens = raw.get("screens")
            if not isinstance(screens, list) or not screens:
                self.add("EXECUTABLE_RULES_MISSING", path, "Ruleset requires a nonempty screens list.")
                continue
            nodes = [(f"screens[{i}]", node) for i, node in enumerate(screens)]
            consumed_sources: list[dict[str, Any]] = []
            grace = raw.get("grace_band")
            if isinstance(grace, dict) and "exceedance_tolerance" in grace:
                nodes.append(("grace_band", grace))
            for name, node in nodes:
                self.report.counts["executable_rules"] += 1
                if not isinstance(node, dict):
                    self.add("EXECUTABLE_RULE_INVALID", path, f"{name} must be an object.")
                    continue
                if "quote_reported" in node:
                    self.add("RULE_QUOTE_REPORTED", path, f"{name}: secondary quote_reported is not executable primary evidence.")
                quotes = node.get("quote")
                quotes = quotes if isinstance(quotes, list) else [quotes]
                if not quotes or any(not isinstance(q, dict) or not str(q.get("text", "")).strip()
                                     or not q.get("source") for q in quotes):
                    self.add("RULE_PRIMARY_QUOTE_MISSING", path, f"{name}: each quote needs primary text and a named source.")
                    continue
                for quote in quotes:
                    key = quote["source"]
                    source = sources.get(key) if isinstance(sources, dict) and isinstance(key, str) else None
                    if not isinstance(source, dict):
                        self.add("RULE_PRIMARY_SOURCE_MISSING", path, f"{name}: quoted source {key!r} is absent.")
                        continue
                    if str(source.get("evidence_status", source.get("status", ""))).upper() in {"REPORTED", "SECONDARY", "[VARSAYIM]", "[SAHİP]"}:
                        self.add("RULE_PRIMARY_SOURCE_UNVERIFIED", path, f"{name}: source {key!r} is explicitly non-primary/unverified.")
                    self.source(source, path, None, None, self.decision)
                    consumed_sources.append(source)
            try:
                rule = parse_ruleset(raw, path)
                if rule.method_version in self.rule_objects:
                    self.add("DUPLICATE_RULESET_VERSION", path, "Multiple ruleset files define this method_version.")
                self.rule_objects[rule.method_version] = rule
                self.rule_sources[rule.method_version] = consumed_sources
            except (EngineError, ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
                self.add("RULESET_ENGINE_REJECTED", path, str(exc))
        if faaliyet_sozlugu is not None:
            if tkbb_raw is None:
                self.add("LEXICON_ENGINE_REJECTED", faaliyet_sozlugu,
                         "The activity lexicon quotes tkbb_current, which this directory does not hold.")
            else:
                try:
                    load_faaliyet_sozlugu(faaliyet_sozlugu.parent, type("R", (), {"raw": tkbb_raw})())
                except RulesetError as exc:
                    self.add("LEXICON_ENGINE_REJECTED", faaliyet_sozlugu, str(exc))
        return versions

    def instruction(self, statement: dict[str, Any], ratios: dict[str, Any], status: Any, path: Path,
                    ticker: str, period: str) -> None:
        """A record whose document has a written reading instruction (ir/talimat.py):
        read by the instruction as filed, its two readings and its adjudication
        exist and agree, and the published bands and result are the adjudicated ones."""
        sha = str((statement["data"].get("source") or {}).get("sha256") or "") if isinstance(
            statement["data"].get("source"), dict) else ""
        try:
            t = talimat.belge_icin(ticker, sha)
        except talimat.TalimatHatasi as exc:
            self.add("READING_INSTRUCTION_INVALID", path, str(exc), ticker, period)
            return
        if t is None:
            return
        self.report.counts["reading_instructions"] = self.report.counts.get("reading_instructions", 0) + 1
        notes = None
        if self.notes_dir is not None and notes_path_for(self.notes_dir, ticker).is_file():
            notes = json.loads(notes_path_for(self.notes_dir, ticker).read_text(encoding="utf-8"))
        why = talimat.uygulama_eksigi(ticker, sha, statement["data"], notes)
        if why:
            self.add("READING_INSTRUCTION_NOT_APPLIED", path, why, ticker, period)
        bands = {k: (r.get("lower_pct"), r.get("upper_pct")) for k, r in ratios.items() if isinstance(r, dict)}
        for problem in talimat.kanit_denetimi(t, bands, status if isinstance(status, str) else None):
            self.add("READING_INSTRUCTION_UNPROVEN", path, f"{t.dosya}: {problem}", ticker, period)

    def measured(self, row: dict[str, Any], path: Path, statements: dict[str, list[dict[str, Any]]],
                 versions: set[str]) -> None:
        olcum = row.get("olcum")
        if olcum is None:
            return
        ticker = str(row.get("ticker", "")).upper()
        if not isinstance(olcum, dict):
            self.add("MEASUREMENT_INVALID", path, "olcum must be an object or null.", ticker)
            return
        period = str(olcum.get("period", ""))
        computed = self.time(olcum.get("computed_at"), "olcum.computed_at", path, ticker, period)
        if "durum_tarihi" in olcum:
            # when the current state was first computed: a PIT computation time, never later than this one
            state_since = _timestamp(olcum.get("durum_tarihi"))
            if state_since is None or (computed is not None and state_since > computed):
                self.add("MEASUREMENT_STATE_DATE_INVALID", path,
                         "olcum.durum_tarihi must be an exact timezone-aware timestamp no later than computed_at.",
                         ticker, period)
        method = olcum.get("method_version")
        if not isinstance(method, str) or method not in versions:
            self.add("MEASUREMENT_RULESET_UNKNOWN", path, "method_version does not match an audited ruleset.", ticker, period)
        status = olcum.get("status")
        if not isinstance(status, str) or status not in STATUS_ORDER or not isinstance(olcum.get("bounded"), bool):
            self.add("MEASUREMENT_CONTRACT_INVALID", path, "Measurement requires a valid status and boolean bounded.", ticker, period)
        matches = [s for s in statements.get(ticker, []) if s["label"] == period or s["period"] == period]
        exact_period = matches[0]["period"] if len(matches) == 1 else olcum.get("period_end")
        hashes = self.sources(olcum.get("sources"), path, ticker, exact_period or period,
                              min(computed, self.decision) if computed else self.decision)
        if len([s for s in matches if s["eligible"]]) > 1:
            self.add("PARSED_PERIOD_AMBIGUOUS", path, "Multiple eligible statements have the published ticker/period.", ticker, period)
        matches = [s for s in matches if s["eligible"] and hashes and hashes == s["hashes"]]
        if len(matches) != 1:
            self.add("PUBLISHED_INPUT_UNRESOLVED", path,
                     "Published ticker/period/source hashes must identify exactly one eligible parsed statement.", ticker, period)
            return
        statement = matches[0]
        self.sources(statement.get("sources"), statement["path"], ticker, statement["period"],
                     min(computed, self.decision) if computed else self.decision)
        if "period_end" in olcum and olcum["period_end"] != statement["period"]:
            self.add("PUBLISHED_PERIOD_MISMATCH", path, "period_end differs from matched parsed statement.", ticker, period)
        data = statement["data"]
        adjustments = data.get("adjustments") or {}
        adjustments = adjustments if isinstance(adjustments, dict) else {}
        ratios = olcum.get("ratios")
        if not isinstance(ratios, dict):
            self.add("PUBLISHED_RATIOS_MISSING", path, "Measurement requires ratio objects.", ticker, period)
            return
        b = adjustments.get("B")
        if not isinstance(b, dict) or b.get("exhaustive") is not True:
            self.add("PUBLISHED_POSITIVE_NUMERATOR_UNPROVEN", path,
                     "Published income ratio depends on unknown/non-exhaustive B; bounded=true cannot fix its direction.", ticker, period)
        for code, kind in (("D", "gelir"), ("G", "varlik"), ("J", "borc")):
            adjustment = adjustments.get(code)
            exhaustive = isinstance(adjustment, dict) and adjustment.get("exhaustive") is True
            ratio = ratios.get(kind)
            if not isinstance(ratio, dict):
                self.add("PUBLISHED_RATIO_MISSING", path, f"Missing {kind} ratio.", ticker, period)
                continue
            value = _number(ratio.get("value_pct"))
            threshold = _number(ratio.get("threshold_pct"))
            if (value is None or value < 0 or threshold is None or threshold <= 0
                    or "grace_pct" not in ratio or not isinstance(ratio.get("numerator_note"), str)
                    or not isinstance(ratio.get("bounded"), bool)):
                self.add("PUBLISHED_RATIO_INVALID", path, f"{kind} requires finite nonnegative value, positive threshold, grace_pct, note and bounded.", ticker, period)
            if ratio.get("grace_pct") is not None:
                grace = _number(ratio["grace_pct"])
                if grace is None or (threshold is not None and grace < threshold):
                    self.add("PUBLISHED_RATIO_INVALID", path, f"{kind}: invalid grace_pct.", ticker, period)
            for amount_key in ("numerator_try", "denominator_try"):
                if amount_key not in ratio:
                    self.add("PUBLISHED_AMOUNT_MISSING", path,
                             f"{kind}.{amount_key} is required, including explicit null when the native unit is unknown/conflicting.", ticker, period)
                    continue
                amount = ratio[amount_key]
                if amount is not None:
                    number = _number(amount)
                    if (type(amount) not in (int, float) or number is None or number < 0
                            or (amount_key == "denominator_try" and number == 0)):
                        self.add("PUBLISHED_AMOUNT_INVALID", path,
                                 f"{kind}.{amount_key} must be a finite JSON number, with nonnegative numerator and positive denominator; booleans are not amounts.", ticker, period)
            denominator_kind = ratio.get("denominator_kind")
            if denominator_kind not in ("total_income", "total_assets", "market_cap"):
                self.add("PUBLISHED_DENOMINATOR_KIND_INVALID", path,
                         f"{kind}.denominator_kind must be an explicit engine denominator kind.", ticker, period)
            if not exhaustive and (ratio.get("bounded") is not True or olcum.get("bounded") is not True):
                self.add("DEDUCTION_BOUND_UNLABELED", path, f"Unknown/non-exhaustive {code} deduction requires bounded=true on ratio and measurement.", ticker, period)
        # the adjudicators read the statement alone; a label that hangs on the company's form (faaliyet_geliri) is recomputed below
        self.instruction(statement, ratios, None if olcum.get("faaliyet_geliri") else status, path, ticker, period)
        rule = self.rule_objects.get(method) if isinstance(method, str) else None
        if rule is None or statement.get("statement") is None:
            self.add("MEASUREMENT_RECOMPUTATION_UNAVAILABLE", path, "Validated rule and statement are required for publication recomputation.", ticker, period)
            return
        self.sources(self.rule_sources[method], rule.source_path, ticker, None,
                     min(computed, self.decision) if computed else self.decision)
        try:
            evidence = None
            if self.notes_dir is not None and self.lexicon is not None:
                notes_path = notes_path_for(self.notes_dir, ticker)
                if notes_path.is_file():
                    self.digest(notes_path)
                    evidence = build_evidence(statement["statement"], load_notes(notes_path), self.lexicon)
            okuma = okuma_durumu(statement["statement"], self.okuma_eksikleri)
            # 24.12.2026: the participation loans the company declares come off the lower end, and the label that hangs on its declared
            # activity income: both are checked against the form itself
            form = None
            if self.kafif_dir is not None and (self.kafif_dir / f"{ticker}.json").is_file():
                self.digest(self.kafif_dir / f"{ticker}.json")
                form = json.loads((self.kafif_dir / f"{ticker}.json").read_text(encoding="utf-8"))
            expected = compute_olcum(beyanli(statement["statement"], form), rule, dipnot=evidence, okuma_tam=okuma.okuma_tam)
            if (olcum.get("faaliyet_geliri") or {}) and form is not None:
                expected = faaliyet_geliri_baglar(expected, form)
            # release 1o: the export prints a fund row's label without its managing company's name
            # (engine/fon_etiketi.py, display only); the published block is compared with the recomputation under the
            # same rule, which changes strings only, so every number is still checked as before
            expected_contract, _ = fon_etiketlerini_uygula(expected.to_contract_olcum())
        except (EngineError, ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
            self.add("MEASUREMENT_ENGINE_REJECTED", path, str(exc), ticker, period)
            return
        for key in ("status", "bounded", "period", "period_end", "certainty"):
            if key in olcum and olcum[key] != expected_contract[key]:
                self.add("MEASUREMENT_RECOMPUTATION_MISMATCH", path, f"{key} differs from the exact parsed statement/ruleset recomputation.", ticker, period)
        for kind, expected_ratio in expected_contract["ratios"].items():
            screen = expected.screens[kind]
            for amount_key in ("numerator_try", "denominator_try"):
                exact_amount = getattr(screen, amount_key)
                if exact_amount is not None:
                    exported_amount = _number(expected_ratio[amount_key])
                    if exported_amount is None or (exact_amount > 0 and exported_amount == 0):
                        self.add("NATIVE_AMOUNT_UNREPRESENTABLE", path,
                                 f"ratios.{kind}.{amount_key}: exact TRY amount cannot be exported as a finite nonzero JSON number without overflow/underflow.", ticker, period)
            published_ratio = ratios.get(kind)
            if not isinstance(published_ratio, dict):
                continue
            for key, value in expected_ratio.items():
                if key != "numerator_note" and (key not in published_ratio or published_ratio[key] != value):
                    self.add("MEASUREMENT_RECOMPUTATION_MISMATCH", path, f"ratios.{kind}.{key} differs from recomputation.", ticker, period)
        purification = row.get("arindirma")
        if isinstance(purification, dict) and purification.get("oran_pct") is not None:
            self.add("PURIFICATION_METHOD_UNSUPPORTED", path,
                     "A numeric dividend-percentage purification claim has no validated share-based amount/evidence contract; withhold until the primary-method discrepancy is resolved.", ticker, period)

    def site(self, directory: Path, statements: dict[str, list[dict[str, Any]]], versions: set[str]) -> None:
        paths = sorted(directory.rglob("*.json"))
        self.report.counts["site_json_files"] = len(paths)
        for required in ("universe.json", "meta.json", "funds.json"):
            if not (directory / required).is_file():
                self.add("SITE_ARTIFACT_MISSING", directory / required, "Required site contract file is missing.")
        documents = {path: self.read(path) for path in paths}
        universe = documents.get(directory / "universe.json") or {}
        meta = documents.get(directory / "meta.json") or {}
        funds = documents.get(directory / "funds.json") or {}
        if not isinstance(funds.get("funds"), list):
            self.add("FUNDS_CONTRACT_INVALID", directory / "funds.json", "funds must be an explicit list; fund values are outside this measurement audit's scope.")
        self.time(meta.get("generated_at"), "meta.generated_at", directory / "meta.json")
        rows = universe.get("companies")
        if not isinstance(rows, list):
            self.add("UNIVERSE_INVALID", directory / "universe.json", "companies must be a list.")
            rows = []
        by_ticker: dict[str, dict[str, Any]] = {}
        measured_n = 0
        for row in rows:
            if not isinstance(row, dict) or not row.get("ticker"):
                self.add("UNIVERSE_ROW_INVALID", directory / "universe.json", "Company row requires a ticker.")
                continue
            ticker = str(row["ticker"]).upper()
            if ticker in by_ticker:
                self.add("DUPLICATE_TICKER", directory / "universe.json", "Duplicate company ticker.", ticker)
            by_ticker[ticker] = row
            measured_n += row.get("olcum") is not None
            self.measured(row, directory / "universe.json", statements, versions)
        pages = sorted(directory.glob("hisse/*.json"))
        measured_pages = 0
        for path in pages:
            row = documents.get(path)
            if row is None:
                continue
            ticker = str(row.get("ticker", "")).upper()
            if ticker != path.stem.upper():
                self.add("HISSE_TICKER_MISMATCH", path, "Filename and row ticker disagree.", ticker)
            peer = by_ticker.get(ticker)
            shared = ("ticker", "name", "kap_unvan", "sector", "official", "olcum", "olcum_durum", "beyan")
            if peer is None or any(peer.get(key) != row.get(key) for key in shared):
                self.add("SITE_MEASUREMENT_MISMATCH", path, "Detail shared fields differ from universe or ticker is absent there.", ticker)
            if row.get("olcum") is None and isinstance(row.get("arindirma"), dict) and row["arindirma"].get("oran_pct") is not None:
                self.add("PURIFICATION_WITHOUT_MEASUREMENT", path, "Purification percentage exists without a measurement.", ticker)
            measured_pages += row.get("olcum") is not None
            self.measured(row, path, statements, versions)
        for ticker in by_ticker:
            if not (directory / "hisse" / f"{ticker}.json").is_file():
                self.add("HISSE_PAGE_MISSING", directory / "universe.json", "Company detail JSON is missing.", ticker)
        self.report.counts.update(site_company_rows=len(rows), site_measured_rows=measured_n,
                                  hisse_files=len(pages), site_measured_hisse=measured_pages)
        counts = meta.get("counts")
        if not isinstance(counts, dict):
            self.add("SITE_COUNTS_INVALID", directory / "meta.json", "meta.counts must be an object.")
            counts = {}
        for key, actual in (("companies", len(rows)), ("olcum", measured_n), ("hisse_pages", len(pages))):
            claimed = counts.get(key)
            if type(claimed) is not int or claimed != actual:
                self.add("SITE_COUNT_MISMATCH", directory / "meta.json", f"counts.{key}={claimed!r}; actual file-derived count={actual}.")
        self.periods(directory, documents, by_ticker)
        self.lastmod(directory, documents, by_ticker, meta, funds)

    def periods(self, directory: Path, documents: dict[Path, Any], by_ticker: dict[str, Any]) -> None:
        """``donemler.json`` (official index changes per period), when present: each
        period's announcement PDF resolves to local evidence with its archived fetch,
        every intra-period row carries a dated https source, every ticker a period
        names has a company record, and each BIST Katılım Tüm change that has taken
        effect appears as a dated event on that record."""
        path = directory / "donemler.json"
        if not path.is_file():
            return
        data = documents.get(path)
        if data is None:
            return  # read() already recorded FILE_UNREADABLE
        periods = data.get("donemler")
        if not isinstance(periods, list):
            self.add("DONEMLER_INVALID", path, "donemler must be a list.")
            return
        self.report.counts["donem_periods"] = len(periods)
        for period in periods:
            if not isinstance(period, dict):
                self.add("DONEMLER_INVALID", path, "Each period must be an object.")
                continue
            code = str(period.get("donem_kodu", ""))
            source = period.get("kaynak")
            self.source(source, path, None, code, self.decision)
            if isinstance(source, dict) and source.get("alternatif") is not None:
                self.source(source["alternatif"], path, None, code, self.decision)
            indices = period.get("endeksler")
            if not isinstance(indices, dict) or not isinstance(indices.get("XKTUM"), dict):
                self.add("DONEMLER_INVALID", path, "A period requires its XKTUM changes.", None, code)
                continue
            named: set[str] = set()
            for block in indices.values():
                if isinstance(block, dict):
                    for key in ("alinan", "cikarilan", "yedek"):
                        named.update(str(t) for t in block.get(key) or [])
            for row in period.get("donem_ici") or []:
                row = row if isinstance(row, dict) else {}
                named.add(str(row.get("kod", "")))
                row_source = row.get("kaynak")
                if (not isinstance(row_source, dict) or not str(row_source.get("url", "")).startswith("https://")
                        or _period(row_source.get("date")) is None):
                    self.add("DONEM_ROW_SOURCE_MISSING", path, "An intra-period change needs an https source with its date.",
                             str(row.get("kod") or "") or None, code)
            for ticker in sorted(named - set(by_ticker)):
                self.add("DONEM_TICKER_MISSING", path,
                         "A ticker named by an official change has no company record (published records must not 404).",
                         ticker, code)
            start = _period((period.get("donem") or {}).get("baslangic"))
            if start is None or start > self.decision.date():
                continue
            for key, event in (("alinan", "endekse_alindi"), ("cikarilan", "endeksten_cikarildi")):
                for ticker in indices["XKTUM"].get(key) or []:
                    page = documents.get(directory / "hisse" / f"{ticker}.json") or {}
                    timeline = page.get("timeline") if isinstance(page, dict) else None
                    if not any(isinstance(e, dict) and e.get("event") == event and e.get("date") == start.isoformat()
                               for e in timeline or []):
                        self.add("OFFICIAL_EVENT_MISSING", path,
                                 f"The record lacks the {event} event dated {start.isoformat()}.", str(ticker), code)

    def lastmod(self, directory: Path, documents: dict[Path, Any], by_ticker: dict[str, Any],
                meta: dict[str, Any], funds: dict[str, Any]) -> None:
        """``lastmod.json`` (per-page change dates for the sitemaps), when present:
        every entry is {hash: sha256, lastmod: UTC time to the second}, none later
        than the export or the decision; every record, fund, period, index and
        market file has its key, and no key names a page the export lacks. The
        hashes themselves are the exporter's (engine/lastmod.py); they are not
        recomputed here."""
        path = directory / "lastmod.json"
        if not path.is_file():
            return
        data = documents.get(path)
        if data is None:
            return  # read() already recorded FILE_UNREADABLE
        generated = _timestamp(meta.get("generated_at"))
        self.report.counts["lastmod_keys"] = len(data)
        for key, entry in sorted(data.items()):
            when = None
            if (isinstance(entry, dict) and set(entry) == {"hash", "lastmod"}
                    and isinstance(entry["hash"], str) and re.fullmatch(r"[0-9a-f]{64}", entry["hash"])
                    and isinstance(entry["lastmod"], str)
                    and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", entry["lastmod"])):
                when = _timestamp(entry["lastmod"])
            if when is None:
                self.add("LASTMOD_INVALID", path,
                         f"{key}: an entry is {{hash: <sha256>, lastmod: YYYY-MM-DDTHH:MM:SSZ}}.")
            elif when > self.decision:
                self.add("KNOWN_AT_TIME_VIOLATION", path,
                         f"{key}: lastmod {entry['lastmod']} is after decision {self.decision.isoformat()}.")
            elif generated is not None and when > generated:
                self.add("LASTMOD_INVALID", path,
                         f"{key}: lastmod {entry['lastmod']} is after meta.generated_at {meta.get('generated_at')}.")
        expected = {f"hisse:{t}" for t in by_ticker} | {"liste", "karsilastirma"}
        if (directory / "cagri.json").is_file():
            expected.add("cagri")
        if isinstance(funds.get("funds"), list):
            expected.add("fonlar")
            expected.update(f"fon:{f['code']}" for f in funds["funds"] if isinstance(f, dict) and f.get("code"))
        codes: set[str] = set()
        for row in by_ticker.values():
            official = row.get("official") if isinstance(row.get("official"), dict) else {}
            codes.update(str(c) for c in official.get("indices") or [])
        periods = (documents.get(directory / "donemler.json") or {}).get("donemler")
        for period in periods if isinstance(periods, list) else []:
            if not isinstance(period, dict):
                continue
            expected.add(f"donem:{period.get('donem_kodu')}")
            codes.update(str(c) for c in (period.get("endeksler") or {}))
            for row in period.get("donem_ici") or []:
                codes.update(str(c) for c in (row.get("endeksler") if isinstance(row, dict) else None) or [])
        codes.discard("XKTUM")  # BIST Katılım Tüm is the list page (key liste)
        expected.update(f"endeks:{c}" for c in codes)
        expected.update(f"piyasa:{p.stem}" for p in sorted((directory / "markets").glob("*.json")))
        for key in sorted(expected - set(data)):
            self.add("LASTMOD_KEY_MISSING", path, f"{key}: a published page has no change date.")
        for key in sorted(set(data) - expected):
            self.add("LASTMOD_KEY_UNKNOWN", path, f"{key}: names no page of this export.")


def audit_publication(*, parsed_dir: Path, site_dir: Path, rulesets_dir: Path,
                      raw_dirs: Sequence[Path], repo_root: Path,
                      decision_at: str | datetime, strict: bool = False,
                      notes_dir: Path | None = None, curated_dir: Path | None = None) -> PublicationAudit:
    """Return findings without changing any input; invalid cutoff raises ValueError.

    All top-level ruleset YAMLs are executable candidates, including historical
    comparison regimes (the dipnot lexicon next to them is rule data, parsed and
    used by the recomputation, never a ruleset). Explicitly partial/failed IR
    parses are inventoried but may not be published. Full/canonical candidates
    must pass the input checks. Manifests may resolve source bytes by SHA; they
    never supply missing clocks. ``notes_dir`` is the note-evidence directory the
    exporter used; the recomputation consumes the same files. ``curated_dir``
    holds the curated list of incomplete reads (engine/okuma.py) the exporter
    used; without it every read counts as proven complete.
    """
    decision = _timestamp(decision_at)
    if decision is None:
        raise ValueError("decision_at must be an exact timezone-aware timestamp with seconds")
    audit = _Audit(Path(repo_root), raw_dirs, decision, notes_dir=notes_dir, curated_dir=curated_dir)
    audit.report.strict = strict
    statements = audit.parsed(Path(parsed_dir).resolve())
    versions = audit.rules(Path(rulesets_dir).resolve())
    audit.site(Path(site_dir).resolve(), statements, versions)
    audit.report.counts["stop_ship_findings"] = sum(1 for f in audit.report.findings if f.blocking)
    audit.report.counts["policy_findings"] = len(audit.report.policy_findings)
    audit.report.files = [{"path": str(path), "sha256": sha} for path, sha in sorted(audit.hashes.items())]
    return audit.report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parsed-dir", type=Path, default=_PIPELINE / "data/parsed/ir")
    parser.add_argument("--site-dir", type=Path, default=_PIPELINE / "data/out/site")
    parser.add_argument("--rulesets-dir", type=Path, default=_ROOT / "saglama/rulesets")
    parser.add_argument("--repo-root", type=Path, default=_ROOT)
    parser.add_argument("--raw-dir", type=Path, action="append", dest="raw_dirs")
    parser.add_argument("--notes-dir", type=Path, default=_PIPELINE / "data/parsed/notes",
                        help="dipnot kanıt dizini (data/parsed/notes); yoksa notsuz yeniden hesap")
    parser.add_argument("--curated-dir", type=Path, default=_PIPELINE / "data/curated",
                        help="küratörlü veri dizini (okuma_eksikleri.json); okuma durumu buradan")
    parser.add_argument("--decision-at", required=True, help="Exact ISO timestamp with timezone, e.g. 2026-09-05T00:00:00Z")
    parser.add_argument("--strict", action="store_true",
                        help="research mode: every finding blocks (policy findings included)")
    args = parser.parse_args(argv)
    try:
        report = audit_publication(
            parsed_dir=args.parsed_dir, site_dir=args.site_dir, rulesets_dir=args.rulesets_dir,
            raw_dirs=args.raw_dirs if args.raw_dirs is not None else [_PIPELINE / "data/raw"],
            repo_root=args.repo_root, decision_at=args.decision_at, strict=args.strict,
            notes_dir=args.notes_dir if args.notes_dir.is_dir() else None,
            curated_dir=args.curated_dir if args.curated_dir.is_dir() else None,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 1 if report.blocked else 0


if __name__ == "__main__":
    raise SystemExit(main())
