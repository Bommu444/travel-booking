import os, sqlite3, secrets, random, smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from functools import wraps
from flask import Flask, g, render_template, request, redirect, url_for, session, flash, abort, Response
from werkzeug.security import generate_password_hash, check_password_hash
from fpdf import FPDF
from data import *

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_SAMESITE="Lax")
DB = os.getenv("DB_PATH", "travel.db")
SEATS = 20  # seats per package per departure date
DEMO = os.getenv("DEMO_MODE") == "1"

def connect():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    return c

def init():
    c = connect()
    c.executescript("""
    create table if not exists users(id integer primary key, name text, email text unique, phone text, password text, preference text, admin int default 0);
    create table if not exists bookings(id integer primary key, user_id int, package_id int, travel_date text, people int, hotel text, transport text, total int, status text default 'Booked');
    create table if not exists payments(id integer primary key, booking_id int, amount int, method text, at text default current_timestamp);
    """)
    email, pw = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
    if email and pw:
        c.execute("insert or ignore into users(name,email,password,admin) values('Admin',?,?,1)", (email.lower(), generate_password_hash(pw)))
    c.commit(); c.close()
init()

def db():
    if "db" not in g: g.db = connect()
    return g.db

@app.teardown_appcontext
def close(_):
    if "db" in g: g.db.close()

@app.before_request
def csrf():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]: abort(400)

def login_required(f):
    @wraps(f)
    def wrap(*a, **kw):
        if "uid" not in session: return redirect(url_for("account"))
        return f(*a, **kw)
    return wrap

def send_mail(to, subject, body, pdf=None):
    if not os.getenv("SMTP_HOST"): return False
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = os.getenv("SMTP_USER"), to, subject
    m.set_content(body)
    if pdf: m.add_attachment(pdf, maintype="application", subtype="pdf", filename="trip.pdf")
    try:
        with smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", 587)), timeout=10) as s:
            s.starttls(); s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD")); s.send_message(m)
        return True
    except (OSError, smtplib.SMTPException):
        app.logger.exception("Email failed"); return False

@app.get("/health")
def health():
    db().execute("select 1"); return {"status": "ok"}

@app.get("/")
def home():
    q, cat = request.args.get("q", "").lower(), request.args.get("cat", "")
    items = [(i, p) for i, p in enumerate(PACKAGES)
             if q in (p[0] + p[2]).lower() and (not cat or cat in (p[3], p[2]))]
    return render_template("home.html", items=items, cat=cat, q=q)

