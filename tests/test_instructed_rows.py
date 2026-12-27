"""Rows read at the places a written reading instruction names (ir/talimat.py, 23.12.2026), as the engine sees them.

The word list stays the judge of a row's class; a different class needs the adjudicator's reason. The tests of the
reading itself belong to the PDF reader and are not here.
"""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine import dipnot as D
from saglama_engine.engine.errors import DipnotError

# --------------------------------------------------------------------------- #
# 2. the engine keeps the last word on a row's class                          #
# --------------------------------------------------------------------------- #
LEX = D.load_lexicon()


def _note_row(label, value, sinif, kural, karar=None, rate="", foot=""):
    return D.NoteRow(label=label, value=Decimal(value), footnote=foot, rate=rate,
                     talimat={"sinif": sinif, "kural": kural, "sayfa": 1, "sutun": "baslik", **({"karar": karar} if karar else {})})


def test_a_class_the_word_list_does_not_give_needs_the_adjudicators_reason():
    agreed = D._row_evidence(_note_row("Kiralama borçları", 5, "uygun", "kiralama_borcu"), "borc", LEX)
    assert (agreed.category, agreed.rule_id, agreed.basis_clause) == ("uygun", "kiralama_borcu", "6.2")
    with pytest.raises(DipnotError, match="hakem kararı adı yok"):
        D._row_evidence(_note_row("Özel cari hesap", 5, "uygun", "kiralama_borcu"), "borc", LEX)
    named = D._row_evidence(_note_row("Özel cari hesap", 5, "uygun", "kiralama_borcu", karar="s. 9 kiralama der"), "borc", LEX)
    assert named.category == "uygun" and "hakem kararı: s. 9 kiralama der" in named.note
    with pytest.raises(DipnotError, match="sınıfı vermiyor"):
        D._row_evidence(_note_row("Özel cari hesap", 5, "uygun", "tahvil_bono_yok", karar="x"), "borc", LEX)


def test_only_an_instructed_row_carries_the_reading_mark():
    row = D._row_evidence(_note_row("Kiralama borçları", 5, "uygun", "kiralama_borcu"), "borc", LEX).to_contract()
    assert row["okuma"] == {"sayfa": 1, "goz": False}
    plain = D._row_evidence(D.NoteRow(label="Kiralama borçları", value=Decimal(5)), "borc", LEX).to_contract()
    assert "okuma" not in plain


def test_a_row_that_is_net_by_its_own_name_says_so():
    """AMB-12, 24.12.2026. MAVI 30.09.2026 Not 18 p36: the upper end 4,36 % would pass 5 % with 302.347 thousand more."""
    from types import SimpleNamespace

    from saglama_engine.engine import screens as S

    def said(label, category, upper, monkey_total=Decimal(44_534_887), value=212_306):
        row = SimpleNamespace(label=label, category=category, value=Decimal(value))
        ev = SimpleNamespace(captions={"x": SimpleNamespace(usable=True, rows=(row,))})
        old, S.toplam_gelir = S.toplam_gelir, lambda _s: monkey_total
        try:
            return S.net_satir_sentence(SimpleNamespace(unit="bin TL", gelir_adlari={}, captions={}), ev, Decimal(upper), Decimal(5))
        finally:
            S.toplam_gelir = old
    assert said("Ticari borçlara ilişkin reeskont faizi geliri net", "belirsiz", 1_939_515) == (
        "Şirket «Ticari borçlara ilişkin reeskont faizi geliri net» satırını net yazıyor; brüt tutar raporda yok, üst sınır net "
        "tutarla hesaplandı. Netleşen gider 302.347 bin TL tutarını aşıyorsa oran yüzde 5 eşiğini geçer.")
    assert said("Ticari alacak reeskont geliri, gideri net", "belirsiz", 1_000_000).endswith("net tutarla hesaplandı.")
    assert "Netleşen" not in said("Türev işlem (giderleri)/gelirleri, net", "faiz", 5_000_000)
    assert said("Maddi varlık satış karları, net", "uygun", 1_939_515) == "" == said("Faiz geliri", "faiz", 1_939_515)
    assert said("Netaş kira geliri", "belirsiz", 1_939_515) == ""


def test_the_declared_amount_always_moves_the_lower_bound_and_the_sentence_says_what_hangs_on_it():
    """rulesets/tkbb_current.yaml rate_rule.beyan, 24.12.2026 (since the 23rd it had moved the bound only across a line)."""
    from types import SimpleNamespace

    from saglama_engine.engine import screens as S

    def bound(declared, lower, upper):
        stmt = SimpleNamespace(ticker="ORNEK", unit="TL", period_end="2026-12-31", caption=lambda _k: Decimal(10_000),
                               beyan_dusumu={"value": declared, "form_donem": "2025/Yıllık"})
        return S._beyan_dusumu(stmt, Decimal(lower), Decimal(upper), Decimal(lower), S.Sinir(Decimal(33), Decimal("36.3")))
    for lower in (3000, 3500, 4000):          # under 33 either way; 34 and 35, between the two lines; over both either way
        low, said = bound(100, lower, lower + 100)
        assert low == lower - 100 and "tutar alt sınırdan düşüldü, üst sınırda kaldı." in said and f"Düşülmeseydi alt sınır yüzde {lower // 100},00 olurdu." in said
    low, said = bound(300, 3500, 3600)
    assert low == 3200 and "2025 yılına ait formunda" in said and "31 Aralık'ta aynı tutarda" in said and "yüzde 32,00–33,00" in said
    low, said = bound(300, 3700, 3700)
    assert low == 3400 and said.startswith("Borç oranı iki durumda da yüzde 33 eşiğinin üzerinde; yüzde 36,3 sınırını")
