"""The section check (ir/bolumler.py): the balance sheet adds up line by line, and no liability line is «other» without a known name.

Written after an outside review of 24.12.2026 (points 1 and 2): eight loan names passed as «other», and a statement without its
largest loan line was measured as complete."""

from __future__ import annotations
import pytest
from saglama_engine.ir import bolumler as B

# the outside review ran the reader's own word rule on these names: every one came back as «other», without a refusal
SEKIZ_AD = ("Kullanılan Krediler", "Faizli Borçlar", "Mali Borçlar", "İlişkili Taraflara Finansal Borçlar", "Finansal Kuruluşlara Borçlar", "Bankalara Borçlar",
            "Repo Borçları", "Eurobond İhracı")


def test_the_eight_names_are_never_a_known_non_debt_name():
    for ad in SEKIZ_AD:
        assert B.borc_disi({"ad": ad}) is None, ad


@pytest.mark.parametrize("r, aile", [
    ({"ad": "T car  Borçlar"}, "ticari borçlar"),                                                                      # KMPUR: the font drops the letter «i»
    ({"ad": "-İlişkiliOlmayanTaraflaraTicariBorçlar"}, "ticari borçlar"),                                              # ZOREN: glued words
    ({"ad": "- İlişkili olmayan taraflardan borçlar", "baslik": "Ticari borçlar"}, "ticari borçlar"),                  # DOFER: the name stands in the heading
    ({"ad": "Kalanlar)", "once": "Ertelenmiş Gelirler (Müşteri Sözleşmelerinden Doğan Yükümlülüklerin Dışında"}, "ertelenmiş gelirler"),      # BUCIM: wrapped above
    ({"ad": "Çalışanlara Sağlanan Faydalar Kapsamında", "sonra": ["Borçlar"]}, "çalışanlara borçlar"),                 # ESCOM: wrapped below
    ({"ad": "Ertelenmiş Vergi Yükümlülüğü"}, "vergi"), ({"ad": "Diğer Kısa Vadeli Yükümlülükler"}, "diğer yükümlülükler")])
def test_wrapped_glued_and_damaged_names_are_known(r, aile):
    assert B.borc_disi(r) == aile and not B.borc_adi(r)


def test_a_party_line_under_other_payables_is_debt():
    assert B.borc_adi({"ad": "- İlişkili taraflara", "baslik": "Diğer borçlar"})
    assert not B.borc_adi({"ad": "- İlişkili taraflara", "baslik": "Ticari borçlar"})


def test_one_unit_of_rounding_is_allowed_and_two_are_not():
    assert B.cozumle([600, 300, 101], 1000) == (0, 1, 2)
    assert B.cozumle([600, 300, 102], 1000) is None


def test_a_breakdown_counts_only_when_it_is_exact():
    assert B.cozumle([600, 300, 100, 200, 100], 1000) == (0, 1, 4)
    assert B.cozumle([600, 300, 100, 150, 100], 1000) is None
