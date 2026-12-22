"""
Static lists used by generate_seed.py: names, places, sports, and the
text templates for titles, bios and messages.

Everything here is invented sample content. Names are common Turkish first
and last names combined at random; they do not describe real people.
District centre coordinates are approximate and are used only to place
fallback venues and to assign OpenStreetMap points to a district.
"""

FIRST_NAMES_MALE = [
    "Ahmet", "Mehmet", "Mustafa", "Ali", "Hüseyin", "Hasan", "İbrahim", "Murat", "Emre", "Burak",
    "Can", "Cem", "Deniz", "Efe", "Emir", "Eren", "Furkan", "Gökhan", "Hakan", "Kaan",
    "Kerem", "Koray", "Mert", "Onur", "Oğuz", "Ozan", "Selim", "Serkan", "Sinan", "Tolga",
    "Umut", "Volkan", "Yusuf", "Yiğit", "Barış", "Batuhan", "Berk", "Bora", "Caner", "Doğan",
    "Engin", "Ege", "Erkan", "Fatih", "Ferhat", "Halil", "İlker", "Kemal", "Levent", "Metin",
    "Ömer", "Orhan", "Ramazan", "Recep", "Salih", "Tuna", "Uğur", "Yasin", "Zafer", "Arda",
    "Alp", "Anıl", "Baran", "Çağan", "Dorukhan", "Enes", "Eymen", "Göktuğ", "Harun", "Taha",
]

FIRST_NAMES_FEMALE = [
    "Ayşe", "Fatma", "Zeynep", "Elif", "Merve", "Esra", "Büşra", "Selin", "Ece", "Defne",
    "Derya", "Ebru", "Gizem", "İrem", "Melis", "Nazlı", "Pınar", "Seda", "Sena", "Tuğba",
    "Yasemin", "Zehra", "Aslı", "Başak", "Beren", "Ceren", "Damla", "Dilara", "Ezgi", "Gamze",
    "Hande", "Ilgın", "Kübra", "Lale", "Nehir", "Nisan", "Öykü", "Rabia", "Simge", "Su",
    "Şule", "Tuana", "Yağmur", "Zeren", "Buse", "Cansu", "Duygu", "Eda", "Hilal", "Meltem",
]

LAST_NAMES = [
    "Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Yıldız", "Yıldırım", "Öztürk", "Aydın", "Özdemir",
    "Arslan", "Doğan", "Kılıç", "Aslan", "Çetin", "Kara", "Koç", "Kurt", "Özkan", "Şimşek",
    "Polat", "Özcan", "Korkmaz", "Çakır", "Erdoğan", "Yavuz", "Can", "Acar", "Şen", "Aktaş",
    "Güler", "Yalçın", "Güneş", "Bozkurt", "Bulut", "Keskin", "Ünal", "Turan", "Gül", "Özer",
    "Işık", "Kaplan", "Avcı", "Sarı", "Tekin", "Taş", "Köse", "Yüksel", "Ateş", "Aksoy",
    "Karaca", "Tunç", "Güven", "Erdem", "Altun", "Coşkun", "Akın", "Uçar", "Kalkan", "Sevim",
    "Duman", "Uysal", "Toprak", "Kocabaş", "Ekinci", "Bilgin", "Durmaz", "Karakaya", "Çiftçi", "Önal",
    "Başaran", "Aydemir", "Oral", "Tuncer", "Sönmez", "Akbulut", "Kahraman", "Yücel", "Demirci", "Ergin",
    "Altıntaş", "Öner", "Gündoğdu", "Savaş", "Eren", "Uzun", "Akgün", "Karakuş", "Bayram", "Esen",
]

# district -> (lat, lon, relative population weight, side)
# side: "E" = European side, "A" = Anatolian side, "I" = islands
_NAME_KEY = str.maketrans({"İ": "i", "I": "i", "ı": "i"})


