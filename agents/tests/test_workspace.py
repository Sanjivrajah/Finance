from importlib.metadata import requires

import finance_agents
from backend.app import app


def test_agent_package_can_access_backend_without_credentials():
    assert finance_agents.__name__ == "finance_agents"
    assert "finance-backend" in requires("finance-agents")
    assert app.title == "Finance API"
