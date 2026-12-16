#!/usr/bin/env python3
"""Enforce [misc] keys in sabnzbd.ini that nothing else in git can own.

SABnzbd rewrites its own ini and marks these keys protect=True, so they are
unreachable from the API and would otherwise live only in the config PVC. A
fresh ini already ships working defaults, so an absent file is left to SABnzbd.
"""

import os

INI = "/config/sabnzbd.ini"
SECTION = "misc"

# Trust the X-Forwarded-For that ingress-nginx sets, and only from the pod
# network. SABnzbd expands IPv4 CIDRs to their ::ffff: form itself, so the
# controller's pod IP does not need pinning.
OVERRIDES = {
    "verify_xff_header": "1",
    "xff_trusted_hosts": "10.0.0.0/8",
}


def normalize(value):
    """Match SABnzbd's list rendering, which adds a trailing comma."""
    return value.strip().strip(",").strip()


def main():
    if not os.path.exists(INI):
        print(f"{INI} absent, leaving defaults to SABnzbd")
        return

    with open(INI, encoding="utf-8") as fh:
        lines = fh.read().splitlines()

    start = next((i for i, l in enumerate(lines) if l.strip() == f"[{SECTION}]"), None)
    if start is None:
        lines.append(f"[{SECTION}]")
        start = len(lines) - 1

    # Section runs to the next header, or to EOF.
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith("[")),
        len(lines),
    )

    applied = []
    for key, want in OVERRIDES.items():
        for i in range(start + 1, end):
            head, sep, have = lines[i].partition("=")
            if sep and head.strip() == key:
                if normalize(have) != want:
                    lines[i] = f"{key} = {want}"
                    applied.append(key)
                break
        else:
            lines.insert(end, f"{key} = {want}")
            end += 1
            applied.append(key)

    if not applied:
        print("already current")
        return

    # Replace via temp file, carrying the original ownership so SABnzbd keeps
    # write access to its own config.
    stat = os.stat(INI)
    tmp = f"{INI}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chown(tmp, stat.st_uid, stat.st_gid)
    os.chmod(tmp, stat.st_mode)
    os.replace(tmp, INI)
    print(f"applied: {', '.join(applied)}")


main()
