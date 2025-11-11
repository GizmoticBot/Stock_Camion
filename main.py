from fastapi import FastAPI, UploadFile, File, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List
import sqlite3, os, csv, io, smtplib, schedule, threading, time
from email.mime.text import MIMEText
from datetime import datetime

# === CONFIG GLOBALE ===
BASE_DIR = "/var/www/gestion_stock"
DB_ADMIN = f"{BASE_DIR}/stock_admin.db"
STOCKS_DIR = f"{BASE_DIR}/stocks"
os.makedirs(STOCKS_DIR, exist_ok=True)

# === CONFIG EMAIL ===
SENDER_EMAIL = "stockavasprotection@gmail.com"
SENDER_PASS = "vmxv fnle zxgc qzrg"
RECEIVER_EMAIL = "stockavasprotection@gmail.com"
SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587

# === INITIALISATION DES BASES ===
def get_conn(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return sqlite3.connect(db_path)

def init_admin_db():
    with get_conn(DB_ADMIN) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            role TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mail_send_time TEXT DEFAULT '18:00'
        )""")
        c.commit()
init_admin_db()

def init_user_db(username):
    db_path = f"{STOCKS_DIR}/{username}.db"
    with get_conn(db_path) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS produits (
            marque TEXT NOT NULL,
            nom TEXT NOT NULL,
            quantite INTEGER NOT NULL
        )""")
        c.commit()
    return db_path

# === MODELES ===
class Produit(BaseModel):
    marque: str
    nom: str
    quantite: int

class User(BaseModel):
    username: str
    password: str
    role: str

# === APP ===
app = FastAPI(title="Gestion du Stock Camion — Multi Utilisateur")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# === EMAIL UNIQUE ===
def envoyer_alerte_stock_bas(produits):
    if not produits: return
    try:
        corps = "📦 Rapport des stocks bas du " + datetime.now().strftime("%d/%m/%Y") + "\n\n"
        for p in produits:
            corps += f"👤 {p['user']} — {p['marque']} | {p['nom']} ({p['quantite']})\n"
        corps += "\n— Système automatique Gestion du Stock Camion 🚚"

        msg = MIMEText(corps)
        msg["Subject"] = "📉 Rapport quotidien — Stocks bas"
        msg["From"] = SENDER_EMAIL
        msg["To"] = RECEIVER_EMAIL

        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.starttls()
            server.login(SENDER_EMAIL, SENDER_PASS)
            server.sendmail(SENDER_EMAIL, RECEIVER_EMAIL, msg.as_string())
        print("✅ Rapport envoyé avec succès.")
    except Exception as e:
        print(f"❌ Erreur envoi mail : {e}")

# === ROUTES UTILISATEURS ===
@app.get("/api/users")
def list_users():
    with get_conn(DB_ADMIN) as c:
        users = c.execute("SELECT username, role FROM users").fetchall()
    return [{"username": u, "role": r} for u, r in users]

@app.post("/api/users")
def create_user(user: User):
    with get_conn(DB_ADMIN) as c:
        c.execute("INSERT OR REPLACE INTO users (username,password,role) VALUES (?,?,?)",
                  (user.username, user.password, user.role))
        c.commit()
    init_user_db(user.username)
    return {"status": "user_saved"}

@app.delete("/api/users/{username}")
def delete_user(username: str):
    db_path = f"{STOCKS_DIR}/{username}.db"
    with get_conn(DB_ADMIN) as c:
        c.execute("DELETE FROM users WHERE username=?", (username,))
        c.commit()
    if os.path.exists(db_path): os.remove(db_path)
    return {"status": "user_deleted"}

@app.get("/api/users/role/{username}")
def get_role(username: str):
    with get_conn(DB_ADMIN) as c:
        row = c.execute("SELECT role FROM users WHERE username=?", (username,)).fetchone()
    if not row: raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    return {"role": row[0]}

# === ROUTES PRODUITS ===
@app.get("/api/produits")
def get_produits(user: str = Query(...)):
    db_path = f"{STOCKS_DIR}/{user}.db"
    if not os.path.exists(db_path): raise HTTPException(404)
    with get_conn(db_path) as c:
        rows = c.execute("SELECT marque,nom,quantite FROM produits").fetchall()
    return [{"marque": m,"nom":n,"quantite":q} for m,n,q in rows]

@app.post("/api/produits")
def add_or_update_produit(p: Produit, user: str = Query(...)):
    db_path = init_user_db(user)
    with get_conn(db_path) as c:
        c.execute("INSERT OR REPLACE INTO produits (marque,nom,quantite) VALUES (?,?,?)",
                  (p.marque,p.nom,p.quantite))
        c.commit()
    sync_user_stocks()
    return {"status": "ok"}

# === SYNCHRO ADMIN ===
def sync_user_stocks():
    import glob
    try:
        conn_admin = sqlite3.connect(DB_ADMIN)
        conn_admin.execute("""CREATE TABLE IF NOT EXISTS produits_global (
            username TEXT, marque TEXT, nom TEXT, quantite INTEGER,
            PRIMARY KEY(username,marque,nom)
        )""")
        conn_admin.execute("DELETE FROM produits_global")
        for db in glob.glob(f"{STOCKS_DIR}/*.db"):
            username = os.path.basename(db).replace(".db","")
            with sqlite3.connect(db) as c:
                rows = c.execute("SELECT marque,nom,quantite FROM produits").fetchall()
                for m,n,q in rows:
                    conn_admin.execute("INSERT OR REPLACE INTO produits_global VALUES (?,?,?,?)",
                                       (username,m,n,q))
        conn_admin.commit(); conn_admin.close()
        print("✅ Synchronisation effectuée.")
    except Exception as e:
        print(f"❌ Erreur synchro : {e}")

