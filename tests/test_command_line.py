"""The command line, without the network: the site's answers are invented."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal

import pytest

from saglama_engine import cli, companies, live, measure, published
from saglama_engine.engine.dipnot import CATEGORIES


def page(ticker, **changes):
    folder = next(p for p in companies() if p.name == ticker)
    m = measure(folder)
    fields = {
        "url": live.PAGE.format(ticker=ticker), "period_end": m.period_end,
        "links": frozenset([published(folder)["document_url"]]),
        "ratios": {n: (r.lower, r.upper) for n, r in m.ratios.items()},
    }
    return live.Page(**{**fields, **changes})


def test_check_passes(capsys):
    assert cli.main([]) == 0
    assert "16 of 16 give the figures" in capsys.readouterr().out


def test_check_says_when_a_page_prints_the_same(monkeypatch, capsys):
    monkeypatch.setattr(live, "read_page", page)
    assert cli.main(["check", "--live", "BIMAS"]) == 0
    assert "today's page prints the same" in capsys.readouterr().out


def test_check_says_when_a_page_has_moved_on(monkeypatch, capsys):
    monkeypatch.setattr(live, "read_page", lambda t: page(t, period_end="2026-12-31"))
    assert cli.main(["check", "--live", "BIMAS"]) == 0
    assert "moved on to the statement of 2026-12-31" in capsys.readouterr().out


def test_check_says_when_a_figure_was_changed(monkeypatch, capsys):
    ratios = {**page("BIMAS").ratios, "debt": (Decimal("0.00"), Decimal("1.38"))}
    monkeypatch.setattr(live, "read_page", lambda t: page(t, ratios=ratios))
    assert cli.main(["check", "--live", "BIMAS"]) == 0
    assert "the page has changed since: debt 0.00 to 1.38" in capsys.readouterr().out


def test_explain_shows_a_sum_that_adds_up(capsys):
    assert cli.main(["explain", "bimas"]) == 0
    out = capsys.readouterr().out
    assert "71,912,503" in out and "-51,634,960" in out and "-16,305,629" in out and "3,971,914" in out
    assert "its note does not tie to this line" in out


def test_a_refused_statement_is_one_line_and_the_others_go_on(monkeypatch, capsys, tmp_path):
    folders = {p.name: p for p in companies()}
    broken = tmp_path / "TKNSA"
    shutil.copytree(folders["TKNSA"], broken)
    data = json.loads((broken / "statement.json").read_text(encoding="utf-8"))
    del data["line_items"]["kv_borclanmalar"]
    (broken / "statement.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(cli, "companies", lambda: [folders["BIMAS"], broken])
    assert cli.main(["check"]) == 1
    out = capsys.readouterr().out
    assert "TKNSA  REFUSED" in out and "6,077,587" in out and "1 of 2 give the figures" in out
    assert cli.main(["explain", "TKNSA"]) == 1
    assert capsys.readouterr().out.startswith("REFUSED")


def test_debt_lines_shows_both_readings(capsys):
    assert cli.main(["debt-lines"]) == 0
    out = capsys.readouterr().out
    assert "3.38 %" in out and "34.24 %" in out and "refused" in out


def test_every_class_of_a_note_row_has_an_english_name():
    assert set(cli.CLASS) == set(CATEGORIES)


def test_an_unknown_company_is_an_error():
    with pytest.raises(SystemExit):
        cli.main(["explain", "NOBODY"])


@pytest.mark.parametrize("answer, said", [
    (lambda url: b"other", "another file stands at this address now"),
    (live.Gone("404"), "has taken its document off"),
    (live.PageError("no answer"), "document not reached from here"),
])
def test_check_never_blames_the_company_for_a_failed_connection(monkeypatch, capsys, answer, said):
    def get(url):
        if isinstance(answer, Exception):
            raise answer
        return answer(url)
    monkeypatch.setattr(live, "_get", get)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert cli.main(["check", "--documents", "BIMAS"]) == 0
    assert said in capsys.readouterr().out


def test_a_filed_report_is_named_and_not_fetched(monkeypatch, capsys):
    monkeypatch.setattr(live, "_get", lambda url: pytest.fail(f"fetched {url}"))
    assert cli.main(["check", "--documents", "RNPOL"]) == 0
    assert "filed on KAP, notice 1694044" in capsys.readouterr().out


def test_a_document_inside_a_java_byte_array_is_unwrapped():
    pdf = b"%PDF-1.5 invented"
    wrapped = live._JAVA_BYTES + len(pdf).to_bytes(4, "big") + pdf
    assert live.unwrap(wrapped) == pdf and live.unwrap(pdf) == pdf
    assert live.unwrap(wrapped + b"x") == wrapped + b"x"      # a length that does not fit is left alone


HTML = """<a href="https://example.com/a.pdf">x</a><script>Oran aralığı yüzde 9,99 ile 9,99 arasında</script>
<p>Oran aralığı yüzde <b>0,00</b> ile 1,55 arasında; alt</p><p>Alt ve üst sınır aynıdır: yüzde 6,91.</p>
<p>Okunan kalemlerle ölçülen aralık yüzde 2,37 ile 7,33 arasında.</p>
<p>Kaynak: şirket finansal raporu, 2026/6 aylık tablo · 30.06.2026</p>{more}"""


def test_a_page_is_read_as_it_is_printed():
    p = live.parse_page("u", HTML.format(more="<p>Okunan kalemlerle ölçülen aralık yüzde 2,37 ile 7,33 arasında; not</p>"))
    assert p.period_end == "2026-06-30" and p.links == {"https://example.com/a.pdf"}
    assert p.ratios == {"debt": (Decimal("0.00"), Decimal("1.55")), "assets": (Decimal("6.91"), Decimal("6.91")),
                        "income": (Decimal("2.37"), Decimal("7.33"))}


@pytest.mark.parametrize("more", ["<p>Oran aralığı yüzde 1,00 ile 2,00 arasında</p>"])
def test_a_page_that_looks_different_is_an_error_and_no_guess(more):
    with pytest.raises(live.PageError):
        live.parse_page("u", HTML.format(more=more))
    with pytest.raises(live.PageError):
        live.parse_page("u", "<p>Bakım</p>")