def quote(pid, people, hotel, transport):
    p = PACKAGES[pid]
    return p[5]*people + HOTELS[hotel]*p[4]*((people+1)//2) + TRANSPORT[transport]*people

def read_trip(pid, skip=0):
    f = request.form
    try:
        day, people = date.fromisoformat(f["date"]), int(f["people"])
        total = quote(pid, people, f["hotel"], f["transport"])
    except (ValueError, KeyError): abort(400)
    if day <= date.today() or not 1 <= people <= 10: abort(400)
    db().execute("begin immediate")  # stops two users taking the last seats
    used = db().execute("select coalesce(sum(people),0) from bookings where package_id=? and travel_date=? and status='Booked' and id!=?", (pid, day.isoformat(), skip)).fetchone()[0]
    if used + people > SEATS:
        db().rollback(); flash(f"Only {SEATS-used} seats left on that date. Pick another date."); return None
    return day.isoformat(), people, f["hotel"], f["transport"], total

@app.route("/package/<int:pid>", methods=["GET", "POST"])
def package(pid):
    if pid >= len(PACKAGES): abort(404)
    if request.method == "POST":
        if "uid" not in session: return redirect(url_for("account"))
        t = read_trip(pid)
        if t:
            cur = db().execute("insert into bookings(user_id,package_id,travel_date,people,hotel,transport,total) values(?,?,?,?,?,?,?)", (session["uid"], pid, *t))
            db().commit()
            return redirect(url_for("booking", bid=cur.lastrowid))
    return render_template("package.html", p=PACKAGES[pid], hotels=HOTELS, transport=TRANSPORT, inc=INCLUDES, exc=EXCLUDES, tomorrow=date.today()+timedelta(1))

@app.route("/account", methods=["GET", "POST"])
def account():
    f = request.form
    if request.method == "POST" and f["action"] == "login":
        u = db().execute("select * from users where email=?", (f["email"].lower(),)).fetchone()
        if u and check_password_hash(u["password"], f["password"]):
            session.update(uid=u["id"], admin=u["admin"]); return redirect(url_for("home"))
        flash("Email or password is wrong.")
    elif request.method == "POST" and f["action"] == "register":
        if len(f["password"]) < 8: flash("Use at least 8 characters for the password.")
        elif db().execute("select 1 from users where email=?", (f["email"].lower(),)).fetchone(): flash("That email is already registered. Log in instead.")
        else:
            otp = f"{random.SystemRandom().randrange(10**6):06d}"
            sent = send_mail(f["email"], "Your verification code", otp)
            session["pending"] = dict(name=f["name"], email=f["email"].lower(), phone=f["phone"], preference=f["preference"], password=generate_password_hash(f["password"]), otp=generate_password_hash(otp), tries=0)
            flash("Code sent to your email." if sent else f"Demo code: {otp}" if DEMO else "Could not send the code. Check SMTP settings.")
    elif request.method == "POST" and f["action"] == "verify" and "pending" in session:
        p = session["pending"]; p["tries"] += 1; session.modified = True
        if p["tries"] <= 5 and check_password_hash(p["otp"], f["otp"]):
            cur = db().execute("insert or ignore into users(name,email,phone,preference,password) values(:name,:email,:phone,:preference,:password)", p)
            db().commit(); session.pop("pending")
            if cur.rowcount: session.update(uid=cur.lastrowid, admin=0)
            return redirect(url_for("home"))
        flash("Wrong code." if p["tries"] < 5 else "Too many tries. Register again.")
    return render_template("account.html")

@app.post("/logout")
def logout():
    session.clear(); return redirect(url_for("home"))

def get_booking(bid):
    b = db().execute("select b.*, u.email, u.name from bookings b join users u on u.id=b.user_id where b.id=?", (bid,)).fetchone()
    if not b or (b["user_id"] != session["uid"] and not session.get("admin")): abort(404)
    return b

def paid(bid):
    return db().execute("select coalesce(sum(amount),0) from payments where booking_id=?", (bid,)).fetchone()[0]

def add_payment(bid, amount, method):
    db().execute("insert into payments(booking_id,amount,method) values(?,?,?)", (bid, amount, method))

@app.get("/bookings")
@login_required
def bookings():
    rows = db().execute("select * from bookings where user_id=? order by id desc", (session["uid"],)).fetchall()
    return render_template("bookings.html", rows=rows, packages=PACKAGES)

@app.route("/booking/<int:bid>", methods=["GET", "POST"])
@login_required
def booking(bid):
    b = get_booking(bid)
    if request.method == "POST" and b["status"] == "Booked":
        action = request.form["action"]
        if action == "pay":
            db().execute("begin immediate")
            amount = request.form.get("amount", 0, type=int)
            if 0 < amount <= b["total"] - paid(bid): add_payment(bid, amount, request.form["method"])
            else: flash("Enter an amount up to the balance due.")
        elif action == "modify":
            t = read_trip(b["package_id"], bid)
            if t:
                db().execute("update bookings set travel_date=?,people=?,hotel=?,transport=?,total=? where id=?", (*t, bid))
                extra = paid(bid) - t[4]
                if extra > 0: add_payment(bid, -extra, "Refund")
        elif action == "cancel":
            db().execute("begin immediate")
            days = (date.fromisoformat(b["travel_date"]) - date.today()).days
            refund = paid(bid) * (90 if days >= 7 else 50) // 100
            cur = db().execute("update bookings set status='Cancelled' where id=? and status='Booked'", (bid,))
            if cur.rowcount and refund: add_payment(bid, -refund, "Refund")
        db().commit()
        return redirect(url_for("booking", bid=bid))
    pays = db().execute("select * from payments where booking_id=?", (bid,)).fetchall()
    return render_template("booking.html", b=b, p=PACKAGES[b["package_id"]], pays=pays, paid=paid(bid), hotels=HOTELS, transport=TRANSPORT, tomorrow=date.today()+timedelta(1))

def make_pdf(b):
    p = PACKAGES[b["package_id"]]
    start = date.fromisoformat(b["travel_date"])
    lines = [f"Booking #{b['id']} - {b['status']}", f"Traveller: {b['name']}", f"{p[0]}, {b['people']} people", f"Hotel: {b['hotel']}   Transport: {b['transport']}", "", "Itinerary"]
    lines += [f"Day {n+1} ({start+timedelta(n):%d %b %Y}): {d}" for n, d in enumerate(p[6])]
    lines += ["", "Invoice", f"Total: INR {b['total']:,}", f"Paid (after refunds): INR {paid(b['id']):,}", f"Balance: INR {b['total']-paid(b['id']) if b['status']=='Booked' else 0:,}"]
    pdf = FPDF(); pdf.add_page(); pdf.set_font("Helvetica", size=12)
    for line in lines:
        safe = line.encode("latin-1", "replace").decode("latin-1")
        pdf.cell(0, 8, safe, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())

@app.get("/booking/<int:bid>/pdf")
@login_required
def pdf(bid):
    return Response(make_pdf(get_booking(bid)), mimetype="application/pdf", headers={"Content-Disposition": f"attachment; filename=trip-{bid}.pdf"})

@app.post("/booking/<int:bid>/email")
@login_required
def email(bid):
    b = get_booking(bid)
    ok = send_mail(b["email"], f"Your itinerary, booking #{bid}", "Your itinerary and invoice are attached.", make_pdf(b))
    flash("Itinerary emailed." if ok else "Email not sent. Set the SMTP variables and try again.")
    return redirect(url_for("booking", bid=bid))

@app.get("/admin")
@login_required
def admin():
    if not session.get("admin"): abort(403)
    one = lambda q: db().execute(q).fetchone()[0]
    stats = {
      "Active bookings": one("select count(*) from bookings where status='Booked'"),
      "Net collected (INR)": one("select coalesce(sum(amount),0) from payments"),
      "Refunded (INR)": -one("select coalesce(sum(amount),0) from payments where amount<0"),
      "Outstanding (INR)": one("select coalesce(sum(total - (select coalesce(sum(amount),0) from payments where booking_id=b.id)),0) from bookings b where status='Booked'"),
    }
    return render_template("admin.html", stats=stats)
