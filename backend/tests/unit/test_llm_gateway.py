"""The backend never talks to an LLM provider directly: every call goes to the
LLM gateway (LiteLLM Proxy), which is the only place that holds provider API
keys and maps a model alias to a real provider/model."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import litellm
import pytest
from openai import OpenAI
from pydantic import BaseModel

from app.config import settings
from app.llm import gateway as llm


@pytest.fixture
def captured(monkeypatch):
    """Replaces the network call and records what the backend asked for."""
    sent: dict = {}

    def fake_completion(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))])

    monkeypatch.setattr(litellm, "completion", fake_completion)
    monkeypatch.setattr(settings, "llm_gateway_url", "http://gateway.test:4000")
    monkeypatch.setattr(settings, "llm_gateway_key", "sk-gateway-test")
    monkeypatch.setattr(settings, "llm_model", "configured-alias")
    return sent


def test_a_completion_goes_to_the_gateway_with_the_gateway_key(captured):
    llm.complete("hello")

    assert captured["api_base"] == "http://gateway.test:4000"
    assert captured["api_key"] == "sk-gateway-test"


def test_the_configured_alias_is_what_is_requested(captured):
    llm.complete("hello")

    assert captured["model"] == "openai/configured-alias"


def test_the_reply_text_is_returned(monkeypatch, captured):
    monkeypatch.setattr(
        litellm,
        "completion",
        lambda **kwargs: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="the answer"))]),
    )

    assert llm.complete("question") == "the answer"


def test_the_system_instruction_is_sent_before_the_prompt(captured):
    llm.complete("the prompt", system_instruction="be brief")

    assert captured["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "the prompt"},
    ]


class _Answer(BaseModel):
    value: int


def test_structured_completion_requests_the_schema_and_parses_the_reply(monkeypatch, captured):
    def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"value": 42}'))])

    monkeypatch.setattr(litellm, "completion", fake_completion)

    result = llm.complete_structured("what is the answer", _Answer)

    assert result == _Answer(value=42)
    assert captured["response_format"] is _Answer
    assert captured["api_base"] == "http://gateway.test:4000"


def test_audio_transcription_also_goes_through_the_gateway(monkeypatch, captured, tmp_path):
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"audio")
    segments = [{"start": 0, "end": 1, "text": "hello"}]
    def transcription(**kwargs):
        captured.update(kwargs)
        assert kwargs["file"].read() == b"audio"
        return SimpleNamespace(segments=segments)
    monkeypatch.setattr(litellm, "transcription", transcription)
    with llm.using_model("deepseek-flash"):
        assert llm.transcribe_audio(str(path)) == segments
    assert captured["api_base"] == "http://gateway.test:4000"
    assert captured["api_key"] == "sk-gateway-test"
    assert captured["model"] == "openai/transcribe"
    assert captured["response_format"] == "verbose_json"
    assert captured["max_retries"] == 0
    assert captured["file"].closed


# --- choosing the model for one run ------------------------------------------
# A teacher picks the model per generation, so the choice travels with the run rather
# than through the signature of every function in the pipeline: ten call sites across
# generation, chat and ingestion would otherwise each grow a parameter.


def test_a_chosen_alias_overrides_the_configured_one(captured):
    with llm.using_model("deepseek-flash"):
        llm.complete("hello")

    assert captured["model"] == "openai/deepseek-flash"


def test_choosing_nothing_leaves_the_configured_alias_alone(captured):
    with llm.using_model(None):
        llm.complete("hello")

    assert captured["model"] == "openai/configured-alias"


def test_the_choice_does_not_outlive_the_block(captured):
    with llm.using_model("deepseek-flash"):
        pass
    llm.complete("hello")

    assert captured["model"] == "openai/configured-alias"


def test_the_choice_does_not_leak_out_of_a_block_that_raises(captured):
    """A generation run that fails must not leave the next one on someone else's model."""
    with pytest.raises(RuntimeError), llm.using_model("deepseek-flash"):
        raise RuntimeError("sinh that bai")
    llm.complete("hello")

    assert captured["model"] == "openai/configured-alias"


