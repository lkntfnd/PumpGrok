from __future__ import annotations

import pytest

from pumpgrok.datafeed.launches import Launch, LaunchBook, Stage
from pumpgrok.engine.pipeline import tick_to_candidate

START = 1_764_547_200.0
CREATOR = "Creator1111111111111111111111111111111111111"


def _launch(mint: str, *, at: float = START) -> Launch:
    return Launch(
        mint=mint,
        creator=CREATOR,
        curve_account="Curve11111111111111111111111111111111111111",
        name="Alpha",
        uri="https://ipfs.io/ipfs/alpha",
        created_at=at,
        last_trade_at=at,
        s_lamports=30_000_000_000,
        t_units=1_073_000_000_000_000,
    )


def test_row_is_the_replay_tick_the_candidate_filter_reads() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))
    book.trade(
        "mint-a",
        user="Buyer1",
        is_buy=True,
        s_lamports=31_000_000_000,
        t_units=1_038_000_000_000_000,
        real_sol_lamports=1_000_000_000,
        at=START + 5,
    )

    launch = book.get("mint-a")
    assert launch is not None
    token = tick_to_candidate(launch.row(START + 130))

    assert (token.mint, token.name, token.unique_buyers, token.sol_in_curve) == (
        "mint-a",
        "Alpha",
        1,
        1_000_000_000,
    )
    assert token.age_seconds(START + 130) == pytest.approx(130.0)
    assert token.has_metadata


def test_creator_buys_and_sells_are_not_counted_as_buyers() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))
    for user, is_buy in ((CREATOR, True), ("Buyer1", True), ("Buyer1", True), ("Buyer2", False)):
        book.trade(
            "mint-a",
            user=user,
            is_buy=is_buy,
            s_lamports=1,
            t_units=1,
            real_sol_lamports=1,
            at=START + 1,
        )

    launch = book.get("mint-a")
    assert launch is not None and launch.buyers == {"Buyer1"}


def test_zero_reserves_keep_the_last_good_reserves() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))
    book.trade(
        "mint-a",
        user="Buyer1",
        is_buy=True,
        s_lamports=0,
        t_units=5,
        real_sol_lamports=0,
        at=START + 1,
    )

    launch = book.get("mint-a")
    assert launch is not None
    assert (launch.s_lamports, launch.t_units) == (30_000_000_000, 1_073_000_000_000_000)


def test_trade_for_an_unknown_mint_changes_nothing() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=600.0)

    assert (
        book.trade(
            "ghost", user="u", is_buy=True, s_lamports=1, t_units=1, real_sol_lamports=1, at=START
        )
        is None
    )
    assert len(book) == 0


def test_stages_only_move_forward_one_step() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))

    assert book.advance("mint-a", Stage.READY) is False
    assert book.advance("mint-a", Stage.SCREENING) is True
    assert book.advance("mint-a", Stage.SCREENING) is False
    assert book.advance("mint-a", Stage.READY) is True
    assert book.advance("mint-a", Stage.BOUGHT) is True
    assert book.advance("mint-a", Stage.WATCHING) is False
    assert [launch.mint for launch in book.at(Stage.BOUGHT)] == ["mint-a"]


def test_a_full_book_evicts_the_oldest_unbought_mint() -> None:
    book = LaunchBook(capacity=2, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))
    book.create(_launch("mint-b"))
    for stage in (Stage.SCREENING, Stage.READY, Stage.BOUGHT):
        book.advance("mint-a", stage)

    assert book.create(_launch("mint-c")) is True
    assert [launch.mint for launch in book] == ["mint-a", "mint-c"]


def test_a_book_of_bought_mints_refuses_and_counts_overflow() -> None:
    book = LaunchBook(capacity=1, idle_ttl_s=600.0)
    book.create(_launch("mint-a"))
    for stage in (Stage.SCREENING, Stage.READY, Stage.BOUGHT):
        book.advance("mint-a", stage)

    assert book.create(_launch("mint-b")) is False
    assert (len(book), book.overflow) == (1, 1)


def test_expire_drops_idle_unbought_launches_only() -> None:
    book = LaunchBook(capacity=4, idle_ttl_s=60.0)
    book.create(_launch("idle"))
    book.create(_launch("held"))
    book.create(_launch("busy"))
    for stage in (Stage.SCREENING, Stage.READY, Stage.BOUGHT):
        book.advance("held", stage)
    book.trade(
        "busy", user="u", is_buy=True, s_lamports=1, t_units=1, real_sol_lamports=1, at=START + 50
    )

    assert book.expire(START + 61) == ["idle"]
    assert [launch.mint for launch in book] == ["held", "busy"]
