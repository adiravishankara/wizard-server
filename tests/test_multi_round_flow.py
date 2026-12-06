"""Regression: play multiple full rounds end-to-end through HTTP + websocket.

Covers server-side trick_complete / round_complete auto-advance timers and
ready → next deal without leaving clients stuck on a stale flow stage.
"""
import time

import httpx

from app.services import game_flow
from app.services.trick_hold import get_hold
from test_multiplayer import (
    bid_all,
    drain,
    maybe_choose_trump,
    ready_all,
    seat,
    start_game,
)


def _drain_optional(players, timeout=0.2):
    try:
        drain(players, timeout=timeout)
        return True
    except TimeoutError:
        return False


def _await_round_pause_clear(players, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = players[0].state
        if st.get("phase") == "round_over" and not st.get("round_pause"):
            flow = st.get("flow") or {}
            if flow.get("stage") == "round_over":
                return st
        _drain_optional(players, timeout=0.12)
        time.sleep(0.02)
    raise AssertionError(
        f"round pause stuck: phase={players[0].state.get('phase')} "
        f"round_pause={players[0].state.get('round_pause')} flow={players[0].state.get('flow')}"
    )


def test_three_player_full_game_via_router_and_ws(live_server, monkeypatch):
    """Play an entire 3-player game (20 rounds) with shortened pause timers."""
    monkeypatch.setattr(game_flow, "ROUND_PAUSE_S", 0.05)
    monkeypatch.setattr(game_flow, "TRICK_PAUSE_S", 0.02)
    with httpx.Client(base_url=live_server["http"], timeout=60) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "sequential")
        start_game(http, players)
        for hand in range(1, 21):
            maybe_choose_trump(http, players)
            assert players[0].state["phase"] == "bidding"
            assert players[0].state["current_round"] == hand
            for p in players:
                assert len(p.state["hand"]) == hand
            # Flow must not be stuck on a prior pause stage after ready/deal.
            flow = players[0].state.get("flow") or {}
            assert flow.get("stage") in ("bidding", "waiting_trump")
            assert players[0].state.get("round_pause") is False

            bid_all(http, players, "sequential")
            assert players[0].state["phase"] == "playing"
            # Last hand ends in game_over, earlier hands in round_over.
            game_id = players[0].game_id
            safety = 0
            while players[0].state["phase"] == "playing":
                safety += 1
                assert safety < 200
                current = players[0].state["current_player"]
                actor = next(p for p in players if p.player_id == current)
                legal = actor.state.get("legal_moves") or [0]
                assert http.post(
                    f"/api/game/{game_id}/action",
                    json={"player_id": current, "action": "play", "value": legal[0]},
                ).status_code == 200
                drain(players)
            assert players[0].state["phase"] in ("round_over", "game_over")

            if players[0].state["phase"] == "game_over":
                if players[0].state.get("round_pause"):
                    deadline = time.time() + 2
                    while time.time() < deadline and players[0].state.get("round_pause"):
                        _drain_optional(players)
                        time.sleep(0.02)
                assert (players[0].state.get("flow") or {}).get("stage") == "game_over"
                assert get_hold(players[0].game_id) is None
                break

            _await_round_pause_clear(players)
            assert get_hold(players[0].game_id) is None
            ready_all(http, players)
            # After ready, engine must have dealt the next hand and cleared pause.
            assert players[0].state["phase"] in ("bidding", "waiting_trump")
            assert players[0].state["current_round"] == hand + 1
            assert (players[0].state.get("flow") or {}).get("stage") in (
                "bidding",
                "waiting_trump",
            )
        else:
            raise AssertionError("game never reached game_over")
        assert players[0].state["phase"] == "game_over"
        assert players[0].state["current_round"] == 20


def test_practice_five_card_hand_starts(live_server):
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        r = http.post("/api/game/practice", json={"name": "Adi", "cards": 5})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["practice"] is True
        assert body["cards"] == 5
        assert "token" in body and "game_id" in body
        from test_multiplayer import Player

        p = Player(body["game_id"], body["player_id"], body["token"], body["name"])
        p.connect(live_server["ws"])
        # Bots may act and push extra states; drain a few.
        for _ in range(6):
            try:
                drain([p], timeout=0.8)
            except TimeoutError:
                break
        assert p.state["current_round"] == 5
        assert len(p.state["players"]) == 3
        assert p.state["phase"] in ("bidding", "waiting_trump", "playing", "round_over", "game_over")
        if p.state["phase"] in ("bidding", "waiting_trump", "playing"):
            assert len(p.state["hand"]) == 5
