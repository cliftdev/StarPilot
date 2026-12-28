#!/usr/bin/env bash
# Run on this machine: move the truck's comma to the latest ram-hd commit, check it, then reboot it.
# The truck must be off (comma offroad) and the comma on the home network.
# Install only from the branch the comma's own updater follows (UpdaterTargetBranch, normally ram-hd): the updater
# stages origin/<that branch> and swaps it in at the next boot, so a commit from any other branch gets undone
# (this happened on 2026-12-09). Push to that branch first; ALLOW_OFF_TARGET=1 overrides for a deliberate test.
set -euo pipefail
HOST=${HOST:-comma@10.5.0.20}  # WireGuard; the LAN address changes with DHCP
BRANCH=${BRANCH:-ram-hd}

ssh -o BatchMode=yes -o ConnectTimeout=10 "$HOST" "BRANCH=$BRANCH ALLOW_OFF_TARGET=${ALLOW_OFF_TARGET:-0} bash -s" <<'EOS'
set -euo pipefail
STAGED=/data/safe_staging/finalized
cancel_stale_staged_update() {
  # launch_chffrplus.sh swaps in a staged update at boot; drop it if it isn't the commit we just checked
  if [ -f "$STAGED/.overlay_consistent" ] && [ "$(git -C "$STAGED" rev-parse HEAD 2>/dev/null)" != "$(git rev-parse HEAD)" ]; then
    rm -f "$STAGED/.overlay_consistent"
    echo "cancelled a staged update to $(git -C "$STAGED" log --oneline -1 2>/dev/null | cut -c1-60)"
  fi
}
way_back() {
  # The way back from the comma's own screen (parked, key on: settings, "Force Off-road", then software, "restore previous version"), also without internet.
  # That button refuses a version whose build receipt (prebuilt.json) doesn't match, so the branch ram-hd-previous holds the
  # version that was installed before this one, with a fresh receipt. Pressing it again goes forward to this version.
  local old=$1 previous=$1
  if git fetch -q --depth=1 origin +refs/heads/ram-hd-previous:refs/remotes/origin/ram-hd-previous 2>/dev/null &&
     git diff --quiet "$old" refs/remotes/origin/ram-hd-previous -- . ':!prebuilt.json'; then
    previous=$(git rev-parse 'refs/remotes/origin/ram-hd-previous^{commit}')
    echo "way back: 'restore previous version' on the screen returns to the files of ${old:0:7} (shown as ${previous:0:7})"
  else
    echo "NOTE: ram-hd-previous is not ${old:0:7}: 'restore previous version' on the screen may refuse to go back"
  fi
  git update-ref refs/starpilot/previous "$previous"
  git config --local starpilot.previousVersion "$previous $BRANCH"
  git ls-tree -r "$previous" | cut -d' ' -f3 | cut -f1 | git cat-file --batch-check >/dev/null  # fetches what a partial clone lacks
}
if [ "$(cat /data/params/d/IsOffroad 2>/dev/null)" != "1" ]; then  # only a positive "offroad" counts (IsOnroad was never written)
  echo "Truck is on (onroad). Park it and turn it off first."; exit 1
fi
cd /data/openpilot
git remote get-url origin | grep -qi starpilot || { echo "/data/openpilot is not StarPilot; aborting"; exit 1; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "/data/openpilot has local changes to tracked files; aborting:"; git status --short --untracked-files=no; exit 1
fi
target=$(cat /data/params/d/UpdaterTargetBranch 2>/dev/null || true)
target=${target:-$(git rev-parse --abbrev-ref HEAD)}
if [ "$BRANCH" != "$target" ] && [ "$ALLOW_OFF_TARGET" != "1" ]; then
  echo "The comma's updater follows '$target', so it would undo a '$BRANCH' install at the next boot."
  echo "Push the commit to '$target' and install that, or set ALLOW_OFF_TARGET=1 for a deliberate test."; exit 1
fi
before=$(git rev-parse HEAD)
git fetch --depth=1 origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
if [ "$(git rev-parse "origin/$BRANCH")" = "$before" ]; then
  echo "already at $(git log --oneline -1)"; cancel_stale_staged_update
  # the comma's own updater was faster: it kept the old version, but without a matching receipt
  if old=$(git rev-parse -q --verify 'refs/starpilot/previous^{commit}'); then way_back "$old"; fi
  exit 0
fi
git reset -q --hard "origin/$BRANCH"
echo "now at $(git log --oneline -1) (was ${before:0:7})"
if ! PYTHONPATH=/data/openpilot/opendbc_repo:/data/openpilot:/data/openpilot/openpilot \
     timeout 120 /usr/local/venv/bin/python tools/ram_hd_check.py; then
  echo "ram_hd_check failed; going back to ${before:0:7}"
  git reset -q --hard "$before"; cancel_stale_staged_update; exit 1
fi
cancel_stale_staged_update
way_back "$before"
sync
echo "rebooting the comma"
sudo reboot
EOS
