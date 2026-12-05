import os
import re
import html
import json
import datetime
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "mali-bulten-cbeaj6fypm")
APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

RSS_SOURCES = [
    ("MuhasebeTR", "https://www.muhasebetr.com/rss/", 6),
    ("MuhasebeNews", "https://www.muhasebenews.com/feed/", 6),
    ("VergiNet", "https://www.verginet.net/rss.aspx", 5),
]

MONTHLY_CALENDAR = {
    10: ("e-Defter Berat (Gelir V.)", "Gelir vergisi mükellefleri için e-Defter berat yüklemelerinde son gün."),
    14: ("e-Defter Berat (Kurumlar)", "Kurumlar vergisi ve diğer mükellefler için e-Defter berat yüklemelerinde son gün."),
    17: ("Geçici Vergi Beyanı", "Geçici vergi beyannamesinin verilmesi ve ödemesi için son gün."),
    25: ("KDV-2 Beyannamesi", "Sorumlu sıfatıyla KDV-2 beyannamesi verilmesi ve ödemesi için son gün."),
    26: ("MUHSGK, KDV-1, Damga V.", "Muhtasar ve Prim Hizmet Beyannamesi, KDV-1 ve Damga Vergisi beyan/ödeme son günü."),
    28: ("MUHSGK & KDV-1 (Uzatma)", "Hafta sonu kayması nedeniyle MUHSGK, KDV-1 ve Damga Vergisi son günü."),
    31: ("SGK Prim & Defter Tasdiki", "4/a SGK prim ödemeleri ve dönem sonu yasal defter tasdikleri için son gün."),
}

TOPIC_META = {
    "vergi": ("Vergi", "t-vergi"),
    "sgk": ("SGK & İş", "t-sgk"),
    "beyan": ("Beyan / e-Belge", "t-beyan"),
    "sirkuler": ("Sirküler / Tebliğ", "t-sirkuler"),
    "kanun": ("Kanun / Karar", "t-kanun"),
    "muhasebe": ("Muhasebe / Denetim", "t-muhasebe"),
    "sosyal": ("Sosyal Medya", "t-sosyal"),
}

SEVERITY_ORDER = {"kritik": 0, "onemli": 1, "bilgi": 2}
SEVERITY_META = {
    "kritik": ("🔴 Kritik", "sev-kritik"),
    "onemli": ("🟠 Önemli", "sev-onemli"),
    "bilgi": ("🔵 Bilgi", "sev-bilgi"),
}


def fetch(url, timeout=12):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        for enc in ("utf-8", "windows-1254", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="ignore")


def fetch_tcmb_rates():
    """TCMB today.xml üzerinden günlük USD ve EUR kurlarını çeker."""
    rates = {"date": "", "USD": {"buy": "-", "sell": "-", "eff": "-"}, "EUR": {"buy": "-", "sell": "-", "eff": "-"}}
    try:
        xml_bytes = urllib.request.urlopen(
            urllib.request.Request("https://www.tcmb.gov.tr/kurlar/today.xml", headers=HEADERS), timeout=10
        ).read()
        root = ET.fromstring(xml_bytes)
        rates["date"] = root.attrib.get("Tarih", "")
        for c in root.findall("Currency"):
            code = c.attrib.get("Kod")
            if code in ("USD", "EUR"):
                rates[code] = {
                    "buy": c.findtext("ForexBuying") or "-",
                    "sell": c.findtext("ForexSelling") or "-",
                    "eff": c.findtext("BanknoteSelling") or "-",
                }
    except Exception as e:
        print(f"[TCMB Hata]: {e}")
    return rates


def clean_text(raw):
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", txt).strip()


def norm_key(title):
    t = re.sub(r"[^a-zçğıöşü0-9\s]", "", title.lower())
    return set(w for w in t.split() if len(w) > 2)


def is_duplicate(title, existing_keys):
    words = norm_key(title)
    if not words:
        return True
    for k in existing_keys:
        overlap = len(words & k) / max(1, min(len(words), len(k)))
        if overlap >= 0.65:
            return True
    existing_keys.append(words)
    return False


