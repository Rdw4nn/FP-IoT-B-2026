# E-Nose BBM - Software (dashboard + database)

| No  | Nama                           | NRP        |
| --- | ------------------------------ | ---------- |
| 1   | Revalinda Bunga Nayla Laksono  | 5027251011 |
| 2   | Muhammad Ridwan                | 5027251113 |
| 3   | Rheza Pramudita Adi Putra      | 5027251090 |
| 4   | A. Algifari Rantiga Isdar      | 5027251112 |
| 5   | Achmad Rifqy Aqila             | 5027251102 |
| 6   | Nayla Aisha Hanifa             | 5027251075 |
| 7   | Helen Audya Yuniarini          | 5027251069 |

## Jalankan
    pip install -r requirements.txt
    uvicorn app:app --host 0.0.0.0 --port 8000
Dashboard: http://localhost:8000 . ESP32 kirim ke http://IP-LAPTOP:8000/api/readings
(laptop dan ESP32 harus satu WiFi; izinkan port 8000 di firewall Windows).

## Alur ambil data
1. Pilih sampel/waktu/ruangan di dashboard, klik **Mulai** (nomor ulangan otomatis).
2. Alat masuk fase sampling (60 dtk), kirim 1 data/detik. Hanya data saat sesi aktif yang disimpan.
3. Klik **Stop**. Purging tidak dikirim. Ulangi >= 5x per kondisi.
4. **Ekspor CSV** untuk dataset final. **Latih model** untuk klasifikasi live.

## API payload ESP32 (POST /api/readings, JSON)
{"device_id":"esp32-enose","s1":..,"s2":..,"s3":..,"s4":..,"s5":..,"s6":..}   (voltase V dari ADS1115)
s1=MQ2, s2=MQ6, s3=MQ4, s4=MQ3, s5=MQ5, s6=MQ8

## Tes tanpa alat
python simulate.py auto --dur 10   # DATA PALSU, hapus enose.db sebelum ambil data asli
