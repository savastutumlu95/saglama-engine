"""0.4.17: the 30.06.2026 staging mechanisms.

Synthetic records below are [VARSAYIM] transports, never issuer facts. The
primary-PDF tests at the end pin the archived 30.06.2026 statements by sha256
and certify only the asserted reads, each hand-checked against the printed
page (balance identity, the cumulative current-period column, the section
subtotals the liability trees reconcile to).
"""

import pytest
from saglama_engine.engine import statements as engine
from saglama_engine.ir import parse as parser
from saglama_engine.ir.parse import norm


# --------------------------------------------------------------------------- #
# captions, markers and rows                                                   #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("caption, category, financial", [
    ("Kiralama İşlemlerinden Kaynaklanan Yükümlülükler", "kiralama_borclari", True),
    ("Kısa Vadeli Kiralama İşlemlerinden Doğan Yükümlülükler", "kiralama_borclari", True),
    ("Kira Yükümlülükleri", "kiralama_borclari", True),
    ("Kullanım Hakkı Yükümlülükleri", "kiralama_borclari", True),
    ("Operasyonel Kiralama İşlemlerinden Borçlar", "kiralama_borclari", True),
    ("Kiralama İşlemlerinden Kaynaklanan Borçlanmalar", "kiralama_borclari", True),   # GOLTS 31.03.2026 p4
    ("Finansal Kiralama İşlemlerinden Borçlar", "finansal_kiralama_borclari", True),
    ("Uzun Vadeli Diğer Finansal Yükümlülükler", "diger_finansal_yukumlulukler", True),
    # a bank loan is no lease, but it is a financial liability (0.4.18): a
    # borrowing row, never read as a non-debt row
    ("Banka Kredileri", None, True),
    ("Kredi Kartı Borçları", None, False),
])
def test_lease_wording_families(caption, category, financial):
    assert parser._extra_liability_category(norm(caption)) == category
    assert parser._is_financial_liability(norm(caption)) is financial


def test_finance_lease_code_exists_in_parser_and_engine():
    assert {"ek_finansal_kiralama_borclari_kv", "ek_finansal_kiralama_borclari_uv"} <= set(parser.EXTRA_LIABILITY_CODES)
    assert "ek_finansal_kiralama_borclari" in engine.EXTRA_LIABILITY_CAPTIONS


