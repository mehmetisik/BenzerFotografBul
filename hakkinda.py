# -*- coding: utf-8 -*-
"""
"Hakkında" penceresinin içeriği.
Program her geliştirildiğinde burası da güncellenir: SURUM, OZELLIKLER ve GECMIS.
"""

PROGRAM = "Benzer Fotoğraf ve Video Bulucu"
SURUM = "2.6"
TARIH = "17.12.2026"

GELISTIREN = "Mehmet Işık"
KODLAYAN = "Claude (Anthropic'in yapay zekâ asistanı)"

KISA = ("Binlerce fotoğraf ve video arasında aynı ya da birbirine benzeyen dosyaları bulan, "
        "gereksizleri güvenle temizlemenizi ve arşivinizi düzenlemenizi sağlayan bir Windows "
        "programı. Her şey bilgisayarınızda yapılır; hiçbir fotoğraf bir yere gönderilmez.")

# (başlık, [maddeler])
OZELLIKLER = [
    ("Kopyaları bulma", [
        "Görsel benzerlik: dosya adı ve tarihine değil, görüntünün içeriğine bakar; küçültülmüş, "
        "sıkıştırılmış, farklı isimle kaydedilmiş ya da hafif düzenlenmiş kopyaları bulur.",
        "Birebir aynı içerik, aynı ad, aynı boyut; ek koşul olarak aynı çözünürlük ve aynı tarih.",
        "Hazır ayarlar: Önerilen, Sıkı, En güvenli, Geniş.",
        "Videolarda da çalışır (videonun 5 farklı anı karşılaştırılır).",
        "Her grupta saklanması önerilen dosya: en yüksek çözünürlüklüler arasından EN NET olanı.",
    ]),
    ("Diğer işlemler", [
        "Kişilere göre gruplama (yüz tanıma); kişilere isim verme ve birleştirme, isimler hatırlanır.",
        "Yüz olan / olmayan fotoğrafları ayırma.",
        "Kötü fotoğrafları bulma: bulanık, çok karanlık, boş, aşırı parlak, ekran görüntüleri, "
        "WhatsApp'tan gelenler, çok küçük resimler.",
        "İki klasörü karşılaştırma: biri diğerinde var mı, hangileri sadece birinde?",
        "Bütün fotoğrafları/videoları listeleme; klasöre ya da gün / hafta / ay / yıla göre gruplama.",
        "Kaynağa göre ayırma (Grupla → 📲 Kaynağa göre): kamera, TikTok, WhatsApp, Snapchat, "
        "Instagram, Facebook, Telegram, Pinterest, CapCut, ekran görüntüleri…",
    ]),
    ("Dosyalarla çalışma", [
        "Sil (onaylı), taşı, kopyala; sağdaki taşıma klasörlerine ya da Windows Gezgini'ne "
        "sürükle-bırak (taşı / kopyala diye sorar).",
        "Geri al (Ctrl+Z): silme, taşıma, kopyalama, adlandırma, döndürme, klasörlere ayırma. "
        "Silinenler program kapanırken Geri Dönüşüm Kutusu'na gider.",
        "Tarihe göre klasörlere ayırma (yıl / ay / hafta / gün) ve toplu yeniden adlandırma.",
        "Sağa / sola döndürme (kalite, EXIF bilgisi ve tarih korunur).",
        "Panoya kopyalama (dosya olarak ya da resim olarak), dosya yolunu kopyalama.",
    ]),
    ("Görüntüleme", [
        "Tekerlekle yakınlaştırılabilen büyük önizleme, video oynatıcı.",
        "Yan yana karşılaştırma: iki fotoğraf birlikte yakınlaşır.",
        "Tam ekran görüntüleyici; klavyeyle hızlı gezinme ve silme.",
        "Büyütülüp küçültülebilen küçük resimler; tıklayınca önizleme, ○ Seç ile seçim.",
        "Kaldığınız yeri hatırlama: tarama sonuçları ve incelenen gruplar (✔) saklanır.",
    ]),
]

KISAYOLLAR = [
    ("Ok tuşları", "fotoğraflar arasında gezin"),
    ("Delete", "seçilenleri sil"),
    ("Boşluk", "tam ekran aç / kapat"),
    ("Enter", "dosyayı varsayılan programla aç"),
    ("Ctrl+Z", "son işlemi geri al"),
    ("Ctrl+A / Esc", "hepsini seç / seçimi kaldır"),
    ("Ctrl+C", "seçilenleri kopyala (Gezgin'e yapıştırmak için)"),
    ("F2", "yeniden adlandır"),
    ("Ctrl + tekerlek", "küçük resimleri büyüt / küçült"),
    ("Page Up / Page Down", "önceki / sonraki grup"),
]