def trim_to_sentences(text, max_chars=290, max_sentences=3):
    text = clean_text(text)
    if not text:
        return ""
    sents = re.split(r"(?<=[.!?])\s+", text)
    picked, total = [], 0
    for s in sents:
        s = s.strip()
        if len(s) < 25:
            continue
        if picked and total + len(s) > max_chars:
            break
        picked.append(s)
        total += len(s) + 1
        if len(picked) >= max_sentences:
            break
    if not picked:
        cut = text[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:- ")
        return cut + "."
    res = " ".join(picked).rstrip(" ")
    if res[-1] not in ".!?":
        res += "."
    return res


def classify_topic(title, summary, default_key="vergi"):
    low = f"{title} {summary}".lower()
    if any(k in low for k in ("tebliğ", "sirküler", "özelge", "genelge")):
        return "sirkuler"
    if any(k in low for k in ("kanun", "cumhurbaşkanı kararı", "resmî gazete", "resmi gazete", "yönetmelik", "danıştay", "anayasa")):
        return "kanun"
    if any(k in low for k in ("e-defter", "berat", "e-fatura", "e-arşiv", "e-irsaliye", "beyanname", "muhsgk", "ba-bs")):
        return "beyan"
    if any(k in low for k in ("sgk", "prim", "işveren", "asgari ücret", "bordro", "kıdem", "ihbar", "emekli", "iş kanunu", "teşvik")):
        return "sgk"
    if any(k in low for k in ("enflasyon", "amortisman", "mizan", "bilanço", "tfrs", "bobi", "kgk", "türmob", "denetim", "ttk", "muhasebe")):
        return "muhasebe"
    if any(k in low for k in ("kdv", "vergi", "stopaj", "tevkifat", "tecil", "gelir vergisi", "kurumlar", "ötv", "damga", "harç", "gib")):
        return "vergi"
    return default_key


def detect_severity(title, summary, topic_key):
    low = f"{title} {summary}".lower()
    if topic_key in ("kanun", "sirkuler") or any(k in low for k in (
        "son gün", "uzatıldı", "yürürlüğe", "resmî gazete", "resmi gazete", "tebliğ",
        "ceza", "oranı değişti", "yeni had", "zorunlu", "tecil", "yapılandırma"
    )):
        return "kritik"
    if topic_key in ("beyan", "vergi", "sgk") or any(k in low for k in (
        "beyanname", "berat", "muhsgk", "kdv", "prim", "asgari", "iade", "tevkifat", "enflasyon"
    )):
        return "onemli"
    return "bilgi"


def detect_segments(title, summary):
    low = f"{title} {summary}".lower()
    segs = []
    if any(k in low for k in ("kurumlar", "şirket", "a.ş", "ltd", "sermaye", "bilanço", "ttk", "kar dağıtım")):
        segs.append("Ltd / A.Ş.")
    if any(k in low for k in ("gelir vergisi", "şahıs", "işletme defteri", "serbest meslek", "basit usul", "kira")):
        segs.append("Şahıs / GMSİ")
    if any(k in low for k in ("sgk", "prim", "işveren", "bordro", "işçi", "kıdem", "asgari ücret", "muhsgk", "teşvik")):
        segs.append("İşveren")
    if any(k in low for k in ("e-defter", "berat", "e-fatura", "e-arşiv", "e-irsaliye", "utts")):
        segs.append("e-Belge / e-Defter")
    if any(k in low for k in ("ihracat", "gümrük", "kdv iade", "döviz", "kur farkı")):
        segs.append("İhracatçı")
    if not segs:
        segs.append("Tüm Mükellefler")
    return segs[:3]


def extract_article_summary(url, title, fallback_desc=""):
    img_url, raw_excerpt = "", ""
    try:
        page = fetch(url, timeout=10)
        m_img = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page, re.I)
        if m_img:
            img_url = m_img.group(1).strip()

        body = re.sub(r"<(script|style|nav|header|footer|aside)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
        paras = re.findall(r"<p[^>]*>(.*?)</p>", body, flags=re.S | re.I)
        title_words = norm_key(title)
        picked = []
        for p in paras:
            txt = clean_text(p)
            if len(txt) < 60:
                continue
            if any(skip in txt.lower() for skip in ("çerez", "cookie", "abone ol", "tüm hakları", "paylaş", "yorum yap", "giriş yap", "devamını oku")):
                continue
            pw = norm_key(txt)
            if title_words and (len(title_words & pw) / max(1, len(title_words)) > 0.80) and len(txt) < len(title) + 30:
                continue
            picked.append(txt)
            if sum(len(x) for x in picked) >= 550 or len(picked) >= 4:
                break
        if picked:
            raw_excerpt = " ".join(picked)
            return trim_to_sentences(raw_excerpt, max_chars=290, max_sentences=3), img_url, raw_excerpt[:700]
    except Exception:
        pass

    desc = clean_text(fallback_desc)
    if desc and len(desc) >= 50 and desc.lower() != title.lower():
        return trim_to_sentences(desc, max_chars=270, max_sentences=2), img_url, desc[:600]
    return "", img_url, ""


def build_expert_impact(title, summary, topic_key):
    full = f"{title} {summary}"
    low = full.lower()

    dates = re.findall(r"\b\d{1,2}[\./]\d{1,2}[\./]\d{2,4}\b|\b\d{1,2}\s+(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)(?:\s+\d{4})?\b", full, re.I)
    rates = re.findall(r"%\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*%", full)
    amounts = re.findall(r"\d+(?:[.,]\d+)?\s*(?:milyon|milyar|bin)?\s*TL\b", full, re.I)
    laws = re.findall(r"\b\d{4}\s+sayılı\s+Kanun\b|\bVUK\b|\bKDVK\b|\bGVK\b|\bKVK\b|\bTTK\b|\bSGK\b", full, re.I)

    meta = []
    if dates:
        meta.append(f"Süre/Tarih: {dates[0]}")
    if rates:
        meta.append(f"Oran: {rates[0]}")
    if amounts:
        meta.append(f"Had/Tutar: {amounts[0]}")
    if laws:
        meta.append(f"Dayanak: {laws[0]}")

    if any(k in low for k in ("tecil", "taksit", "6183", "yapılandırma")):
        note = "6183 s. AATUHK m.48 kapsamında vadesi geçmiş amme borcu bulunan mükelleflerin likidite rasyoları ve teminat muafiyet sınırları incelenerek Dijital Vergi Dairesi üzerinden tecil müracaatı planlanmalıdır."
    elif any(k in low for k in ("e-defter", "berat", "e-fatura", "e-arşiv", "e-irsaliye")):
        note = "VUK Genel Tebliğleri uyarınca e-Belge düzenleme ve berat yükleme yükümlülüğü bulunan mükelleflerde özel entegratör kontrolleri ile yasal süre uyumu teyit edilmelidir."
    elif any(k in low for k in ("kdv", "tevkifat", "iade", "istisna")):
        note = "3065 s. KDVK ve KDV Genel Uygulama Tebliği çerçevesinde tevkifat kodları, indirim/iade listeleri ve beyanname eklerinin güncel esaslara göre kontrolü yapılmalıdır."
    elif any(k in low for k in ("enflasyon", "düzeltme", "değerleme", "amortisman", "bilanço", "mizan")):
        note = "VUK Mük. m.298 ve değerleme hükümleri uyarınca parasal olmayan kıymet düzeltmeleri ile dönem sonu mizan/amortisman kayıtları gözden geçirilmelidir."
    elif any(k in low for k in ("sgk", "prim", "teşvik", "bordro", "asgari", "muhsgk", "kıdem", "işveren")):
        note = "5510 s. Kanun ve 4857 s. İş Kanunu hükümleri doğrultusunda bordro parametreleri, teşvik tanımlamaları ve MUHSGK sigortalı bildirimleri tahakkuk öncesi doğrulanmalıdır."
    elif any(k in low for k in ("ceza", "usulsüzlük", "inceleme", "izaha davet", "tarhiyat")):
        note = "VUK m.353/370 kapsamında özel usulsüzlük ve izaha davet risklerine karşı belge düzeni ile kayıt nizamı denetlenerek mükelleflere yazılı uyarı geçilmelidir."
    elif any(k in low for k in ("kurumlar", "gelir vergisi", "stopaj", "beyanname", "geçici vergi")):
        note = "GVK/KVK hükümleri çerçevesinde kanunen kabul edilmeyen giderler (KKEG), istisnalar ve stopaj kesintileri beyanname onayı öncesinde teyit edilmelidir."
    else:
        note = "Düzenlemenin yürürlük tarihi ve kapsadığı mükellef portföyü değerlendirilerek büro içi uygulama ve denetim kontrol listesine işlenmelidir."

    return f"[{' | '.join(meta[:2])}] {note}" if meta else note


def enrich_with_free_llm(cards):
    """Ücretsiz GitHub Models (GITHUB_TOKEN) veya Groq (GROQ_API_KEY) ile özet, resmi mevzuat etkisi, önem ve segment zenginleştirmesi yapar."""
    endpoint, token, model_name = "", "", ""
    if GROQ_API_KEY:
        endpoint = "https://api.groq.com/openai/v1/chat/completions"
        token = GROQ_API_KEY
        model_name = "llama-3.1-8b-instant"
        try:
            m_req = urllib.request.Request(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {token}", "User-Agent": "MaliGundemBot/1.0"}
            )
            m_data = json.loads(urllib.request.urlopen(m_req, timeout=10).read().decode("utf-8"))
            avail = [m["id"] for m in m_data.get("data", []) if not any(x in m["id"].lower() for x in ("whisper", "guard", "tts", "embed"))]
            if avail:
                model_name = avail[0]
        except Exception:
            pass
    elif GITHUB_TOKEN:
        endpoint = "https://models.github.ai/inference/chat/completions"
        token = GITHUB_TOKEN
        model_name = "openai/gpt-4o-mini"
    else:
        return

    batch = [
        {"idx": i, "title": c["title"], "text": c.get("raw_text") or c["summary"]}
        for i, c in enumerate(cards[:16])
    ]
    sys_prompt = (
        "Sen Türkiye'de kıdemli bir YMM ve SMMM mevzuat danışmanısın. Verilen haber listesi için JSON dizisi döndür. "
        "Her öğede şu alanlar olsun: "
        "idx (int), "
        "summary (haberin özünü anlatan, '...' ile kesilmeyen, tam biten 2 cümlelik net Türkçe özet), "
        "impact (resmi ve teknik dille ilgili kanun/tebliğ dayanağını [VUK, KDVK, GVK, KVK, 5510 s. K., TTK vb.] belirterek mali müşavirin büroda veya mükellef nezdinde yapması gereken somut işlemi anlatan 1-2 cümlelik 'Mevzuat & Uygulama Etkisi' analizi), "
        "severity ('kritik', 'onemli' veya 'bilgi'), "
        "segments (['Ltd / A.Ş.', 'Şahıs / GMSİ', 'İşveren', 'e-Belge / e-Defter', 'İhracatçı', 'Tüm Mükellefler'] içinden en uygun 1-2 etiket). "
        "Sadece geçerli bir JSON nesnesi döndür: {\"items\": [...]}"
    )
    payload = json.dumps({
        "model": model_name,
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}
        ]
    }).encode("utf-8")

    try:
        print(f"[LLM] İstek gönderiliyor: {endpoint} ({model_name})")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
                "User-Agent": "MaliGundemBot/1.0"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=35) as resp:
            raw_body = resp.read().decode("utf-8").strip()
            res_json = json.loads(raw_body)
            content = (res_json["choices"][0]["message"]["content"] or "").strip()
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.I).strip()
            parsed = json.loads(content)
            items = parsed.get("items") if isinstance(parsed, dict) else parsed
            if isinstance(items, list):
                enriched = 0
                for obj in items:
                    idx = obj.get("idx")
                    if isinstance(idx, int) and 0 <= idx < len(cards):
                        if obj.get("summary") and len(obj["summary"]) > 35:
                            cards[idx]["summary"] = obj["summary"].strip()
                        if obj.get("impact") and len(obj["impact"]) > 35:
                            cards[idx]["impact"] = obj["impact"].strip()
                        if obj.get("severity") in SEVERITY_META:
                            cards[idx]["severity"] = obj["severity"]
                        if isinstance(obj.get("segments"), list) and obj["segments"]:
                            cards[idx]["segments"] = [str(s) for s in obj["segments"][:3]]
                        enriched += 1
                print(f"[LLM] {model_name} ile {enriched} haber zenginleştirildi.")
    except urllib.error.HTTPError as he:
        err_body = he.read().decode("utf-8", errors="ignore")[:250]
        print(f"[LLM Uyarı - HTTP {he.code}]: {err_body}")
    except Exception as e:
        print(f"[LLM Uyarı - Kural tabanlı devam ediliyor]: {e}")


