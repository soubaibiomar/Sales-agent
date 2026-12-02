"""
Stage 11: real Redis and MinIO integration against the isolated TEST stack.
Redis (raw RESP, no client library needed): AUTH, refusal without a password, SET with TTL,
GET, namespaced keys, DEL. MinIO (boto3, S3 API): bucket create, private by default,
object put/get round-trip with SHA-256, presigned URL expiry bound, delete.
"""
import hashlib
import os
import socket
import uuid

from common import BLOCKED, FAIL, PASS, out


def resp(*parts):
    return b"".join([f"*{len(parts)}\r\n".encode()] + [f"${len(p)}\r\n".encode() + p + b"\r\n" for p in
                                                       (x if isinstance(x, bytes) else str(x).encode() for x in parts)])


def redis_call(sock, *parts):
    sock.sendall(resp(*parts))
    data = b""
    while not data.endswith(b"\r\n") or (data.startswith(b"$") and data.count(b"\r\n") < 2 and not data.startswith(b"$-1")):
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


def redis_checks(port, password):
    ok = []
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        ok.append(("refuses commands without AUTH", b"NOAUTH" in redis_call(s, "PING")))
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        ok.append(("AUTH accepted", redis_call(s, "AUTH", password).startswith(b"+OK")))
        key = f"selia:test:tenant_probe:{uuid.uuid4().hex}"
        ok.append(("SET with TTL", redis_call(s, "SET", key, "v1", "EX", "30").startswith(b"+OK")))
        ok.append(("GET round-trip", b"v1" in redis_call(s, "GET", key)))
        ttl = redis_call(s, "TTL", key)
        ok.append(("TTL bounded (ephemeral, never a ledger)", ttl.startswith(b":") and 0 < int(ttl[1:].strip()) <= 30))
        ok.append(("DEL", redis_call(s, "DEL", key).startswith(b":1")))
        ok.append(("key gone", redis_call(s, "GET", key).startswith(b"$-1")))
    return ok


def minio_checks(port, access, secret):
    import boto3
    from botocore.client import Config
    from botocore.exceptions import ClientError
    s3 = boto3.client("s3", endpoint_url=f"http://127.0.0.1:{port}", aws_access_key_id=access,
                      aws_secret_access_key=secret, region_name="us-east-1",
                      config=Config(signature_version="s3v4", connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}))
    bucket = f"selia-probe-{uuid.uuid4().hex[:10]}"
    body = os.urandom(256 * 1024)
    ok = []
    s3.create_bucket(Bucket=bucket)
    try:
        ok.append(("bucket created", True))
        try:
            s3.get_bucket_policy(Bucket=bucket)
            ok.append(("bucket private by default (no policy)", False))
        except ClientError:
            ok.append(("bucket private by default (no policy)", True))
        s3.put_object(Bucket=bucket, Key="tenant-a/doc.bin", Body=body, ServerSideEncryption=None) if False else \
            s3.put_object(Bucket=bucket, Key="tenant-a/doc.bin", Body=body)
        got = s3.get_object(Bucket=bucket, Key="tenant-a/doc.bin")["Body"].read()
        ok.append(("object round-trip (SHA-256 match)", hashlib.sha256(got).digest() == hashlib.sha256(body).digest()))
        listed = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix="tenant-b/").get("Contents", [])]
        ok.append(("tenant prefix listing is scoped", listed == []))
        url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": "tenant-a/doc.bin"}, ExpiresIn=300)
        ok.append(("presigned URL carries a 300 s expiry", "X-Amz-Expires=300" in url))
        s3.delete_object(Bucket=bucket, Key="tenant-a/doc.bin")
        ok.append(("object deleted", "Contents" not in s3.list_objects_v2(Bucket=bucket)))
    finally:
        for o in s3.list_objects_v2(Bucket=bucket).get("Contents", []):
            s3.delete_object(Bucket=bucket, Key=o["Key"])
        s3.delete_bucket(Bucket=bucket)
    return ok


def main() -> int:
    e = os.environ
    try:
        results = redis_checks(int(e["SELIA_TEST_REDIS_PORT"]), e["SELIA_TEST_REDIS_PASSWORD"])
    except OSError as exc:
        out(f"BLOCKED: test Redis unreachable: {exc}")
        return BLOCKED
    try:
        results += minio_checks(e["SELIA_TEST_S3_PORT"], e["SELIA_TEST_S3_ACCESS_KEY"], e["SELIA_TEST_S3_SECRET_KEY"])
    except ImportError:
        out("BLOCKED: boto3 is not installed in the project virtualenv")
        return BLOCKED
    except Exception as exc:  # noqa: BLE001
        out(f"FAIL: MinIO probe error: {type(exc).__name__}: {exc}")
        return FAIL
    for name, ok in results:
        out(f"  [{'OK ' if ok else 'BAD'}] {name}")
    return PASS if all(ok for _, ok in results) else FAIL


if __name__ == "__main__":
    raise SystemExit(main())
