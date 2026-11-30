#!/usr/bin/env python3
"""Generate SYNTHETIC multi-modality DICOM studies for demos and tests.

All patients are fictional and all images are mathematical phantoms, so no
real PHI is ever needed to try the system.

    pip install pydicom numpy
    python scripts/generate_demo_dicom.py ./demo-dicom
"""
from __future__ import annotations

import argparse
import datetime as dt
import os

import numpy as np
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

SOP = {
    "CT": "1.2.840.10008.5.1.4.1.1.2",
    "MR": "1.2.840.10008.5.1.4.1.1.4",
    "US": "1.2.840.10008.5.1.4.1.1.6.1",
    "US_MF": "1.2.840.10008.5.1.4.1.1.3.1",
    "CR": "1.2.840.10008.5.1.4.1.1.1",
    "DX": "1.2.840.10008.5.1.4.1.1.1.1",
    "XA": "1.2.840.10008.5.1.4.1.1.12.1",
    "NM": "1.2.840.10008.5.1.4.1.1.20",
}

PATIENTS = [
    ("DEMO^ALICE", "DEMO0001", "19650412", "F"),
    ("DEMO^BOB", "DEMO0002", "19580203", "M"),
    ("DEMO^CARLOS", "DEMO0003", "19790919", "M"),
    ("DEMO^DANA", "DEMO0004", "19901130", "F"),
    ("DEMO^EVE", "DEMO0005", "19470722", "F"),
    ("DEMO^FARID", "DEMO0006", "19840105", "M"),
]


def ellipse(shape, cy, cx, ry, rx):
    y, x = np.ogrid[: shape[0], : shape[1]]
    return ((y - cy) / ry) ** 2 + ((x - cx) / rx) ** 2 <= 1


def base_ds(patient, study, series, modality, sop_key, inst_no):
    name, pid, dob, sex = patient
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SOP[sop_key]
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = SOP[sop_key]
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.PatientName, ds.PatientID, ds.PatientBirthDate, ds.PatientSex = name, pid, dob, sex
    ds.StudyInstanceUID, ds.StudyDate, ds.StudyTime = study["uid"], study["date"], study["time"]
    ds.StudyDescription, ds.AccessionNumber = study["desc"], study["acc"]
    ds.StudyID = study["acc"][-4:]
    ds.ReferringPhysicianName = "DEMO^REFERRER"
    ds.InstitutionName = "Demo Hospital (synthetic)"
    ds.SeriesInstanceUID, ds.SeriesNumber = series["uid"], series["num"]
    ds.SeriesDescription, ds.Modality = series["desc"], modality
    ds.BodyPartExamined = series.get("body", "")
    ds.InstanceNumber = inst_no
    ds.Manufacturer = "SyntheticPhantom"
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    return ds


def set_pixels(ds, arr, frames=1):
    arr = np.asarray(arr)
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows, ds.Columns = arr.shape[-2], arr.shape[-1]
    if arr.dtype == np.uint8:
        ds.BitsAllocated = ds.BitsStored = 8
        ds.HighBit = 7
    else:
        arr = arr.astype(np.int16 if arr.min() < 0 else np.uint16)
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 16, 15
    ds.PixelRepresentation = 1 if arr.dtype == np.int16 else 0
    if frames > 1:
        ds.NumberOfFrames = frames
    ds.PixelData = arr.tobytes()


def save(ds, out, idx):
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, f"{ds.Modality}_{ds.SeriesNumber}_{idx:04d}.dcm")
    ds.save_as(path, enforce_file_format=True)


def new_study(desc, days_ago, n):
    d = dt.date.today() - dt.timedelta(days=days_ago)
    return {"uid": generate_uid(), "date": d.strftime("%Y%m%d"), "time": f"{8 + n:02d}1500",
            "desc": desc, "acc": f"ACC{d.strftime('%y%m%d')}{n:03d}"}


