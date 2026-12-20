"""HTTP wiring for the Exposure service (spec sections 4 and 5).

`app.main` is the whole HTTP surface: it reads each request's bearer token, JSON
body, `Idempotency-Key` header and query parameters, calls `Service`, and writes
the answer in the spec's shape. Validation order, permissions, idempotency,
stale days and state belong to the core (`app.service`), which raises `ApiError`;
this layer maps every `ApiError` to `{"error": {"code", "message"}}` with the
core's status, and nothing else interprets a failure.

Route handlers are async and run the blocking core on the threadpool, so up to
50 requests can be in flight at once (spec section 2) without one fsyncing
request blocking another's response.
"""
from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Callable

from anyio.to_thread import current_default_thread_limiter
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import ApiError, Service

logger = logging.getLogger("exposure.http")


DASHBOARD_HTML = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Exposure dashboard</title></head>
<body>
<input data-testid="dashboard-token" id="dashboard-token" type="text" placeholder="ops token"/>
<button data-testid="dashboard-open" id="dashboard-open">Open</button>
<button data-testid="dashboard-refresh" id="dashboard-refresh">Refresh</button>
<div data-testid="dashboard-error" id="dashboard-error" style="display:none"></div>
<div id="summary-wrap" style="display:none">
  <span data-testid="summary-day" id="summary-day"></span>
  <span data-testid="summary-open-exposures" id="summary-open-exposures"></span>
  <span data-testid="summary-overdue" id="summary-overdue"></span>
  <span data-testid="summary-exploited-open" id="summary-exploited-open"></span>
  <span data-testid="summary-risk" id="summary-risk"></span>
</div>
<select data-testid="exposures-ecosystem" id="exposures-ecosystem">
  <option value=""></option>
  <option value="plain"></option>
  <option value="wren"></option>
  <option value="heron"></option>
  <option value="crane"></option>
</select>
<div data-testid="exposures" id="exposures"></div>
<script>
function tokenValue() { return document.getElementById('dashboard-token').value; }
function ecosystemValue() { return document.getElementById('exposures-ecosystem').value; }
function hideError() {
  var el = document.getElementById('dashboard-error');
  el.textContent = '';
  el.style.display = 'none';
}
function showError(msg) {
  document.getElementById('summary-wrap').style.display = 'none';
  document.getElementById('exposures').innerHTML = '';
  var el = document.getElementById('dashboard-error');
  el.textContent = msg;
  el.style.display = 'block';
}
function field(prefix, name, value) {
  var el = document.createElement('div');
  el.setAttribute('data-testid', prefix + '-' + name);
  el.textContent = String(value);
  return el;
}
async function loadFleet() {
  hideError();
  var t = tokenValue();
  if (!t) { showError('enter the ops token'); return; }
  var headers = {'Authorization': 'Bearer ' + t};
  try {
    var summaryResp = await fetch('/summary', {headers: headers});
    if (!summaryResp.ok) { showError('token is not the ops token'); return; }
    var summary = await summaryResp.json();
    document.getElementById('summary-day').textContent = String(summary.day);
    document.getElementById('summary-open-exposures').textContent = String(summary.open_exposures);
    document.getElementById('summary-overdue').textContent = String(summary.overdue);
    document.getElementById('summary-exploited-open').textContent = String(summary.exploited_open);
    document.getElementById('summary-risk').textContent = String(summary.risk);
    document.getElementById('summary-wrap').style.display = 'block';
    var params = new URLSearchParams();
    if (ecosystemValue()) { params.set('ecosystem', ecosystemValue()); }
    params.set('limit', '50');
    var expResp = await fetch('/exposures?' + params.toString(), {headers: headers});
    if (!expResp.ok) { showError('token is not the ops token'); return; }
    var data = await expResp.json();
    var container = document.getElementById('exposures');
    container.innerHTML = '';
    for (var e of data.exposures.slice(0, 50)) {
      var id = 'exposure-' + e.deployment_id + '/' + e.advisory_id;
      var row = document.createElement('div');
      row.setAttribute('data-testid', id);
      var pkg = field(id, 'package', e.ecosystem + ' ' + e.package);
      var ver = field(id, 'version', e.version);
      var due = field(id, 'due', e.fix_by);
      var state = field(id, 'state',
                        e.exploited ? 'exploited' : (e.overdue ? 'overdue' : 'open'));
      row.appendChild(pkg); row.appendChild(ver); row.appendChild(due); row.appendChild(state);
      container.appendChild(row);
    }
  } catch (err) {
    showError('could not read the fleet');
  }
}
document.getElementById('dashboard-open').addEventListener('click', loadFleet);
document.getElementById('dashboard-refresh').addEventListener('click', loadFleet);
document.getElementById('exposures-ecosystem').addEventListener('change', loadFleet);
</script>
</body>
</html>
"""
service = Service()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Widen the threadpool past the 50 in-flight requests of spec section 2."""
    current_default_thread_limiter().total_tokens = 64
    yield


