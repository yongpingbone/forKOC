"""Persistent access metadata only. KOC case data remains in memory."""
import os, sqlite3, hashlib, secrets, time, re
from pathlib import Path
from contextlib import contextmanager

TTL = 24 * 3600
TOKEN_RE = re.compile(r'[A-Za-z0-9_-]{43}')
UID_RE = re.compile(r'U[0-9a-fA-F]{32}')
DB_PATH = Path(os.getenv('LINE_ADMIN_ACCESS_DB', str(Path(__file__).resolve().parent / 'data' / 'admin-access.sqlite3')))

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

@contextmanager
def db():
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(DB_PATH, os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    os.chmod(DB_PATH, 0o600)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute('CREATE TABLE IF NOT EXISTS members (id TEXT PRIMARY KEY, label TEXT NOT NULL, added INTEGER NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS invitations (id TEXT PRIMARY KEY, label TEXT NOT NULL, expires INTEGER NOT NULL)')
        c.commit()
        with c:
            yield c
    finally:
        c.close()

def member(uid):
    if not UID_RE.fullmatch(uid):
        return False
    with db() as c:
        return c.execute('SELECT 1 FROM members WHERE id=?', (digest(uid),)).fetchone() is not None

def create_invite(label):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM invitations WHERE expires<=?', (now,))
        if c.execute('SELECT COUNT(*) FROM invitations').fetchone()[0] >= 100:
            raise ValueError('未使用的邀請過多，請先撤銷舊邀請')
        c.execute('INSERT INTO invitations VALUES (?,?,?)', (digest(token), label, now+TTL))
    return token, now+TTL

def invitation_id(token):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        return None
    key = digest(token)
    with db() as c:
        row = c.execute('SELECT 1 FROM invitations WHERE id=? AND expires>?', (key, int(time.time()))).fetchone()
        return key if row else None

def redeem(key, uid):
    """Check and consume the invitation atomically; no privilege escalation."""
    if not UID_RE.fullmatch(uid):
        return False
    now = int(time.time())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT label FROM invitations WHERE id=? AND expires>?', (key, now)).fetchone()
        if not row:
            return False
        if c.execute('SELECT 1 FROM members WHERE id=?', (digest(uid),)).fetchone():
            return False
        c.execute('INSERT INTO members VALUES (?,?,?)', (digest(uid), row['label'], now))
        c.execute('DELETE FROM invitations WHERE id=?', (key,))
        return True

def overview():
    with db() as c:
        c.execute('DELETE FROM invitations WHERE expires<=?', (int(time.time()),))
        return {
            'members': [dict(r) for r in c.execute('SELECT * FROM members ORDER BY added DESC')],
            'invitations': [dict(r) for r in c.execute('SELECT * FROM invitations ORDER BY expires DESC')],
        }

def remove_member(key):
    with db() as c:
        return c.execute('DELETE FROM members WHERE id=?', (key,)).rowcount == 1

def cancel_invite(key):
    with db() as c:
        return c.execute('DELETE FROM invitations WHERE id=?', (key,)).rowcount == 1
