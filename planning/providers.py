import re
from typing import Protocol

from django.conf import settings

from accounts.errors import Problem
from .gemini import GeminiProvider


class PlanningProvider(Protocol):
    """Returns a list of activity lists for generate, or one activity list for preview."""

    def generate(self, criteria: dict, candidates: list[dict]) -> list[list[dict]]: ...
    def preview(self, criteria: dict, candidates: list[dict], day: dict, prompt: str) -> list[dict]: ...
    def chat(self, context: dict) -> str: ...


def get_provider() -> PlanningProvider:
    if (settings.AI_PROVIDER == 'gemini' and settings.GEMINI_API_KEY
            and re.fullmatch(r'[a-zA-Z0-9._-]{1,100}', settings.GEMINI_MODEL)):
        return GeminiProvider()
    raise Problem(
        503,
        "AI_ERROR",
        "TripLoom chưa cấu hình nhà cung cấp AI. Tiêu chí và lịch trình hiện tại vẫn được giữ.",
    )
