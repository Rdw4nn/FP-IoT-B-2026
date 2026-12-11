"""Simulator ESP32 untuk tes dashboard TANPA alat.
Data PALSU - jangan masuk dataset final! Hapus enose.db sebelum pengambilan data asli.

  python simulate.py live pertalite          # kirim terus 1 data/detik
  python simulate.py auto --dur 10           # otomatis: start sesi -> kirim -> stop (semua kondisi)
"""
import argparse, time, random, requests

URL = "http://localhost:8000"
PROFILE = {  # rata-rata voltase palsu per sensor (MQ2,MQ6,MQ4,MQ3,MQ5,MQ8)
    "pertalite":         [1.2, 1.0, 0.9, 1.5, 0.8, 0.7],
    "pertalite_kerosin": [1.8, 1.6, 1.1, 1.4, 1.3, 0.9],
    "pertalite_etanol":  [1.3, 1.1, 0.9, 2.6, 0.9, 1.4],
}
def send(label, drift=0.0):
    v = [m + drift + random.gauss(0, 0.06) for m in PROFILE[label]]
    r = requests.post(f"{URL}/api/readings", json=dict(device_id="esp32-sim", **{f"s{i+1}": round(x, 4) for i, x in enumerate(v)}))
    return r.json()

ap = argparse.ArgumentParser()
ap.add_argument("mode", choices=["live", "auto"])
ap.add_argument("label", nargs="?", default="pertalite")
ap.add_argument("--dur", type=int, default=10, help="detik sampling per sesi (auto)")
ap.add_argument("--reps", type=int, default=5)
a = ap.parse_args()

if a.mode == "live":
    while True:
        print(send(a.label)); time.sleep(1)
else:
    for label in PROFILE:
        for waktu in ["pagi", "siang", "sore"][:2]:
            for rep in range(a.reps):
                requests.post(f"{URL}/api/sessions/start", json=dict(label=label, waktu=waktu, ruangan="A")).raise_for_status()
                drift = random.gauss(0, 0.05)
                for _ in range(a.dur):
                    send(label, drift); time.sleep(0.05)
                requests.post(f"{URL}/api/sessions/stop")
        print("selesai", label)
