# ❄️ Kocaeli Kar Tatili Botu

İki iş yapan küçük bir Telegram botu, tamamen GitHub Actions üzerinde çalışır:

1. **Akşam tahmini**: Her gün 20:00'de (Türkiye saati) Open-Meteo'dan İzmit için yarının verisini çeker, bir **"tatil ihtimali %"** hesaplar ve kısa bir özet yollar.
2. **Valilik takibi**: 15 dakikada bir `kocaeli.gov.tr` duyuru ve haber listelerine bakar. Eğitime ara verildiğine dair **yeni** bir duyuru çıkarsa hemen başlığı ve linki yollar.

```
.
├── forecast.py                  # akşam tahmini
├── watcher.py                   # valilik takibi
├── common.py                    # Telegram, HTTP, Türkçe metin eşleştirme
├── config.json                  # eşikler, ağırlıklar, anahtar kelimeler, sayfalar
├── data/seen.json               # görülen duyurular (Actions commit'ler)
├── tests/test_bot.py            # ağ gerektirmeyen testler
└── .github/workflows/
    ├── aksam-tahmini.yml
    └── valilik-takibi.yml
```

---

## Kurulum (adım adım)

### 1. BotFather'dan bot oluştur

1. Telegram'da **@BotFather**'ı aç (mavi tikli olan).
2. `/newbot` yaz.
3. Bota bir isim ver (ör. `Kar Tatili Kocaeli`).
4. Sonu `bot` ile biten bir kullanıcı adı ver (ör. `kocaeli_kar_tatili_bot`).
5. BotFather sana şuna benzer bir **token** verir:
   `7412345678:AAH...uzun...metin`
   Bunu kopyala ve kimseyle paylaşma. Bu senin `TELEGRAM_BOT_TOKEN` değerin.

### 2. Chat ID'ni al

