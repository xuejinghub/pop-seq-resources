#!/usr/bin/env bash
# Run from the checkout in GitHub Actions. Commit only complete checkpoints.
set -euo pipefail
args=("$MODE" --jobs "$JOBS")
case "$MODE" in
  history|daily)
    args+=(--pages "$PAGES")
    if [[ -n "$END" ]]; then args+=(--end "$END"); fi
    if [[ "$MODE" == history ]]; then args+=(--start "$START"); fi ;;
  article) args+=(--doi "$DOI") ;;
  enrich) ;;
  *) exit 1 ;;
esac
branch="refs/heads/$GITHUB_REF_NAME"
echo "day=$(date -u +%F)" >> "$GITHUB_OUTPUT"
log="$RUNNER_TEMP/popseq-scan.log"
for attempt in 1 2; do
  base=$(git rev-parse HEAD)
  code=0
  python tools/metadata_agent.py "${args[@]}" | tee "$log" || code=$?
  case "$code" in
    0) ;;
    2) echo "::warning::Some sources or enrichment tasks need retry. See the report." ;;
    3) echo "::warning::Daily discovery could not read a page from any due source." ;;
    *) exit "$code" ;;
  esac
  report=$(grep -E '^data/reports/[0-9]{4}-[0-9]{2}-[0-9]{2}\.md$' "$log" | tail -1)
  [[ -f "$report" ]]
  day=${report##*/}
  echo "day=${day%.md}" >> "$GITHUB_OUTPUT"
  git add -- data/registry data/discovery data/datasets data/reports data/catalog*.tsv *.html zh/*.html records zh/records studies zh/studies
  if ! git diff --cached --quiet; then
    git commit -qm "Update PopSeq metadata and daily report"
  fi
  if git push origin "HEAD:$branch"; then
    echo "state=$code" >> "$GITHUB_OUTPUT"
    echo "commit=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
    cat "$report" >> "$GITHUB_STEP_SUMMARY"
    exit 0
  fi

  git fetch origin "$branch"
  latest=$(git rev-parse FETCH_HEAD)
  if [[ "$latest" == "$base" || "$attempt" == 2 ]]; then
    echo "::error::Cannot publish this checkpoint. See the push error above."
    exit 1
  fi
  if ! git merge-base --is-ancestor "$base" "$latest"; then
    echo "::error::Default branch history changed. Rerun from the new revision."
    exit 1
  fi
  # A documentation update can be replayed without repeating the network scan.
  if ! git diff --name-only "$base" "$latest" | grep -Ev '^(README\.md|docs/.*)$' > /dev/null; then
    git rebase "$latest"
    if git push origin "HEAD:$branch"; then
      echo "state=$code" >> "$GITHUB_OUTPUT"
      echo "commit=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
      cat "$report" >> "$GITHUB_STEP_SUMMARY"
      exit 0
    fi
    git fetch origin "$branch"
    latest=$(git rev-parse FETCH_HEAD)
  fi
  echo "::notice::The default branch advanced. Repeating collection from its current data and checkpoints."
  git checkout --detach "$latest"
done
