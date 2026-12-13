"""Verify or explicitly cache the configured sentence-transformer model.

The default path is offline-only. Network access requires the explicit
``--allow-download`` flag; run it manually from a trusted network when needed.
"""

import argparse
import os
from pathlib import Path
import sys


DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=os.environ.get("EMBEDDING_MODEL_NAME", DEFAULT_MODEL))
    parser.add_argument(
        "--cache-dir",
        default=os.environ.get("EMBEDDING_CACHE_DIR", "./models/artifacts/huggingface"),
    )
    parser.add_argument(
        "--allow-download",
        action="store_true",
        help="Allow Hugging Face access to download missing model files.",
    )
    args = parser.parse_args()
    cache_dir = Path(args.cache_dir).expanduser().resolve()
    if not args.allow_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    else:
        os.environ.pop("HF_HUB_OFFLINE", None)
        os.environ.pop("TRANSFORMERS_OFFLINE", None)
    try:
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer

        snapshot = snapshot_download(
            repo_id=args.model,
            cache_dir=str(cache_dir),
            local_files_only=not args.allow_download,
        )
        model = SentenceTransformer(str(snapshot), device="cpu")
        dimensions = model.get_sentence_embedding_dimension()
        probe = model.encode(
            ["offline embedding verification"],
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        if dimensions != 384 or tuple(probe.shape) != (1, 384):
            print("Embedding model dimension check failed; expected 384.", file=sys.stderr)
            return 1
    except Exception as error:
        # Avoid printing arbitrary provider/client exceptions that may contain
        # local paths, request details, or authentication metadata.
        state = "download/cache" if args.allow_download else "offline cache"
        print(
            f"Could not load embedding model '{args.model}' from {state}. "
            "Check the model ID, dependencies, and cache; no model was assumed ready.",
            file=sys.stderr,
        )
        return 2
    print(f"Embedding model ready: {args.model}; dimensions={dimensions}; device=cpu")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
