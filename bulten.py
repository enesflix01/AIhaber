import os
import re
import datetime
import urllib.request
import xml.etree.ElementTree as ET
from html import unescape

TOPIC = os.environ.get("NTFY_TOPIC", "mali-bulten-cbeaj6fypm")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; MaliBultenBot/1.0)"}

# RSS / Atom beslemeleri (ücretsiz ve API'siz)
RSS_SOURCES = [
    ("MuhasebeTR", "https://www.muhasebetr.com/rss/"),
    ("Alomaliye", "https://www.alomaliye.com/feed/"),
    ("MuhasebeNews", "https://www.muhasebenews.com/feed/"),
    ("VergiNet", "https://www.verginet.net/rss.aspx"),
    ("Lebib Yalkın", "https://www.lebibyalkin.com.tr/rss"),
]

# HTML başlık taraması (RSS yoksa veya ek kontrol için)
HTML_SOURCES = [
    ("Resmî Gazete", "https://www.resmigazete.gov.tr/"),
    ("TÜRMOB", "https://www.turmob.org.tr/Haberler"),
    ("GİB", "https://www.gib.gov.tr/duyurular"),
    ("SGK", "https://www.sgk.gov.tr/Duyuru"),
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


def parse_rss(name, url, limit=3):
    items = []
    try:
        xml_text = fetch(url)
        root = ET.fromstring(xml_text)
        for item in root.findall(".//item")[:limit]:
            title = unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            if title and link:
                items.append(f"• {title} ({link})")
    except Exception as e:
        print(f"[RSS Hata] {name}: {e}")
    return items


def parse_resmi_gazete(limit=4):
    items = []
    try:
        html = fetch("https://www.resmigazete.gov.tr/")
        # fihrist-item veya benzeri başlık linklerini yakala
        matches = re.findall(r'<a[^>]+href="([^"]+)"[^>]*>([^<]{15,180})</a>', html)
        keywords = ("vergi", "sgk", "sosyal güvenlik", "tebliğ", "karar", "yönetmelik", "ticaret", "hazine", "maliye", "gümrük", "çalışma")
        seen = set()
        for href, text in matches:
            clean = unescape(re.sub(r"\s+", " ", text)).strip()
            low = clean.lower()
            if any(k in low for k in keywords) and clean not in seen:
                seen.add(clean)
                full_url = href if href.startswith("http") else f"https://www.resmigazete.gov.tr/{href.lstrip('/')}"
                items.append(f"• {clean} ({full_url})")
                if len(items) >= limit:
                    break
    except Exception as e:
        print(f"[RG Hata]: {e}")
    return items


def main():
    tr_tz = datetime.timezone(datetime.timedelta(hours=3))
    bugun = datetime.datetime.now(tr_tz).strftime("%d.%m.%Y")

    lines = [f"📊 Mali Gündem – {bugun}", ""]

    rg = parse_resmi_gazete()
    if rg:
        lines.append("📜 RESMÎ GAZETE")
        lines.extend(rg)
        lines.append("")

    for name, url in RSS_SOURCES:
        rss_items = parse_rss(name, url, limit=2)
        if rss_items:
            lines.append(f"📰 {name.upper()}")
            lines.extend(rss_items)
            lines.append("")

    if len(lines) <= 2:
        lines.append("Bugün kaynaklardan otomatik başlık çekilemedi; lütfen siteleri kontrol edin.")

    bulten = "\n".join(lines).strip()
    if len(bulten) > 3500:
        bulten = bulten[:3490] + "\n..."

    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=bulten.encode("utf-8"),
        headers={
            "Title": f"Mali Gundem - {bugun}",
            "Tags": "chart_with_upwards_trend",
            "Markdown": "yes",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        print("ntfy yanıt kodu:", resp.status)


if __name__ == "__main__":
    main()
