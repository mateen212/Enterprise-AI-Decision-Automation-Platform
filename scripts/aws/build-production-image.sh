#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Build the local production image for AWS Fargate x86_64.

Usage: scripts/aws/build-production-image.sh --tag TAG [--include-embedding-model]

The embedding model is not downloaded unless the opt-in flag is passed.
That flag allows Hugging Face access during the image build.
EOF
}

tag=""
include_model=0
while (($#)); do
  case "$1" in
    --tag)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      tag="$2"
      shift 2
      ;;
    --include-embedding-model)
      include_model=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[[ -n "$tag" ]] || { usage >&2; exit 2; }
[[ "$tag" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]] || {
  echo "Tag contains unsupported characters." >&2
  exit 2
}

image="enterprise-ai-platform:production-${tag}"
docker buildx build \
  --platform linux/amd64 \
  --load \
  --build-arg "INCLUDE_EMBEDDING_MODEL=${include_model}" \
  -f backend/Dockerfile.production \
  -t "$image" \
  .
docker image inspect "$image" --format '{{.Os}}/{{.Architecture}}'
printf 'Built local image %s\n' "$image"