app = FastAPI(title="Exposure", docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)


# ---- request side -----------------------------------------------------------------

def _bearer(request: Request) -> str | None:
    """The token of `Authorization: Bearer <token>`, else None (spec section 5).

    A missing or malformed header yields None, which the core answers 401 to;
    the token itself is only ever compared against the core's own map.
    """
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, space, token = header.partition(" ")
    if not space or scheme.lower() != "bearer" or token == "":
        return None
    return token


async def _body(request: Request) -> Any:
    """The request body as JSON, or None when it is absent or not JSON.

    The core turns None into the spec's 422 validation_failed, after the token,
    permission and path-id checks that come before the body in section 4.
    """
    raw = await request.body()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _idempotency_key(request: Request) -> str | None:
    """The `Idempotency-Key` header, or None; the core enforces 1..200 (§12)."""
    return request.headers.get("idempotency-key")


# ---- response side ----------------------------------------------------------------

def _send(result: Any) -> Response:
    """A core result as its HTTP response: None -> 204, (status, body) -> status."""
    if result is None:
        return Response(status_code=204)
    if isinstance(result, tuple):
        status, payload = result
        return JSONResponse(payload, status_code=status)
    return JSONResponse(result)


async def _call(fn: Callable[..., Any], *args: Any) -> Response:
    """Run one core method off the event loop and map its outcome to a response."""
    try:
        result = await run_in_threadpool(fn, *args)
    except ApiError as exc:
        return JSONResponse(exc.to_body(), status_code=exc.status)
    return _send(result)


# ---- test surface (no token, spec section 4) --------------------------------------

@app.get("/health")
async def health() -> Response:
    """200 once the service is ready."""
    return JSONResponse(service.health())


@app.post("/_test/reset")
async def reset(request: Request) -> Response:
    """Replace all state with the given body; 204, or 422 with nothing changed."""
    return await _call(service.reset, await _body(request))


@app.get("/_test/export")
async def export() -> Response:
    """The whole state as a document `/_test/import` accepts back."""
    return await _call(service.export_state)


@app.post("/_test/import")
async def import_state(request: Request) -> Response:
    """Restore a document this service exported; 204, or 422 changing nothing."""
    return await _call(service.import_state, await _body(request))


# ---- callers (spec section 5) -----------------------------------------------------

@app.post("/tokens")
async def issue_token(request: Request) -> Response:
    """ops: a new token for feed, scanner or a team."""
    return await _call(service.rotate_token, _bearer(request), await _body(request),
                       _idempotency_key(request))


# ---- releases and advisories (spec sections 6 and 7) -------------------------------

@app.post("/releases")
async def publish_release(request: Request) -> Response:
    """feed: a released package version."""
    return await _call(service.release, _bearer(request), await _body(request),
                       _idempotency_key(request))


@app.post("/advisories")
async def publish_advisory(request: Request) -> Response:
    """feed: an advisory over a package's version ranges."""
    return await _call(service.create_advisory, _bearer(request), await _body(request),
                       _idempotency_key(request))


@app.post("/advisories/{advisory_id}/exploited")
async def flag_exploited(advisory_id: str, request: Request) -> Response:
    """feed: mark an advisory as exploited on a day."""
    return await _call(service.flag_exploited, _bearer(request), advisory_id,
                       await _body(request), _idempotency_key(request))


@app.get("/advisories/{advisory_id}")
async def get_advisory(advisory_id: str, request: Request) -> Response:
    """ops: one advisory."""
    return await _call(service.get_advisory, _bearer(request), advisory_id)


# ---- deployments and scans (spec section 8) ----------------------------------------

