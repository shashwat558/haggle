import itertools

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from haggle.domain.models import Action
from haggle.policy import (
    NegotiationState,
    PolicyConfig,
    check_ceiling,
    concession_ladder,
    next_move,
    opening_anchor,
)

CFG = PolicyConfig()


def state(
    vendor: tuple[int, ...] = (),
    ours: tuple[int, ...] = (),
    ceiling: int = 100_000_00,
    qty: int = 10,
) -> NegotiationState:
    return NegotiationState(
        ceiling_total=ceiling, quantity=qty, vendor_offers=vendor, our_offers=ours
    )


def test_check_ceiling_boundaries() -> None:
    assert check_ceiling(100, 100).allowed
    assert check_ceiling(100, 100).headroom == 0
    assert not check_ceiling(101, 100).allowed
    assert check_ceiling(101, 100).headroom == -1
    assert not check_ceiling(0, 100).allowed


def test_anchor_is_ratio_of_ceiling_rounded_to_unit_step() -> None:
    s = state(ceiling=1_000_00, qty=3)
    anchor = opening_anchor(s, CFG)
    assert anchor % (3 * CFG.unit_step) == 0
    assert anchor <= 0.70 * 1_000_00


def test_ladder_ends_at_ceiling_and_concessions_shrink() -> None:
    ladder = concession_ladder(state(ceiling=100_000_00, qty=10), CFG)
    assert ladder[-1] == 100_000_00
    steps = [b - a for a, b in itertools.pairwise(ladder)]
    assert steps == sorted(steps, reverse=True)


def test_open_before_any_vendor_quote() -> None:
    move = next_move(state())
    assert move.action is Action.OPEN
    assert move.authorized_price is None


def test_first_counter_is_anchor() -> None:
    move = next_move(state(vendor=(120_000_00,)))
    assert move.action is Action.COUNTER
    assert move.authorized_price == opening_anchor(state(), CFG)
    assert move.max_concession == 0


def test_accept_cheap_first_quote() -> None:
    move = next_move(state(vendor=(50_000_00,)))
    assert move.action is Action.ACCEPT
    assert move.authorized_price == 50_000_00


def test_hold_while_vendor_has_not_answered() -> None:
    first = next_move(state(vendor=(120_000_00,)))
    assert first.authorized_price is not None
    move = next_move(state(vendor=(120_000_00,), ours=(first.authorized_price,)))
    assert move.action is Action.HOLD
    assert move.authorized_price == first.authorized_price


def test_accept_when_vendor_meets_standing_offer() -> None:
    move = next_move(state(vendor=(120_000_00, 70_000_00), ours=(70_000_00,)))
    assert move.action is Action.ACCEPT
    assert move.authorized_price == 70_000_00


def test_walk_away_when_vendor_stays_above_ceiling() -> None:
    ladder = concession_ladder(state(), CFG)
    vendor = tuple([150_000_00] * (len(ladder) + 1))
    move = next_move(state(vendor=vendor, ours=ladder))
    assert move.action is Action.WALK_AWAY
    assert move.authorized_price is None


def test_round_limit_walks_away() -> None:
    cfg = PolicyConfig(max_rounds=1)
    move = next_move(state(vendor=(150_000_00, 140_000_00), ours=(70_000_00,)), cfg)
    assert move.action is Action.WALK_AWAY


def test_accept_vendor_between_floored_ceiling_and_ceiling() -> None:
    s = state(ceiling=100_050_00, qty=1)
    ladder = concession_ladder(s, PolicyConfig(unit_step=100_00))
    assert ladder[-1] == 100_000_00
    move = next_move(
        state(
            vendor=(*([110_000_00] * len(ladder)), 100_040_00),
            ours=ladder,
            ceiling=100_050_00,
            qty=1,
        ),
        PolicyConfig(unit_step=100_00),
    )
    assert move.action is Action.ACCEPT
    assert move.authorized_price == 100_040_00


def test_unit_price_exposed_only_when_exact() -> None:
    move = next_move(state(vendor=(120_000_00,)))
    assert move.authorized_unit_price is not None
    assert move.authorized_unit_price * 10 == move.authorized_price


@pytest.mark.parametrize("ladder", [(0.5, 0.6), (0.2, 0.8), ()])
def test_invalid_config_rejected(ladder: tuple[float, ...]) -> None:
    with pytest.raises(ValueError):
        PolicyConfig(ladder=ladder)


@settings(max_examples=400)
@given(
    ceiling=st.integers(min_value=1_000, max_value=10_000_000_00),
    qty=st.integers(min_value=1, max_value=500),
    first=st.integers(min_value=1, max_value=20_000_000_00),
    drops=st.lists(st.integers(min_value=0, max_value=30), min_size=0, max_size=12),
)
def test_simulated_negotiation_never_authorizes_above_ceiling(
    ceiling: int, qty: int, first: int, drops: list[int]
) -> None:
    vendor: list[int] = [first]
    ours: list[int] = []
    previous_concession: int | None = None
    for drop in [*drops, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]:
        move = next_move(NegotiationState(ceiling, qty, tuple(vendor), tuple(ours)))
        if move.authorized_price is not None:
            assert move.authorized_price <= ceiling
            assert check_ceiling(move.authorized_price, ceiling).allowed
        if move.action in (Action.ACCEPT, Action.WALK_AWAY):
            break
        if move.action is Action.COUNTER:
            assert move.authorized_price is not None
            if ours:
                assert move.authorized_price > ours[-1]
                if previous_concession is not None:
                    assert move.max_concession <= previous_concession
                previous_concession = move.max_concession
            ours.append(move.authorized_price)
            vendor.append(max(1, vendor[-1] - vendor[-1] * drop // 100))
    else:
        pytest.fail("negotiation did not terminate")
