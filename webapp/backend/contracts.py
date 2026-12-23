"""Framework-independent ownership contracts. Owners come from authentication."""

from dataclasses import dataclass
from typing import Protocol

from app.core.models import GenerateParams


@dataclass(frozen=True)
class AssetReference:
    asset_id: str
    owner_id: str


class AssetRepository(Protocol):
    def get_for_owner(self, asset_id: str, owner_id: str) -> AssetReference | None:
        """Return an asset only when it belongs to the supplied owner."""
        ...


@dataclass(frozen=True)
class GenerationRequest:
    owner_id: str
    params: GenerateParams
    source_asset_id: str | None = None
