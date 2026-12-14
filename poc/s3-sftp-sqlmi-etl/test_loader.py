"""End-to-end tests against SQL Server LocalDB, a mocked S3 and a real local SFTP server.

pip install -r requirements.txt
Windows only (LocalDB). Creates the database etl_test and leaves it in place.
"""
import asyncio
import os
import re
import subprocess
import threading
from pathlib import Path

import asyncssh
import boto3
import pytest
from moto import mock_aws

import loader

HEAD = "ord_no|amt|curr|status_desc\n"
MAP = {"ord_no": "order_id", "amt": "order_amount", "curr": "currency_code", "status_desc": "order_status"}


def server():
    subprocess.run(["sqllocaldb", "start", "MSSQLLocalDB"], check=True, capture_output=True)
    info = subprocess.check_output(["sqllocaldb", "info", "MSSQLLocalDB"], text=True)
    pipe = re.search(r"(np:\S+)", info)
    assert pipe, f"LocalDB gave no pipe name:\n{info}"
    return f"SERVER={pipe.group(1)};Trusted_Connection=yes;Encrypt=no;"


@pytest.fixture
def db():
    base = server()
    master = loader.connect(base + "DATABASE=master;")
    master.cursor().execute("IF DB_ID('etl_test') IS NULL CREATE DATABASE etl_test")
    conn = loader.connect(base + "DATABASE=etl_test;")
    cur = conn.cursor()
    for batch in re.split(r"^GO\s*$", Path(__file__).with_name("schema.sql").read_text(), flags=re.M):
        if batch.strip():
            cur.execute(batch)
    for table in ("etl.file_ledger", "etl.rejects", "stg.orders_raw", "dbo.orders_final"):
        cur.execute(f"DELETE {table}")      # test database only
    yield conn
    conn.close()


def query(conn, sql):
    return [tuple(r) for r in conn.cursor().execute(sql).fetchall()]


def final(conn):
    rows = query(conn, "SELECT order_id, order_amount, order_status FROM dbo.orders_final ORDER BY order_id")
    return [(i, None if a is None else str(a), s) for i, a, s in rows]


def feed(folder, delimiter="|"):
    return loader.Feed("CUST_A", str(folder), delimiter, MAP)


def test_bad_rows_are_rejected_and_the_last_duplicate_wins(db, tmp_path):
    (tmp_path / "1.csv").write_text(
        HEAD + "1|10.50|usd|NEW\n1|11.00|usd|PAID\n|9.00|eur|NOID\n2|abc|eur|NEW\n3|5|usd|NEW|EXTRA\n9|1|ABCDEFGHIJK|NEW\n")
    loader.run(db, feed(tmp_path))
    assert final(db) == [("1", "11.00", "PAID")]
    reasons = query(db, "SELECT line_no, reason FROM etl.rejects ORDER BY line_no")
    assert reasons == [(4, "blank order_id"), (5, "bad order_amount"), (6, "wrong field count"), (7, "currency_code too long")]


def test_bad_value_does_not_erase_a_good_one(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "2|20.00|eur|NEW\n")
    loader.run(db, feed(tmp_path))
    (tmp_path / "2.csv").write_text(HEAD + "2|N/A|eur|PAID\n")
    loader.run(db, feed(tmp_path))
    assert final(db) == [("2", "20.00", "NEW")]


def test_missing_column_fails_the_file_but_not_the_others(db, tmp_path):
    (tmp_path / "bad.csv").write_text("ord_no|amt|status_desc\n5|50|NEW\n")
    (tmp_path / "good.csv").write_text(HEAD + "6|60|usd|NEW\n")
    results = sorted(loader.run(db, feed(tmp_path)).values())
    assert results[0].startswith("FAILED: header problem") and results[1] == "promoted"
    assert final(db) == [("6", "60.00", "NEW")]


def test_two_headers_for_one_column_fail_the_file(db, tmp_path):
    (tmp_path / "1.csv").write_text("ord_no|order_id|amt|curr|status_desc\n1|2|5|usd|NEW\n")
    assert next(iter(loader.run(db, feed(tmp_path)).values())).startswith("FAILED: header problem")
    assert final(db) == []


def test_no_application_lock_is_left_behind(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "1|1|usd|NEW\n")
    loader.run(db, feed(tmp_path))
    other = loader.connect(server() + "DATABASE=etl_test;")
    assert query(other, "SELECT COUNT(*) FROM sys.dm_tran_locks WHERE resource_type = 'APPLICATION' "
                        "AND resource_database_id = DB_ID()") == [(0,)]


def test_crash_before_promote_is_recovered_on_rerun(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "3|30|inr|NEW\n")
    db.cursor().execute("EXEC sp_rename 'etl.usp_promote_orders', 'usp_hidden'")
    try:
        assert next(iter(loader.run(db, feed(tmp_path)).values())).startswith("FAILED")
    finally:
        db.cursor().execute("EXEC sp_rename 'etl.usp_hidden', 'usp_promote_orders'")
    assert final(db) == []
    assert list(loader.run(db, feed(tmp_path)).values()) == ["promoted"]
    assert list(loader.run(db, feed(tmp_path)).values()) == ["skipped"]
    assert final(db) == [("3", "30.00", "NEW")]
    assert query(db, "SELECT COUNT(*) FROM stg.orders_raw") == [(0,)]


