"""
Cloud connection of this Pi (staff only; decision 2026-12-13, therapist-ui step 4f).

- GET/POST /cloud            staff screen: cloud address, publishable key, this Pi's
                             device account; shows the sync state
- POST /api/cloud/sync-now   sync right away
- GET  /api/cloud/status     sync state (JSON)

The sync worker itself is core/cloud_sync.py. Patients can't open any of this
(not in web/auth.py PATIENT_ALLOWED).
"""

import logging

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from core import cloud_sync
from core.session_recorder import RECORDER

logger = logging.getLogger(__name__)
cloud_bp = Blueprint("cloud", __name__)


def _busy_patient():
    st = RECORDER.status()
    return st.get("patient_id") if st.get("active") else None


def start_sync(config_path: str = cloud_sync.CONFIG_PATH):
    """(Re)create the one sync worker from config/cloud.json and start it."""
    if cloud_sync.SYNC is not None:
        cloud_sync.SYNC.stop()
    cloud_sync.SYNC = cloud_sync.make_sync(lambda: RECORDER.db, _busy_patient, config_path)
    cloud_sync.SYNC.start()
    if cloud_sync.SYNC.client is None:
        logger.info("Cloud sync is off: config/cloud.json is missing or incomplete (staff: /cloud)")


def init_cloud(app, start: bool = True):
    app.register_blueprint(cloud_bp)
    if start:
        start_sync()


@cloud_bp.route("/cloud", methods=["GET", "POST"])
def cloud_page():
    cfg = cloud_sync.load_config() or {}
    error = message = None
    if request.method == "POST":
        new = {k: request.form.get(k, "").strip() for k in ("url", "key", "device_email")}
        new["device_password"] = request.form.get("device_password", "") or cfg.get("device_password", "")
        new["interval_s"] = cfg.get("interval_s", cloud_sync.DEFAULT_INTERVAL_S)
        if not all(new[k] for k in ("url", "key", "device_email", "device_password")):
            error = "Fill in all four fields."
        elif not new["url"].startswith("https://"):
            error = "The cloud address must start with https://"
        else:
            client = cloud_sync.SupabaseClient(new["url"], new["key"], new["device_email"],
                                               new["device_password"])
            try:
                client.sign_in()
                client.rpc("device_pull", {})
            except cloud_sync.CloudError as e:
                error = f"Could not connect with these details: {e}"
            else:
                cloud_sync.save_config(new)
                start_sync()
                return redirect(url_for("cloud.cloud_page", saved=1))
        cfg = dict(cfg, **{k: v for k, v in new.items() if k != "device_password"})
    if request.args.get("saved"):
        message = "Connected. This Pi now syncs with the cloud."
    status = cloud_sync.SYNC.status if cloud_sync.SYNC is not None else {"enabled": False}
    return render_template("cloud.html", cfg=cfg, status=status, error=error, message=message), \
        (400 if error else 200)


@cloud_bp.route("/api/cloud/status")
def cloud_status():
    if cloud_sync.SYNC is None:
        return jsonify({"enabled": False})
    return jsonify(cloud_sync.SYNC.status)


@cloud_bp.route("/api/cloud/sync-now", methods=["POST"])
def sync_now():
    if cloud_sync.SYNC is None or cloud_sync.SYNC.client is None:
        return jsonify({"error": "cloud sync is not set up"}), 400
    ok = cloud_sync.SYNC.sync_once()
    return jsonify(dict(cloud_sync.SYNC.status, ok=ok)), (200 if ok else 502)
