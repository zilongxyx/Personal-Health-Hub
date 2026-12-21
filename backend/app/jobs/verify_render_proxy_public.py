"""Credential-free, read-only public ingress checks for the Development proxy.

No valid JWT or device HMAC; no POST/DELETE and no database writes. Request
bodies/responses/headers containing secrets are never printed. Run manually
against the reviewed Development onrender.com endpoint only.
"""
import sys
import time
from uuid import uuid4

import httpx

PROXY = 'https://personal-health-hub-muse-proxy-dev.onrender.com'
PWA = 'https://personal-health-hub-pwa-dev.onrender.com'


def main():
    results = []
    with httpx.Client(base_url=PROXY, timeout=90.0, follow_redirects=False,
                      trust_env=False) as client:
        # Allow one Render Free cold-start health request. Never retry a business
        # request: retries can obscure whether its authentication was checked.
        health = client.get('/healthz')
        results.append(('public health', health.status_code, 200))
        if health.status_code != 200 or health.json() != {'status': 'ok'}:
            raise RuntimeError('public health endpoint mismatch')
        path = f'/v1/meal-analysis/grants/{uuid4()}'
        checks = [
            ('no user bearer', path, {}, 401),
            ('wrong origin', path, {'Origin': 'https://invalid.example',
                                   'Authorization': 'Bearer invalid-synthetic'}, 403),
            # Render's edge may reject an unknown Host with 404 before the app;
            # this does not prove the application's own Host guard executed.
            ('wrong host', path, {'Host': 'other.onrender.com'}, (403, 404)),
            ('invalid user bearer', path, {'Origin': PWA,
                                           'Authorization': 'Bearer invalid-synthetic'}, 403),
            ('no device signature', '/v1/device/jobs/next', {}, 403),
            ('invalid device signature', '/v1/device/jobs/next', {
                'X-Device-Id': 'muse-vm-dev',
                'X-Device-Timestamp': str(int(time.time())),
                'X-Device-Nonce': uuid4().hex,
                'X-Device-Signature': '0' * 64,
            }, 403),
        ]
        for label, target, headers, expected in checks:
            response = client.get(target, headers=headers)
            results.append((label, response.status_code, expected))
    for label, observed, expected in results:
        print(f'{"PASS" if observed in (expected if isinstance(expected, tuple) else (expected,)) else "FAIL"}: '
              f'{label} HTTP {observed} (allowed {expected})')
    if any(observed not in (expected if isinstance(expected, tuple) else (expected,))
           for _, observed, expected in results):
        raise RuntimeError('public negative checks failed')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Do not forward HTTP/client exceptions or response content.
        print('FAILED: Development public ingress checks (details suppressed)', file=sys.stderr)
        raise SystemExit(1) from None
