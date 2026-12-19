from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable


@dataclass(slots=True)
class AlertWordingInput:
    """Input payload for generating localized alert wording."""

    reason: str
    probability: float | None
    language: Literal["en", "hi"]
    fallback_template: str  # Used if Amazon Bedrock fails or times out


@runtime_checkable
class LLMPort(Protocol):
    """Port for formatting passenger-facing alert wording via an LLM."""

    def format_alert_wording(self, input_data: AlertWordingInput) -> str:
        """Format alert text using the provided context and fallback template."""
        ...
