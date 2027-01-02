#!/usr/bin/env bash
# Build the example repository from the README.
# Usage: make_demo_repo.sh [new-directory]   (default: /tmp/scarfile-demo, replaced if it exists)
set -euo pipefail

DEFAULT_DIR="/tmp/scarfile-demo"
DEMO_DIR="${1:-$DEFAULT_DIR}"

if [ "$DEMO_DIR" = "$DEFAULT_DIR" ]; then
    rm -rf "$DEMO_DIR"
elif [ -e "$DEMO_DIR" ]; then
    echo "$DEMO_DIR already exists. Pass a directory that doesn't exist yet." >&2
    exit 1
fi
mkdir -p "$DEMO_DIR/auth"
cd "$DEMO_DIR"

git init -q -b main
git config user.name "Alex Rivera"
git config user.email "alex@example.com"

cat <<'EOF' > .gitignore
.scarfile/*.db
.scarfile/*.db-*
EOF

# 1. Initial realistic auth module
cat <<'EOF' > auth/session.py
"""Session token issuance and rotation."""

from __future__ import annotations

import secrets
import threading
import time

_sessions: dict[str, dict[str, object]] = {}
_session_lock = threading.Lock()


def issue_session(user_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Create a new session record for a user."""
    session_id = secrets.token_hex(16)
    record: dict[str, object] = {
        "session_id": session_id,
        "user_id": user_id,
        "token": secrets.token_urlsafe(32),
        "expires_at": time.time() + ttl_seconds,
    }
    _sessions[session_id] = record
    return record


def refresh_session(session_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Rotate the session token and extend expiry."""
    record = _sessions.get(session_id)
    if record is None:
        raise KeyError(f"Unknown session: {session_id}")
    record["token"] = secrets.token_urlsafe(32)
    record["expires_at"] = time.time() + ttl_seconds
    return record


def revoke_session(session_id: str) -> None:
    """Remove an active session from the store."""
    _sessions.pop(session_id, None)
EOF

git add .gitignore auth/session.py
git commit -q -m "feat(auth): add session token manager"

# 2. Race-condition bugfix commit on refresh_session
cat <<'EOF' > auth/session.py
"""Session token issuance and rotation."""

from __future__ import annotations

import secrets
import threading
import time

_sessions: dict[str, dict[str, object]] = {}
_session_lock = threading.Lock()


def issue_session(user_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Create a new session record for a user."""
    session_id = secrets.token_hex(16)
    record: dict[str, object] = {
        "session_id": session_id,
        "user_id": user_id,
        "token": secrets.token_urlsafe(32),
        "expires_at": time.time() + ttl_seconds,
    }
    with _session_lock:
        _sessions[session_id] = record
    return record


def refresh_session(session_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Rotate the session token and extend expiry."""
    with _session_lock:
        record = _sessions.get(session_id)
        if record is None:
            raise KeyError(f"Unknown session: {session_id}")
        record["token"] = secrets.token_urlsafe(32)
        record["expires_at"] = time.time() + ttl_seconds
        return dict(record)


def revoke_session(session_id: str) -> None:
    """Remove an active session from the store."""
    with _session_lock:
        _sessions.pop(session_id, None)
EOF

git add auth/session.py
git commit -q -m "fix(auth): fix race condition in refresh_session during concurrent token refresh"

# 3. Optimistic refactor that drops the lock on refresh_session, then gets reverted
cat <<'EOF' > auth/session.py
"""Session token issuance and rotation."""

from __future__ import annotations

import secrets
import threading
import time

_sessions: dict[str, dict[str, object]] = {}
_session_lock = threading.Lock()


def issue_session(user_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Create a new session record for a user."""
    session_id = secrets.token_hex(16)
    record: dict[str, object] = {
        "session_id": session_id,
        "user_id": user_id,
        "token": secrets.token_urlsafe(32),
        "expires_at": time.time() + ttl_seconds,
    }
    with _session_lock:
        _sessions[session_id] = record
    return record


def refresh_session(session_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
    """Rotate the session token and extend expiry."""
    record = _sessions.get(session_id)
    if record is None:
        raise KeyError(f"Unknown session: {session_id}")
    with _session_lock:
        record["token"] = secrets.token_urlsafe(32)
        record["expires_at"] = time.time() + ttl_seconds
        return dict(record)


def revoke_session(session_id: str) -> None:
    """Remove an active session from the store."""
    with _session_lock:
        _sessions.pop(session_id, None)
EOF

git add auth/session.py
git commit -q -m "perf(auth): check session map before acquiring lock in refresh_session"

# 4. Revert commit restoring full locking in refresh_session
git revert --no-edit HEAD >/dev/null

# 5. Add a git-tracked pinned rule for refresh_session. `scarfile pin` would give it a random ID,
#    so the file is written by hand, with the ID from the README
mkdir -p .scarfile
cat <<'EOF' > .scarfile/rules.json
[
  {
    "id": "aa2b44bda41c",
    "symbol_id": "auth/session.py::refresh_session",
    "file_path": "auth/session.py",
    "rule": "Hold _session_lock across lookup and token rotation; unlocked pre-check caused prod 401s",
    "created_at": "2026-01-15T12:00:00+00:00"
  }
]
EOF

git add .scarfile/rules.json
git commit -q -m "chore(scarfile): pin lock invariant for refresh_session"

# 6. A rate limiter in Go. Allow is a method on a pointer type, and forgets the lock that Forget takes
mkdir limiter
cat <<'EOF' > limiter/limiter.go
// Package limiter limits how often each client can call the API.
package limiter

import (
	"sync"
	"time"
)

type bucket struct {
	tokens float64
	last   time.Time
}

// Limiter gives each client a bucket of tokens that fills up again over time.
type Limiter struct {
	mu      sync.Mutex
	rate    float64
	burst   float64
	buckets map[string]*bucket
}

// New returns a Limiter that adds rate tokens per second, up to burst.
func New(rate, burst float64) *Limiter {
	return &Limiter{rate: rate, burst: burst, buckets: map[string]*bucket{}}
}

// Allow takes a token from the client's bucket, or returns false if there is none left.
func (l *Limiter) Allow(client string) bool {
	now := time.Now()
	b, ok := l.buckets[client]
	if !ok {
		b = &bucket{tokens: l.burst, last: now}
		l.buckets[client] = b
	}
	b.tokens += now.Sub(b.last).Seconds() * l.rate
	b.last = now
	if b.tokens < 1 {
		return false
	}
	b.tokens--
	return true
}

// Forget drops the bucket of a client.
func (l *Limiter) Forget(client string) {
	l.mu.Lock()
	defer l.mu.Unlock()
	delete(l.buckets, client)
}
EOF

git add limiter/limiter.go
git commit -q -m "feat(limiter): limit requests per client"

# 7. Race-condition bugfix commit on Limiter.Allow
git apply --index <<'EOF'
--- a/limiter/limiter.go
+++ b/limiter/limiter.go
@@ -28,5 +28,7 @@
 // Allow takes a token from the client's bucket, or returns false if there is none left.
 func (l *Limiter) Allow(client string) bool {
+	l.mu.Lock()
+	defer l.mu.Unlock()
 	now := time.Now()
 	b, ok := l.buckets[client]
 	if !ok {
EOF
git commit -q -m "fix(limiter): fix data race in Limiter.Allow when two requests share a bucket"

# 8. A second bugfix in the same method, so `scarfile top` has a place that broke twice
git apply --index <<'EOF'
--- a/limiter/limiter.go
+++ b/limiter/limiter.go
@@ -36,7 +36,7 @@
 		b = &bucket{tokens: l.burst, last: now}
 		l.buckets[client] = b
 	}
-	b.tokens += now.Sub(b.last).Seconds() * l.rate
+	b.tokens = min(l.burst, b.tokens+now.Sub(b.last).Seconds()*l.rate)
 	b.last = now
 	if b.tokens < 1 {
 		return false
EOF
git commit -q -m "fix(limiter): stop Limiter.Allow from saving up more tokens than burst"

echo "Created demo repo at $DEMO_DIR"
