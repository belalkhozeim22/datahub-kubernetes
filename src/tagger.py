#!/usr/bin/env python3
"""
DataHub Orphan Tagger.

Scans DataHub for datasets without owners and tags them with 'needs-owner'.
Runs as a Kubernetes CronJob.

Config via env vars - see README.
"""

import logging
import os
import sys
import time
from typing import Iterator

import requests


# config from env
GMS_URL = os.environ.get("DATAHUB_GMS_URL", "").rstrip("/")
TOKEN = os.environ.get("DATAHUB_TOKEN", "")
APPLY = os.environ.get("APPLY", "").lower() == "true"
TAG_NAME = os.environ.get("TAG_NAME", "needs-owner")
BATCH_SIZE = int(os.environ.get("BATCH_SIZE", "100"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

TAG_URN = f"urn:li:tag:{TAG_NAME}"

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("tagger")


SCROLL_QUERY = """
query scrollDatasets($scrollId: String, $count: Int!) {
  scrollAcrossEntities(input: {
    types: [DATASET],
    query: "*",
    count: $count,
    scrollId: $scrollId
  }) {
    nextScrollId
    count
    searchResults {
      entity {
        urn
        ... on Dataset {
          name
          ownership {
            owners {
              owner {
                ... on CorpUser { urn }
                ... on CorpGroup { urn }
              }
            }
          }
          tags {
            tags {
              tag { urn }
            }
          }
        }
      }
    }
  }
}
"""

ADD_TAG_MUTATION = """
mutation addTag($input: TagAssociationInput!) {
  addTag(input: $input)
}
"""


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    if TOKEN:
        s.headers["Authorization"] = f"Bearer {TOKEN}"
    return s


def graphql(session, query, variables=None, max_retries=3):
    """POST a GraphQL query with simple retry on transient errors."""
    url = f"{GMS_URL}/api/graphql"
    payload = {"query": query, "variables": variables or {}}

    for attempt in range(1, max_retries + 1):
        try:
            r = session.post(url, json=payload, timeout=30)
            r.raise_for_status()
            data = r.json()
            if "errors" in data:
                # GraphQL-level error -> probably a query bug, don't retry
                raise RuntimeError(f"GraphQL errors: {data['errors']}")
            return data["data"]
        except (requests.ConnectionError, requests.Timeout) as e:
            if attempt == max_retries:
                raise
            backoff = 2 ** attempt
            log.warning("Transient error (%s), retrying in %ds", e, backoff)
            time.sleep(backoff)


def scroll_datasets(session) -> Iterator[dict]:
    """Yield datasets one by one, handling pagination internally."""
    scroll_id = None
    while True:
        data = graphql(session, SCROLL_QUERY, {
            "scrollId": scroll_id,
            "count": BATCH_SIZE,
        })
        result = data["scrollAcrossEntities"]
        for hit in result["searchResults"]:
            yield hit["entity"]

        scroll_id = result.get("nextScrollId")
        # done when there's no more scrollId or page wasn't full
        if not scroll_id or result["count"] < BATCH_SIZE:
            return


def is_orphan(dataset) -> bool:
    ownership = dataset.get("ownership") or {}
    owners = ownership.get("owners") or []
    return len(owners) == 0


def already_tagged(dataset, tag_urn) -> bool:
    """Idempotency check - did we (or anyone) already apply this tag?"""
    tags_block = dataset.get("tags") or {}
    tags = tags_block.get("tags") or []
    return any(t["tag"]["urn"] == tag_urn for t in tags)


def add_tag(session, dataset_urn):
    graphql(session, ADD_TAG_MUTATION, {
        "input": {
            "tagUrn": TAG_URN,
            "resourceUrn": dataset_urn,
        }
    })


def main():
    if not GMS_URL:
        log.error("DATAHUB_GMS_URL is required")
        return 2

    mode = "APPLY" if APPLY else "DRY-RUN"
    log.info("Starting tagger. mode=%s tag=%s gms=%s", mode, TAG_URN, GMS_URL)

    session = make_session()

    stats = {
        "scanned": 0,
        "orphans": 0,
        "already_tagged": 0,
        "tagged": 0,
        "errors": 0,
    }

    for dataset in scroll_datasets(session):
        stats["scanned"] += 1
        urn = dataset["urn"]

        if not is_orphan(dataset):
            continue

        stats["orphans"] += 1

        if already_tagged(dataset, TAG_URN):
            stats["already_tagged"] += 1
            log.debug("already tagged: %s", urn)
            continue

        if not APPLY:
            log.info("[DRY-RUN] would tag: %s", urn)
            continue

        try:
            add_tag(session, urn)
            stats["tagged"] += 1
            log.info("tagged: %s", urn)
        except Exception as e:
            stats["errors"] += 1
            log.error("failed to tag %s: %s", urn, e)

    log.info(
        "Done. scanned=%d orphans=%d already_tagged=%d tagged=%d errors=%d",
        stats["scanned"], stats["orphans"], stats["already_tagged"],
        stats["tagged"], stats["errors"],
    )

    return 1 if stats["errors"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
