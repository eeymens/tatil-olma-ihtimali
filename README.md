# ❄️ Kocaeli Kar Tatili Botu

Tamamen GitHub Actions üzerinde çalışan bir Telegram botu:

| Ne | Ne zaman | Ne yapar |
|---|---|---|
| **Akşam tahmini** | Her gün ~19:45 | 6 ilçenin hava verisi + MGM uyarısıyla yarının **tatil ihtimali %**'sini hesaplar ve gruba **"Yarın tatil mi?"** anketi açar |
| **Valilik takibi** | 15 dakikada bir | Kocaeli Valiliğinin yeni tatil duyurusunu anında bildirir. Ayrıca **İstanbul, Sakarya, Yalova ve Bursa**'yı erken uyarı için takip eder |
| **MGM uyarıları** | 15 dakikada bir | Kocaeli için MGM'nin sarı, turuncu ve kırmızı uyarılarını bildirir |
| **Tahmin oyunu** | Sürekli | Anket cevaplarını toplar. Valilik kararı gelince kimin bildiğini ve puan tablosunu açıklar |
| **Öğrenen model** | Her pazar | Biriken verilerle lojistik regresyon eğitir. Model kurallardan isabetli çıkarsa oyunda botun yerine model oynar |

```
forecast.py   akşam tahmini (Open-Meteo + MGM → skor, kayıt, anket)
watcher.py    15 dk takip (valilikler, MGM, Telegram komutları, oyun sonuçları)
mgm.py        MGM MeteoUYARI parser
game.py       anket oyunu, sonuçlar, puan tablosu
history.py    data/history.csv (model verisi)
model.py      lojistik regresyon (bağımlılıksız)
common.py     Telegram, HTTP, Türkçe metin eşleştirme, takvim
config.json   bütün eşikler, ağırlıklar, kaynaklar, okul takvimi
data/         botun durumu (Actions commit'ler): seen.json, game.json, history.csv, model.json
```

---

## Kurulum

### 1. Bot oluştur (BotFather)

1. Telegram'da **@BotFather**'ı aç, `/newbot` yaz.
2. Bota bir isim ve sonu `bot` ile biten bir kullanıcı adı ver.
3. Verdiği **token**'ı sakla: `TELEGRAM_BOT_TOKEN`.

### 2. Grubu hazırla

Oyun için bir **grup** lazım. Kanalda anketler anonim olmak zorunda olduğu için kimin ne oyladığı görülemez, oyun çalışmaz. Kanalı istersen bildirimler için ayrıca ekleyebilirsin (aşağıda).

1. Bir Telegram grubu kur, arkadaşlarını ve botu ekle.
2. Grupta `/id` yaz. Bot 15 dakika içinde grubun ID'siyle cevap verir (eksiyle başlar, ör. `-1001234567890`).
   - Bot henüz kurulmadıysa: grupta `@botunun_adı merhaba` yaz ve `https://api.telegram.org/bot<TOKEN>/getUpdates` adresinde `"chat":{"id":-100...` satırını bul.
3. Kendi ID'ni de not et. Bota özelden `/id` yazarak ya da @userinfobot'tan alabilirsin.

### 3. Secrets

Repo → **Settings → Secrets and variables → Actions → New repository secret**

| Name | Değer | Zorunlu mu |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather'dan aldığın token | ✅ |
| `TELEGRAM_CHAT_ID` | Bildirimlerin gideceği chat'ler, **virgülle**: `7474115010,-1001234567890` | ✅ |
| `TELEGRAM_ADMIN_ID` | Senin kişisel ID'n. Hata uyarıları, model raporları ve `/sonuc` komutu için | İsteğe bağlı |
| `TELEGRAM_OYUN_CHAT_ID` | Oyun anketinin gideceği grup. Boş bırakılırsa listedeki ilk grup kullanılır | İsteğe bağlı |

- Bildirimler listedeki **her** chat'e gider: kişisel sohbet, grup ve kanal.
- Oyun anketi sadece **bir gruba** gider. Kanallar otomatik atlanır, çünkü kanalda anketler anonim olmak zorunda ve kimin ne oyladığı görülemez. Grup yoksa anket sana özelden gelir.