def ct_chest(out, rng, nodule_r=6, days_ago=1, n=1, reason="Follow-up of right lung nodule. Cough."):
    p, st = PATIENTS[0], new_study("CT CHEST WITH CONTRAST", days_ago, n)
    se = {"uid": generate_uid(), "num": 2, "desc": "AX 2.5mm SOFT TISSUE", "body": "CHEST"}
    n, size = 40, 256
    for z in range(n):
        img = np.full((size, size), -1000, np.int16)
        img[ellipse(img.shape, 128, 128, 90, 120)] = 40  # soft tissue
        for cx in (80, 176):
            img[ellipse(img.shape, 120, cx, 60 - abs(z - 20), 38)] = -850  # lungs
        img[ellipse(img.shape, 200, 128, 16, 16)] = 700  # spine
        img[ellipse(img.shape, 150, 140, 14, 14)] = 180  # aorta (contrast)
        if nodule_r and 14 <= z <= 18:
            img[ellipse(img.shape, 100, 70, nodule_r, nodule_r)] = 30  # right lung nodule
        img = img + rng.normal(0, 12, img.shape).astype(np.int16)
        ds = base_ds(p, st, se, "CT", "CT", z + 1)
        ds.SliceThickness, ds.KVP, ds.PixelSpacing = "2.5", "120", ["1.4", "1.4"]
        ds.ImagePositionPatient = [-179.2, -179.2, -z * 2.5]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.SliceLocation = -z * 2.5
        ds.RescaleIntercept, ds.RescaleSlope = 0, 1
        ds.WindowCenter, ds.WindowWidth = -600, 1500  # lung window
        ds.ContrastBolusAgent = "IODINATED"
        ds.ReasonForStudy = reason
        set_pixels(ds, img)
        save(ds, out, z)


def ct_chest_prior(out, rng):
    """Same patient, about 13 months earlier, smaller nodule: exercises prior comparison."""
    ct_chest(out, rng, nodule_r=3, days_ago=400, n=7, reason="Incidental lung nodule on outside X-ray.")


def mr_brain(out, rng):
    p, st = PATIENTS[1], new_study("MRI BRAIN WITHOUT CONTRAST", 2, 2)
    se = {"uid": generate_uid(), "num": 3, "desc": "AX T2 FSE", "body": "BRAIN"}
    for z in range(20):
        img = np.zeros((256, 256))
        r = 95 - abs(z - 10) * 4
        img[ellipse(img.shape, 128, 128, r * 1.15, r)] = 900  # skull/scalp
        img[ellipse(img.shape, 128, 128, r * 1.05, r * 0.9)] = 500  # brain
        img[ellipse(img.shape, 120, 112, 18, 6)] = 1600  # ventricles (CSF bright on T2)
        img[ellipse(img.shape, 120, 144, 18, 6)] = 1600
        if 9 <= z <= 12:
            img[ellipse(img.shape, 90, 165, 9, 9)] = 1300  # hyperintense lesion
        img = np.clip(img + rng.normal(0, 25, img.shape), 0, 4095).astype(np.uint16)
        ds = base_ds(p, st, se, "MR", "MR", z + 1)
        ds.SliceThickness, ds.MagneticFieldStrength = "5", "1.5"
        ds.RepetitionTime, ds.EchoTime, ds.ScanningSequence = "4000", "100", "SE"
        ds.ImagePositionPatient = [-120, -120, z * 5]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.WindowCenter, ds.WindowWidth = 900, 1800
        set_pixels(ds, img)
        save(ds, out, z)


def burn_text_band(img):
    """Simulate burned-in demographics at the top of an ultrasound image."""
    img[8:22, 10:200] = 255
    img[11:19, 14:196:6] = 0


def us_abdomen(out, rng):
    p, st = PATIENTS[2], new_study("US ABDOMEN COMPLETE", 3, 3)
    se = {"uid": generate_uid(), "num": 1, "desc": "RUQ LIVER", "body": "ABDOMEN"}
    for i in range(6):
        img = np.zeros((480, 640), np.uint8)
        y, x = np.ogrid[:480, :640]
        ang = np.arctan2(x - 320, y + 40)
        fan = (np.abs(ang) < 0.6) & (np.hypot(x - 320, y + 40) < 500)
        speckle = rng.rayleigh(40, img.shape)
        img[fan] = np.clip(speckle[fan] + 30, 0, 255).astype(np.uint8)
        img[ellipse(img.shape, 260 + i * 5, 330, 40, 55)] = 5  # anechoic gallbladder
        burn_text_band(img)
        ds = base_ds(p, st, se, "US", "US", i + 1)
        ds.ImageType = ["ORIGINAL", "PRIMARY", "ABDOMINAL"]
        ds.BurnedInAnnotation = "YES"
        set_pixels(ds, img)
        save(ds, out, i)
    # cardiac-style cine clip as a multi-frame object
    se2 = {"uid": generate_uid(), "num": 2, "desc": "CINE LIVER", "body": "ABDOMEN"}
    frames = []
    for f in range(12):
        img = np.zeros((480, 640), np.uint8)
        img[ellipse(img.shape, 240, 320, 120 + 10 * np.sin(f / 2), 160)] = 90
        img = np.clip(img + rng.rayleigh(20, img.shape), 0, 255).astype(np.uint8)
        burn_text_band(img)
        frames.append(img)
    ds = base_ds(p, st, se2, "US", "US_MF", 1)
    ds.BurnedInAnnotation = "YES"
    ds.FrameTime = "40"
    set_pixels(ds, np.stack(frames), frames=12)
    save(ds, out, 100)


