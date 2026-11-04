"""[VARSAYIM] synthetic provenance fixtures for a statement's source label.

The engine used to label every IR-parser source «(şirket IR sitesi)», so the
statements read from KAP copies on the 2026/9A refresh said so too. These tests pin the label and the record's
``kaynak_turu`` to the document's provenance (ir/kaynak.py): the archive
manifest's «source» tag, the URL host and the target book. Hosts, disclosure
numbers and hashes are made up; no issuer figure is used.
"""

from __future__ import annotations
import json
from pathlib import Path
import pytest
import yaml
from saglama_engine.engine import StatementError, parse_statement
from saglama_engine.engine.statements import load_statement, scan_parsed_dir
from saglama_engine.ir import kaynak

IR_HOST = "www.ornek-sirket.com.tr"
IR_URL = f"https://{IR_HOST}/uploads/2026/ornek-30-09-2026.pdf"
KAP_URL = "https://www.kap.org.tr/tr/api/file/download/4028328ca17e4f5f01a1a1089d2e0000"
SHA_PDF = "1" * 64
SHA_WIRE = "2" * 64
SHA_IR = "3" * 64
KAP_NOTE = ("2026/9A finansal rapor (KAP bildirimi 1690001, 03.11.2026 19:18:03 TRT; "
            "https://www.kap.org.tr/tr/Bildirim/1690001; ek «ornek.pdf», 30.09.2026 Konsolide)")


def _book(tmp_path: Path, rows: dict | None = None) -> Path:
    rows = rows if rows is not None else {"ORNEK": {
        "name": "[VARSAYIM] Örnek A.Ş.", "group": "xktum",
        "ir_url": f"https://{IR_HOST}/yatirimci-iliskileri/finansal-raporlar",
        "report_url": f"https://{IR_HOST}/uploads/2026/ornek-30-06-2026.pdf",
        # free text is never host evidence, and a KAP host never a company's
        "discovered_via": "web search; also on https://www.kap.org.tr/tr/Bildirim/1 and https://elsewhere.example/x",
    }}
    path = tmp_path / "targets.yaml"
    path.write_text(yaml.safe_dump({"as_of": "2026-11-04", "targets": rows}, allow_unicode=True),
                    encoding="utf-8")
    return path


def _ir(source: dict, ticker: str = "ORNEK", date: str = "2026-09-30") -> dict:
    return {
        "ticker": ticker, "statement_date": date, "unit": "TL", "parse_confidence": "full",
        "confidence_basis": "[VARSAYIM] synthetic", "parser_version": "0.4.18", "warnings": [],
        "line_items": {
            "hasilat": {"value": 1000, "page": 3},
            "toplam_varliklar": {"value": 10000, "page": 1},
            "nakit_ve_nakit_benzerleri": {"value": 100, "page": 1},
            "toplam_kv_yukumlulukler": {"value": 1000, "page": 2},
            "toplam_uv_yukumlulukler": {"value": 2000, "page": 2},
        },
        "source": source,
    }


def _kap_archive(tdir: Path, note: str = KAP_NOTE) -> Path:
    """A ticker directory as the archive leaves it: wire bytes, the
    unwrapped PDF and their manifest entries tagged «source: kap.org.tr»."""
    tdir.mkdir(parents=True, exist_ok=True)
    pdf = tdir / "KAP-1690001_ornek.pdf"
    pdf.write_bytes(b"%PDF-1.4 [VARSAYIM] synthetic")
    common = {"url": KAP_URL, "final_url": KAP_URL, "fetched_at": "2026-11-03T22:07:22Z",
              "source": "kap.org.tr", "authorisation": "[VARSAYIM] test line"}
    entries = [
        {**common, "file": pdf.name + ".wire.bin", "sha256": SHA_WIRE, "note": note + " — RAW WIRE BYTES"},
        {**common, "file": pdf.name, "sha256": SHA_PDF, "note": note,
         "derived_from": {"file": pdf.name + ".wire.bin", "sha256": SHA_WIRE, "how": "wrapper removed"}},
    ]
    (tdir / "manifest.json").write_text(json.dumps({"entries": entries}, ensure_ascii=False),
                                        encoding="utf-8")
    return pdf


