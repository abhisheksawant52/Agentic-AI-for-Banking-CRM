"""Tool registry. To add a capability: write a Tool subclass and register it here."""
from __future__ import annotations

from .base import MissingArtifact, Tool, ToolContext, ToolRegistry, ToolResult
from .compliance import ComplianceGate
from .customers import BuildFeatures, CustomerProfile, SearchCustomers
from .messaging import GenerateMessages
from .outputs import ExplainCustomer, ExportDrafts
from .recommend import RecommendProducts
from .scoring import CheckEligibility, ScorePropensity, ScoreValue, SelectShortlist

__all__ = ["build_registry", "Tool", "ToolContext", "ToolRegistry", "ToolResult", "MissingArtifact"]


def build_registry() -> ToolRegistry:
    reg = ToolRegistry()
    for tool in (SearchCustomers(), BuildFeatures(), ScoreValue(), CheckEligibility(), ScorePropensity(),
                 SelectShortlist(), RecommendProducts(), GenerateMessages(), ComplianceGate(),
                 ExportDrafts(), ExplainCustomer(), CustomerProfile()):
        reg.register(tool)
    return reg
