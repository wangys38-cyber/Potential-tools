"""EBL 数据页面 API。"""
from flask import Blueprint, jsonify, request

from services import ebl_data

bp = Blueprint("ebl", __name__, url_prefix="/api/ebl")


def _key_from_request():
    data = request.get_json(silent=True) or {}
    return (data.get("project") or request.args.get("project") or ebl_data.DEFAULT_PROJECT).strip()


@bp.route("/projects", methods=["GET"])
def projects():
    return jsonify({"status": "success", "data": {"projects": ebl_data.project_options(), "default": ebl_data.DEFAULT_PROJECT}})


@bp.route("/overview", methods=["GET"])
def overview():
    try:
        project_key = (request.args.get("project") or ebl_data.DEFAULT_PROJECT).strip()
        payload = ebl_data.build_payload(project_key)
        return jsonify({"status": "success" if payload.get("ok") else "error", "data": payload})
    except Exception as exc:
        return jsonify({"status": "error", "error": str(exc)}), 200


@bp.route("/sync", methods=["POST"])
def sync():
    try:
        project_key = _key_from_request()
        result = ebl_data.start_sync(project_key)
        if result.get("started"):
            status = "success"
        elif result.get("status") == "error":
            status = "error"
        else:
            status = "pending"
        return jsonify({"status": status, "data": result, "error": result.get("message") if status == "error" else None})
    except Exception as exc:
        return jsonify({"status": "error", "error": str(exc)}), 200


@bp.route("/sync/status", methods=["GET"])
def sync_status():
    try:
        project_key = (request.args.get("project") or ebl_data.DEFAULT_PROJECT).strip()
        state = ebl_data.load_sync_state(project_key)
        return jsonify({"status": "success", "data": state or {"status": "never"}})
    except Exception as exc:
        return jsonify({"status": "error", "error": str(exc)}), 200


@bp.route("/auth/start", methods=["POST"])
def auth_start():
    try:
        project_key = _key_from_request()
        result = ebl_data.start_login(project_key)
        return jsonify({"status": "success" if result.get("started") else "pending", "data": result})
    except Exception as exc:
        return jsonify({"status": "error", "error": str(exc)}), 200


@bp.route("/auth/status", methods=["GET"])
def auth_status():
    try:
        project_key = (request.args.get("project") or ebl_data.DEFAULT_PROJECT).strip()
        state = ebl_data.load_auth_state(project_key)
        return jsonify({"status": "success", "data": state or {"logged_in": False, "pending": False}})
    except Exception as exc:
        return jsonify({"status": "error", "error": str(exc)}), 200
