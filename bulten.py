import os
import re
import html
import datetime
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from apify_client import ApifyClient

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "mali-bulten-cbeaj6fypm")
APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; MaliBultenBot/1.0)"}

RSS_SOURCES = [
    ("Vergi / MuhasebeTR", "https://www.muhasebetr.com/rss/", "gib"),
    ("Mevzuat / Alomaliye", "https://www.alomaliye.com/feed/", "rg"),
    ("MuhasebeNews", "https://www.muhasebenews.com/feed/", "sgk"),
    ("VergiNet", "https://www.verginet.net/rss.aspx", "gib"),
]

IG_ACCOUNTS = [
    "https://www.instagram.com/malimusavirturkiye/",
    "https://www.instagram.com/muhasebeciyesoralim/",
    "https://www.instagram.com/muhasebebilenlertoplulugu/",
]

FB_GROUPS = [
    "https://www.facebook.com/groups/56658332967/",
]

X_HANDLES = ["gibsosyalmedya", "sgksosyalmedya", "TURMOB_"]


def fetch(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        for enc in ("utf-8", "windows-1254", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="ignore")


def parse_rss(cat_label, url, cat_cls, limit=2):
    items = []
    try:
        root = ET.fromstring(fetch(url))
        for item in root.findall(".//item")[:limit]:
            title = html.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            desc = html.unescape(re.sub(r"<[^>]+>", "", item.findtext("description") or "")).strip()
            summary = (desc[:170] + "...") if len(desc) > 170 else (desc or "Detaylar için kaynak linkini inceleyin.")
            if title and link:
                items.append({
                    "cat": cat_label, "cls": cat_cls, "title": title,
                    "summary": summary, "impact": "Mevzuat/uygulama değişikliğini mükellef dosyalarınızla karşılaştırın.",
                    "url": link, "source": urllib.parse.urlparse(link).netloc
                })
    except Exception as e:
        print(f"[RSS Hata] {cat_label}: {e}")
    return items


def parse_apify_social():
    items = []
    if not APIFY_TOKEN:
        return items
    client = ApifyClient(APIFY_TOKEN)

    # 1. Instagram
    try:
        run = client.actor("apify/instagram-scraper").call(run_input={
            "directUrls": IG_ACCOUNTS, "resultsType": "posts", "resultsLimit": 2
        }, timeout_secs=90)
        for p in client.dataset(run["defaultDatasetId"]).iterate_items():
            cap = (p.get("caption") or "").strip()
            if cap:
                items.append({
                    "cat": "Instagram Gündemi", "cls": "sgk",
                    "title": cap.splitlines()[0][:90],
                    "summary": (cap[:180] + "...") if len(cap) > 180 else cap,
                    "impact": "Meslektaş paylaşımları ve pratik uygulama notları.",
                    "url": p.get("url") or "https://www.instagram.com", "source": "instagram.com"
                })
    except Exception as e:
        print(f"[Apify IG Hata]: {e}")

    # 2. Facebook Grupları
    try:
        run = client.actor("apify/facebook-groups-scraper").call(run_input={
            "startUrls": [{"url": u} for u in FB_GROUPS], "resultsLimit": 3
        }, timeout_secs=90)
        for p in client.dataset(run["defaultDatasetId"]).iterate_items():
            txt = (p.get("text") or "").strip()
            if txt:
                items.append({
                    "cat": "Facebook Grubu", "cls": "gib",
                    "title": txt.splitlines()[0][:90],
                    "summary": (txt[:180] + "...") if len(txt) > 180 else txt,
                    "impact": "Grup içi soru-cevap ve güncel mesleki tartışmalar.",
                    "url": p.get("url") or FB_GROUPS[0], "source": "facebook.com"
                })
    except Exception as e:
        print(f"[Apify FB Hata]: {e}")

    # 3. X (Twitter)
    try:
        run = client.actor("apidojo/tweet-scraper").call(run_input={
            "twitterHandles": X_HANDLES, "maxItems": 3
        }, timeout_secs=90)
        for t in client.dataset(run["defaultDatasetId"]).iterate_items():
            txt = (t.get("full_text") or t.get("text") or "").strip()
            if txt:
                items.append({
                    "cat": "X (Twitter) Resmi", "cls": "rg",
                    "title": txt.splitlines()[0][:90],
                    "summary": (txt[:180] + "...") if len(txt) > 180 else txt,
                    "impact": "Resmi kurum duyurusu; son tarih ve tebliğleri kontrol edin.",
                    "url": t.get("url") or "https://x.com", "source": "x.com"
                })
    except Exception as e:
        print(f"[Apify X Hata]: {e}")

    return items


def build_html(bugun, cards):
    cards_html = []
    for idx, c in enumerate(cards):
        feat = " featured" if idx == 0 else ""
        wp_text = urllib.parse.quote(f"📊 Mali Gündem ({bugun})\n*{c['title']}*\n{c['summary']}\nPratik Etki: {c['impact']}\n{c['url']}")
        cards_html.append(f"""
        <article class="card{feat}">
          <div>
            <span class="cat {c['cls']}">{html.escape(c['cat'])}</span>
            <h3>{html.escape(c['title'])}</h3>
            <p>{html.escape(c['summary'])}</p>
            <div class="impact"><strong>Pratik Etki:</strong> {html.escape(c['impact'])}</div>
          </div>
          <div class="card-footer">
            <a class="src-link" href="{html.escape(c['url'])}" target="_blank">Kaynağa Git ({html.escape(c['source'])}) →</a>
            <a class="wp-btn" target="_blank" href="https://wa.me/?text={wp_text}">WhatsApp'ta Paylaş</a>
          </div>
        </article>""")

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Mali Gündem – {bugun}</title>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Playfair+Display:wght@600;700&display=swap" rel="stylesheet">
  <style>
    :root {{ --bg:#f4f6f9; --surface:#ffffff; --soft:#f8fafc; --border:#e2e8f0; --text:#0f172a; --muted:#475569; --gold:#b45309; --gold-bg:#fef3c7; --emerald:#047857; --emerald-bg:#d1fae5; --blue:#1d4ed8; --blue-bg:#dbeafe; --wp:#16a34a; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:'Inter',sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }}
    .container {{ max-width:1160px; margin:0 auto; padding:28px 20px 60px; }}
    header {{ border-bottom:1px solid var(--border); padding-bottom:18px; margin-bottom:22px; }}
    .brand-row {{ display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; }}
    h1 {{ font-family:'Playfair Display',serif; font-size:2.1rem; }}
    .brand-date {{ background:#e2e8f0; color:#1e293b; font-size:0.85rem; font-weight:600; padding:4px 12px; border-radius:999px; }}
    .brand p {{ color:var(--muted); font-size:0.92rem; margin-top:4px; }}
    .layout {{ display:grid; grid-template-columns:2fr 1fr; gap:22px; }}
    @media (max-width:860px) {{ .layout {{ grid-template-columns:1fr; }} }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:16px; }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:20px; box-shadow:0 2px 10px rgba(15,23,42,.04); display:flex; flex-direction:column; justify-content:space-between; }}
    .card.featured {{ grid-column:1 / -1; border-left:4px solid var(--emerald); }}
    .cat {{ font-size:0.74rem; font-weight:600; text-transform:uppercase; padding:3px 10px; border-radius:999px; display:inline-block; margin-bottom:10px; }}
    .cat.rg {{ color:var(--emerald); background:var(--emerald-bg); }}
    .cat.gib {{ color:var(--blue); background:var(--blue-bg); }}
    .cat.sgk {{ color:var(--gold); background:var(--gold-bg); }}
    .card h3 {{ font-size:1.06rem; margin-bottom:8px; }}
    .card p {{ font-size:0.89rem; color:var(--muted); margin-bottom:12px; }}
    .impact {{ background:var(--soft); border:1px solid var(--border); border-radius:10px; padding:10px 12px; font-size:0.83rem; margin-bottom:14px; }}
    .card-footer {{ display:flex; justify-content:space-between; align-items:center; gap:10px; padding-top:10px; border-top:1px solid var(--border); }}
    .src-link {{ color:#1d4ed8; font-size:0.82rem; text-decoration:none; font-weight:600; }}
    .wp-btn {{ background:#ecfdf5; color:var(--wp); border:1px solid #bbf7d0; padding:5px 11px; border-radius:8px; font-size:0.78rem; font-weight:600; text-decoration:none; }}
    .sidebar {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:20px; height:fit-content; }}
    .cal-item {{ display:flex; justify-content:space-between; padding:10px 0; border-bottom:1px solid var(--border); font-size:0.86rem; }}
    .cal-date {{ color:var(--gold); background:var(--gold-bg); padding:2px 8px; border-radius:6px; font-weight:600; font-size:0.78rem; }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="brand">
        <div class="brand-row">
          <h1>Mali Gündem</h1>
          <span class="brand-date">{bugun} • 09:00</span>
        </div>
        <p>Mali Müşavirler İçin Günlük Mevzuat, Vergi, SGK & Sosyal Medya Özeti</p>
      </div>
    </header>
    <div class="layout">
      <div class="cards">{''.join(cards_html)}</div>
      <aside class="sidebar">
        <h2>📆 Yaklaşan Son Günler</h2>
        <div class="cal-item"><span>e-Defter Berat (Gelir V.)</span><span class="cal-date">10 Ara</span></div>
        <div class="cal-item"><span>e-Defter Berat (Diğer)</span><span class="cal-date">14 Ara</span></div>
        <div class="cal-item"><span>KDV-2 Beyannamesi</span><span class="cal-date">25 Ara</span></div>
        <div class="cal-item"><span>MUHSGK & KDV-1</span><span class="cal-date">28 Ara</span></div>
        <div class="cal-item"><span>SGK Prim & Defter Tasdiki</span><span class="cal-date">31 Ara</span></div>
      </aside>
    </div>
  </div>
</body>
</html>"""


def main():
    tr_tz = datetime.timezone(datetime.timedelta(hours=3))
    bugun = datetime.datetime.now(tr_tz).strftime("%d.%m.%Y")

    cards = []
    for label, url, cls in RSS_SOURCES:
        cards.extend(parse_rss(label, url, cls, limit=2))
    cards.extend(parse_apify_social())

    if not cards:
        cards.append({
            "cat": "Bilgi", "cls": "rg", "title": "Bugün yeni gelişme bulunamadı",
            "summary": "Kaynaklardan yeni başlık çekilemedi.", "impact": "Takvimdeki son günleri kontrol edebilirsiniz.",
            "url": "https://www.resmigazete.gov.tr", "source": "resmigazete.gov.tr"
        })

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(build_html(bugun, cards))

    # Telefona kısa özet + web sayfası linki
    ozet = f"📊 Mali Gündem – {bugun}\n\n" + "\n".join(f"• {c['title']}" for c in cards[:6])
    ozet += "\n\n🌐 Detaylı Bülten & WhatsApp Paylaşım:\nhttps://enesflix01.github.io/AIhaber/"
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
