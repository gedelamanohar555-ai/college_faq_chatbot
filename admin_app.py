"""Staff Web Admin Portal & Student Web Chat Demo (Flask).

Routes:
- /                -> Student Web Chat demo (with privacy filter & "Was this helpful?" buttons)
- /api/ask         -> JSON endpoint for semantic FAQ search
- /api/feedback    -> JSON endpoint for anonymous Yes/No helpfulness votes
- /admin/login     -> Staff login page (protected by STAFF_ADMIN_PASSWORD from .env)
- /admin           -> Staff dashboard to add/edit/delete FAQs, import/export CSV,
                      view helpfulness stats, and convert unanswered queries into FAQs.
"""

from __future__ import annotations

import hmac
from functools import wraps
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from config import (
    ADMIN_HOST,
    ADMIN_PORT,
    BASE_DIR,
    FALLBACK_MESSAGE,
    FLASK_SECRET_KEY,
    PRIVACY_WARNING,
    STAFF_ADMIN_PASSWORD,
)
from faq_store import (
    clear_unanswered_query,
    delete_faq,
    export_faqs_csv,
    import_faqs_csv,
    load_faqs,
    load_feedback,
    load_unanswered,
    record_feedback,
    record_unanswered_query,
    upsert_faq,
)
from privacy import check_for_pii
from semantic_engine import SemanticFAQEngine

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)
app.secret_key = FLASK_SECRET_KEY

engine = SemanticFAQEngine()


@app.route("/api/health")
def api_health():
    return jsonify(
        {
            "ok": True,
            "faqs": len(load_faqs()),
            "backend": engine.backend_name,
        }
    )


def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("staff_authenticated"):
            return redirect(url_for("admin_login"))
        return view_func(*args, **kwargs)

    return wrapped


# --- Public Student Chat Demo ---

@app.route("/")
def chat_page():
    faqs = load_faqs()
    categories = sorted({f["category"] for f in faqs})
    return render_template("chat.html", categories=categories, total_faqs=len(faqs))


@app.route("/manifest.json")
def pwa_manifest():
    return send_from_directory(
        app.static_folder,
        "manifest.json",
        mimetype="application/manifest+json",
    )


@app.route("/sw.js")
def pwa_service_worker():
    response = send_from_directory(
        app.static_folder,
        "sw.js",
        mimetype="application/javascript",
    )
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.route("/api/ask", methods=["POST"])
def api_ask():
    payload = request.get_json(silent=True) or {}
    query = str(payload.get("question") or "").strip()
    if not query:
        return jsonify({"status": "empty", "message": "Please type a question."}), 400

    pii_check = check_for_pii(query)
    if pii_check.contains_pii:
        return jsonify(
            {
                "status": "privacy_blocked",
                "detected_types": pii_check.detected_types,
                "message": PRIVACY_WARNING,
            }
        )

    result = engine.search(query)
    if result.matched and result.faq is not None:
        return jsonify(
            {
                "status": "matched",
                "score": round(result.score, 3),
                "faq": result.faq,
            }
        )

    record_unanswered_query(query)
    return jsonify(
        {
            "status": "fallback",
            "score": round(result.score, 3),
            "message": FALLBACK_MESSAGE,
        }
    )


@app.route("/api/feedback", methods=["POST"])
def api_feedback():
    payload = request.get_json(silent=True) or {}
    faq_id = str(payload.get("faq_id") or "").strip()
    helpful = bool(payload.get("helpful"))
    if not faq_id:
        return jsonify({"error": "faq_id is required"}), 400
    counts = record_feedback(faq_id, helpful=helpful)
    return jsonify(
        {
            "status": "recorded",
            "counts": counts,
            "message": "Thank you for your feedback!" if helpful else FALLBACK_MESSAGE,
        }
    )


@app.route("/api/category/<path:category>")
def api_category(category: str):
    faqs = [f for f in load_faqs() if f["category"].lower() == category.lower()]
    return jsonify({"category": category, "faqs": faqs})


