"""Commerce rules. Every safety check lives here, never in a prompt."""
import hashlib, json, math, os, secrets, sqlite3, time
from datetime import datetime
from zoneinfo import ZoneInfo

def _load(n): return {x["id"]: x for x in json.load(open(f"data/{n}.json"))}
R, D = _load("restaurants"), _load("dishes")
MENU = {}
for d in D.values(): MENU.setdefault(d["restaurant_id"], []).append(d)

db = sqlite3.connect(os.getenv("DB_PATH", "twiggy.db"), check_same_thread=False, isolation_level=None)
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, token TEXT UNIQUE, email TEXT UNIQUE, pw TEXT, profile TEXT, cart TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS confirms(id TEXT PRIMARY KEY, user INT, cart TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, user INT, data TEXT, created REAL, cancelled INT DEFAULT 0);
""")
h = lambda s: hashlib.sha256(s.encode()).hexdigest()
scrypt = lambda pw, salt: hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def create_user(profile, email=None, password=None):
    token, pw = secrets.token_urlsafe(24), None
    pts = [(r["lat"], r["lng"]) for r in R.values() if r["city"] == profile["city"]]
    if not pts: raise ValueError("Unknown city")
    if profile.get("lat") is None or profile.get("lng") is None:  # default to the city centre
        profile["lat"], profile["lng"] = [sum(c) / len(pts) for c in zip(*pts)]
    if password:
        salt = secrets.token_bytes(16)
        pw = salt.hex() + ":" + scrypt(password, salt)
    try: db.execute("INSERT INTO users(token,email,pw,profile) VALUES(?,?,?,?)", (h(token), email, pw, json.dumps(profile)))
    except sqlite3.IntegrityError: raise ValueError("Email already registered")
    return token

def login(email, password):
    row = db.execute("SELECT id,pw FROM users WHERE email=?", (email,)).fetchone()
    if row:
        salt, want = row[1].split(":")
        if secrets.compare_digest(scrypt(password, bytes.fromhex(salt)), want):
            token = secrets.token_urlsafe(24)
            db.execute("UPDATE users SET token=? WHERE id=?", (h(token), row[0]))
            return token
    raise ValueError("Wrong email or password")

def user(token):
    row = db.execute("SELECT id,profile,cart FROM users WHERE token=?", (h(token),)).fetchone()
    return row and {"id": row[0], "p": json.loads(row[1]), "cart": json.loads(row[2])}

def unsafe(p, d):
    bad = set(p["allergens"]) & set(d["allergens"])
    if bad: return f"contains your allergen: {', '.join(sorted(bad))}"
    ok = {"veg": d["veg_type"] == "veg", "jain": d["veg_type"] == "veg" and d["jain_friendly"],
          "eggetarian": d["veg_type"] != "nonveg", "nonveg": True}[p["diet"]]
    if not ok: return f"breaks your {p['diet']} diet"

def is_open(r):
    if not r["is_open"]: return False
    if os.getenv("ENFORCE_HOURS", "1") == "0": return True
    a, b = r["open_hours"].split("-")
    now = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%H:%M")
    return a <= now < b if a < b else now >= a or now < b

def eta(p, r, prep):
    la, lo, lb, lp = map(math.radians, (p["lat"], p["lng"], r["lat"], r["lng"]))
    x = math.sin((lb-la)/2)**2 + math.cos(la)*math.cos(lb)*math.sin((lp-lo)/2)**2
    return prep + math.ceil(12742 * math.asin(math.sqrt(x)) / 20 * 60)  # 20 km/h

def deliverable(p, rid):
    r = R.get(rid)
    if not r or r["city"] != p["city"]: raise ValueError("Restaurant not available in your city")
    if not is_open(r): raise ValueError("Restaurant is closed")
    return r

def dish_view(p, r, d):
    return {k: d[k] for k in ("id","name","veg_type","spice_level","allergens","price","rating")} | {"eta_minutes": eta(p, r, d["prep_minutes"])}

def search(u, query="", cuisine="", max_price=None, min_rating=0, max_eta=None, min_spice=1):
    out, p = [], u["p"]
    for r in R.values():
        if r["city"] != p["city"] or not is_open(r) or r["rating"] < min_rating: continue
        if cuisine and cuisine.lower() != r["cuisine"].lower(): continue
        ds = [dish_view(p, r, d) for d in MENU[r["id"]] if not unsafe(p, d) and d["spice_level"] >= min_spice
              and query.lower() in d["name"].lower() and (max_price is None or d["price"] <= max_price)]
        ds = [d for d in ds if max_eta is None or d["eta_minutes"] <= max_eta]
        if ds: out.append({"id": r["id"], "name": r["name"], "cuisine": r["cuisine"], "rating": r["rating"],
                           "dishes": sorted(ds, key=lambda d: -d["rating"])[:5]})
    return sorted(out, key=lambda r: -r["rating"])[:8]

def save(u): db.execute("UPDATE users SET cart=? WHERE id=?", (json.dumps(u["cart"]), u["id"]))

def add(u, dish_id, qty):
    d = D.get(dish_id)
    if not d: raise ValueError("No such dish")
    n = u["cart"].get(dish_id, 0) + qty
    if n <= 0: u["cart"].pop(dish_id, None)
    else:
        deliverable(u["p"], d["restaurant_id"])
        if why := unsafe(u["p"], d): raise ValueError(f"Blocked: {d['name']} {why}")
        if any(D[i]["restaurant_id"] != d["restaurant_id"] for i in u["cart"]):
            raise ValueError("Cart has another restaurant. Remove those items (negative quantity) first.")
        if n > 50: raise ValueError("Maximum 50 of one dish")
        u["cart"][dish_id] = n
    save(u)

def cart(u):
    items = [{"dish_id": i, "name": D[i]["name"], "quantity": q, "price": D[i]["price"]} for i, q in u["cart"].items()]
    res = {"items": items, "total": sum(x["price"]*x["quantity"] for x in items), "restaurant": None, "eta_minutes": None}
    if items:
        r = R[D[items[0]["dish_id"]]["restaurant_id"]]
        res |= {"restaurant": r["name"], "eta_minutes": eta(u["p"], r, max(D[i]["prep_minutes"] for i in u["cart"]))}
    return res

def check(u):
    if not u["cart"]: raise ValueError("Cart is empty")
    for i in u["cart"]:
        deliverable(u["p"], D[i]["restaurant_id"])
        if why := unsafe(u["p"], D[i]): raise ValueError(f"Blocked: {D[i]['name']} {why}")

def preview(u, max_total=None, high_value_ok=False):
    check(u); c = cart(u)
    if max_total is not None and c["total"] > max_total: raise ValueError(f"Total ₹{c['total']} is above the limit ₹{max_total}")
    res = c | {"over_default_budget": c["total"] > u["p"]["budget"], "confirmation_id": None}
    if c["total"] > 2000 and not high_value_ok:
        return res | {"message": "Above ₹2,000: ask the user again, then preview with high_value_ok=true."}
    cid = secrets.token_urlsafe(12)
    db.execute("INSERT INTO confirms VALUES(?,?,?,?)", (cid, u["id"], json.dumps(u["cart"], sort_keys=True), time.time()+300))
    return res | {"confirmation_id": cid, "message": "Show this preview and wait for the user's yes. Valid 5 minutes."}

STEPS = [("PLACED",0),("ACCEPTED",30),("PREPARING",90),("OUT_FOR_DELIVERY",300),("DELIVERED",600)]  # demo seconds

def place(u, cid):
    check(u)
    cur = db.execute("DELETE FROM confirms WHERE id=? AND user=? AND cart=? AND expires>?",
                     (cid, u["id"], json.dumps(u["cart"], sort_keys=True), time.time()))
    if cur.rowcount != 1: raise ValueError("Invalid or expired confirmation id, or cart changed. Preview again.")
    oid = "O" + secrets.token_hex(6)
    db.execute("INSERT INTO orders(id,user,data,created) VALUES(?,?,?,?)", (oid, u["id"], json.dumps(cart(u)), time.time()))
    u["cart"] = {}; save(u)
    return track(u, oid)

def track(u, oid):
    row = db.execute("SELECT data,created,cancelled FROM orders WHERE id=? AND user=?", (oid, u["id"])).fetchone()
    if not row: raise ValueError("No such order")
    status = "CANCELLED" if row[2] else [s for s, t in STEPS if time.time()-row[1] >= t][-1]
    return {"order_id": oid, "status": status, **json.loads(row[0])}

def cancel(u, oid):
    if track(u, oid)["status"] not in ("PLACED", "ACCEPTED"): raise ValueError("Too late to cancel")
    db.execute("UPDATE orders SET cancelled=1 WHERE id=? AND user=?", (oid, u["id"]))
    return track(u, oid)
