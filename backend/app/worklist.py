"""DICOM Modality Worklist (MWL).

Each scheduled order becomes one `.wl` file in a folder shared with Orthanc.
Orthanc's Worklists plugin answers C-FIND (MWL) queries from the scanners
using these files, so the technologist picks the patient from a list on the
console instead of typing demographics (and the accession number and Study
Instance UID in the images then match the order).
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import datetime

from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

from .config import settings

log = logging.getLogger("pacs.mwl")

# DCMTK's private "worklist file" SOP class, the same as files made by dump2dcm.
WORKLIST_SOP_CLASS = "1.2.276.0.7230010.3.1.0.1"
_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def wl_filename(accession: str) -> str:
    return _SAFE.sub("_", accession)[:64] + ".wl"


def build_dataset(o) -> Dataset:
    """MWL dataset for an Order (models.Order or any object with the same fields)."""
    when: datetime = o.scheduled_at
    ds = Dataset()
    ds.SpecificCharacterSet = "ISO_IR 192"  # UTF-8
    ds.AccessionNumber = o.accession
    ds.PatientName = o.patient_name
    ds.PatientID = o.patient_id
    ds.IssuerOfPatientID = getattr(o, "issuer", "") or ""
    ds.PatientBirthDate = o.patient_birth_date or ""
    ds.PatientSex = o.patient_sex or ""
    ds.ReferringPhysicianName = o.referring_physician or ""
    ds.RequestedProcedureDescription = o.procedure_description or ""
    ds.RequestedProcedureID = o.requested_procedure_id or o.accession
    ds.RequestedProcedurePriority = {"stat": "STAT", "urgent": "HIGH"}.get(o.priority, "ROUTINE")
    ds.ReasonForTheRequestedProcedure = (o.reason or "")[:64]
    ds.StudyInstanceUID = o.study_instance_uid
    ds.AdmissionID = ""
    ds.CurrentPatientLocation = ""

    sps = Dataset()
    sps.Modality = o.modality
    sps.ScheduledStationAETitle = o.station_aet or ""
    sps.ScheduledStationName = ""
    sps.ScheduledProcedureStepStartDate = when.strftime("%Y%m%d")
    sps.ScheduledProcedureStepStartTime = when.strftime("%H%M%S")
    sps.ScheduledPerformingPhysicianName = ""
    sps.ScheduledProcedureStepDescription = o.procedure_description or ""
    sps.ScheduledProcedureStepID = o.requested_procedure_id or o.accession
    sps.ScheduledProcedureStepLocation = ""
    sps.ScheduledProcedureStepStatus = "SCHEDULED"
    ds.ScheduledProcedureStepSequence = [sps]

    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = WORKLIST_SOP_CLASS
    ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    return ds


def write(o) -> str | None:
    """Write (or replace) the worklist entry for an order. Returns the path."""
    folder = settings.worklist_dir
    if not folder:
        return None
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, wl_filename(o.accession))
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    os.close(fd)
    try:
        build_dataset(o).save_as(tmp, enforce_file_format=True)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)  # atomic: Orthanc never sees a half-written file
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path


def remove(accession: str) -> None:
    folder = settings.worklist_dir
    if not folder:
        return
    try:
        os.remove(os.path.join(folder, wl_filename(accession)))
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning("Could not remove worklist entry %s: %s", accession, e)


def sync(o) -> None:
    """Keep the worklist folder in step with an order's status."""
    try:
        if o.status == "scheduled":
            write(o)
        else:
            remove(o.accession)
    except Exception as e:  # never fail the order itself because of the MWL folder
        log.warning("Worklist sync failed for %s: %s", o.accession, e)


def new_study_uid() -> str:
    return generate_uid()
