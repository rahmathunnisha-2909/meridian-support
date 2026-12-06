import os
import json
import numpy as np
from google import genai

CACHE_FILE = "embeddings_cache.json"

def load_documents(folder="docs"):
    """Read every .txt file in the docs folder into memory."""
    documents = []
    for filename in os.listdir(folder):
        if filename.endswith(".txt"):
            path = os.path.join(folder, filename)
            with open(path, "r", encoding="utf-8") as f:
                documents.append({
                    "filename": filename,
                    "text": f.read()
                })
    return documents


def embed_text(client, text):
    """Turn a piece of text into a vector (list of numbers) using Gemini."""
    result = client.models.embed_content(
        model="gemini-embedding-001",
        contents=text
    )
    return np.array(result.embeddings[0].values)


def cosine_similarity(a, b):
    """Measure how similar two vectors are (1 = identical, 0 = unrelated)."""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))


def build_knowledge_base(client, folder="docs"):
    """
    Load all docs and get their embeddings — reusing a local cache
    whenever a document's text hasn't changed, to avoid wasting API quota.
    """
    documents = load_documents(folder)

    # Load existing cache, if any
    cache = {}
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)

    changed = False
    for doc in documents:
        cached_entry = cache.get(doc["filename"])

        # Reuse cached embedding only if the document text matches exactly
        if cached_entry and cached_entry["text"] == doc["text"]:
            doc["embedding"] = np.array(cached_entry["embedding"])
        else:
            doc["embedding"] = embed_text(client, doc["text"])
            cache[doc["filename"]] = {
                "text": doc["text"],
                "embedding": doc["embedding"].tolist()
            }
            changed = True

    if changed:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)

    return documents


def retrieve_relevant_doc(client, knowledge_base, query, top_k=1):
    """Given a user question, find the most relevant document(s)."""
    query_embedding = embed_text(client, query)

    scored_docs = []
    for doc in knowledge_base:
        score = cosine_similarity(query_embedding, doc["embedding"])
        scored_docs.append((score, doc))

    # Sort by similarity score, highest first
    scored_docs.sort(key=lambda x: x[0], reverse=True)

    return [doc for score, doc in scored_docs[:top_k]]