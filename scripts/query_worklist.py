#!/usr/bin/env python3
"""Query the PACS modality worklist (DICOM MWL C-FIND) the way a scanner does,
and optionally acquire a synthetic study for the first entry and send it back.

    pip install pydicom pynetdicom numpy
    python scripts/query_worklist.py --modality CT
    python scripts/query_worklist.py --modality CT --acquire     # simulate the exam
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid
from pynetdicom import AE
from pynetdicom.sop_class import ModalityWorklistInformationFind


def query(args) -> list[Dataset]:
    ds = Dataset()
    for kw in ("PatientName", "PatientID", "PatientBirthDate", "PatientSex", "AccessionNumber",
               "StudyInstanceUID", "RequestedProcedureDescription", "RequestedProcedureID",
               "ReferringPhysicianName", "ReasonForTheRequestedProcedure", "RequestedProcedurePriority"):
        setattr(ds, kw, "")
    sps = Dataset()
    sps.Modality = args.modality or ""
    sps.ScheduledStationAETitle = args.station or ""
    sps.ScheduledProcedureStepStartDate = args.date or datetime.now().strftime("%Y%m%d")
    sps.ScheduledProcedureStepStartTime = ""
    sps.ScheduledProcedureStepDescription = ""
    sps.ScheduledProcedureStepID = ""
    ds.ScheduledProcedureStepSequence = [sps]

    ae = AE(ae_title=args.calling)
    ae.add_requested_context(ModalityWorklistInformationFind)
    assoc = ae.associate(args.host, args.port, ae_title=args.aet)
    if not assoc.is_established:
        sys.exit("association rejected or failed")
    found = []
    for status, ident in assoc.send_c_find(ds, ModalityWorklistInformationFind):
        if status and status.Status in (0xFF00, 0xFF01) and ident is not None:
            found.append(ident)
    assoc.release()
    return found


def acquire(entry: Dataset, args, slices: int = 12) -> None:
    """Make a small synthetic CT series carrying the worklist identifiers and C-STORE it."""
    series_uid = generate_uid()
    now = datetime.now()
    ae = AE(ae_title=args.calling)
    ae.add_requested_context(CTImageStorage, ExplicitVRLittleEndian)
    assoc = ae.associate(args.host, args.port, ae_title=args.aet)
    if not assoc.is_established:
        sys.exit("association rejected or failed")
    yy, xx = np.mgrid[-128:128, -128:128]
    for i in range(slices):
        ds = Dataset()
        ds.file_meta = FileMetaDataset()
        ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = generate_uid()
        ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        for kw in ("PatientName", "PatientID", "PatientBirthDate", "PatientSex", "AccessionNumber",
                   "StudyInstanceUID", "ReferringPhysicianName"):
            setattr(ds, kw, entry.get(kw, ""))
        ds.StudyDescription = entry.get("RequestedProcedureDescription", "")
        ds.ReasonForTheRequestedProcedure = entry.get("ReasonForTheRequestedProcedure", "")
        ds.StudyDate = ds.SeriesDate = now.strftime("%Y%m%d")
        ds.StudyTime = ds.SeriesTime = now.strftime("%H%M%S")
        ds.StudyID = "1"
        ds.Modality = "CT"
        ds.BodyPartExamined = "CHEST"
        ds.SeriesInstanceUID = series_uid
        ds.SeriesNumber = 1
        ds.SeriesDescription = "Axial 5mm (simulated)"
        ds.InstanceNumber = i + 1
        ds.ImagePositionPatient = [-128, -128, -5.0 * i]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.PixelSpacing = [1.4, 1.4]
        ds.SliceThickness = 5
        ds.Rows = ds.Columns = 256
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 12, 11, 0
        ds.RescaleIntercept, ds.RescaleSlope = -1024, 1
        body = (xx / 110.0) ** 2 + (yy / 85.0) ** 2 < 1
        lungs = (((xx + 45) / 35.0) ** 2 + (yy / 55.0) ** 2 < 1) | (((xx - 45) / 35.0) ** 2 + (yy / 55.0) ** 2 < 1)
        img = np.where(body, 1064, 24) - np.where(lungs, 850, 0)
        ds.PixelData = img.astype(np.uint16).tobytes()
        status = assoc.send_c_store(ds)
        if not status or status.Status != 0:
            print(f"C-STORE failed: {status}", file=sys.stderr)
    assoc.release()
    print(f"Acquired and sent {slices} images for accession {entry.get('AccessionNumber')}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=4242)
    ap.add_argument("--aet", default="AIPACS", help="called AE title (the PACS)")
    ap.add_argument("--calling", default="DEMO_CT", help="this scanner's AE title")
    ap.add_argument("--modality", default="")
    ap.add_argument("--station", default="", help="filter on scheduled station AE title")
    ap.add_argument("--date", default="", help="YYYYMMDD (default today); '' after a dash for any")
    ap.add_argument("--acquire", action="store_true", help="simulate the exam for the first entry")
    args = ap.parse_args()

    entries = query(args)
    print(f"{len(entries)} worklist entr{'y' if len(entries) == 1 else 'ies'}")
    for e in entries:
        sps = e.ScheduledProcedureStepSequence[0] if "ScheduledProcedureStepSequence" in e else Dataset()
        print(f"  {sps.get('ScheduledProcedureStepStartTime', '')[:4]}  {e.get('AccessionNumber', '')}  "
              f"{e.get('PatientName', '')}  {e.get('PatientID', '')}  {sps.get('Modality', '')}  "
              f"{e.get('RequestedProcedureDescription', '')}  [{e.get('RequestedProcedurePriority', '')}]")
    if args.acquire and entries:
        acquire(entries[0], args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
