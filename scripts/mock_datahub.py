"""
Minimal DataHub GraphQL mock for local validation.

Implements only what the tagger uses:
  - scrollAcrossEntities (list datasets)
  - addTag (mutation)

Datasets are kept in memory. seed_datasets() populates a mix of
orphans and owned datasets so we can validate both branches.

Run:
    python scripts/mock_datahub.py
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

DATASETS = {}


def seed_datasets():
    # 5 orphans
    for i in range(1, 6):
        urn = f"urn:li:dataset:(urn:li:dataPlatform:mock,sales_{i},PROD)"
        DATASETS[urn] = {
            "urn": urn,
            "name": f"sales_{i}",
            "ownership": None,
            "tags": {"tags": []},
        }
    # 3 with owners
    for i in range(1, 4):
        urn = f"urn:li:dataset:(urn:li:dataPlatform:mock,marketing_{i},PROD)"
        DATASETS[urn] = {
            "urn": urn,
            "name": f"marketing_{i}",
            "ownership": {
                "owners": [{"owner": {"urn": "urn:li:corpuser:alice"}}]
            },
            "tags": {"tags": []},
        }


def handle_scroll(variables):
    count = variables.get("count", 100)
    items = [{"entity": d} for d in DATASETS.values()]
    return {
        "data": {
            "scrollAcrossEntities": {
                "nextScrollId": None,  # one page is enough for mock
                "count": len(items),
                "searchResults": items[:count],
            }
        }
    }


def handle_add_tag(variables):
    tag_urn = variables["input"]["tagUrn"]
    resource_urn = variables["input"]["resourceUrn"]
    ds = DATASETS.get(resource_urn)
    if ds:
        existing = {t["tag"]["urn"] for t in ds["tags"]["tags"]}
        if tag_urn not in existing:
            ds["tags"]["tags"].append({"tag": {"urn": tag_urn}})
    return {"data": {"addTag": True}}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        query = body.get("query", "")
        variables = body.get("variables", {})

        if "scrollAcrossEntities" in query:
            response = handle_scroll(variables)
        elif "addTag" in query:
            response = handle_add_tag(variables)
        else:
            response = {"errors": [{"message": "unsupported query"}]}

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(response).encode())

    def log_message(self, fmt, *args):
        print(f"  -> {self.command} {self.path}")


if __name__ == "__main__":
    seed_datasets()
    n_orphans = sum(1 for d in DATASETS.values() if not d.get("ownership"))
    print(f"Mock DataHub on http://localhost:8080  ({len(DATASETS)} datasets, {n_orphans} orphans)")
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
