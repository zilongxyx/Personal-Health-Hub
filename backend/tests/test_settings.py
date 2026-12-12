from pathlib import Path
from app.config.settings import Settings


def test_backend_env_path_is_independent_of_working_directory(tmp_path, monkeypatch):
    configured_path = Path(Settings.model_config['env_file'])
    assert configured_path.name == '.env'
    assert configured_path.parent == Path(__file__).resolve().parents[1]
    sample_env = tmp_path / '.env'
    sample_env.write_text('SUPABASE_URL=https://example.supabase.co\n'
                          'SUPABASE_SECRET_KEY=local-test-placeholder\n'
                          'SUPABASE_JWKS_URL=\n', encoding='utf-8')
    for name in ('SUPABASE_URL', 'SUPABASE_SECRET_KEY', 'SUPABASE_JWKS_URL'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    settings = Settings(_env_file=sample_env)
    assert settings.supabase_jwks_url is None
    assert settings.health_user_id is None
    assert 'local-test-placeholder' not in repr(settings)


def test_environment_overrides_dotenv(tmp_path, monkeypatch):
    sample_env = tmp_path / '.env'
    sample_env.write_text('SUPABASE_URL=https://example.supabase.co\n'
                          'SUPABASE_SECRET_KEY=local-test-placeholder\n', encoding='utf-8')
    monkeypatch.setenv('SUPABASE_SECRET_KEY', 'runtime-test-placeholder')
    settings = Settings(_env_file=sample_env)
    assert settings.supabase_secret_key == 'runtime-test-placeholder'