# --- Staff Admin Panel ---

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if hmac.compare_digest(password, STAFF_ADMIN_PASSWORD):
            session["staff_authenticated"] = True
            return redirect(url_for("admin_dashboard"))
        flash("Invalid staff password.", "error")
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("staff_authenticated", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
@login_required
def admin_dashboard():
    faqs = load_faqs()
    feedback = load_feedback()
    unanswered = load_unanswered()

    search_term = request.args.get("q", "").strip().lower()
    selected_cat = request.args.get("category", "").strip()

    categories = sorted({f["category"] for f in faqs})
    total_helpful = sum(int(v.get("helpful", 0)) for v in feedback.values())
    total_not_helpful = sum(int(v.get("not_helpful", 0)) for v in feedback.values())

    enriched_faqs = []
    for faq in faqs:
        fb = feedback.get(faq["id"], {})
        yes_votes = int(fb.get("helpful", 0))
        no_votes = int(fb.get("not_helpful", 0))
        total_votes = yes_votes + no_votes
        rate = round((yes_votes / total_votes) * 100) if total_votes else None
        enriched_faqs.append(
            {
                **faq,
                "helpful": yes_votes,
                "not_helpful": no_votes,
                "helpful_rate": rate,
                "needs_review": no_votes > 0 and no_votes >= yes_votes,
            }
        )

    if selected_cat:
        enriched_faqs = [f for f in enriched_faqs if f["category"] == selected_cat]
    if search_term:
        enriched_faqs = [
            f
            for f in enriched_faqs
            if search_term in f["id"].lower()
            or search_term in f["question"].lower()
            or search_term in f["answer"].lower()
            or any(search_term in p.lower() for p in f.get("alternate_phrasings", []))
        ]

    review_count = sum(1 for f in enriched_faqs if f["needs_review"])
    return render_template(
        "admin.html",
        faqs=enriched_faqs,
        all_count=len(faqs),
        categories=categories,
        selected_cat=selected_cat,
        search_term=search_term,
        total_helpful=total_helpful,
        total_not_helpful=total_not_helpful,
        review_count=review_count,
        unanswered=unanswered,
        prefill_question=request.args.get("prefill", "").strip(),
    )


@app.route("/admin/faq/save", methods=["POST"])
@login_required
def admin_save_faq():
    try:
        alt_lines = request.form.get("alternate_phrasings", "")
        alts = [line.strip() for line in alt_lines.replace("|", "\n").splitlines() if line.strip()]
        entry = upsert_faq(
            {
                "id": request.form.get("id", "").strip(),
                "category": request.form.get("category", "General & Rules").strip(),
                "question": request.form.get("question", "").strip(),
                "alternate_phrasings": alts,
                "answer": request.form.get("answer", "").strip(),
                "source": request.form.get("source", "College Office Document").strip(),
            }
        )
        clear_unanswered_query(entry["question"])
        flash(f"Saved {entry['id']}. Embeddings will auto-update for the Telegram bot.", "success")
    except Exception as exc:
        flash(f"Could not save FAQ: {exc}", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/faq/delete/<faq_id>", methods=["POST"])
@login_required
def admin_delete_faq(faq_id: str):
    if delete_faq(faq_id):
        flash(f"Deleted {faq_id}.", "success")
    else:
        flash(f"FAQ {faq_id} not found.", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/unanswered/dismiss", methods=["POST"])
@login_required
def admin_dismiss_unanswered():
    q = request.form.get("query", "")
    clear_unanswered_query(q)
    flash("Dismissed unanswered query.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/export/csv")
@login_required
def admin_export_csv():
    csv_data = export_faqs_csv()
    return Response(
        csv_data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=college_faqs.csv"},
    )


@app.route("/admin/import/csv", methods=["POST"])
@login_required
def admin_import_csv():
    file = request.files.get("csv_file")
    replace = request.form.get("replace") == "on"
    if not file or not file.filename:
        flash("Please choose a CSV file to upload.", "error")
        return redirect(url_for("admin_dashboard"))
    try:
        content = file.read().decode("utf-8-sig")
        count = import_faqs_csv(content, replace=replace)
        flash(f"Imported {count} FAQ(s) from CSV successfully.", "success")
    except Exception as exc:
        flash(f"CSV import failed: {exc}", "error")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/rebuild", methods=["POST"])
@login_required
def admin_rebuild():
    try:
        count = engine.reload()
        flash(f"Rebuilt multilingual embeddings index for {count} official FAQs.", "success")
    except Exception as exc:
        flash(f"Failed to rebuild embeddings: {exc}", "error")
    return redirect(url_for("admin_dashboard"))


if __name__ == "__main__":
    print("Loading official FAQ embeddings (so the first answer is instant)...")
    engine.ensure_loaded()
    engine._get_model()
    print(f"Starting College FAQ Web Chat & Staff Admin at http://{ADMIN_HOST}:{ADMIN_PORT}")
    print(f"  Student Chat Demo : http://{ADMIN_HOST}:{ADMIN_PORT}/")
    print(f"  Staff Admin Portal: http://{ADMIN_HOST}:{ADMIN_PORT}/admin")
    app.run(host=ADMIN_HOST, port=ADMIN_PORT, debug=False)
