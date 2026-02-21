#!/usr/bin/env python3
"""
Check Ann Arbor street-tree source for updates, rebuild local artifacts, and optionally deploy.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


DATASET_PORTAL_URL = "https://data.a2gov.org/city-of-ann-arbor/street-trees"
PACKAGE_SHOW_URL = "https://ckan.a2gov.org/api/3/action/package_show?id=653f6c44-95a6-4ca7-a4dc-a88cbe1025a3"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def fetch_package_metadata(timeout: int = 30) -> dict[str, Any]:
    req = urllib.request.Request(
        PACKAGE_SHOW_URL,
        headers={
            "User-Agent": "ann-arbor-tree-automation/1.0",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to fetch CKAN package metadata: {exc}") from exc

    if not payload.get("success"):
        raise RuntimeError("CKAN API returned success=false")

    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("CKAN API result is missing")

    return result


def resource_type_from_url(url: str) -> str | None:
    lower = url.lower()
    if lower.endswith("aa_trees.json"):
        return "json"
    if lower.endswith("aa_trees.zip"):
        return "zip"
    if lower.endswith("aa_trees.kmz"):
        return "kmz"
    return None


def select_resources(package: dict[str, Any]) -> dict[str, dict[str, Any]]:
    selected: dict[str, dict[str, Any]] = {}
    for res in package.get("resources", []):
        if not isinstance(res, dict):
            continue
        url = str(res.get("url") or "").strip()
        rtype = resource_type_from_url(url)
        if not rtype:
            continue
        selected[rtype] = res

    missing = {"json", "zip", "kmz"} - set(selected)
    if missing:
        raise RuntimeError(f"Missing expected resources from CKAN metadata: {sorted(missing)}")

    return selected


def build_fingerprint_payload(package: dict[str, Any], resources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    items = []
    for rtype in sorted(resources):
        res = resources[rtype]
        items.append(
            {
                "type": rtype,
                "id": res.get("id"),
                "url": res.get("url"),
                "size": res.get("size"),
                "hash": res.get("hash"),
                "last_modified": res.get("last_modified"),
                "created": res.get("created"),
                "metadata_modified": res.get("metadata_modified"),
            }
        )

    return {
        "dataset_portal_url": DATASET_PORTAL_URL,
        "package_id": package.get("id"),
        "package_name": package.get("name"),
        "package_metadata_modified": package.get("metadata_modified"),
        "resources": items,
    }


def compute_fingerprint(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(raw)


def download_file(url: str, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".tmp")

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ann-arbor-tree-automation/1.0",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        content = resp.read()
    tmp.write_bytes(content)
    tmp.replace(output_path)


def normalize_street(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).lower()


def build_insight(raw_json_path: Path) -> dict[str, Any]:
    obj = json.loads(raw_json_path.read_text())
    rows = obj["features"]

    genus: collections.Counter[str] = collections.Counter()
    dbh_total: collections.Counter[str] = collections.Counter()
    dbh_genus: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    street_total: collections.Counter[str] = collections.Counter()
    street_vacant: collections.Counter[str] = collections.Counter()
    street_name_by_norm: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)

    for row in rows:
        attr = row["attributes"]
        g = (attr.get("COMMONGENUS") or "").strip() or "Unknown"
        d = (attr.get("DBH") or "").strip() or "Unknown"
        s = (attr.get("STREET") or "").strip()

        genus[g] += 1
        dbh_total[d] += 1
        dbh_genus[d][g] += 1

        if s:
            norm = normalize_street(s)
            street_total[norm] += 1
            street_name_by_norm[norm][s] += 1
            if g == "Vacant":
                street_vacant[norm] += 1

    name_by_norm = {k: v.most_common(1)[0][0] for k, v in street_name_by_norm.items()}

    total_sites = len(rows)
    vacant_sites = genus["Vacant"]
    live_trees = total_sites - vacant_sites

    ordered_dbh = ["0 - 5", "6 - 10", "11 - 15", "16 - 20", "21 - 25", "26 - 30", "31 - 35", "GT35", "N/A"]
    dbh_trend = []
    for dbh_bin in ordered_dbh:
        total = dbh_total.get(dbh_bin, 0)
        if not total:
            continue
        vac = dbh_genus[dbh_bin]["Vacant"]
        live_bin = total - vac
        maple = dbh_genus[dbh_bin]["Maple"]
        dbh_trend.append(
            {
                "bin": dbh_bin,
                "total": total,
                "vacant": vac,
                "vacantShare": vac / total,
                "maple": maple,
                "mapleLiveShare": (maple / live_bin) if live_bin else 0.0,
            }
        )

    top_genera = [
        {
            "name": name,
            "count": count,
            "share": count / total_sites,
        }
        for name, count in genus.most_common(12)
    ]

    street_records = []
    for norm_name, total in street_total.items():
        vac = street_vacant[norm_name]
        if vac <= 0:
            continue
        street_records.append(
            {
                "street": name_by_norm[norm_name],
                "total": total,
                "vacant": vac,
                "vacancyRate": vac / total,
            }
        )

    corridor_vacancies = [r for r in street_records if r["total"] >= 100]
    corridor_vacancies.sort(key=lambda x: x["vacant"], reverse=True)
    corridor_vacancies = corridor_vacancies[:12]

    hotspot_rates = [r for r in street_records if r["total"] >= 40]
    hotspot_rates.sort(key=lambda x: x["vacancyRate"], reverse=True)
    hotspot_rates = hotspot_rates[:12]

    top_by_vac = sorted(street_records, key=lambda x: x["vacant"], reverse=True)
    top10_street_vacancy_share = (
        sum(r["vacant"] for r in top_by_vac[:10]) / vacant_sites if vacant_sites else 0.0
    )

    def maple_share_live(bins: set[str]) -> float:
        total = sum(dbh_total.get(b, 0) for b in bins)
        vac = sum(dbh_genus.get(b, {}).get("Vacant", 0) for b in bins)
        live = total - vac
        maple = sum(dbh_genus.get(b, {}).get("Maple", 0) for b in bins)
        return maple / live if live else 0.0

    small_maple_share = maple_share_live({"0 - 5"})
    large_maple_share = maple_share_live({"16 - 20", "21 - 25", "26 - 30", "31 - 35", "GT35"})

    first_corridors = corridor_vacancies[:2]
    first_corridor_names = ", ".join([r["street"] for r in first_corridors]) or "key corridors"

    tweet = (
        "Ann Arbor's street-tree inventory has a surprise: 'Vacant' is the #2 category. "
        f"There are {vacant_sites:,} empty planting sites ({vacant_sites / total_sites:.1%} of mapped sites), "
        f"and nearly {top10_street_vacancy_share:.0%} of them cluster on just 10 streets "
        f"(led by {first_corridor_names}). Big chance to grow canopy where it's needed most."
    )

    insight = {
        "dataset": {
            "name": "City of Ann Arbor Street Trees",
            "source": DATASET_PORTAL_URL,
            "rows": total_sites,
        },
        "headline": {
            "title": "Ann Arbor's #2 street tree is actually no tree",
            "subtitle": (
                f"\"Vacant\" appears {vacant_sites:,} times in the inventory, making empty planting sites "
                "the city's second-largest street-tree category."
            ),
        },
        "metrics": {
            "totalSites": total_sites,
            "liveTrees": live_trees,
            "vacantSites": vacant_sites,
            "vacantPct": vacant_sites / total_sites,
            "vacancyRank": 1 + sum(1 for v in genus.values() if v > vacant_sites),
            "top10StreetVacancyShare": top10_street_vacancy_share,
            "smallMapleShare": small_maple_share,
            "largeMapleShare": large_maple_share,
            "smallToLargeMapleMultiplier": (large_maple_share / small_maple_share) if small_maple_share else None,
        },
        "topGenera": top_genera,
        "dbhTrend": dbh_trend,
        "corridorVacancies": corridor_vacancies,
        "hotspotRates": hotspot_rates,
        "tweet": tweet,
    }

    return insight


def rewrite_onepager_data(index_path: Path, insight: dict[str, Any]) -> None:
    text = index_path.read_text()
    payload = json.dumps(insight, separators=(",", ":"))

    pattern = re.compile(r"\s{4}const DATA = .*?;\n\n\s{4}const nf =", re.S)
    replacement = f"    const DATA = {payload};\n\n    const nf ="
    next_text, count = pattern.subn(replacement, text, count=1)

    if count != 1:
        raise RuntimeError("Failed to locate const DATA block in build/index.html")

    if next_text != text:
        index_path.write_text(next_text)


def ensure_pyproj_python(venv_path: Path) -> Path:
    python_bin = venv_path / "bin" / "python"
    if not python_bin.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv_path)], check=True)

    check = subprocess.run(
        [str(python_bin), "-c", "import pyproj"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if check.returncode != 0:
        subprocess.run(
            [str(python_bin), "-m", "pip", "install", "--disable-pip-version-check", "pyproj"],
            check=True,
        )

    return python_bin


def rebuild_map_data(raw_json_path: Path, map_data_dir: Path, python_bin: Path) -> None:
    map_data_dir.mkdir(parents=True, exist_ok=True)

    helper = r'''
import json
import re
import sys
from pathlib import Path
from pyproj import Transformer

src = Path(sys.argv[1])
out_dir = Path(sys.argv[2])
out_geo = out_dir / "trees.geojson"
out_meta = out_dir / "meta.json"
out_js = out_dir / "trees-data.js"

obj = json.loads(src.read_text())
rows = obj["features"]
transformer = Transformer.from_crs("EPSG:2253", "EPSG:4326", always_xy=True)

features = []
all_genus = set()
all_dbh = set()
all_streets = set()

for row in rows:
    attr = row["attributes"]
    genus = (attr.get("COMMONGENUS") or "").strip() or "Unknown"
    common = (attr.get("COMMONNAME") or "").strip() or "Unknown"
    dbh = (attr.get("DBH") or "").strip() or "Unknown"
    height = (attr.get("HEIGHT") or "").strip() or "Unknown"
    street = re.sub(r"\s+", " ", (attr.get("STREET") or "").strip()) or "Unknown"
    side = (attr.get("SIDE") or "").strip() or "Unknown"
    mgmt = (attr.get("MANAGEMENTAREA") or "").strip() or "Unknown"
    fid = (attr.get("FACILITYID") or "").strip() or str(attr.get("OBJECTID"))

    x = row["geometry"]["x"]
    y = row["geometry"]["y"]
    lon, lat = transformer.transform(x, y)

    features.append(
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
            "properties": {
                "id": fid,
                "genus": genus,
                "name": common,
                "dbh": dbh,
                "height": height,
                "street": street,
                "side": side,
                "mgmt": mgmt,
                "vacant": genus == "Vacant",
            },
        }
    )

    all_genus.add(genus)
    all_dbh.add(dbh)
    all_streets.add(street)

geo = {"type": "FeatureCollection", "features": features}
out_geo.write_text(json.dumps(geo, separators=(",", ":")))

meta = {
    "rows": len(features),
    "genus": sorted(all_genus),
    "dbhBins": sorted(all_dbh),
    "streetsCount": len(all_streets),
    "source": "https://data.a2gov.org/city-of-ann-arbor/street-trees",
}
out_meta.write_text(json.dumps(meta, indent=2))
out_js.write_text("window.A2_TREE_GEOJSON=" + out_geo.read_text() + ";\nwindow.A2_TREE_META=" + out_meta.read_text() + ";\n")
'''

    subprocess.run([str(python_bin), "-c", helper, str(raw_json_path), str(map_data_dir)], check=True)


def download_resources(resources: dict[str, dict[str, Any]], data_raw_dir: Path) -> dict[str, Path]:
    targets = {
        "json": data_raw_dir / "aa_trees.json",
        "zip": data_raw_dir / "aa_trees.zip",
        "kmz": data_raw_dir / "aa_trees.kmz",
    }

    for rtype, path in targets.items():
        url = str(resources[rtype]["url"])
        print(f"[download] {rtype}: {url}")
        download_file(url, path)

    return targets


def run_pipeline(repo_root: Path) -> dict[str, Any]:
    data_raw_dir = repo_root / "data" / "raw"
    build_dir = repo_root
    map_data_dir = build_dir / "web-ui" / "data"
    onepager_path = build_dir / "index.html"
    insight_path = build_dir / "insight.json"
    tweet_path = build_dir / "tweet.txt"

    if not onepager_path.exists():
        raise RuntimeError(f"Missing one-pager file: {onepager_path}")

    package = fetch_package_metadata()
    resources = select_resources(package)
    downloaded = download_resources(resources, data_raw_dir)

    insight = build_insight(downloaded["json"])
    write_json(insight_path, insight)
    tweet_path.write_text(insight["tweet"] + "\n")
    rewrite_onepager_data(onepager_path, insight)

    venv_python = ensure_pyproj_python(build_dir / ".venv-map")
    rebuild_map_data(downloaded["json"], map_data_dir, venv_python)

    return {
        "downloaded_files": {k: str(v) for k, v in downloaded.items()},
        "insight_path": str(insight_path),
        "tweet_path": str(tweet_path),
        "onepager_path": str(onepager_path),
        "map_data_dir": str(map_data_dir),
        "tweet": insight["tweet"],
    }


def run_deploy(command: str, cwd: Path) -> None:
    print(f"[deploy] running: {command}")
    subprocess.run(command, shell=True, check=True, cwd=str(cwd))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check/update Ann Arbor street-tree data and rebuild outputs.")
    parser.add_argument("--force", action="store_true", help="Rebuild even if source fingerprint is unchanged.")
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Only check source fingerprint and exit; do not download/rebuild/deploy.",
    )
    parser.add_argument(
        "--deploy-cmd",
        default=os.environ.get("A2_TREES_DEPLOY_CMD", ""),
        help="Optional shell command to run after rebuild (or set A2_TREES_DEPLOY_CMD).",
    )
    parser.add_argument(
        "--state-file",
        default="automation/street_trees_state.json",
        help="State file path relative to repo root (default: automation/street_trees_state.json).",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    state_file = repo_root / args.state_file
    lock_file = repo_root / "automation" / ".street_trees.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)

    with lock_file.open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("[lock] another run is already in progress")
            return 1

        prev_state = load_json(state_file)

        package = fetch_package_metadata()
        resources = select_resources(package)
        fp_payload = build_fingerprint_payload(package, resources)
        fingerprint = compute_fingerprint(fp_payload)

        previous_fp = prev_state.get("source_fingerprint")
        source_changed = previous_fp != fingerprint

        print(f"[check] source fingerprint: {fingerprint}")
        print(f"[check] previous fingerprint: {previous_fp or 'none'}")
        print(f"[check] source changed: {source_changed}")

        state = {
            **prev_state,
            "dataset_url": DATASET_PORTAL_URL,
            "package_id": package.get("id"),
            "package_name": package.get("name"),
            "package_metadata_modified": package.get("metadata_modified"),
            "source_fingerprint": fingerprint,
            "source_snapshot": fp_payload,
            "last_checked_at": utc_now_iso(),
        }

        if args.check_only:
            write_json(state_file, state)
            print("[check] check-only mode complete")
            return 0

        if source_changed or args.force:
            if args.force and not source_changed:
                print("[build] force mode active: rebuilding despite unchanged source")
            elif source_changed:
                print("[build] source changed: rebuilding artifacts")

            outputs = run_pipeline(repo_root)

            json_path = Path(outputs["downloaded_files"]["json"])
            state["last_updated_at"] = utc_now_iso()
            state["last_json_sha256"] = sha256_file(json_path)
            state["outputs"] = outputs
            write_json(state_file, state)

            print(f"[build] completed. tweet: {outputs['tweet']}")

            if args.deploy_cmd.strip():
                run_deploy(args.deploy_cmd.strip(), repo_root)
                state["last_deployed_at"] = utc_now_iso()
                state["last_deploy_cmd"] = args.deploy_cmd.strip()
                write_json(state_file, state)
                print("[deploy] completed")
        else:
            write_json(state_file, state)
            print("[build] no source change detected; skipped rebuild")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise
