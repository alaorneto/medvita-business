#!/usr/bin/env bash
# Instala no Python corrente o núcleo (Skeleton) a partir dos wheels anexados à release SKELETON_REF
# de SKELETON_REPOSITORY, conferidos contra o SHA256SUMS da mesma release, e os pacotes extras
# passados como argumentos. O wheel do núcleo tem a versão da tag; o da biblioteca de protocolo
# (skeleton-protocol, fora do PyPI) tem a versão que o SHA256SUMS listar.
#
#   SKELETON_REPOSITORY=alaorneto/skeleton SKELETON_REF=v0.22.0 tools/install_core.sh pytest==9.2.0
#
# Sem as variáveis, lê SKELETON_REF de .github/workflows/ci.yml, a mesma tag do CI.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKELETON_REPOSITORY="${SKELETON_REPOSITORY:-alaorneto/skeleton}"
if [ -z "${SKELETON_REF:-}" ]; then
  SKELETON_REF="$(sed -nE 's/^  SKELETON_REF: (v[0-9]+\.[0-9]+\.[0-9]+)$/\1/p' "${root}/.github/workflows/ci.yml")"
fi
: "${SKELETON_REF:?defina SKELETON_REF (tag da release, vX.Y.Z)}"

version="${SKELETON_REF#v}"
base="https://github.com/${SKELETON_REPOSITORY}/releases/download/${SKELETON_REF}"
directory="$(mktemp -d)"
trap 'rm -rf "${directory}"' EXIT

curl --fail --silent --show-error --location --retry 3 --output "${directory}/SHA256SUMS" "${base}/SHA256SUMS"

wheels=("django_skeleton-${version}-py3-none-any.whl")
protocol="$(sed -nE 's/^[0-9a-f]{64}  (skeleton_protocol-[0-9][0-9A-Za-z.+-]*-py3-none-any\.whl)$/\1/p' "${directory}/SHA256SUMS")"
if [ "$(printf '%s' "${protocol}" | grep -c .)" -gt 1 ]; then
  echo "O SHA256SUMS de ${SKELETON_REF} lista mais de um wheel do protocolo." >&2
  exit 1
fi
if [ -n "${protocol}" ]; then wheels+=("${protocol}"); fi

: > "${directory}/wheels.sha256"
paths=()
for wheel in "${wheels[@]}"; do
  curl --fail --silent --show-error --location --retry 3 --output "${directory}/${wheel}" "${base}/${wheel}"
  # Só a linha do wheel: um wheel ausente do SHA256SUMS reprova em vez de passar sem conferência.
  grep -E "^[0-9a-f]{64}  ${wheel//./\\.}\$" "${directory}/SHA256SUMS" >> "${directory}/wheels.sha256"
  paths+=("${directory}/${wheel}")
done
(cd "${directory}" && sha256sum --check --strict wheels.sha256)

python -m pip install "${paths[@]}" "$@"
