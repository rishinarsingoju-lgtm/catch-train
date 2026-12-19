from __future__ import annotations

from typing import Any, Protocol, TypedDict, TypeVar, runtime_checkable


class DynamoKeyed(TypedDict):
    """Minimum primary-key shape required for DynamoDB item persistence."""

    pk: str
    sk: str


TItem = TypeVar("TItem", bound=DynamoKeyed)


@runtime_checkable
class StoragePort(Protocol):
    """Port for single-table DynamoDB persistence and GSI1 queries."""

    def get_item(self, pk: str, sk: str) -> dict[str, Any] | None:
        """Fetch a single item by primary key (pk, sk)."""
        ...

    def put_item(self, item: TItem) -> None:
        """Persist an item containing lowercase pk and sk keys."""
        ...

    def query_by_pk(
        self, pk: str, sk_prefix: str | None = None
    ) -> list[dict[str, Any]]:
        """Query items by partition key and optional sort-key prefix."""
        ...

    def query_by_gsi1(
        self, gsi1pk: str, gsi1sk_prefix: str | None = None
    ) -> list[dict[str, Any]]:
        """Query items on GSI1 by gsi1pk and optional gsi1sk prefix."""
        ...
