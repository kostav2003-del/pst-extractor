import os
import re
import csv
import io
from collections import defaultdict
from flask import Flask, render_template, request, send_file, jsonify

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500MB max

EMAIL_RE = re.compile(r"[\w\.\+\-]+@[\w\.\-]+\.[a-zA-Z]{2,}")

CONSUMER_DOMAINS = {"gmail.com","yahoo.com","hotmail.com","outlook.com",
                    "icloud.com","live.com","msn.com","me.com","yahoo.gr",
                    "hotmail.gr","windowslive.com"}

AGENCY_KW    = ["agency","event","production","creative","media"," pr ",
                "communications","dmc","travel","tours","hospitality",
                "marketing","solutions","consulting","εκδηλ","διοργαν"]
SOCIAL_KW    = ["wedding","γαμος","γάμος","βαπτιση","βάπτιση","baptism",
                "birthday","γενεθλια","γενέθλια","party","πάρτι","παρτι",
                "private","family"]

def classify(name, email, subjects):
    domain = email.split("@")[-1].lower() if "@" in email else ""
    blob   = (name + " " + " ".join(subjects) + " " + domain).lower()
    if any(k in blob for k in ["dmc","travel","tour","incoming","destination"]):
        return "DMC / Travel Agency"
    if any(k in blob for k in AGENCY_KW):
        return "Event Agency / PR"
    if any(k in blob for k in SOCIAL_KW):
        return "Social (Private)"
    if domain not in CONSUMER_DOMAINS and domain:
        return "Corporate"
    return "Social (Private)"

def parse_addresses(raw):
    results = []
    if not raw:
        return results
    for part in re.split(r"[;,]", raw):
        part = part.strip()
        m = EMAIL_RE.search(part)
        if not m:
            continue
        email = m.group(0).lower()
        name  = re.sub(r"<.*?>","", part).strip().strip('"').strip("'").strip()
        if not name or name.lower() == email:
            name = email.split("@")[0].replace("."," ").replace("_"," ").title()
        results.append((name, email))
    return results

def read_pst(pst_bytes):
    import libpff
    contacts = defaultdict(lambda: {"name":"","subjects":[],"count":0,"last_date":""})
    skip = {"noreply","no-reply","mailer-daemon","postmaster","bounce",
            "notifications","donotreply","newsletter"}

    # Write to temp file
    tmp_path = "/tmp/upload.pst"
    with open(tmp_path, "wb") as f:
        f.write(pst_bytes)

    pst = libpff.file()
    pst.open(tmp_path)

    def walk(folder):
        try:
            for i in range(folder.get_number_of_sub_messages()):
                try:
                    msg = folder.get_sub_message(i)
                    subject  = msg.get_subject() or ""
                    date_str = str(msg.get_delivery_time() or "")[:10]

                    raw_fields = []
                    for attr in ["sender_name","sender_email_address",
                                 "received_by_email_address"]:
                        try:
                            v = getattr(msg, f"get_{attr}", lambda: None)()
                            if v: raw_fields.append(str(v))
                        except: pass
                    try:
                        h = msg.get_transport_headers() or ""
                        for line in h.splitlines():
                            if line.lower().startswith(("from:","to:","cc:")):
                                raw_fields.append(line.split(":",1)[1])
                    except: pass

                    for raw in raw_fields:
                        for name, email in parse_addresses(raw):
                            local = email.split("@")[0].lower()
                            if any(s in local for s in skip): continue
                            e = contacts[email]
                            if not e["name"] or len(name) > len(e["name"]):
                                e["name"] = name
                            if subject: e["subjects"].append(subject[:80])
                            e["count"] += 1
                            if date_str > e["last_date"]: e["last_date"] = date_str
                except: pass
        except: pass
        try:
            for i in range(folder.get_number_of_sub_folders()):
                walk(folder.get_sub_folder(i))
        except: pass

    walk(pst.get_root_folder())
    pst.close()
    os.remove(tmp_path)
    return contacts

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/extract", methods=["POST"])
def extract():
    if "pst" not in request.files:
        return jsonify({"error": "Δεν βρέθηκε αρχείο"}), 400

    file = request.files["pst"]
    if not file.filename.endswith(".pst"):
        return jsonify({"error": "Μόνο .pst αρχεία"}), 400

    try:
        pst_bytes = file.read()
        raw = read_pst(pst_bytes)

        results = []
        for email, d in raw.items():
            results.append({
                "email":        email,
                "name":         d["name"],
                "segment":      classify(d["name"], email, d["subjects"]),
                "emails":       d["count"],
                "last_contact": d["last_date"][:10] if d["last_date"] else "",
            })
        results.sort(key=lambda x: -x["emails"])
        return jsonify({"contacts": results})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/export", methods=["POST"])
def export():
    data = request.json.get("contacts", [])
    output = io.StringIO()
    output.write("\ufeff")  # UTF-8 BOM for Excel
    w = csv.DictWriter(output, fieldnames=["EMAIL","FIRSTNAME","LASTNAME","SEGMENT","LAST_CONTACT"])
    w.writeheader()
    for r in data:
        parts = r["name"].split(" ", 1)
        w.writerow({
            "EMAIL":        r["email"],
            "FIRSTNAME":    parts[0] if parts else "",
            "LASTNAME":     parts[1] if len(parts) > 1 else "",
            "SEGMENT":      r["segment"],
            "LAST_CONTACT": r["last_contact"],
        })
    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name="mailing_list_brevo.csv"
    )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
