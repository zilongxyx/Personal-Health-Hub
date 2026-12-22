"""Independent user authorization and Muse device-proof boundary (not a model client).

No user JWT, refresh token, ticket, photo URL, or database superuser key is handed
back to Muse. The trusted HTTPS proxy alone owns its ticket HMAC key and narrow
PostgreSQL login; the Muse VM holds only its own per-device signing key.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import re
import time
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID, uuid4
import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

ACTION = 'analyze_existing_meal'
_NONCE = re.compile(r'^[A-Za-z0-9_-]{22,128}$')
_SIGNATURE = re.compile(r'^[0-9a-f]{64}$')
_FORBIDDEN_CANDIDATE = re.compile(r'(https?://|www[.]|bearer|token|secret|service.role|eyJ[A-Za-z0-9_-]{20})', re.I)


class AuthorizationDenied(Exception):
    """A generic failure that never exposes whether another user's job exists."""


class DeviceDenied(AuthorizationDenied):
    pass


class MealCandidateFood(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    food_name: str = Field(min_length=1, max_length=200)
    estimated_weight_g: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)
    calories: float = Field(ge=0, le=10000, allow_inf_nan=False)
    protein: float = Field(ge=0, le=10000, allow_inf_nan=False)
    carbs: float = Field(ge=0, le=10000, allow_inf_nan=False)
    fat: float = Field(ge=0, le=10000, allow_inf_nan=False)
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    estimated: bool = True

    @field_validator('food_name')
    @classmethod
    def no_url_or_token_in_food(cls, value: str) -> str:
        if _FORBIDDEN_CANDIDATE.search(value):
            raise ValueError('candidate text cannot contain URLs or credentials')
        return value


class MealCandidate(BaseModel):
    """An unconfirmed estimate; this schema intentionally has no meal write command."""
    model_config = ConfigDict(extra='forbid')
    foods: list[MealCandidateFood] = Field(min_length=1, max_length=20)
    summary: str = Field(default='', max_length=2000)

    @field_validator('summary')
    @classmethod
    def no_url_or_token_in_summary(cls, value: str) -> str:
        if _FORBIDDEN_CANDIDATE.search(value):
            raise ValueError('candidate text cannot contain URLs or credentials')
        return value


class JobStore(Protocol):
    def authenticate_user(self, jwt: str) -> UUID: ...
    def issue(self, jwt: str, grant_id: UUID, meal_id: UUID, device_id: str,
              ticket_hash: bytes) -> UUID: ...
    def revoke(self, jwt: str, job_id: UUID) -> bool: ...
    def status(self, jwt: str, job_id: UUID) -> dict: ...
    def device_enabled(self, device_id: str) -> bool: ...
    def consume_device_nonce(self, device_id: str, nonce: str) -> bool: ...
    def next_job(self, device_id: str) -> UUID | None: ...
    def grant_identity(self, job_id: UUID, device_id: str) -> tuple[UUID, str] | None: ...
    def claim(self, job_id: UUID, device_id: str, ticket: bytes) -> dict | None: ...
    def can_access(self, job_id: UUID, device_id: str, execute_id: UUID) -> bool: ...
    def submit(self, job_id: UUID, device_id: str, execute_id: UUID,
               candidate: dict) -> bool: ...


@dataclass(frozen=True, repr=False)
class TicketDeriver:
    secret: bytes

    def __post_init__(self):
        if len(self.secret) < 32:
            raise ValueError('server-only ticket secret must contain at least 32 bytes')

    def ticket(self, grant_id: UUID, device_id: str, action: str = ACTION) -> bytes:
        message = f'phh-meal-v1|{grant_id}|{device_id}|{action}'.encode('utf-8')
        return hmac.new(self.secret, message, hashlib.sha256).digest()

    def digest(self, grant_id: UUID, device_id: str, action: str = ACTION) -> bytes:
        return hashlib.sha256(self.ticket(grant_id, device_id, action)).digest()


