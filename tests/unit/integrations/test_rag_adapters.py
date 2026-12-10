"""RAG 연동 어댑터 — LlamaIndex / LangChain (프레임워크 미설치 시 skip)."""
import re

import pytest


class TestImportSafety:
    """프레임워크 없이도 모듈 import 는 안전, 팩토리 호출만 ImportError."""

    def test_modules_import_without_frameworks(self):
        import ko_pii.integrations.langchain  # noqa: F401
        import ko_pii.integrations.llamaindex  # noqa: F401


class TestLangChainRedactor:
    def setup_method(self):
        pytest.importorskip("langchain_core")

    def test_redacts_documents_with_coreference(self):
        from langchain_core.documents import Document

        from ko_pii.integrations.langchain import KoPiiRedactor

        docs = [
            Document(page_content="김철수 부장 010-1234-5678", metadata={"src": "a"}),
            Document(page_content="김철수 부장 900101-1234567", metadata={"src": "b"}),
        ]
        out = KoPiiRedactor(mode="STRICT").invoke(docs)
        joined = " ".join(d.page_content for d in out)
        assert "김철수" not in joined and "010-1234-5678" not in joined
        # 같은 인물 = 같은 토큰
        toks = re.findall(r"<PERSON_\d+>", joined)
        assert len(toks) == 2 and len(set(toks)) == 1
        # metadata 보존
        assert out[0].metadata == {"src": "a"}

    def test_redacts_plain_string(self):
        from ko_pii.integrations.langchain import KoPiiRedactor

        out = KoPiiRedactor(mode="STRICT").invoke("연락처 010-1234-5678")
        assert "010-1234-5678" not in out

    def test_vault_reveal_restores(self):
        from langchain_core.documents import Document

        from ko_pii.integrations.langchain import KoPiiRedactor
        from ko_pii.vault import ReversibleVault

        v = ReversibleVault()
        out = KoPiiRedactor(mode="STRICT", vault=v).invoke(
            [Document(page_content="박민수 010-9999-8888", metadata={})]
        )
        tok = re.search(r"<PERSON_\d+>", out[0].page_content).group()
        assert v.reveal(tok) == "박민수"


class TestLlamaIndexPostprocessor:
    def setup_method(self):
        pytest.importorskip("llama_index.core")

    def test_masks_node_text(self):
        from llama_index.core.schema import NodeWithScore, TextNode

        from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor

        nodes = [
            NodeWithScore(node=TextNode(text="이영희 과장 02-555-1234"), score=0.9)
        ]
        out = KoPiiNodePostprocessor(mode="STRICT").postprocess_nodes(
            nodes, query_str="q"
        )
        masked = out[0].node.text
        assert "이영희" not in masked and "02-555-1234" not in masked
        assert "<PERSON_1>" in masked and "<PHONE_1>" in masked


def test_llamaindex_masks_llm_metadata_without_mutating_retrieval_nodes():
    schema = pytest.importorskip("llama_index.core.schema")
    from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor
    from ko_pii.vault import ReversibleVault

    node = schema.TextNode(text="demo@example.com", metadata={"contact": "demo@example.com"})
    wrapped = schema.NodeWithScore(node=node, score=0.8)
    out = KoPiiNodePostprocessor().postprocess_nodes([wrapped])
    assert "demo@example.com" not in out[0].node.get_content(metadata_mode=schema.MetadataMode.LLM)
    assert out[0].node.node_id == node.node_id
    assert out[0].score == 0.8
    assert node.text == node.metadata["contact"] == "demo@example.com"
    vault = ReversibleVault()
    later = KoPiiNodePostprocessor(vault=vault).postprocess_nodes([
        wrapped, schema.NodeWithScore(node=schema.TextNode(text="other@example.com")),
    ])
    assert vault.reveal(later[0].node.text) == "demo@example.com"
    assert later[0].node.text != later[1].node.text


@pytest.mark.parametrize("kind", ["ImageNode", "IndexNode", "custom-text", "Document"])
def test_llamaindex_rejects_unsupported_nodes_before_touching_shared_vault(kind):
    schema = pytest.importorskip("llama_index.core.schema")
    from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor
    from ko_pii.vault import ReversibleVault

    if kind == "ImageNode":
        node = schema.ImageNode(text="caption", image_url="https://example.invalid/image.png")
    elif kind == "IndexNode":
        node = schema.IndexNode(text="index", index_id="index-001", obj=schema.TextNode(text="demo@example.com"))
    elif kind == "custom-text":
        class CustomTextNode(schema.TextNode):
            attachment: str = "demo@example.com"

        node = CustomTextNode(text="caption")
    else:
        if not hasattr(schema, "MediaResource"):
            pytest.skip("this SDK has no media resources")
        node = schema.Document(text="caption", audio_resource=schema.MediaResource(data=b"synthetic"))

    vault = ReversibleVault()
    first = schema.TextNode(text="demo@example.com")
    nodes = [schema.NodeWithScore(node=first), schema.NodeWithScore(node=node)]
    with pytest.raises(TypeError, match="text-only|attached media") as error:
        KoPiiNodePostprocessor(vault=vault).postprocess_nodes(nodes)
    assert len(vault) == 0
    assert first.text == "demo@example.com"
    assert "example." not in str(error.value)


