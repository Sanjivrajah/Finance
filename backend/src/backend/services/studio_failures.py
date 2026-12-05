"""Return a truthful tool trace when a Studio model call interrupts an attempt."""

from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError, ModelTimeoutError
from openai import APIConnectionError, APIError, AuthenticationError, PermissionDeniedError, RateLimitError

PROVIDER_ERRORS = (APIError, MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError, ModelTimeoutError)


class InterruptedSkill(RuntimeError):
    """Carries completed tool calls out of the agent loop and through transaction rollback."""

    def __init__(self, provider: str, steps: list[dict]):
        super().__init__("The model provider interrupted the skill.")
        self.provider = provider
        self.steps = steps


def provider_failure_result(error: Exception, *, outcome: str, dry_run: bool) -> dict:
    cause = error.__cause__ if isinstance(error, InterruptedSkill) else error
    if isinstance(cause, (AuthenticationError, PermissionDeniedError)):
        reason = "Check the configured API key and model access, then try again."
    elif isinstance(cause, RateLimitError):
        reason = "Check the model provider quota or retry after its rate limit clears."
    elif isinstance(cause, (APIConnectionError, ModelTimeoutError)):
        reason = "Check the connection to the model provider and try again."
    else:
        reason = "Check the configured model and skill instructions, then try again."

    provider = error.provider if isinstance(error, InterruptedSkill) else "openai"
    steps = error.steps if isinstance(error, InterruptedSkill) else []
    if not dry_run:
        # All writes from this attempt shared the savepoint. A completed draft
        # tool call may have staged a new reminder or reused an existing one.
        steps = [
            {**step, "status": "rolled_back", "reason": "This call finished. Any changes it made were rolled back."}
            if step["op"] == "draft_reminder" and step["status"] == "completed" else step
            for step in steps
        ]
    return {"planner": provider, "outcome": outcome, "activation_blocked": True, "summary": reason,
            "steps": steps, "findings": [], "approval_ids": []}
