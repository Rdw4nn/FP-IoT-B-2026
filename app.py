"""E-Nose BBM - backend (FastAPI + SQLite).

Jalankan:  uvicorn app:app --host 0.0.0.0 --port 8000
Dashboard: http://localhost:8000
ESP32 kirim data ke: http://<IP-LAPTOP>:8000/api/readings
"""
import csv
import io
import json
import sqlite3
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import GroupShuffleSplit

BASE = Path(__file__).parent
DB_PATH = BASE / "enose.db"
MODEL_PATH = BASE / "model.joblib"

# Urutan slot -> sensor (sesuai rakitan tim)
SENSORS = ["MQ2", "MQ6", "MQ4", "MQ3", "MQ5", "MQ8"]
COLS = ["s1", "s2", "s3", "s4", "s5", "s6"]
LABELS = ["pertalite", "pertalite_kerosin", "pertalite_etanol"]
WAKTU = ["pagi", "siang", "sore"]
MIN_REPEAT = 5      # minimal ulangan per kondisi
MIN_ROWS = 200      # minimal total data

app = FastAPI(title="E-Nose BBM")

# ---------------------------------------------------------------- database
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                waktu TEXT NOT NULL,
                ruangan TEXT NOT NULL,
                ulangan INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                catatan TEXT
            );
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                device_id TEXT,
                ts TEXT NOT NULL,
                s1 REAL, s2 REAL, s3 REAL, s4 REAL, s5 REAL, s6 REAL
            );
            CREATE INDEX IF NOT EXISTS idx_readings_session ON readings(session_id);
            CREATE TABLE IF NOT EXISTS blindtests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kode TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                n_samples INTEGER NOT NULL,
                prediksi TEXT NOT NULL,
                confidence REAL NOT NULL,
                proba_json TEXT NOT NULL,
                actual_label TEXT
            );
            """
        )


init_db()

# buffer live di memori (tidak disimpan ke DB kecuali ada sesi aktif)
live = deque(maxlen=600)
state = {"last_seen": 0.0, "device_id": None, "fan_on": False}
blindtest = {"active": False, "kode": None, "started_at": None, "samples": []}
model_bundle = joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None


def active_session(con) -> Optional[sqlite3.Row]:
    return con.execute(
        "SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()


# ---------------------------------------------------------------- ESP32 endpoint
class Reading(BaseModel):
    device_id: str = "esp32-enose"
    s1: float
    s2: float
    s3: float
    s4: float
    s5: float
    s6: float
    ts: Optional[str] = None  # opsional; default = waktu server


@app.post("/api/readings")
def post_reading(r: Reading):
    """Dipanggil ESP32 tiap detik selama fase SAMPLING.
    Disimpan ke DB hanya jika ada sesi aktif (dimulai dari dashboard)."""
    ts = r.ts or datetime.now().isoformat(timespec="milliseconds")
    vals = [r.s1, r.s2, r.s3, r.s4, r.s5, r.s6]
    state["last_seen"] = time.time()
    state["device_id"] = r.device_id
    row_dict = {"ts": ts, **dict(zip(COLS, vals))}
    live.append(row_dict)
    if blindtest["active"]:
        blindtest["samples"].append(row_dict)
    saved = False
    with db() as con:
        sess = active_session(con)
        if sess:
            con.execute(
                "INSERT INTO readings(session_id,device_id,ts,s1,s2,s3,s4,s5,s6) VALUES (?,?,?,?,?,?,?,?,?)",
                (sess["id"], r.device_id, ts, *vals),
            )
            saved = True
    # 'fan' ikut dikembalikan agar ESP32 bisa sinkron status kipas setiap detik
    return {"ok": True, "saved": saved, "session_active": saved, "fan": state["fan_on"]}


# ---------------------------------------------------------------- kontrol fan
class FanIn(BaseModel):
    on: bool


@app.get("/api/fan")
def get_fan():
    return {"fan_on": state["fan_on"]}


@app.post("/api/fan")
def set_fan(f: FanIn):
    state["fan_on"] = f.on
    return {"ok": True, "fan_on": state["fan_on"]}


# ---------------------------------------------------------------- sesi
class SessionIn(BaseModel):
    label: str
    waktu: str
    ruangan: str
    catatan: Optional[str] = None


@app.post("/api/sessions/start")
def start_session(s: SessionIn):
    if s.label not in LABELS:
        raise HTTPException(400, f"label harus salah satu dari {LABELS}")
    if s.waktu not in WAKTU:
        raise HTTPException(400, f"waktu harus salah satu dari {WAKTU}")
    ruangan = s.ruangan.strip().upper()
    if not ruangan:
        raise HTTPException(400, "ruangan wajib diisi")
    with db() as con:
        if active_session(con):
            raise HTTPException(409, "Masih ada sesi aktif, stop dulu.")
        n = con.execute(
            "SELECT COUNT(*) FROM sessions WHERE label=? AND waktu=? AND ruangan=?",
            (s.label, s.waktu, ruangan),
        ).fetchone()[0]
        cur = con.execute(
            "INSERT INTO sessions(label,waktu,ruangan,ulangan,started_at,catatan) VALUES (?,?,?,?,?,?)",
            (s.label, s.waktu, ruangan, n + 1, datetime.now().isoformat(timespec="seconds"), s.catatan),
        )
        return {"id": cur.lastrowid, "ulangan": n + 1}


@app.post("/api/sessions/stop")
def stop_session():
    with db() as con:
        sess = active_session(con)
        if not sess:
            raise HTTPException(409, "Tidak ada sesi aktif.")
        con.execute(
            "UPDATE sessions SET ended_at=? WHERE id=?",
            (datetime.now().isoformat(timespec="seconds"), sess["id"]),
        )
        return {"id": sess["id"]}


@app.delete("/api/sessions/{sid}")
def delete_session(sid: int):
    with db() as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("DELETE FROM readings WHERE session_id=?", (sid,))
        con.execute("DELETE FROM sessions WHERE id=?", (sid,))
    return {"ok": True}


@app.get("/api/sessions")
def list_sessions():
    with db() as con:
        rows = con.execute(
            """SELECT s.*, (SELECT COUNT(*) FROM readings r WHERE r.session_id=s.id) AS n_rows
               FROM sessions s ORDER BY s.id DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- data
