"""ASGI authorization proxy, to be deployed separately from the outbound-only Muse VM.

No production deployment, AI/model integration, or database login provisioning is
performed by importing this module. The browser sees only job IDs and candidates;
the device receives neither user JWTs nor database credentials nor raw tickets.
"""
from collections import defaultdict, deque
from ipaddress import ip_address, ip_network
import re
from threading import Lock
from time import monotonic
from uuid import UUID
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.concurrency import run_in_threadpool
from app.services.muse_authorization import (
    AuthorizationDenied, DeviceApiKeyVerifier, DeviceDenied, DeviceVerifier,
    MealCandidate, MuseAuthorizationService,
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
               allowed_origins: set[str], transport_mode: str = 'strict_https',
               trusted_proxy_cidrs: tuple[str, ...] = (),
               external_hostname: str | None = None,
               rate_limit_per_minute: int = 120,
               device_api_keys: DeviceApiKeyVerifier | None = None) -> FastAPI:
    if transport_mode not in {'strict_https', 'edge_tls_only'}:
        raise ValueError('unknown transport mode')
    if transport_mode == 'edge_tls_only' and (
        trusted_proxy_cidrs or not external_hostname or not re.fullmatch(
            r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com', external_hostname)
    ):
        raise ValueError('edge_tls_only requires exact Render Host and no trusted proxy CIDRs')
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
        if transport_mode == 'strict_https' and request.url.scheme != 'https':
            try:
                trusted = bool(networks) and any(ip_address(peer) in network for network in networks)
            except ValueError:
                trusted = False
            if not (trusted and request.headers.getlist('x-forwarded-proto') == ['https']):
                return JSONResponse({'detail': 'HTTPS required'}, status_code=403)
        # edge_tls_only intentionally never reads scheme/XFP/XFF/peer to infer TLS:
        # it is valid only behind Render's trusted public HTTPS ingress.
        if external_hostname and request.headers.getlist('host') != [external_hostname]:
            return JSONResponse({'detail': 'host denied'}, status_code=403)
        # Unauthenticated traffic has a bounded global budget. Strict mode also
        # keeps the historical peer budget. Edge mode does NOT identify users by
        # Render's shared/loopback peer, nor by spoofable X-Forwarded-For.
        now = monotonic()
        global_limit = (rate_limit_per_minute if transport_mode == 'edge_tls_only'
                        else rate_limit_per_minute * 4)
        keys = [('global', global_limit)]
        if transport_mode == 'strict_https':
            keys.append((f'peer:{peer}', rate_limit_per_minute))
        with attempt_lock:
            for key, limit in keys:
                recent = attempts[key]
                while recent and recent[0] <= now - 60:
                    recent.popleft()
                if len(recent) >= limit:
                    return JSONResponse({'detail': 'rate limited'}, status_code=429,
                                        headers={'Retry-After': '60'})
            for key, _ in keys:
                attempts[key].append(now)
            if len(attempts) > 2048:
                for key in list(attempts):
                    if not attempts[key] or attempts[key][-1] <= now - 60:
                        attempts.pop(key, None)
        origins = request.headers.getlist('origin')
        if len(origins) > 1 or (origins and origins[0] not in allowed_origins):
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

    def authenticated_limit(request: Request, category: str, identity: str) -> None:
        # Only call after Supabase verified a JWT or DeviceVerifier verified HMAC,
        # timestamp, persistent nonce and current device gate. Raw headers are
        # never rate-limit identities. Every attempt still counts against the
        # global budget, including over-quota valid credentials: otherwise one
        # valid JWT/device key could force unbounded Auth/DB work before 429.
        now = monotonic()
        with attempt_lock:
            recent = attempts[f'{category}:{identity}']
            while recent and recent[0] <= now - 60:
                recent.popleft()
            identity_limit = (max(1, rate_limit_per_minute // 4)
                              if transport_mode == 'edge_tls_only' else rate_limit_per_minute)
            if len(recent) >= identity_limit:
                raise HTTPException(429, 'rate limited', headers={'Retry-After': '60'})
            recent.append(now)

    def authenticated_user(request: Request, jwt: str) -> None:
        try:
            identity = service.authenticate_user(jwt)
        except AuthorizationDenied:
            raise HTTPException(403, 'user authentication required') from None
        except Exception:
            raise HTTPException(503, 'user authentication unavailable') from None
        authenticated_limit(request, 'user', str(identity))

    @app.get('/healthz', include_in_schema=False)
    def healthz():
        return {'status': 'ok'}

    def user_token(request: Request) -> str:
        # Device credentials must never be accepted on owner/JWT endpoints.
        if request.headers.getlist('x-muse-device-key') or request.headers.getlist('x-device-signature'):
            raise HTTPException(403, 'user authentication required')
        authorization = request.headers.getlist('authorization')
        if (len(authorization) != 1 or not authorization[0].startswith('Bearer ')
            or len(authorization[0]) <= 7):
            raise HTTPException(401, 'user authentication required')
        # The browser's exact Origin is a request-boundary check, not a user
        # credential: the Bearer JWT is still verified by Supabase Auth.
        origins = request.headers.getlist('origin')
        if len(origins) != 1 or origins[0] not in allowed_origins:
            raise HTTPException(403, 'origin denied')
        return authorization[0][7:]

    async def verify_device(request: Request) -> tuple[str, bytes]:
        # The credential family is selected by header PRESENCE, never by whether
        # verification succeeds. Mixed credentials, including duplicate headers,
        # fail closed without trying another family (no API Key -> HMAC fallback).
        api_keys = request.headers.getlist('x-muse-device-key')
        signatures = request.headers.getlist('x-device-signature')
        if request.headers.getlist('authorization') or (api_keys and signatures):
            raise HTTPException(403, 'device authentication denied')
        names = ('X-Device-Id', 'X-Device-Timestamp', 'X-Device-Nonce')
        values = [request.headers.getlist(name) for name in names]
        if any(len(parts) != 1 or not parts[0] for parts in values):
            raise HTTPException(403, 'device authentication denied')
        device_id, timestamp, nonce = (parts[0] for parts in values)
        if api_keys:
            if device_api_keys is None or len(api_keys) != 1 or not api_keys[0]:
                raise HTTPException(403, 'device authentication denied')
        elif len(signatures) != 1 or not signatures[0]:
            raise HTTPException(403, 'device authentication denied')
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                raise HTTPException(413, 'request body too large')
            raw.extend(chunk)
        body = bytes(raw)
        try:
            if api_keys:
                await run_in_threadpool(device_api_keys.verify, device_id,
                                        api_keys[0], timestamp, nonce)
            else:
                await run_in_threadpool(devices.verify, device_id,
                    timestamp, nonce, signatures[0], request.method, request.url.path, body)
        except (DeviceDenied, ValueError):
            raise HTTPException(403, 'device authentication denied') from None
        except Exception:
            raise HTTPException(503, 'device authentication unavailable') from None
        authenticated_limit(request, 'device', device_id)
        return device_id, body

    @app.post('/v1/meal-analysis/grants', status_code=201)
    def issue(body: GrantRequest, request: Request):
        token = user_token(request)
        authenticated_user(request, token)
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
    def revoke(job_id: UUID, request: Request):
        token = user_token(request)
        authenticated_user(request, token)
        try:
            revoked = service.revoke(token, job_id)
            status = service.status(token, job_id)
            return {**status, 'revoked': revoked}
        except AuthorizationDenied:
            raise HTTPException(403, 'analysis request denied') from None
        except Exception:
            raise HTTPException(503, 'analysis authorization unavailable') from None

    @app.get('/v1/meal-analysis/grants/{job_id}')
    def status(job_id: UUID, request: Request):
        token = user_token(request)
        authenticated_user(request, token)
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
