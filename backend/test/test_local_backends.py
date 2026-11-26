"""Tests for the local stand-ins that replace S3, S3 Vectors, KMS and Bedrock."""

import json

import httpx
import pytest
from botocore.exceptions import ClientError

from src.local import embeddings, masking
from src.local.demo import summarize_call_graph
from src.local.kms import LocalKMS
from src.local.repos import local_repo_url
from src.local.runtime import LocalModelRuntime
from src.local.s3 import LocalS3
from src.local.vectors import LocalVectors


@pytest.fixture
def local_mode(monkeypatch):
    monkeypatch.setenv("CODEKB_LOCAL_MODE", "true")


# ── file storage ────────────────────────────────────────────────────────


def test_s3_put_get_head_delete(tmp_path):
    s3 = LocalS3(tmp_path)
    etag = s3.put_object(Bucket="b", Key="spaces/x/kb.json", Body=b'{"a":1}')["ETag"]
    got = s3.get_object(Bucket="b", Key="spaces/x/kb.json")
    assert got["Body"].read() == b'{"a":1}'
    assert got["ETag"] == etag
    assert s3.head_object(Bucket="b", Key="spaces/x/kb.json")["ContentLength"] == 7
    s3.delete_object(Bucket="b", Key="spaces/x/kb.json")
    with pytest.raises(s3.exceptions.NoSuchKey):
        s3.get_object(Bucket="b", Key="spaces/x/kb.json")
    with pytest.raises(ClientError) as err:
        s3.head_object(Bucket="b", Key="spaces/x/kb.json")
    assert err.value.response["Error"]["Code"] == "404"


def test_s3_conditional_write(tmp_path):
    s3 = LocalS3(tmp_path)
    etag = s3.put_object(Bucket="b", Key="status.json", Body=b"one")["ETag"]
    s3.put_object(Bucket="b", Key="status.json", Body=b"two", IfMatch=etag)
    with pytest.raises(ClientError) as err:
        s3.put_object(Bucket="b", Key="status.json", Body=b"three", IfMatch=etag)
    assert err.value.response["Error"]["Code"] == "PreconditionFailed"
    with pytest.raises(ClientError):
        s3.put_object(Bucket="b", Key="status.json", Body=b"x", IfNoneMatch="*")


def test_s3_list_with_delimiter_and_paginator(tmp_path):
    s3 = LocalS3(tmp_path)
    for key in ("spaces/a/kb.json", "spaces/a/status.json", "spaces/b/kb.json", "top.txt"):
        s3.put_object(Bucket="b", Key=key, Body=b"x")
    page = next(iter(s3.get_paginator("list_objects_v2").paginate(Bucket="b", Prefix="spaces/", Delimiter="/")))
    assert [p["Prefix"] for p in page["CommonPrefixes"]] == ["spaces/a/", "spaces/b/"]
    flat = s3.list_objects_v2(Bucket="b", Prefix="spaces/a/")
    assert sorted(c["Key"] for c in flat["Contents"]) == ["spaces/a/kb.json", "spaces/a/status.json"]


def test_s3_copy_and_bulk_delete(tmp_path):
    s3 = LocalS3(tmp_path)
    s3.put_object(Bucket="b", Key="staging/kb.json", Body=b"new")
    s3.copy_object(Bucket="b", Key="live/kb.json", CopySource={"Bucket": "b", "Key": "staging/kb.json"})
    assert s3.get_object(Bucket="b", Key="live/kb.json")["Body"].read() == b"new"
    s3.delete_objects(Bucket="b", Delete={"Objects": [{"Key": "staging/kb.json"}, {"Key": "live/kb.json"}]})
    assert "Contents" not in s3.list_objects_v2(Bucket="b")


def test_s3_rejects_path_escape(tmp_path):
    s3 = LocalS3(tmp_path)
    with pytest.raises(ClientError):
        s3.put_object(Bucket="b", Key="../../outside.txt", Body=b"x")


def test_s3_upload_token_is_single_use(tmp_path):
    s3 = LocalS3(tmp_path)
    url = s3.generate_presigned_url("put_object", Params={"Bucket": "b", "Key": "uploads/x/source.zip"})
    token = url.rsplit("/", 1)[-1]
    assert s3.redeem_upload_token(token) == ("b", "uploads/x/source.zip")
    assert s3.redeem_upload_token(token) is None


# ── vector store ────────────────────────────────────────────────────────


def _vec(*values):
    return {"float32": list(values)}


