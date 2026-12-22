"""Synthetic device API Key core only; no connector wire format is assumed."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import pytest
from app.services.muse_authorization import DeviceApiKeyRecord, DeviceApiKeyVerifier, DeviceDenied
from test_muse_authorization import MockJobStore

A = 'A' * 64
B = 'B' * 64
NOW = 1000000
NONCE = 'synthetic_nonce_01234567890123'


def record(key=A, *, key_id='first', device_id='muse-vm-dev',
           start=NOW-10, end=NOW+3600, revoked=False):
    return DeviceApiKeyRecord(key_id, device_id, hashlib.sha256(key.encode()).hexdigest(),
                              start, end, revoked)


def verifier(*records):
    store = MockJobStore()
    return DeviceApiKeyVerifier(records or (record(),), store,
                                clock=lambda: store.clock), store


def test_correct_key_bind_gate_and_replay():
    device, store = verifier()
    device.verify('muse-vm-dev', A, str(NOW), NONCE)
    assert ('muse-vm-dev', NONCE) in store.nonces
    with pytest.raises(DeviceDenied):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)


@pytest.mark.parametrize('key,device_id,timestamp,nonce', [
    ('', 'muse-vm-dev', str(NOW), NONCE),
    (B, 'muse-vm-dev', str(NOW), NONCE),
    (A, 'other-device', str(NOW), NONCE),
    (A, 'muse-vm-dev', str(NOW-61), NONCE),
    (A, 'muse-vm-dev', str(NOW), 'short'),
])
def test_missing_wrong_mismatch_stale_or_bad_nonce(key,device_id,timestamp,nonce):
    device, store = verifier()
    with pytest.raises(DeviceDenied):
        device.verify(device_id, key, timestamp, nonce)
    assert not store.nonces


@pytest.mark.parametrize('start,end,revoked', [
    (NOW+1,NOW+3600,False), (NOW-3600,NOW,False), (NOW-10,NOW+10,True),
])
def test_future_expired_or_revoked(start,end,revoked):
    device, store = verifier(record(start=start,end=end,revoked=revoked))
    with pytest.raises(DeviceDenied):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)
    assert not store.nonces


def test_disabled_gate_blocks_correct_key_without_consuming_nonce():
    device, store = verifier()
    store.disabled.add('muse-vm-dev')
    with pytest.raises(DeviceDenied):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)
    assert not store.nonces


def test_static_disabled_list_blocks_correct_key():
    store = MockJobStore()
    device = DeviceApiKeyVerifier((record(),), store, disabled={'muse-vm-dev'},
                                  clock=lambda: store.clock)
    with pytest.raises(DeviceDenied):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)


def test_two_key_rotation_and_single_key_revocation():
    device, store = verifier(record(revoked=True), record(B,key_id='second'))
    with pytest.raises(DeviceDenied):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)
    device.verify('muse-vm-dev', B, str(NOW), NONCE)
    assert ('muse-vm-dev', NONCE) in store.nonces


def test_concurrent_replay_allows_one_consumption():
    device, store = verifier()
    def attempt(_):
        try:
            device.verify('muse-vm-dev', A, str(NOW), NONCE)
            return True
        except DeviceDenied:
            return False
    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sorted(executor.map(attempt, range(4))) == [False, False, False, True]
    assert len(store.nonces) == 1


def test_database_gate_failure_never_authenticates():
    class BrokenStore(MockJobStore):
        def device_enabled(self, device_id):
            raise RuntimeError('synthetic DB unavailable')
    store = BrokenStore()
    device = DeviceApiKeyVerifier((record(),), store, clock=lambda: store.clock)
    with pytest.raises(RuntimeError, match='synthetic DB unavailable'):
        device.verify('muse-vm-dev', A, str(NOW), NONCE)
    assert not store.nonces


def test_reject_duplicate_digest_or_invalid_metadata():
    with pytest.raises(ValueError):
        verifier(record(),record(key_id='second'))
    with pytest.raises(ValueError):
        verifier(record(start=NOW,end=NOW))
    with pytest.raises(ValueError):
        verifier(record(device_id='muse-vm-dev',key_id='bad id'))
