#!/usr/bin/env bash
# dist/lambda.zip をビルドする。--platform / --python-version は lambda.tf の設定と揃えること
set -euo pipefail

layer_dir="$(cd "$(dirname "$0")/.." && pwd)"
build_dir="${layer_dir}/build"
dist_dir="${layer_dir}/dist"

rm -rf "${build_dir}" "${dist_dir}"
mkdir -p "${build_dir}" "${dist_dir}"

python3 -m pip install \
  --quiet \
  --no-compile \
  --target "${build_dir}" \
  --platform manylinux2014_aarch64 \
  --implementation cp \
  --python-version 3.13 \
  --only-binary=:all: \
  -r "${layer_dir}/lambda/requirements.txt"

cp "${layer_dir}/lambda/handler.py" "${layer_dir}/lambda/prompt.md" "${build_dir}/"

(cd "${build_dir}" && zip -qr "${dist_dir}/lambda.zip" . -x '*__pycache__*')

echo "built: ${dist_dir}/lambda.zip"