def test_a_nested_choice_restores_the_outer_one(captured):
    with llm.using_model("deepseek-flash"):
        with llm.using_model("claude-fast"):
            llm.complete("inner")
            assert captured["model"] == "openai/claude-fast"
        llm.complete("outer")

    assert captured["model"] == "openai/deepseek-flash"


class _Formula(BaseModel):
    reason: str
    ok: bool


def test_a_structured_reply_with_a_raw_control_character_in_a_string_is_still_read(monkeypatch, captured):
    """Model hay viết công thức kiểu LaTeX và để lọt ký tự điều khiển trần (tab, xuống dòng) vào
    giữa chuỗi JSON. Trình đọc nghiêm từ chối cả câu trả lời, và một bước kiểm hỏng như vậy làm
    hỏng cả lượt sinh module, dù nội dung vẫn đọc được và vẫn đúng schema."""
    reply = '{"reason": "vì \\frac{1}{x}\tvà dòng mới\nở đây", "ok": true}'

    def fake_completion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])

    monkeypatch.setattr(litellm, "completion", fake_completion)

    result = llm.complete_structured("kiểm tra", _Formula)

    assert result.ok is True
    # JSON reads the model's \f of \frac as a form feed; the command is put back, the real tab and line stay.
    assert r"\frac{1}{x}" + "\tvà dòng mới\nở đây" in result.reason


def test_latex_commands_that_json_read_as_control_characters_come_back(monkeypatch, captured):
    """\\b, \\f, \\n, \\r and \\t are JSON escapes, so \\backslash, \\text or \\neq written with one backslash
    reached the lesson as a backspace, a tab or a line break, and Moodle showed "ext" and "rac" in their place.
    A line break outside a formula is the model's own and stays, and so is one right after $$ before a lone e or u,
    which reads the same as \\ne or \\nu: the opening variable is the likelier one there."""
    reply = ('{"reason": "Với $\\text{N}$, $a \\neq b$, $\\theta \\to 0$ và $\\left(x\\right)$, '
             'X \\backslash a; dòng\\nhai; $$\\ne = mc^2$$ $$\\text{x}$$ $$\\nabla f = 0$$; giá $5 cho $\\text{N}$; $5 ($\\theta$); $5\\n$\\text{M}$ và $\\nexists x$; $$\\nu^2$$; mã:\\n\\tfrac = 1\\n\\t\\tto = 2\\n  \\ttext = 3; $$a\\n\\theta$$; Giá $5\\n\\n\\tfrac = \\"$USD\\"; $$\\n\\nabla f = 0\\n$$; Giá mẫu: $5.\\n\\nexists = \\"$\\" in price", "ok": true}')

    def fake_completion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])

    monkeypatch.setattr(litellm, "completion", fake_completion)

    reason = llm.complete_structured("kiểm tra", _Formula).reason

    assert reason == r"Với $\text{N}$, $a \neq b$, $\theta \to 0$ và $\left(x\right)$, X \backslash a; dòng" + "\nhai; $$\ne = mc^2$$ $$\\text{x}$$ $$\\nabla f = 0$$; giá $5 cho $\\text{N}$; $5 ($\\theta$); $5" + "\n" + r"$\text{M}$ và $\nexists x$; $$" + "\nu^2$$; mã:\n\tfrac = 1\n\t\tto = 2\n  \ttext = 3; $$a\n" + r"\theta$$; Giá $5" + '\n\n\tfrac = "$USD"; $$\n' + r"\nabla f = 0" + '\n$$; Giá mẫu: $5.\n\nexists = "$" in price'