# (kütüphane, ne için kullanıldı)
TEKNOLOJI = [
    ("Python", "programlama dili"),
    ("PySide6 (Qt 6)", "pencereler, düğmeler, önizleme, video oynatıcı"),
    ("Pillow", "fotoğrafları okuma, döndürme, EXIF (çekim tarihi) bilgisi"),
    ("pillow-heif", "iPhone HEIC fotoğrafları"),
    ("NumPy", "hızlı hesaplama (parmak izi karşılaştırma, netlik ölçümü)"),
    ("OpenCV", "videolardan kare alma ve yüz tanıma"),
    ("YuNet ve SFace modelleri (OpenCV Zoo)", "yüz bulma ve yüz parmak izi"),
    ("Send2Trash", "Geri Dönüşüm Kutusu'na gönderme (yedek yöntem)"),
    ("PyInstaller", "isteğe bağlı tek dosyalık .exe oluşturma"),
]

YONTEM = [
    ("Görsel parmak izi (pHash + dHash)",
     "Her fotoğraf 32×32 piksele küçültülüp 64 bitlik iki 'parmak izi' çıkarılır. Parmak izleri "
     "arasındaki fark (Hamming uzaklığı) küçükse fotoğraflar görsel olarak benzerdir."),
    ("MD5", "Dosyanın içeriğinden hesaplanan imza; birebir aynı dosyaları kesin olarak bulur."),
    ("Netlik ölçümü (Laplace varyansı)",
     "Fotoğraftaki keskin kenarların miktarı ölçülür; bulanık fotoğraflarda bu değer düşüktür."),
    ("Yüz tanıma", "Yüzler bulunur, her yüzden 128 sayılık bir parmak izi çıkarılır; birbirine "
     "benzeyen yüzler aynı kişi olarak gruplanır."),
    ("Kaynak tanıma",
     "Uygulamaların dosya adı kalıplarına (IMG-…-WA0001, Snapchat-…, FB_IMG_…) ve dosyanın içindeki "
     "izlere bakılır; ör. TikTok videolarında TikTok'un bıraktığı bir künye (video kimliği) bulunur. "
     "İzi olmayan dosyalar tahmin edilmez, 'Kaynağı belirsiz' grubunda toplanır."),
    ("Önbellek", "Hesaplanan bilgiler klasörde saklanır; ikinci tarama çok hızlıdır."),
]