#### Kanal kurmak (isteğe bağlı)

Okuldan daha çok kişinin sadece bildirimleri takip etmesini istiyorsan:
1. Telegram'da *New Channel* → isim ver → **Public** seç ve bir link adı belirle (ör. `kocaelikartatili`).
2. Kanal ayarları → Administrators → *Add Admin* → botu ekle. Sadece **Post Messages** izni yeterli.
3. `TELEGRAM_CHAT_ID` listesine `@kocaelikartatili` ekle, ör. `7474115010,-1001234567890,@kocaelikartatili`.
   - Kanalı private yaparsan `@ad` yerine kanalın `-100...` ile başlayan ID'sini yazman gerekir. Bu ID'yi bulmak için kanaldan bir mesajı **@userinfobot**'a ilet.
- `TELEGRAM_ADMIN_ID` boş bırakılırsa listedeki ilk kişisel ID (eksisiz olan) admin sayılır.

### 4. Ayarlar

- **Settings → Actions → General → Workflow permissions → Read and write permissions → Save**
- Repoyu **public** yap. Takip ayda yaklaşık 2.900 kez çalışıyor, private repoların ücretsiz kotası ayda 2.000 dakika ve bu kota yetmez.

### 5. Test

**Actions** sekmesinden her workflow'u `test` kutusu işaretli olarak çalıştır:

| Workflow | Test modunda ne olur |
|---|---|
| Akşam tahmini | `🧪 TEST` etiketli tahmin ve gruba örnek bir anket. Hiçbir şey kaydedilmez |
| Valilik takibi | Her valilikten kaç duyuru bulduğunu, MGM'den dönen ham yanıtın başını ve oyun chat'ini raporlar |
| Model eğitimi | Eldeki veriyle eğitim dener, raporu sana özelden atar |

Test modları `data/` klasörüne dokunmaz.

### 6. Zamanlamayı sağlama al (önemli)