@app.get("/api/status")
def status():
    with db() as con:
        sess = active_session(con)
        total = con.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
    online = (time.time() - state["last_seen"]) < 5
    return {
        "device_online": online,
        "device_id": state["device_id"],
        "fan_on": state["fan_on"],
        "active_session": dict(sess) if sess else None,
        "blindtest_active": blindtest["active"],
        "blindtest_kode": blindtest["kode"],
        "blindtest_samples": len(blindtest["samples"]),
        "total_rows": total,
        "min_rows": MIN_ROWS,
        "sensors": SENSORS,
        "labels": LABELS,
        "waktu": WAKTU,
        "model_ready": model_bundle is not None,
    }


@app.get("/api/live")
def get_live(n: int = 120):
    return list(live)[-n:]


@app.get("/api/readings")
def get_readings(
    limit: int = Query(50, le=1000),
    offset: int = 0,
    session_id: Optional[int] = None,
):
    q = """SELECT r.id, r.session_id, s.label, s.waktu, s.ruangan, s.ulangan,
                  r.ts, r.s1, r.s2, r.s3, r.s4, r.s5, r.s6
           FROM readings r JOIN sessions s ON s.id = r.session_id"""
    args = []
    if session_id:
        q += " WHERE r.session_id=?"
        args.append(session_id)
    q += " ORDER BY r.id DESC LIMIT ? OFFSET ?"
    args += [limit, offset]
    with db() as con:
        rows = con.execute(q, args).fetchall()
        total = con.execute(
            "SELECT COUNT(*) FROM readings" + (" WHERE session_id=?" if session_id else ""),
            [session_id] if session_id else [],
        ).fetchone()[0]
    return {"total": total, "rows": [dict(r) for r in rows]}


