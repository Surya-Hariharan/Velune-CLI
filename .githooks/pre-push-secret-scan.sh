#!/usr/bin/env bash
# Local staged and pre-push secret scans wired via .pre-commit-config.yaml.
#
# CI's gitleaks step (.github/workflows/ci.yml, "Secret scan (gitleaks)")
# is the actual enforcement gate and always runs regardless of what happens
# locally. This hook exists to catch a secret *before* it ever leaves the
# machine, instead of only after a push already landed on GitHub — a
# leaked key is meaningfully worse once it's live on the remote, even for
# a few minutes before CI fails.
#
# Soft-fails (skips, exit 0) when gitleaks isn't installed locally, rather
# than blocking every push for contributors who haven't installed it —
# CI remains the hard gate either way. Install: https://github.com/gitleaks/gitleaks#installing
set -euo pipefail

if ! command -v gitleaks >/dev/null 2>&1; then
  echo "gitleaks is unavailable; skipping the local secret scan. CI still runs it."
  echo "    Install: https://github.com/gitleaks/gitleaks#installing"
  exit 0
fi

if [[ ${1:-} == --staged ]]; then
  exec gitleaks git --staged --redact=100 --no-banner .
fi

head_ref=${PRE_COMMIT_TO_REF:-${PRE_COMMIT_LOCAL_BRANCH:-HEAD}}
head=$(git rev-parse --verify --end-of-options "${head_ref}^{commit}")
base_ref=${PRE_COMMIT_FROM_REF:-}
# A pre-commit push invocation without a from-ref can include the root commit.
# Only a manual invocation can infer an upstream from the checked-out branch.
if [[ -z "$base_ref" && -z "${PRE_COMMIT_LOCAL_BRANCH:-}" ]]; then
  base_ref='@{push}'
fi
range=$head
if [[ -n "$base_ref" ]] && base=$(git rev-parse --verify --end-of-options "${base_ref}^{commit}" 2>/dev/null); then
  range="$base..$head"
fi

# Scan merge resolutions without rescanning the side branch's commits as merge changes.
exec gitleaks git --redact=100 --no-banner --log-opts="--diff-merges=remerge $range" .