def cr_chest(out, rng):
    p, st = PATIENTS[3], new_study("XR CHEST PA", 0, 4)
    se = {"uid": generate_uid(), "num": 1, "desc": "PA", "body": "CHEST"}
    img = np.full((1024, 1024), 3500.0)
    img[ellipse(img.shape, 520, 512, 420, 430)] = 2200  # thorax
    for cx in (330, 694):
        img[ellipse(img.shape, 480, cx, 300, 150)] = 600  # lungs (dark)
    img[ellipse(img.shape, 620, 560, 170, 150)] = 2400  # heart
    img[:, 490:534] = np.maximum(img[:, 490:534], 2600)  # spine
    img = np.clip(img + rng.normal(0, 40, img.shape), 0, 4095).astype(np.uint16)
    img = 4095 - img  # MONOCHROME2: air dark, bone bright
    ds = base_ds(p, st, se, "CR", "CR", 1)
    ds.ViewPosition, ds.ImageType = "PA", ["ORIGINAL", "PRIMARY"]
    ds.WindowCenter, ds.WindowWidth = 2048, 4096
    set_pixels(ds, img)
    save(ds, out, 0)


def xa_cath(out, rng):
    p, st = PATIENTS[4], new_study("CARDIAC CATH CORONARY ANGIOGRAPHY", 4, 5)
    se = {"uid": generate_uid(), "num": 1, "desc": "LCA RAO CAUDAL", "body": "HEART"}
    frames = []
    for f in range(15):
        img = np.full((512, 512), 200.0)
        t = np.linspace(0, 1, 400)
        fill = min(1.0, f / 8)
        for k, (x0, y0, dx, dy) in enumerate([(250, 60, 120, 380), (250, 60, -90, 300)]):
            n = int(len(t) * fill)
            xs = (x0 + dx * t[:n] + 15 * np.sin(t[:n] * 9 + k)).astype(int)
            ys = (y0 + dy * t[:n]).astype(int)
            for x, y in zip(xs, ys):
                width = 2 if (k == 0 and 0.45 < (y - y0) / dy < 0.5) else 5  # focal stenosis
                img[max(0, y - width):y + width, max(0, x - width):x + width] = 40
        img = np.clip(img + rng.normal(0, 8, img.shape), 0, 255).astype(np.uint8)
        frames.append(img)
    ds = base_ds(p, st, se, "XA", "XA", 1)
    ds.FrameTime, ds.KVP = "66.7", "80"
    ds.PositionerPrimaryAngle, ds.PositionerSecondaryAngle = -30, -20
    set_pixels(ds, np.stack(frames), frames=15)
    save(ds, out, 0)


def nm_bone(out, rng):
    p, st = PATIENTS[5], new_study("NM WHOLE BODY BONE SCAN", 5, 6)
    se = {"uid": generate_uid(), "num": 1, "desc": "WB ANT/POST", "body": "WHOLEBODY"}
    for i, view in enumerate(("ANT", "POST")):
        img = np.zeros((512, 256))
        img[ellipse(img.shape, 40, 128, 30, 25)] = 60  # skull
        img[60:300, 122:134] = 80  # spine
        img[ellipse(img.shape, 330, 128, 35, 70)] = 70  # pelvis
        img[300:500, 95:105] = 40
        img[300:500, 151:161] = 40  # femurs
        img[ellipse(img.shape, 180, 128, 8, 8)] = 220  # hot spot (vertebra)
        img = rng.poisson(np.clip(img, 0, None) + 2).astype(np.uint16)
        ds = base_ds(p, st, se, "NM", "NM", i + 1)
        ds.ImageType = ["ORIGINAL", "PRIMARY", "WHOLE BODY", "EMISSION"]
        ds.SeriesDescription = f"WB {view}"
        ds.ViewPosition = view
        ds.RadiopharmaceuticalInformationSequence = [Dataset()]
        ds.RadiopharmaceuticalInformationSequence[0].Radiopharmaceutical = "Tc99m MDP"
        set_pixels(ds, img)
        save(ds, out, i)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", default="demo-dicom")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = np.random.default_rng(args.seed)
    for fn in (ct_chest, ct_chest_prior, mr_brain, us_abdomen, cr_chest, xa_cath, nm_bone):
        fn(os.path.join(args.out, fn.__name__), rng)
        print(f"generated {fn.__name__}")
    print(f"done -> {args.out}")


if __name__ == "__main__":
    main()
