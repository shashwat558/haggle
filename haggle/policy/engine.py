from dataclasses import dataclass

from haggle.domain.models import Action


@dataclass(frozen=True, slots=True)
class CeilingCheck:
    allowed: bool
    headroom: int


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    anchor_ratio: float = 0.70
    ladder: tuple[float, ...] = (0.40, 0.30, 0.20, 0.10)
    unit_step: int = 100
    max_rounds: int = 8

    def __post_init__(self) -> None:
        if not 0 < self.anchor_ratio <= 1:
            raise ValueError("anchor_ratio must be in (0, 1]")
        if not self.ladder or any(step <= 0 for step in self.ladder):
            raise ValueError("ladder steps must be positive")
        if abs(sum(self.ladder) - 1.0) > 1e-9:
            raise ValueError("ladder steps must sum to 1")
        if list(self.ladder) != sorted(self.ladder, reverse=True):
            raise ValueError("ladder steps must be non-increasing")
        if self.unit_step <= 0 or self.max_rounds <= 0:
            raise ValueError("unit_step and max_rounds must be positive")


@dataclass(frozen=True, slots=True)
class NegotiationState:
    ceiling_total: int
    quantity: int
    vendor_offers: tuple[int, ...] = ()
    our_offers: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.ceiling_total <= 0 or self.quantity <= 0:
            raise ValueError("ceiling_total and quantity must be positive")
        if any(v <= 0 for v in self.vendor_offers):
            raise ValueError("vendor offers must be positive")


@dataclass(frozen=True, slots=True)
class Move:
    action: Action
    authorized_price: int | None
    max_concession: int
    reason: str
    quantity: int = 1

    @property
    def authorized_unit_price(self) -> int | None:
        if self.authorized_price is None or self.authorized_price % self.quantity:
            return None
        return self.authorized_price // self.quantity


def check_ceiling(total: int, ceiling_total: int) -> CeilingCheck:
    return CeilingCheck(allowed=0 < total <= ceiling_total, headroom=ceiling_total - total)


def _step(state: NegotiationState, config: PolicyConfig) -> int:
    block = state.quantity * config.unit_step
    return block if block <= state.ceiling_total * config.anchor_ratio else 1


def _floor(total: int, step: int) -> int:
    return (total // step) * step


def opening_anchor(state: NegotiationState, config: PolicyConfig) -> int:
    step = _step(state, config)
    return max(1, _floor(int(state.ceiling_total * config.anchor_ratio), step))


def concession_ladder(state: NegotiationState, config: PolicyConfig) -> tuple[int, ...]:
    step = _step(state, config)
    anchor = opening_anchor(state, config)
    ceiling = max(anchor, _floor(state.ceiling_total, step))
    quanta = (ceiling - anchor) // step
    shares = [int(quanta * f) for f in config.ladder]
    remainders = sorted(
        range(len(shares)), key=lambda k: quanta * config.ladder[k] - shares[k], reverse=True
    )
    for k in remainders[: quanta - sum(shares)]:
        shares[k] += 1
    rungs = [anchor]
    for share in sorted(shares, reverse=True):
        if share:
            rungs.append(rungs[-1] + share * step)
    return tuple(rungs)


def next_move(state: NegotiationState, config: PolicyConfig | None = None) -> Move:
    config = config or PolicyConfig()
    ladder = concession_ladder(state, config)
    qty = state.quantity
    last_ours = state.our_offers[-1] if state.our_offers else None

    if not state.vendor_offers:
        return Move(Action.OPEN, None, 0, "no vendor quote yet; ask for their price", qty)

    vendor = state.vendor_offers[-1]

    def accept(reason: str) -> Move:
        if not check_ceiling(vendor, state.ceiling_total).allowed:
            return Move(Action.WALK_AWAY, None, 0, f"vendor total {vendor} above ceiling", qty)
        concession = 0 if last_ours is None else max(0, vendor - last_ours)
        return Move(Action.ACCEPT, vendor, concession, reason, qty)

    if vendor <= state.ceiling_total:
        if last_ours is not None and vendor <= last_ours:
            return accept(f"vendor total {vendor} is at or under our standing offer {last_ours}")
        if last_ours is None and vendor <= ladder[0]:
            return accept(f"vendor total {vendor} is at or under our anchor {ladder[0]}")

    if last_ours is not None and len(state.vendor_offers) <= len(state.our_offers):
        return Move(
            Action.HOLD, last_ours, 0, "awaiting vendor response to our standing offer", qty
        )

    if len(state.our_offers) >= config.max_rounds:
        return Move(Action.WALK_AWAY, None, 0, f"round limit {config.max_rounds} reached", qty)

    index = 0 if last_ours is None else _next_index(ladder, last_ours)
    if index >= len(ladder):
        if vendor <= state.ceiling_total:
            return accept("ladder exhausted and vendor total is within the ceiling")
        return Move(
            Action.WALK_AWAY,
            None,
            0,
            f"ladder exhausted at {ladder[-1]}; vendor holds at {vendor}",
            qty,
        )

    candidate = ladder[index]
    if candidate >= vendor:
        return accept(f"next rung {candidate} meets vendor total {vendor}")

    concession = 0 if last_ours is None else candidate - last_ours
    reason = f"opening anchor {candidate}" if last_ours is None else f"ladder rung {index}"
    return Move(Action.COUNTER, candidate, concession, reason, qty)


def _next_index(ladder: tuple[int, ...], last_ours: int) -> int:
    for i, price in enumerate(ladder):
        if price > last_ours:
            return i
    return len(ladder)
