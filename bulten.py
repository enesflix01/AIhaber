import os
import datetime
import urllib.request
from google import genai
from google.genai import types

def main():
    api_key = os.environ["GEMINI_API_KEY"]
    topic = os.environ.get("NTFY_TOPIC", "mali-bulten-cbeaj6fypm")

    # Türkiye saati (UTC+3)
    tr_tz = datetime.timezone(datetime.timedelta(hours=3))
    bugun = datetime.datetime.now(tr_tz).strftime("%d.%m.%Y")

    prompt = f"""Bugünün tarihi: {bugun}.
Sen Türkiye'deki mali müşavirler için günlük haber bülteni hazırlayan bir asistansın.
Google Arama kullanarak SON 24 SAATTE yayımlanan, mali müşavirleri ilgilendiren gelişmeleri bul ve Türkçe kısa bir bülten hazırla.

KAYNAKLAR:
- Resmî Gazete (resmigazete.gov.tr): vergi, SGK, ticaret, çalışma hayatı ile ilgili karar/tebliğ/yönetmelik
- GİB (gib.gov.tr): duyurular, sirküler, e-Belge
- Hazine ve Maliye Bakanlığı (hmb.gov.tr)
- SGK (sgk.gov.tr), ÇSGB, İŞKUR: genelge, duyuru, prim/teşvik
- TÜRMOB, İSMMMO, KGK (kgk.gov.tr)
- Ticaret Bakanlığı, TCMB (reeskont/avans faizi, kur)
- Ekonomi/mali haber siteleri (Dünya, Ekonomim, MuhasebeTR, Verginet vb.)

BÖLÜMLER:
🔴 ÖNEMLİ / SON GÜN
📜 MEVZUAT (Resmî Gazete)
🧾 VERGİ / GİB
👷 SGK / ÇALIŞMA
📚 MUHASEBE / TÜRMOB / KGK
🏦 TİCARET / TCMB
📅 YAKLAŞAN SON GÜNLER (önümüzdeki 7 günün beyanname ve ödeme son günleri)

KURALLAR:
- Başlık: "📊 Mali Gündem – {bugun}"
- Toplam 8-12 madde, her madde en fazla 1-2 cümle.
- Her maddenin sonunda kısa kaynak adı/linki olsun.
- Tekrar, spekülasyon ve ilgisiz haber olmasın. Boş bölümleri atla.
- Hiç gelişme yoksa "Bugün kayda değer gelişme yok." yaz ve yine de yaklaşan son günleri listele.
- Toplam metin 3500 karakteri geçmesin.
"""

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )

    bulten = (response.text or "").strip()
    if not bulten:
        bulten = f"📊 Mali Gündem – {bugun}\n\nBülten içeriği oluşturulamadı."

    # 3500 karakter sınırı
    if len(bulten) > 3500:
        bulten = bulten[:3490] + "\n..."

    req = urllib.request.Request(
        f"https://ntfy.sh/{topic}",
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
