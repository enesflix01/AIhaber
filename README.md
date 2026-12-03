# Günlük Mali Müşavir Bülteni (GitHub Actions)

Bu proje, PC'niz kapalı olsa bile her sabah **09:00'da (Türkiye saati)** otomatik çalışarak mali müşavirleri ilgilendiren haberleri özetler ve telefonunuza **ntfy** bildirimi gönderir.

## Kurulum Adımları (5 Dakika)

### 1. Gemini API Anahtarı Alın (Ücretsiz)
1. [Google AI Studio](https://aistudio.google.com/apikey) adresine gidin.
2. **Create API key** butonuna tıklayıp anahtarı kopyalayın.

### 2. GitHub Deposu Oluşturun ve Dosyaları Yükleyin
1. [GitHub](https://github.com/new) üzerinden yeni bir **Private (Gizli)** repo oluşturun (ör. `mali-bulten`).
2. Bu klasördeki tüm dosyaları (`.github/workflows/gunluk-bulten.yml` ve `bulten.py` dahil) repoya yükleyin.
   - *Not:* `.github` gizli klasördür; web arayüzünden yüklerken görünmezse git ile pushlayın veya GitHub'da **Add file → Create new file** ile `.github/workflows/gunluk-bulten.yml` yolunu yazarak oluşturun.

### 3. API Anahtarını GitHub'a Ekleyin
1. GitHub reponuzda **Settings → Secrets and variables → Actions** yolunu izleyin.
2. **New repository secret** butonuna tıklayın.
3. Name: `GEMINI_API_KEY`
4. Secret: Kopyaladığınız Gemini API anahtarını yapıştırıp **Add secret** deyin.

### 4. Test Edin
1. Reponuzda **Actions** sekmesine girin.
2. Sol taraftan **Günlük Mali Müşavir Bülteni** iş akışını seçin.
3. **Run workflow** butonuna basın.
4. 15-20 saniye içinde telefonunuzdaki **ntfy** (`mali-bulten-cbeaj6fypm`) uygulamasına bülten gelecektir.
