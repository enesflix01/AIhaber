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