@app.post("/deployments/{deployment_id}/scans")
async def report_scan(deployment_id: str, request: Request) -> Response:
    """scanner: replace what a deployment runs."""
    return await _call(service.scan, _bearer(request), deployment_id,
                       await _body(request), _idempotency_key(request))


@app.get("/deployments/{deployment_id}")
async def get_deployment(deployment_id: str, request: Request) -> Response:
    """team (own) or ops: one deployment and what it runs."""
    return await _call(service.get_deployment, _bearer(request), deployment_id,
                       request.query_params.get("as_of"))


@app.post("/deployments/{deployment_id}/changes")
async def change_deployment(deployment_id: str, request: Request) -> Response:
    """ops: new criticality and/or windows for a deployment."""
    return await _call(service.change_deployment, _bearer(request), deployment_id,
                       await _body(request), _idempotency_key(request))


# ---- exposures, plans, summary (spec sections 9 to 11) ------------------------------

@app.get("/exposures")
async def list_exposures(request: Request) -> Response:
    """team (own) or ops: open exposures, ordered and paged."""
    query = request.query_params
    return await _call(service.list_exposures, _bearer(request),
                       query.get("deployment_id"), query.get("ecosystem"),
                       query.get("limit"), query.get("after"), query.get("as_of"))


@app.post("/plans")
async def create_plan(request: Request) -> Response:
    """ops: the upgrade plan for a day."""
    return await _call(service.create_plan, _bearer(request), await _body(request),
                       _idempotency_key(request))


@app.get("/summary")
async def summary(request: Request) -> Response:
    """ops: the fleet's open exposures, overdue, exploited and risk."""
    return await _call(service.summary, _bearer(request),
                       request.query_params.get("as_of"))


@app.post("/yanks")
async def yank_release(request: Request) -> Response:
    """feed: yank a release."""
    return await _call(service.yank, _bearer(request), await _body(request),
                       _idempotency_key(request))


@app.post("/freezes")
async def freeze_deployment(request: Request) -> Response:
    """team (own) or ops: freeze a deployment."""
    return await _call(service.freeze, _bearer(request), await _body(request),
                       _idempotency_key(request))


@app.post("/snoozes")
async def create_snooze(request: Request) -> Response:
    """team (own) or ops: snozzle an advisory on a deployment until a day.

    Body: {deployment_id, advisory_id, until, day}
    Idempotency-Key header.
    Unknown/other-team deployment => 404.
    Advisory not exposed on that deployment => 409 not_exposed.
    """
    body = await _body(request)
    idem_key = _idempotency_key(request)
    return await _call(service.create_snooze, _bearer(request), body, idem_key)


@app.post("/acknowledgements")
async def create_acknowledgement(request: Request) -> Response:
    """team (own) or ops: acknowledge an advisory on a deployment.

    Body: {deployment_id, advisory_id, reason, day}
    Idempotency-Key header.
    Unknown/other-team deployment => 404.
    Advisory not exposed on that deployment => 409 not_exposed.
    Duplicate deployment+advisory => 409 already_acknowledged.
    """
    body = await _body(request)
    idem_key = _idempotency_key(request)
    return await _call(service.create_acknowledgement, _bearer(request), body, idem_key)


@app.get("/dashboard")
async def dashboard() -> Response:
    """The operations dashboard: server-rendered HTML, no token."""
    return HTMLResponse(DASHBOARD_HTML)


# ---- failure envelopes (spec section 4) --------------------------------------------

@app.exception_handler(ApiError)
async def api_error(_request: Request, exc: ApiError) -> Response:
    """Anything the core raises outside `_call` still answers in spec shape."""
    return JSONResponse(exc.to_body(), status_code=exc.status)


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, exc: StarletteHTTPException) -> Response:
    """An unrouted path or method answers as the spec's error envelope."""
    code = "not_found" if exc.status_code == 404 else "method_not_allowed"
    if exc.status_code < 400:
        return Response(status_code=exc.status_code)
    return JSONResponse({"error": {"code": code, "message": code}},
                        status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def request_validation_error(_request: Request,
                                   _exc: RequestValidationError) -> Response:
    """Pydantic rejections, had any route used pydantic: 422 validation_failed."""
    return JSONResponse({"error": {"code": "validation_failed",
                                   "message": "validation_failed"}}, status_code=422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> Response:
    """Never answer a bare stack trace; log it and keep the envelope."""
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"error": {"code": "internal_error", "message": str(exc)}},
                        status_code=500)
