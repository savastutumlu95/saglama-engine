"""Sözlük sürüm 6 (23.12.2026): four corrected words and the rule for loans a finance company gives, each on the label
the statement prints. What moves on the pages is listed by the regression run; here the words themselves are pinned."""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine import dipnot as D
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR


@pytest.fixture(scope="module")
def lexicon():
    return D.load_lexicon(DEFAULT_RULESETS_DIR / "gelir_kalemleri.yaml")


@pytest.mark.parametrize(("label", "screen", "category", "rule"), [
    # «katılım» and «faiz» in one name: undecided; plain interest stays interest
    ("Katılım Faiz Geliri", "gelir", "belirsiz", None),                             # DOFRB 30.09.2026 p43
    ("Faiz Geliri", "gelir", "faiz", "faiz_gelirleri"),
    ("Mevduat faiz gelirleri", "gelir", "faiz", "vadeli_mevduat"),
    # «repo» inside «antrepo» is a warehouse
    ("Ege Gübre Özel Antrepoculuk Tahmil", "varlik", "belirsiz", None),             # EGGUB 30.09.2026 Not 4 b) p16
    ("Ters repo işlemlerinden alacaklar", "varlik", "faiz", "repo"),
    # an exchange gain, whichever of the two endings is printed
    ("Faaliyetlerden elde edilen kur geliri", "gelir", "uygun", "kur_farki"),       # BRKSN 30.09.2026 p49
    ("Finansman faaliyetlerinden kur gelirleri", "gelir", "uygun", "kur_farki"),    # RODRG
    ("Kur farkı gelirleri", "gelir", "uygun", "kur_farki"),
    # a provision that is released, in the spelling with ğ
    ("Stok değer düşüklüğü karşılığı iptali", "gelir", "uygun", "karsilik_iptali"),  # POLHO 30.09.2026 Not 17
    ("Kıdem ve izin karşılığı iptali", "gelir", "uygun", "karsilik_iptali"),        # BUCIM 30.09.2026 Not 26 p43
    ("Dava karşılıkları iptal gelirleri", "gelir", "uygun", "karsilik_iptali"),     # PGSUS
    ("Karşılık iptal gelirleri", "gelir", "uygun", "karsilik_iptali"),
    # fund units are not a participation fund
    ("Yatırım fonları katılım belgeleri", "varlik", "belirsiz", "likit_fon"),       # GLYHO 30.09.2026 Not 7 p30
    ("Borçlanma araçları - Yatırım fonları katılım belgeleri", "varlik", "belirsiz", "likit_fon"),
    ("Katılım yatırım fonları katılım belgeleri", "varlik", "uygun", "katilim_kar_payi"),
    ("Katılım esaslı yatırım fonları", "varlik", "uygun", "katilim_kar_payi"),
    # a loan given to customers, alone or in one line with card receivables
    ("Tüketici kredileri", "varlik", "belirsiz", "verilen_kredi"),                  # KCHOL 30.09.2026 Not 9 p41
    ("Kurumsal ve ticari krediler", "varlik", "belirsiz", "verilen_kredi"),
    ("Tüketici kredileri ve kredi kartı alacakları", "varlik", "belirsiz", "karisik"),  # SAHOL 30.09.2026 Not 9 p27
    ("Kredi kartı alacakları", "varlik", "uygun", "kredi_karti_alacak"),            # a merchant's claim on the bank
    # the currency stands between the two words of a time deposit
    ("Banka / - vadeli TL mevduat", "varlik", "faiz", "vadeli_mevduat"),            # ALARK 30.09.2026 Not 5 p31
    ("Bankalar / Vadeli TL Mevduat", "varlik", "faiz", "vadeli_mevduat"),           # FRMPL
    ("Banka / - Vadeli ABD Doları mevduat", "varlik", "faiz", "vadeli_mevduat"),    # MOBTL 30.09.2026 Not 5 p23
    ("Banka / - vadesiz TL mevduat", "varlik", "uygun", "vadesiz_mevduat"),
    ("Vadeli TL katılım hesapları", "varlik", "uygun", "katilim_kar_payi"),
    # late-payment interest on sales, whatever word the statement uses for «late»
    ("Gecikmiş tahsilatlardan kaynaklı faiz geliri", "gelir", "belirsiz", "gecikme_faizi"),   # OYAKC 30.09.2026 p43
    # a lease under two printed spellings
    ("Kullanım Hakkı Varlıklarından Kısa Vadeli Yükümlülükler (TFRS- 16)", "borc", "uygun", "kiralama_borcu"),  # CITAS
    ("Kullanım Hakkı Yükümlükleri", "borc", "uygun", "kiralama_borcu"),             # ALBTN 30.09.2026 Not 5 p26
    # two banks in the spelling of SNICA's loan list
    ("İngbank", "borc", "faiz", "konvansiyonel_banka"),
    ("Finans Bank", "borc", "faiz", "konvansiyonel_banka"),
    ("Türkiye Finans Katılım Bankası", "borc", "uygun", "katilim_bankasi"),
])
def test_the_printed_label_gets_this_class(lexicon, label, screen, category, rule):
    c = lexicon.classify(label, "", screen)
    assert (c.category, c.rule_id) == (category, rule)


def test_a_loan_given_never_colours_a_debt_or_an_income(lexicon):
    assert next(r for r in lexicon.rules if r.id == "verilen_kredi").screens == ("varlik",)
    assert lexicon.classify("Banka kredileri", "", "borc").rule_id != "verilen_kredi"


def test_card_receivables_of_a_finance_company_are_loans_to_card_holders(lexicon):
    row = D.NoteRow(label="Kredi kartı alacakları", value=Decimal(69_000_000))
    bank = D._row_evidence(row, "varlik", lexicon, D.BANKA_ALACAK_KALEMI)
    shop = D._row_evidence(row, "varlik", lexicon, "ticari_alacaklar_kv")
    assert (bank.category, shop.category) == ("belirsiz", "uygun")
