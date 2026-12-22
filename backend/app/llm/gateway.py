"""Provider-agnostic LLM calls. Every request goes to the LLM gateway (LiteLLM
Proxy, see devops/gateway/config.yaml), which holds the provider API keys and
maps a model alias to a real provider/model, so swapping models or providers is
a configuration change, not a code change.
"""

import base64
import concurrent.futures
import contextlib
import contextvars
import json
import logging
import math
import random
import re
import time
from collections.abc import AsyncIterator
from time import monotonic

import httpx
import litellm
import openai
from litellm.constants import RETURN_RAW_MODEL_NAME_METADATA_KEY
from pydantic import BaseModel, ValidationError

from app import log_context, timing
from app.config import settings
from app.llm.catalog import note_refusal

logger = logging.getLogger(__name__)

# A 429 that says the account has no money or the wrong plan: waiting will not help.
_NOT_A_RATE_LIMIT = re.compile(r"insufficient_quota|billing|credit balance|no credits", re.IGNORECASE)
MAX_RATE_LIMIT_WAIT_SECONDS = 60.0
# The gateway owns retries and fallbacks (devops/gateway/config.yaml router_settings): 120 s x 2 tries x 3 routes
# in the longest chain. Without this the client retried the whole chain itself and waited up to 100 minutes.
GATEWAY_TIMEOUT_SECONDS = 780
# For a call made while a web request waits on it: CloudFront answers 504 at 60 s (infra cdn.tf), and a call still
# running after that only holds one of the API task's request slots. The job path keeps GATEWAY_TIMEOUT_SECONDS.
REQUEST_TIMEOUT_SECONDS = 55

# Model do giảng viên chọn cho riêng một lượt sinh. Để trong ContextVar chứ không truyền
# qua tham số: một lượt sinh đi qua mười chỗ gọi rải khắp generation, chat và ingestion,
# nên truyền tay sẽ phải thêm một tham số vào chữ ký của cả pipeline chỉ để chuyển tiếp.
# ContextVar cũng là thứ duy nhất an toàn ở đây: worker chạy nhiều lượt sinh đồng thời,
# mà một biến toàn cục thì lượt này sẽ đổi model của lượt kia.
_selected_model: contextvars.ContextVar[str | None] = contextvars.ContextVar("_selected_model", default=None)
_experiment: contextvars.ContextVar[bool] = contextvars.ContextVar("_experiment", default=False)
_model_calls: contextvars.ContextVar[list[dict] | None] = contextvars.ContextVar("_model_calls", default=None)
_waits_on_rate_limit: contextvars.ContextVar[bool] = contextvars.ContextVar("_waits_on_rate_limit", default=False)


@contextlib.contextmanager
def waiting_on_rate_limits():
    """For background jobs: a 429 waits inside the call. A request keeps failing fast, since someone is waiting on it."""
    token = _waits_on_rate_limit.set(True)
    try:
        yield
    finally:
        _waits_on_rate_limit.reset(token)


@contextlib.contextmanager
def experiment_mode():
    """Pin an evaluation run, including nested model selections, to its chosen alias."""
    token = _experiment.set(True)
    try:
        yield
    finally:
        _experiment.reset(token)


def pinned() -> bool:
    """Whether calls must stay on the alias they name, with no gateway fallback."""
    return settings.llm_experiment_mode or _experiment.get()


@contextlib.contextmanager
def capture_models(*, inherit: bool = False):
    calls: list[dict] = []
    token = _model_calls.set(calls)
    try:
        yield calls
    finally:
        _model_calls.reset(token)
        if inherit:
            replay_models(calls)


def replay_models(calls: list[dict]) -> None:
    captured = _model_calls.get()
    if captured is not None:
        captured.extend(calls)


def recorded_models() -> list[dict]:
    return list(_model_calls.get() or [])


@contextlib.contextmanager
def using_model(alias: str | None):
    """Mọi lệnh gọi LLM bên trong khối này dùng `alias`. Truyền None nghĩa là giữ nguyên
    cấu hình, để chỗ gọi không phải tự phân nhánh khi giảng viên chưa chọn gì."""
    token = _selected_model.set(alias)
    try:
        yield
    finally:
        # reset trong finally: một lượt sinh ném ngoại lệ không được để lượt kế tiếp
        # chạy trên model của người khác.
        _selected_model.reset(token)


def requested_model() -> str | None:
    return _selected_model.get()


def active_model() -> str:
    selected = requested_model()
    if selected:
        return selected
    return settings.llm_model