def test_vectors_query_filter_and_delete(tmp_path):
    store = LocalVectors(tmp_path)
    args = {"vectorBucketName": "v", "indexName": "i"}
    store.put_vectors(
        **args,
        vectors=[
            {"key": "s1::pay", "data": _vec(1, 0, 0), "metadata": {"space_id": "s1", "description": "pay"}},
            {"key": "s1::stock", "data": _vec(0, 1, 0), "metadata": {"space_id": "s1"}},
            {"key": "s2::pay", "data": _vec(1, 0, 0), "metadata": {"space_id": "s2"}},
        ],
    )
    hits = store.query_vectors(
        **args, queryVector=_vec(0.9, 0.1, 0), topK=5, filter={"space_id": "s1"},
        returnDistance=True, returnMetadata=True,
    )["vectors"]
    assert [h["key"] for h in hits] == ["s1::pay", "s1::stock"]
    assert hits[0]["distance"] < hits[1]["distance"]

    scoped = store.query_vectors(
        **args, queryVector=_vec(1, 0, 0), topK=5, filter={"space_id": {"$in": ["s2"]}}
    )["vectors"]
    assert [h["key"] for h in scoped] == ["s2::pay"]
    everything = store.query_vectors(
        **args, queryVector=_vec(1, 0, 0), topK=5, filter={"space_id": {"$exists": True}}
    )["vectors"]
    assert len(everything) == 3

    got = store.get_vectors(**args, keys=["s1::pay", "missing"], returnMetadata=True)["vectors"]
    assert got[0]["metadata"]["description"] == "pay" and len(got) == 1

    store.delete_vectors(**args, keys=["s1::pay"])
    assert store.count("v", "i") == 2


def test_vectors_upsert_and_paged_listing(tmp_path):
    store = LocalVectors(tmp_path)
    args = {"vectorBucketName": "v", "indexName": "i"}
    store.put_vectors(**args, vectors=[{"key": f"k{n}", "data": _vec(n, 1), "metadata": {}} for n in range(5)])
    store.put_vectors(**args, vectors=[{"key": "k0", "data": _vec(9, 9), "metadata": {"v": 2}}])
    assert store.count("v", "i") == 5
    first = store.list_vectors(**args, maxResults=2)
    assert len(first["vectors"]) == 2 and first["nextToken"] == "k1"
    seen = [v["key"] for v in first["vectors"]]
    token = first["nextToken"]
    while token:
        page = store.list_vectors(**args, maxResults=2, nextToken=token)
        seen += [v["key"] for v in page["vectors"]]
        token = page.get("nextToken")
    assert seen == ["k0", "k1", "k2", "k3", "k4"]
    segments = sum(
        len(store.list_vectors(**args, maxResults=100, segmentCount=4, segmentIndex=i)["vectors"])
        for i in range(4)
    )
    assert segments == 5


# ── key file ────────────────────────────────────────────────────────────


def test_kms_round_trip_and_context_binding(tmp_path):
    kms = LocalKMS(tmp_path)
    context = {"user_sub": "local-dev", "provider": "github"}
    key = kms.generate_data_key(KeyId="local", KeySpec="AES_256", EncryptionContext=context)
    assert len(key["Plaintext"]) == 32
    again = kms.decrypt(CiphertextBlob=key["CiphertextBlob"], EncryptionContext=context)
    assert again["Plaintext"] == key["Plaintext"]
    with pytest.raises(ClientError):
        kms.decrypt(CiphertextBlob=key["CiphertextBlob"], EncryptionContext={"user_sub": "other"})
    assert (tmp_path / "master.key").stat().st_mode & 0o077 == 0


# ── secret masking ──────────────────────────────────────────────────────


def test_masking_replaces_common_secrets():
    text = (
        'aws = "AKIAIOSFODNN7EXAMPLE"\n'
        'db_password = "hunter2hunter2"\n'
        "url = postgres://admin:s3cr3tpw@db.internal/app\n"
        "token ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
    )
    masked, count = masking.mask_secrets(text)
    assert count == 4
    for secret in ("AKIAIOSFODNN7EXAMPLE", "hunter2hunter2", "s3cr3tpw", "ghp_abcdef"):
        assert secret not in masked
    assert "db_password" in masked


def test_masking_leaves_ordinary_code_alone():
    code = 'def charge_card(customer, amount):\n    return {"status": "paid", "url": "http://localhost:8000/a"}\n'
    assert masking.mask_secrets(code) == (code, 0)


# ── embeddings ──────────────────────────────────────────────────────────


def test_lexical_embedding_ranks_shared_words_closer():
    def cos(a, b):
        return sum(x * y for x, y in zip(a, b))

    query = embeddings.lexical_embedding("where is the customer card charged")
    pay = embeddings.lexical_embedding("Charges the customer card for the order total")
    stock = embeddings.lexical_embedding("Reserves stock for the items in the cart")
    assert len(query) == 1024
    assert cos(query, pay) > cos(query, stock)


def test_gateway_embedding_request(monkeypatch):
    monkeypatch.setenv("CODEKB_EMBEDDING_PROVIDER", "openai")
    monkeypatch.setenv("CODEKB_EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("CODEKB_LLM_BASE_URL", "http://gateway.test/v1")
    monkeypatch.setenv("CODEKB_LLM_API_KEY", "sk-test")
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, json=json, headers=headers)
        request = httpx.Request("POST", url)
        return httpx.Response(200, request=request, json={"data": [{"embedding": [0.1, 0.2]}], "usage": {"prompt_tokens": 3}})

    monkeypatch.setattr(embeddings.httpx, "post", fake_post)
    result = embeddings.embed("hello")
    assert result == {"embedding": [0.1, 0.2], "inputTextTokenCount": 3}
    assert seen["url"] == "http://gateway.test/v1/embeddings"
    assert seen["json"] == {"model": "text-embedding-3-small", "input": "hello"}
    assert seen["headers"]["Authorization"] == "Bearer sk-test"


