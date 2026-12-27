# Sağlama'nın hesap motoru

Bir şirketin hissesi katılım finansı ölçütlerine uyuyor mu? Türkiye'deki standart üç orana bakar: faizli borç, faiz getiren varlık ve uygun olmayan gelir. [saglama.com](https://www.saglama.com) bu oranları 325 şirketin kendi finansal tablolarından hesaplar ve her tutarın sayfasını yazar. Katılım Endeksi'ndeki 236 şirketin 232'si bunların içinde.

Hesabı yapan kod burada. İndirin ve tek komut çalıştırın:

```sh
git clone https://github.com/savastutumlu95/saglama-engine
cd saglama-engine
make
```

Python 3.11 ya da yenisi gerekir. `python3` daha eskiyse: `make PY=python3.13`.

Testler çalışır ve 16 gerçek şirketin oranları gözünüzün önünde yeniden hesaplanır. BİM'in hesabını satır satır görmek için `.venv/bin/saglama-engine explain BIMAS` yazın.

**Şüphe varsa aralık verir.** Yalnız «banka kredileri» yazan bir satır, bankanın faiz mi aldığını, kâr payı mı istediğini söylemez. Alt sınır ispatlanan tutardır, üst sınır ise ihtimali kapanmayan her şeyi sayar. Şirketin beyanı yalnız bir yerde alt sınırı oynatır: kendi formunda katılım bankası kredisi yazıyorsa bu tutar her şirkette alt sınırdan düşülür, sayfa da tutarı ve formu yazar. Eşik ikisinin arasında kalırsa sonuç «karar şirketin beyanına bağlı» olur.

**Yerini bulamadığı borç satırında durur.** Borç adı taşıyan bir satır yerine konamıyorsa tablonun tamamı reddedilir. 1.2.0 sürümünden beri tersi de geçerli: bir satır ancak adı borç olmayan kalemlerin listesindeyse «borç değil» sayılır, iki listede de olmayan ad tabloyu durdurur ve her bölümün satırları şirketin bastığı toplamı vermek zorundadır. Yayımdaki 325 tablonun 6.388 yükümlülük satırının tamamı [burada](liabilities). Bu kural 2026 yazında yanlış çıkan bir orandan doğdu. Site %3,38 yazıyordu, doğrusu yaklaşık %34,2 idi: okuyucu «Finansal Borçlanmalar» adını tanımamış, satırı atlamıştı. Nasıl bulunduğu ve neyin değiştiği İngilizce olarak [burada](docs/the-3.38-percent.md). Satır satır görmek için `.venv/bin/saglama-engine debt-lines` yazın.

**Raporları yapay zekâ okur.** Her tablo birbirinden habersiz iki ayrı yapay zekâ okumasından geçer, farkları üçüncü bir okuma belgenin üzerinde çözer. Koddaki «kör okuma», «hakem» ve «üçüncü okuma» sözleri bu okumaları anlatır. Bunlar bir denetçinin ya da kurulun incelemesi değildir. Kararı ben veririm, sorumlusu benim. Programın okuma kuralları bir tutarı bulamıyorsa yapay zekâ o rapor için bir talimat yazar: sayfa, satır ve sütun; tutarı hiçbir zaman yazmaz. 325 rapordan 248'inin böyle bir talimatı var.

**Burada olmayanlar.** PDF okuyucusu (yaklaşık 15.500 satır), belgelerin indirilmesi, site ve şirketlerin raporları. Raporlar şirketlere aittir; ben yalnız tutarı, satırın adını, sayfasını, adresini ve belgenin SHA-256 özetini koydum. Yani hesabımı burada denetleyebilirsiniz. Okumamı denetlemek için şirketin PDF'ini verdiğim sayfada açmanız gerekir.

Ölçüm bir fetva ya da yatırım tavsiyesi değildir. Borsa İstanbul ve TKBB ile bir bağım yok.

Kodu yapay zekâ ajanlarıyla yazdım, çoğunu Claude Code ile. Ne yapacağına ben karar veririm, ben denetlerim, yazdığı sonuçtan ben sorumluyum.

Lisans: [AGPL-3.0](LICENSE). Kapalı bir üründe kullanmak isterseniz savas@saglama.com adresine yazın.

Savaş Tutumlu, İstanbul