# --------------------------------------------------------------------------- #
# primary 30.06.2026 statements (archived, pinned)                             #
# --------------------------------------------------------------------------- #
PRIMARY = {
    "ATAKP": ("ATAKEY-PATATES-30.06.2026-SPK-Final-I_CC_87mzali.pdf", "228c818eb533ac1be7655bd58164a857164db8099c0e65735ea683418ced0c53"),
    "BAHKM": ("72_2026-yili-2donem-bagimsiz-denetim-raporu_6a7d6780f249f.pdf", "2929114300ed28daafa0f8b722d7787e7deb8f2cc1eb0d87e263b7c6878ff3fa"),
    "CANTE": ("202608201127521104.pdf", "738223944d18ad3ad7edc5306489569275afe554d15b7ba20f2b7e233420d1b6"),
    "CIMSA": ("Cimsa-Cimento-30.06.2026-Finansal-Tablo-ve-Dipnotlar.pdf", "d5be7e70b73a6281c1bed1b85d0b6e00e551368de5e6db2d67a6f888b2572550"),
    "EDATA": ("Finansal_Sonuclar_01.01.2026-30.06.2026.pdf", "d4eadc5093e2a39ce505166553cd07732b63cecc1fa7566239a282085d62ec88"),
    "EDIP": ("DipNot30062026.pdf", "df8ce8b4694b45d80481e6b34c1f48ac3f13e235d0f31bd4932e6474868e8bfc"),
    "EGGUB": ("2026Eggub_6_Aylik.zip", "ea1514ecbecf15ce6a4ff97a760176bf4442e19947fea3165d349cc9f7b5d2cd"),
    "EKGYO": ("Konsolide_Emlak_Konut_GYO_A_C5_9E_30-06-2026.pdf", "828b03585ee186f38332b306cfce7acf6ed969cbcfb74ce6c57cc927e877652d"),
    "EKSUN": ("63922819113301406530062026-Tarihli-Finansal-Tablo-ve-Dipnotlari.pdf", "d148629785e35dd9a5fb9a71fe13276a3c95a5dc4b5e748fe77a88cc2a1ffb5c"),
    "ENJSA": ("enjsa30haziran2026konsolidefinansaltablolar.pdf", "97da525c300b6072172a9eabe539b97144c7d4a09900301f7c72f1cb5d02c8d8"),
    "FONET": ("2026_finansal_tablolar_q2-TR.pdf", "73dfdab47ee0c3c841398ef4822d3fc13f245fb60936033db165f275333285b5"),
    "FORMT": ("BDR_Ara_20D_C3_B6nem_2030-06-2026.pdf", "c1446f256f3fed447532347abf9394e3f0366b42cf2ec4bb541b88332d1226ce"),
    "GOLTS": ("Goltas_Konsolide_Rapor_30.06.2026.pdf", "507e14d32c13cde4a854a1d1dea0428ea64cec11434f2dadacd628fb145d1923"),
    "GUNDG": ("finansal-rapor-30-06-2026.pdf", "b8d26ab8cd18425c000cfcae8c1c14cd4f523adf8e5ffcd38ad21b2b5b4955e5"),
    "HOROZ": ("HOROZ_finansal_rapor-e1d1c6d3.pdf", "e1d1c6d39425553cc33f803244e478586e707ac74a0063e901aeb3ebfa3d1dcf"),
    "HRKET": ("2026-2-donem-mali-tablolar-ve-dipnotlar.pdf", "7561d3dab133774dd4281193b734efeb658ba07719dac754dfd940631290f11a"),
    "KCHOL": ("koc-holding-a-s-spk-tr-30-06-2026.pdf", "6c6968f35d4212cbf3441a08c2bcb499f2324315f7d923ae0af2f16a5f9b2210"),
    "LKMNH": ("Lokman-Hekim-30.06.2026-BDR.pdf", "bc6e961aba61b1bb7a6cf84a50db71826ecd389778f4bbccb8460a6b88d0a05e"),
    "NTGAZ": ("Naturelgaz-SPK-30.06.2026.pdf", "a760234fe467d5b1153b098ef1ed3980936fdf33336bf520fde26aec31e4f897"),
    "OSTIM": ("2026-yili-2donem-bdrpdf-20260818114739.pdf", "5c002d16df8f9f00b433e2a8fa357b841d97ecc1ca66c1a98fd76a8e0994d4d9"),
    "PENTA": ("penta-report-spk-tr-30-06-2026.pdf", "a433be13ee814571621dd51b6bf697e52af9a48103a5c6e00bcdf47596c212db"),
    "SAHOL": ("1-ocak-30-haziran-2026-konsolide-finansal-tablolar.pdf", "f7bcaf497dbbb7f9c3be34d274ec8ef44ac6dd7ff90c520a7ea9282252d04db4"),
    "USAK": ("01.01.2026-30.06.2026-Hesap-Do_CC_88nemi-Mali-Tablo-ve-Dipnotlar_C4_B1.pdf", "f170800f487fd67a9b4f52e3361c4f6605b293d0991bf6857951a066ff617169"),
    "YEOTK": ("Yeo-Teknoloji-30.06.2026_BDR-4.pdf", "7fe1c85f88f4c06c217e2435c48e64b4abe14d5dcd4fb0043c97bfe566a22e6c"),
    "YUNSA": ("7240-finansal-tablo-dipnotlari.pdf", "a1f3cc2e998b8e470363afcef0de031cf23356373fcc6faecd4acc6682bb9fa3"),
}
PRIMARY.update({
    "EFOR": ("2026---6-Ayl_C4_B1k-Finansal-Tablolar.pdf", "bb50896450cbe58acaaa6551dfa05f7948c2d8ceea1cc7b774df76f6ba12d0d3"),
    "MGROS": ("migros-ticaret-a-s-30-06-2026-tr-639220824130126338.pdf", "0d349d5ce635b76d60009d32c0da35dd8b25a86eb6e4a25934e43eaea1637ea8"),
    "NETAS": ("30.06.2026_20Netas_20Konsolide_20SPK.pdf", "7df9bd0e35683aeb2a3c1ab8581fdbcc06d11a079795565bdae430c441a8d043"),
    "MARBL": ("1652318.pdf", "c720a9e1755d07759ab6ea81b2e08642d99155f6e40363d17f96013ad43d823f"),
    "DMSAS": ("30-921b6e.pdf", "1641b252bd1a61eb7e65646e53137367be1462ebb8a5d22166400dd3005c15f0"),
    "EGEPO": ("Nasmed-Finansal-Tablolar-ve-Dipnotlar_30.06.2026.pdf", "f284aa95ff291995bdd4cf3fbd6158eab3ba9baae9adb589bd01ec7a54369cc4"),
    "ALKLC": ("ALTINKILIC-30.06.2026-SPK-Raporu.pdf", "88a9912c4ecc356941ce7b293d83f362f8c76772de68a217bc72b892b8ac0906"),
    "EYGYO": ("fMWFYEOeWlJKzvzWLLSvvTuxYSohJIBEjBwVKNpu.pdf", "9750d41ffdaa8b4a6f9dfac688749d29618316d66fbff3e1b6d31cdee7195f80"),
    "DOFER": ("Dofer-Yapi-30.06.2026-Bagimsiz-Denetim-Raporu.pdf", "8a1e38b68e85e2028e6f193200075f69702cca982bcbe6eb5eb91cfbe07cc1bb"),
    "RALYH": ("finans2c2026.pdf", "496df445763c8f1b116813d030943d46e479478f19052c8a915d23b7d16602a9"),
    "GESAN": ("girisim-konsolide-bdr-30062026.pdf", "d27d1ca938565c4885483c9e0272b9f39b5c9f13145ad86aa1fbb2d224953e99"),
    "ARENA": ("ARENA_20SPK_20TR_2030_2006_202026.pdf", "dcb7686479d91ee654f39d48be90fc3d18a443eabf5dd20c3feeda15a157b5c3"),
    "BORSK": ("uploaded_6a6b6c6eb9f1d7.15528471.pdf", "6927c2355404fe140ff276a28d97580db5e3c2152d3a760220a33add55df0425"),
})
