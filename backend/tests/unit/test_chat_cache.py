"""The answer cache through Redis, as deployed (Valkey on AWS). Other tests use the in-process cache."""

import pytest

from app.chat import cache
from app.config import settings


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.ttl = {}
        self.fail = False

    def get(self, key):
        if self.fail:
            raise ConnectionError("valkey down")
        return self.store.get(key)

    def set(self, key, value, ex=None):
        if self.fail:
            raise ConnectionError("valkey down")
        self.store[key] = value.encode()
        self.ttl[key] = ex


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    made = []

    def from_url(uri, **kwargs):
        made.append((uri, kwargs))
        return fake

    import redis as redis_module

    monkeypatch.setattr(redis_module.Redis, "from_url", staticmethod(from_url))
    monkeypatch.setattr(settings, "rate_limit_storage_uri", "redis://cache.internal:6379/0")
    monkeypatch.setattr(settings, "chat_cache_seconds", 600)
    monkeypatch.setattr(cache, "_client", None)
    cache.clear_local()
    fake.made = made
    yield fake
    cache.clear_local()


def test_an_answer_is_stored_in_redis_with_the_configured_lifetime(redis):
    key = cache.cache_key("course-1", "v1", "openai-fast", "p1", "What is a mutex?")

    cache.put(key, {"answer": "A mutex lets one thread in [S1]."})

    assert redis.ttl[key] == 600
    assert cache.get(key) == {"answer": "A mutex lets one thread in [S1]."}
    # Nothing went to the in-process cache: every API task must see the same answer.
    assert cache._local == {}


def test_the_redis_client_is_made_once_with_short_timeouts(redis):
    key = cache.cache_key("course-1", "v1", "openai-fast", "p1", "q")
    cache.put(key, {"answer": "a"})
    cache.get(key)

    assert len(redis.made) == 1
    uri, options = redis.made[0]
    assert uri == "redis://cache.internal:6379/0"
    assert options["socket_timeout"] <= 0.5 and options["socket_connect_timeout"] <= 0.5


def test_a_redis_outage_is_a_miss_and_never_an_error(redis):
    key = cache.cache_key("course-1", "v1", "openai-fast", "p1", "q")
    redis.fail = True

    cache.put(key, {"answer": "a"})

    assert cache.get(key) is None


def test_a_cache_turned_off_never_touches_redis(redis, monkeypatch):
    monkeypatch.setattr(settings, "chat_cache_seconds", 0)
    key = cache.cache_key("course-1", "v1", "openai-fast", "p1", "q")

    cache.put(key, {"answer": "a"})

    assert cache.get(key) is None
    assert redis.made == []


def test_the_key_ignores_case_spacing_and_the_final_question_mark():
    a = cache.cache_key("course-1", "v1", "openai-fast", "p1", "  What   is a MUTEX? ")
    b = cache.cache_key("course-1", "v1", "openai-fast", "p1", "what is a mutex")
    other_course = cache.cache_key("course-2", "v1", "openai-fast", "p1", "what is a mutex")

    other_prompt = cache.cache_key("course-1", "v1", "openai-fast", "p2", "what is a mutex")

    assert a == b
    assert a != other_course
    assert a != other_prompt, "an answer of the old prompt must not outlive it"
