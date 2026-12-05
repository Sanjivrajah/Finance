from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings, get_settings


def test_runtime_refuses_capture_without_a_live_provider(monkeypatch):
    async def workspace(_cookie):
        return 2
    monkeypatch.setenv("FINANCE_AUTH_LOCAL_PREVIEW", "false")
    monkeypatch.setattr("backend.workspace_access.session_workspace", workspace)
    client = TestClient(create_app())
    monkeypatch.setenv("OPENAI_API_KEY", "")
    try:
        for provider, required_setting in (("fake", "MODEL_PROVIDER"), ("openai", "OPENAI_API_KEY")):
            monkeypatch.setenv("MODEL_PROVIDER", provider)
            get_settings.cache_clear()
            status = client.get("/api/capture/status").json()
            assert required_setting in status["setup_error"]
            response = client.post("/api/capture/text", json={"text": "RM 15"})
            assert response.status_code == 503
            assert response.json()["detail"] == status["setup_error"]
    finally:
        get_settings.cache_clear()


def test_dotenv_and_process_environment_precedence(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    backend_file = tmp_path / "backend.env"
    backend_file.write_text("OPENAI_API_KEY=backend-test-value\n")
    cwd_file = tmp_path / "cwd.env"
    cwd_file.write_text("OPENAI_API_KEY=cwd-test-value\n")
    assert Settings(_env_file=backend_file).openai_api_key == "backend-test-value"
    files = (backend_file, cwd_file)
    assert Settings(_env_file=files).openai_api_key == "cwd-test-value"
    monkeypatch.setenv("OPENAI_API_KEY", "process-test-value")
    assert Settings(_env_file=files).openai_api_key == "process-test-value"