def parse_rss(source_name, url, seen_keys, limit=5):
    items = []
    try:
        raw_xml = fetch(url).lstrip()
        try:
            root = ET.fromstring(raw_xml)
            entries = [
                (item.findtext("title"), item.findtext("link"), item.findtext("description"))
                for item in root.findall(".//item")[:limit + 5]
            ]
        except ET.ParseError:
            entries = re.findall(
                r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>(?:.*?<description>(.*?)</description>)?.*?</item>",
                raw_xml, re.S
            )[:limit + 5]

        for t_raw, l_raw, d_raw in entries:
            title = clean_text(t_raw)
            link = clean_text(l_raw)
            if not title or not link or is_duplicate(title, seen_keys):
                continue
            summary, img, raw_text = extract_article_summary(link, title, d_raw or "")
            if not summary:
                continue
            tkey = classify_topic(title, summary, "vergi")
            tlabel, tcls = TOPIC_META[tkey]
            items.append({
                "topic": tkey, "cat": tlabel, "cls": tcls, "title": title,
                "summary": summary, "raw_text": raw_text,
                "impact": build_expert_impact(title, summary, tkey),
                "severity": detect_severity(title, summary, tkey),
                "segments": detect_segments(title, summary),
                "url": link, "source": source_name, "image": img
            })
            if len(items) >= limit:
                break
    except Exception as e:
        print(f"[RSS Hata] {source_name}: {e}")
    return items


def parse_resmi_gazete(seen_keys, limit=3):
    items = []
    try:
        page = fetch("https://www.resmigazete.gov.tr/")
        matches = re.findall(r'<a[^>]+href="([^"]+)"[^>]*>([^<]{18,180})</a>', page)
        keywords = (
            "vergi", "sgk", "sosyal güvenlik", "hazine ve maliye", "gelir idaresi",
            "muhasebe", "denetim", "beyanname", "kdv", "kurumlar", "gelir vergisi",
            "damga", "harç", "e-defter", "e-fatura", "asgari ücret", "teşvik",
            "tahsilat", "tecil", "türmob", "kgk", "iş kanunu", "kıdem", "prim"
        )
        for href, text in matches:
            clean = clean_text(text)
            low = clean.lower()
            if any(k in low for k in keywords) and not is_duplicate(clean, seen_keys):
                full_url = href if href.startswith("http") else f"https://www.resmigazete.gov.tr/{href.lstrip('/')}"
                tkey = "sirkuler" if "tebliğ" in low else "kanun"
                tlabel, tcls = TOPIC_META[tkey]
                summary = f"Resmî Gazete'de yayımlanan '{clean}' başlıklı düzenleme yürürlüğe girdi. Usul, esas ve uygulama detayları resmî metinde yer almaktadır."
                items.append({
                    "topic": tkey, "cat": tlabel, "cls": tcls, "title": clean,
                    "summary": summary, "raw_text": summary,
                    "impact": build_expert_impact(clean, summary, tkey),
                    "severity": "kritik",
                    "segments": detect_segments(clean, summary),
                    "url": full_url, "source": "Resmî Gazete", "image": ""
                })
                if len(items) >= limit:
                    break
    except Exception as e:
        print(f"[RG Hata]: {e}")
    return items


