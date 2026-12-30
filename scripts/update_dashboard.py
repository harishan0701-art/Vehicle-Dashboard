#!/usr/bin/env python3
"""Daily refresh of the vehicle dashboard from DVLA's Vehicle Enquiry Service.

Reads the vehicles in index.html, asks DVLA for each plate, and updates the tax
date, MOT expiry, colour and last V5C date. Everything else (photos, insurance,
mileage, MOT history, notes) is left alone.

  index.html      rewritten only when a vehicle's details changed
  status.json     date of the last check in which every plate was answered
  _site/          the page that gets published, with that date in the footer

Needs the DVLA_API_KEY environment variable. Without it, the page is published
as it stands. Exits with 1 if any lookup failed, after writing everything.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

URL = os.environ.get("DVLA_URL", "https://driver-vehicle-licensing.api.gov.uk/vehicle-enquiry/v1/vehicles")
NOTE = re.compile(r'(\$\("storeNote"\)\.textContent=")[^"]*(")')


def nice(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%B %Y}"


def lookup(plate, key):
    req = urllib.request.Request(
        URL,
        data=json.dumps({"registrationNumber": plate}).encode(),
        headers={"x-api-key": key, "Content-Type": "application/json", "Accept": "application/json"},
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError(f"DVLA rejected the API key (HTTP {e.code})")
            if e.code == 404:
                raise RuntimeError("DVLA has no vehicle with this plate")
            error = f"HTTP {e.code}"
            if e.code != 429 and e.code < 500:
                break
        except (OSError, ValueError) as e:
            error = str(e)
        if attempt < 2:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"DVLA lookup failed ({error})")


def apply(vehicle, dvla):
    """Copy DVLA's answer into the vehicle. Returns a list of what changed."""
    changes = []

    def put(box, field, value, label):
        if box.get(field) != value:
            changes.append(f"{label}: {box.get(field) or 'not set'} to {value or 'not set'}")
            box[field] = value

    dues = vehicle.setdefault("dues", {})
    if dvla.get("taxStatus") == "SORN":
        put(dues, "tax", "", "tax due (SORN)")
    elif dvla.get("taxDueDate"):
        put(dues, "tax", date.fromisoformat(dvla["taxDueDate"]).isoformat(), "tax due")
    if dvla.get("motExpiryDate"):
        put(dues, "mot", date.fromisoformat(dvla["motExpiryDate"]).isoformat(), "MOT expiry")
    if dvla.get("colour"):
        put(vehicle, "colour", dvla["colour"].title(), "colour")
    if dvla.get("dateOfLastV5CIssued"):
        v5c = date.fromisoformat(dvla["dateOfLastV5CIssued"]).strftime("%d %B %Y")
        put(vehicle.setdefault("spec", {}), "v5c", v5c, "V5C issued")
    return changes


def main():
    page, status_file = Path("index.html"), Path("status.json")
    html = page.read_text(encoding="utf-8")
    start = html.index("const DATA=") + len("const DATA=")
    data, length = json.JSONDecoder().raw_decode(html[start:])
    status = json.loads(status_file.read_text()) if status_file.exists() else {}

    key = os.environ.get("DVLA_API_KEY", "").strip()
    report, failed, changed = [], 0, False
    if not key:
        print("::warning::DVLA_API_KEY is not set, so nothing was looked up. Publishing the page as it is.")
        report.append("No DVLA key set, so no lookups were made.")
    else:
        for plate in sorted(data):
            try:
                changes = apply(data[plate], lookup(plate, key))
            except (RuntimeError, ValueError) as e:
                failed += 1
                report.append(f"{plate}: FAILED, {e}")
                print(f"::error::{plate}: {e}")
            else:
                if changes:
                    changed = True
                    data[plate]["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                report.append(f"{plate}: {'; '.join(changes) or 'no change'}")
            time.sleep(0.6)  # DVLA allows 2 requests a second
        if changed:
            html = html[:start] + json.dumps(data).replace("</", "<\\/") + html[start + length:]
            page.write_text(html, encoding="utf-8")
        if not failed:
            status = {"lastChecked": datetime.now(timezone.utc).date().isoformat()}
            status_file.write_text(json.dumps(status) + "\n")

    if status.get("lastChecked"):
        note = f"Tax and MOT dates last checked with DVLA on {nice(status['lastChecked'])}. Countdowns update to today’s date."
        html, n = NOTE.subn(lambda m: m[1] + note + m[2], html)
        if n != 1:
            raise SystemExit("Could not find the footer note in index.html")
    Path("_site").mkdir(exist_ok=True)
    Path("_site/index.html").write_text(html, encoding="utf-8")

    print("\n".join(report))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("### Vehicle check\n" + "".join(f"- {line}\n" for line in report))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
