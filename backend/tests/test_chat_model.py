"""CHAT_MODEL / reasoning-effort settings: OpenAI call parameters, the unchanged
fallback and local parameters, keep-alive while the model reasons, and a cache that
only serves answers written by the configured model."""
import time
from unittest.mock import MagicMock

import pytest

from app.core import answer_cache, config, retrieval
from app.core.cache_warmup import warm_all_caches
from app.core.diff_cache import lookup_diff_cache, store_diff_cache
from tests.conftest import QUERY_VEC, seed_document, seed_official_doc

MESSAGES = [{"role": "user", "content": "q"}]
REASONING = {"reasoning_effort": "medium"}


@pytest.fixture(autouse=True)
def _clean(conn, monkeypatch):
    monkeypatch.setattr(retrieval, "_openai_degraded_until", 0.0)

    def _reset():
        with conn.cursor() as cur:
            cur.execute("TRUNCATE answer_cache, documents RESTART IDENTITY CASCADE")
        conn.commit()

    _reset()
    yield
    retrieval._openai_degraded_until = 0.0
    conn.rollback()
    _reset()


def _spy(monkeypatch, name="client", **create_kwargs):
    fake = MagicMock()
    fake.chat.completions.create.configure_mock(**create_kwargs)
    monkeypatch.setattr(retrieval, name, fake)
    return fake.chat.completions.create


def _chunk(text):
    return MagicMock(choices=[MagicMock(delta=MagicMock(content=text))])


def test_default_is_terra_at_medium():
    assert retrieval.CHAT_MODEL == "gpt-6.1-terra"
    assert retrieval.CHAT_REASONING_EFFORT == "medium"
    assert config.GUARDRAIL_MODEL == "gpt-4o-mini"


def test_normal_call_uses_reasoning_parameters(monkeypatch):
    create = _spy(monkeypatch)
    retrieval.chat_completion(MESSAGES)
    assert create.call_args.kwargs == {
        "model": "gpt-6.1-terra", "messages": MESSAGES, "stream": False, **REASONING}


def test_guardrail_model_keeps_temperature_and_max_tokens(monkeypatch):
    create = _spy(monkeypatch)
    retrieval.chat_completion(MESSAGES, max_tokens=400, model=config.GUARDRAIL_MODEL)
    assert create.call_args.kwargs == {
        "model": "gpt-4o-mini", "messages": MESSAGES, "stream": False,
        "temperature": 0, "max_tokens": 400}


def test_fallback_parameters_are_unchanged(monkeypatch):
    _spy(monkeypatch, side_effect=ValueError("down"))
    nara = _spy(monkeypatch, "nararouter_client")
    retrieval.chat_completion(MESSAGES, max_tokens=400)
    assert nara.call_args.kwargs == {
        "model": retrieval.NARAROUTER_MODEL, "messages": MESSAGES, "temperature": 0,
        "stream": False, "max_tokens": 400}


def test_local_parameters_are_unchanged(monkeypatch):
    local = _spy(monkeypatch, "local_client")
    local.return_value.choices = [MagicMock(message=MagicMock(content="local answer"))]
    retrieval.generate_answer("q", [{"page": 1, "text": "t"}], provider="local", model="m")
    assert set(local.call_args.kwargs) == {"model", "messages", "temperature"}
    assert local.call_args.kwargs["temperature"] == 0


def test_streaming_call_uses_reasoning_parameters_and_stays_alive(conn, redis_conn, monkeypatch):
    seed_official_doc(conn, score=0.7)
    monkeypatch.setattr(retrieval, "embed", lambda text: QUERY_VEC)
    monkeypatch.setattr(retrieval, "STREAM_HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(retrieval, "_safe_check_relevance",
                        lambda *a, **kw: {"is_relevant": True, "message": "", "suggestions": []})

    def _thinking_stream(**kwargs):
        time.sleep(0.2)  # silent while the model reasons
        return iter([_chunk("Answer "), _chunk("text.[1]")])

    create = _spy(monkeypatch, side_effect=_thinking_stream)

    events = list(retrieval.answer_question_stream(conn, "Telehealth standards?", superseded_filter=False))

    kwargs = dict(create.call_args.kwargs)
    kwargs.pop("messages")
    assert kwargs == {"model": "gpt-6.1-terra", "stream": True, **REASONING}
    steps = [e["step"] for e in events]
    assert steps.index("heartbeat") < steps.index("answer_delta")
    assert events[-1]["result"]["answer"] == "Answer text.[1]"
    assert events[-1]["result"]["model_used"] == "gpt-6.1-terra"


def _result(model):
    return {"abstained": False, "answer": f"by {model}", "model_used": model}


def test_old_models_answers_are_kept_but_not_served(conn, redis_conn, monkeypatch):
    monkeypatch.setattr(config, "CHAT_MODEL", "gpt-4o-mini")
    answer_cache.store_answer_cache(conn, "Q one?", QUERY_VEC, True, None, _result("gpt-4o-mini"))
    monkeypatch.setattr(config, "CHAT_MODEL", "gpt-6.1-terra")

    assert answer_cache.lookup_answer_cache(conn, "Q one?", QUERY_VEC, True, None) is None
    redis_conn.flushall()
    assert warm_all_caches(conn)["ask_rows_loaded"] == 0
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM answer_cache")
        assert cur.fetchone()[0] == 1  # nothing deleted

    answer_cache.store_answer_cache(conn, "Q one?", QUERY_VEC, True, None, _result("gpt-6.1-terra"))
    redis_conn.flushall()
    hit = answer_cache.lookup_answer_cache(conn, "Q one?", QUERY_VEC, True, None)
    assert hit["result"]["answer"] == "by gpt-6.1-terra"

    monkeypatch.setattr(config, "CHAT_MODEL", "gpt-4o-mini")  # rollback finds old rows
    redis_conn.flushall()
    hit = answer_cache.lookup_answer_cache(conn, "Q one?", QUERY_VEC, True, None)
    assert hit["result"]["answer"] == "by gpt-4o-mini"


def test_fallback_answer_is_not_cached(conn, redis_conn):
    answer_cache.store_answer_cache(
        conn, "Q two?", QUERY_VEC, True, None, _result(retrieval.NARAROUTER_MODEL))
    assert answer_cache.lookup_answer_cache(conn, "Q two?", QUERY_VEC, True, None) is None


def test_diff_cache_separates_models(conn, redis_conn, monkeypatch):
    current = seed_document(conn, version="4")
    previous = seed_document(conn, version="3", superseded=True)
    result = {"available": True, "explanation": "old model"}

    monkeypatch.setattr(config, "CHAT_MODEL", "gpt-4o-mini")
    store_diff_cache(conn, current, previous, "What  changed?", result)
    monkeypatch.setattr(config, "CHAT_MODEL", "gpt-6.1-terra")

    assert lookup_diff_cache(conn, current, previous, "What  changed?") is None
    redis_conn.flushall()
    assert warm_all_caches(conn)["diff_rows_loaded"] == 0

    store_diff_cache(conn, current, previous, "What  changed?", {**result, "explanation": "new"})
    redis_conn.flushall()
    assert warm_all_caches(conn)["diff_rows_loaded"] == 1
    assert lookup_diff_cache(conn, current, previous, "what changed?")["result"]["explanation"] == "new"
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM diff_cache")
        assert cur.fetchone()[0] == 2  # the old row is still there