@pytest.mark.parametrize("url", [
    "https://cdn.ornek-sirket.com.tr/yatirimci/rapor.pdf",      # the company's own asset host
    "https://ornek-sirket.com.tr/rapor.pdf",
])
def test_a_host_under_the_company_domain_is_the_company_site(tmp_path, url):
    with kaynak.hedef_kitabi(_book(tmp_path)):
        stmt = parse_statement(_ir({"file": "x.pdf", "url": url, "sha256": SHA_IR}))
    assert stmt.kaynak_turu == "ir"


@pytest.mark.parametrize("source,ticker", [
    ({"file": "x.pdf", "url": "https://abc123.public.blob.vercel-storage.com/rapor.pdf", "sha256": SHA_IR}, "ORNEK"),
    ({"file": "x.pdf", "url": "https://www.baska-sirket.com.tr/rapor.pdf", "sha256": SHA_IR}, "ORNEK"),
    ({"file": "x.pdf", "url": "https://elsewhere.example/x", "sha256": SHA_IR}, "ORNEK"),   # only in free text
    ({"file": "x.pdf", "url": IR_URL, "sha256": SHA_IR}, "BASKA"),          # ticker not in the book
    ({"file": "x.pdf", "url": None, "sha256": SHA_IR}, "ORNEK"),            # no URL
    ({"file": "x.pdf", "sha256": SHA_IR}, "ORNEK"),
    ({"file": "x.pdf", "url": f"{IR_HOST}/rapor.pdf", "sha256": SHA_IR}, "ORNEK"),   # not an absolute URL
    ({"file": "x.pdf", "url": "https://www.mkk.com.tr/rapor.pdf", "sha256": SHA_IR}, "ORNEK"),
])
def test_an_unknown_host_fails_closed_with_a_neutral_label(tmp_path, source, ticker):
    with kaynak.hedef_kitabi(_book(tmp_path)):
        stmt = parse_statement(_ir(source, ticker=ticker))
    assert stmt.kaynak_turu == "bilinmiyor"
    assert stmt.sources[0]["label"] == f"{ticker} finansal rapor 2026-09-30"
    assert "IR sitesi" not in stmt.sources[0]["label"] and "KAP" not in stmt.sources[0]["label"]


def test_a_shared_platform_counts_only_for_the_exact_host_the_book_lists(tmp_path):
    listed = "https://ab12.public.blob.vercel-storage.com/a.pdf"
    book = _book(tmp_path, {"ORNEK": {"name": "x", "ir_url": f"https://{IR_HOST}/ir", "report_url": listed}})
    with kaynak.hedef_kitabi(book):
        same = parse_statement(_ir({"file": "a.pdf", "url": listed, "sha256": SHA_IR}))
        other = parse_statement(_ir({"file": "b.pdf", "url": "https://cd34.public.blob.vercel-storage.com/b.pdf",
                                     "sha256": SHA_IR}))
    assert same.kaynak_turu == "ir" and other.kaynak_turu == "bilinmiyor"


# --------------------------------------------------------------------------- #
# KAP evidence always wins; a recorded kind is never less cautious
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("extra", [
    {"kaynak": "kap.org.tr"},                                       # the manifest's tag
    {"source": "kap.org.tr"},                                       # the tag copied verbatim
    {"final_url": KAP_URL},                                         # a redirect to KAP
    {"derived_from": [{"file": "w.bin", "sha256": SHA_WIRE, "url": KAP_URL}]},
    {"kaynak_turu": "kap"},                                         # a recorded kind
])
def test_kap_evidence_wins_over_a_company_host(tmp_path, extra):
    with kaynak.hedef_kitabi(_book(tmp_path)):
        stmt = parse_statement(_ir({"file": "x.pdf", "url": IR_URL, "sha256": SHA_IR, **extra}))
    assert stmt.kaynak_turu == "kap"
    assert stmt.sources[0]["label"].startswith("ORNEK finansal rapor 2026-09-30 (KAP bildirimi")