@app.post("/api/admin/sync")
def trigger_sync():
    sync_user_stocks()
    return {"status":"sync_done"}

@app.get("/api/admin/produits_global")
def produits_global(user: str = None):
    with sqlite3.connect(DB_ADMIN) as c:
        if user:
            rows = c.execute("SELECT username,marque,nom,quantite FROM produits_global WHERE username=?",(user,)).fetchall()
        else:
            rows = c.execute("SELECT username,marque,nom,quantite FROM produits_global").fetchall()
    return [{"user":u,"marque":m,"nom":n,"quantite":q} for u,m,n,q in rows]

@app.get("/api/admin/utilisateurs_stocks")
def users_with_stocks():
    import glob
    dbs = glob.glob(f"{STOCKS_DIR}/*.db")
    users = [os.path.basename(d).replace(".db","") for d in dbs]
    return {"users":users}

# === RAPPORT MANUEL ===
@app.get("/api/admin/send_daily_alerts")
def send_daily_alerts():
    with sqlite3.connect(DB_ADMIN) as c:
        produits = c.execute("SELECT username,marque,nom,quantite FROM produits_global WHERE quantite<3").fetchall()
    if not produits:
        return {"message":"Aucune alerte à envoyer aujourd’hui."}
    produits_list = [{"user":u,"marque":m,"nom":n,"quantite":q} for u,m,n,q in produits]
    envoyer_alerte_stock_bas(produits_list)
    return {"message":f"{len(produits_list)} articles envoyés par mail."}

# === PLANIFICATION AUTOMATIQUE ===
def envoyer_rapport_quotidien():
    print("🕓 Exécution du rapport automatique…")
    with sqlite3.connect(DB_ADMIN) as c:
        produits = c.execute("SELECT username,marque,nom,quantite FROM produits_global WHERE quantite<3").fetchall()
    if produits:
        envoyer_alerte_stock_bas([{"user":u,"marque":m,"nom":n,"quantite":q} for u,m,n,q in produits])
    else:
        print("ℹ️ Aucun stock bas aujourd'hui.")

def lancer_planification():
    def boucle():
        while True:
            schedule.run_pending()
            time.sleep(60)
    threading.Thread(target=boucle, daemon=True).start()

def planifier_envoi():
    with sqlite3.connect(DB_ADMIN) as c:
        res = c.execute("SELECT mail_send_time FROM settings LIMIT 1").fetchone()
        heure = res[0] if res else "18:00"
    schedule.clear()
    schedule.every().day.at(heure).do(envoyer_rapport_quotidien)
    print(f"📅 Rapport quotidien planifié à {heure}")

@app.on_event("startup")
def startup():
    sync_user_stocks()
    planifier_envoi()
    lancer_planification()
    print("⚙️ Service planification démarré")

# === PARAMETRES EMAIL ===
@app.get("/api/admin/mail_time")
def get_mail_time():
    with sqlite3.connect(DB_ADMIN) as c:
        res = c.execute("SELECT mail_send_time FROM settings LIMIT 1").fetchone()
    return {"time": res[0] if res else "18:00"}

@app.post("/api/admin/mail_time")
def set_mail_time(time_str: str):
    with sqlite3.connect(DB_ADMIN) as c:
        c.execute("DELETE FROM settings")
        c.execute("INSERT INTO settings (mail_send_time) VALUES (?)", (time_str,))
        c.commit()
    planifier_envoi()
    return {"status":"ok","time":time_str}

# === ⚙️ ROUTES ADMIN : Gestion des paramètres (heure d'envoi) ===
import json

SETTINGS_FILE = f"{BASE_DIR}/settings.json"

# 🔧 Fonction utilitaire pour charger les paramètres
def load_settings():
    if not os.path.exists(SETTINGS_FILE):
        return {"heure_envoi": "18:00"}
    with open(SETTINGS_FILE, "r") as f:
        return json.load(f)

# 🔧 Fonction utilitaire pour enregistrer les paramètres
def save_settings(data: dict):
    with open(SETTINGS_FILE, "w") as f:
        json.dump(data, f, indent=2)

@app.get("/api/admin/settings")
def get_settings():
    """Retourne les paramètres actuels du système (heure d'envoi des mails)."""
    try:
        settings = load_settings()
        return settings
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur lecture paramètres : {e}")

@app.post("/api/admin/settings")
def update_settings(payload: dict):
    """Met à jour les paramètres et les sauvegarde dans settings.json"""
    try:
        current = load_settings()
        current.update(payload)
        save_settings(current)
        print(f"🕒 Nouvelle heure d'envoi configurée : {current.get('heure_envoi')}")
        return {"status": "ok", "message": "Paramètres mis à jour avec succès"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur sauvegarde paramètres : {e}")

