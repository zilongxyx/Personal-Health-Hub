"""ASGI authorization proxy, to be deployed separately from the outbound-only Muse VM.

No production deployment, AI/model integration, or database login provisioning is
performed by importing this module. The browser sees only job IDs and candidates;
the device receives neither user JWTs nor database credentials nor raw tickets.
"""
from collections import defaultdict, deque
from ipaddress import ip_address, ip_network
from threading import Lock
from time import monotonic
from uuid import UUID
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from app.services.muse_authorization import (
    ACTION, AuthorizationDenied, DeviceDenied, DeviceVerifier, MealCandidate,
    MuseAuthorizationService,
)


class GrantRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    meal_id: UUID
    device_id: str
    action: str


class ResultRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    execute_id: UUID
    candidate: MealCandidate


def create_app(service: MuseAuthorizationService, devices: DeviceVerifier,
               allowed_origins: set[str], require_https: bool = True,
               trusted_proxy_cidrs: tuple[str, ...] = (),
               external_hostname: str | None = None,
               rate_limit_per_minute: int = 120) -> FastAPI:
    networks = tuple(ip_network(part, strict=False) for part in trusted_proxy_cidrs)
    if any(network.prefixlen != network.max_prefixlen for network in networks):
        raise ValueError('trusted proxy requires exact /32 or /128 peer IP')
    if not 1 <= rate_limit_per_minute <= 600:
        raise ValueError('invalid application request limit')
    # Render Free runs one instance; this in-process rate limit is an additional
    # guard, not a substitute for multi-instance shared limits / platform WAF.
    attempts: dict[str, deque[float]] = defaultdict(deque)
    attempt_lock = Lock()
    app = FastAPI(title='Personal Health Hub authorization proxy',
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=sorted(allowed_origins),
                       allow_credentials=False, allow_methods=['GET', 'POST', 'DELETE'],
                       allow_headers=['Authorization', 'Content-Type', 'X-Device-Id',
                                      'X-Device-Timestamp', 'X-Device-Nonce', 'X-Device-Signature'])

    @app.middleware('http')
    async def transport_guard(request: Request, call_next):
        # Liveness is intentionally public, constant and does not probe DB/secrets.
        if request.url.path == '/healthz' and request.method in ('GET', 'HEAD'):
            return await call_next(request)
        peer = request.client.host if request.client else ''
        try:
            trusted = bool(networks) and any(ip_address(peer) in network for network in networks)
        except ValueError:
            trusted = False
        forwarded = request.headers.getlist('x-forwarded-proto')
        if require_https and request.url.scheme != 'https':
            if not (trusted and forwarded == ['https']):
                return JSONResponse({'detail': 'HTTPS required'}, status_code=403)
        if external_hostname and request.headers.get('host') != external_hostname:
            return JSONResponse({'detail': 'host denied'}, status_code=403)
        # Do not derive identity from X-Forwarded-For or unverified device IDs.
        # Global cap also prevents an attacker evading per-peer limits via headers.
        now = monotonic()
        with attempt_lock:
            for key, limit in (('global', rate_limit_per_minute * 4),
                               (f'peer:{peer}', rate_limit_per_minute)):
                recent = attempts[key]
                while recent and recent[0] <= now - 60:
                    recent.popleft()
                if len(recent) >= limit:
                    return JSONResponse({'detail': 'rate limited'}, status_code=429,
                                        headers={'Retry-After': '60'})
            attempts['global'].append(now)
            attempts[f'peer:{peer}'].append(now)
            if len(attempts) > 2048:
                for key in list(attempts):
                    if not attempts[key] or attempts[key][-1] <= now - 60:
                        attempts.pop(key, None)
        origin = request.headers.get('origin')
        if origin and origin not in allowed_origins:
            return JSONResponse({'detail': 'origin denied'}, status_code=403)
        declared_length = request.headers.get('content-length', '')
        if declared_length.isdecimal() and int(declared_length) > 65536:
            return JSONResponse({'detail': 'request body too large'}, status_code=413)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                return JSONResponse({'detail': 'request body too large'}, status_code=413)
            raw.extend(chunk)
        # Starlette CachedRequest replays _body to downstream FastAPI after
        # the stream has been consumed, including chunked GET/DELETE requests.
        request._body = bytes(raw)
        return await call_next(request)

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        return {'status': 'ok'}

    def user_token(authorization: str | None) -> str:
        if not authorization or not authorization.startswith('Bearer ') or len(authorization) <= 7:
            raise HTTPException(401, 'user authentication required')
        return authorization[7:]

    async def verify_device(request: Request) -> tuple[str, bytes]:
        device_id = request.headers.get('X-Device-Id', '')
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                raise HTTPException(413, 'request body too large')
            raw.extend(chunk)
        body = bytes(raw)
        try:
            await run_in_threadpool(devices.verify, device_id,
                request.headers.get('X-Device-Timestamp', ''),
                request.headers.get('X-Device-Nonce', ''),
                request.headers.get('X-Device-Signature', ''),
                request.method, request.url.path, body)
        except (DeviceDenied, ValueError):
            raise HTTPException(403, 'device authentication denied') from None
        except Exception:
            raise HTTPException(503, 'device authentication unavailable') from None
        return device_id, body

    @app.post('/v1/meal-analysis/grants', status_code=201)
    def issue(body: GrantRequest, authorization: str | None = Header(default=None)):
        token = user_token(authorization)
        try:
            job_id = service.issue(token, body.meal_id, body.device_id, body.action)
            # Never lose an already-activated job ID when the follow-up status fetch
            # fails (e.g. JWT expires immediately after the issuance succeeds).
            try:
                status = service.status(token, job_id)
            except Exception:
                status = {}
            return {'job_id': str(job_id), 'status': status.get('status', 'issued'),
                    'expires_at': status.get('expires_at')}
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis request denied') from None
        except Exception:
            raise HTTPException(503, 'analysis authorization unavailable') from None

    @app.delete('/v1/meal-analysis/grants/{job_id}')
    def revoke(job_id: UUID, authorization: str | None = Header(default=None)):
        token = user_token(authorization)
        try:
            revoked = service.revoke(token, job_id)
            status = service.status(token, job_id)
            return {**status, 'revoked': revoked}
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis request denied') from None
        except Exception:
            raise HTTPException(503, 'analysis authorization unavailable') from None

    @app.get('/v1/meal-analysis/grants/{job_id}')
    def status(job_id: UUID, authorization: str | None = Header(default=None)):
        token = user_token(authorization)
        try:
            return service.status(token, job_id)
        except AuthorizationDenied:
            raise HTTPException(404, 'analysis job unavailable') from None
        except Exception:
            raise HTTPException(503, 'analysis authorization unavailable') from None

    @app.get('/v1/device/jobs/next')
    async def next_job(request: Request):
        device_id, _ = await verify_device(request)
        try:
            job_id = await run_in_threadpool(service.next_job, device_id)
            return {'job_id': str(job_id) if job_id else None}
        except Exception:
            raise HTTPException(503, 'analysis queue unavailable') from None

    @app.post('/v1/device/jobs/{job_id}/claim')
    async def claim(job_id: UUID, request: Request):
        device_id, _ = await verify_device(request)
        try:
            result = await run_in_threadpool(service.claim, job_id, device_id)
            return {key: result[key] for key in ('job_id', 'execute_id', 'lease_expires_at', 'action')}
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis job unavailable') from None
        except Exception:
            raise HTTPException(503, 'analysis claim unavailable') from None

    @app.get('/v1/device/jobs/{job_id}/executions/{execute_id}/access')
    async def access(job_id: UUID, execute_id: UUID, request: Request):
        device_id, _ = await verify_device(request)
        try:
            if not await run_in_threadpool(service.store.can_access, job_id, device_id, execute_id):
                raise AuthorizationDenied('analysis job unavailable')
            return {'allowed': True}  # No meal fields or photograph bytes.
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis job unavailable') from None
        except Exception:
            raise HTTPException(503, 'analysis access unavailable') from None

    @app.post('/v1/device/jobs/{job_id}/result')
    async def result(job_id: UUID, request: Request):
        device_id, raw = await verify_device(request)
        try:
            body = ResultRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422, 'invalid candidate result') from None
        try:
            await run_in_threadpool(service.submit, job_id, device_id,
                                    body.execute_id, body.candidate)
            return {'accepted': True, 'status': 'pending_user_confirmation'}
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis job unavailable') from None
        except Exception:
            raise HTTPException(503, 'analysis result unavailable') from None

    return app