@app.get("/api/stats")
def stats():
    """Progres terhadap syarat dosen: >=200 data, tiap kondisi >=5 ulangan."""
    with db() as con:
        cond = con.execute(
            """SELECT label, waktu, ruangan, COUNT(*) AS n_sesi,
                      SUM((SELECT COUNT(*) FROM readings r WHERE r.session_id=s.id)) AS n_rows
               FROM sessions s WHERE ended_at IS NOT NULL
               GROUP BY label, waktu, ruangan ORDER BY label, waktu, ruangan"""
        ).fetchall()
        per_label = con.execute(
            """SELECT s.label, COUNT(*) AS n FROM readings r
               JOIN sessions s ON s.id=r.session_id GROUP BY s.label"""
        ).fetchall()
    return {
        "kondisi": [dict(c) | {"ok": c["n_sesi"] >= MIN_REPEAT} for c in cond],
        "per_label": {r["label"]: r["n"] for r in per_label},
        "min_repeat": MIN_REPEAT,
    }


@app.get("/api/export.csv")
def export_csv():
    with db() as con:
        rows = con.execute(
            """SELECT r.id, r.session_id, s.label, s.waktu, s.ruangan, s.ulangan, r.device_id, r.ts,
                      r.s1 AS MQ2, r.s2 AS MQ6, r.s3 AS MQ4, r.s4 AS MQ3, r.s5 AS MQ5, r.s6 AS MQ8
               FROM readings r JOIN sessions s ON s.id=r.session_id ORDER BY r.id"""
        ).fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "session_id", "label", "waktu", "ruangan", "ulangan", "device_id", "timestamp",
                "MQ2_V", "MQ6_V", "MQ4_V", "MQ3_V", "MQ5_V", "MQ8_V"])
    for r in rows:
        w.writerow(list(r))
    buf.seek(0)
    name = f"dataset_enose_{datetime.now():%Y%m%d_%H%M%S}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# ---------------------------------------------------------------- klasifikasi
@app.post("/api/model/train")
def train():
    """Latih RandomForest dari data di DB. Evaluasi dengan split PER SESI
    (bukan per baris) supaya akurasi tidak bocor/menggelembung."""
    global model_bundle
    with db() as con:
        df = pd.read_sql_query(
            """SELECT r.s1,r.s2,r.s3,r.s4,r.s5,r.s6, s.label, r.session_id
               FROM readings r JOIN sessions s ON s.id=r.session_id
               WHERE s.ended_at IS NOT NULL""",
            con,
        )
    if df.label.nunique() < 2:
        raise HTTPException(400, "Butuh minimal 2 kelas sampel di dataset.")
    X, y, g = df[COLS].values, df.label.values, df.session_id.values
    result = {"n_rows": len(df), "n_sessions": int(df.session_id.nunique())}
    if result["n_sessions"] >= 5:
        tr, te = next(GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42).split(X, y, g))
        m = RandomForestClassifier(n_estimators=200, random_state=42).fit(X[tr], y[tr])
        result["accuracy_holdout_per_sesi"] = round(float(accuracy_score(y[te], m.predict(X[te]))), 4)
        result["n_test_sessions"] = int(len(set(g[te])))
    else:
        result["accuracy_holdout_per_sesi"] = None
        result["note"] = "Sesi < 5, akurasi belum bisa dievaluasi."
    final = RandomForestClassifier(n_estimators=200, random_state=42).fit(X, y)
    model_bundle = {"model": final, "classes": list(final.classes_)}
    joblib.dump(model_bundle, MODEL_PATH)
    result["classes"] = model_bundle["classes"]
    return result


@app.get("/api/predict")
def predict(n: int = 10):
    """Prediksi dari n pembacaan live terakhir (rata-rata probabilitas)."""
    if model_bundle is None:
        raise HTTPException(409, "Model belum dilatih.")
    recent = list(live)[-n:]
    if not recent:
        raise HTTPException(409, "Belum ada data live.")
    X = np.array([[r[c] for c in COLS] for r in recent])
    proba = model_bundle["model"].predict_proba(X).mean(axis=0)
    classes = model_bundle["classes"]
    best = int(np.argmax(proba))
    return {
        "prediksi": classes[best],
        "confidence": round(float(proba[best]), 4),
        "proba": {c: round(float(p), 4) for c, p in zip(classes, proba)},
        "n": len(recent),
    }