# ── model runtime ───────────────────────────────────────────────────────

_BODY = {
    "anthropic_version": "bedrock-2023-05-31",
    "max_tokens": 1000,
    "messages": [{"role": "user", "content": 'key = "AKIAIOSFODNN7EXAMPLE" explain'}],
}


def _runtime(handler):
    runtime = LocalModelRuntime()
    runtime._http = httpx.Client(transport=httpx.MockTransport(handler))
    return runtime


def test_runtime_anthropic_request_and_response(local_mode, monkeypatch):
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("CODEKB_LLM_API_KEY", "sk-ant-test")
    monkeypatch.delenv("CODEKB_LLM_BASE_URL", raising=False)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "answer"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 12, "output_tokens": 3},
        })

    out = json.loads(_runtime(handler).invoke_model(modelId="claude-test", body=json.dumps(_BODY))["body"].read())
    assert out["content"][0]["text"] == "answer"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-ant-test"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert seen["body"]["model"] == "claude-test"
    assert "anthropic_version" not in seen["body"]
    # The access key in the prompt was masked before it left the machine.
    assert "AKIAIOSFODNN7EXAMPLE" not in seen["body"]["messages"][0]["content"]


def test_runtime_openai_translation(local_mode, monkeypatch):
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "openai")
    monkeypatch.setenv("CODEKB_LLM_BASE_URL", "http://localhost:4000/v1")
    monkeypatch.setenv("CODEKB_LLM_API_KEY", "sk-litellm")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "model": "gw-model",
            "choices": [{"message": {"content": '{"a": "b"}' }, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5},
        })

    out = json.loads(_runtime(handler).invoke_model(modelId="gw-model", body=json.dumps(_BODY))["body"].read())
    assert seen["url"] == "http://localhost:4000/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-litellm"
    assert seen["body"]["model"] == "gw-model" and seen["body"]["max_tokens"] == 1000
    assert seen["body"]["messages"][0]["role"] == "user"
    assert out["content"] == [{"type": "text", "text": '{"a": "b"}'}]
    assert out["stop_reason"] == "max_tokens"
    assert out["usage"] == {"input_tokens": 20, "output_tokens": 5}


def test_runtime_maps_http_errors_to_client_errors(local_mode, monkeypatch):
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("CODEKB_LLM_API_KEY", "sk-ant-test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "thinking: bad value"}})

    with pytest.raises(ClientError) as err:
        _runtime(handler).invoke_model(modelId="m", body=json.dumps(_BODY))
    assert err.value.response["Error"]["Code"] == "ValidationException"
    assert "thinking" in err.value.response["Error"]["Message"]


def test_runtime_demo_and_embedding(local_mode, monkeypatch):
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "demo")
    monkeypatch.setenv("CODEKB_EMBEDDING_PROVIDER", "lexical")
    runtime = LocalModelRuntime()
    vector = json.loads(runtime.invoke_model(modelId="x", body=json.dumps({"inputText": "pay", "dimensions": 256}))["body"].read())
    assert len(vector["embedding"]) == 256
    text = json.loads(runtime.invoke_model(modelId="x", body=json.dumps(_BODY))["body"].read())
    assert text["content"][0]["text"] == "OK"


def test_demo_summarizer_describes_only_source_functions():
    prompt = "\n".join([
        "Start your response with { and end with }",
        'Format: {"full_function_id": "description"}',
        "Call Graph for: s::m::A.place_order",
        "=" * 60,
        "",
        "s::m::A.place_order (method)",
        "SOURCE:",
        "  def place_order(self, cart):",
        "      # Take the money and send the receipt.",
        "  ",  # a blank source line keeps its indent; only "" ends a block
        "      return self.pay.charge_card(cart)",
        "",
        "  s::p::P.charge_card (method)",
        "  CACHED DESCRIPTION:",
        "    Collects payment.",
        "",
        "  s::n::send_receipt (function)",
        "  SOURCE:",
        "    def send_receipt(order):",
        "        return mail(order)",
        "",
    ])
    out = json.loads(summarize_call_graph(prompt))
    assert set(out) == {"s::m::A.place_order", "s::n::send_receipt"}
    assert "charge card" in out["s::m::A.place_order"]


# ── local repositories ──────────────────────────────────────────────────


def test_local_repo_url(local_mode, tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert local_repo_url(str(repo)) == repo.resolve().as_uri()
    assert local_repo_url(repo.resolve().as_uri()) == repo.resolve().as_uri()
    assert local_repo_url("https://github.com/org/repo") is None
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError, match="not a Git repository"):
        local_repo_url(str(plain))
    with pytest.raises(ValueError, match="not found"):
        local_repo_url(str(tmp_path / "missing"))


def test_local_repo_refused_when_not_local(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEKB_LOCAL_MODE", "false")
    (tmp_path / ".git").mkdir()
    assert local_repo_url(str(tmp_path)) is None