def name_key(s):
    """Python twin of the SQL function name_key(): İ, I and ı count as i,
    then lowercase. Venue and court names that get the same key would be
    rejected by venues_name_uq / courts_name_uq, so the seed and the OSM
    cleaning compare names with it."""
    return s.translate(_NAME_KEY).lower()


ISTANBUL_DISTRICTS = {
    "Adalar":        (40.876, 29.091, 0.2, "I"),
    "Arnavutköy":    (41.185, 28.740, 2.0, "E"),
    "Ataşehir":      (40.984, 29.107, 2.6, "A"),
    "Avcılar":       (40.979, 28.722, 2.7, "E"),
    "Bağcılar":      (41.039, 28.857, 4.5, "E"),
    "Bahçelievler":  (41.000, 28.862, 3.5, "E"),
    "Bakırköy":      (40.980, 28.872, 1.4, "E"),
    "Başakşehir":    (41.093, 28.802, 3.0, "E"),
    "Bayrampaşa":    (41.046, 28.912, 1.8, "E"),
    "Beşiktaş":      (41.043, 29.007, 1.1, "E"),
    "Beykoz":        (41.134, 29.093, 1.5, "A"),
    "Beylikdüzü":    (40.982, 28.640, 2.2, "E"),
    "Beyoğlu":       (41.037, 28.977, 1.5, "E"),
    "Büyükçekmece":  (41.021, 28.585, 1.6, "E"),
    "Çatalca":       (41.143, 28.461, 0.5, "E"),
    "Çekmeköy":      (41.035, 29.177, 1.9, "A"),
    "Esenler":       (41.043, 28.876, 2.6, "E"),
    "Esenyurt":      (41.034, 28.680, 5.0, "E"),
    "Eyüpsultan":    (41.070, 28.930, 2.6, "E"),
    "Fatih":         (41.019, 28.949, 2.4, "E"),
    "Gaziosmanpaşa": (41.063, 28.912, 3.0, "E"),
    "Güngören":      (41.022, 28.874, 1.8, "E"),
    "Kadıköy":       (40.990, 29.030, 3.0, "A"),
    "Kağıthane":     (41.081, 28.973, 2.6, "E"),
    "Kartal":        (40.889, 29.188, 3.0, "A"),
    "Küçükçekmece":  (41.000, 28.780, 4.6, "E"),
    "Maltepe":       (40.935, 29.155, 3.3, "A"),
    "Pendik":        (40.877, 29.258, 4.1, "A"),
    "Sancaktepe":    (41.003, 29.231, 2.8, "A"),
    "Sarıyer":       (41.167, 29.050, 2.0, "E"),
    "Silivri":       (41.074, 28.247, 1.3, "E"),
    "Sultanbeyli":   (40.968, 29.262, 2.0, "A"),
    "Sultangazi":    (41.107, 28.868, 3.4, "E"),
    "Şile":          (41.176, 29.613, 0.3, "A"),
    "Şişli":         (41.060, 28.987, 1.8, "E"),
    "Tuzla":         (40.816, 29.300, 1.7, "A"),
    "Ümraniye":      (41.016, 29.124, 4.4, "A"),
    "Üsküdar":       (41.023, 29.015, 3.4, "A"),
    "Zeytinburnu":   (40.994, 28.904, 1.9, "E"),
}

# districts where courts are more expensive / cheaper than average
PREMIUM_DISTRICTS = {"Beşiktaş", "Sarıyer", "Kadıköy", "Şişli", "Bakırköy", "Ataşehir", "Üsküdar", "Beyoğlu"}
OUTER_DISTRICTS = {"Arnavutköy", "Çatalca", "Silivri", "Şile", "Sultanbeyli", "Esenyurt", "Sultangazi", "Büyükçekmece"}

# A small share of players lives outside İstanbul; their venues are added by
# players (FR-31), since the imported venue data covers İstanbul only.
OTHER_CITIES = {
    "Ankara":  {"Çankaya": (39.900, 32.860), "Keçiören": (39.980, 32.860), "Yenimahalle": (39.960, 32.800)},
    "İzmir":   {"Bornova": (38.460, 27.220), "Karşıyaka": (38.460, 27.110), "Konak": (38.420, 27.130)},
    "Bursa":   {"Nilüfer": (40.210, 28.980), "Osmangazi": (40.190, 29.060)},
    "Kocaeli": {"İzmit": (40.770, 29.920), "Gebze": (40.800, 29.430)},
}

