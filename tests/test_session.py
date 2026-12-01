import asyncio
import gc
import logging

import aiohttp
import pytest

from openneurofs import OpenNeuroFileSystem


def _make(server, **kw):
    return OpenNeuroFileSystem(url=server["url"], skip_instance_cache=True,
                               **kw)


@pytest.fixture
def no_token(monkeypatch):
    monkeypatch.delenv("OPENNEURO_API_KEY", raising=False)
    monkeypatch.setattr("openneurofs._fs.resolve_token",
                        lambda token=None: token)



def test_client_kwargs_reach_session(server, no_token):
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=180)
    fs = _make(server, client_kwargs={"timeout": timeout,
                                      "headers": {"X-Test": "1"},
                                      "trust_env": False})
    from fsspec.asyn import sync
    s = sync(fs.loop, fs.set_session)
    assert s.timeout.sock_read == 180
    assert s.timeout.sock_connect == 20
    assert s.timeout.total is None
    assert s.headers["X-Test"] == "1"
    assert s.trust_env is False
    fs.close()


def test_trust_env_default(fs):
    from fsspec.asyn import sync
    assert sync(fs.loop, fs.set_session).trust_env is True
    fs.close()


def test_close_idempotent_and_reopens(fs, recwarn, caplog):
    from fsspec.asyn import sync
    s1 = sync(fs.loop, fs.set_session)
    fs.close()
    assert s1.closed
    fs.close()
    s2 = sync(fs.loop, fs.set_session)
    assert s2 is not s1 and not s2.closed
    fs.close()
    assert s2.closed


def test_async_with(server, no_token):
    async def main():
        fs = _make(server, asynchronous=True)
        async with fs:
            s = await fs.set_session()
        assert s.closed
        await fs._close()
        assert not (await fs.set_session()).closed
        await fs._close()
    asyncio.run(main())


def test_sync_with(fs):
    from fsspec.asyn import sync
    with fs:
        s = sync(fs.loop, fs.set_session)
    assert s.closed


def _no_unclosed(recwarn, caplog):
    msgs = [str(w.message) for w in recwarn] + [r.getMessage()
                                                for r in caplog.records]
    assert not any("Unclosed" in m for m in msgs), msgs


def test_no_warning_after_close(fs, recwarn, caplog):
    caplog.set_level(logging.ERROR, logger="asyncio")
    fs.ls("ds000001")
    fs.close()
    del fs
    gc.collect()
    _no_unclosed(recwarn, caplog)


def test_no_warning_after_gc(fs, recwarn, caplog):
    caplog.set_level(logging.ERROR, logger="asyncio")
    fs.ls("ds000001")
    del fs
    gc.collect()
    _no_unclosed(recwarn, caplog)