@pytest.mark.parametrize("resource_kind", ["image_resource", "audio_resource", "video_resource", "data", "path", "url"])
def test_llamaindex_rejects_opaque_resources_on_builtin_nodes(resource_kind):
    schema = pytest.importorskip("llama_index.core.schema")
    from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor

    if not hasattr(schema, "MediaResource") or not hasattr(schema, "Node"):
        pytest.skip("this SDK has no media resources")
    if resource_kind.endswith("_resource"):
        options = {resource_kind: schema.MediaResource(path="synthetic.dat"),
                   "text_resource": schema.MediaResource(text="caption")}
    else:
        opaque = {"data": b"synthetic", "path": "synthetic.txt", "url": "https://example.invalid/synthetic"}
        options = {"text_resource": schema.MediaResource(text="caption", **{resource_kind: opaque[resource_kind]})}
    node = schema.Node(**options)
    with pytest.raises(TypeError, match="attached media|requires inline text"):
        KoPiiNodePostprocessor().postprocess_nodes([schema.NodeWithScore(node=node)])


@pytest.mark.parametrize("kind", ["TextNode", "Document", "Node"])
def test_llamaindex_masks_inline_text_only_nodes_of_supported_types(kind):
    schema = pytest.importorskip("llama_index.core.schema")
    from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor
    from ko_pii.vault import ReversibleVault

    if kind == "Node":
        if not hasattr(schema, "MediaResource") or not hasattr(schema, "Node"):
            pytest.skip("this SDK has no media resources")
        text_options = {"text_resource": schema.MediaResource(text="demo@example.com", mimetype="text/plain")}
    else:
        text_options = {"text": "demo@example.com"}
    node = getattr(schema, kind)(id_="text-001", metadata={"contact": "demo@example.com"}, **text_options)
    vault = ReversibleVault()
    output = KoPiiNodePostprocessor(vault=vault).postprocess_nodes([schema.NodeWithScore(node=node, score=0.8)])
    assert output[0].score == 0.8 and output[0].node.node_id == "text-001"
    assert output[0].node.get_content(metadata_mode=schema.MetadataMode.NONE) == "<EMAIL_1>"
    assert output[0].node.metadata == {"contact": "<EMAIL_1>"}
    assert "demo@example.com" not in output[0].node.get_content(metadata_mode=schema.MetadataMode.LLM)
    assert vault.reveal("<EMAIL_1>") == "demo@example.com"
    assert node.get_content(metadata_mode=schema.MetadataMode.NONE) == "demo@example.com"
    if kind == "Node":
        assert output[0].node.text_resource.mimetype == "text/plain"


def test_langchain_preserves_id_masks_nested_metadata_and_keeps_original():
    documents = pytest.importorskip("langchain_core.documents")
    from ko_pii.integrations.langchain import KoPiiRedactor

    doc = documents.Document(id="source-001", page_content="demo@example.com",
                             metadata={"nested": ["demo@example.com"], "count": 2})
    out = KoPiiRedactor().invoke(doc)
    assert out.id == doc.id
    assert out.metadata == {"nested": ["<EMAIL_1>"], "count": 2}
    assert doc.page_content == doc.metadata["nested"][0] == "demo@example.com"


@pytest.mark.parametrize("value", [{"context": "demo@example.com"}, b"demo@example.com", [object()]])
def test_langchain_rejects_unsupported_inputs(value):
    pytest.importorskip("langchain_core")
    from ko_pii.integrations.langchain import KoPiiRedactor
    with pytest.raises(TypeError, match="accepts"):
        KoPiiRedactor().invoke(value)


def test_metadata_fails_closed_for_unsupported_values_and_sensitive_keys():
    documents = pytest.importorskip("langchain_core.documents")
    from ko_pii.integrations.langchain import KoPiiRedactor
    for metadata in ({"demo@example.com": "x"}, {"value": object()}):
        with pytest.raises(ValueError):
            KoPiiRedactor().invoke(documents.Document(page_content="public", metadata=metadata))


def test_empty_include_has_same_validation_as_core():
    pytest.importorskip("langchain_core")
    from ko_pii.integrations.langchain import KoPiiRedactor
    with pytest.raises(ValueError):
        KoPiiRedactor(include=[])


@pytest.mark.parametrize("source,expected", [
    ("담당자는 김다은입니다.\u2028주소: 서울특별시 강남구 테헤란로 152 (010-1234-5678)",
     "담당자는 [성명]입니다.\u2028주소: [주소][전화번호][주소]"),
    ("계좌번호=“110-123-456789”\n카드: 4111-1111-1111-1111",
     "계좌번호=“[계좌번호]”\n카드: [카드번호]"),
])
def test_korean_business_note_has_the_same_protection_in_rag_paths(source, expected):
    documents = pytest.importorskip("langchain_core.documents")
    schema = pytest.importorskip("llama_index.core.schema")
    from ko_pii.integrations.langchain import KoPiiRedactor
    from ko_pii.integrations.llamaindex import KoPiiNodePostprocessor

    doc = documents.Document(page_content=source, metadata={"note": source})
    result = KoPiiRedactor(strategy="redact").invoke(doc)
    assert result.page_content == expected and result.metadata == {"note": expected}
    assert doc.page_content == doc.metadata["note"] == source
    node = schema.TextNode(text=source, metadata={"note": source})
    nodes = KoPiiNodePostprocessor(strategy="redact").postprocess_nodes([
        schema.NodeWithScore(node=node, score=0.9),
    ])
    assert nodes[0].node.text == expected and nodes[0].node.metadata == {"note": expected}
    assert node.text == node.metadata["note"] == source