# name, default team size (players per side), positions, popularity,
# capacity options (value, weight), durations in minutes (value, weight),
# hourly price range in TL at today's prices (outdoor, indoor)
SPORTS = [
    {
        "name": "Football", "team_size": 7, "popularity": 1.0,
        "positions": [("GK", "Goalkeeper", 0.12), ("DEF", "Defender", 0.30),
                      ("MID", "Midfielder", 0.33), ("FWD", "Forward", 0.25)],
        "capacity": [(14, 50), (12, 25), (16, 15), (10, 10)],
        "duration": [(60, 55), (90, 35), (120, 10)],
        "price": {False: (2600, 4200), True: (3000, 4800)},
        "court_word": "Saha",
    },
    {
        "name": "Futsal", "team_size": 5, "popularity": 0.45,
        "positions": [("GK", "Goalkeeper", 0.18), ("FIXO", "Fixo", 0.27),
                      ("ALA", "Ala", 0.33), ("PIV", "Pivot", 0.22)],
        "capacity": [(10, 80), (12, 20)],
        "duration": [(60, 60), (90, 40)],
        "price": {False: (1800, 3000), True: (2000, 3500)},
        "court_word": "Futsal Sahası",
    },
    {
        "name": "Basketball", "team_size": 5, "popularity": 0.6,
        "positions": [("PG", "Point Guard", 0.22), ("SG", "Shooting Guard", 0.20),
                      ("SF", "Small Forward", 0.20), ("PF", "Power Forward", 0.18),
                      ("C", "Center", 0.20)],
        "capacity": [(10, 70), (6, 20), (8, 10)],
        "duration": [(60, 35), (90, 45), (120, 20)],
        "price": {False: (800, 1600), True: (1800, 3200)},
        "court_word": "Basketbol Sahası",
    },
    {
        "name": "Volleyball", "team_size": 6, "popularity": 0.4,
        "positions": [("S", "Setter", 0.18), ("OH", "Outside Hitter", 0.30),
                      ("OPP", "Opposite", 0.15), ("MB", "Middle Blocker", 0.22),
                      ("L", "Libero", 0.15)],
        "capacity": [(12, 80), (8, 10), (10, 10)],
        "duration": [(90, 55), (120, 45)],
        "price": {False: (700, 1400), True: (1800, 3000)},
        "court_word": "Voleybol Sahası",
    },
    {
        "name": "Tennis", "team_size": 1, "popularity": 0.45,
        "positions": [],
        "capacity": [(2, 80), (4, 20)],
        "duration": [(60, 45), (90, 35), (120, 20)],
        "price": {False: (600, 1200), True: (1000, 1800)},
        "court_word": "Kort",
    },
]

# share of players who list each sport (a player may list several)
SPORT_PLAYER_SHARE = {"Football": 0.62, "Futsal": 0.18, "Basketball": 0.32, "Volleyball": 0.20, "Tennis": 0.20}

# Fallback venue names when no OpenStreetMap file is available
VENUE_WORDS = [
    "Yıldız", "Arena", "Gol", "Kartal", "Marmara", "Boğaziçi", "Sahil", "Vadi", "Çınar", "Lale",
    "Anadolu", "Yeşil", "Mavi", "Park", "Atlas", "Zirve", "Olimpik", "Şampiyon", "Galata", "Kule",
    "Koru", "Liman", "Meydan", "Bahar", "Doruk", "Pınar", "Rüzgar", "Gökkuşağı", "Kıyı", "Orman",
]
VENUE_KINDS = {
    "Football":   ["Halı Saha", "Halı Saha Tesisleri", "Futbol Sahası"],
    "Futsal":     ["Futsal Salonu", "Kapalı Spor Salonu"],
    "Basketball": ["Basketbol Sahası", "Spor Salonu"],
    "Volleyball": ["Spor Salonu", "Voleybol Salonu"],
    "Tennis":     ["Tenis Kulübü", "Tenis Kortları"],
    "Mixed":      ["Spor Kompleksi", "Spor Tesisi", "Spor Merkezi", "Gençlik Merkezi"],
}
STREET_WORDS = ["Atatürk", "Cumhuriyet", "İstiklal", "Bağdat", "Fevzi Çakmak", "Gazi", "Okul", "Spor", "Park", "Barış",
                "Lale", "Gül", "Menekşe", "Çamlık", "Pınar", "Fatih", "Mimar Sinan", "Yunus Emre", "Kazım Karabekir", "İnönü"]