def parse_apify_social(seen_keys):
    items = []
    if not APIFY_TOKEN:
        return items
    try:
        from apify_client import ApifyClient
        client = ApifyClient(APIFY_TOKEN)
        run = client.actor("apify/instagram-scraper").call(run_input={
            "directUrls": [
                "https://www.instagram.com/malimusavirturkiye/",
                "https://www.instagram.com/muhasebeciyesoralim/",
                "https://www.instagram.com/muhasebebilenlertoplulugu/",
                "https://www.instagram.com/smmmbilgiformu/",
            ],
            "resultsType": "posts", "resultsLimit": 2
        })
        for p in client.dataset(run.default_dataset_id).iterate_items():
            cap = clean_text(p.get("caption") or "")
            img = p.get("displayUrl") or (p.get("images")[0] if p.get("images") else "")
            if not cap and not img:
                continue
            first_sent = re.split(r"(?<=[.!?])\s+", cap)[0] if cap else "Instagram Mesleki Paylaşım"
            title = (first_sent[:85].rsplit(" ", 1)[0] if len(first_sent) > 85 else first_sent).strip()
            if is_duplicate(title, seen_keys):
                continue
            summary = trim_to_sentences(cap, max_chars=260, max_sentences=2) if cap else "Görsel içerikli mesleki bilgilendirme paylaşımı."
            items.append({
                "topic": "sosyal", "cat": "Instagram", "cls": "t-sosyal", "title": title,
                "summary": summary, "raw_text": cap[:600],
                "impact": build_expert_impact(title, summary, "sosyal"),
                "severity": detect_severity(title, summary, "sosyal"),
                "segments": detect_segments(title, summary),
                "url": p.get("url") or "https://www.instagram.com", "source": "Instagram", "image": img
            })
    except Exception as e:
        print(f"[Apify IG Hata]: {e}")

    try:
        from apify_client import ApifyClient
        client = ApifyClient(APIFY_TOKEN)
        fb_run = client.actor("apify/facebook-groups-scraper").call(run_input={
            "startUrls": [
                {"url": "https://www.facebook.com/groups/324115140959540/"},
                {"url": "https://www.facebook.com/groups/56658332967/"},
            ],
            "resultsLimit": 3
        })
        for p in client.dataset(fb_run.default_dataset_id).iterate_items():
            txt = clean_text(p.get("text") or "")
            img = ""
            media = p.get("media") or []
            if isinstance(media, list) and media and isinstance(media[0], dict):
                img = media[0].get("thumbnail") or media[0].get("photo_image", {}).get("uri") or ""
            if not txt and not img:
                continue
            first_sent = re.split(r"(?<=[.!?])\s+", txt)[0] if txt else "Facebook Grup Paylaşımı"
            title = (first_sent[:85].rsplit(" ", 1)[0] if len(first_sent) > 85 else first_sent).strip()
            if is_duplicate(title, seen_keys):
                continue
            summary = trim_to_sentences(txt, max_chars=260, max_sentences=2) if txt else "Muhasebe grubunda paylaşılan görsel içerik."
            items.append({
                "topic": "sosyal", "cat": "Facebook", "cls": "t-sosyal", "title": title,
                "summary": summary, "raw_text": txt[:600],
                "impact": build_expert_impact(title, summary, "sosyal"),
                "severity": detect_severity(title, summary, "sosyal"),
                "segments": detect_segments(title, summary),
                "url": p.get("url") or "https://www.facebook.com/groups/324115140959540/", "source": "Facebook", "image": img
            })
    except Exception as e:
        print(f"[Apify FB Hata]: {e}")

    return items


def build_weekly_calendar(now_tr):
    days_tr = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
    months_tr = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    week_html = []
    next_deadline_info = None

    for i in range(7):
        d = now_tr + datetime.timedelta(days=i)
        ev = MONTHLY_CALENDAR.get(d.day)
        if ev and not next_deadline_info:
            next_deadline_info = {
                "is_today": (i == 0), "days_left": i,
                "date_str": f"{d.day} {months_tr[d.month]}", "title": ev[0], "desc": ev[1],
            }
        today_cls = " today" if i == 0 else ""
        ev_cls = " has-event" if ev else ""
        ev_badge = f'<div class="w-ev">{html.escape(ev[0])}</div>' if ev else '<div class="w-ev empty">—</div>'
        week_html.append(f"""
        <div class="w-day{today_cls}{ev_cls}">
          <div class="w-top"><span>{days_tr[d.weekday()]}</span><strong>{d.day} {months_tr[d.month]}</strong></div>
          {ev_badge}
        </div>""")

    if not next_deadline_info:
        for day_num in sorted(MONTHLY_CALENDAR.keys()):
            if day_num >= now_tr.day:
                ev = MONTHLY_CALENDAR[day_num]
                next_deadline_info = {
                    "is_today": False, "days_left": day_num - now_tr.day,
                    "date_str": f"{day_num} {months_tr[now_tr.month]}", "title": ev[0], "desc": ev[1],
                }
                break
    if not next_deadline_info:
        next_deadline_info = {"is_today": False, "days_left": 10, "date_str": "10 Oca", "title": "e-Defter Berat", "desc": "e-Defter berat yüklemelerinde son gün."}

    return "".join(week_html), next_deadline_info


