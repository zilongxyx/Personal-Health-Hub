"""Muse native-connector transport for the EXISTING synthetic device scenarios.

The platform injects X-Muse-Device-Key into a urllib Request in-place. This
module never reads the key or its surrogate. No database, JWT, ticket, photo,
model invocation, listening socket or uncontrolled redirect is involved.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import secrets
import ssl
import sys
from threading import Lock
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from app.jobs import muse_device_synthetic_client as scenarios

HOST = 'personal-health-hub-muse-proxy-dev.onrender.com'
ORIGIN = 'https://' + HOST
DEVICE = 'muse-vm-dev'
CONNECTOR = 'custom.personal-health-hub'
HELPER_PATH = Path('/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py')
PATHS = (
    ('GET', re.compile(r'/v1/device/jobs/next')),
    ('POST', re.compile(r'/v1/device/jobs/[0-9a-fA-F-]{36}/claim')),
    ('POST', re.compile(r'/v1/device/jobs/[0-9a-fA-F-]{36}/result')),
    ('GET', re.compile(r'/v1/device/jobs/[0-9a-fA-F-]{36}/executions/[0-9a-fA-F-]{36}/access')),
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def load_platform_helpers():
    """Load only the platform's fixed absolute module, never a package lookalike."""
    if not HELPER_PATH.is_file():
        raise RuntimeError('Muse connector helper unavailable')
    if str(HELPER_PATH.parent) not in sys.path:
        sys.path.insert(0, str(HELPER_PATH.parent))
    spec = importlib.util.spec_from_file_location('muse_dynamic_credentials_stage32', HELPER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError('Muse connector helper unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.add_surrogate_to_request, module.read_json_response


class ConnectorTransport:
    def __init__(self, inject, read_json, opener=None, clock=time.time,
                 nonce_factory=lambda: secrets.token_urlsafe(24), sleeper=time.sleep,
                 monotonic_clock=time.monotonic):
        self._inject = inject
        self._read_json = read_json
        self._opener = opener or build_opener(HTTPSHandler(context=ssl.create_default_context()),
                                               NoRedirect())
        self._clock = clock
        self._nonce_factory = nonce_factory
        self._sleep = sleeper
        self._monotonic = monotonic_clock
        self._warm_lock = Lock()
        self._last_warm = None

    def wake_without_credentials(self):
        """Render Free may sleep: warm public liveness BEFORE minting timestamp/nonce.

        Rewarm after 10 minutes in long-lived processes. Never attach a device
        header, surrogate, or authorization to this public GET.
        """
        with self._warm_lock:
            if (self._last_warm is not None and
                self._monotonic() - self._last_warm < 600):
                return
            for attempt in range(2):
                req = Request(ORIGIN + '/healthz', method='GET')
                try:
                    with self._opener.open(req, timeout=75) as response:
                        if (response.status != 200 or
                            json.loads(response.read(2048)) != {'status': 'ok'}):
                            raise RuntimeError('public healthz did not report ok')
                    self._last_warm = self._monotonic()
                    return
                except HTTPError as exc:
                    exc.close()
                    raise RuntimeError('public healthz did not report ok') from None
                except (URLError, TimeoutError, ConnectionError):
                    if attempt == 0:
                        self._sleep(2)
                        continue
                    raise RuntimeError('public healthz unavailable (details suppressed)') from None
            raise RuntimeError('public healthz unavailable (details suppressed)')

    def request(self, origin, device_id, _unused_key, method, path, body=b'', *,
                nonce=None, inject=True, retry=True):
        if (origin != ORIGIN or device_id != DEVICE or method not in {'GET', 'POST'}
            or not isinstance(path, str) or not any(
                method == allowed and pattern.fullmatch(path) for allowed, pattern in PATHS)
            or (method == 'GET' and body)):
            raise RuntimeError('connector request destination or method denied')
        self.wake_without_credentials()
        # A retry creates a BRAND NEW Request and nonce. Only idempotent GET may
        # retry a transport failure, never claim/result POST or an HTTP response.
        for attempt in range(2 if method == 'GET' and retry else 1):
            timestamp = int(self._clock())
            headers = {'X-Device-Id': device_id,
                       'X-Device-Timestamp': str(timestamp),
                       'X-Device-Nonce': nonce if attempt == 0 and nonce else self._nonce_factory(),
                       'Content-Type': 'application/json'}
            req = Request(origin + path, data=body if method == 'POST' else None,
                          headers=headers, method=method)
            if inject:
                self._inject(req, CONNECTOR, allowed_hosts=[HOST])
            # Do not inspect, print or persist the injected Header/surrogate.
            try:
                with self._opener.open(req, timeout=75) as response:
                    return response.status, self._read_json(response)
            except HTTPError as exc:
                code = exc.code
                exc.close()  # Never log a response body or a credential-bearing URL.
                # A late 403 may mean the 60-second timestamp expired during
                # transit/cold start. It MUST NOT be called a gate PASS.
                if code == 403 and abs(self._clock() - timestamp) >= 45:
                    raise RuntimeError('device HTTP 403 indeterminate: timestamp may have expired') from None
                return code, {}
            except (URLError, TimeoutError, ConnectionError):
                if attempt == 0 and method == 'GET' and retry:
                    self._sleep(2)
                    continue
                raise RuntimeError('connector transport unavailable (details suppressed)') from None
        raise RuntimeError('connector transport unavailable (details suppressed)')

    def signed(self, origin, device_id, key, method, path, body=b'', **kwargs):
        if kwargs:
            raise RuntimeError('unexpected connector request options')
        return self.request(origin, device_id, key, method, path, body)

    def missing_key(self, origin, device_id, key, method, path):
        # Tests missing-credential 403 without ever constructing a wrong secret.
        return self.request(origin, device_id, key, method, path, inject=False, retry=False)

    def replay(self, origin, device_id, key, path):
        nonce = self._nonce_factory()
        first = self.request(origin, device_id, key, 'GET', path, nonce=nonce, retry=False)[0]
        second = self.request(origin, device_id, key, 'GET', path, nonce=nonce, retry=False)[0]
        return first, second


def main():
    parser = argparse.ArgumentParser(description='Muse native connector synthetic device checks')
    parser.add_argument('scenario', choices=('disabled-check','result-submit','revoke-disable','expiry'))
    parser.add_argument('--timeout-seconds', type=int, default=180)
    args = parser.parse_args()
    if not 30 <= args.timeout_seconds <= 900:
        raise RuntimeError('timeout must be 30-900 seconds')
    transport = ConnectorTransport(*load_platform_helpers())
    call = transport.signed
    if args.scenario == 'disabled-check':
        scenarios.run_disabled_check(ORIGIN, DEVICE, None, call=call)
    elif args.scenario == 'result-submit':
        scenarios.run_result_submit(ORIGIN, DEVICE, None, args.timeout_seconds,
                                    call=call, negative=transport.missing_key)
    elif args.scenario == 'revoke-disable':
        scenarios.run_revoke_disable(ORIGIN, DEVICE, None, args.timeout_seconds,
            call=call, negative=transport.missing_key, replay=transport.replay)
    else:
        scenarios.run_expiry(ORIGIN, DEVICE, None, args.timeout_seconds, call=call)
    print('Synthetic connector checks complete; verify DB gate and owner status independently.',flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__, '(details suppressed)', file=sys.stderr)
        raise SystemExit(1)
