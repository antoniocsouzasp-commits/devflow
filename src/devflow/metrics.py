"""Provider-independent usage metrics."""

from dataclasses import dataclass
from decimal import Decimal

from devflow.contracts import ContractError


def require_token_count(
    value: object,
    field: str,
) -> int:
    if type(value) is not int:
        raise ContractError(f"{field} must be an integer")

    if value < 0:
        raise ContractError(f"{field} cannot be negative")

    return value


def require_cost(value: object) -> Decimal:
    if type(value) is int:
        cost = Decimal(value)
    elif isinstance(value, Decimal):
        cost = value
    else:
        raise ContractError("Invalid reported cost type")

    if not cost.is_finite() or cost < 0:
        raise ContractError("Invalid reported cost")

    return cost


@dataclass(frozen=True, slots=True)
class UsageMetrics:
    """Normalized metrics for one agent execution."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_output_tokens: int | None
    reported_cost_usd: Decimal | None

    def __post_init__(self) -> None:
        for field in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
        ):
            require_token_count(getattr(self, field), field)

        if self.reasoning_output_tokens is not None:
            require_token_count(
                self.reasoning_output_tokens,
                "reasoning_output_tokens",
            )

        if self.reported_cost_usd is not None:
            if not isinstance(self.reported_cost_usd, Decimal):
                raise ContractError("Cost must be Decimal")

            require_cost(self.reported_cost_usd)

    @classmethod
    def from_cline(cls, data: object) -> "UsageMetrics":
        if not isinstance(data, dict):
            raise ContractError("Invalid Cline usage")

        return cls(
            input_tokens=require_token_count(data.get("inputTokens"), "inputTokens"),
            output_tokens=require_token_count(data.get("outputTokens"), "outputTokens"),
            cache_read_tokens=require_token_count(
                data.get("cacheReadTokens"), "cacheReadTokens"
            ),
            cache_write_tokens=require_token_count(
                data.get("cacheWriteTokens"), "cacheWriteTokens"
            ),
            reasoning_output_tokens=None,
            reported_cost_usd=require_cost(data.get("totalCost")),
        )

    @classmethod
    def from_codex(cls, data: object) -> "UsageMetrics":
        if not isinstance(data, dict):
            raise ContractError("Invalid Codex usage")

        reasoning = data.get("reasoning_output_tokens")

        return cls(
            input_tokens=require_token_count(data.get("input_tokens"), "input_tokens"),
            output_tokens=require_token_count(
                data.get("output_tokens"), "output_tokens"
            ),
            cache_read_tokens=require_token_count(
                data.get("cached_input_tokens"),
                "cached_input_tokens",
            ),
            cache_write_tokens=require_token_count(
                data.get("cache_write_input_tokens"),
                "cache_write_input_tokens",
            ),
            reasoning_output_tokens=(
                require_token_count(reasoning, "reasoning_output_tokens")
                if reasoning is not None
                else None
            ),
            reported_cost_usd=None,
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "reasoning_output_tokens": (self.reasoning_output_tokens),
            "reported_cost_usd": (
                str(self.reported_cost_usd)
                if self.reported_cost_usd is not None
                else None
            ),
        }