def _rate_limit_wait(error: litellm.RateLimitError, attempt: int) -> float:
    """The provider's Retry-After when it sends one, otherwise doubling from 5 s. Jittered, so jobs that
    were limited together do not all come back in the same second."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    try:
        wait = float(headers.get("retry-after", ""))
    except (TypeError, ValueError):
        wait = math.nan
    if not math.isfinite(wait) or wait < 0:
        wait = 5.0 * 2**attempt
    return min(wait, MAX_RATE_LIMIT_WAIT_SECONDS) * random.uniform(1.0, 1.5)


def _response_cost(response) -> float | None:
    """What the gateway says the call cost, in USD. LiteLLM fills `x-litellm-response-cost` from OpenRouter's
    own `usage.cost` and only falls back to its price map when the provider sends none. Unknown stays None:
    a zero would read as a free call, and a header such as "None" is the proxy saying it has no price."""
    headers = (getattr(response, "_hidden_params", None) or {}).get("additional_headers") or {}
    try:
        cost = float(headers.get("llm_provider-x-litellm-response-cost", ""))
    except (TypeError, ValueError):
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


def _never_connected(error: BaseException) -> bool:
    # litellm wraps openai's error, which wraps httpx's. Only a connection that was never made reached
    # no model; a timeout or a reply cut off after the request was sent may have been billed.
    while error is not None:
        if isinstance(error, openai.APIConnectionError) and not isinstance(error, openai.APITimeoutError):
            return isinstance(error.__cause__, httpx.ConnectError)
        error = error.__cause__ or error.__context__
    return False


def _remaining_time(deadline: float, alias: str) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise litellm.Timeout("LLM completion deadline expired", model=alias, llm_provider="openai")
    return remaining


# The HTTP client times each network phase, not the whole reply, so the caller waits here for one deadline
# while the call runs in this pool. A call abandoned at its deadline still ends at the client's own timeout.
_calls = concurrent.futures.ThreadPoolExecutor(64, thread_name_prefix="llm")


def _completion_before(deadline: float, alias: str, **request):
    remaining = _remaining_time(deadline, alias)
    call = log_context.submit(_calls, litellm.completion, **request)
    try:
        return call.result(timeout=remaining)
    except concurrent.futures.TimeoutError:
        call.cancel()
        raise litellm.Timeout("LLM completion deadline expired", model=alias, llm_provider="openai") from None


def is_billing_error(error: Exception) -> bool:
    return bool(_NOT_A_RATE_LIMIT.search(str(error)))


def _call_with_rate_limit_retries(alias: str, deadline: float, **request):
    retries = settings.llm_rate_limit_retries if _waits_on_rate_limit.get() else 0
    attempt = 0
    reconnected = False
    while True:
        with timing.timed("llm", requested_alias=alias) as span:
            try:
                response = _completion_before(deadline, alias, **request)
            except Exception as error:
                note_refusal(alias, getattr(error, "status_code", None), str(error))
                if isinstance(error, litellm.RateLimitError):
                    span["rate_limited"] = True
                    if attempt == retries or is_billing_error(error):
                        raise
                    wait = _rate_limit_wait(error, attempt)
                    attempt += 1
                elif not reconnected and _never_connected(error):
                    # A connection that never reached the gateway can be retried without billing another call.
                    reconnected = True
                    wait = 2
                else:
                    raise
                if wait >= deadline - monotonic():
                    raise
            else:
                usage = getattr(response, "usage", None)
                span["prompt_tokens"] = getattr(usage, "prompt_tokens", None)
                span["completion_tokens"] = getattr(usage, "completion_tokens", None)
                span["served_model"] = getattr(response, "model", None)
                span["cost_usd"] = _response_cost(response)
                return response
        with timing.timed("llm_backoff"):
            time.sleep(wait)


# U+0000 and half of a surrogate pair: PostgreSQL refuses both in text and JSONB.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def _storable(value):
    """`value` without the characters PostgreSQL refuses. A model now and then writes one, raw or as a \\u0000 or a
    cut-off emoji escape inside JSON, and everything it ends up in then fails to save after every call was paid."""
    if isinstance(value, str):
        return _UNSTORABLE.sub("", value)
    if isinstance(value, list):
        return [_storable(item) for item in value]
    if isinstance(value, dict):
        return {_storable(key): _storable(item) for key, item in value.items()}
    return value


# A model writes LaTeX in a JSON string with one backslash. \left or \sum are not JSON escapes and failed the
# whole reply; they become literal backslashes here. Valid JSON is left as it is.
_JSON_ESCAPE = re.compile(r'\\(u[0-9a-fA-F]{4}|.)', re.DOTALL)


def _keep_tex_backslashes(raw: str) -> str:
    return _JSON_ESCAPE.sub(lambda m: m[0] if len(m[1]) == 5 or m[1] in '"\\/bfnrt' else "\\" + m[0], raw)


# \b, \f, \n, \r and \t are JSON escapes, so \backslash, \frac, \neq, \right or \text came out as control
# characters. Each is restored only when the rest of a command's name follows (the escape took its first letter).
# A backspace or form feed before a letter is never text. Nor is a tab or carriage return before a command name,
# so both are restored outside formulas too (a $5 price can hide where a formula starts), except a tab with only
# whitespace before it on its line: that one indents code.
_TAB_TEX = r"\t(?=(?:extbf|extit|extrm|ext|imes|heta|herefore|anh|an|au|frac|ilde|riangle|op|o)(?![A-Za-z]))"
_RETURN_TEX = r"\r(?=(?:ightarrow|ight|angle|floor|ceil|ho)(?![A-Za-z]))"
_ALWAYS_TEX = re.compile(r"[\x08\x0c](?=[A-Za-z])|" + _TAB_TEX + "|" + _RETURN_TEX)
_N_TEX = r"(?:abla|eq|ewline|exists|otin|ot|eg|leq|geq|mid|subseteq|supseteq|rightarrow|leftarrow)(?![A-Za-z])"
# A line break before a word is often the model's own, so it counts only inside a formula. TeX refuses a blank line
# in a formula, so two $ with one between them are not a formula, such as a price and a $ in code below it. A second
# break before a command name that is no English word (abla, eq) is a decoded \n of \nabla or \neq, not a blank
# line; before "exists" or "mid" it reads as a new paragraph.
_N_NOT_WORD = r"(?:abla|eq|ewline|otin|leq|geq|subseteq|supseteq|rightarrow|leftarrow)(?![A-Za-z])"
_IN_FORMULA = rf"(?:(?!\n[ \t]*\n(?!{_N_NOT_WORD}))[^$])+?"
_MATH_SPAN = re.compile(
    rf"\$\${_IN_FORMULA}\$\$|\$(?![ $]){_IN_FORMULA}(?<! )\$(?![$\d])|\\\({_IN_FORMULA}\\\)|\\\[{_IN_FORMULA}\\\]"
)
# Right after $$ or \[, "\ne", "\nu" and "\rm" read the same as a line break opening the formula with the variable
# e, u or m. That opening is the likelier one (e^x, a substitution u = ...), so it stays a line break there.
_TEX_IN_MATH = re.compile(
    _TAB_TEX + "|" + _RETURN_TEX
    + rf"|\n(?={_N_TEX})"
    r"|(?<!\$\$)(?<!\\\[)(?:\r(?=m(?![A-Za-z]))|\n(?=[ue](?![A-Za-z])))"
)
_CONTROL_LETTER = {"\x08": "b", "\x0c": "f", "\t": "t", "\r": "r", "\n": "n"}


def _command(match: re.Match) -> str:
    return "\\" + _CONTROL_LETTER[match[0]]


def _indents(text: str, at: int) -> bool:
    return text[at] == "\t" and not text[text.rfind("\n", 0, at) + 1:at].strip(" \t")


def _restore_tex(value):
    """`value` with the LaTeX commands that JSON decoding turned into control characters written back."""
    if isinstance(value, str):
        value = _MATH_SPAN.sub(lambda span: _TEX_IN_MATH.sub(_command, span[0]), value)
        return _ALWAYS_TEX.sub(lambda m: m[0] if _indents(value, m.start()) else _command(m), value)
    if isinstance(value, list):
        return [_restore_tex(item) for item in value]
    if isinstance(value, dict):
        return {key: _restore_tex(item) for key, item in value.items()}
    return value


def _completion(*, timeout: float = GATEWAY_TIMEOUT_SECONDS, deadline: float | None = None, **kwargs):
    if deadline is None:
        deadline = monotonic() + timeout
    alias = active_model()
    extra_body = dict(kwargs.pop("extra_body", None) or {})
    # Keep the provider model in the HTTP response instead of the proxy's routing alias.
    extra_body["metadata"] = {
        **log_context.fields(), **extra_body.get("metadata", {}), RETURN_RAW_MODEL_NAME_METADATA_KEY: True,
    }
    if pinned():
        extra_body["disable_fallbacks"] = True
    # "openai/" only means "speak the OpenAI-compatible protocol to api_base";
    # the gateway decides which provider actually serves the alias. The fixed per-phase `timeout`
    # keeps LiteLLM's client cache key, and with it the connection pool, the same from call to call.
    response = _call_with_rate_limit_retries(
        alias, deadline,
        timeout=timeout,
        model=f"openai/{alias}",
        api_base=settings.llm_gateway_url,
        api_key=settings.llm_gateway_key,
        extra_body=extra_body,
        **{"max_retries": 0, "max_tokens": settings.llm_max_output_tokens, **kwargs},
    )
    calls = _model_calls.get()
    served = getattr(response, "model", None)
    if calls is not None and isinstance(served, str):
        calls.append({"requested_alias": alias, "served_model": served})
    return response


async def stream_text(prompt: str, system_instruction: str | None = None, *, alias: str | None = None,
                      usage: dict | None = None) -> AsyncIterator[str]:
    """The reply piece by piece, without holding a thread while it waits. Retries stay with the gateway: once a
    word has reached the reader, the reply cannot start over. `alias` overrides the chosen model for one call;
    `usage`, when given, receives the served model, the token counts and the seconds to the first piece."""
    alias = alias or active_model()
    extra_body = {"disable_fallbacks": True} if pinned() else {}
    if ids := log_context.fields():
        extra_body["metadata"] = ids
    messages = [{"role": "system", "content": system_instruction}] if system_instruction else []
    messages.append({"role": "user", "content": prompt})
    start = time.perf_counter()
    # Someone is reading: on a stream the timeout bounds each wait for the next piece, not the whole reply,
    # so a long answer still finishes, while a chain whose routes all fail no longer holds the reader for
    # the job path's 13 minutes (seen on 2026-11-25 with OpenRouter refusing and Google overloaded).
    try:
        stream = await litellm.acompletion(
            model=f"openai/{alias}", api_base=settings.llm_gateway_url, api_key=settings.llm_gateway_key,
            extra_body=extra_body, messages=messages, stream=True, stream_options={"include_usage": True},
            max_retries=0, timeout=REQUEST_TIMEOUT_SECONDS, max_tokens=settings.llm_max_output_tokens,
        )
    except Exception as error:
        note_refusal(alias, getattr(error, "status_code", None), str(error))
        raise
    if usage is not None:
        usage["requested_alias"] = alias
    async for chunk in stream:
        if usage is not None:
            if served := getattr(chunk, "model", None):
                usage["served_model"] = served
            if counted := getattr(chunk, "usage", None):
                usage["prompt_tokens"] = getattr(counted, "prompt_tokens", None)
                usage["completion_tokens"] = getattr(counted, "completion_tokens", None)
        text = _storable(chunk.choices[0].delta.content) if chunk.choices else None
        if text:
            if usage is not None and "first_token_seconds" not in usage:
                usage["first_token_seconds"] = round(time.perf_counter() - start, 3)
            yield text
    if usage is not None:
        usage["seconds"] = round(time.perf_counter() - start, 3)


def complete(prompt: str, system_instruction: str | None = None, **kwargs) -> str:
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": prompt})
    response = _completion(messages=messages, **kwargs)
    return _storable(response.choices[0].message.content)


def complete_with_image(prompt: str, png: bytes, **kwargs) -> str:
    """One question about one image, routed like complete(): the alias must serve a vision model."""
    image = f"data:image/png;base64,{base64.b64encode(png).decode()}"
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": image}},
    ]}]
    response = _completion(messages=messages, **kwargs)
    return _storable(response.choices[0].message.content)


class InvalidTranscription(ValueError):
    """A provider response that cannot represent a timestamped transcript."""


def transcribe_audio(path: str) -> list[dict]:
    """Whisper segments through the gateway, independent of the chosen chat model."""
    # As text, because this request is a form: a nested field would reach the gateway under a name it does not read.
    extra = {"extra_body": {"metadata": json.dumps(ids)}} if (ids := log_context.fields()) else {}
    with open(path, "rb") as audio:
        response = litellm.transcription(
            model="openai/transcribe",
            file=audio,
            api_base=settings.llm_gateway_url,
            api_key=settings.llm_gateway_key,
            response_format="verbose_json",
            max_retries=0,
            timeout=180,
            **extra,
        )
    segments = getattr(response, "segments", None)
    text = getattr(response, "text", None)
    if not isinstance(segments, list):
        raise InvalidTranscription("Invalid transcription response: missing or invalid segments")
    spoken = []
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get("text"), str):
            raise InvalidTranscription("Invalid transcription segment text")
        start, end = segment.get("start"), segment.get("end")
        try:
            valid_times = (
                type(start) in (int, float) and type(end) in (int, float)
                and math.isfinite(start) and math.isfinite(end) and 0 <= start <= end
            )
        except OverflowError:
            valid_times = False
        if not valid_times or (start == end and segment["text"].strip()):
            raise InvalidTranscription("Invalid transcription segment timestamps")
        if segment["text"].strip():
            spoken.append(segment)
    if not spoken and (not isinstance(text, str) or text.strip()):
        raise InvalidTranscription("Invalid transcription response: no timestamped segments")
    return spoken


# Extra calls for a reply that is not valid JSON or breaks the schema (cut off, missing field). It is
# sampled again, so a one-off slip passes; a model that keeps failing still fails, after this bound.
MALFORMED_REPLY_RETRIES = 2
# What the job queue shows the lecturer, in place of a parser's English text. The cause goes to the log.
UNUSABLE_REPLY_MESSAGE = ("Mô hình AI không trả về kết quả dùng được. "
                          "Hãy bấm Thử lại, nếu vẫn lỗi thì tạo lại với mô hình khác.")
_REPLY_BROKE_SCHEMA = re.compile(r"does not match the expected schema|failed_generation|json_validate_failed")


def complete_structured[T: BaseModel](
    prompt: str, response_model: type[T], system_instruction: str | None = None,
    response_format: dict | None = None, validation_context: dict | None = None, *,
    timeout: float = GATEWAY_TIMEOUT_SECONDS, **kwargs,
) -> T:
    """JSON-schema-constrained completion -- litellm maps `response_format`
    to each provider's native structured-output mechanism (Gemini's
    response_schema, OpenAI's json_schema, ...). `response_format` can constrain
    the schema for this call, while the reply is still parsed as `response_model`.
    `validation_context` reaches the model's validators, so a reply that breaks a rule the schema
    cannot state (one depending on the prompt) is asked again like a malformed one.
    `timeout` covers all attempts, including provider backoff and malformed replies."""
    deadline = monotonic() + timeout
    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": prompt})
    for attempt in range(MALFORMED_REPLY_RETRIES + 1):
        try:
            response = _completion(
                messages=messages,
                response_format=response_format if response_format is not None else response_model,
                timeout=timeout, deadline=deadline,
                **kwargs,
            )
        except litellm.BadRequestError as error:
            # A provider that checks the schema itself refuses a bad reply here instead of returning it.
            if attempt == MALFORMED_REPLY_RETRIES or not _REPLY_BROKE_SCHEMA.search(str(error)):
                raise
            continue
        choice = response.choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        if choice.message.content is None and finish_reason == "length":
            # A thinking model that spends its whole output budget thinking answers with nothing; asking
            # again under the same cap would pay for the same.
            raise ValueError("Mô hình AI dùng hết giới hạn đầu ra trước khi viết câu trả lời (finish_reason=length). "
                             "Hãy tạo lại với mô hình khác.")
        try:
            # strict=False: model hay để lọt tab, xuống dòng trần vào giữa chuỗi JSON khi viết công
            # thức, và trình đọc nghiêm từ chối cả câu trả lời dù nó vẫn đọc được. Schema vẫn được
            # kiểm đầy đủ ngay sau đó.
            parsed = json.loads(_keep_tex_backslashes(choice.message.content or ""), strict=False)
            result = response_model.model_validate(_restore_tex(_storable(parsed)), context=validation_context)
            _remaining_time(deadline, active_model())
            return result
        except (json.JSONDecodeError, ValidationError) as error:
            # Both are ValueError, which the job queue treats as permanent: without asking again here,
            # one bad reply late in a module would throw away every paid call made before it. An empty
            # reply the model ended by itself lands here too: it is a slip, not a limit.
            # Only where it broke, never the reply itself: that can quote the lecturer's document.
            broken = ([(e["loc"], e["type"]) for e in error.errors()] if isinstance(error, ValidationError)
                      else str(error))
            logger.warning("[llm] unusable reply %d/%d from %s (finish_reason=%s, empty=%s): %.300s",
                           attempt + 1, MALFORMED_REPLY_RETRIES + 1, active_model(), finish_reason,
                           not choice.message.content, str(broken))
            if attempt == MALFORMED_REPLY_RETRIES:
                raise ValueError(UNUSABLE_REPLY_MESSAGE) from error
    raise AssertionError("unreachable")