GitHub'ın kendi zamanlayıcısı **güvenilir değil**. İlk gün "15 dakikada bir" çalışması gereken takip 13 saatte 2 kez çalıştı, sonra 13 saat boyunca hiç çalışmadı. Çözüm, workflow'ları ücretsiz [cron-job.org](https://cron-job.org) üzerinden tetiklemek. İşleri **Zamanlayıcıyı kur** workflow'u otomatik oluşturuyor, senin sadece iki anahtar alman gerekiyor:

1. **cron-job.org API anahtarı:** [cron-job.org](https://cron-job.org)'da ücretsiz hesap aç → **Settings** → **API** → *Create API key*.
   - IP kısıtlaması ekleme. GitHub sunucularının IP'si sabit değil.
2. **GitHub token'ı:** GitHub → Settings → Developer settings → **Fine-grained personal access tokens** → *Generate new token*
   - Expiration: 1 yıl
   - Repository access: *Only select repositories* → `tatil-olma-ihtimali`
   - Permissions → Repository permissions → **Actions: Read and write**. Başka bir izin verme.
3. Repo → Settings → Secrets and variables → Actions'a ekle:
   - `CRONJOB_API_KEY`: 1. adımdaki anahtar
   - `GH_DISPATCH_TOKEN`: 2. adımdaki token
4. Actions → **Zamanlayıcıyı kur** → *Run workflow*.
   - cron-job.org'da 3 iş oluşturulur: takip (15 dakikada bir), akşam tahmini (19:45), model eğitimi (pazar 09:17).
   - Kurulum sonunda bir deneme tetiklemesi yapılır, Telegram'a test raporu gelir.
   - Workflow'u tekrar çalıştırmak güvenli: işler kopyalanmaz, güncellenir.

GitHub token'ı cron-job.org'da saklanıyor. Bu yüzden token'a sadece bu repoda workflow tetikleme izni ver, 2. adımdaki ayarlar bunu sağlıyor. Token'ın süresi dolunca yenisini al, `GH_DISPATCH_TOKEN`'ı güncelle ve **Zamanlayıcıyı kur**'u tekrar çalıştır. Bir iş üst üste 3 kez başarısız olursa cron-job.org sana e-posta atar.

GitHub'ın kendi zamanlayıcısı da yedek olarak açık kalıyor. Aynı iş iki kez tetiklenirse sorun olmaz: aynı duyuru tekrar gönderilmez, akşam tahmini ve anket de her gün için bir kez gider.

Bir güvenlik önlemi daha var: tahmin işi gecikip gece yarısından sonra çalışırsa, "yarın" yerine **bugünü** tahmin eder. Böylece hedef okul günü kaymaz.

---

## Telegram komutları

| Komut | Ne yapar |
|---|---|
| `/ihtimal` | Yarının güncel tatil ihtimali |
| `/skor` | Tahmin oyunu puan tablosu |
| `/id` | Bu sohbetin chat ID'si |
| `/sonuc evet` veya `/sonuc hayir` | Sonucu elle düzeltir, isteğe bağlı tarih alır: `/sonuc evet 2026-12-07` (**sadece admin**) |

Botun sunucusu yok, komutları 15 dakikada bir okuyor. Bu yüzden cevap **en geç 15 dakika** içinde gelir.

---

## Nasıl çalışıyor?

### Tatil ihtimali (kural tabanlı)

Her bileşen 0 ile 1 arasında bir puan alır. Puan "başlangıç" eşiğinde 0, "tam" eşiğinde 1, arada doğrusal artar. Sonra ağırlıklı ortalaması alınır:

| Bileşen | Veri | Ağırlık |
|---|---|---|
| `soguk_yagis` | **Soğuk + yağışlı gün:** en sıcak ilçenin gündüz maksimumu (8 → 4°C) **×** günlük yağış (2 → 8 mm). İkisi birlikte olmalı | 0.45 |
| `kar` | Yarının toplam karı (0.5 → 10 cm) | 0.19 |
| `uyari` | Yarın için MGM uyarısı: sarı 0.5, turuncu 0.85, kırmızı 1.0. Kış hadisesi değilse (rüzgar, yağmur vb.) ×0.6 | 0.17 |
| `buzlanma` | Gece 00–08 arası, sıcaklık ≤ 0.5°C iken düşen yağış (0.2 → 3 mm) | 0.08 |
| `don` | Gece minimum sıcaklığı (+2 → −5°C) | 0.06 |
| `ruzgar` | Gece en yüksek rüzgar hamlesi (40 → 80 km/s) | 0.03 |
| `yagis` | Toplam yağış, sağanak tatilleri için (10 → 40 mm) | 0.02 |

**Neden `soguk_yagis` en ağır bileşen?** Kocaeli'de tatili çoğunlukla kar değil, "gündüz bile ~5°C'nin altında kalan, yağışlı ve soğuk" günler getiriyor. Eski kurallar 6-7 Şubat 2025, 20 Şubat 2025 ve 12 Ocak 2026 tatillerine %4–9 veriyordu, çünkü arşiv o günlerde neredeyse hiç kar göstermiyor. Öte yandan 18 Mart 2022'de 13 cm, 13 Ocak 2026'da 2.8 cm kar vardı ama il geneli tatil olmadı. Öğrenen model de aynı şeyi buldu: en güçlü ağırlıkları `tmax` (−0.95), `night_tmin` (−0.51) ve `precip_mm` (+0.50), kar ağırlığı ise 0.

Eşikler ve ağırlık, 15 etiketli "zor" günde (haberle doğrulanmış tatil ve okul açık günleri) küçük bir grid search ile seçildi. Aşırı uydurmamak için yuvarlak, yorumlanabilir eşikler tercih edildi; sıradan kış günlerinde (`varsayim`) en yüksek skor %20'nin altında kalmak zorundaydı.

| | Eski kurallar | Yeni kurallar |
|---|---|---|
| Brier, zor günler (düşük iyi) | 0.369 | 0.243 |
| İsabet, zor günler | %53 | %67 |
| Sıradan kış günlerinde en yüksek skor | %4 | %2 |

`tmax` için "en kötü ilçe" değil **en sıcak ilçenin** maksimumu kullanılıyor (`worst_case` öyle topluyor). Bu bilerek: "il genelinde gündüz bile soğuk" anlamına geliyor. `history.csv`'deki `kural_pct` sütunu formül değişince `scripts/kural_yeniden_hesapla.py` ile güncellenir. Model eğitimi workflow'u bunu her çalışmada otomatik yapar.

- **Hava verisi 6 ilçeden** (İzmit, Kartepe, Gebze, Kandıra, Gölcük, Karamürsel) tek istekte çekilir ve her özellik için **en kötü ilçe** alınır. Valilik il geneli için karar veriyor, İzmit merkezde kar yokken yüksek ilçelerde olabilir. Noktalar `config.json` → `konum.noktalar` altında.
- **Kış uyarısı tabanı:** MGM kar, buzlanma ya da soğuk için uyarı verdiyse ihtimal sarıda **%50**, turuncuda **%75**, kırmızıda **%90**'ın altına inmez (`kis_uyarisi_taban_pct`). Bu kural 7 Aralık 2026'dan çıktı: İzmit merkezin verisi kar göstermezken valilik MGM'nin kuvvetli kar beklentisiyle tatil etti.
- **Sağanak ve fırtına:** Bot sadece kara bakmıyor. Kış dışı MGM uyarılarında (sağanak, fırtına) ihtimal turuncuda **%40**'ın, kırmızıda **%70**'in altına inmez (`diger_uyari_taban_pct`). 15-16 Ekim 2026'da turuncu sağanak uyarısıyla il geneli tatil oldu, ama turuncu yağmur uyarısı çoğu zaman tatil getirmiyor, bu yüzden taban kış uyarısından düşük. Rüzgar ve toplam yağış da küçük ağırlıklı bileşen olarak hesapta.
- **Sezon Ekim–Nisan:** Ekim ve Nisan "sessiz ay" (`sessiz_aylar`). Tahmin her akşam hesaplanıp `history.csv`'ye yazılır, ama mesaj ve anket sadece ihtimal **%20** ve üstündeyse gider. Böylece sağanak tatilleri de kayda girer ve grup her akşam boş yere rahatsız edilmez.
- MGM'ye ulaşılamazsa `uyari` bileşeni hesaptan çıkarılır ve kalan ağırlıklar yeniden ölçeklenir. Hepsi `config.json` → `tahmin` altında.

### Tahmin oyunu

1. 20:00'de gruba anket gelir: *"Yarın okullar tatil mi? 🤖 Bot: Evet (%65)"*
2. Kocaeli Valiliği "eğitime ara", "okullar tatil" gibi bir duyuru yayınlarsa (`tatil_sinyali_ifadeleri`) o gün **tatil** sayılır. Anket kapanır ve bilenler ile puan tablosu açıklanır.
   - Duyuruda "2 (İki) Gün" gibi bir süre geçiyorsa sonraki okul günleri de tatil sayılır, o akşamlar anket açılmaz.
3. O okul günü saat **10:00**'a kadar duyuru gelmezse gün **okul var** olarak kapanır.
4. Duyuruda sadece **taşımalı eğitim** ya da **bazı ilçeler** geçiyorsa (`kismi_tatil_ifadeleri`) ve "ilimiz genelinde tüm…" gibi bir il geneli ifadesi yoksa (`il_geneli_ifadeleri`), bildirim "il geneli tatil sayılmadı" notuyla gelir ve gün tatil sayılmaz. 8 Aralık 2026'da bot taşımalı kararını tatil saymıştı, bu kural ondan çıktı.
5. Yine de yanlış sonuçlanan bir gün olursa admin `/sonuc` ile düzeltir. Puanlar otomatik yeniden hesaplanır.

Hafta sonları, ara tatiller ve sezon dışı aylarda (Mayıs–Eylül) anket açılmaz. Ekim ve Nisan'da sadece ihtimal %20 ve üstündeyse açılır. Okul takvimi `config.json` → `takvim` altında, 2026-27 MEB takvimi girili. Yeni yılda güncellemen gerekir.

Bilinmesi gereken bir sınırlama: Telegram oyların ne zaman verildiğini bildirmiyor. Duyuru sitede çıktıktan sonra bot onu en geç 15 dakika içinde fark ediyor, bu arada verilen oylar da sayılabilir.

### Öğrenen model

- Her okul günü akşam tahmininin bütün girdileri `data/history.csv`'ye yazılır. Gerçekleşen sonuç da oyunla aynı mekanizmayla `etiket` sütununa işlenir.
- Her pazar `model.py` lojistik regresyon eğitir. Kural tabanlı skorla karşılaştırmak için leave-one-out yöntemiyle isabet ve Brier skoru hesaplar.
- En az 20 etiketli gün ve en az 3 tatil günü birikince eğitim başlar. Akşam mesajında *"🤖 Öğrenen model: %X"* satırı çıkar.
- Oyunda botun yerine modelin oynaması için iki şart var: model zor günlerde kurallardan isabetli olmalı **ve** en az 15 tatil günü görmüş olmalı (`config.json` → `model.oyun_min_tatil`). Az veride "kurallardan iyi" çıkmak şans olabilir.
- **İşaret kısıtları** (`model.isaretler`): kar, gece karı, buzlanma ve MGM uyarısının ağırlığı eksiye düşemez. Az veride model "kar arttıkça tatil azalıyor" gibi tesadüfi ters ilişkiler öğrenebiliyor (ör. 18 Mart 2022'de 13 cm kara rağmen il geneli tatil yoktu, 6-7 Şubat 2025'te arşiv 0 cm gösterirken buzlanmadan tatil oldu). Kısıt bunu engeller, ilişki gerçekten varsa ağırlık 0'da kalır.
- **Geçmiş gün eklemek için** Actions → **Geçmiş veri ekle** workflow'unu çalıştır. Tarih(ler)i, tatil olup olmadığını ve biliyorsan o günkü MGM uyarısını gir. Open-Meteo'nun tahmin arşivinden o günün verisi çekilip etiketiyle `history.csv`'ye yazılır.
- **Toplu geçmiş veri:** `data/gecmis_etiketler.csv` haberlerle doğrulanmış 2022–2026 günlerini tutar. Workflow'u **dosyadan** kutusu işaretli çalıştırınca hepsi eklenir ve model eğitilir. Dosyaya satır ekleyerek büyütebilirsin. Veri bilerek şu kurallarla veriliyor:
  - **Bilinmeyen MGM uyarısı boş kalır, 0 yazılmaz.** Geçmiş günlerin uyarısı arşivlenmiyor. 0 yazsaydık model "uyarı yokken de tatil oluyor" diye yanlış öğrenirdi. Model boş değerleri "ortalama" kabul eder, böylece o satırlar uyarı ağırlığını hiç etkilemez. Kural skoru da o günlerde uyarıyı hesaptan çıkarır.
  - **Sadece il geneli tatil = 1.** Sadece bir ilçede ya da sadece taşımalı eğitimde tatil olan günler 0'dır (`zor_negatif`). Kar yağıp okulun açık kaldığı bu günler modelin en çok öğrendiği günler.
  - **Sıradan kış günleri** (`normal_aday`, `kaynak=varsayim`): Sadece tatil ve karlı günleri vermek, modele "kış günlerinin yarısı tatil" gibi saçma bir oran öğretir. Bu yüzden sıradan günler de 0 olarak eklenir. Etiketleri varsayım olduğu için hava verisi kar, buzlanma ya da don gösterirse o gün **atlanır**.
  - **Tarih özelliği yok.** Tatiller 2022 Mart, 2025 Şubat ve 2026 Ocak'ta toplanıyor. Model yıla ya da aya bakamaz, sadece havaya bakar.
  - **Canlı kayıtlar ezilmez.** Akşam tahmininin yazdığı günlerin gerçek MGM uyarısı var, dosya onlara dokunmaz.
  - Model ile kuralların karşılaştırması `varsayim` günleri hariç tutularak yapılır. O günler herkes için kolay ve isabeti şişirir.
- `history.csv`'deki `kaynak` sütunu: `canli` (akşam tahmini), `gecmis` (haberle doğrulanmış), `varsayim` (sıradan kış günü).

### Valilik takibi

- Her valilikte **ana sayfa**, **`/basin-aciklamalari`** ve **`/duyurular`** takip ediliyor. Kar tatili kararları "Basın Duyurusu" olarak **Basın Açıklamaları** listesinde yayımlanıyor. 7 Aralık 2026 kararı `/duyurular` ve `/haberler`'de hiç görünmedi, ilk sürüm onu bu yüzden kaçırdı.
- **İstanbul ve SSL:** istanbul.gov.tr zincirdeki ara sertifikayı göndermiyor. Tarayıcılar bu sertifikayı kendileri indirip tamamlıyor, Python tamamlamıyor. Bu yüzden GlobalSign'ın ara sertifikası `certs/` klasöründe tutuluyor ve sadece bu kaynakta güvenilen kök sertifikalara **ekleniyor** (`"ek_sertifikalar"`). Doğrulama kapalı değil: zincir yine güvenilen bir köke kadar kontrol ediliyor.
  - Ara sertifikanın geçerliliği 23 Haziran 2029'da bitiyor. Site daha önce sertifika değiştirirse İstanbul takibi hata vermeye başlar ve 5 hatadan sonra sana uyarı gelir. Bu durumda Actions → **Ara sertifika bul** workflow'unu çalıştır. Workflow yeni ara sertifikayı, sitenin sertifikasında yazan GlobalSign adresinden indirir, zinciri doğrular ve PEM'i loga yazar. O PEM'i `certs/` altındaki dosyayla değiştirmen yeterli.
- Yeni bir liste sayfası aramak gerekirse Actions → **Sayfa keşfi** workflow'u, verdiğin sayfadaki ilgili linkleri loga yazar.
- Parser bilerek tek bir CSS sınıfına bağlı değil. `header`, `nav` ve `footer` atılır, kalan içerikte aynı siteye giden ve başlık uzunluğunda metni olan her link duyuru sayılır. Bütün valilik siteleri aynı altyapıyı kullandığı için komşu illerde de aynı parser çalışır.
- Eşleşme Türkçe karakterlere duyarsız ve kelimeler arasında boşluk tanıyor: `"eğitime ara"` ifadesi **"EĞİTİME 1 (BİR) GÜN ARA VERİLMİŞTİR"** başlığını da yakalar.
  - `guclu_ifadeler`: başlıkta ve duyuru metninde aranır.
  - `tatil_sinyali_ifadeleri` (`eğitime ara`, `okullar tatil` vb.): oyunda günü "tatil" yapan, daha dar liste. "Yüz yüze eğitime başlanacak" gibi duyurular bildirim olarak gelir ama sonucu etkilemez.
  - `sadece_baslik_ifadeleri` (`tatil`, `ara verildi`, `idari izin` vb.): sadece başlıkta aranır. Tek başına "eğitim" bilerek listede yok, çünkü "Halk Eğitim", "uzaktan eğitim" gibi başlıklarda yanlış alarm veriyordu.
- Her kaynağın ilk çalışmasında mevcut duyurular sessizce kaydedilir. Sonrasında yalnızca yeni duyurular bildirilir.
- Bir kaynak art arda 5 kez başarısız olursa admin'e tek bir uyarı gider. Kaynak düzelince "tekrar çalışıyor" mesajı gelir.
- Komşu il eklemek için `config.json` → `valilik.kaynaklar` listesine `{"ad": "Düzce", "sayfalar": ["https://www.duzce.gov.tr/duyurular"]}` ekle.

### Komşu il kararıyla ihtimal güncellemesi

Kocaeli'nin kararı çoğu zaman İstanbul'dan sonra geliyor. Akşam tahmini yapılmışken (hedef gün okul günü, Kocaeli henüz karar vermemiş, sonuç saati geçmemiş) komşu bir il **il geneli** tatil ilan ederse gruba bir kez şu mesaj gider:

> 📢 **İstanbul tatil etti**, Kocaeli için ihtimal güncellendi: %30 → %70

- **Formül** (`config.json` → `komsu`): `yeni = max(eski + ekle, en_az)`, en fazla %95. Aynı gün ikinci bir komşu gelirse güncel ihtimalin üstüne uygulanır.

  | İl | ekle | en az | Gerekçe |
  |---|---|---|---|
  | İstanbul | +30 | %70 | Bulunan bütün il geneli İstanbul tatillerinde (Mart 2022, Şubat 2025, Ocak 2026, 15-16 Ekim 2026) Kocaeli de tatil etti. Çoğunda İstanbul önce açıkladı. |
  | Sakarya | +20 | %60 | Mart 2022 ve 6 Şubat 2025'te Sakarya il geneliyle Kocaeli birlikte tatil etti. |
  | Yalova | +15 | %50 | Mart 2022 ve Ekim 2026'da birlikte. Kıyı ili, hava benzerliği daha zayıf. |
  | Bursa | +10 | %40 | Bursa il geneli tatili nadir, genelde sadece dağ ilçelerini kapatıyor. |

  Değerler az sayıda vakadan elle seçildi. Canlı veri biriktikçe gözden geçirilmeli.
- **Sadece il geneli sayılır.** Taşımalı ya da ilçe kararları (`kismi_tatil_ifadeleri`) ihtimali değiştirmez. Duyuruda tarih geçiyorsa hedef günle eşleşmesi gerekir.
- **Spam yok:** her il için günde en fazla bir mesaj. Kocaeli kendi kararını açıkladıysa hiç mesaj gitmez.
- **Oyun anketi değişmez.** Sadece bilgi mesajı. Ama bot o andan sonra güncel ihtimalle oynar: `game.json`'da o günün `bot_pct`/`bot_tahmin` değeri güncellenir (ilk tahmin `bot_ilk`'te saklanır), `forecast.bot_vote()` ve `/ihtimal` de güncel ihtimali kullanır. Gerekçe: oyuncular da komşu kararını görüp oylarını değiştirebiliyor, bot da aynı bilgiyle oynasın.
- **Kayıt:** `history.csv`'deki `komsu_tatil` sütunu o gün komşu il geneli tatil ettiyse 1 olur (canlı günlerde varsayılan 0, geçmiş günlerde boş). **Modelin özelliği değil:** geçmiş satırlarda bu bilgi yok, eklense model onu "bilinmiyor" sayıp neredeyse hiç öğrenemezdi. Yeterli canlı veri birikince (ör. birkaç kış, en az 10 komşu tatilli gün) `history.FEATURES`'a eklenebilir.

### MGM uyarıları

MGM'nin MeteoUYARI haritasını besleyen servis (`servis.mgm.gov.tr`) **resmi olarak belgelenmemiş**. Bu yüzden parser şemaya bağlı yazıldı: JSON'da Kocaeli'yi işaret eden değerleri arar (il/ilçe kodları `941xx` ya da "Kocaeli" metni) ve bunların altında durduğu renk anahtarından seviyeyi çıkarır. Bu, botun en az doğrulanmış parçası:

- **Valilik takibi testindeki "MGM" satırına bak.** Hata görürsen ya da hiç uyarı yokken ham yanıt boş liste değilse raporu paylaş, parser ona göre ayarlanır.
- Servise ulaşılamazsa bot çökmez: tahmin bu bileşen olmadan hesaplanır ve 8 başarısız denemeden sonra admin'e tek bir uyarı gider.
- Bildirim eşikleri: kış hadiseleri (kar, buzlanma, soğuk, çığ) için **sarı ve üstü**, diğer hadiseler için **turuncu ve üstü**. Ayarı `config.json` → `mgm` altında.

---

## Bilinmesi gerekenler

- GitHub'ın zamanlayıcısı saatlerce gecikebiliyor ya da çalışmaları atlayabiliyor. Bu yüzden **6. adımdaki cron-job.org kurulumu** fiilen zorunlu.
- Repoda 60 gün hiç aktivite olmazsa GitHub zamanlanmış workflow'ları kapatır. Yaz tatilinde kapanırsa kış başında Actions sekmesinden tekrar aç.
- Bazı devlet siteleri yurt dışı IP'lerini zaman zaman yavaşlatıyor ya da engelliyor. GitHub sunucuları da yurt dışında. Kalıcı bir sorun olursa hata uyarısı seni haberdar eder.
- X/Twitter kazınmıyor.

## Yerelde çalıştırma

```bash
pip install -r requirements.txt
python -m unittest discover tests        # ağ gerektirmez; GitHub'da "Testler" workflow'u da çalıştırır

export TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=...
python forecast.py --test
python watcher.py --test
python model.py --test
```

Hava verisi: [Open-Meteo](https://open-meteo.com) (CC BY 4.0). Uyarılar: [MGM MeteoUYARI](https://www.mgm.gov.tr/meteouyari/).