# Sürüm geçmişi: en yeni en üstte — (sürüm, tarih, [değişiklikler])
GECMIS = [
    ("2.8", "18.12.2026", [
        "Yeni: 📍 Aynı mekanda çekilenleri grupla. Aynı salon, aynı plaj, aynı otel odası… farklı "
        "günlerde ya da farklı açılardan çekilmiş olsa da aynı grupta toplanır. GPS konumu varsa o da "
        "kullanılır; yoksa görüntüye bakılır (DINOv2 modeli, bilgisayarda çalışır).",
    ]),
    ("2.7", "18.12.2026", [
        "Üstte kırmızı düğme: bekleyen silinen dosya sayısını ve boyutunu (MB) gösterir; "
        "tıklayınca hepsi hemen Geri Dönüşüm Kutusu'na gönderilir.",
        "Program aniden kapanırsa (çökme, elektrik kesintisi) yeniden açınca kalınan yerden devam "
        "edilir: önceki silmeler düğmede bekler ve Ctrl+Z ile geri alınabilir.",
    ]),
    ("2.6", "17.12.2026", [
        "Fotoğrafa tıklamak artık sadece önizler (turuncu çerçeve), seçmez. Seçim kartın sağ "
        "üstündeki ○ Seç düğmesiyle (ya da Ctrl+tık) yapılır; başka fotoğrafa tıklayınca seçimler "
        "kalkmaz.",
    ]),
    ("2.5", "16.12.2026", [
        "Kaynağa göre ayırma: listelemede Grupla → 📲 Kaynağa göre (kamera, TikTok, WhatsApp, "
        "Snapchat, Instagram, Facebook, Telegram, Pinterest, CapCut, ekran görüntüleri…); "
        "kötü fotoğraflarda 'TikTok'tan gelenler' grubu.",
        "Döndürmede bazı telefon JPEG'lerinin (MPO) kalitesinin düşmesi düzeltildi.",
        "Tarama durdurulunca önceki sonuçlar ekranda kalıyor.",
        "Seçim çubuğunda küçük ▾ düğmesi: tümünü seç, seçimi tersine çevir, seçimi kaldır; "
        "büyük gruplarda henüz yüklenmemiş dosyalar da seçilebiliyor.",
    ]),
    ("2.4", "15.12.2026", [
        "Tarihe göre gruplama: gün / hafta / ay / yıl (listeleme ve kişiler modlarında).",
        "Tarihe göre klasörlere ayırmada hafta düzeni.",
        "Hakkında penceresi.",
    ]),
    ("2.3", "15.12.2026", [
        "Seçili dosyalar için Sil (onaylı) / Taşı / Kopyala düğmeleri.",
        "Birden fazla seçili dosyayı birlikte sürükleme düzeltildi.",
    ]),
    ("2.2", "15.12.2026", [
        "Geri al (Ctrl+Z), en net fotoğrafı önerme, yan yana karşılaştırma.",
        "Kötü fotoğrafları bulma ve iki klasörü karşılaştırma modları.",
        "Tarihe göre klasörlere ayırma, toplu yeniden adlandırma, döndürme.",
        "Klavyeyle gezinme, tam ekran görüntüleyici, kaldığınız yeri hatırlama.",
        "Taşıma klasörüne bırakınca 'taşı / kopyala' sorusu.",
    ]),
    ("2.1", "14.12.2026", [
        "Sadeleşen işlem listesi, '✓ Seçildi' etiketi, sağ tık menüsü.",
    ]),
    ("2.0", "13.12.2026", [
        "Kişilere göre gruplama (yüz tanıma).",
    ]),
    ("1.5", "10.12.2026", [
        "Windows uygulaması: kartlar, önizleme, video oynatıcı, sürükle-bırak taşıma.",
        "Seçilebilir eşleştirme ölçütleri, hazır ayarlar, bütün dosyaları listeleme.",
        "Yakınlaştırma, büyütülebilir küçük resimler, uygulama simgesi.",
    ]),
    ("1.0", "10.12.2026", [
        "İlk sürüm: görsel olarak benzer fotoğraf ve videoları bulan program ve tarayıcıda "
        "açılan rapor.",
    ]),
]


def html_program():
    out = [f"<p style='font-size:14px'>{KISA}</p>"]
    for title, items in OZELLIKLER:
        out.append(f"<h3>{title}</h3><ul>")
        out += [f"<li>{x}</li>" for x in items]
        out.append("</ul>")
    out.append("<h3>Klavye kısayolları</h3><table cellspacing='4'>")
    out += [f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in KISAYOLLAR]
    out.append("</table>")
    return "".join(out)


def html_nasil():
    out = ["<h3>Kullanılan teknolojiler</h3><table cellspacing='4'>"]
    out += [f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in TEKNOLOJI]
    out.append("</table><h3>Kullanılan yöntemler</h3>")
    out += [f"<p><b>{k}:</b> {v}</p>" for k, v in YONTEM]
    out.append("<p style='color:#666'>Kullanılan kütüphanelerin her biri açık kaynaklıdır ve kendi "
               "lisansına sahiptir.</p>")
    return "".join(out)


def html_emek():
    return (
        "<h3>Emeği geçenler</h3>"
        f"<p><b>Fikir, istekler, tasarım kararları ve testler:</b><br>{GELISTIREN}</p>"
        f"<p><b>Programlama:</b><br>{KODLAYAN}</p>"
        "<h3>Nasıl geliştirildi?</h3>"
        f"<p>Bu program, {GELISTIREN} ile Claude arasındaki bir sohbette adım adım geliştirildi. "
        f"{GELISTIREN} neye ihtiyacı olduğunu anlattı, programı kendi fotoğraflarıyla denedi, "
        "gördüğü sorunları ve yeni fikirlerini (ekran görüntüleriyle birlikte) paylaştı. Claude bu "
        "isteklere göre kodu yazdı, düzeltti ve her yeni sürümü paketledi.</p>"
        "<p>Ortaya çıkan program; kopyaları bulmaktan yüz tanımaya, geri almadan tarihe göre "
        "düzenlemeye kadar pek çok özelliği olan, tamamen kişisel ihtiyaçlara göre şekillenmiş bir "
        "araç oldu.</p>"
    )


def html_gecmis():
    out = []
    for v, d, items in GECMIS:
        out.append(f"<h3>Sürüm {v} <span style='color:#888;font-weight:400'>— {d}</span></h3><ul>")
        out += [f"<li>{x}</li>" for x in items]
        out.append("</ul>")
    return "".join(out)
