"""Server-side hand/trick flow: pauses, broadcasts, no client-ack deadlock."""
import time

import httpx

from app.services import game_flow
from app.services.trick_hold import get_hold
from test_multiplayer import (
    bid_all,
    by_id,
    drain,
    maybe_choose_trump,
    play_rounds,
    play_until_round_over,
    ready_all,
    seat,
    start_game,
)


def _drain_optional(players, timeout=0.25):
    try:
        drain(players, timeout=timeout)
        return True
    except TimeoutError:
        return False


def _await_round_pause_clear(players, timeout=2.0):
    """Server timer ends round_complete; clients need not ack."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = players[0].state
        if st.get("phase") == "round_over" and not st.get("round_pause"):
            flow = st.get("flow") or {}
            if flow.get("stage") == "round_over":
                return st
        _drain_optional(players, timeout=0.15)
        time.sleep(0.02)
    raise AssertionError(
        f"round pause did not clear: phase={players[0].state.get('phase')} "
        f"round_pause={players[0].state.get('round_pause')} flow={players[0].state.get('flow')}"
    )


def _await_flow_stage(players, stage, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        flow = (players[0].state.get("flow") or {})
        if flow.get("stage") == stage:
            return flow
        _drain_optional(players, timeout=0.15)
        time.sleep(0.02)
    raise AssertionError(f"expected flow.stage={stage}, got {players[0].state.get('flow')}")


def test_flow_trick_complete_then_lead_clears_hold(live_server):
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "sequential")
        play_rounds(http, players, "sequential", rounds=1)
        maybe_choose_trump(http, players)
        bid_all(http, players, "sequential")
        n = len(players)
        for _ in range(n):
            current = players[0].state["current_player"]
            actor = by_id(players, current)
            legal = actor.state.get("legal_moves") or [0]
            assert http.post(
                f"/api/game/{players[0].game_id}/action",
                json={"player_id": current, "action": "play", "value": legal[0]},
            ).status_code == 200
            drain(players)

        assert players[0].state.get("trick_complete") is True
        flow = players[0].state.get("flow") or {}
        assert flow.get("stage") == "trick_complete"
        assert flow.get("trick_no") == 1
        assert get_hold(players[0].game_id)
        winner = players[0].state["current_player"]
        assert by_id(players, winner).state.get("legal_moves")

        # Lead next trick — single place that clears hold.
        actor = by_id(players, winner)
        legal = actor.state.get("legal_moves") or [0]
        assert http.post(
            f"/api/game/{players[0].game_id}/action",
            json={"player_id": winner, "action": "play", "value": legal[0]},
        ).status_code == 200
        drain(players)
        assert players[0].state.get("trick_complete") is False
        assert (players[0].state.get("flow") or {}).get("stage") == "playing"
        assert get_hold(players[0].game_id) is None


def test_flow_round_complete_auto_advances_without_client_ack(live_server, monkeypatch):
    monkeypatch.setattr(game_flow, "ROUND_PAUSE_S", 0.15)
    with httpx.Client(base_url=live_server["http"], timeout=10) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "sequential")
        start_game(http, players)
        maybe_choose_trump(http, players)
        bid_all(http, players, "sequential")
        play_until_round_over(http, players)
        assert players[0].state["phase"] == "round_over"
        st = players[0].state
        if st.get("round_pause") or (st.get("flow") or {}).get("stage") == "round_complete":
            assert st.get("trick_complete") is True or get_hold(players[0].game_id)
            _await_flow_stage(players, "round_complete")
            _await_round_pause_clear(players)
        else:
            # Pause may already have elapsed if drain was slow.
            _await_round_pause_clear(players)
        assert players[0].state["phase"] == "round_over"
        assert players[0].state.get("round_pause") is False
        assert get_hold(players[0].game_id) is None


def test_full_three_player_several_rounds_with_flow(live_server, monkeypatch):
    monkeypatch.setattr(game_flow, "ROUND_PAUSE_S", 0.08)
    monkeypatch.setattr(game_flow, "TRICK_PAUSE_S", 0.05)
    with httpx.Client(base_url=live_server["http"], timeout=30) as http:
        players = seat(http, live_server["ws"], ["Ada", "Bea", "Cal"], "sequential")
        play_rounds(http, players, "sequential", rounds=3)
        assert players[0].state["current_round"] >= 3

        # Multi-card round: trick → trick hold → lead → … → round pause → scores
        maybe_choose_trump(http, players)
        bid_all(http, players, "sequential")
        assert players[0].state["phase"] == "playing"
        hand_len = len(players[0].state["hand"])
        assert hand_len >= 2

        # First trick completes → hold / trick_complete
        for _ in range(len(players)):
            current = players[0].state["current_player"]
            actor = by_id(players, current)
            legal = actor.state.get("legal_moves") or [0]
            assert http.post(
                f"/api/game/{players[0].game_id}/action",
                json={"player_id": current, "action": "play", "value": legal[0]},
            ).status_code == 200
            drain(players)
        assert players[0].state.get("trick_complete") is True
        assert (players[0].state.get("flow") or {}).get("stage") == "trick_complete"

        # Finish the rest of the round
        play_until_round_over(http, players)
        assert players[0].state["phase"] == "round_over"
        _await_round_pause_clear(players)
        assert players[0].state.get("round_pause") is False
        assert get_hold(players[0].game_id) is None

        ready_all(http, players)
        assert players[0].state["phase"] in ("bidding", "waiting_trump", "playing")
        flow = players[0].state.get("flow") or {}
        assert flow.get("stage") in ("bidding", "waiting_trump", "playing")
