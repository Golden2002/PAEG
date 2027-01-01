import io
import json

import pytest
import llm_api
import llm_adapter


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("PAEG_LLM_PROVIDER","local")
    monkeypatch.setenv("PAEG_LLM_MODEL","fixture")
    monkeypatch.delenv("PAEG_LOCAL_BASE",raising=False)
    monkeypatch.delenv("PAEG_LOCAL_TOKEN",raising=False)
    monkeypatch.setattr(llm_adapter, "_ACTIVE_PROVIDER", "auto")
    monkeypatch.setattr(llm_api, "_find_opencode_auth", lambda: pytest.fail("unexpected credential discovery"))


@pytest.mark.parametrize("url",["https://other.example:11434","http://localhost:80/#id",
                                "http://localhost:99/v1?url=x","http://guest@127.0.0.1:9000/v1"])
def test_local_address(local,monkeypatch,url):
    monkeypatch.setenv("PAEG_LOCAL_BASE",url)
    with pytest.raises(ValueError):
        llm_adapter.create_llm()


def test_loopback_adapter(local,monkeypatch):
    def stub(self,req):
        assert req.full_url == "http://127.0.0.1:11434/v1/chat/completions"
        assert not req.has_header("Authorization")
        post = json.loads(req.data)
        assert post["model"] == "fixture" and "thinking" not in post
        message={"content":"只显示正文","reasoning_content":"internal"}
        return io.BytesIO(json.dumps({"choices":[{"message":message}]}).encode())
    monkeypatch.setattr(llm_api.LocalModelAPI,"_send",stub)
    assert len(llm_api.detect_model_candidates()) == 1
    assert llm_api.auto_detect_model_api().name == "local"
    assert llm_adapter.create_llm().chat("test",[]) == "只显示正文"


def test_private_reasoning_is_never_an_answer(local,monkeypatch):
    def stub(self,req):
        return io.BytesIO(b'{"choices":[{"message":{"reasoning_content":"internal"}}]}')
    monkeypatch.setattr(llm_api.LocalModelAPI,"_send",stub)
    with pytest.raises(llm_api.ModelError) as exc:
        llm_api.LocalModelAPI().chat("test",[])
    assert "internal" not in str(exc.value)
