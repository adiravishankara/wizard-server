"""Simple autoplay for solo practice hands.

Keeps bot logic out of app/core/game.py. Bots always pick a legal move:
lowest legal bid (respecting hook), first legal card, hearts if choosing trump.
"""
from __future__ import annotations

import asyncio
from typing import Iterable, List, Optional

from app.services import game_flow
from app.services.lobby import peek_meta, phase_of

_broadcast = None


def bind_broadcast(fn) -> None:
    global _broadcast
    _broadcast = fn


def _bot_seats(game_id: str) -> List[int]:
    meta = peek_meta(game_id)
    if not meta or not meta.practice:
        return []
    return list(meta.practice_bots or [])


async def kick(game_id: str, game) -> None:
    """Schedule a short chain of bot actions until a human must act."""
    if not _bot_seats(game_id):
        return
    asyncio.create_task(_run_bots(game_id))


async def _run_bots(game_id: str) -> None:
    from app.services.game_store import games

    # Small pause so the human sees each step.
    await asyncio.sleep(0.35)
    for _ in range(40):
        game = games.get(game_id)
        if game is None:
            return
        bots = set(_bot_seats(game_id))
        if not bots:
            return
        flow = game_flow.get_flow(game_id)
        if flow.stage == "round_complete":
            return
        phase = phase_of(game)
        acted = False
        if phase == "waiting_trump":
            pid = game.state.current_player
            if pid in bots and game.choose_trump(pid, "H"):
                game_flow.on_trump_chosen(game_id, game, pid, "H")
                acted = True
        elif phase == "bidding":
            pid = _next_bot_bidder(game, bots)
            if pid is not None:
                bid = _safe_bid(game, pid)
                ok, _ = game.submit_bid(pid, bid)
                if ok:
                    game_flow.on_bid(game_id, game, pid, bid)
                    acted = True
        elif phase == "playing":
            if flow.stage == "trick_complete" and flow.ends_at:
                return
            pid = game.state.current_player
            if pid in bots:
                idx = _first_legal_index(game, pid)
                if idx is not None:
                    hand = game.state.hands.get(pid, [])
                    card = hand[idx]
                    completed = (
                        list(game.state.current_trick) + [(pid, card)]
                        if len(game.state.current_trick) + 1 == len(game.state.players)
                        else None
                    )
                    label = game_flow.card_label(card)
                    if game.play_card(pid, idx):
                        await game_flow.after_play(
                            game_id,
                            game,
                            pid,
                            label,
                            completed_trick=completed,
                            phase_before="playing",
                        )
                        acted = True
        elif phase == "round_over":
            for pid in bots:
                game.player_ready(pid)
            if phase_of(game) != "round_over":
                game_flow.on_round_start(game_id, game)
                acted = True
            else:
                return
        else:
            return

        if acted and _broadcast:
            await _broadcast(game_id, game)
            await asyncio.sleep(0.35)
        else:
            return


def _next_bot_bidder(game, bots: Iterable[int]) -> Optional[int]:
    hook = game.hook_enabled()
    mode = getattr(game.state.bidding_mode, "value", game.state.bidding_mode)
    ordered = mode in ("sequential", "canadian") or hook
    if ordered:
        pid = game.state.current_player
        return pid if pid in bots and pid not in game.state.bids else None
    for pid in bots:
        if pid not in game.state.bids:
            return pid
    return None


def _safe_bid(game, pid: int) -> int:
    forbidden = None
    if pid == game.state.dealer_idx:
        forbidden = game.forbidden_dealer_bid()
    for bid in range(0, game.state.current_round + 1):
        if bid == forbidden:
            continue
        return bid
    return 0


def _first_legal_index(game, pid: int) -> Optional[int]:
    hand = game.state.hands.get(pid, [])
    legal_ids = {id(c) for c in game.get_legal_plays(pid)}
    for i, card in enumerate(hand):
        if id(card) in legal_ids:
            return i
    return 0 if hand else None
