"""CSV from S3 / SFTP / a folder -> Azure SQL MI. Parse in Python, decide in T-SQL (schema.sql).

pip install mssql-python boto3 "paramiko>=3.5,<5"
"""
import csv
import hashlib
import io
import os
import posixpath
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import mssql_python

COLUMNS = ("order_id", "order_amount", "currency_code", "order_status")


@dataclass(frozen=True)
class Feed:
    customer_id: str
    url: str            # s3://bucket/prefix, sftp://user@host/dir, or a local folder
    delimiter: str      # declared per feed, never guessed
    header_map: dict    # file header (lower case) -> canonical column
    encoding: str = "utf-8-sig"


def _utc(epoch_seconds: float) -> datetime:
    t = datetime.fromtimestamp(epoch_seconds, timezone.utc).replace(tzinfo=None)
    return t.replace(microsecond=t.microsecond // 1000 * 1000)   # DATETIME2(3): must compare equal when re-read


def list_files(feed: Feed):
    """Yield (source_path, bytes, modified_utc) for every .csv, oldest first. The ledger decides what is new."""
    u = urlparse(feed.url)
    if u.scheme == "s3":
        import boto3
        s3 = boto3.client("s3")
        prefix = u.path.strip("/") + "/"
        pages = s3.get_paginator("list_objects_v2").paginate(Bucket=u.netloc, Prefix=prefix)
        objects = [o for page in pages for o in page.get("Contents", []) if o["Key"].endswith(".csv")]
        for o in sorted(objects, key=lambda o: (o["LastModified"], o["Key"])):
            body = s3.get_object(Bucket=u.netloc, Key=o["Key"])["Body"].read()
            yield f"s3://{u.netloc}/{o['Key']}", body, _utc(o["LastModified"].timestamp())
    elif u.scheme == "sftp":
        import paramiko
        if not u.hostname:
            raise ValueError(f"no host in SFTP url: {feed.url}")
        with paramiko.SSHClient() as ssh:
            ssh.load_system_host_keys(os.environ.get("SFTP_KNOWN_HOSTS"))  # unknown hosts are refused
            ssh.connect(u.hostname, u.port or 22, u.username,
                        password=os.environ.get("SFTP_PASSWORD"),
                        key_filename=os.environ.get("SFTP_KEY_FILE"),
                        look_for_keys=False, allow_agent=False)  # offer only the declared credential
            with ssh.open_sftp() as sftp:
                entries = [e for e in sftp.listdir_attr(u.path) if e.filename.endswith(".csv")]
                for e in sorted(entries, key=lambda e: (e.st_mtime, e.filename)):
                    path = posixpath.join(u.path, e.filename)
                    with sftp.open(path, "rb") as f:
                        if e.st_mtime is None:          # ordering depends on it: do not guess
                            raise ValueError(f"server sent no modification time for {path}")
                        yield f"sftp://{u.hostname}{path}", f.read(), _utc(e.st_mtime)
    else:
        for p in sorted(Path(feed.url).glob("*.csv"), key=lambda p: (p.stat().st_mtime, p.name)):
            yield str(p.resolve()), p.read_bytes(), _utc(p.stat().st_mtime)


def parse(data: bytes, feed: Feed):
    """Return (rows, rejects). Raise ValueError when the file as a whole cannot be trusted."""
    text = io.StringIO(data.decode(feed.encoding), newline="")    # bad encoding raises: no '?' swapping
    reader = csv.reader(text, delimiter=feed.delimiter, strict=True)
    header = [feed.header_map.get(h.strip().lower(), h.strip().lower()) for h in next(reader, [])]
    missing = [c for c in COLUMNS if c not in header]
    repeated = [c for c in COLUMNS if header.count(c) > 1]
    if missing or repeated:
        raise ValueError(f"header problem: missing={missing} repeated={repeated} got={header}")
    positions = [header.index(c) for c in COLUMNS]

    rows, rejects = [], []
    for fields in reader:
        if not fields:
            continue
        if len(fields) != len(header):       # never let an extra delimiter shift columns
            rejects.append((reader.line_num, "wrong field count", feed.delimiter.join(fields)))
        else:
            rows.append((reader.line_num, *(fields[i] for i in positions)))
    return rows, rejects


def load_file(conn, feed: Feed, source_path: str, data: bytes, modified: datetime) -> str:
    """Load and promote one file. Safe to repeat: a crash anywhere leaves it 'loading' and it is redone."""
    rows, rejects = parse(data, feed)
    digest = hashlib.sha256(data).hexdigest()
    cur = conn.cursor()
    key = (feed.customer_id, source_path, digest)
    where = "customer_id = ? AND source_path = ? AND sha256 = ?"
    found = cur.execute(f"SELECT file_id, status, file_time FROM etl.file_ledger WHERE {where}", key).fetchone()
    if not found:
        cur.execute("INSERT etl.file_ledger (customer_id, source_path, sha256, file_time) VALUES (?, ?, ?, ?)",
                    (*key, modified))
        found = cur.execute(f"SELECT file_id, status, file_time FROM etl.file_ledger WHERE {where}", key).fetchone()
    elif modified > found[2]:     # same content uploaded again: it is now the newest version, apply it again
        cur.execute("UPDATE etl.file_ledger SET status = 'loading', file_time = ? WHERE file_id = ?",
                    (modified, found[0]))
    elif found[1] == "promoted":
        return "skipped"
    file_id = found[0]

    cur.execute("DELETE stg.orders_raw WHERE file_id = ?", (file_id,))   # leftovers of a failed attempt
    cur.execute("DELETE etl.rejects WHERE file_id = ?", (file_id,))
    for line_no, reason, raw in rejects:
        cur.execute("INSERT etl.rejects (file_id, line_no, reason, raw) VALUES (?, ?, ?, ?)",
                    (file_id, line_no, reason, raw))
    if rows:
        cur.bulkcopy("stg.orders_raw", [(file_id, *r) for r in rows])
    cur.execute("EXEC etl.usp_promote_orders @file_id = ?", (file_id,))
    return "promoted"


def run(conn, feed: Feed) -> dict:
    """One bad file is reported and the rest still load."""
    results = {}
    # One loader per customer: a second run would delete this run's staging rows mid-load.
    lock = f"load:{feed.customer_id}"
    conn.cursor().execute("EXEC sp_getapplock @Resource = ?, @LockMode = 'Exclusive', "
                          "@LockOwner = 'Session', @LockTimeout = -1", (lock,))
    try:
        for source_path, data, modified in list_files(feed):
            try:
                results[source_path] = load_file(conn, feed, source_path, data, modified)
            except (ValueError, csv.Error, RuntimeError, mssql_python.Error) as e:   # RuntimeError: bulkcopy
                results[source_path] = f"FAILED: {e}"      # publish this to Event Hubs in production
    finally:
        conn.cursor().execute("EXEC sp_releaseapplock @Resource = ?, @LockOwner = 'Session'", (lock,))
    return results


def connect(connection_string: str):
    # On MI prefer "Authentication=ActiveDirectoryMsi" so there is no SQL password to store.
    return mssql_python.connect(connection_string, autocommit=True)