def test_a_recorded_kind_never_makes_a_source_less_cautious(tmp_path):
    with kaynak.hedef_kitabi(_book(tmp_path)):
        unknown = parse_statement(_ir({"file": "x.pdf", "url": "https://elsewhere.example/r.pdf",
                                       "sha256": SHA_IR, "kaynak_turu": "ir"}))
        odd = parse_statement(_ir({"file": "x.pdf", "url": IR_URL, "sha256": SHA_IR,
                                   "kaynak_turu": "sirket_sitesi"}))
    assert unknown.kaynak_turu == "bilinmiyor"
    assert odd.kaynak_turu == "bilinmiyor"   # an unknown recorded value counts as unknown


# --------------------------------------------------------------------------- #
# a label that claims the company site must be true
# --------------------------------------------------------------------------- #
def _canonical(sources: list[dict]) -> dict:
    from saglama_engine.engine.statements import REQUIRED_CAPTIONS
    captions = {k: 0 for k in REQUIRED_CAPTIONS}
    captions.update(hasilat=1000, toplam_varliklar=10000)
    return {"ticker": "ORNEK", "period_end": "2026-06-30", "unit": "TL", "captions": captions,
            "sources": sources}


def test_a_kap_document_labelled_as_the_company_site_is_refused(tmp_path):
    bad = [{"label": "Örnek 30.06.2026 finansal tablolar (şirket IR sitesi)", "url": KAP_URL,
            "sha256": SHA_PDF, "date": "2026-06-30"}]
    with kaynak.hedef_kitabi(_book(tmp_path)), pytest.raises(StatementError, match="şirket IR sitesi"):
        parse_statement(_canonical(bad))
    # the same in an IR read with a label added by hand, on any non-company host
    for url in (KAP_URL, "https://elsewhere.example/r.pdf"):
        with kaynak.hedef_kitabi(_book(tmp_path)), pytest.raises(StatementError, match="provenance"):
            parse_statement(_ir({"file": "x.pdf", "url": url, "sha256": SHA_IR,
                                 "label": "ORNEK finansal rapor 2026-09-30 (şirket IR sitesi)"}))


def test_a_curated_statement_keeps_its_curators_company_site_label(tmp_path):
    # a hand-built exemplar's label is its curator's claim (OTKAR 30.06.2024 on the site)
    src = [{"label": "Örnek 30.06.2026 finansal tablolar (şirket IR sitesi)",
            "url": "https://www.not-in-book.com.tr/r.pdf", "sha256": SHA_IR, "date": "2026-06-30"}]
    with kaynak.hedef_kitabi(_book(tmp_path)):
        stmt = parse_statement(_canonical(src))
    assert stmt.kaynak_turu == "ir" and stmt.sources[0]["label"] == src[0]["label"]
    # a curated source without that claim and without a known host is unknown
    with kaynak.hedef_kitabi(_book(tmp_path)):
        plain = parse_statement(_canonical([{**src[0], "label": "test"}]))
    assert plain.kaynak_turu == "bilinmiyor"


