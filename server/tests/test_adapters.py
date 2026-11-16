from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path
from typing import overload

import pytest
from pydantic import BaseModel

from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.null_pronunciation import NullPronunciationScorer
from mockint.domain.llm import ChatMessage
from mockint.ports import BlobStore, ChatLLM, PronunciationScorer

# Static conformance: mypy checks these assignments against the Protocols.
_blob_store: type[BlobStore] = LocalBlobStore
_pronunciation: type[PronunciationScorer] = NullPronunciationScorer


class _Answer(BaseModel):
    text: str


class FakeChatLLM:
    """Reference shape of a ChatLLM adapter: overloaded complete + async generator stream."""

    @overload
    async def complete[T: BaseModel](
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: type[T]
    ) -> T: ...

    @overload
    async def complete(
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: None = None
    ) -> str: ...

    async def complete[T: BaseModel](
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        response_schema: type[T] | None = None,
    ) -> T | str:
        text = messages[-1].content
        return response_schema.model_validate({"text": text}) if response_schema else text

    async def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        for word in messages[-1].content.split():
            yield word


async def test_chat_llm_port_shape() -> None:
    llm: ChatLLM = FakeChatLLM()
    messages = [ChatMessage(role="user", content="hello there")]
    assert await llm.complete(messages, model="m") == "hello there"
    answer = await llm.complete(messages, model="m", response_schema=_Answer)
    assert answer.text == "hello there"
    assert [d async for d in llm.stream(messages, model="m")] == ["hello", "there"]


async def test_null_pronunciation_returns_none() -> None:
    scorer: PronunciationScorer = NullPronunciationScorer()
    assert await scorer.score(b"", reference_text=None, language="en") is None


async def test_blob_store_round_trip(tmp_path: Path) -> None:
    store: BlobStore = LocalBlobStore(tmp_path)
    key = "sessions/abc/turn-0001.opus"
    assert not await store.exists(key)
    await store.put(key, b"audio")
    assert await store.exists(key)
    assert await store.get(key) == b"audio"
    await store.put(key, b"audio-v2")
    assert await store.get(key) == b"audio-v2"
    await store.delete(key)
    assert not await store.exists(key)
    await store.delete(key)  # idempotent
    assert list((tmp_path / "sessions" / "abc").iterdir()) == []  # no temp leftovers


async def test_blob_store_missing_key(tmp_path: Path) -> None:
    with pytest.raises(KeyError):
        await LocalBlobStore(tmp_path).get("nope")


def _ops(store: LocalBlobStore, key: str) -> list[Callable[[], Awaitable[object]]]:
    return [
        lambda: store.put(key, b"x"),
        lambda: store.get(key),
        lambda: store.exists(key),
        lambda: store.delete(key),
    ]


@pytest.mark.parametrize(
    "key", ["", ".", "./", "../escape", "a/../../escape", "/etc/passwd", "a\\b"]
)
async def test_blob_store_rejects_bad_keys_in_every_method(tmp_path: Path, key: str) -> None:
    store = LocalBlobStore(tmp_path / "root")
    for op in _ops(store, key):
        with pytest.raises(ValueError, match="blob key"):
            await op()
    assert not (tmp_path / "escape").exists()


async def test_blob_store_rejects_symlink_escape(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    store = LocalBlobStore(root)
    for op in _ops(store, "link/file.bin"):
        with pytest.raises(ValueError, match="escapes the root"):
            await op()
    assert list(outside.iterdir()) == []