def test_a_character_postgresql_refuses_never_leaves_the_gateway(monkeypatch, captured):
    """PostgreSQL refuses U+0000 and half of a surrogate pair, so one such character in a reply failed a whole
    module at save. A whole emoji, written as a pair of escapes, is kept."""
    replies = iter(['{"reason": "a\\u0000b\\ud83d \\ud83d\\ude00", "ok": true}', "plain\x00te\udc00xt"])

    def fake_completion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(replies)))])

    monkeypatch.setattr(litellm, "completion", fake_completion)

    assert llm.complete_structured("kiểm tra", _Formula).reason == "ab 😀"
    assert llm.complete("kiểm tra") == "plaintext"


def test_a_structured_reply_that_breaks_the_schema_is_still_rejected(monkeypatch, captured):
    def fake_completion(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"reason": "x"}'))])

    monkeypatch.setattr(litellm, "completion", fake_completion)

    with pytest.raises(ValueError):
        llm.complete_structured("kiểm tra", _Formula)


def _replies(monkeypatch, *contents):
    """Each call answers with the next reply; the list of calls is returned."""
    calls = []

    def fake_completion(**kwargs):
        calls.append(kwargs)
        content = contents[min(len(calls), len(contents)) - 1]
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    monkeypatch.setattr(litellm, "completion", fake_completion)
    return calls


@pytest.mark.parametrize("malformed", [
    '{"reason": "cắt giữa chừng vì hết max_to',
    '{"reason": "thiếu trường ok"}',
], ids=["truncated-json", "schema-violation"])
def test_one_malformed_structured_reply_is_asked_again_instead_of_failing_the_job(monkeypatch, captured, malformed):
    """Một lượt sinh module gồm 15-30 lệnh gọi model đã trả tiền. ValidationError và JSONDecodeError
    đều là ValueError, mà hàng đợi coi ValueError là lỗi vĩnh viễn: trước đây chỉ một câu trả lời
    hỏng ở bước cuối là cả job thất bại, không thử lại."""
    calls = _replies(monkeypatch, malformed, '{"reason": "ổn", "ok": true}')

    result = llm.complete_structured("kiểm tra", _Formula)

    assert result.ok is True
    assert len(calls) == 2


def test_a_model_that_keeps_breaking_the_schema_is_asked_a_bounded_number_of_times(monkeypatch, captured):
    calls = _replies(monkeypatch, '{"reason": "x"}')

    with pytest.raises(ValueError):
        llm.complete_structured("kiểm tra", _Formula)

    assert len(calls) == 1 + llm.MALFORMED_REPLY_RETRIES


def test_experiment_mode_pins_and_survives_nested_model_choices(captured):
    with llm.experiment_mode():
        with llm.using_model("gemini-flash"):
            llm.complete("hello")
        assert captured["model"] == "openai/gemini-flash"
        assert captured["extra_body"]["disable_fallbacks"] is True
    llm.complete("hello")
    assert not captured.get("extra_body", {}).get("disable_fallbacks", False)


def test_successful_calls_record_the_served_model_not_the_requested_alias(monkeypatch, captured):
    def fake(**kwargs):
        return SimpleNamespace(model="gemini-3.8-flash", choices=[
            SimpleNamespace(message=SimpleNamespace(content='{"value": 42}')),
        ])
    monkeypatch.setattr(litellm, "completion", fake)
    with llm.capture_models() as calls, llm.using_model("gemini-flash"):
        assert llm.complete_structured("hello", _Answer).value == 42
    assert calls == [{"requested_alias": "gemini-flash", "served_model": "gemini-3.8-flash"}]
    with llm.capture_models() as next_calls:
        assert next_calls == []


