"""Pluggable AI Pro handwriting provider layer.

Runs in zero-cost `sandbox` mode by default so the entire paid pipeline (wallet,
402 paywall, checkout, webhook, atomic debit, refund on failure) works with ₹0 spend.
Set `AI_PROVIDER` later to swap in a local RTX 3050 model (`local_gpu`), Modal/RunPod
endpoint (`remote_gpu`), or hosted API (`gemini_image`).
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

from .profile import HandwritingProfile
from .renderer import RenderOptions, RenderResult, render_text


@dataclass
class AIProviderInfo:
    provider_id: str
    display_name: str
    is_sandbox: bool
    estimated_cost_per_page_inr: float
    note: str


class AIProviderError(RuntimeError):
    """Raised when a paid AI provider fails (triggers automatic credit refund)."""


class BaseAIProvider(ABC):
    @abstractmethod
    def info(self) -> AIProviderInfo:
        raise NotImplementedError

    @abstractmethod
    def generate(
        self,
        text: str,
        profile: HandwritingProfile,
        options: RenderOptions,
    ) -> RenderResult:
        raise NotImplementedError


class SandboxCursiveAIProvider(BaseAIProvider):
    """Zero-cost sandbox provider for testing the paid wallet/paywall flow end-to-end."""

    def info(self) -> AIProviderInfo:
        return AIProviderInfo(
            provider_id="sandbox",
            display_name="Sandbox AI Pro Preview (₹0 test mode)",
            is_sandbox=True,
            estimated_cost_per_page_inr=0.0,
            note=(
                "Uses your local cursive engine with natural variation so you can test the "
                "full paid checkout, credit deduction, and PDF flow for ₹0."
            ),
        )

    def generate(
        self,
        text: str,
        profile: HandwritingProfile,
        options: RenderOptions,
    ) -> RenderResult:
        # Apply gentle natural AI-mode defaults (connected cursive + subtle jitter + paper grain)
        ai_opts = RenderOptions(
            page_width=options.page_width,
            page_height=options.page_height,
            dpi=options.dpi,
            paper_style=options.paper_style,
            paper_color=options.paper_color,
            paper_grain=True if options.paper_style == "plain" else options.paper_grain,
            ink_color=options.ink_color,
            line_spacing_px=options.line_spacing_px,
            target_x_height_px=options.target_x_height_px,
            char_gap_factor=min(options.char_gap_factor, 0.35) if options.cursive_connect else options.char_gap_factor,
            word_space_factor=max(options.word_space_factor, 1.9),
            cursive_connect=True,
            connection_overlap_px=options.connection_overlap_px,
            jitter_amount=max(options.jitter_amount, 0.22),
            seed=options.seed,
            draw_missing_placeholder=False,
        )
        return render_text(text, profile, ai_opts)


class UnconfiguredProvider(BaseAIProvider):
    """Placeholder for live paid providers until API/GPU credentials are configured."""

    def __init__(self, provider_id: str, required_env: str) -> None:
        self._provider_id = provider_id
        self._required_env = required_env

    def info(self) -> AIProviderInfo:
        return AIProviderInfo(
            provider_id=self._provider_id,
            display_name=f"{self._provider_id} (not configured yet)",
            is_sandbox=False,
            estimated_cost_per_page_inr=0.0,
            note=f"Set {self._required_env} to enable this provider.",
        )

    def generate(
        self,
        text: str,
        profile: HandwritingProfile,
        options: RenderOptions,
    ) -> RenderResult:
        raise AIProviderError(
            f"Provider '{self._provider_id}' requires environment variable {self._required_env}. "
            "No credits were charged."
        )


def get_ai_provider() -> BaseAIProvider:
    name = os.getenv("AI_PROVIDER", "sandbox").strip().lower()
    if name in ("", "sandbox"):
        return SandboxCursiveAIProvider()
    if name == "gemini_image":
        return UnconfiguredProvider("gemini_image", "GEMINI_API_KEY")
    if name == "remote_gpu":
        return UnconfiguredProvider("remote_gpu", "MODAL_ENDPOINT_URL")
    if name == "local_gpu":
        return UnconfiguredProvider("local_gpu", "LOCAL_HTG_WEIGHTS_DIR")
    return SandboxCursiveAIProvider()
