"""Operator-side REAL Render ingress probe; no Muse, JWT, database or business keys.

Run only after the user has deployed the isolated diagnostic entrypoint.
Never print the independent diagnostic token or raw request headers/bodies.
"""
import os
from ipaddress import ip_address
from urllib.parse import urlsplit
import httpx
from app.jobs.run_render_ingress_diagnostic import HOST

PATH = '/__diagnostics/ingress'


def main():
    origin = os.environ.get('MUSE_INGRESS_DIAGNOSTIC_URL', '').rstrip('/')
    parsed = urlsplit(origin)
    token = os.environ.get('MUSE_INGRESS_DIAGNOSTIC_TOKEN', '')
    if (parsed.scheme != 'https' or not HOST.fullmatch(parsed.hostname or '')
        or parsed.username or parsed.password or parsed.port or parsed.path
        or parsed.query or parsed.fragment or len(token) < 32):
        raise RuntimeError('exact HTTPS Render origin and separate diagnostic token required')
    with httpx.Client(base_url=origin, follow_redirects=False,
                      trust_env=False, timeout=20) as client:
        health = client.get('/healthz')
        if health.status_code != 200 or health.json() != {'status':'ok'}:
            raise RuntimeError('public constant health check failed')
        if client.get('/v1/device/jobs/next').status_code != 404:
            raise RuntimeError('business route unexpectedly available')
        if client.get(PATH).status_code != 403:
            raise RuntimeError('diagnostic route lacks separate token check')
        def probe(label, proto=None):
            headers = {'X-Diagnostic-Token':token,
                       'X-Forwarded-For':'203.0.113.99'}
            if proto is not None:
                headers['X-Forwarded-Proto'] = proto
            response = client.get(PATH, headers=headers)
            if response.status_code != 200:
                raise RuntimeError(f'{label} diagnostic HTTP status {response.status_code}')
            data = response.json()
            try:
                actual_peer = ip_address(data.get('peer', ''))
            except ValueError:
                raise RuntimeError('diagnostic did not report a valid TCP peer IP') from None
            if data.get('host') != parsed.hostname or str(actual_peer) == '203.0.113.99':
                raise RuntimeError('actual peer/host not trustworthy')
            print(f"OBSERVED {label}: peer={data.get('peer')} host={data.get('host')} "
                  f"xfp_present={data.get('xfp_present')} "
                  f"xfp_count={data.get('xfp_count')} xfp_class={data.get('xfp_class')}")
            return data
        results = (probe('baseline'), probe('spoof-http','http'),
                   probe('spoof-chain','https,http'))
        if not all(r.get('xfp_present') is True and r.get('xfp_count') == 1
                   and r.get('xfp_class') == 'https' for r in results):
            raise RuntimeError('Render did not overwrite/clean the forged forwarded header; business startup blocked')
    print('OBSERVED: HTTPS endpoints return a single https classification despite forged variants')
    print('PENDING: confirm Render edge header overwrite and peer provenance using platform-side evidence')


if __name__ == '__main__':
    try: main()
    except Exception as exc:
        print('FAILED:', type(exc).__name__,
              str(exc) if isinstance(exc, RuntimeError) else '(details suppressed)')
        raise SystemExit(1)
