import os
import re
import html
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
    ("Vergi / MuhasebeTR", "https://www.muhasebetr.com/rss/", "gib", 4),
    ("Muhasebe & SGK / MuhasebeNews", "https://www.muhasebenews.com/feed/", "sgk", 5),
    ("Vergi & Mevzuat / VergiNet", "https://www.verginet.net/rss.aspx", "gib", 4),
    ("SMMM Bilgi Formu", "https://www.smmmbilgiformu.com/feed/", "sgk", 3),
]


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


def clean_text(raw):
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", txt).strip()


def smart_impact(title, summary):
    low = (title + " " + summary).lower()
    if any(k in low for k in ("tebliğ", "resmi gazete", "resmî gazete", "kanun", "karar")):
        return "Yeni mevzuat/tebliğ değişikliği; ilgili mükellef sözleşme ve beyan süreçlerinizi gözden geçirin."
    if any(k in low for k in ("sgk", "prim", "işveren", "asgari", "emekli", "bordro", "muhsgk")):
        return "Bordro, SGK teşvikleri ve prim tahakkukları açısından personel/müşteri bilgilendirmesi yapın."
    if any(k in low for k in ("kdv", "vergi", "beyanname", "e-defter", "e-fatura", "gib", "tecil")):
        return "Vergi takvimi ve e-Belge/beyanname uyumu için mükellef kayıtlarını kontrol edin."
    return "Mesleki uygulama ve danışmanlık süreçlerinizde güncel referans olarak not alın."


def parse_rss(cat_label, url, cat_cls, limit=4):
    items = []
    try:
        raw_xml = fetch(url).lstrip()
        try:
            root = ET.fromstring(raw_xml)
            entries = [
                (item.findtext("title"), item.findtext("link"), item.findtext("description"))
                for item in root.findall(".//item")[:limit]
            ]
        except ET.ParseError:
            entries = re.findall(
                r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>(?:.*?<description>(.*?)</description>)?.*?</item>",
                raw_xml, re.S
            )[:limit]

        for t_raw, l_raw, d_raw in entries:
            title = clean_text(t_raw)
            link = clean_text(l_raw)
            desc = clean_text(d_raw or "")
            if not desc or len(desc) < 30:
                desc = f"{title} hakkında yayımlanan güncel düzenleme ve uygulama detayları."
            summary = (desc[:240] + "...") if len(desc) > 240 else desc
            if title and link:
                items.append({
                    "cat": cat_label, "cls": cat_cls, "title": title,
                    "summary": summary, "impact": smart_impact(title, summary),
                    "url": link, "source": urllib.parse.urlparse(link).netloc.replace("www.", "")
                })
    except Exception as e:
        print(f"[RSS Hata] {cat_label}: {e}")
    return items


def parse_resmi_gazete(limit=4):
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
        seen = set()
        for href, text in matches:
            clean = clean_text(text)
            low = clean.lower()
            if any(k in low for k in keywords) and clean not in seen:
                seen.add(clean)
                full_url = href if href.startswith("http") else f"https://www.resmigazete.gov.tr/{href.lstrip('/')}"
                items.append({
                    "cat": "Resmî Gazete", "cls": "rg", "title": clean,
                    "summary": f"Bugünkü Resmî Gazete'de yayımlanan '{clean}' başlıklı düzenleme.",
                    "impact": smart_impact(clean, ""),
                    "url": full_url, "source": "resmigazete.gov.tr"
                })
                if len(items) >= limit:
                    break
    except Exception as e:
        print(f"[RG Hata]: {e}")
    return items


