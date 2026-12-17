"""Build the Azure AI Search index from data/knowledge (Phase 12 step 2).

    python -m agents.rag.ingest            # create/update index and upload chunks
    python -m agents.rag.ingest --dry-run  # print chunks only

Uses managed identity / az login (DefaultAzureCredential). Needs SEARCH_ENDPOINT,
SEARCH_INDEX, AOAI_ENDPOINT, EMBED_DEPLOYMENT. The search service's identity needs no
access to OpenAI: embeddings are computed here and uploaded.
"""
from __future__ import annotations

import argparse
import os

from .knowledge import load_chunks

DIMENSIONS = int(os.environ.get("EMBED_DIMENSIONS", "1536"))


def _aoai():
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from openai import AzureOpenAI

    tp = get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
    return AzureOpenAI(azure_endpoint=os.environ["AOAI_ENDPOINT"], azure_ad_token_provider=tp,
                       api_version=os.environ.get("AOAI_API_VERSION", "2024-10-21"))


def embed(texts: list[str]) -> list[list[float]]:
    resp = _aoai().embeddings.create(model=os.environ.get("EMBED_DEPLOYMENT", "text-embedding-3-small"), input=texts)
    return [d.embedding for d in resp.data]


def create_index(name: str) -> None:
    from azure.identity import DefaultAzureCredential
    from azure.search.documents.indexes import SearchIndexClient
    from azure.search.documents.indexes.models import (
        HnswAlgorithmConfiguration,
        SearchableField,
        SearchField,
        SearchFieldDataType,
        SearchIndex,
        SimpleField,
        VectorSearch,
        VectorSearchProfile,
    )

    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SearchableField(name="title", type=SearchFieldDataType.String),
        SearchableField(name="section", type=SearchFieldDataType.String),
        SearchableField(name="content", type=SearchFieldDataType.String),
        SimpleField(name="source_file", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="audience", type=SearchFieldDataType.String, filterable=True),
        SearchField(name="embedding", type=SearchFieldDataType.Collection(SearchFieldDataType.Single), searchable=True,
                    vector_search_dimensions=DIMENSIONS, vector_search_profile_name="hnsw-profile"),
    ]
    vs = VectorSearch(algorithms=[HnswAlgorithmConfiguration(name="hnsw")],
                      profiles=[VectorSearchProfile(name="hnsw-profile", algorithm_configuration_name="hnsw")])
    SearchIndexClient(os.environ["SEARCH_ENDPOINT"], DefaultAzureCredential()).create_or_update_index(
        SearchIndex(name=name, fields=fields, vector_search=vs))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    chunks = load_chunks()
    if a.dry_run:
        for c in chunks:
            print(f"{c.citation:55} {len(c.text):5} chars  [{c.audience}]")
        print(f"{len(chunks)} chunks")
        return
    from azure.identity import DefaultAzureCredential
    from azure.search.documents import SearchClient

    index = os.environ.get("SEARCH_INDEX", "hospital-knowledge")
    create_index(index)
    vectors = embed([f"{c.title} - {c.section}\n{c.text}" for c in chunks])
    docs = [{"id": c.id, "title": c.title, "section": c.section, "content": c.text, "source_file": c.source_file,
             "audience": c.audience, "embedding": v} for c, v in zip(chunks, vectors)]
    SearchClient(os.environ["SEARCH_ENDPOINT"], index, DefaultAzureCredential()).upload_documents(docs)
    print(f"uploaded {len(docs)} chunks to {index}")


if __name__ == "__main__":
    main()