def build_html(now_tr, cards, rates):
    bugun = now_tr.strftime("%d.%m.%Y")
    week_html, deadline = build_weekly_calendar(now_tr)

    # Önem derecesine göre sırala (kritik -> önemli -> bilgi)
    cards.sort(key=lambda x: SEVERITY_ORDER.get(x.get("severity", "bilgi"), 2))

    counts = {}
    for c in cards:
        counts[c["topic"]] = counts.get(c["topic"], 0) + 1
    breakdown_pills = [
        f'<button class="mini-pill {cls}" onclick="filterByKey(\'{k}\')">{html.escape(label)}: {counts[k]}</button>'
        for k, (label, cls) in TOPIC_META.items() if counts.get(k, 0) > 0
    ]

    if deadline["is_today"]:
        dl_kpi_label = "🔴 BUGÜN SON GÜN"
        dl_kpi_val = deadline["title"]
        dl_btn_text = "Hatırlatma Görseli"
    else:
        dl_kpi_label = f"YAKLAŞAN SON GÜN ({deadline['days_left']} gün)"
        dl_kpi_val = f"{deadline['date_str']} • {deadline['title']}"
        dl_btn_text = "Durum Görseli"

    cards_html, cards_json = [], []
    for idx, c in enumerate(cards):
        feat = " featured" if idx == 0 else ""
        sev_key = c.get("severity", "bilgi")
        sev_label, sev_cls = SEVERITY_META.get(sev_key, SEVERITY_META["bilgi"])
        segs = c.get("segments") or ["Tüm Mükellefler"]
        seg_html = "".join(
            f'<button class="seg-tag" onclick="filterBySegment(\'{html.escape(s)}\')">{html.escape(s)}</button>'
            for s in segs
        )
        img_block = f'<div class="card-img-wrap"><img src="{html.escape(c["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.parentElement.style.display=\'none\'"></div>' if c.get("image") else ""
        cards_json.append({"title": c["title"], "summary": c["summary"], "cat": c["cat"], "source": c["source"]})
        cards_html.append(f"""
        <article class="card{feat} border-{sev_key}" data-topic="{c['topic']}" data-sev="{sev_key}" data-segs="{html.escape('|'.join(segs))}">
          {img_block}
          <div class="card-body">
            <div class="card-top">
              <span class="cat {c['cls']}">{html.escape(c['cat'])}</span>
              <span class="sev-badge {sev_cls}">{sev_label}</span>
            </div>
            <h3>{html.escape(c['title'])}</h3>
            <p>{html.escape(c['summary'])}</p>
            <div class="seg-row">{seg_html}</div>
            <div class="impact">
              <div class="impact-hdr">⚖️ Mevzuat & Uygulama Etkisi</div>
              <div>{html.escape(c['impact'])}</div>
            </div>
          </div>
          <div class="card-footer">
            <div class="icon-actions">
              <a class="icon-btn" href="{html.escape(c['url'])}" target="_blank" title="Kaynağa Git" aria-label="Kaynağa Git">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
              </a>
              <button class="icon-btn wp" onclick="openStatusModal({idx})" title="WhatsApp Durum Görseli" aria-label="WhatsApp Durum Görseli">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M12.03 2C6.5 2 2 6.48 2 12c0 1.96.56 3.78 1.54 5.33L2 22l4.8-1.51A9.96 9.96 0 0 0 12.03 22C17.55 22 22 17.52 22 12S17.55 2 12.03 2zm5.8 14.13c-.24.68-1.42 1.3-1.95 1.38-.5.07-1.13.1-1.82-.12-.42-.13-.96-.31-1.65-.61-2.9-1.25-4.79-4.18-4.93-4.37-.14-.19-1.18-1.57-1.18-3 0-1.43.75-2.13 1.01-2.42.27-.29.58-.36.78-.36.19 0 .39 0 .56.01.18.01.42-.07.66.5.24.58.83 2.02.9 2.17.07.15.12.32.02.51-.1.19-.14.32-.29.49-.14.17-.3.38-.43.51-.14.14-.29.3-.13.59.17.29.75 1.24 1.61 2 1.11.99 2.04 1.3 2.33 1.44.29.15.46.12.63-.07.17-.19.73-.85.92-1.14.19-.29.39-.24.66-.14.27.1 1.7.8 1.99.95.29.14.48.22.55.34.07.12.07.7-.17 1.38z"/></svg>
              </button>
            </div>
          </div>
        </article>""")

    data_json = json.dumps(cards_json, ensure_ascii=False)
    deadline_json = json.dumps(deadline, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Mali Gündem – {bugun}</title>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Playfair+Display:wght@700;800&display=swap" rel="stylesheet">
  <style>
    :root {{ --bg:#f1f5f9; --surface:#ffffff; --soft:#f8fafc; --border:#e2e8f0; --text:#0f172a; --muted:#475569; --wp:#16a34a; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:'Inter',sans-serif; background:var(--bg); color:var(--text); line-height:1.55; }}
    .container {{ max-width:1260px; margin:0 auto; padding:20px 20px 64px; }}
    .fx-bar {{
      background:#0f172a; color:#e2e8f0; border-radius:12px; padding:9px 16px; margin-bottom:14px;
      display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; font-size:0.8rem;
    }}
    .fx-items {{ display:flex; flex-wrap:wrap; gap:18px; align-items:center; }}
    .fx-tag {{ color:#fde68a; font-weight:700; letter-spacing:.03em; }}
    .fx-pair strong {{ color:#fff; margin-right:4px; }}
    .fx-sub {{ color:#94a3b8; font-size:0.74rem; }}
    .drawer-trigger {{
      background:#10b981; color:#052e16; border:none; border-radius:8px; padding:6px 12px;
      font-size:0.78rem; font-weight:700; cursor:pointer; display:inline-flex; align-items:center; gap:6px;
    }}
    .drawer-trigger:hover {{ background:#34d399; }}
    .hero-header {{
      background: linear-gradient(135deg, #0b1120 0%, #1e293b 60%, #065f46 100%);
      color:#fff; border-radius:20px; padding:24px 28px; margin-bottom:16px;
      box-shadow:0 12px 32px rgba(15,23,42,.15); display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:14px;
    }}
    .brand-row {{ display:flex; align-items:center; gap:14px; flex-wrap:wrap; }}
    .hero-header h1 {{ font-family:'Playfair Display',serif; font-size:2.45rem; letter-spacing:-0.02em; color:#fff; }}
    .brand-date {{ background:rgba(255,255,255,.15); border:1px solid rgba(255,255,255,.28); color:#fde68a; font-size:0.86rem; font-weight:700; padding:5px 14px; border-radius:999px; }}
    .hero-header p {{ color:#cbd5e1; font-size:0.92rem; margin-top:5px; }}
    .kpi-bar {{ display:grid; grid-template-columns:1.5fr 1fr; gap:14px; margin-bottom:16px; }}
    @media (max-width:820px) {{ .kpi-bar {{ grid-template-columns:1fr; }} }}
    .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:14px; padding:14px 18px; box-shadow:0 2px 8px rgba(15,23,42,.03); }}
    .kpi-label {{ font-size:0.72rem; color:var(--muted); text-transform:uppercase; font-weight:700; letter-spacing:.05em; margin-bottom:8px; }}
    .pill-wrap {{ display:flex; flex-wrap:wrap; gap:6px; }}
    .mini-pill {{ border:none; border-radius:999px; padding:4px 10px; font-size:0.74rem; font-weight:600; cursor:pointer; }}
    .dl-kpi {{ display:flex; justify-content:space-between; align-items:center; gap:12px; background:linear-gradient(135deg,#fffbeb,#ffffff); border-color:#fde68a; }}
    .dl-val {{ font-size:1.02rem; font-weight:700; color:#92400e; }}
    .dl-btn {{ background:var(--wp); color:#fff; border:none; border-radius:10px; padding:8px 13px; font-size:0.78rem; font-weight:700; cursor:pointer; white-space:nowrap; }}
    .week-strip {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:14px 16px; margin-bottom:18px; }}
    .week-title {{ font-size:0.76rem; font-weight:700; text-transform:uppercase; color:var(--muted); margin-bottom:10px; letter-spacing:.04em; }}
    .week-grid {{ display:grid; grid-template-columns:repeat(7,1fr); gap:8px; }}
    @media (max-width:820px) {{ .week-grid {{ grid-template-columns:repeat(2,1fr); }} }}
    .w-day {{ background:var(--soft); border:1px solid var(--border); border-radius:10px; padding:9px 10px; }}
    .w-day.today {{ border-color:#0f172a; background:#fff; box-shadow:0 2px 8px rgba(15,23,42,.08); }}
    .w-day.has-event {{ border-color:#f59e0b; background:#fffbeb; }}
    .w-top {{ display:flex; justify-content:space-between; font-size:0.75rem; color:var(--muted); margin-bottom:4px; }}
    .w-top strong {{ color:var(--text); }}
    .w-ev {{ font-size:0.72rem; font-weight:600; color:#b45309; line-height:1.3; }}
    .w-ev.empty {{ color:#94a3b8; font-weight:400; }}
    .toolbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; margin-bottom:18px; }}
    .filters {{ display:flex; flex-wrap:wrap; gap:6px; }}
    .filter-btn {{ background:var(--surface); border:1px solid var(--border); color:var(--muted); padding:6px 12px; border-radius:999px; font-size:0.79rem; font-weight:600; cursor:pointer; transition:.2s; }}
    .filter-btn.active, .filter-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .filter-btn.crit-btn {{ border-color:#fecdd3; color:#be123c; background:#fff1f2; }}
    .filter-btn.crit-btn.active {{ background:#be123c; color:#fff; border-color:#be123c; }}
    .search-box {{ padding:7px 14px; border:1px solid var(--border); border-radius:999px; font-size:0.83rem; min-width:230px; outline:none; background:var(--surface); }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(340px,1fr)); gap:16px; }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:15px; overflow:hidden; box-shadow:0 2px 10px rgba(15,23,42,.04); display:flex; flex-direction:column; justify-content:space-between; transition:transform .2s, box-shadow .2s; }}
    .card:hover {{ transform:translateY(-2px); box-shadow:0 10px 24px rgba(15,23,42,.08); }}
    .card.featured {{ grid-column:1 / -1; }}
    .card.border-kritik {{ border-top:3px solid #e11d48; }}
    .card.border-onemli {{ border-top:3px solid #d97706; }}
    .card.border-bilgi {{ border-top:3px solid #2563eb; }}
    .card-img-wrap {{ width:100%; max-height:210px; overflow:hidden; background:#e2e8f0; }}
    .card-img-wrap img {{ width:100%; height:210px; object-fit:cover; display:block; }}
    .card-body {{ padding:16px 18px 10px; }}
    .card-top {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:8px; gap:6px; }}
    .cat {{ font-size:0.64rem; font-weight:700; text-transform:uppercase; padding:2px 8px; border-radius:999px; letter-spacing:.03em; }}
    .t-vergi {{ color:#1d4ed8; background:#dbeafe; }}
    .t-sgk {{ color:#b45309; background:#fef3c7; }}
    .t-beyan {{ color:#0f766e; background:#ccfbf1; }}
    .t-sirkuler {{ color:#047857; background:#d1fae5; }}
    .t-kanun {{ color:#be123c; background:#ffe4e6; }}
    .t-muhasebe {{ color:#4338ca; background:#e0e7ff; }}
    .t-sosyal {{ color:#6d28d9; background:#ede9fe; }}
    .sev-badge {{ font-size:0.65rem; font-weight:700; padding:2px 8px; border-radius:999px; }}
    .sev-kritik {{ background:#ffe4e6; color:#be123c; }}
    .sev-onemli {{ background:#fef3c7; color:#b45309; }}
    .sev-bilgi {{ background:#e0f2fe; color:#0369a1; }}
    .card h3 {{ font-size:0.95rem; font-weight:700; margin-bottom:8px; line-height:1.35; color:var(--text); }}
    .card p {{ font-size:0.84rem; color:var(--muted); margin-bottom:10px; }}
    .seg-row {{ display:flex; flex-wrap:wrap; gap:5px; margin-bottom:10px; }}
    .seg-tag {{ background:#f1f5f9; border:1px solid #cbd5e1; color:#334155; font-size:0.68rem; font-weight:600; padding:2px 8px; border-radius:6px; cursor:pointer; }}
    .seg-tag:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .impact {{ background:#f8fafc; border:1px solid #e2e8f0; border-left:3px solid #0f172a; border-radius:0 8px 8px 0; padding:9px 11px; font-size:0.78rem; color:#1e293b; line-height:1.45; }}
    .impact-hdr {{ font-size:0.7rem; font-weight:800; text-transform:uppercase; color:#0f172a; letter-spacing:.03em; margin-bottom:3px; }}
    .card-footer {{ display:flex; justify-content:flex-end; align-items:center; padding:8px 16px 12px; border-top:1px solid var(--border); }}
    .icon-actions {{ display:flex; gap:8px; }}
    .icon-btn {{ width:32px; height:32px; border-radius:9px; border:1px solid var(--border); background:var(--soft); color:var(--text); display:inline-flex; align-items:center; justify-content:center; cursor:pointer; text-decoration:none; transition:.2s; }}
    .icon-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .icon-btn.wp {{ background:#ecfdf5; color:var(--wp); border-color:#bbf7d0; }}
    .icon-btn.wp:hover {{ background:var(--wp); color:#fff; border-color:var(--wp); }}
    /* Drawer */
    .drawer-backdrop {{ display:none; position:fixed; inset:0; background:rgba(15,23,42,.55); z-index:990; }}
    .drawer-backdrop.open {{ display:block; }}
    .drawer {{ position:fixed; top:0; right:-440px; width:100%; max-width:420px; height:100vh; background:#fff; z-index:995; box-shadow:-8px 0 30px rgba(15,23,42,.18); padding:22px 20px; overflow-y:auto; transition:right .25s ease; }}
    .drawer.open {{ right:0; }}
    .drawer-hdr {{ display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid var(--border); padding-bottom:12px; margin-bottom:16px; }}
    .calc-box {{ background:var(--soft); border:1px solid var(--border); border-radius:12px; padding:14px; margin-bottom:14px; }}
    .calc-box h4 {{ font-size:0.86rem; margin-bottom:10px; color:#0f172a; }}
    .c-row {{ display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-bottom:8px; }}
    .c-input {{ width:100%; padding:7px 10px; border:1px solid var(--border); border-radius:8px; font-size:0.83rem; background:#fff; }}
    .c-res {{ background:#fff; border:1px dashed #cbd5e1; border-radius:8px; padding:9px 11px; font-size:0.8rem; color:#0f172a; line-height:1.5; }}
    .param-list {{ font-size:0.8rem; color:#334155; }}
    .param-list div {{ display:flex; justify-content:space-between; padding:7px 0; border-bottom:1px solid var(--border); }}
    .q-links {{ display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-top:12px; }}
    .q-links a {{ background:#f1f5f9; color:#0f172a; text-decoration:none; font-size:0.78rem; font-weight:600; padding:8px 10px; border-radius:8px; text-align:center; }}
    .q-links a:hover {{ background:#0f172a; color:#fff; }}
    /* Modal */
    .modal {{ display:none; position:fixed; inset:0; background:rgba(15,23,42,.72); z-index:999; align-items:center; justify-content:center; padding:16px; }}
    .modal.open {{ display:flex; }}
    .modal-box {{ background:#fff; border-radius:18px; padding:18px; max-width:410px; width:100%; text-align:center; }}
    .modal-box canvas {{ width:100%; max-height:64vh; object-fit:contain; border-radius:12px; border:1px solid var(--border); margin:10px 0 14px; }}
    .modal-actions {{ display:flex; gap:10px; justify-content:center; }}
    .m-btn {{ padding:9px 16px; border-radius:10px; border:none; font-weight:600; font-size:0.85rem; cursor:pointer; }}
    .m-btn.primary {{ background:var(--wp); color:#fff; }}
    .m-btn.secondary {{ background:#e2e8f0; color:#0f172a; }}
  </style>
</head>
<body>
  <div class="container">
    <div class="fx-bar">
      <div class="fx-items">
        <span class="fx-tag">🏦 TCMB Günlük Kurlar</span>
        <span class="fx-pair"><strong>USD:</strong> Alış {html.escape(rates['USD']['buy'])} • Satış {html.escape(rates['USD']['sell'])} <span class="fx-sub">(Efektif: {html.escape(rates['USD']['eff'])})</span></span>
        <span class="fx-pair"><strong>EUR:</strong> Alış {html.escape(rates['EUR']['buy'])} • Satış {html.escape(rates['EUR']['sell'])} <span class="fx-sub">(Efektif: {html.escape(rates['EUR']['eff'])})</span></span>
      </div>
      <button class="drawer-trigger" onclick="toggleDrawer(true)">🧮 Hesaplayıcı & Pratik Bilgiler</button>
    </div>

    <header class="hero-header">
      <div>
        <div class="brand-row">
          <h1>Mali Gündem</h1>
          <span class="brand-date">📅 {bugun} • 09:00</span>
        </div>
        <p>Mali Müşavirler İçin Günlük Mevzuat, Vergi, SGK & Uygulama İstihbaratı</p>
      </div>
    </header>

    <div class="kpi-bar">
      <div class="kpi">
        <div class="kpi-label">Bugünkü Konu Dağılımı</div>
        <div class="pill-wrap">{''.join(breakdown_pills)}</div>
      </div>
      <div class="kpi dl-kpi">
        <div>
          <div class="kpi-label" style="margin-bottom:4px;">{html.escape(dl_kpi_label)}</div>
          <div class="dl-val">{html.escape(dl_kpi_val)}</div>
        </div>
        <button class="dl-btn" onclick="openDeadlineModal()">{html.escape(dl_btn_text)}</button>
      </div>
    </div>

    <section class="week-strip">
      <div class="week-title">📆 Haftalık Mali Takvim (Önümüzdeki 7 Gün)</div>
      <div class="week-grid">{week_html}</div>
    </section>

    <div class="toolbar">
      <div class="filters">
        <button class="filter-btn active" data-key="all" onclick="filterByKey('all')">Tümü</button>
        <button class="filter-btn crit-btn" data-key="kritik" onclick="filterCritical(this)">🔴 Kritik</button>
        <button class="filter-btn" data-key="vergi" onclick="filterByKey('vergi')">Vergi</button>
        <button class="filter-btn" data-key="sgk" onclick="filterByKey('sgk')">SGK & İş</button>
        <button class="filter-btn" data-key="beyan" onclick="filterByKey('beyan')">Beyan / e-Belge</button>
        <button class="filter-btn" data-key="sirkuler" onclick="filterByKey('sirkuler')">Sirküler / Tebliğ</button>
        <button class="filter-btn" data-key="kanun" onclick="filterByKey('kanun')">Kanun / Karar</button>
        <button class="filter-btn" data-key="muhasebe" onclick="filterByKey('muhasebe')">Muhasebe</button>
        <button class="filter-btn" data-key="sosyal" onclick="filterByKey('sosyal')">Sosyal Medya</button>
      </div>
      <input type="text" class="search-box" placeholder="Haber veya mükellef grubu ara..." oninput="searchCards(this.value)" />
    </div>

    <div class="cards" id="cardsGrid">{''.join(cards_html)}</div>
  </div>

  <!-- Hesaplayıcı & Pratik Parametreler Çekmecesi -->
  <div class="drawer-backdrop" id="drawerBg" onclick="toggleDrawer(false)"></div>
  <aside class="drawer" id="toolsDrawer">
    <div class="drawer-hdr">
      <h3>🧮 Büro Hesaplayıcı & Parametreler</h3>
      <button class="m-btn secondary" onclick="toggleDrawer(false)">Kapat</button>
    </div>

    <div class="calc-box">
      <h4>KDV & Tevkifat Hesaplama</h4>
      <div class="c-row">
        <input type="number" id="kdvAmt" class="c-input" placeholder="Tutar (TL)" value="10000" oninput="calcKdv()">
        <select id="kdvRate" class="c-input" onchange="calcKdv()">
          <option value="20">%20 KDV</option>
          <option value="10">%10 KDV</option>
          <option value="1">%1 KDV</option>
        </select>
      </div>
      <div class="c-row">
        <select id="kdvMode" class="c-input" onchange="calcKdv()">
          <option value="excl">KDV Hariçten</option>
          <option value="incl">KDV Dahilden</option>
        </select>
        <select id="kdvTev" class="c-input" onchange="calcKdv()">
          <option value="0">Tevkifat Yok</option>
          <option value="0.2">2/10 Tevkifat</option>
          <option value="0.3">3/10 Tevkifat</option>
          <option value="0.4">4/10 Tevkifat</option>
          <option value="0.5">5/10 Tevkifat</option>
          <option value="0.7">7/10 Tevkifat</option>
          <option value="0.9">9/10 Tevkifat</option>
        </select>
      </div>
      <div class="c-res" id="kdvOut"></div>
    </div>

    <div class="calc-box">
      <h4>SMM / Kira Stopaj Hesaplama (%20 Stopaj)</h4>
      <div class="c-row">
        <input type="number" id="stpAmt" class="c-input" placeholder="Tutar (TL)" value="10000" oninput="calcStopaj()">
        <select id="stpMode" class="c-input" onchange="calcStopaj()">
          <option value="net2gross">Netten Brüte (Kira/SMM)</option>
          <option value="gross2net">Brütten Nete</option>
        </select>
      </div>
      <div class="c-res" id="stpOut"></div>
    </div>

    <div class="calc-box">
      <h4>📌 Hızlı Oranlar & Kurum Kısayolları</h4>
      <div class="param-list">
        <div><span>6183 Tecil Faizi (Yıllık)</span><strong>%18 - %29</strong></div>
        <div><span>KDV Genel Oranları</span><strong>%1 • %10 • %20</strong></div>
        <div><span>Kira / SMM Stopaj Oranı</span><strong>%20</strong></div>
        <div><span>Binek Oto Gider Kısıtı</span><strong>%70 Gider / %30 KKEG</strong></div>
      </div>
      <div class="q-links">
        <a href="https://dijital.gib.gov.tr" target="_blank">Dijital VD ↗</a>
        <a href="https://uyg.sgk.gov.tr/IsverenSistemi" target="_blank">SGK İşveren ↗</a>
        <a href="https://edefter.gov.tr" target="_blank">e-Defter ↗</a>
        <a href="https://mersis.ticaret.gov.tr" target="_blank">MERSİS ↗</a>
      </div>
    </div>
  </aside>

  <div class="modal" id="statusModal" onclick="if(event.target===this) closeStatusModal()">
    <div class="modal-box">
      <h3>WhatsApp Durum Görseli (1080×1920)</h3>
      <canvas id="statusCanvas" width="1080" height="1920"></canvas>
      <div class="modal-actions">
        <button class="m-btn primary" onclick="downloadStatus()">İndir / Paylaş</button>
        <button class="m-btn secondary" onclick="closeStatusModal()">Kapat</button>
      </div>
    </div>
  </div>

  <script>
    const CARDS = {data_json};
    const DEADLINE = {deadline_json};
    const BUGUN = "{bugun}";

    function toggleDrawer(open) {{
      document.getElementById('toolsDrawer').classList.toggle('open', open);
      document.getElementById('drawerBg').classList.toggle('open', open);
    }}

    function fmt(n) {{ return n.toLocaleString('tr-TR', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }}) + ' TL'; }}

    function calcKdv() {{
      const amt = parseFloat(document.getElementById('kdvAmt').value) || 0;
      const rate = (parseFloat(document.getElementById('kdvRate').value) || 20) / 100;
      const mode = document.getElementById('kdvMode').value;
      const tev = parseFloat(document.getElementById('kdvTev').value) || 0;
      const matrah = mode === 'excl' ? amt : amt / (1 + rate);
      const kdv = matrah * rate;
      const tevkif = kdv * tev;
      const tahsil = matrah + (kdv - tevkif);
      document.getElementById('kdvOut').innerHTML =
        `Matrah: <strong>${{fmt(matrah)}}</strong><br>Hesaplanan KDV: <strong>${{fmt(kdv)}}</strong>` +
        (tev > 0 ? `<br>Tevkif Edilen KDV: <strong>${{fmt(tevkif)}}</strong>` : '') +
        `<br>Ödenecek Toplam: <strong>${{fmt(tahsil)}}</strong>`;
    }}

    function calcStopaj() {{
      const amt = parseFloat(document.getElementById('stpAmt').value) || 0;
      const mode = document.getElementById('stpMode').value;
      const brut = mode === 'net2gross' ? amt / 0.80 : amt;
      const stopaj = brut * 0.20;
      const netKira = brut - stopaj;
      const smmKdv = brut * 0.20;
      document.getElementById('stpOut').innerHTML =
        `Brüt Tutar: <strong>${{fmt(brut)}}</strong><br>%20 Stopaj: <strong>${{fmt(stopaj)}}</strong><br>` +
        `Net Kira Ödemesi: <strong>${{fmt(netKira)}}</strong><br>SMM Tahsilat (+%20 KDV): <strong>${{fmt(netKira + smmKdv)}}</strong>`;
    }}
    calcKdv(); calcStopaj();

    function filterByKey(key) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.toggle('active', b.dataset.key === key));
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = (key === 'all' || c.dataset.topic === key) ? 'flex' : 'none';
      }});
    }}
    function filterCritical(btn) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = (c.dataset.sev === 'kritik') ? 'flex' : 'none';
      }});
    }}
    function filterBySegment(seg) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = (c.dataset.segs || '').split('|').includes(seg) ? 'flex' : 'none';
      }});
    }}
    function searchCards(q) {{
      q = q.toLowerCase();
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = c.innerText.toLowerCase().includes(q) ? 'flex' : 'none';
      }});
    }}

    function wrapText(ctx, text, x, y, maxW, lineH, maxLines) {{
      const words = text.split(' ');
      let line = '', lines = 0;
      for (let n = 0; n < words.length; n++) {{
        const test = line + words[n] + ' ';
        if (ctx.measureText(test).width > maxW && n > 0) {{
          ctx.fillText(line.trim(), x, y);
          line = words[n] + ' ';
          y += lineH;
          lines++;
          if (lines >= maxLines - 1) {{
            ctx.fillText(line.trim(), x, y);
            return y + lineH;
          }}
        }} else {{ line = test; }}
      }}
      ctx.fillText(line.trim(), x, y);
      return y + lineH;
    }}

    function drawBaseStatus(ctx, badgeText, titleText, bodyText, footerText, isAlert) {{
      const grd = ctx.createLinearGradient(0, 0, 1080, 1920);
      if (isAlert) {{
        grd.addColorStop(0, '#7f1d1d');
        grd.addColorStop(0.55, '#1e293b');
        grd.addColorStop(1, '#0f172a');
      }} else {{
        grd.addColorStop(0, '#0f172a');
        grd.addColorStop(0.55, '#1e293b');
        grd.addColorStop(1, '#064e3b');
      }}
      ctx.fillStyle = grd;
      ctx.fillRect(0, 0, 1080, 1920);

      ctx.fillStyle = '#fde68a';
      ctx.font = '700 34px Inter, sans-serif';
      ctx.fillText('MALİ GÜNDEM  •  ' + BUGUN, 84, 150);

      ctx.fillStyle = isAlert ? 'rgba(244,63,94,0.28)' : 'rgba(16,185,129,0.24)';
      ctx.fillRect(84, 210, 520, 68);
      ctx.fillStyle = isAlert ? '#fda4af' : '#6ee7b7';
      ctx.font = '700 30px Inter, sans-serif';
      ctx.fillText(badgeText.toUpperCase().slice(0, 28), 110, 255);

      ctx.fillStyle = '#ffffff';
      ctx.font = '800 64px Inter, sans-serif';
      let nextY = wrapText(ctx, titleText, 84, 410, 910, 84, 5);

      ctx.fillStyle = '#f59e0b';
      ctx.fillRect(84, nextY + 26, 170, 8);

      ctx.fillStyle = '#e2e8f0';
      ctx.font = '400 44px Inter, sans-serif';
      wrapText(ctx, bodyText, 84, nextY + 120, 910, 64, 9);

      ctx.fillStyle = '#94a3b8';
      ctx.font = '600 30px Inter, sans-serif';
      ctx.fillText(footerText, 84, 1810);
    }}

    function openStatusModal(idx) {{
      const item = CARDS[idx];
      if (!item) return;
      const ctx = document.getElementById('statusCanvas').getContext('2d');
      drawBaseStatus(ctx, item.cat, item.title, item.summary, 'Mali Müşavirlik Bilgilendirme  |  ' + item.source, false);
      document.getElementById('statusModal').classList.add('open');
    }}

    function openDeadlineModal() {{
      const ctx = document.getElementById('statusCanvas').getContext('2d');
      const badge = DEADLINE.is_today ? 'BUGÜN SON GÜN HATIRLATMASI' : ('YAKLAŞAN SON GÜN • ' + DEADLINE.date_str);
      const title = DEADLINE.is_today ? ('Bugün Son Gün: ' + DEADLINE.title) : (DEADLINE.date_str + ' — ' + DEADLINE.title);
      drawBaseStatus(ctx, badge, title, DEADLINE.desc + ' Cezai işlemle karşılaşmamak için ilgili beyan ve ödemelerinizi zamanında tamamlamanızı hatırlatırız.', 'Mali Takvim Hatırlatması  |  Mali Gündem', true);
      document.getElementById('statusModal').classList.add('open');
    }}

    function closeStatusModal() {{
      document.getElementById('statusModal').classList.remove('open');
    }}

    async function downloadStatus() {{
      const canvas = document.getElementById('statusCanvas');
      canvas.toBlob(async (blob) => {{
        const file = new File([blob], 'mali-gundem-durum.png', {{ type: 'image/png' }});
        if (navigator.canShare && navigator.canShare({{ files: [file] }})) {{
          try {{ await navigator.share({{ files: [file], title: 'Mali Gündem Bilgilendirme' }}); return; }} catch (e) {{}}
        }}
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'mali-gundem-durum-' + BUGUN + '.png';
        a.click();
      }});
    }}
  </script>
</body>
</html>"""


def main():
    tr_tz = datetime.timezone(datetime.timedelta(hours=3))
    now_tr = datetime.datetime.now(tr_tz)
    bugun = now_tr.strftime("%d.%m.%Y")

    rates = fetch_tcmb_rates()
    seen_keys = []
    cards = parse_resmi_gazete(seen_keys, limit=3)
    for source_name, url, lim in RSS_SOURCES:
        cards.extend(parse_rss(source_name, url, seen_keys, limit=lim))
    cards.extend(parse_apify_social(seen_keys))

    enrich_with_free_llm(cards)

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(build_html(now_tr, cards, rates))
    print(f"Toplam {len(cards)} benzersiz haber ile index.html üretildi.")

    crit_count = sum(1 for c in cards if c.get("severity") == "kritik")
    ozet = f"📊 Mali Gündem – {bugun} ({len(cards)} haber, {crit_count} kritik)\n"
    ozet += f"💵 USD: {rates['USD']['sell']} | EUR: {rates['EUR']['sell']}\n\n"
    ozet += "\n".join(f"• {c['title']}" for c in cards[:6])
    ozet += "\n\n🌐 Bülten & Hesaplayıcı: https://enesflix01.github.io/AIhaber/"

    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=ozet[:3500].encode("utf-8"),
        headers={
            "Title": f"Mali Gundem - {bugun}",
            "Tags": "chart_with_upwards_trend",
            "Priority": "high",
            "Click": "https://enesflix01.github.io/AIhaber/",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print("ntfy yanıt kodu:", resp.status)


if __name__ == "__main__":
    main()