def parse_apify_social():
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
            cap = (p.get("caption") or "").strip()
            if cap:
                items.append({
                    "cat": "Sosyal Medya / IG", "cls": "soc",
                    "title": cap.splitlines()[0][:95],
                    "summary": (cap[:220] + "...") if len(cap) > 220 else cap,
                    "impact": "Meslektaş topluluklarında öne çıkan güncel paylaşım.",
                    "url": p.get("url") or "https://www.instagram.com", "source": "instagram.com"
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
            txt = (p.get("text") or "").strip()
            if txt:
                items.append({
                    "cat": "Sosyal Medya / FB", "cls": "soc",
                    "title": txt.splitlines()[0][:95],
                    "summary": (txt[:220] + "...") if len(txt) > 220 else txt,
                    "impact": "Facebook muhasebe grubundaki güncel soru ve tartışma.",
                    "url": p.get("url") or "https://www.facebook.com/groups/324115140959540/", "source": "facebook.com"
                })
    except Exception as e:
        print(f"[Apify FB Hata]: {e}")
    return items


def build_html(bugun, cards):
    rg_count = sum(1 for c in cards if c["cls"] == "rg")
    cards_html = []
    for idx, c in enumerate(cards):
        feat = " featured" if idx == 0 else ""
        wp_text = urllib.parse.quote(f"📊 Mali Gündem ({bugun})\n*{c['title']}*\n{c['summary']}\nPratik Etki: {c['impact']}\n{c['url']}")
        cards_html.append(f"""
        <article class="card{feat}" data-cat="{c['cls']}">
          <div>
            <div class="card-top">
              <span class="cat {c['cls']}">{html.escape(c['cat'])}</span>
              <span class="src-badge">{html.escape(c['source'])}</span>
            </div>
            <h3>{html.escape(c['title'])}</h3>
            <p>{html.escape(c['summary'])}</p>
            <div class="impact"><strong>Pratik Etki:</strong> {html.escape(c['impact'])}</div>
          </div>
          <div class="card-footer">
            <a class="src-link" href="{html.escape(c['url'])}" target="_blank">Kaynağa Git →</a>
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
    :root {{ --bg:#f4f6f9; --surface:#ffffff; --soft:#f8fafc; --border:#e2e8f0; --text:#0f172a; --muted:#475569; --gold:#b45309; --gold-bg:#fef3c7; --emerald:#047857; --emerald-bg:#d1fae5; --blue:#1d4ed8; --blue-bg:#dbeafe; --purple:#6d28d9; --purple-bg:#ede9fe; --wp:#16a34a; }}
    * {{ box-sizing:border-box; margin:0; padding:0; }}
    body {{ font-family:'Inter',sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }}
    .container {{ max-width:1200px; margin:0 auto; padding:28px 20px 60px; }}
    header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; border-bottom:1px solid var(--border); padding-bottom:18px; margin-bottom:20px; gap:14px; }}
    .brand-row {{ display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; }}
    h1 {{ font-family:'Playfair Display',serif; font-size:2.2rem; letter-spacing:-0.02em; }}
    .brand-date {{ background:#0f172a; color:#fff; font-size:0.84rem; font-weight:600; padding:4px 13px; border-radius:999px; }}
    .brand p {{ color:var(--muted); font-size:0.92rem; margin-top:4px; }}
    .kpi-bar {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:20px; }}
    .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:12px; padding:12px 16px; }}
    .kpi-label {{ font-size:0.75rem; color:var(--muted); text-transform:uppercase; font-weight:600; }}
    .kpi-val {{ font-size:1.25rem; font-weight:700; margin-top:2px; }}
    .toolbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:22px; }}
    .filters {{ display:flex; flex-wrap:wrap; gap:8px; }}
    .filter-btn {{ background:var(--surface); border:1px solid var(--border); color:var(--muted); padding:7px 14px; border-radius:999px; font-size:0.84rem; font-weight:500; cursor:pointer; transition:0.2s; }}
    .filter-btn.active, .filter-btn:hover {{ background:#0f172a; color:#fff; border-color:#0f172a; }}
    .search-box {{ padding:8px 14px; border:1px solid var(--border); border-radius:999px; font-size:0.85rem; min-width:240px; outline:none; background:var(--surface); }}
    .layout {{ display:grid; grid-template-columns:2.2fr 1fr; gap:22px; }}
    @media (max-width:900px) {{ .layout {{ grid-template-columns:1fr; }} }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(310px,1fr)); gap:16px; }}
    .card {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:20px; box-shadow:0 2px 10px rgba(15,23,42,.04); display:flex; flex-direction:column; justify-content:space-between; transition:transform .2s, box-shadow .2s; }}
    .card:hover {{ transform:translateY(-2px); box-shadow:0 8px 24px rgba(15,23,42,.08); }}
    .card.featured {{ grid-column:1 / -1; border-left:4px solid var(--emerald); }}
    .card-top {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px; }}
    .cat {{ font-size:0.73rem; font-weight:600; text-transform:uppercase; padding:3px 10px; border-radius:999px; }}
    .cat.rg {{ color:var(--emerald); background:var(--emerald-bg); }}
    .cat.gib {{ color:var(--blue); background:var(--blue-bg); }}
    .cat.sgk {{ color:var(--gold); background:var(--gold-bg); }}
    .cat.soc {{ color:var(--purple); background:var(--purple-bg); }}
    .src-badge {{ font-size:0.75rem; color:var(--muted); }}
    .card h3 {{ font-size:1.05rem; margin-bottom:8px; line-height:1.4; }}
    .card p {{ font-size:0.88rem; color:var(--muted); margin-bottom:12px; }}
    .impact {{ background:var(--soft); border:1px solid var(--border); border-radius:10px; padding:10px 12px; font-size:0.82rem; margin-bottom:14px; }}
    .card-footer {{ display:flex; justify-content:space-between; align-items:center; gap:10px; padding-top:10px; border-top:1px solid var(--border); }}
    .src-link {{ color:#1d4ed8; font-size:0.82rem; text-decoration:none; font-weight:600; }}
    .wp-btn {{ background:#ecfdf5; color:var(--wp); border:1px solid #bbf7d0; padding:5px 11px; border-radius:8px; font-size:0.78rem; font-weight:600; text-decoration:none; }}
    .wp-btn:hover {{ background:var(--wp); color:#fff; }}
    .sidebar {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:20px; height:fit-content; position:sticky; top:20px; }}
    .sidebar h2 {{ font-size:1rem; margin-bottom:12px; }}
    .cal-item {{ display:flex; justify-content:space-between; padding:10px 0; border-bottom:1px solid var(--border); font-size:0.85rem; }}
    .cal-item:last-child {{ border-bottom:none; }}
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

    <div class="kpi-bar">
      <div class="kpi"><div class="kpi-label">Bugünkü Haber</div><div class="kpi-val">{len(cards)} Başlık</div></div>
      <div class="kpi"><div class="kpi-label">Resmî Gazete</div><div class="kpi-val">{rg_count} Düzenleme</div></div>
      <div class="kpi"><div class="kpi-label">Yaklaşan İlk Son Gün</div><div class="kpi-val">10 Ara (e-Defter)</div></div>
    </div>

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

    <div class="layout">
      <div class="cards" id="cardsGrid">{''.join(cards_html)}</div>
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
  <script>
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
  </script>
</body>
</html>"""


def main():
    tr_tz = datetime.timezone(datetime.timedelta(hours=3))
    bugun = datetime.datetime.now(tr_tz).strftime("%d.%m.%Y")

    cards = parse_resmi_gazete(limit=4)
    for label, url, cls, lim in RSS_SOURCES:
        cards.extend(parse_rss(label, url, cls, limit=lim))
    cards.extend(parse_apify_social())

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(build_html(bugun, cards))
    print(f"Toplam {len(cards)} haber ile index.html üretildi.")

    ozet = f"📊 Mali Gündem – {bugun} ({len(cards)} haber)\n\n" + "\n".join(f"• {c['title']}" for c in cards[:6])
    ozet += "\n\n🌐 Tam Bülten & WhatsApp Paylaşım:\nhttps://enesflix01.github.io/AIhaber/"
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