STREET_KINDS = ["Caddesi", "Sokak", "Bulvarı"]

TEAM_WORDS_1 = [
    "Kartallar", "Aslanlar", "Kurtlar", "Şimşekler", "Yıldızlar", "Fırtına", "Kasırga", "Panterler", "Boğalar", "Atmacalar",
    "Yunuslar", "Kaplanlar", "Gençler", "Veteranlar", "Dostlar", "Komşular", "Efsaneler", "Akıncılar", "Delfinler", "Şahinler",
    "United", "Spor", "Gücü", "FC", "Club", "Kardeşler", "Ekip", "Tayfa", "Avcılar", "Martılar",
]
TEAM_PREFIXES = [
    "Sahil", "Moda", "Bostancı", "Kozyatağı", "Acıbadem", "Levent", "Etiler", "Ortaköy", "Bebek", "Cihangir",
    "Göztepe", "Erenköy", "Suadiye", "Fenerbahçe Parkı", "Kalamış", "Yeldeğirmeni", "Feneryolu", "Caddebostan", "Florya", "Yeşilköy",
    "Ataköy", "Şirinevler", "Mecidiyeköy", "Nişantaşı", "Bahçeşehir", "Halkalı", "Kurtköy", "Kavacık", "Çengelköy", "Kuzguncuk",
    "Gece", "Pazar", "Cumartesi", "Ofis", "Mahalle", "Kampüs", "Lise", "Eski Dostlar", "Hafta Sonu", "Sabahçı",
]
TEAM_DESCRIPTIONS = [
    "Haftada bir düzenli oynayan, keyif odaklı bir ekibiz.",
    "Hafta içi akşamları oynuyoruz, düzenli gelebilecek arkadaşlar arıyoruz.",
    "Rekabetçi ama centilmen bir takım. Turnuvalara da katılıyoruz.",
    "İş çıkışı stres atmak için toplanıyoruz, seviye önemli değil.",
    "Üniversiteden arkadaşlarla kurduğumuz takım; yeni oyunculara açığız.",
    "Pazar sabahları oynuyoruz, sonrasında kahvaltı klasiğimiz.",
    "Orta seviye oyuncular için. Düzenli katılım bekliyoruz.",
    "Mahallenin takımı. Gelen herkes ağırlanır.",
    "Ayda iki kez maç yapıyoruz, eksik mevki olursa ilan veriyoruz.",
    "Yeni kurulduk, kadromuzu tamamlamaya çalışıyoruz.",
]

BIOS = [
    "Hafta sonları mutlaka bir maç yapmaya çalışırım.",
    "İş çıkışı spor yapmayı seven biriyim.",
    "Uzun süre ara verdim, yeniden başlıyorum.",
    "Lisede okul takımındaydım, hâlâ formdayım sayılır.",
    "Seviye fark etmez, keyifli oyun yeter.",
    "Kaleci eksikse bana yazın.",
    "Akşam 19:00 sonrası müsaitim.",
    "Takım arıyorum, düzenli gelebilirim.",
    "Yeni insanlarla tanışmak için oynuyorum.",
    "Sabah maçlarını severim.",
    "Hem futbol hem basketbol oynarım.",
    "Rekabeti severim ama centilmenlik önce gelir.",
    "Dizimden sakatlık geçirdim, şimdilik tempolu oynamıyorum.",
    "Anadolu yakasındaki maçlara katılabilirim.",
    "Avrupa yakasında yaşıyorum, yakın sahaları tercih ederim.",
]

