"""AWS side of Agent Time Machine: an indexer Lambda and a read/write HTTP API Lambda.

Storage layout:

* S3 ``bundles/<projectId>/<runId>.json`` - an uploaded run (steps point to blobs)
* S3 ``blobs/<sha256>.json``               - scrubbed payloads, stored once (content-addressed)
* DynamoDB ``atm-main``:
    - Run:  PK ``PROJECT#<projectId>``  SK ``RUN#<createdAt>#<runId>``  (GSI1: ``RUN#<runId>`` / ``META``)
    - Step: PK ``RUN#<runId>``          SK ``STEP#<0004>``
"""
