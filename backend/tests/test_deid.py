from PIL import Image

from app.ai.agent import _spread
from app.deid import mask_burned_in, patient_age, safe_tags, scrub_text


def test_safe_tags_drops_identifiers():
    tags = {"PatientName": "DOE^JANE", "PatientID": "123", "InstitutionName": "General",
            "AccessionNumber": "A1", "StudyDate": "20240510", "PatientBirthDate": "19700101",
            "Modality": "CT", "BodyPartExamined": "CHEST", "PatientSex": "F"}
    out = safe_tags(tags)
    assert out["Modality"] == "CT" and out["PatientAge"] == "54Y"
    for k in ("PatientName", "PatientID", "InstitutionName", "AccessionNumber", "StudyDate",
              "PatientBirthDate"):
        assert k not in out


def test_age_over_89_is_bucketed():
    assert patient_age({"PatientAge": "093Y"}) == "90+Y"
    assert patient_age({"PatientAge": "006M"}) == "006M"


def test_scrub_text():
    s = scrub_text("Jane Doe, MRN: 8812, DOB 01/02/1970, call +1 555 123 4567, jd@x.org", ["DOE^JANE"])
    for leaked in ("Jane", "Doe", "8812", "01/02/1970", "555", "jd@x.org"):
        assert leaked not in s


def test_mask_burned_in():
    img = Image.new("L", (100, 100), 255)
    m = mask_burned_in(img, 0.1)
    assert m.getpixel((50, 5)) == 0 and m.getpixel((50, 50)) == 255


def test_spread():
    assert _spread(3, 10) == [0, 1, 2]
    picks = _spread(40, 4)
    assert len(picks) == 4 and picks[0] > 0 and picks[-1] < 39