# ---------------------------------------------------------------- uji blindtest
class BlindtestStartIn(BaseModel):
    kode: Optional[str] = None


class BlindtestVerifyIn(BaseModel):
    actual_label: Optional[str] = None


def _predict_samples(samples):
    X = np.array([[r[c] for c in COLS] for r in samples])
    proba = model_bundle["model"].predict_proba(X).mean(axis=0)
    classes = model_bundle["classes"]
    best = int(np.argmax(proba))
    return {
        "prediksi": classes[best],
        "confidence": round(float(proba[best]), 4),
        "proba": {c: round(float(p), 4) for c, p in zip(classes, proba)},
        "n_samples": len(samples),
    }


@app.post("/api/blindtest/start")
def start_blindtest(b: BlindtestStartIn):
    if model_bundle is None:
        raise HTTPException(409, "Latih model dulu sebelum mulai uji blindtest.")
    if blindtest["active"]:
        raise HTTPException(409, "Uji blindtest sedang berjalan.")
    with db() as con:
        cnt = con.execute("SELECT COUNT(*) FROM blindtests").fetchone()[0]
    kode = (b.kode or "").strip() or f"Uji-{cnt + 1}"
    blindtest["active"] = True
    blindtest["kode"] = kode
    blindtest["started_at"] = datetime.now().isoformat(timespec="seconds")
    blindtest["samples"] = []
    return {"ok": True, "kode": kode}


@app.post("/api/blindtest/stop")
def stop_blindtest():
    if not blindtest["active"]:
        raise HTTPException(409, "Tidak ada uji blindtest yang aktif.")
    samples = blindtest["samples"]
    kode = blindtest["kode"]
    started_at = blindtest["started_at"]
    blindtest["active"] = False
    blindtest["kode"] = None
    blindtest["started_at"] = None
    blindtest["samples"] = []
    if not samples:
        raise HTTPException(400, "Belum ada data sensor masuk selama blindtest.")
    res = _predict_samples(samples)
    ended_at = datetime.now().isoformat(timespec="seconds")
    with db() as con:
        cur = con.execute(
            """INSERT INTO blindtests(kode,started_at,ended_at,n_samples,prediksi,confidence,proba_json)
               VALUES (?,?,?,?,?,?,?)""",
            (kode, started_at, ended_at, res["n_samples"], res["prediksi"], res["confidence"], json.dumps(res["proba"])),
        )
        bid = cur.lastrowid
    return {"id": bid, "kode": kode, **res}


@app.post("/api/blindtest/{bid}/verify")
def verify_blindtest(bid: int, v: BlindtestVerifyIn):
    if v.actual_label and v.actual_label not in LABELS:
        raise HTTPException(400, f"actual_label harus salah satu dari {LABELS}")
    with db() as con:
        con.execute("UPDATE blindtests SET actual_label=? WHERE id=?", (v.actual_label, bid))
    return {"ok": True}


@app.delete("/api/blindtest/{bid}")
def delete_blindtest(bid: int):
    with db() as con:
        con.execute("DELETE FROM blindtests WHERE id=?", (bid,))
    return {"ok": True}


@app.get("/api/blindtest")
def get_blindtest():
    live_pred = None
    if blindtest["active"] and blindtest["samples"] and model_bundle is not None:
        live_pred = _predict_samples(blindtest["samples"])
    with db() as con:
        rows = con.execute("SELECT * FROM blindtests ORDER BY id DESC LIMIT 30").fetchall()
    history = []
    for r in rows:
        d = dict(r)
        d["proba"] = json.loads(d.pop("proba_json"))
        history.append(d)
    return {
        "active": blindtest["active"],
        "kode": blindtest["kode"],
        "n_samples": len(blindtest["samples"]),
        "live_pred": live_pred,
        "history": history,
    }


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")