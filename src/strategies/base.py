"""
Shared signal interface. Both strategies return a Signal.
Orchestrator (gap_detector.py) handles all signals the same way.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class Signal:
    strategy_type: str       # "crypto" | "sports"
    market_question: str
    condition_id: str
    token_id: str
    market_prob: float       # current Polymarket price
    estimated_prob: float    # our model's estimate
    confidence: float        # 0.0 - 1.0
    direction: str           # "YES" | "NO" | "HOLD"
    gap: float               # estimated_prob - market_prob
    metadata: dict = field(default_factory=dict)

    def is_tradeable(self, threshold: float = 0.04) -> bool:
        return abs(self.gap) >= threshold and self.direction != "HOLD"


class BaseStrategy(ABC):
    """All strategies must implement calculate_signal()."""

    @abstractmethod
    async def calculate_signal(self) -> Signal | None:
        """
        Return Signal if opportunity found, None if no market or no edge.
        """
        ...

    @abstractmethod
    def get_name(self) -> str:
        ...
