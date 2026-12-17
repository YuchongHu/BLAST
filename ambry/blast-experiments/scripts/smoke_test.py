#!/usr/bin/env python3
"""Perform one Ambry POST and GET against a selected Frontend."""

import argparse
import hashlib
import http.client


parser = argparse.ArgumentParser()
parser.add_argument("--host", required=True)
parser.add_argument("--port", type=int, default=1274)
parser.add_argument("--bytes", type=int, default=4 * 1024 * 1024)
args = parser.parse_args()

payload = bytes((index * 31 + 17) & 0xFF for index in range(args.bytes))
headers = {
    "x-ambry-blob-size": str(len(payload)), "x-ambry-service-id": "blast-smoke",
    "x-ambry-owner-id": "blast-experiment", "x-ambry-content-type": "application/octet-stream",
    "x-ambry-private": "false", "Content-Length": str(len(payload)),
    "x-ambry-partition-mapping-key": "blast-smoke-fixed-key",
}
connection = http.client.HTTPConnection(args.host, args.port, timeout=60)
connection.request("POST", "/", body=payload, headers=headers)
response = connection.getresponse()
response.read()
if response.status != 201:
  raise SystemExit(f"POST failed: HTTP {response.status}")
blob_id = response.getheader("Location")
if not blob_id:
  raise SystemExit("POST returned no Location Blob ID")
connection.close()

connection = http.client.HTTPConnection(args.host, args.port, timeout=60)
connection.request("GET", "/" + blob_id.lstrip("/"))
response = connection.getresponse()
downloaded = response.read()
connection.close()
if response.status != 200 or downloaded != payload:
  raise SystemExit(f"GET verification failed: HTTP {response.status}")
print({"status": "PASS", "blobId": blob_id, "bytes": len(payload),
       "sha256": hashlib.sha256(payload).hexdigest()})
