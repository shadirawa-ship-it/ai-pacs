#!/usr/bin/env python3
"""Send an HL7 v2 order (ORM^O01) to the PACS over MLLP, the way a RIS/HIS or
interface engine would, and print the ACK.

    python scripts/send_hl7.py --host localhost --port 2575            # demo CT order
    python scripts/send_hl7.py --file order.hl7                          # your own message
    python scripts/send_hl7.py --cancel ACC123                           # cancel an order
"""
from __future__ import annotations

import argparse
import socket
import sys
from datetime import datetime, timedelta

VT, FS, CR = b"\x0b", b"\x1c", b"\x0d"


def demo_order(accession: str, control: str, modality: str, procedure: str, minutes: int) -> str:
    now = datetime.now()
    when = (now + timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S")
    obr = ["OBR", "1", f"PL{accession}", "", f"{modality}PROC^{procedure}"] + [""] * 27
    obr[13] = "Shortness of breath, raised D-dimer"
    obr[16] = "1234^HOUSE^GREGORY"
    obr[18] = accession
    obr[24] = modality
    obr[27] = f"^^^{when}^^R"
    obr[31] = "^Rule out pulmonary embolism"
    return "\r".join([
        f"MSH|^~\\&|DEMO_RIS|HOSPITAL|AIPACS|RADIOLOGY|{now:%Y%m%d%H%M%S}||ORM^O01|{now:%H%M%S%f}|P|2.3",
        "PID|1||DEMO-MWL-001^^^HOSPITAL||WORKLIST^DEMO^A||19650412|F",
        "PV1|1|O|CT^^^HOSPITAL",
        f"ORC|{control}|PL{accession}||||||^^^{when}",
        "|".join(obr[:32]),
    ]) + "\r"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=2575)
    ap.add_argument("--file", help="send this HL7 file instead of the demo order")
    ap.add_argument("--accession", default=datetime.now().strftime("D%m%d%H%M%S"))
    ap.add_argument("--modality", default="CT")
    ap.add_argument("--procedure", default="CT PULMONARY ANGIOGRAM")
    ap.add_argument("--in-minutes", type=int, default=30, help="scheduled time from now")
    ap.add_argument("--cancel", metavar="ACCESSION", help="send a cancel (ORC-1 CA) for this accession")
    args = ap.parse_args()

    if args.file:
        msg = open(args.file, encoding="utf-8").read().replace("\r\n", "\r").replace("\n", "\r")
    elif args.cancel:
        msg = demo_order(args.cancel, "CA", args.modality, args.procedure, args.in_minutes)
    else:
        msg = demo_order(args.accession, "NW", args.modality, args.procedure, args.in_minutes)

    with socket.create_connection((args.host, args.port), timeout=15) as s:
        s.sendall(VT + msg.encode("utf-8") + FS + CR)
        buf = b""
        while FS not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    reply = buf.strip(VT + FS + CR).decode("utf-8", errors="replace")
    print(reply.replace("\r", "\n"))
    return 0 if "|AA|" in reply else 1


if __name__ == "__main__":
    sys.exit(main())
