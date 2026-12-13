#!/usr/bin/env bash
set -euo pipefail

: "${AWS_PROFILE:?Set AWS_PROFILE to the approved SSO profile}"
: "${AWS_REGION:?Set AWS_REGION to the reviewed region}"
: "${ECR_REPOSITORY:?Set ECR_REPOSITORY to the reviewed ECR repository URL}"
: "${IMAGE_TAG:?Set IMAGE_TAG to the immutable local image tag}"

if [[ ! "$ECR_REPOSITORY" =~ ^[0-9]{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com(/[^[:space:]]+)?$ ]]; then
  echo "ECR_REPOSITORY does not look like a standard AWS ECR URL." >&2
  exit 2
fi

local_image="enterprise-ai-platform:production-${IMAGE_TAG}"
docker image inspect "$local_image" >/dev/null
identity_account="$(aws sts get-caller-identity --profile "$AWS_PROFILE" --query Account --output text)"
ecr_account="${ECR_REPOSITORY%%.*}"
if [[ "$identity_account" != "$ecr_account" ]]; then
  echo "The active AWS identity account does not match the ECR account." >&2
  exit 2
fi

printf 'This will upload %s to ECR in %s. Type PUSH to continue: ' "$local_image" "$AWS_REGION"
read -r confirmation
[[ "$confirmation" == "PUSH" ]] || { echo "Cancelled."; exit 1; }

registry="${ECR_REPOSITORY%%/*}"
aws ecr get-login-password --profile "$AWS_PROFILE" --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin "$registry"
docker tag "$local_image" "${ECR_REPOSITORY}:${IMAGE_TAG}"
docker push "${ECR_REPOSITORY}:${IMAGE_TAG}"
printf 'Uploaded immutable tag %s\n' "$IMAGE_TAG"
