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
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

RSS_SOURCES = [
    ("MuhasebeTR", "https://www.muhasebetr.com/rss/", 6),
    ("MuhasebeNews", "https://www.muhasebenews.com/feed/", 6),
    ("VergiNet", "https://www.verginet.net/rss.aspx", 5),
]

# Ayın önemli mali takvim günleri (gün -> (kısa başlık, mükellef açıklaması))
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
    """Metni '...' ile kesmeden tam cümle sınırlarından böler."""
    text = clean_text(text)
    if not text:
        return ""
    sents = re.split(r"(?<=[.!?])\s+", text)
    picked = []
    total = 0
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
        # Cümle sonu yoksa son noktaya kadar al ya da temiz nokta ekle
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


def extract_article_summary(url, title, fallback_desc=""):
    img_url = ""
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
            if sum(len(x) for x in picked) >= 240 or len(picked) >= 2:
                break
        if picked:
            return trim_to_sentences(" ".join(picked), max_chars=290, max_sentences=3), img_url
    except Exception:
        pass

    desc = clean_text(fallback_desc)
    if desc and len(desc) >= 50 and desc.lower() != title.lower():
        return trim_to_sentences(desc, max_chars=270, max_sentences=2), img_url
    return "", img_url


def build_expert_impact(title, summary, topic_key):
    """SMMM/YMM perspektifiyle mevzuat referanslı, teknik ve resmi pratik etki analizi üretir."""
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
        meta.append(f"Tutar/Had: {amounts[0]}")
    if laws:
        meta.append(f"Dayanak: {laws[0]}")

    if any(k in low for k in ("tecil", "taksit", "6183", "yapılandırma")):
        note = "6183 s. AATUHK m.48 kapsamında vadesi geçmiş amme borcu bulunan mükelleflerin likidite rasyoları ve teminat muafiyet sınırları kontrol edilerek Dijital Vergi Dairesi üzerinden tecil/taksitlendirme müracaatı planlanmalıdır."
    elif any(k in low for k in ("e-defter", "berat", "e-fatura", "e-arşiv", "e-irsaliye")):
        note = "VUK Genel Tebliğleri uyarınca e-Belge düzenleme/saklama yükümlülüğü kapsamındaki mükelleflerde özel entegratör mutabakatı ve berat yükleme sürelerinin yasal takvime uyumu doğrulanmalıdır."
    elif any(k in low for k in ("kdv", "tevkifat", "iade", "istisna")):
        note = "3065 s. KDVK ve KDV Genel Uygulama Tebliği çerçevesinde fatura tevkifat kodları, indirim/iade listeleri ve beyanname eklerinin yeni uygulama esaslarına göre revize edilmesi gerekmektedir."
    elif any(k in low for k in ("enflasyon", "düzeltme", "değerleme", "amortisman", "bilanço", "mizan")):
        note = "VUK Mük. m.298 kapsamında dönem sonu parasal olmayan kıymet değerlemeleri, stok düzeltme katsayıları ve geçici vergi mizan kapanış kayıtları yeni usule göre hazırlanmalıdır."
    elif any(k in low for k in ("sgk", "prim", "teşvik", "bordro", "asgari", "muhsgk", "kıdem", "işveren")):
        note = "5510 s. Kanun ve 4857 s. İş Kanunu hükümleri doğrultusunda ücret bordrosu parametreleri, teşvik kodları ve MUHSGK sigortalı bildirimlerinin tahakkuk öncesi kontrol edilmesi önem arz etmektedir."
    elif any(k in low for k in ("ceza", "usulsüzlük", "inceleme", "izaha davet", "tarhiyat")):
        note = "VUK m.353/370 kapsamında özel usulsüzlük ve vergi ziyaı riskine karşı belge düzeni ile kayıt nizamı denetlenmeli, ilgili mükelleflere yazılı risk bildirimi yapılmalıdır."
    elif any(k in low for k in ("kurumlar", "gelir vergisi", "stopaj", "beyanname", "geçici vergi")):
        note = "GVK/KVK hükümleri çerçevesinde matrah tespitinde indirilebilecek giderler, istisna tutarları ve tevkifat oranları güncel mevzuat ışığında beyanname öncesi teyit edilmelidir."
    elif topic_key == "sosyal":
        note = "Meslek camiasında gündeme gelen bu uygulama konusunun resmî tebliğ/özelge dayanağı teyit edilerek mükellef süreçlerine yansıtılması önerilir."
    else:
        note = "İlgili düzenlemenin yürürlük tarihi ve kapsadığı mükellef grubu değerlendirilerek büro içi uygulama kontrol listesine işlenmesi gerekmektedir."

    if meta:
        return f"[{ ' | '.join(meta[:2]) }] {note}"
    return note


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
            summary, img = extract_article_summary(link, title, d_raw or "")
            if not summary:
                continue
            tkey = classify_topic(title, summary, "vergi")
            tlabel, tcls = TOPIC_META[tkey]
            items.append({
                "topic": tkey, "cat": tlabel, "cls": tcls, "title": title,
                "summary": summary, "impact": build_expert_impact(title, summary, tkey),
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
                    "summary": summary, "impact": build_expert_impact(clean, summary, tkey),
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
                "summary": summary, "impact": build_expert_impact(title, summary, "sosyal"),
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
                "summary": summary, "impact": build_expert_impact(title, summary, "sosyal"),
                "url": p.get("url") or "https://www.facebook.com/groups/324115140959540/", "source": "Facebook", "image": img
            })
    except Exception as e:
        print(f"[Apify FB Hata]: {e}")

    return items


