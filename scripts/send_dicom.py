#!/usr/bin/env python3
"""Send DICOM files to the PACS over the DICOM network (C-STORE), the same way
a CT/MR/US/cath-lab modality would.

    pip install pydicom pynetdicom
    python scripts/send_dicom.py ./demo-dicom --host localhost --port 4242 --aet AIPACS
"""
from __future__ import annotations

import argparse
import os
import sys

from pydicom import dcmread
from pynetdicom import AE, StoragePresentationContexts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path", help="file or directory")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=4242)
    ap.add_argument("--aet", default="AIPACS", help="called AE title (the PACS)")
    ap.add_argument("--calling", default="DEMO_MODALITY", help="our AE title")
    args = ap.parse_args()

    files = []
    if os.path.isdir(args.path):
        for root, _, names in os.walk(args.path):
            files += [os.path.join(root, n) for n in sorted(names) if n.lower().endswith(".dcm")]
    else:
        files = [args.path]

    ae = AE(ae_title=args.calling)
    ae.requested_contexts = StoragePresentationContexts
    assoc = ae.associate(args.host, args.port, ae_title=args.aet)
    if not assoc.is_established:
        print("association rejected or failed", file=sys.stderr)
        return 1
    ok = fail = 0
    for f in files:
        status = assoc.send_c_store(dcmread(f))
        if status and status.Status == 0x0000:
            ok += 1
        else:
            fail += 1
            print(f"failed: {f} {status}", file=sys.stderr)
    assoc.release()
    print(f"C-STORE complete: {ok} sent, {fail} failed")
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