def test_late_file_with_an_old_timestamp_still_loads(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "1|1|usd|NEW\n")
    loader.run(db, feed(tmp_path))
    late = tmp_path / "late.csv"
    late.write_text(HEAD + "4|40|usd|NEW\n")
    os.utime(late, (1_000_000, 1_000_000))
    loader.run(db, feed(tmp_path))
    assert [r[0] for r in final(db)] == ["1", "4"]


def test_second_loader_for_a_customer_waits(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "1|1|usd|NEW\n")
    holder = loader.connect(server() + "DATABASE=etl_test;")
    holder.cursor().execute("EXEC sp_getapplock @Resource = 'load:CUST_A', @LockMode = 'Shared', "   # only an exclusive loader waits on this
                            "@LockOwner = 'Session'")
    other = loader.connect(server() + "DATABASE=etl_test;")
    worker = threading.Thread(target=loader.run, args=(other, feed(tmp_path)))
    worker.start()
    worker.join(3)
    assert worker.is_alive() and final(db) == []
    holder.close()
    worker.join(20)
    assert final(db) == [("1", "1.00", "NEW")]


def test_blank_values_do_not_erase_good_ones(db, tmp_path):
    (tmp_path / "1.csv").write_text(HEAD + "2|20.00|eur|NEW\n")
    loader.run(db, feed(tmp_path))
    (tmp_path / "2.csv").write_text(HEAD + "2|||PAID\n")
    loader.run(db, feed(tmp_path))
    assert final(db) == [("2", "20.00", "PAID")]
    assert query(db, "SELECT currency_code FROM dbo.orders_final") == [("EUR",)]


def test_an_older_file_retried_later_does_not_overwrite_a_newer_one(db, tmp_path):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    old.write_text(HEAD + "1|1|usd|OLD\n2|2|usd|ONLY_IN_OLD\n")
    new.write_text(HEAD + "1|9|usd|NEWEST\n")
    os.utime(old, (1_000_000, 1_000_000))
    old.rename(tmp_path / "old.hold")                 # first run: the old file failed to arrive
    loader.run(db, feed(tmp_path))
    (tmp_path / "old.hold").rename(old)
    loader.run(db, feed(tmp_path))
    assert final(db) == [("1", "9.00", "NEWEST"), ("2", "2.00", "ONLY_IN_OLD")]


def test_s3(db, monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="feeds")
        s3.put_object(Bucket="feeds", Key="cust_a/1.csv", Body=(HEAD + "7|7|usd|NEW\n").encode())
        assert list(loader.run(db, loader.Feed("CUST_A", "s3://feeds/cust_a", "|", MAP)).values()) == ["promoted"]
    assert final(db) == [("7", "7.00", "NEW")]


def test_sftp_with_quoted_tilde_field(db, tmp_path, monkeypatch):
    root = tmp_path / "sftp"
    (root / "out").mkdir(parents=True)
    (root / "out" / "1.csv").write_text('ord_no~amt~curr~status_desc\n8~8~inr~"NEW~HOLD"\n')
    host_key = asyncssh.generate_private_key("ssh-ed25519")

    class Auth(asyncssh.SSHServer):
        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            return password == "test-only"

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    start = asyncssh.listen(
        "127.0.0.1", 0, server_factory=Auth, server_host_keys=[host_key],
        sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(root).encode()))
    async def listen():
        return await start

    srv = asyncio.run_coroutine_threadsafe(listen(), loop).result(10)
    port = srv.sockets[0].getsockname()[1]
    known = tmp_path / "known_hosts"
    known.write_text(f"[127.0.0.1]:{port} " + host_key.export_public_key().decode())
    monkeypatch.setenv("SFTP_KNOWN_HOSTS", str(known))
    monkeypatch.setenv("SFTP_PASSWORD", "test-only")
    try:
        f = loader.Feed("CUST_A", f"sftp://tester@127.0.0.1:{port}/out", "~", MAP)
        assert list(loader.run(db, f).values()) == ["promoted"]
    finally:
        loop.call_soon_threadsafe(srv.close)      # asyncio objects belong to the loop thread
        loop.call_soon_threadsafe(loop.stop)
    assert final(db) == [("8", "8.00", "NEW~HOLD")]


def put(path, body, mtime):
    path.write_text(HEAD + body)
    os.utime(path, (mtime, mtime))


def test_a_partner_putting_the_old_content_back_is_applied(db, tmp_path):
    for body, mtime in (("1|1|usd|A\n", 1_000_000), ("1|2|usd|B\n", 2_000_000), ("1|1|usd|A\n", 3_000_000)):
        put(tmp_path / "feed.csv", body, mtime)
        loader.run(db, feed(tmp_path))
    assert final(db) == [("1", "1.00", "A")]


def test_an_identical_re_upload_is_newer_than_a_file_arriving_with_it(db, tmp_path):
    put(tmp_path / "a.csv", "1|1|usd|A\n", 1_000_000)
    loader.run(db, feed(tmp_path))
    put(tmp_path / "a.csv", "1|1|usd|A\n", 3_000_000)
    put(tmp_path / "b.csv", "1|2|usd|B\n", 2_000_000)
    loader.run(db, feed(tmp_path))
    assert final(db) == [("1", "1.00", "A")]
    assert list(loader.run(db, feed(tmp_path)).values()) == ["skipped", "skipped"]
