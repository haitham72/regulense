"""Who answers when the visitor is over the per-minute limit, when OpenAI fails, and
when the backup fails too -- on the blocking and the streaming routes."""
import asyncio
import json
import time
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.api.routers import ask as ask_router
from app.api.routers import cross_check
from app.api.schemas.ask import AskRequest
from app.api.schemas.cross_check import CrossCheckRegulationRequest
from app.core import config, retrieval
from tests.conftest import QUERY_VEC, fake_request, seed_document, seed_official_doc

QUESTION = "What are the telehealth standards?"
RAW = "Error code: 404 - The requested model does not exist"
IP = "127.0.0.1"


@pytest.fixture(autouse=True)
def _env(conn, redis_conn, monkeypatch):
    def _reset():
        with conn.cursor() as cur:
            cur.execute("TRUNCATE answer_cache, documents RESTART IDENTITY CASCADE")
        conn.commit()

    _reset()
    seed_official_doc(conn, score=0.7)
    conn.commit()
    monkeypatch.setattr(retrieval, "embed", lambda text: QUERY_VEC)
    monkeypatch.setattr(retrieval, "_safe_check_relevance",
                        lambda *a, **kw: {"is_relevant": True, "message": "", "suggestions": []})
    monkeypatch.setattr(retrieval, "_openai_degraded_until", 0.0)
    monkeypatch.setattr(retrieval, "_openai_calls_by_ip", {})
    monkeypatch.setattr(ask_router, "get_connection", lambda: conn)
    monkeypatch.setattr(ask_router, "release_connection", lambda c: None)
    yield
    retrieval._openai_degraded_until = 0.0
    conn.rollback()
    _reset()


def _over_limit():
    retrieval._openai_calls_by_ip["testclient"] = [time.time()] * retrieval.OPENAI_PER_IP_LIMIT


def _openai(monkeypatch, fail=False):
    def create(**kwargs):
        if fail:
            raise ValueError(RAW)
        if kwargs["stream"]:
            return iter([MagicMock(choices=[MagicMock(delta=MagicMock(content="From OpenAI."))])])
        return MagicMock(choices=[MagicMock(message=MagicMock(content="From OpenAI."))])

    fake = MagicMock()
    fake.chat.completions.create.side_effect = create
    monkeypatch.setattr(retrieval, "client", fake)
    return fake.chat.completions.create


def _backup(monkeypatch, fail=False):
    fake = MagicMock()
    create = fake.chat.completions.create
    if fail:
        create.side_effect = ValueError(RAW)
    else:
        create.return_value = MagicMock(choices=[MagicMock(message=MagicMock(content="From backup."))])
    monkeypatch.setattr(retrieval, "nararouter_client", fake)
    return create


def _ask():
    return ask_router.ask(request=fake_request(), req=AskRequest(question=QUESTION))


def _ask_stream(conn):
    events = list(retrieval.answer_question_stream(
        conn, QUESTION, superseded_filter=True, client_ip="testclient"))
    return events, events[-1]["result"]


def _cached_rows(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM answer_cache")
        return cur.fetchone()[0]


def test_backup_model_default():
    assert config.NARAROUTER_MODEL == "glm-5.3-flash-free"


@pytest.mark.parametrize("stream", [False, True])
def test_over_limit_uses_mini_on_openai_and_says_so(conn, monkeypatch, stream):
    openai, backup = _openai(monkeypatch), _backup(monkeypatch)
    _over_limit()

    result = _ask_stream(conn)[1] if stream else _ask()

    assert openai.call_args.kwargs["model"] == "gpt-4o-mini"
    assert openai.call_args.kwargs["temperature"] == 0
    assert result["model_used"] == "gpt-4o-mini"
    assert result["rate_limited"] is True and "fallback_used" not in result
    assert retrieval._openai_is_degraded() is False
    backup.assert_not_called()
    assert _cached_rows(conn) == 0


@pytest.mark.parametrize("stream", [False, True])
def test_openai_down_backup_answers(conn, monkeypatch, stream):
    _openai(monkeypatch, fail=True)
    backup = _backup(monkeypatch)

    result = _ask_stream(conn)[1] if stream else _ask()

    assert backup.call_args.kwargs["model"] == "glm-5.3-flash-free"
    assert result["answer"] == "From backup."
    assert result["model_used"] == "glm-5.3-flash-free"
    assert result["fallback_used"] is True and "rate_limited" not in result


@pytest.mark.parametrize("over_limit", [False, True])
@pytest.mark.parametrize("backup_configured", [False, True])
def test_both_down_ask_shows_plain_sentence(monkeypatch, over_limit, backup_configured):
    _openai(monkeypatch, fail=True)
    _backup(monkeypatch, fail=True)
    if not backup_configured:
        monkeypatch.setattr(retrieval, "nararouter_client", None)
    if over_limit:
        _over_limit()

    with pytest.raises(HTTPException) as caught:
        _ask()

    assert caught.value.status_code == 503
    assert caught.value.detail == config.BUSY_MESSAGE


def _stream_body():
    response = ask_router.ask_stream(request=fake_request(), req=AskRequest(question=QUESTION))

    async def read():
        return "".join([part async for part in response.body_iterator])

    return asyncio.run(read())


@pytest.mark.parametrize("backup_configured", [False, True])
def test_both_down_stream_shows_plain_sentence(monkeypatch, backup_configured):
    _openai(monkeypatch, fail=True)
    _backup(monkeypatch, fail=True)
    if not backup_configured:
        monkeypatch.setattr(retrieval, "nararouter_client", None)

    body = _stream_body()

    last = json.loads(body.strip().split("\n\n")[-1].removeprefix("data: "))
    assert last == {"step": "error", "detail": config.BUSY_MESSAGE}
    assert "404" not in body


def test_embedding_failure_is_also_plain(monkeypatch):
    def boom(text):
        raise ValueError(RAW)

    monkeypatch.setattr(retrieval, "embed", boom)
    with pytest.raises(HTTPException) as caught:
        _ask()
    assert caught.value.detail == config.BUSY_MESSAGE
    assert "404" not in _stream_body()


@pytest.mark.parametrize("model", ["gpt-4o-mini", "glm-5.3-flash-free"])
def test_cross_check_names_a_stand_in_model(conn, monkeypatch, model):
    reply = MagicMock(choices=[MagicMock(message=MagicMock(content="Comparison."))])
    monkeypatch.setattr(cross_check, "get_connection", lambda: conn)
    monkeypatch.setattr(cross_check, "release_connection", lambda c: None)
    monkeypatch.setattr(cross_check, "chat_completion", lambda *a, **kw: (reply, model))
    monkeypatch.setattr(cross_check, "find_related_official_docs", lambda *a, **kw: [
        {"doc_code": "X", "title": "T", "version": "1", "authority": "DHA", "page": 1, "text": "t"}])
    monkeypatch.setattr(cross_check, "embed", lambda text: QUERY_VEC)
    doc_id = seed_document(conn, doc_code="RESEARCH/X", tier="research")
    req = CrossCheckRegulationRequest(
        doc_code="RESEARCH/X", current_document_id=doc_id, cited_text="c", cited_page=1,
        question="How does this relate?")

    assert cross_check.cross_check_regulation(fake_request(), req)["answered_by"] == model
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cross_check_cache WHERE current_document_id = %s", (doc_id,))
        assert cur.fetchone()[0] == 0
