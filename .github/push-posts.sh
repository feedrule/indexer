#!/usr/bin/env bash
# Commits the posts files a check wrote (posts/data/posts/, one per feed it read) on top of the
# `posts` branch, and pushes it normally: files are added or replaced, never deleted. Run by
# check.yml and recheck.yml, on the runner: the checker's container never sees git or the token.
#
# The branch is fetched without its files' contents (it has one per feed). If something else pushed
# in between (compact-posts.yml), it starts over from the new tip.
#
# Needs GH_TOKEN and GITHUB_REPOSITORY; POSTS_REMOTE replaces the repository's address in tests.
set -euo pipefail

remote="${POSTS_REMOTE:-https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
if [ ! -d posts/data/posts ]; then
  echo "No posts to push"
  exit 0
fi
# Only regular files: the container's output is not trusted to be anything else.
if [ -n "$(find posts ! -type f ! -type d -print -quit)" ]; then
  echo "error: posts/ holds something that is not a file" >&2
  exit 1
fi
for attempt in 1 2 3 4 5; do
  rm -rf posts.git
  command git init -q --bare posts.git
  git() { command git --git-dir="$PWD/posts.git" --work-tree="$PWD/posts" "$@"; }
  git fetch -q --no-tags --depth=1 --filter=blob:none "$remote" posts:refs/heads/posts
  old="$(git rev-parse refs/heads/posts)"
  git read-tree "$old"
  git add --ignore-removal data/posts # the files not checked now are missing here: kept
  tree="$(git write-tree --missing-ok)"
  if [ "$tree" = "$(git rev-parse "$old^{tree}")" ]; then
    echo "No posts changed"
    exit 0
  fi
  new="$(git -c user.name="github-actions[bot]" \
             -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
             commit-tree "$tree" -p "$old" -m "Recent posts, $(date -u +%F)")"
  if git push -q "$remote" "$new:refs/heads/posts"; then
    echo "Posts pushed: $(git diff-tree -r --name-only "$old" "$new" | wc -l) files"
    exit 0
  fi
  echo "push $attempt refused: trying again from the new tip" >&2
  sleep "$((attempt * ${POSTS_WAIT:-3}))"
done
echo "error: the posts could not be pushed" >&2
exit 1