# --------------------------------------------------------------------------- #
# older parses take their provenance from the archive manifest
# --------------------------------------------------------------------------- #
def test_an_old_parse_takes_the_kap_number_from_the_archive_manifest(tmp_path):
    raw = tmp_path / "raw"
    pdf = _kap_archive(raw / "ORNEK")
    parsed = tmp_path / "parsed"
    parsed.mkdir()
    old = {"file": pdf.name, "url": KAP_URL, "sha256": SHA_PDF, "fetched_at": "2026-11-03T22:07:22Z"}
    (parsed / "ORNEK.json").write_text(json.dumps(_ir(old)), encoding="utf-8")
    book = _book(tmp_path)
    alone = load_statement(parsed / "ORNEK.json", targets_path=book)
    filled = load_statement(parsed / "ORNEK.json", raw_ir=raw, targets_path=book)
    assert alone.kaynak_turu == filled.kaynak_turu == "kap"   # the URL host alone says KAP
    assert alone.sources[0]["label"] == "ORNEK finansal rapor 2026-09-30 (KAP bildirimi)"
    assert filled.sources[0]["label"] == "ORNEK finansal rapor 2026-09-30 (KAP bildirimi 1690001)"
    # a manifest entry for other bytes under the same name is not this document's
    (parsed / "ORNEK.json").write_text(json.dumps(_ir({**old, "sha256": "9" * 64})), encoding="utf-8")
    other = load_statement(parsed / "ORNEK.json", raw_ir=raw, targets_path=book)
    assert "kap_bildirim" not in other.sources[0]
    ok, failed = scan_parsed_dir(parsed, raw_ir=raw, targets_path=book)
    assert failed == [] and ok[0].kaynak_turu == "kap"


def test_a_derived_file_is_named_by_its_parents_urls(tmp_path):
    # DARDL 31.12.2025: two company PDFs merged into one file without a URL
    raw = tmp_path / "raw" / "ORNEK"
    raw.mkdir(parents=True)
    parents = [{"file": f"p{i}.pdf", "url": f"https://{IR_HOST}/files/p{i}.pdf", "sha256": str(i) * 64,
                "fetched_at": "2026-07-18T16:35:38Z"} for i in (4, 5)]
    derived = {"file": "merged.pdf", "url": None, "sha256": "6" * 64,
               "derived_from": [{"file": p["file"], "sha256": p["sha256"]} for p in parents]}
    (raw / "manifest.json").write_text(json.dumps({"entries": [*parents, derived]}), encoding="utf-8")
    parsed = tmp_path / "parsed"
    parsed.mkdir()
    old = {"file": "merged.pdf", "url": None, "sha256": "6" * 64, "fetched_at": None}
    (parsed / "ORNEK.json").write_text(json.dumps(_ir(old, date="2025-12-31")), encoding="utf-8")
    book = _book(tmp_path)
    assert load_statement(parsed / "ORNEK.json", targets_path=book).kaynak_turu == "bilinmiyor"
    stmt = load_statement(parsed / "ORNEK.json", raw_ir=tmp_path / "raw", targets_path=book)
    assert stmt.kaynak_turu == "ir"
    assert stmt.sources[0]["label"] == "ORNEK finansal rapor 2025-12-31 (şirket IR sitesi)"
    # one parent off the company's site makes the whole file unknown
    entries = [*parents[:1], {**parents[1], "url": "https://elsewhere.example/p5.pdf"}, derived]
    (raw / "manifest.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")
    assert load_statement(parsed / "ORNEK.json", raw_ir=tmp_path / "raw",
                          targets_path=book).kaynak_turu == "bilinmiyor"


def test_an_unreadable_target_book_refuses_instead_of_guessing(tmp_path):
    with pytest.raises(StatementError, match="target book"):
        load_statement(_write(tmp_path / "ORNEK.json", _ir({"file": "x.pdf", "url": IR_URL})),
                       targets_path=tmp_path / "missing.yaml")


def _write(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_the_release_check_finds_a_kap_document_labelled_as_the_company_site(tmp_path):
    site = tmp_path / "site"
    (site / "hisse").mkdir(parents=True)
    bad = {"ticker": "PENTA", "olcum": {"period": "2026/9A", "period_end": "2026-09-30", "sources": [
        {"label": "PENTA finansal rapor 2026-09-30 (şirket IR sitesi)", "url": KAP_URL, "sha256": SHA_PDF}]},
        "timeline": []}
    _write(site / "hisse" / "PENTA.json", bad)
    result = kaynak.denetle(site)
    assert not result["gecti"]
    assert {b["kod"] for b in result["bulgular"]} == {"KAP_BELGESI_IR_ETIKETLI", "KAP_KAYDI_ISARETSIZ"}
    assert kaynak.main(["denetle", "--site", str(site)]) == 1