class DeviceVerifier:
    def __init__(self, keys: dict[str, bytes], store: JobStore,
                 disabled: set[str] | None = None, clock=time.time):
        if not keys or any(len(k) < 32 for k in keys.values()):
            raise ValueError('independent device signing keys of at least 32 bytes required')
        self._keys = keys
        self._store = store
        self._disabled = disabled or set()
        self._clock = clock

    @staticmethod
    def message(device_id: str, timestamp: str, nonce: str,
                method: str, path: str, body: bytes) -> bytes:
        body_hash = hashlib.sha256(body).hexdigest()
        return f'phh-device-v1\n{device_id}\n{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{body_hash}'.encode('utf-8')

    def verify(self, device_id: str, timestamp: str, nonce: str,
               signature: str, method: str, path: str, body: bytes) -> None:
        key = self._keys.get(device_id)
        if key is None or device_id in self._disabled or not _NONCE.fullmatch(nonce):
            raise DeviceDenied('device authentication denied')
        try:
            moment = int(timestamp)
        except (ValueError, TypeError):
            raise DeviceDenied('device authentication denied') from None
        if abs(self._clock() - moment) > 60 or not _SIGNATURE.fullmatch(signature):
            raise DeviceDenied('device authentication denied')
        expected = hmac.new(key, self.message(device_id, timestamp, nonce, method, path, body),
                            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise DeviceDenied('device authentication denied')
        # Query the durable operator kill switch on EVERY request (no stale per-process cache).
        if not self._store.device_enabled(device_id):
            raise DeviceDenied('device authentication denied')
        # DB unique nonce persists across proxy processes/restarts; fail closed on DB errors.
        if not self._store.consume_device_nonce(device_id, nonce):
            raise DeviceDenied('device authentication denied')


@dataclass(frozen=True, repr=False)
class DeviceApiKeyRecord:
    """Server-side metadata only; no plaintext device API Key is stored here."""
    key_id: str
    device_id: str
    digest_hex: str
    not_before: int
    expires_at: int
    revoked: bool = False


class DeviceApiKeyVerifier:
    """Header-agnostic verifier; HTTP connector format is deliberately separate.

    Replay detection rejects the SAME nonce. Unlike HMAC, a stolen bearer API Key
    can sign neither method nor body, and an attacker can invent fresh nonces.
    """
    def __init__(self, records: tuple[DeviceApiKeyRecord, ...], store: JobStore,
                 disabled: set[str] | None = None, clock=time.time):
        if not records or len({r.key_id for r in records}) != len(records):
            raise ValueError('unique device API Key records required')
        if len({r.digest_hex for r in records}) != len(records):
            raise ValueError('device API Key digest must not be shared')
        if any(not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', r.device_id)
               or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', r.key_id)
               or not re.fullmatch(r'[0-9a-f]{64}', r.digest_hex)
               or type(r.not_before) is not int or type(r.expires_at) is not int
               or r.not_before <= 0 or r.expires_at <= r.not_before
               or type(r.revoked) is not bool for r in records):
            raise ValueError('invalid device API Key metadata')
        self._records = records
        self._store = store
        self._disabled = disabled or set()
        self._clock = clock

    def verify(self, device_id: str, api_key: str, timestamp: str, nonce: str) -> None:
        if (not isinstance(api_key, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', api_key)
            or not isinstance(nonce, str) or not _NONCE.fullmatch(nonce)
            or not isinstance(device_id, str) or device_id in self._disabled):
            raise DeviceDenied('device authentication denied')
        try:
            moment = int(timestamp)
        except (ValueError, TypeError):
            raise DeviceDenied('device authentication denied') from None
        now = self._clock()
        if abs(now - moment) > 60:
            raise DeviceDenied('device authentication denied')
        digest = hashlib.sha256(api_key.encode('ascii')).hexdigest()
        if not any(r.device_id == device_id and not r.revoked
                   and r.not_before <= now < r.expires_at
                   and hmac.compare_digest(digest, r.digest_hex)
                   for r in self._records):
            raise DeviceDenied('device authentication denied')
        # Same durable gate and persistent nonce storage as HMAC mode.
        if not self._store.device_enabled(device_id):
            raise DeviceDenied('device authentication denied')
        if not self._store.consume_device_nonce(device_id, nonce):
            raise DeviceDenied('device authentication denied')


class MuseAuthorizationService:
    def __init__(self, store: JobStore, ticket_deriver: TicketDeriver,
                 allowed_devices: set[str]):
        self.store = store
        self.tickets = ticket_deriver
        self.allowed_devices = allowed_devices

    def authenticate_user(self, user_jwt: str) -> UUID:
        return self.store.authenticate_user(user_jwt)

    def issue(self, user_jwt: str, meal_id: UUID, device_id: str,
              action: str = ACTION) -> UUID:
        if (action != ACTION or device_id not in self.allowed_devices
            or not self.store.device_enabled(device_id)):
            raise AuthorizationDenied('invalid analysis request')
        grant_id = uuid4()
        digest = self.tickets.digest(grant_id, device_id, action)
        return self.store.issue(user_jwt, grant_id, meal_id, device_id, digest)

    def revoke(self, user_jwt: str, job_id: UUID) -> bool:
        return self.store.revoke(user_jwt, job_id)

    def status(self, user_jwt: str, job_id: UUID) -> dict:
        return self.store.status(user_jwt, job_id)

    def next_job(self, device_id: str) -> UUID | None:
        return self.store.next_job(device_id)

    def claim(self, job_id: UUID, device_id: str) -> dict:
        identity = self.store.grant_identity(job_id, device_id)
        if identity is None:
            raise AuthorizationDenied('analysis job unavailable')
        grant_id, action = identity
        if action != ACTION:
            raise AuthorizationDenied('analysis job unavailable')
        result = self.store.claim(job_id, device_id, self.tickets.ticket(grant_id, device_id, action))
        if not result:
            raise AuthorizationDenied('analysis job unavailable')
        # No ticket/JWT/service-role key appears in the response.
        return result

    def submit(self, job_id: UUID, device_id: str, execute_id: UUID,
               candidate: MealCandidate) -> bool:
        if not self.store.can_access(job_id, device_id, execute_id):
            raise AuthorizationDenied('analysis job unavailable')
        if not self.store.submit(job_id, device_id, execute_id,
                                 candidate.model_dump(mode='json')):
            raise AuthorizationDenied('analysis job unavailable')
        return True


class SupabaseUserClient:
    """Normal JWT issued by Supabase Auth; never use a backend Secret/Service Role."""
    def __init__(self, url: str, publishable_key: str, client: httpx.Client | None = None):
        target = urlsplit(url)
        if (target.scheme != 'https' or not target.hostname or target.username or target.password
            or target.query or target.fragment or target.path not in ('', '/')):
            raise ValueError('Supabase Auth endpoint must be an HTTPS origin')
        self._base = url.rstrip('/')
        self._public_key = publishable_key
        self._client = client or httpx.Client(timeout=10.0, follow_redirects=False, trust_env=False)
        self._own_client = client is None

    def close(self):
        if self._own_client:
            self._client.close()

    def verify_user(self, jwt: str) -> UUID:
        response = self._client.get(self._base + '/auth/v1/user',
            headers={'apikey': self._public_key, 'Authorization': 'Bearer ' + jwt},
            follow_redirects=False)
        if response.status_code != 200:
            raise AuthorizationDenied('user authentication required')
        return UUID(response.json()['id'])

    def rpc(self, jwt: str, name: str, arguments: dict):
        if name not in {'issue_meal_analysis_grant', 'revoke_meal_analysis_grant',
                        'get_meal_analysis_job'}:
            raise ValueError('unsupported user RPC')
        response = self._client.post(self._base + '/rest/v1/rpc/' + name,
            headers={'apikey': self._public_key, 'Authorization': 'Bearer ' + jwt},
            json=arguments, follow_redirects=False)
        if response.status_code >= 400:
            raise AuthorizationDenied('analysis request denied')
        return response.json()