MATCH_TITLES = {
    "Football": [
        "{day} akşamı halı saha", "{district} {cap_half}v{cap_half}", "Halı saha maçı - {venue}",
        "{day} {hour} maçı", "Dostluk maçı", "Kaleci aranıyor - {day} maçı", "{district} haftalık maç",
        "İş çıkışı halı saha", "Hafta sonu futbol", "Orta seviye maç", "Eksik var, gel!",
    ],
    "Futsal": [
        "{day} futsal", "Futsal {cap_half}v{cap_half}", "{district} futsal maçı", "Kapalı salonda futsal",
        "Akşam futsalı", "Futsal - {venue}",
    ],
    "Basketball": [
        "{day} basket", "{cap_half}v{cap_half} basketbol", "{district} pickup basket", "Akşam basketbolu",
        "Basket maçı - {venue}", "Hafta sonu basket", "Tam saha 5v5",
    ],
    "Volleyball": [
        "{day} voleybol", "Karma voleybol", "{district} voleybol maçı", "Voleybol - {venue}",
        "Akşam voleybolu", "Hafta sonu voleybol",
    ],
    "Tennis": [
        "{day} tenis", "Tenis maçı - {venue}", "Tekler maçı", "Çiftler maçı", "Sabah tenisi",
        "Akşam tenisi", "Tenis partneri aranıyor",
    ],
}
MATCH_DESCRIPTIONS = [
    "Lütfen 10 dakika önce sahada olun.",
    "Ücret sahada nakit ödenecek.",
    "Krampon değil, halı saha ayakkabısı getirin.",
    "İki renk forma getirirseniz takımları kolay ayırırız.",
    "Seviye ortalama, keyif için oynuyoruz.",
    "Gelemeyecekler lütfen önceden çıksın ki başkası katılabilsin.",
    "Maçtan sonra çay içiyoruz, isteyen kalsın.",
    "Otopark var, toplu taşımaya da yakın.",
    "Top bizden, sadece kendinizi getirin.",
    "Duş ve soyunma odası mevcut.",
]

GUEST_NOTES = [
    "Kardeşim, 16 yaşında. Sorumluluğu bende.",
    "Oğlum, 15 yaşında. Sorumluluğu bende.",
    "İş arkadaşım, hesabı yok.",
    "Üniversiteden arkadaşım.",
    "Kuzenim, iyi oynar.",
    "Komşum, ilk kez geliyor.",
    None, None,
]