1. Yeni oluşturduğun botu Telegram'da aç ve **Start**'a bas (ya da herhangi bir mesaj yaz, ör. `merhaba`). Bunu yapmazsan bot sana mesaj atamaz.
2. Tarayıcıda şu adresi aç (`<TOKEN>` yerine kendi token'ını koy):
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
3. Çıkan JSON'da `"chat":{"id":123456789, ...}` kısmını bul. Bu sayı senin `TELEGRAM_CHAT_ID` değerin.
   - Sonuç `{"ok":true,"result":[]}` ise bota bir mesaj daha atıp sayfayı yenile.
   - Bildirimleri bir **gruba** göndermek istersen botu gruba ekle, grupta bir mesaj yaz, aynı adresi yenile. Grup ID'si eksi ile başlar (ör. `-1001234567890`).

### 3. Repoyu GitHub'a gönder

Repoyu **public** yapmanı öneririm. Valilik takibi ayda yaklaşık 2.900 kez çalışıyor. Public repolarda Actions ücretsiz ve sınırsız, private repolarda ise ücretsiz kota ayda 2.000 dakika ve bu kota yetmez (her çalışma en az 1 dakika sayılıyor). Repoda gizli bir şey yok, token'lar Secrets'ta duruyor.

### 4. Secrets ekle

Repo sayfasında:
**Settings → Secrets and variables → Actions → New repository secret**

| Name | Secret |
|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather'dan aldığın token |
| `TELEGRAM_CHAT_ID` | getUpdates'ten aldığın sayı |

### 5. Actions'ın yazma iznini kontrol et

Valilik takibi `data/seen.json` dosyasını commit'liyor. Workflow bunun için `contents: write` izni istiyor, ama bazı hesaplarda bu genel ayarla kısıtlanmış olabiliyor:
**Settings → Actions → General → Workflow permissions → "Read and write permissions"** seçili olsun, **Save**.

### 6. İlk testi çalıştır

1. Repoda **Actions** sekmesine gir. Workflow'lar kapalıysa "I understand my workflows, go ahead and enable them" butonuna bas.
2. Soldan **Akşam tahmini** → **Run workflow** → `test` kutusu işaretli kalsın → **Run workflow**.
   Birkaç saniye içinde Telegram'a `🧪 TEST` etiketli, yarının gerçek verisiyle bir mesaj gelmeli.
3. Soldan **Valilik takibi** → **Run workflow** → `test` işaretli → **Run workflow**.
   Telegram'a şu rapor gelir: sitede kaç duyuru bulundu, ilk 5 başlık, başlıkta eşleşme olup olmadığı ve varsa hatalar. **Bu rapora mutlaka bak.** Başlıklar gerçek duyuru başlıklarıysa parser doğru çalışıyor demektir. Menü linkleri gibi alakasız şeyler görürsen `config.json` → `haric_yollar` listesine onların yolunu ekle.

Test modu `seen.json`'a dokunmaz ve commit atmaz.

### 7. Gerisi otomatik

- Valilik takibinin **ilk gerçek çalışması**, sitede o an duran duyuruları sessizce "görüldü" olarak kaydeder. Böylece eski duyurular için bildirim yağmaz. Bu turdan sonra yalnızca yeni duyurular bildirilir.
- Akşam tahmini her gün 20:00'de gelir.

---

## Tatil ihtimali nasıl hesaplanıyor?

Her bileşen 0 ile 1 arasında bir puan alır ("başlangıç" eşiğinde 0, "tam" eşiğinde 1, arada doğrusal). Sonra ağırlıklı ortalaması alınır:

| Bileşen | Veri | Varsayılan ağırlık | 0 → 1 aralığı |
|---|---|---|---|
| `kar` | Yarının toplam kar yağışı | 0.45 | 0.5 cm → 10 cm |
| `buzlanma` | Gece 00–08 arasında, sıcaklık ≤ 0.5°C olan saatlerde düşen yağış | 0.25 | 0.2 mm → 3 mm |
| `don` | Gece 00–08 minimum sıcaklık | 0.15 | +2°C → −5°C |
| `ruzgar` | Gece 00–08 en yüksek rüzgar hamlesi | 0.10 | 40 → 80 km/s |
| `yagis` | Yarının toplam yağışı (sağanak tatilleri için) | 0.05 | 10 → 40 mm |

Hepsi `config.json` → `tahmin` altında duruyor, istediğin gibi değiştirebilirsin. Ağırlıkların toplamının 1 olması gerekmiyor, kod normalize ediyor. Gece saat aralığını da (`gece_baslangic_saat`, `gece_bitis_saat`) oradan değiştirebilirsin.

Bu bir tahmin modeli değil, kaba bir sezgisel puan. Birkaç kar dönemi boyunca bot "%40" deyip tatil olan ya da "%80" deyip olmayan günleri not alırsan, eşikleri ona göre ayarlayabilirsin.

## Valilik takibi nasıl çalışıyor?

- `config.json` → `valilik.sayfalar` içindeki liste sayfaları (`/duyurular`, `/haberler`) çekilir.
- Parser bilerek **tek bir CSS sınıfına bağlı değil**. `header`, `nav`, `footer` ve menüler atılır. Kalan içerikte `kocaeli.gov.tr`'ye giden ve en az 15 karakterlik metni olan her link bir duyuru sayılır. Böylece site teması değişse bile büyük ihtimalle çalışmaya devam eder.
- Eşleştirme Türkçe karakterlere duyarsızdır ve kelimeler arasında boşluk tanır. Yani `"eğitime ara"` ifadesi, **"EĞİTİME 1 (BİR) GÜN ARA VERİLMİŞTİR"** başlığını da yakalar.
  - `guclu_ifadeler`: hem başlıkta hem de duyurunun metninde aranır.
  - `sadece_baslik_ifadeleri` (varsayılan: `tatil`, `ara verildi`, `idari izin` vb.): yalnızca başlıkta aranır. Bunlar metinde de aranırsa alakasız haberlerde de eşleşir. Tek başına "eğitim" bilerek listede yok, çünkü "Halk Eğitim", "uzaktan eğitim" gibi başlıklarda sürekli yanlış alarm veriyordu.
- Başlığı eşleşmeyen yeni bir duyurunun detay sayfası açılır ve metni de taranır, çünkü valilik çoğu zaman sadece "Basın Açıklaması" diye başlık atıyor.
- Hata durumu: Sayfa çekilemezse ya da hiç link çıkmazsa bot çökmez, durumu loglar. **Art arda 5** başarısız çalışmada sana tek bir uyarı yollar. Site düzelince de "tekrar çalışıyor" mesajı gelir.
- Telegram'a mesaj gönderilemezse duyuru "görüldü" olarak işaretlenmez, bir sonraki turda tekrar denenir.

## Bilinmesi gerekenler

- **GitHub'ın zamanlanmış çalışmaları dakikası dakikasına değildir.** Yoğun saatlerde 5–20 dakika gecikebilir. Valilik duyurusu genelde akşam 21–23 arası geldiği için pratikte yeterli.
- **60 gün kuralı:** Repoda 60 gün hiç aktivite olmazsa GitHub zamanlanmış workflow'ları otomatik kapatır. Yaz tatilinde kapanırsa kış başında Actions sekmesinden tekrar aç.
- **gov.tr erişimi:** Bazı devlet siteleri yurt dışı IP'lerini zaman zaman yavaşlatıyor ya da engelliyor. GitHub sunucuları da yurt dışında. Test raporunda sürekli timeout ya da 403 görürsen sebebi bu, 5 hata uyarısı da bunu haber verir.
- X/Twitter kazınmıyor. Sadece valiliğin resmi sitesine bakılıyor.

## Yerelde çalıştırma

```bash
pip install -r requirements.txt
python -m unittest discover tests        # ağ gerektirmez

export TELEGRAM_BOT_TOKEN=...
export TELEGRAM_CHAT_ID=...
python forecast.py --test
python watcher.py --test
```

Hava verisi: [Open-Meteo](https://open-meteo.com) (API key gerektirmez, CC BY 4.0).