@pytest.mark.parametrize("alias,pinned,served", [
    ("claude-fast", False, "google/gemini-3.8-flash"),
    ("gemini-flash", True, "google/gemini-3.8-flash"),
])
def test_served_model_survives_the_http_response(monkeypatch, alias, pinned, served):
    """Exercise the SDK wire contract: the proxy returns aliases unless raw names are requested."""
    sent = []

    def proxy(request):
        body = json.loads(request.content)
        sent.append(body)
        raw = body.get("metadata", {}).get("_complexity_router_return_raw_model_name") is True
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "created": 0,
            "model": served if raw else body["model"],
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": '{"value": 42}'}}],
        })

    monkeypatch.setattr(settings, "llm_experiment_mode", pinned)
    with (
        OpenAI(api_key="test-key", base_url="http://gateway.test/v1",
               http_client=httpx.Client(transport=httpx.MockTransport(proxy))) as client,
        llm.capture_models() as calls,
        llm.using_model(alias),
    ):
        result = llm.complete_structured(
            "hello", _Answer, client=client,
            extra_body={"metadata": {"run": "test"}},
        )

    assert result.value == 42
    assert calls == [{"requested_alias": alias, "served_model": served}]
    assert sent[0]["metadata"]["run"] == "test"
    assert sent[0].get("disable_fallbacks", False) is pinned


def test_environment_experiment_switch_disables_fallbacks(monkeypatch, captured):
    monkeypatch.setattr(settings, "llm_experiment_mode", True)
    with llm.using_model("gemini-flash"):
        llm.complete("hello")
    assert captured["model"] == "openai/gemini-flash"
    assert captured["extra_body"]["disable_fallbacks"] is True


def test_each_completion_records_its_latency_and_token_usage_in_the_current_stage(monkeypatch, captured):
    from app import timing

    monkeypatch.setattr(litellm, "completion", lambda **kwargs: SimpleNamespace(
        model="gemini-2.5-flash", usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
    ))

    with timing.capture_timings() as spans, timing.stage("slides"):
        llm.complete("hello")

    call = spans[0]
    assert (call["kind"], call["stage"], call["prompt_tokens"], call["completion_tokens"]) == ("llm", "slides", 120, 30)
    assert call["served_model"] == "gemini-2.5-flash"
    assert call["seconds"] >= 0


def test_the_backend_does_not_retry_on_top_of_the_gateway_and_gives_up_after_its_worst_case(monkeypatch, captured):
    llm.complete("hello")
    assert captured["max_retries"] == 0
    assert captured["timeout"] == llm.GATEWAY_TIMEOUT_SECONDS

    streamed: dict = {}

    async def fake_acompletion(**kwargs):
        streamed.update(kwargs)

        async def chunks():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])
        return chunks()

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)

    async def read():
        return [text async for text in llm.stream_text("hello")]

    assert asyncio.run(read()) == ["hi"]
    assert streamed["max_retries"] == 0
    # A reader waits on it, so the web request's bound, not the job path's.
    assert streamed["timeout"] == llm.REQUEST_TIMEOUT_SECONDS


def test_a_stream_reports_its_model_tokens_and_first_piece_when_asked(monkeypatch):
    streamed: dict = {}

    async def fake_acompletion(**kwargs):
        streamed.update(kwargs)

        async def chunks():
            yield SimpleNamespace(model="gemini-3.5-flash-lite", usage=None,
                                  choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])
            yield SimpleNamespace(model="gemini-3.5-flash-lite", choices=[],
                                  usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3))
        return chunks()

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    usage: dict = {}

    async def read():
        return [text async for text in llm.stream_text("hello", alias="condense-fast", usage=usage)]

    assert asyncio.run(read()) == ["hi"]
    assert streamed["model"] == "openai/condense-fast"
    assert streamed["stream_options"] == {"include_usage": True}
    assert usage["served_model"] == "gemini-3.5-flash-lite"
    assert (usage["prompt_tokens"], usage["completion_tokens"]) == (12, 3)
    assert 0 <= usage["first_token_seconds"] <= usage["seconds"]


def test_a_reply_with_no_answer_says_the_output_limit_ran_out(monkeypatch):
    """Seen with every study judge at a 2048-token cap: all of it went to thinking, and the content was
    null. json.loads(None) said only "must be str, bytes or bytearray", and was asked again for nothing."""
    calls = []

    def proxy(request):
        calls.append(request)
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": "claude-fast",
            "choices": [{"index": 0, "finish_reason": "length", "message": {"role": "assistant", "content": None}}],
        })

    with (
        OpenAI(api_key="test-key", base_url="http://gateway.test/v1",
               http_client=httpx.Client(transport=httpx.MockTransport(proxy))) as client,
        llm.using_model("claude-fast"),
        pytest.raises(ValueError, match="finish_reason=length"),
    ):
        llm.complete_structured("hello", _Answer, client=client)
    assert len(calls) == 1


