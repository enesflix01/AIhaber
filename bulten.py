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
    ("Vergi / MuhasebeTR", "https://www.muhasebetr.com/rss/", "gib", 5),
    ("Muhasebe & SGK / MuhasebeNews", "https://www.muhasebenews.com/feed/", "sgk", 5),
    ("Vergi & Mevzuat / VergiNet", "https://www.verginet.net/rss.aspx", "gib", 5),
]

# Ayın önemli mali takvim günleri (gün -> açıklama)
MONTHLY_CALENDAR = {
    10: "e-Defter Berat (Gelir V.)",
    14: "e-Defter Berat (Kurumlar/Diğer)",
    17: "Geçici Vergi (Dönem Sonu)",
    25: "KDV-2 Beyannamesi",
    26: "MUHSGK, KDV-1, Damga V.",
    28: "MUHSGK & KDV-1 (Hafta sonu kayması)",
    31: "SGK Prim Ödemesi & Yıl Sonu İşlemleri",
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


def extract_article_summary(url, title, fallback_desc=""):
    """Sayfaya gidip başlıkla aynı olmayan ilk anlamlı 2-3 cümleyi ve varsa kapak görselini çıkarır."""
    img_url = ""
    try:
        page = fetch(url, timeout=10)
        # og:image yakala
        m_img = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page, re.I)
        if m_img:
            img_url = m_img.group(1).strip()

        # Script/style temizle ve paragrafları çek
        body = re.sub(r"<(script|style|nav|header|footer|aside)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
        paras = re.findall(r"<p[^>]*>(.*?)</p>", body, flags=re.S | re.I)
        title_words = norm_key(title)
        picked = []
        for p in paras:
            txt = clean_text(p)
            if len(txt) < 55:
                continue
            if any(skip in txt.lower() for skip in ("çerez", "cookie", "abone ol", "tüm hakları", "paylaş", "yorum yap", "giriş yap")):
                continue
            # Başlığın birebir tekrarıysa atla
            pw = norm_key(txt)
            if title_words and (len(title_words & pw) / max(1, len(title_words)) > 0.85) and len(txt) < len(title) + 25:
                continue
            picked.append(txt)
            if sum(len(x) for x in picked) >= 220 or len(picked) >= 2:
                break
        if picked:
            summary = " ".join(picked)
            return (summary[:280].rsplit(" ", 1)[0] + "...") if len(summary) > 280 else summary, img_url
    except Exception:
        pass

    desc = clean_text(fallback_desc)
    if desc and len(desc) >= 45 and desc.lower() != title.lower():
        return ((desc[:260].rsplit(" ", 1)[0] + "...") if len(desc) > 260 else desc), img_url
    return "", img_url


def build_practical_impact(title, summary):
    """Metindeki somut tarih, oran, tutar ve konuya göre tekrar etmeyen pratik etki çıkarır."""
    full = f"{title} {summary}"
    low = full.lower()
    dates = re.findall(r"\b\d{1,2}[\./]\d{1,2}[\./]\d{2,4}\b|\b\d{1,2}\s+(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)(?:\s+\d{4})?\b", full, re.I)
    rates = re.findall(r"%\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*%", full)
    amounts = re.findall(r"\d+(?:[.,]\d+)?\s*(?:milyon|milyar|bin)?\s*TL\b", full, re.I)

    parts = []
    if dates:
        parts.append(f"Kritik tarih: {dates[0]}")
    if rates:
        parts.append(f"Öne çıkan oran: {rates[0]}")
    if amounts:
        parts.append(f"Tutar/Sınır: {amounts[0]}")

    if any(k in low for k in ("tecil", "taksit", "yapılandırma", "borç")):
        action = "Borçlu mükelleflerin başvuru şartlarını ve teminat sınırını kontrol edip Dijital Vergi Dairesi'nden işlem başlatın."
    elif any(k in low for k in ("e-defter", "berat", "e-fatura", "e-arşiv", "e-irsaliye")):
        action = "e-Belge entegrasyonlarını ve berat yükleme takvimini son güne bırakmadan doğrulayın."
    elif any(k in low for k in ("sgk", "prim", "teşvik", "bordro", "asgari", "işveren", "muhsgk")):
        action = "Bordro parametrelerini ve SGK teşvik uygunluklarını ilgili işveren dosyalarında güncelleyin."
    elif any(k in low for k in ("kdv", "tevkifat", "iade", "istisna")):
        action = "Fatura kesiminde KDV oranı/tevkifat kodlarını ve KDV iade listelerini yeni kurala göre uyarlayın."
    elif any(k in low for k in ("enflasyon", "düzeltme", "değerleme", "amortisman", "bilanço")):
        action = "Dönem sonu mizan, stok ve sabit kıymet değerleme kayıtlarını buna göre hazırlayın."
    elif any(k in low for k in ("ceza", "usulsüzlük", "inceleme", "izaha davet")):
        action = "Mükellefleri olası özel usulsüzlük/vergi ziyaı risklerine karşı yazılı bilgilendirin."
    else:
        action = "İlgili mükellef gruplarına kısa bilgilendirme notu geçip dosya kayıtlarını güncel tutun."

    if parts:
        return " • ".join(parts[:2]) + " — " + action
    return action


def parse_rss(cat_label, url, cat_cls, seen_keys, limit=5):
    items = []
    try:
        raw_xml = fetch(url).lstrip()
        try:
            root = ET.fromstring(raw_xml)
            entries = [
                (item.findtext("title"), item.findtext("link"), item.findtext("description"))
                for item in root.findall(".//item")[:limit + 4]
            ]
        except ET.ParseError:
            entries = re.findall(
                r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>(?:.*?<description>(.*?)</description>)?.*?</item>",
                raw_xml, re.S
            )[:limit + 4]

        for t_raw, l_raw, d_raw in entries:
            title = clean_text(t_raw)
            link = clean_text(l_raw)
            if not title or not link or is_duplicate(title, seen_keys):
                continue
            summary, img = extract_article_summary(link, title, d_raw or "")
            if not summary:
                continue  # Gerçek özeti olmayan boş başlıkları alma
            items.append({
                "cat": cat_label, "cls": cat_cls, "title": title,
                "summary": summary, "impact": build_practical_impact(title, summary),
                "url": link, "source": urllib.parse.urlparse(link).netloc.replace("www.", ""),
                "image": img
            })
            if len(items) >= limit:
                break
    except Exception as e:
        print(f"[RSS Hata] {cat_label}: {e}")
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
                summary = f"Resmî Gazete'de yayımlanan '{clean}' düzenlemesi yürürlüğe girdi; uygulama esasları ve kapsam detayları tebliğ metninde yer alıyor."
                items.append({
                    "cat": "Resmî Gazete", "cls": "rg", "title": clean,
                    "summary": summary, "impact": build_practical_impact(clean, summary),
                    "url": full_url, "source": "resmigazete.gov.tr", "image": ""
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
            title = (cap.split(".")[0][:90] if cap else "Instagram Görsel Paylaşımı").strip()
            if is_duplicate(title, seen_keys):
                continue
            summary = (cap[:250].rsplit(" ", 1)[0] + "...") if len(cap) > 250 else (cap or "Görsel içerikli mesleki paylaşım; detaylar kart üzerindeki görselde yer alıyor.")
            items.append({
                "cat": "Instagram", "cls": "soc", "title": title,
                "summary": summary, "impact": build_practical_impact(title, summary),
                "url": p.get("url") or "https://www.instagram.com", "source": "instagram.com",
                "image": img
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
            if isinstance(media, list) and media:
                first_m = media[0]
                if isinstance(first_m, dict):
                    img = first_m.get("thumbnail") or first_m.get("photo_image", {}).get("uri") or ""
            if not txt and not img:
                continue
            title = (txt.split(".")[0][:90] if txt else "Facebook Grup Paylaşımı").strip()
            if is_duplicate(title, seen_keys):
                continue
            summary = (txt[:250].rsplit(" ", 1)[0] + "...") if len(txt) > 250 else (txt or "Grup içi görsel paylaşım.")
            items.append({
                "cat": "Facebook Grubu", "cls": "soc", "title": title,
                "summary": summary, "impact": build_practical_impact(title, summary),
                "url": p.get("url") or "https://www.facebook.com/groups/324115140959540/", "source": "facebook.com",
                "image": img
            })
    except Exception as e:
        print(f"[Apify FB Hata]: {e}")

    return items


def build_weekly_calendar(now_tr):
    days_tr = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
    months_tr = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]
    week_html = []
    next_deadline = "10 Ara • e-Defter"
    found_next = False
    for i in range(7):
        d = now_tr + datetime.timedelta(days=i)
        ev = MONTHLY_CALENDAR.get(d.day, "")
        if ev and not found_next:
            next_deadline = f"{d.day} {months_tr[d.month]} • {ev.split('(')[0].strip()}"
            found_next = True
        today_cls = " today" if i == 0 else ""
        ev_cls = " has-event" if ev else ""
        ev_badge = f'<div class="w-ev">{html.escape(ev)}</div>' if ev else '<div class="w-ev empty">—</div>'
        week_html.append(f"""
        <div class="w-day{today_cls}{ev_cls}">
          <div class="w-top"><span>{days_tr[d.weekday()]}</span><strong>{d.day} {months_tr[d.month]}</strong></div>
          {ev_badge}
        </div>""")
    return "".join(week_html), next_deadline


def build_html(now_tr, cards):
    bugun = now_tr.strftime("%d.%m.%Y")
    week_html, next_deadline = build_weekly_calendar(now_tr)

    cards_html = []
    cards_json = []
    for idx, c in enumerate(cards):
        feat = " featured" if idx == 0 else ""
        img_block = f'<div class="card-img-wrap"><img src="{html.escape(c["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.parentElement.style.display=\'none\'"></div>' if c.get("image") else ""
        cards_json.append({
            "title": c["title"], "summary": c["summary"], "impact": c["impact"],
            "cat": c["cat"], "source": c["source"], "image": c.get("image", "")
        })
        cards_html.append(f"""
        <article class="card{feat}" data-cat="{c['cls']}">
          {img_block}
          <div class="card-body">
            <div class="card-top">
              <span class="cat {c['cls']}">{html.escape(c['cat'])}</span>
              <span class="src-badge">{html.escape(c['source'])}</span>
            </div>
            <h3>{html.escape(c['title'])}</h3>
            <p>{html.escape(c['summary'])}</p>
            <div class="impact"><strong>Pratik Etki:</strong> {html.escape(c['impact'])}</div>
          </div>
          <div class="card-footer">
            <span class="footer-hint">Mükellef bilgilendirme</span>
            <div class="icon-actions">
              <a class="icon-btn" href="{html.escape(c['url'])}" target="_blank" title="Kaynağa Git" aria-label="Kaynağa Git">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
              </a>
              <button class="icon-btn wp" onclick="openStatusModal({idx})" title="WhatsApp Durum Görseli Oluştur" aria-label="WhatsApp Durum Görseli Oluştur">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M12.03 2C6.5 2 2 6.48 2 12c0 1.96.56 3.78 1.54 5.33L2 22l4.8-1.51A9.96 9.96 0 0 0 12.03 22C17.55 22 22 17.52 22 12S17.55 2 12.03 2zm5.8 14.13c-.24.68-1.42 1.3-1.95 1.38-.5.07-1.13.1-1.82-.12-.42-.13-.96-.31-1.65-.61-2.9-1.25-4.79-4.18-4.93-4.37-.14-.19-1.18-1.57-1.18-3 0-1.43.75-2.13 1.01-2.42.27-.29.58-.36.78-.36.19 0 .39 0 .56.01.18.01.42-.07.66.5.24.58.83 2.02.9 2.17.07.15.12.32.02.51-.1.19-.14.32-.29.49-.14.17-.3.38-.43.51-.14.14-.29.3-.13.59.17.29.75 1.24 1.61 2 1.11.99 2.04 1.3 2.33 1.44.29.15.46.12.63-.07.17-.19.73-.85.92-1.14.19-.29.39-.24.66-.14.27.1 1.7.8 1.99.95.29.14.48.22.55.34.07.12.07.7-.17 1.38z"/></svg>
              </button>
            </div>
          </div>
        </article>""")

    data_json = json.dumps(cards_json, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Mali Gündem – {bugun}</title>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=Playfair+Display:wght@700;800&display=swap" rel="stylesheet">
  <style>
    :root {{ --bg:#f1f5f9; --surface:#ffffff; --soft:#f8fafc; --border:#e2e8f0; --text:#0f172a; --muted:#475569; --gold:#b45309; --gold-bg:#fef3c7; --emerald:#047857; --emerald-bg:#d1fae5; --blue:#1d4ed8; --blue-bg:#dbeafe; --purple:#6d28d9; --purple-bg:#ede9fe; --wp:#16a34a; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:'Inter',sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }}
    .container {{ max-width:1220px; margin:0 auto; padding:24px 20px 64px; }}
    .hero-header {{
      background: linear-gradient(135deg, #0f172a 0%, #1e293b 65%, #065f46 100%);
      color:#fff; border-radius:20px; padding:26px 28px; margin-bottom:18px;
      display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:16px;
      box-shadow:0 10px 30px rgba(15,23,42,.14);
    }}
    .brand-row {{ display:flex; align-items:center; gap:14px; flex-wrap:wrap; }}
    .hero-header h1 {{ font-family:'Playfair Display',serif; font-size:2.4rem; letter-spacing:-0.02em; color:#fff; }}
    .brand-date {{ background:rgba(255,255,255,.15); border:1px solid rgba(255,255,255,.25); color:#fde68a; font-size:0.86rem; font-weight:700; padding:5px 14px; border-radius:999px; }}
    .hero-header p {{ color:#cbd5e1; font-size:0.94rem; margin-top:6px; }}
    .kpi-bar {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:12px; margin-bottom:16px; }}
    .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:14px; padding:14px 18px; display:flex; justify-content:space-between; align-items:center; box-shadow:0 2px 8px rgba(15,23,42,.03); }}
    .kpi-label {{ font-size:0.74rem; color:var(--muted); text-transform:uppercase; font-weight:700; letter-spacing:.04em; }}
    .kpi-val {{ font-size:1.15rem; font-weight:700; margin-top:3px; color:var(--text); }}
    .kpi.action-kpi {{ background:linear-gradient(135deg,#ecfdf5,#ffffff); border-color:#bbf7d0; cursor:pointer; transition:.2s; }}
    .kpi.action-kpi:hover {{ transform:translateY(-2px); box-shadow:0 6px 18px rgba(22,163,74,.12); }}
    .kpi-pill {{ background:var(--wp); color:#fff; font-size:0.76rem; font-weight:700; padding:6px 12px; border-radius:999px; }}
    .week-strip {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:14px 16px; margin-bottom:20px; }}
    .week-title {{ font-size:0.8rem; font-weight:700; text-transform:uppercase; color:var(--muted); margin-bottom:10px; letter-spacing:.04em; }}
    .week-grid {{ display:grid; grid-template-columns:repeat(7,1fr); gap:8px; }}
    @media (max-width:820px) {{ .week-grid {{ grid-template-columns:repeat(2,1fr); }} }}
    .w-day {{ background:var(--soft); border:1px solid var(--border); border-radius:10px; padding:9px 10px; }}
    .w-day.today {{ border-color:#0f172a; background:#fff; box-shadow:0 2px 8px rgba(15,23,42,.08); }}
    .w-day.has-event {{ border-color:#f59e0b; background:#fffbeb; }}
    .w-top {{ display:flex; justify-content:space-between; font-size:0.76rem; color:var(--muted); margin-bottom:4px; }}
    .w-top strong {{ color:var(--text); }}
    .w-ev {{ font-size:0.73rem; font-weight:600; color:var(--gold); line-height:1.3; }}
    .w-ev.empty {{ color:#94a3b8; font-weight:400; }}
    .toolbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:20px; }}
    .filters {{ display:flex; flex-wrap:wrap; gap:8px; }}
    .filter-btn {{ background:var(--surface); border:1px solid var(--border); color:var(--muted); padding:7px 14px; border-radius:999px; font-size:0.84rem; font-weight:600; cursor:pointer; transition:.2s; }}
    .filter-btn.active, .filter-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .search-box {{ padding:8px 14px; border:1px solid var(--border); border-radius:999px; font-size:0.85rem; min-width:240px; outline:none; background:var(--surface); }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)); gap:18px; }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; overflow:hidden; box-shadow:0 2px 10px rgba(15,23,42,.04); display:flex; flex-direction:column; justify-content:space-between; transition:transform .2s, box-shadow .2s; }}
    .card:hover {{ transform:translateY(-2px); box-shadow:0 10px 24px rgba(15,23,42,.08); }}
    .card.featured {{ grid-column:1 / -1; border-left:5px solid var(--emerald); }}
    .card-img-wrap {{ width:100%; max-height:220px; overflow:hidden; background:#e2e8f0; }}
    .card-img-wrap img {{ width:100%; height:220px; object-fit:cover; display:block; }}
    .card-body {{ padding:18px 20px 10px; }}
    .card-top {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px; }}
    .cat {{ font-size:0.72rem; font-weight:700; text-transform:uppercase; padding:3px 10px; border-radius:999px; }}
    .cat.rg {{ color:var(--emerald); background:var(--emerald-bg); }}
    .cat.gib {{ color:var(--blue); background:var(--blue-bg); }}
    .cat.sgk {{ color:var(--gold); background:var(--gold-bg); }}
    .cat.soc {{ color:var(--purple); background:var(--purple-bg); }}
    .src-badge {{ font-size:0.74rem; color:var(--muted); }}
    .card h3 {{ font-size:1.06rem; margin-bottom:8px; line-height:1.4; }}
    .card p {{ font-size:0.88rem; color:var(--muted); margin-bottom:12px; }}
    .impact {{ background:#f8fafc; border-left:3px solid #0f172a; border-radius:0 8px 8px 0; padding:9px 12px; font-size:0.81rem; color:#1e293b; margin-bottom:6px; }}
    .card-footer {{ display:flex; justify-content:space-between; align-items:center; padding:10px 20px 14px; border-top:1px solid var(--border); }}
    .footer-hint {{ font-size:0.74rem; color:#94a3b8; }}
    .icon-actions {{ display:flex; gap:8px; }}
    .icon-btn {{ width:34px; height:34px; border-radius:10px; border:1px solid var(--border); background:var(--soft); color:var(--text); display:inline-flex; align-items:center; justify-content:center; cursor:pointer; text-decoration:none; transition:.2s; }}
    .icon-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .icon-btn.wp {{ background:#ecfdf5; color:var(--wp); border-color:#bbf7d0; }}
    .icon-btn.wp:hover {{ background:var(--wp); color:#fff; border-color:var(--wp); }}
    /* Modal */
    .modal {{ display:none; position:fixed; inset:0; background:rgba(15,23,42,.72); z-index:999; align-items:center; justify-content:center; padding:16px; }}
    .modal.open {{ display:flex; }}
    .modal-box {{ background:#fff; border-radius:18px; padding:18px; max-width:420px; width:100%; text-align:center; }}
    .modal-box canvas {{ width:100%; max-height:62vh; object-fit:contain; border-radius:12px; border:1px solid var(--border); margin:10px 0 14px; }}
    .modal-actions {{ display:flex; gap:10px; justify-content:center; }}
    .m-btn {{ padding:9px 16px; border-radius:10px; border:none; font-weight:600; font-size:0.86rem; cursor:pointer; }}
    .m-btn.primary {{ background:var(--wp); color:#fff; }}
    .m-btn.secondary {{ background:#e2e8f0; color:#0f172a; }}
  </style>
</head>
<body>
  <div class="container">
    <header class="hero-header">
      <div>
        <div class="brand-row">
          <h1>Mali Gündem</h1>
          <span class="brand-date">📅 {bugun} • 09:00</span>
        </div>
        <p>Mali Müşavirler İçin Günlük Mevzuat, Vergi, SGK & Sosyal Medya Özeti</p>
      </div>
    </header>

    <div class="kpi-bar">
      <div class="kpi"><div><div class="kpi-label">Bugünkü Haber</div><div class="kpi-val">{len(cards)} Benzersiz Başlık</div></div></div>
      <div class="kpi"><div><div class="kpi-label">Yaklaşan İlk Son Gün</div><div class="kpi-val">{html.escape(next_deadline)}</div></div></div>
      <div class="kpi action-kpi" onclick="openStatusModal(0)">
        <div><div class="kpi-label">Mükellef Bilgilendirme</div><div class="kpi-val">Günün Durum Görseli</div></div>
        <span class="kpi-pill">Oluştur</span>
      </div>
    </div>

    <section class="week-strip">
      <div class="week-title">📆 Haftalık Mali Takvim (Önümüzdeki 7 Gün)</div>
      <div class="week-grid">{week_html}</div>
    </section>

    <div class="toolbar">
      <div class="filters">
        <button class="filter-btn active" onclick="filterCards('all', this)">Tümü</button>
        <button class="filter-btn" onclick="filterCards('rg', this)">Resmî Gazete</button>
        <button class="filter-btn" onclick="filterCards('gib', this)">Vergi / Mevzuat</button>
        <button class="filter-btn" onclick="filterCards('sgk', this)">Muhasebe / SGK</button>
        <button class="filter-btn" onclick="filterCards('soc', this)">Sosyal Medya</button>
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
        <button class="m-btn primary" onclick="downloadStatus()">Görseli İndir / Paylaş</button>
        <button class="m-btn secondary" onclick="closeStatusModal()">Kapat</button>
      </div>
    </div>
  </div>

  <script>
    const CARDS = {data_json};
    const BUGUN = "{bugun}";

    function filterCards(cat, btn) {{
      document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      document.querySelectorAll('.card').forEach(c => {{
        c.style.display = (cat === 'all' || c.dataset.cat === cat) ? 'flex' : 'none';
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
            ctx.fillText(line.trim() + '...', x, y);
            return y + lineH;
          }}
        }} else {{ line = test; }}
      }}
      ctx.fillText(line.trim(), x, y);
      return y + lineH;
    }}

    function openStatusModal(idx) {{
      const item = CARDS[idx];
      if (!item) return;
      const canvas = document.getElementById('statusCanvas');
      const ctx = canvas.getContext('2d');
      // Arka plan gradient
      const grd = ctx.createLinearGradient(0, 0, 1080, 1920);
      grd.addColorStop(0, '#0f172a');
      grd.addColorStop(0.55, '#1e293b');
      grd.addColorStop(1, '#064e3b');
      ctx.fillStyle = grd;
      ctx.fillRect(0, 0, 1080, 1920);

      // Üst marka & tarih
      ctx.fillStyle = '#fde68a';
      ctx.font = '700 34px Inter, sans-serif';
      ctx.fillText('MALİ MÜŞAVİR BİLGİLENDİRME  •  ' + BUGUN, 80, 140);

      // Kategori rozeti
      ctx.fillStyle = 'rgba(16,185,129,0.22)';
      ctx.fillRect(80, 190, 420, 64);
      ctx.fillStyle = '#6ee7b7';
      ctx.font = '700 30px Inter, sans-serif';
      ctx.fillText(item.cat.toUpperCase().slice(0, 22), 106, 232);

      // Başlık
      ctx.fillStyle = '#ffffff';
      ctx.font = '800 62px Inter, sans-serif';
      let nextY = wrapText(ctx, item.title, 80, 360, 920, 82, 5);

      // Ayırıcı çizgi
      ctx.fillStyle = '#f59e0b';
      ctx.fillRect(80, nextY + 20, 160, 8);

      // Özet
      ctx.fillStyle = '#e2e8f0';
      ctx.font = '400 40px Inter, sans-serif';
      nextY = wrapText(ctx, item.summary, 80, nextY + 100, 920, 58, 7);

      // Pratik Etki kutusu
      ctx.fillStyle = 'rgba(255,255,255,0.09)';
      ctx.fillRect(80, nextY + 40, 920, 260);
      ctx.fillStyle = '#fde68a';
      ctx.font = '700 32px Inter, sans-serif';
      ctx.fillText('PRATİK ETKİ / NE YAPILMALI?', 115, nextY + 105);
      ctx.fillStyle = '#f8fafc';
      ctx.font = '500 34px Inter, sans-serif';
      wrapText(ctx, item.impact, 115, nextY + 165, 850, 46, 3);

      // Alt bant
      ctx.fillStyle = '#94a3b8';
      ctx.font = '600 30px Inter, sans-serif';
      ctx.fillText('Kaynak: ' + item.source + '  |  Mali Gündem', 80, 1820);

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
    for label, url, cls, lim in RSS_SOURCES:
        cards.extend(parse_rss(label, url, cls, seen_keys, limit=lim))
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