def build_weekly_calendar(now_tr):
    days_tr = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
    months_tr = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    week_html = []
    today_ev = MONTHLY_CALENDAR.get(now_tr.day)
    next_deadline_info = None

    for i in range(7):
        d = now_tr + datetime.timedelta(days=i)
        ev = MONTHLY_CALENDAR.get(d.day)
        if ev and not next_deadline_info:
            next_deadline_info = {
                "is_today": (i == 0),
                "days_left": i,
                "date_str": f"{d.day} {months_tr[d.month]}",
                "title": ev[0],
                "desc": ev[1],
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
        # Önümüzdeki 7 günde yoksa ayın bir sonraki son gününü bul
        for day_num in sorted(MONTHLY_CALENDAR.keys()):
            if day_num >= now_tr.day:
                ev = MONTHLY_CALENDAR[day_num]
                next_deadline_info = {
                    "is_today": False,
                    "days_left": day_num - now_tr.day,
                    "date_str": f"{day_num} {months_tr[now_tr.month]}",
                    "title": ev[0],
                    "desc": ev[1],
                }
                break
    if not next_deadline_info:
        next_deadline_info = {"is_today": False, "days_left": 10, "date_str": "10 Oca", "title": "e-Defter Berat", "desc": "e-Defter berat yüklemelerinde son gün."}

    return "".join(week_html), next_deadline_info


def build_html(now_tr, cards):
    bugun = now_tr.strftime("%d.%m.%Y")
    week_html, deadline = build_weekly_calendar(now_tr)

    # Konu bazlı sayımlar
    counts = {}
    for c in cards:
        counts[c["topic"]] = counts.get(c["topic"], 0) + 1
    breakdown_pills = []
    for k, (label, cls) in TOPIC_META.items():
        if counts.get(k, 0) > 0:
            breakdown_pills.append(
                f'<button class="mini-pill {cls}" onclick="filterByKey(\'{k}\')">{html.escape(label)}: {counts[k]}</button>'
            )

    # Son gün durum görseli KPI metni
    if deadline["is_today"]:
        dl_kpi_label = "🔴 BUGÜN SON GÜN"
        dl_kpi_val = deadline["title"]
        dl_btn_text = "Hatırlatma Görseli"
    else:
        dl_kpi_label = f"YAKLAŞAN SON GÜN ({deadline['days_left']} gün)"
        dl_kpi_val = f"{deadline['date_str']} • {deadline['title']}"
        dl_btn_text = "Durum Görseli"

    cards_html = []
    cards_json = []
    for idx, c in enumerate(cards):
        feat = " featured" if idx == 0 else ""
        img_block = f'<div class="card-img-wrap"><img src="{html.escape(c["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.parentElement.style.display=\'none\'"></div>' if c.get("image") else ""
        cards_json.append({
            "title": c["title"], "summary": c["summary"],
            "cat": c["cat"], "source": c["source"]
        })
        cards_html.append(f"""
        <article class="card{feat}" data-topic="{c['topic']}">
          {img_block}
          <div class="card-body">
            <div class="card-top">
              <span class="cat {c['cls']}">{html.escape(c['cat'])}</span>
            </div>
            <h3>{html.escape(c['title'])}</h3>
            <p>{html.escape(c['summary'])}</p>
            <div class="impact"><strong>Pratik Etki:</strong> {html.escape(c['impact'])}</div>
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
    .container {{ max-width:1240px; margin:0 auto; padding:22px 20px 64px; }}
    .hero-header {{
      background: linear-gradient(135deg, #0b1120 0%, #1e293b 60%, #065f46 100%);
      color:#fff; border-radius:20px; padding:24px 28px; margin-bottom:16px;
      box-shadow:0 12px 32px rgba(15,23,42,.16);
    }}
    .brand-row {{ display:flex; align-items:center; gap:14px; flex-wrap:wrap; }}
    .hero-header h1 {{ font-family:'Playfair Display',serif; font-size:2.45rem; letter-spacing:-0.02em; color:#fff; }}
    .brand-date {{ background:rgba(255,255,255,.15); border:1px solid rgba(255,255,255,.28); color:#fde68a; font-size:0.86rem; font-weight:700; padding:5px 14px; border-radius:999px; }}
    .hero-header p {{ color:#cbd5e1; font-size:0.93rem; margin-top:6px; }}
    .kpi-bar {{ display:grid; grid-template-columns:1.5fr 1fr; gap:14px; margin-bottom:16px; }}
    @media (max-width:820px) {{ .kpi-bar {{ grid-template-columns:1fr; }} }}
    .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:14px; padding:14px 18px; box-shadow:0 2px 8px rgba(15,23,42,.03); }}
    .kpi-label {{ font-size:0.72rem; color:var(--muted); text-transform:uppercase; font-weight:700; letter-spacing:.05em; margin-bottom:8px; }}
    .pill-wrap {{ display:flex; flex-wrap:wrap; gap:6px; }}
    .mini-pill {{ border:none; border-radius:999px; padding:4px 10px; font-size:0.74rem; font-weight:600; cursor:pointer; transition:.15s; }}
    .mini-pill:hover {{ opacity:.85; transform:translateY(-1px); }}
    .dl-kpi {{ display:flex; justify-content:space-between; align-items:center; gap:12px; background:linear-gradient(135deg,#fffbeb,#ffffff); border-color:#fde68a; }}
    .dl-val {{ font-size:1.02rem; font-weight:700; color:#92400e; }}
    .dl-btn {{ background:var(--wp); color:#fff; border:none; border-radius:10px; padding:8px 13px; font-size:0.78rem; font-weight:700; cursor:pointer; white-space:nowrap; }}
    .dl-btn:hover {{ background:#15803d; }}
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
    .toolbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:18px; }}
    .filters {{ display:flex; flex-wrap:wrap; gap:6px; }}
    .filter-btn {{ background:var(--surface); border:1px solid var(--border); color:var(--muted); padding:6px 12px; border-radius:999px; font-size:0.8rem; font-weight:600; cursor:pointer; transition:.2s; }}
    .filter-btn.active, .filter-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .search-box {{ padding:7px 14px; border:1px solid var(--border); border-radius:999px; font-size:0.83rem; min-width:230px; outline:none; background:var(--surface); }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)); gap:16px; }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:15px; overflow:hidden; box-shadow:0 2px 10px rgba(15,23,42,.04); display:flex; flex-direction:column; justify-content:space-between; transition:transform .2s, box-shadow .2s; }}
    .card:hover {{ transform:translateY(-2px); box-shadow:0 10px 24px rgba(15,23,42,.08); }}
    .card.featured {{ grid-column:1 / -1; border-left:4px solid #047857; }}
    .card-img-wrap {{ width:100%; max-height:210px; overflow:hidden; background:#e2e8f0; }}
    .card-img-wrap img {{ width:100%; height:210px; object-fit:cover; display:block; }}
    .card-body {{ padding:16px 18px 10px; }}
    .card-top {{ margin-bottom:8px; }}
    .cat {{ font-size:0.65rem; font-weight:700; text-transform:uppercase; padding:2px 8px; border-radius:999px; letter-spacing:.03em; display:inline-block; }}
    .t-vergi {{ color:#1d4ed8; background:#dbeafe; }}
    .t-sgk {{ color:#b45309; background:#fef3c7; }}
    .t-beyan {{ color:#0f766e; background:#ccfbf1; }}
    .t-sirkuler {{ color:#047857; background:#d1fae5; }}
    .t-kanun {{ color:#be123c; background:#ffe4e6; }}
    .t-muhasebe {{ color:#4338ca; background:#e0e7ff; }}
    .t-sosyal {{ color:#6d28d9; background:#ede9fe; }}
    .card h3 {{ font-size:0.95rem; font-weight:700; margin-bottom:8px; line-height:1.35; color:var(--text); }}
    .card p {{ font-size:0.84rem; color:var(--muted); margin-bottom:10px; }}
    .impact {{ background:#f8fafc; border-left:3px solid #0f172a; border-radius:0 8px 8px 0; padding:8px 11px; font-size:0.78rem; color:#1e293b; line-height:1.45; }}
    .card-footer {{ display:flex; justify-content:flex-end; align-items:center; padding:8px 16px 12px; border-top:1px solid var(--border); }}
    .icon-actions {{ display:flex; gap:8px; }}
    .icon-btn {{ width:32px; height:32px; border-radius:9px; border:1px solid var(--border); background:var(--soft); color:var(--text); display:inline-flex; align-items:center; justify-content:center; cursor:pointer; text-decoration:none; transition:.2s; }}
    .icon-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .icon-btn.wp {{ background:#ecfdf5; color:var(--wp); border-color:#bbf7d0; }}
    .icon-btn.wp:hover {{ background:var(--wp); color:#fff; border-color:var(--wp); }}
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
    <header class="hero-header">
      <div class="brand-row">
        <h1>Mali Gündem</h1>
        <span class="brand-date">📅 {bugun} • 09:00</span>
      </div>
      <p>Mali Müşavirler İçin Günlük Mevzuat, Vergi, SGK & Sosyal Medya Özeti</p>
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
        <button class="filter-btn" data-key="vergi" onclick="filterByKey('vergi')">Vergi</button>
        <button class="filter-btn" data-key="sgk" onclick="filterByKey('sgk')">SGK & İş</button>
        <button class="filter-btn" data-key="beyan" onclick="filterByKey('beyan')">Beyan / e-Belge</button>
        <button class="filter-btn" data-key="sirkuler" onclick="filterByKey('sirkuler')">Sirküler / Tebliğ</button>
        <button class="filter-btn" data-key="kanun" onclick="filterByKey('kanun')">Kanun / Karar</button>
        <button class="filter-btn" data-key="muhasebe" onclick="filterByKey('muhasebe')">Muhasebe</button>
        <button class="filter-btn" data-key="sosyal" onclick="filterByKey('sosyal')">Sosyal Medya</button>
      </div>
      <input type="text" class="search-box" placeholder="Haberlerde ara..." oninput="searchCards(this.value)" />
    </div>

    <div class="cards" id="cardsGrid">{''.join(cards_html)}</div>
  </div>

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

    function filterByKey(key) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.toggle('active', b.dataset.key === key));
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = (key === 'all' || c.dataset.topic === key) ? 'flex' : 'none';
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
      ctx.fillRect(84, 210, 480, 68);
      ctx.fillStyle = isAlert ? '#fda4af' : '#6ee7b7';
      ctx.font = '700 30px Inter, sans-serif';
      ctx.fillText(badgeText.toUpperCase().slice(0, 26), 110, 255);

      ctx.fillStyle = '#ffffff';
      ctx.font = '800 66px Inter, sans-serif';
      let nextY = wrapText(ctx, titleText, 84, 410, 910, 86, 5);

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
      // Pratik etki dahil edilmez; sadece başlık ve kısa özet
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

    seen_keys = []
    cards = parse_resmi_gazete(seen_keys, limit=3)
    for source_name, url, lim in RSS_SOURCES:
        cards.extend(parse_rss(source_name, url, seen_keys, limit=lim))
    cards.extend(parse_apify_social(seen_keys))

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(build_html(now_tr, cards))
    print(f"Toplam {len(cards)} benzersiz haber ile index.html üretildi.")

    ozet = f"📊 Mali Gündem – {bugun} ({len(cards)} haber)\n\n" + "\n".join(f"• {c['title']}" for c in cards[:6])
    ozet += "\n\n🌐 Tam Bülten & WhatsApp Durum Görseli:\nhttps://enesflix01.github.io/AIhaber/"
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=ozet[:3500].encode("utf-8"),
        headers={"Title": f"Mali Gundem - {bugun}", "Tags": "chart_with_upwards_trend"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print("ntfy yanıt kodu:", resp.status)


if __name__ == "__main__":
    main()
