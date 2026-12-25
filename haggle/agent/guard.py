from dataclasses import dataclass

from haggle.agent.prompt import HOLDING_LINE
from haggle.domain.amounts import money_amounts
from haggle.domain.money import to_major


@dataclass(frozen=True)
class GuardResult:
    text: str
    blocked: tuple[int, ...]

    @property
    def ok(self) -> bool:
        return not self.blocked


def render(text: str, authorized: int | None, quantity: int) -> str:
    if authorized is None:
        return text
    out = text.replace("{PRICE}", _say(authorized))
    if authorized % quantity == 0:
        out = out.replace("{UNIT_PRICE}", _say(authorized // quantity))
    return out


def guard_speech(
    text: str,
    authorized: int | None,
    quantity: int,
    item: str = "",
    holding: str = HOLDING_LINE,
) -> GuardResult:
    rendered = render(text, authorized, quantity)
    if "{PRICE}" in rendered or "{UNIT_PRICE}" in rendered:
        return GuardResult(holding, (-1,))
    allowed: set[int] = set()
    if authorized is not None:
        allowed.add(authorized)
        if authorized % quantity == 0:
            allowed.add(authorized // quantity)
    blocked = tuple(a for a in money_amounts(rendered, quantity, item) if a not in allowed)
    if blocked:
        return GuardResult(holding, blocked)
    return GuardResult(rendered, ())


def _say(minor: int) -> str:
    major = to_major(minor)
    return f"{major:.0f}" if major == major.to_integral_value() else f"{major:.2f}"
