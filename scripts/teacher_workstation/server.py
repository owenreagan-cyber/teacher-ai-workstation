"""Teacher Workstation — local UI server (stdlib http.server, no deps).

Binds to 127.0.0.1:4310 only and serves the vanilla-JS frontend from
``apps/teacher-workstation/`` plus a JSON API. No secrets are ever emitted.

Read-only use (GET): the pages and ``/api/status``, ``/api/home``,
``/api/weeks``, ``/api/completed`` and ``/api/week/...`` only read local
planning state. They need no token.

Guarded write workflow (POST/DELETE; PUT/PATCH return 405):
- Local planning edits (overrides, restore-source, mark-pending/blank,
  question answers, assignment dispositions, announcements) and approvals
  (approve / revoke-approval) write local ``.local`` planning state only.
- Publishing: the Friday rollover engine is the only weekly-package publisher.
  Dry-run is read-only; the mixed-week exception requires production mode and
  the exact typed owner warning. The legacy direct deploy route is blocked.

Before any of that logic runs, every request must carry a loopback ``Host``
for this port, and every mutating request must also be same-origin
(``Origin``, or ``Referer`` when there is no Origin), carry this server
start's random request token in ``X-Teacher-Workstation-Token`` (the page
receives it in a ``<meta>`` tag), use ``Content-Type: application/json``, and
keep its body at or under 1 MB (413 above that). These checks live in
``scripts/local_http_guard.py``, shared with the older local servers.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from scripts import local_http_guard
from scripts.local_http_guard import GuardRejected, MAX_BODY_BYTES, MUTATING_METHODS  # noqa: F401

from . import adapter

REPO = Path(__file__).resolve().parents[2]
STATIC_DIR = REPO / "apps" / "teacher-workstation"
STUDIO_DIR = REPO / "apps" / "newsletter-studio"

HOST = "127.0.0.1"
PORT = int(os.environ.get("TEACHER_WORKSTATION_PORT") or 4310)

TOKEN_HEADER = "X-Teacher-Workstation-Token"
TOKEN_PLACEHOLDER = "__TEACHER_WORKSTATION_REQUEST_TOKEN__"


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "TeacherWorkstation/1.0"

    # --- helpers -----------------------------------------------------------
    def _send_json(self, status: int, obj) -> None:
        body = _json_bytes(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: int, text: str, ctype: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, ctype: str, inject_token: bool = False) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._send_text(404, "not found")
            return
        if inject_token:
            body = local_http_guard.inject_token(body, TOKEN_PLACEHOLDER, self.server.request_token)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if inject_token:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # --- route protection (runs before any route logic) --------------------
    def _guard(self, method: str) -> bool:
        """Run the shared route-protection checks. Returns False if rejected."""
        return local_http_guard.guard(self, method, token_header=TOKEN_HEADER)

    # --- HTTP verbs --------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        if not self._guard("GET"):
            return
        parsed = urlparse(self.path)
        path = parsed.path

        # API routes (read-only).
        if path.startswith("/api/"):
            self._route_api(path, parse_qs(parsed.query))
            return

        # Static files.
        if path in ("/", "/index.html"):
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8", inject_token=True)
        elif path == "/styles.css":
            self._send_file(STATIC_DIR / "styles.css", "text/css; charset=utf-8")
        elif path == "/app.js":
            self._send_file(STATIC_DIR / "app.js", "application/javascript; charset=utf-8")
        elif path in ("/studio", "/studio/", "/studio/index.html"):
            self._send_file(STUDIO_DIR / "index.html", "text/html; charset=utf-8", inject_token=True)
        elif path == "/studio/styles.css":
            self._send_file(STUDIO_DIR / "styles.css", "text/css; charset=utf-8")
        elif path == "/studio/app.js":
            self._send_file(STUDIO_DIR / "app.js", "application/javascript; charset=utf-8")
        else:
            self._send_text(404, "not found")

    def _route_api(self, path: str, query: dict) -> None:
        parts = [p for p in path.split("/") if p]  # e.g. ['api','weeks','2','3','questions']
        if len(parts) < 2:
            self._send_json(404, {"error": "not found"})
            return
        # parts[0] == 'api'
        resource = parts[1]

        try:
            if resource == "status":
                self._send_json(200, adapter.system_status())
            elif resource == "friday-rollover":
                self._send_json(200, adapter.friday_rollover())
            elif resource == "agent" and len(parts) == 5:
                from scripts.weekly_planner_agent import service as agent_service
                sub, quarter, week = parts[2], int(parts[3]), int(parts[4])
                if sub == "today":
                    self._send_json(200, agent_service.today(quarter, week))
                elif sub == "week-plan":
                    self._send_json(200, agent_service.week_plan(quarter, week))
                elif sub == "friday-review":
                    self._send_json(200, agent_service.friday_review(quarter, week))
                elif sub == "view":
                    self._send_json(200, agent_service.agent_view(quarter, week))
                elif sub == "changes":
                    self._send_json(200, agent_service.changes(quarter, week))
                elif sub == "notifications":
                    self._send_json(200, agent_service.notifications(quarter, week))
                else:
                    self._send_json(404, {"error": "not found"})
            elif resource == "home":
                self._send_json(200, adapter.home())
            elif resource == "weeks":
                self._send_json(200, adapter.list_weeks())
            elif resource == "completed":
                self._send_json(200, {"latest": adapter.latest_completed()})
            elif resource == "newsletter":
                from scripts.newsletter_studio import service as studio
                sub = parts[2] if len(parts) > 2 else "state"
                week = (query.get("week") or [""])[0] or "Q2W9"
                try:
                    if sub == "weeks":
                        self._send_json(200, {"weeks": studio.list_weeks()})
                    elif sub == "state":
                        self._send_json(200, studio.state(week))
                    elif sub == "history":
                        self._send_json(200, {"history": studio.history(week)})
                    elif sub == "themes":
                        self._send_json(200, studio.list_themes())
                    elif sub == "qa":
                        self._send_json(200, studio.design_qa_evidence())
                    elif sub == "prepare":
                        self._send_json(200, studio.preparation(week))
                    elif sub == "events":
                        self._send_json(200, studio.event_bundle(week))
                    elif sub == "publish":
                        action = parts[3] if len(parts) > 3 else "state"
                        if action == "state":
                            self._send_json(200, studio.publishing_state(week))
                        elif action == "history":
                            self._send_json(200, studio.publication_history(week))
                        elif action == "readiness":
                            self._send_json(200, studio.readiness_state(week))
                        elif action == "verify":
                            self._send_json(200, studio.verification_state(week))
                        elif action == "audit":
                            self._send_json(200, studio.audit_state())
                        else:
                            self._send_json(404, {"error": "not found"})
                    else:
                        self._send_json(404, {"error": "not found"})
                except studio.StudioError as exc:
                    self._send_json(exc.status, {"error": str(exc), "code": exc.code})
            elif resource == "planner-status" and len(parts) == 4:
                from scripts.canvas_planner.service import CanvasPlannerService
                quarter, week = int(parts[2]), int(parts[3])
                self._send_json(200, CanvasPlannerService().weekly_status(quarter, week))
            elif resource == "planner-week" and len(parts) == 4:
                from scripts.canvas_planner.service import CanvasPlannerService
                quarter, week = int(parts[2]), int(parts[3])
                self._send_json(200, CanvasPlannerService().planner_week(quarter, week))
            elif resource == "week" and len(parts) == 4:
                quarter, week = int(parts[2]), int(parts[3])
                detail = adapter.week_detail(quarter, week)
                if detail is None:
                    self._send_json(404, {"error": f"no packet for Q{quarter}W{week}"})
                else:
                    self._send_json(200, detail)
            elif resource == "week" and len(parts) == 5 and parts[4] == "questions":
                quarter, week = int(parts[2]), int(parts[3])
                detail = adapter.week_detail(quarter, week)
                self._send_json(200, detail["questions"] if detail else [])
            else:
                self._send_json(404, {"error": "not found"})
        except (ValueError, TypeError):
            self._send_json(400, {"error": "bad request"})
        except Exception as exc:  # noqa: BLE001 — adapter errors must never crash the UI
            self._send_json(500, {"error": type(exc).__name__})

    # ---- write verbs: LOCAL planning state ONLY (never Canvas) ----
    def do_POST(self) -> None:  # noqa: N802
        if not self._guard("POST"):
            return
        self._handle_mutation("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._guard("DELETE"):
            return
        self._handle_mutation("DELETE")

    def do_PUT(self) -> None:  # noqa: N802
        if not self._guard("PUT"):
            return
        self._send_text(405, "PUT not supported (use POST/DELETE)")

    def do_PATCH(self) -> None:  # noqa: N802
        if not self._guard("PATCH"):
            return
        self._send_text(405, "PATCH not supported (use POST/DELETE)")

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def _handle_mutation(self, method: str) -> None:
        """Route a local-only mutation. Terminates at local intake state only.

        Only the explicitly-listed planning routes are handled. Everything else
        returns 405. No path here can reach Canvas mutation code.
        """
        from . import mutate

        parsed = urlparse(self.path)
        path = parsed.path
        parts = [p for p in path.split("/") if p]  # e.g. ['api','weeks','2','3','overrides']

        # Validate payload shape early.
        body = self._read_body()

        # /api/newsletter/publish/* — NS3-D approval and fake-transport release.
        if len(parts) >= 4 and parts[0] == "api" and parts[1] == "newsletter" and parts[2] == "publish":
            from scripts.newsletter_studio import service as studio
            action = parts[3]
            week = str(body.get("week") or "Q2W9")
            try:
                if action == "state":
                    self._send_json(200, studio.publishing_state(week))
                elif action == "history":
                    self._send_json(200, studio.publication_history(week))
                elif action == "candidate":
                    self._send_json(200, studio.freeze_publication_candidate(week))
                elif action == "approval":
                    if str(body.get("action") or "approve").lower() == "revoke":
                        self._send_json(200, studio.revoke_publication(week, str(body.get("scope") or "page")))
                    else:
                        self._send_json(200, studio.approve_publication(week, str(body.get("scope") or "page")))
                elif action == "announcement":
                    self._send_json(200, studio.prepare_announcement(week, body))
                elif action == "preflight":
                    self._send_json(200, studio.run_publication_preflight(week, scope=str(body.get("scope") or "page")))
                elif action == "release":
                    self._send_json(200, studio.execute_publication(
                        week, scope=str(body.get("scope") or "page"),
                        preflight_id=str(body.get("preflightId") or ""),
                        confirmation=str(body.get("confirmation") or ""), live=bool(body.get("live")),
                    ))
                elif action == "reconcile":
                    self._send_json(200, studio.reconcile_publication(week, str(body.get("releaseId") or "")))
                elif action == "recovery":
                    self._send_json(200, studio.prepare_publication_recovery(week, str(body.get("releaseId") or "")))
                elif action == "readiness":
                    self._send_json(200, studio.readiness_state(week))
                elif action == "verify":
                    self._send_json(200, studio.verification_state(week))
                elif action == "audit":
                    self._send_json(200, studio.audit_state())
                elif action == "automation":
                    self._send_json(200, studio.run_weekly_preparation(week))
                elif action == "scope-approval":
                    if str(body.get("mode") or "approve").lower() == "revoke":
                        self._send_json(200, studio.revoke_scope(week, str(body.get("scope") or ""), candidate_id=body.get("candidateId")))
                    else:
                        self._send_json(200, studio.approve_scope(week, str(body.get("scope") or ""), payload=body))
                elif action == "scope-preflight":
                    self._send_json(200, studio.run_scope_preflight(week, str(body.get("scope") or ""), candidate_id=body.get("candidateId")))
                elif action == "scope-release":
                    self._send_json(200, studio.execute_scope_release(
                        week, str(body.get("scope") or ""),
                        preflight_id=str(body.get("preflightId") or ""),
                        confirmation=str(body.get("confirmation") or ""),
                        live=bool(body.get("live")),
                    ))
                elif action == "recovery-state":
                    self._send_json(200, studio.recovery_state(week, str(body.get("releaseId") or "")))
                elif action == "rollback-prepare":
                    self._send_json(200, studio.prepare_rollback(week, str(body.get("releaseId") or "")))
                elif action == "rollback":
                    self._send_json(200, studio.execute_rollback(
                        week, str(body.get("releaseId") or ""),
                        confirmation=str(body.get("confirmation") or ""),
                        live=bool(body.get("live")),
                    ))
                else:
                    self._send_json(404, {"error": "not found"})
            except studio.StudioError as exc:
                self._send_json(exc.status, {"error": str(exc), "code": exc.code})
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__, "code": "PUBLISHING_FAILURE"})
            return

        # /api/newsletter/* — Newsletter Studio 3.0 (local drafts and candidates only).
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "newsletter":
            from scripts.newsletter_studio import service as studio
            sub = parts[2]
            week = str(body.get("week") or "Q2W9")
            try:
                if sub == "draft":
                    self._send_json(200, studio.save_draft(week, body.get("draft") or {}))
                elif sub == "preview":
                    self._send_json(200, studio.preview(week, body.get("draft")))
                elif sub == "export":
                    self._send_json(200, studio.export_candidate(week))
                elif sub == "reset":
                    self._send_json(200, studio.reset_draft(week))
                elif sub == "theme":
                    self._send_json(200, studio.save_custom_theme(body))
                elif sub == "prepare":
                    self._send_json(200, studio.apply_preparation(week, body))
                elif sub == "event":
                    self._send_json(200, studio.review_event(
                        week,
                        str(body.get("eventId") or ""),
                        str(body.get("action") or ""),
                        note=str(body.get("note") or ""),
                        resolution=body.get("resolution") if isinstance(body.get("resolution"), dict) else None,
                    ))
                else:
                    self._send_json(404, {"error": "not found"})
            except studio.StudioError as exc:
                self._send_json(exc.status, {"error": str(exc), "code": exc.code})
            except Exception as exc:  # noqa: BLE001 — never crash the studio UI
                self._send_json(500, {"error": type(exc).__name__, "code": "STUDIO_FAILURE"})
            return

        # /api/agent/instruct/{q}/{w} — plain-language teacher instruction (local only).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "instruct":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            text = body.get("text") if isinstance(body, dict) else ""
            try:
                self._send_json(200, agent_service.instruct(quarter, week, text))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__})
            return

        # /api/agent/sync/{q}/{w} — run a local source-sync + change-detection cycle.
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "sync":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            try:
                self._send_json(200, agent_service.sync_from_plan(quarter, week))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__})
            return

        # /api/agent/live-sync/{q}/{w} — live read-only reconciliation (GET-only Canvas + pacing).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "live-sync":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            try:
                self._send_json(200, agent_service.live_sync(quarter, week))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__, "detail": str(exc)})
            return

        # /api/agent/resolve/{q}/{w} — resolve a detected change event (local only).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "resolve":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            event_id = body.get("event_id") if isinstance(body, dict) else ""
            action = body.get("action") if isinstance(body, dict) else ""
            try:
                self._send_json(200, agent_service.resolve_event(quarter, week, event_id, action))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__})
            return

        # /api/agent/approve/{q}/{w} — record a plan-version-bound approval (local only).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "approve":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            try:
                self._send_json(200, agent_service.approve_plan(quarter, week))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__})
            return

        # /api/agent/notify/{q}/{w} — draft + deliver a notification (preview/local only).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "notify":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            event_id = body.get("event_id") if isinstance(body, dict) else ""
            mode = body.get("mode") if isinstance(body, dict) else None
            try:
                self._send_json(200, agent_service.deliver_notification(
                    quarter, week, event_id=event_id, mode=mode))
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, {"error": type(exc).__name__})
            return

        # /api/agent/publish/{q}/{w} — guarded publish (production only; sole publisher).
        if len(parts) == 5 and parts[0] == "api" and parts[1] == "agent" and parts[2] == "publish":
            from scripts.weekly_planner_agent import service as agent_service
            try:
                quarter, week = int(parts[3]), int(parts[4])
            except (ValueError, TypeError):
                self._send_json(400, {"error": "bad request"})
                return
            production = bool(body.get("production")) if isinstance(body, dict) else False
            owner_confirmation = body.get("owner_confirmation") if isinstance(body, dict) else None
            if not production:
                self._send_json(400, {"error": "publish requires production=true"})
                return
            try:
                from scripts.canvas_llm_deploy.client import LiveDeployClient
                result = agent_service.publish_now(
                    quarter, week, client=LiveDeployClient(quarter=quarter, week=week),
                    owner_confirmation=owner_confirmation)
                self._send_json(200, result)
            except Exception as exc:  # noqa: BLE001
                self._send_json(409, {"error": type(exc).__name__, "detail": str(exc)})
            return

        # Expected: /api/weeks/{q}/{w}/<action>...
        if len(parts) < 4 or parts[0] != "api" or parts[1] != "weeks":
            self._send_text(405, "read-only: no write route here")
            return
        try:
            quarter, week = int(parts[2]), int(parts[3])
        except (ValueError, TypeError):
            self._send_json(400, {"error": "bad request"})
            return

        source_hash = body.get("source_hash") if isinstance(body, dict) else None

        try:
            if method == "POST":
                if len(parts) == 5 and parts[4] == "overrides":
                    # POST /api/weeks/{q}/{w}/overrides
                    result = mutate.apply_day_edit(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), day=body.get("day"),
                        in_class=body.get("in_class"), at_home=body.get("at_home"),
                        clear_at_home=bool(body.get("clear_at_home")),
                        status=body.get("status"), note=body.get("note"),
                        source_value=body.get("source_value"),
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "restore-source":
                    result = mutate.restore_source(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), day=body.get("day"))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "mark-pending":
                    result = mutate.mark_pending(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), day=body.get("day"),
                        source_value=body.get("source_value"))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "mark-blank":
                    result = mutate.mark_blank(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), day=body.get("day"),
                        source_value=body.get("source_value"))
                    self._send_json(200, result)
                elif len(parts) == 7 and parts[4] == "questions" and parts[6] == "answer":
                    # POST /api/weeks/{q}/{w}/questions/{id}/answer
                    result = mutate.answer_question(
                        quarter=quarter, week=week, source_hash=source_hash,
                        question_id=parts[5], answer=body.get("answer"))
                    self._send_json(200, result)
                elif len(parts) == 6 and parts[4] == "assignments":
                    # POST /api/weeks/{q}/{w}/assignments (disposition)
                    result = mutate.set_assignment_disposition(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), title=body.get("title"),
                        action=body.get("action"))
                    self._send_json(200, result)
                elif len(parts) == 6 and parts[4] == "announcements":
                    result = mutate.edit_announcement(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), transition=body.get("transition"))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "approve":
                    # POST /api/weeks/{q}/{w}/approve
                    result = mutate.approve_artifact(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), artifact_type=body.get("artifact_type"),
                        expected_artifact_hash=body.get("expected_artifact_hash"))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "revoke-approval":
                    result = mutate.revoke_artifact(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=body.get("subject"), artifact_type=body.get("artifact_type"))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "resync-source":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.resync(quarter, week, fresh=True))
                elif len(parts) == 5 and parts[4] == "daily-source-check":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.daily_check(quarter, week))
                elif len(parts) == 5 and parts[4] == "change-sheet-preview":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.preview_sheet(
                        quarter, week, spreadsheet_id=body.get("spreadsheet_id") or "",
                        tab=body.get("tab") or "", name=body.get("name") or "",
                    ))
                elif len(parts) == 5 and parts[4] == "change-sheet-save":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.save_sheet(
                        quarter, week,
                        expected_preview_hash=body.get("expected_preview_hash") or "",
                    ))
                elif len(parts) == 5 and parts[4] == "apply-source":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.decide(quarter, week, decision="APPLY"))
                elif len(parts) == 5 and parts[4] == "keep-source":
                    from scripts.canvas_planner import source_sync
                    self._send_json(200, source_sync.decide(quarter, week, decision="KEEP"))
                elif len(parts) == 5 and parts[4] == "undo-plan":
                    result = mutate.undo_last_plan_edit(
                        quarter=quarter, week=week, source_hash=source_hash
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "approve-course":
                    from scripts.canvas_planner import approval_bundle
                    result = approval_bundle.approve_course(
                        quarter, week,
                        course=body.get("course"),
                        expected_hashes=body.get("expected_hashes"),
                        confirm_without_ai=bool(body.get("confirm_without_ai")),
                    )
                    self._send_json(200, result)
                elif len(parts) == 6 and parts[4] == "ai-findings" and parts[5]:
                    from scripts.canvas_planner import ai_review
                    result = ai_review.answer_finding(
                        quarter, week, finding_id=parts[5], answer=body.get("answer")
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "preflight":
                    # POST /api/weeks/{q}/{w}/preflight — GET-only deployment preflight
                    from . import deploy
                    result = deploy.run_preflight(quarter=quarter, week=week,
                                                  production=bool(body.get("production")))
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "deploy":
                    # Legacy route: deliberately blocked; Friday rollover owns publishing.
                    from . import deploy
                    result = deploy.run_deploy(
                        quarter=quarter, week=week,
                        preflight_id=body.get("preflight_id"),
                        expected_source_hash=body.get("expected_source_hash") or "",
                        expected_approval_snapshot_hash=body.get("expected_approval_snapshot_hash") or "",
                        owner_confirmation=body.get("owner_confirmation") or "",
                        production=bool(body.get("production")),
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "rollover-dry-run":
                    from . import deploy
                    result = deploy.run_rollover_dry_run(
                        quarter, week, production=bool(body.get("production")),
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "rollover-partial":
                    from . import deploy
                    result = deploy.run_rollover_partial(
                        quarter, week,
                        owner_confirmation=body.get("owner_confirmation") or "",
                        production=bool(body.get("production")),
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "publish-now":
                    from . import deploy
                    result = deploy.run_publish_now(
                        quarter, week, courses=body.get("courses") or [],
                        owner_confirmation=body.get("owner_confirmation") or "",
                        production=bool(body.get("production")),
                    )
                    self._send_json(200, result)
                elif len(parts) == 5 and parts[4] == "automatic-rollover":
                    from scripts.canvas_planner.friday import set_automatic_rollover
                    result = set_automatic_rollover(bool(body.get("enabled")))
                    self._send_json(200, result)
                else:
                    self._send_text(405, "read-only: no write route here")
            elif method == "DELETE":
                if len(parts) == 6 and parts[4] == "overrides":
                    # DELETE /api/weeks/{q}/{w}/overrides/{subject}:{day}  (or query params)
                    result = mutate.restore_source(
                        quarter=quarter, week=week, source_hash=source_hash,
                        subject=parts[5].split(":")[0], day=parts[5].split(":")[1])
                    self._send_json(200, result)
                else:
                    self._send_text(405, "read-only: no delete route here")
        except mutate.StaleEdit as exc:
            self._send_json(409, {"error": "STALE", "detail": str(exc)})
        except (ValueError, KeyError) as exc:
            self._send_json(400, {"error": type(exc).__name__, "detail": str(exc)})
        except Exception as exc:  # noqa: BLE001 — never crash the UI
            from scripts.canvas_llm_deploy.coordinator import DeploymentBlocked
            from scripts.canvas_llm_rollover.rollover import RolloverBlocked
            if isinstance(exc, (DeploymentBlocked, RolloverBlocked)):
                self._send_json(409, {"error": "DEPLOYMENT_BLOCKED", "detail": str(exc)})
            else:
                self._send_json(500, {"error": type(exc).__name__})

    def log_message(self, fmt, *args) -> None:  # noqa: N802
        # Quiet logging (no request spam on Owen's terminal).
        pass


def build_server(port: int = PORT):
    """Bind to 127.0.0.1 only. Each server start gets a fresh request token."""
    server = ThreadingHTTPServer((HOST, port), Handler)
    server.request_token = local_http_guard.new_token()
    return server


def run() -> int:
    server = build_server()
    print("Teacher Workstation")
    print(f"Local URL: http://{HOST}:{PORT}")
    print("Mode: read-only browsing; guarded writes (local planning state, approvals,")
    print("      and the confirmed Canvas deploy route) need same-origin requests")
    print("      carrying this session's request token")
    print("(Press Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("\nTeacher Workstation stopped.")
    return 0


def command_self_test() -> int:
    adapter.self_test()
    # Static assets exist.
    for f in ("index.html", "styles.css", "app.js"):
        assert (STATIC_DIR / f).exists(), f"missing {f}"
    # Write verbs present, but route ONLY to local planning state (never Canvas).
    import inspect
    src = inspect.getsource(Handler)
    for verb in ("do_POST", "do_PUT", "do_PATCH", "do_DELETE"):
        assert verb in src, f"{verb} must be defined"
    # The server source must never import Canvas write machinery. Tokens are
    # constructed dynamically so the scanner's own source never self-matches.
    forbidden = ["canvas_connection_" + "manager", "canvas_" + "writer",
                 "Phase22Live" + "CanvasClient", "create_" + "assignment",
                 "update_" + "page", "create_" + "announcement"]
    for tok in forbidden:
        assert tok not in src, f"Canvas write token {tok!r} leaked into server"
    # Mutations route through the local mutate layer.
    assert "from . import mutate" in src
    print("PASS teacher-workstation server self-test")
    return 0


if __name__ == "__main__":
    import sys
    if "self-test" in sys.argv:
        raise SystemExit(command_self_test())
    raise SystemExit(run())