def _reply(content, finish_reason="stop"):
    return {"id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": "deepseek-flash",
            "choices": [{"index": 0, "finish_reason": finish_reason,
                         "message": {"role": "assistant", "content": content}}]}


def _ask(replies):
    """complete_structured against a proxy that gives these replies in turn, with the number of calls made."""
    calls = []

    def proxy(request):
        calls.append(request)
        return httpx.Response(200, json=replies[len(calls) - 1])

    with (
        OpenAI(api_key="test-key", base_url="http://gateway.test/v1",
               http_client=httpx.Client(transport=httpx.MockTransport(proxy))) as client,
        llm.using_model("deepseek-flash"),
    ):
        try:
            return llm.complete_structured("hello", _Answer, client=client), len(calls)
        except ValueError as error:
            return error, len(calls)


def test_an_empty_reply_the_model_ended_itself_is_asked_again():
    """Seen with DeepSeek on 2026-12-19: one null reply with finish_reason=stop failed a module whose
    lesson and slides were already written, and said the output limit had run out."""
    result, calls = _ask([_reply(None), _reply('{"value": 42}')])

    assert (result.value, calls) == (42, 2)


@pytest.mark.parametrize("content", [None, "", "not json", '{"value": "x"}'])
def test_a_model_that_keeps_giving_unusable_replies_fails_in_the_lecturers_language(content):
    error, calls = _ask([_reply(content)] * 3)

    assert calls == 3
    assert str(error) == llm.UNUSABLE_REPLY_MESSAGE

@pytest.mark.parametrize("reply", [
    SimpleNamespace(text="missing segments"),
    SimpleNamespace(text="speech lost", segments=[]),
    SimpleNamespace(text="", segments=None),
    SimpleNamespace(text="bad time", segments=[{"text": "bad time", "start": 0, "end": float("nan")}]),
])
def test_malformed_transcription_is_not_silence(monkeypatch, tmp_path, reply):
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"audio")
    monkeypatch.setattr(litellm, "transcription", lambda **kwargs: reply)

    with pytest.raises(ValueError, match="transcription"):
        llm.transcribe_audio(str(path))


@pytest.mark.parametrize("call", ["complete", "stream"])
def test_an_empty_account_is_logged_for_the_alarm_whichever_way_the_model_is_called(monkeypatch, captured, caplog, call):
    def refuse(**_):
        raise litellm.APIError(402, "Insufficient credits. Add more using https://openrouter.ai", "openai", "m")

    async def refuse_stream(**kwargs):
        refuse(**kwargs)

    monkeypatch.setattr(litellm, "completion", refuse)
    monkeypatch.setattr(litellm, "acompletion", refuse_stream)

    async def read():
        return [text async for text in llm.stream_text("hello")]

    with pytest.raises(litellm.APIError):
        llm.complete("hello") if call == "complete" else asyncio.run(read())

    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == [
        "llm_needs_attention alias=configured-alias status=402"]


def test_every_call_asks_for_a_bounded_reply_unless_it_sets_its_own(monkeypatch, captured):
    llm.complete("hello")
    assert captured["max_tokens"] == settings.llm_max_output_tokens
    llm.complete("hello", max_tokens=7)
    assert captured["max_tokens"] == 7

    streamed: dict = {}

    async def fake_acompletion(**kwargs):
        streamed.update(kwargs)

        async def chunks():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])
        return chunks()

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)

    async def read():
        return [text async for text in llm.stream_text("hello")]

    asyncio.run(read())
    assert streamed["max_tokens"] == settings.llm_max_output_tokens