MATCH_ROOM_MESSAGES = [
    "Selam, ben de geliyorum.",
    "Kaçta sahada oluyoruz?",
    "10 dakika erken gelirsek ısınırız.",
    "Forma rengi ne olsun?",
    "Ben biraz gecikebilirim, başlayın.",
    "Top getiren var mı?",
    "Otopark var mı orada?",
    "Kaleci eksik mi hâlâ?",
    "Ücreti sahada mı ödüyoruz?",
    "Herkes kesin geliyor mu?",
    "Ben beyaz forma getiriyorum.",
    "Ben koyu renk getiririm.",
    "Yağmur yağarsa maç iptal mi?",
    "Kapalı saha, yağmur sorun değil.",
    "Bir kişi daha lazım, çevrenizde olan var mı?",
    "Metrodan çıkınca 5 dakika yürüme.",
    "Geçen haftaki maç çok iyiydi, tekrar yapalım.",
    "Takımları sahada ayıralım.",
    "Ben bu sefer kalede durabilirim.",
    "Tamam, görüşürüz.",
    "Yoldayım.",
    "Geldim, girişteyim.",
    "Ayakkabı unutmayın, halı saha.",
    "Duş var mı orada?",
    "Bir arkadaşımı +1 olarak ekledim.",
    "Ben 5 dakika gecikeceğim, kusura bakmayın.",
    "Su getiren olursa iyi olur.",
    "Isınma için erken gelenler olacak mı?",
    "Kim hangi mevkide oynuyor?",
    "Ben her yerde oynayabilirim.",
    "Tamamdır, listede adım var.",
]
# posted after the match has ended
MATCH_ROOM_AFTER = [
    "Teşekkürler, maç çok keyifliydi.",
    "İyi maçtı, eline sağlık organizatör.",
    "Bir dahakine rövanş!",
    "Skor doğru girildi mi?",
    "Haftaya aynı saatte yapalım mı?",
    "Herkese teşekkürler, iyi oyundu.",
    "Su şişemi sahada unutmuşum, alan oldu mu?",
    "Sonraki maçı ben açarım, buradan haber veririm.",
]
TEAM_ROOM_MESSAGES = [
    "Bu hafta maç var mı?",
    "Perşembe akşamı için saha ayarlayalım mı?",
    "Ben bu hafta yokum, şehir dışındayım.",
    "Yeni forma siparişi verelim mi?",
    "Hoş geldin, aramıza katıldığın için teşekkürler!",
    "Turnuva kaydı açılmış, katılalım mı?",
    "Antrenman saatini 20:00'ye çekebilir miyiz?",
    "Kadro eksik, bir kişi daha lazım.",
    "Dünkü maç için herkese teşekkürler.",
    "Sahayı ben ayarladım, maç sayfasından katılın.",
    "Bir sonraki maçı Anadolu yakasında yapalım.",
    "Pazar sabahı uygun olan var mı?",
    "Kaleci arayışımız devam ediyor.",
    "Takım fotoğrafı çekelim bu sefer.",
    "Herkes ayda en az iki maça gelmeye çalışsın.",
    "Geçen maçta çok iyiydik, devam!",
    "Rakip takımla rövanş ayarladım.",
    "Bu ay saha ücretleri artmış, bilginiz olsun.",
    "Yeni üye başvurularına baktım, onayladım.",
    "Ben de varım.",
    "Benim için uygun.",
    "Saat kaçta?",
]
INQUIRY_MESSAGES = [
    "Merhaba, maçta yer var mı hâlâ?",
    "Kaleci arıyor musunuz?",
    "Merhaba, seviye aralığı biraz geniş olabilir mi?",
    "Bir arkadaşımla gelebilir miyiz?",
    "Maç kesin oynanacak mı?",
    "Merhaba, ücret kişi başı ne kadar oluyor?",
    "Takıma katılmak istiyorum, haftada bir gelebilirim.",
    "Hangi mevkilerde eksiğiniz var?",
    "Antrenmanlar hangi günler oluyor?",
    "Merhaba, başvurumu görebildiniz mi?",
    "Kadın oyuncu kabul ediyor musunuz?",
    "Merhaba, ilk kez katılacağım; tempo nasıl?",
]
REPLY_MESSAGES = [
    "Merhaba, evet yer var, katılabilirsin.",
    "Maalesef doldu, bir dahaki maça bekleriz.",
    "Evet, kaleci arıyoruz, katılırsan çok iyi olur.",
    "Seviye aralığını genişlettim, katılabilirsin.",
    "Tabii, +1 olarak ekleyebilirsin.",
    "Evet, maç kesin oynanacak.",
    "Kişi başı ücret maç sayfasında yazıyor.",
    "Başvurunu gördüm, onayladım.",
    "Şu an kadromuz dolu, yer açılınca haber veririm.",
    "Hafta içi akşamları oynuyoruz, beklerim.",
    "Herkese açığız, bekleriz!",
]
SYSTEM_MATCH_CANCELLED = "Bu maç organizatör tarafından iptal edildi."
SYSTEM_ORGANIZER_CHANGED = "Organizatörlük {name} adlı oyuncuya devredildi."
SYSTEM_CAPTAIN_CHANGED = "Takım kaptanlığı {name} adlı oyuncuya devredildi."

DAY_NAMES_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
