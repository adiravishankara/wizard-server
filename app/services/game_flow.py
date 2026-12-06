"""Hand / trick flow outside app/core/game.py.

Stages (wire field ``flow.stage``):
  lobby → waiting_trump → bidding → playing ↔ trick_complete
       → round_complete → round_over | game_over

``trick_complete`` keeps the finished trick visible (trick_hold) until the
winner leads. ``round_complete`` keeps that last trick up for ROUND_PAUSE_S
on a **server** timer, then advances to ready-up / game over. Clients may
skip the round pause locally; the server never waits on client acks.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.services import game_log
from app.services.lobby import phase_of
from app.services.trick_hold import HeldTrick, clear_hold, get_hold, set_hold

TRICK_PAUSE_S = 1.25
ROUND_PAUSE_S = 4.5


@dataclass
class FlowState:
    stage: str = "lobby"
    ends_at: Optional[float] = None  # unix seconds; client countdown
    trick_no: int = 0
    pending_phase: Optional[str] = None  # round_over | game_over after round pause
    _task: Optional[asyncio.Task] = field(default=None, repr=False)


_flows: Dict[str, FlowState] = {}
_broadcast = None  # set by router: async (game_id, game) -> None


def bind_broadcast(fn) -> None:
    global _broadcast
    _broadcast = fn


def clear_all() -> None:
    for st in list(_flows.values()):
        if st._task and not st._task.done():
            st._task.cancel()
    _flows.clear()


def get_flow(game_id: str) -> FlowState:
    return _flows.setdefault(game_id, FlowState())


def drop_flow(game_id: str) -> None:
    st = _flows.pop(game_id, None)
    if st and st._task and not st._task.done():
        st._task.cancel()
    clear_hold(game_id)


def sync_stage_from_engine(game_id: str, game) -> FlowState:
    """Map engine phase → flow stage when not in a timed pause."""
    st = get_flow(game_id)
    phase = phase_of(game)
    # If the engine already advanced (ready → next deal), drop stale pause stages
    # so clients never stay stuck on round_complete / trick_complete.
    if st.stage == "round_complete" and phase not in ("round_over", "game_over"):
        _cancel_task(st)
        clear_hold(game_id)
        st.stage = phase
        st.ends_at = None
        st.pending_phase = None
        return st
    if st.stage == "trick_complete" and phase != "playing":
        _cancel_task(st)
        clear_hold(game_id)
        st.stage = phase
        st.ends_at = None
        st.pending_phase = None
        return st
    if st.stage in ("trick_complete", "round_complete") and st.ends_at and time.time() < st.ends_at:
        return st
    if st.stage == "round_complete" and st.pending_phase:
        return st
    if st.stage == "trick_complete" and get_hold(game_id):
        # Hold until next lead; stay trick_complete for the wire.
        return st
    st.stage = phase
    st.ends_at = None
    st.pending_phase = None
    return st


def flow_wire(game_id: str, game) -> Dict[str, Any]:
    st = sync_stage_from_engine(game_id, game)
    out: Dict[str, Any] = {
        "stage": st.stage,
        "trick_no": st.trick_no,
        "ends_at": st.ends_at,
        "trick_pause_s": TRICK_PAUSE_S,
        "round_pause_s": ROUND_PAUSE_S,
    }
    if st.pending_phase:
        out["pending_phase"] = st.pending_phase
    return out


def _cancel_task(st: FlowState) -> None:
    if st._task and not st._task.done():
        st._task.cancel()
    st._task = None


async def _sleep_then(game_id: str, delay: float, coro_factory) -> None:
    try:
        await asyncio.sleep(delay)
        await coro_factory()
    except asyncio.CancelledError:
        return
    except Exception as exc:
        game_log.error("flow timer failed", game_id=game_id, exc=exc)


def on_game_created(game_id: str, host: str, mode: str) -> None:
    drop_flow(game_id)
    get_flow(game_id).stage = "lobby"
    game_log.info("game created", game_id=game_id, player=host, bidding_mode=mode)


def on_player_joined(game_id: str, name: str, seat: int, *, created: bool = False) -> None:
    if not created:
        game_log.info("player joined", game_id=game_id, player=name, seat=seat)


def on_player_disconnected(game_id: str, name: str, seat: int) -> None:
    game_log.info("player disconnected", game_id=game_id, player=name, seat=seat)


def on_player_reconnected(game_id: str, name: str, seat: int) -> None:
    game_log.info("player reconnected", game_id=game_id, player=name, seat=seat)


def on_round_start(game_id: str, game) -> None:
    st = get_flow(game_id)
    _cancel_task(st)
    clear_hold(game_id)
    st.trick_no = 0
    st.ends_at = None
    st.pending_phase = None
    phase = phase_of(game)
    st.stage = phase
    trump = game.state.trump_suit or "none"
    game_log.info(
        "round start",
        game_id=game_id,
        round=game.state.current_round,
        dealer=game_log.player_name(game, game.state.dealer_idx),
        trump=trump,
        phase=phase,
    )


def on_bid(game_id: str, game, player_id: int, bid: int) -> None:
    st = get_flow(game_id)
    st.stage = phase_of(game)
    game_log.info(
        "bid",
        game_id=game_id,
        player=game_log.player_name(game, player_id),
        bid=bid,
        phase=st.stage,
    )


def on_trump_chosen(game_id: str, game, player_id: int, suit: str) -> None:
    get_flow(game_id).stage = phase_of(game)
    game_log.info(
        "trump chosen",
        game_id=game_id,
        player=game_log.player_name(game, player_id),
        trump=suit,
    )


async def after_play(
    game_id: str,
    game,
    player_id: int,
    card_label: str,
    *,
    completed_trick: Optional[HeldTrick],
    phase_before: str,
) -> None:
    """Single place that advances pause stages and schedules broadcasts."""
    st = get_flow(game_id)
    phase_after = phase_of(game)
    game_log.info(
        "card played",
        game_id=game_id,
        player=game_log.player_name(game, player_id),
        card=card_label,
        phase=phase_after,
    )

    if not completed_trick:
        # Mid-trick play (or lead after a held trick): clear hold / leave pause.
        if get_hold(game_id):
            clear_hold(game_id)
        _cancel_task(st)
        st.ends_at = None
        st.pending_phase = None
        st.stage = phase_after
        return

    st.trick_no += 1
    set_hold(game_id, completed_trick)
    winner = game.state.current_player
    game_log.info(
        "trick won",
        game_id=game_id,
        player=game_log.player_name(game, winner),
        trick=st.trick_no,
        round=game.state.current_round,
    )

    if phase_after in ("round_over", "game_over"):
        scores = ",".join(str(s) for s in game.state.scores)
        game_log.info(
            "round end" if phase_after == "round_over" else "game end",
            game_id=game_id,
            round=game.state.current_round,
            scores=scores,
            phase=phase_after,
        )
        await _enter_round_complete(game_id, game, phase_after)
        return

    await _enter_trick_complete(game_id, game)


async def _enter_trick_complete(game_id: str, game) -> None:
    st = get_flow(game_id)
    _cancel_task(st)
    st.stage = "trick_complete"
    st.ends_at = time.time() + TRICK_PAUSE_S
    st.pending_phase = None

    async def _mark_playing():
        cur = get_flow(game_id)
        if cur.stage != "trick_complete":
            return
        # Keep hold until lead; only clear the timed "pause" marker.
        cur.stage = "trick_complete"
        cur.ends_at = None
        if _broadcast and game_id in __import__("app.services.game_store", fromlist=["games"]).games:
            from app.services.game_store import games
            g = games.get(game_id)
            if g is not None:
                await _broadcast(game_id, g)

    st._task = asyncio.create_task(_sleep_then(game_id, TRICK_PAUSE_S, _mark_playing))


async def _enter_round_complete(game_id: str, game, pending_phase: str) -> None:
    st = get_flow(game_id)
    _cancel_task(st)
    st.stage = "round_complete"
    st.pending_phase = pending_phase
    st.ends_at = time.time() + ROUND_PAUSE_S

    async def _finish():
        cur = get_flow(game_id)
        # Bail if ready/next-round already advanced the flow (no client ack needed).
        if cur.stage != "round_complete":
            return
        done_phase = cur.pending_phase or pending_phase
        clear_hold(game_id)
        if cur.stage != "round_complete":
            return
        cur.stage = done_phase
        cur.pending_phase = None
        cur.ends_at = None
        from app.services.game_store import games
        g = games.get(game_id)
        if g is not None and _broadcast:
            await _broadcast(game_id, g)

    st._task = asyncio.create_task(_sleep_then(game_id, ROUND_PAUSE_S, _finish))


def card_label(card) -> str:
    if card is None:
        return "?"
    typ = getattr(card.type, "value", card.type)
    if typ == "wizard":
        return "W"
    if typ == "jester":
        return "J"
    return f"{card.suit}{card.rank}"
