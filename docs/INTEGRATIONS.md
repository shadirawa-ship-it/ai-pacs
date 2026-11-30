# Integrations: orders from the RIS / HIS / EHR

Orders can reach AI PACS three ways. All of them create the same order, which
appears on the **Schedule** page and on the scanners' DICOM modality worklist.

| Channel | Endpoint | Auth |
|---|---|---|
| HL7 v2 over MLLP | TCP `2575` (`HL7_MLLP_ENABLED=true`) | network only: `HL7_BIND`, `HL7_ALLOWED_IPS`, firewall |
| HL7 v2 over HTTP | `POST /api/hl7`, body = the message, reply = ACK | `X-API-Key: $INTEGRATION_API_KEY` or an admin session |
| FHIR R4 | `POST /api/fhir/ServiceRequest` (or `/api/fhir`) | same as above |
| Web UI | Schedule → New order | admin, radiologist, technologist |

Every message is written to the audit log (`order.hl7`, `order.fhir`).

## HL7 v2 (ORM^O01, OMI^O23)

Order control (ORC-1): `NW` new; `XO`/`SC` change; `CA`/`DC`/`OC` cancel.
A repeated `NW` with the same accession updates the order.

| Order field | Taken from (first non-empty) |
|---|---|
| Accession | IPC-1, OBR-18, ORC-3, OBR-3 (max 16 chars) |
| Placer order number | ORC-2, OBR-2 |
| Patient ID / issuer | PID-3.1 / PID-3.4 (then PID-2, PID-4) |
| Patient name | PID-5 (family^given^middle) |
| Birth date, sex | PID-7, PID-8 |
| Modality | IPC-5, OBR-24, else guessed from the procedure name |
| Scheduled station AE | IPC-9 |
| Procedure | OBR-4 (code^text) |
| Requested procedure ID | IPC-2, OBR-19 |
| Scheduled time | TQ1-7, OBR-27.4, ORC-7.4, OBR-36, OBR-6, OBR-7 |
| Priority | TQ1-9, OBR-27.6, ORC-7.6, OBR-5 (`S` = STAT, `A` = urgent) |
| Reason for exam | OBR-31, OBR-13, ORC-16 |
| Referring physician | OBR-16, ORC-12 |
| Study Instance UID | IPC-3, ZDS-1 (generated if absent) |

Timestamps with an offset (`+0300`) are converted to `ORDER_TIMEZONE`; those
without are taken as local time. The reply is `MSA|AA` on success, `AE` with
the reason when the message is rejected, `AR` on internal errors.

Example (`scripts/send_hl7.py` sends one like it):

```
MSH|^~\&|RIS|HOSP|AIPACS|RAD|20261201083000||ORM^O01|MSG0001|P|2.3
PID|1||MRN123^^^HOSP||DOE^JANE||19700215|F
ORC|NW|PLC9001
OBR|1|PLC9001||CTPA^CT PULMONARY ANGIOGRAM|||||||||Shortness of breath|||^HOUSE^GREGORY||ACC9001||||||CT|||^^^20261201100000^^S||||^Rule out PE
```

## FHIR R4 ServiceRequest

Send a `ServiceRequest` with the Patient contained (`subject.reference: "#p"`),
or a `Bundle` with a `Patient` and a `ServiceRequest`.

| Order field | FHIR |
|---|---|
| Accession | `ServiceRequest.identifier` with type `ACSN` (generated if absent) |
| Placer order | identifier with type `PLAC`, else the first identifier, else `id` |
| Patient | `Patient.identifier` (type `MR` preferred), `name`, `birthDate`, `gender` |
| Procedure | `code.text` / `code.coding[0]` |
| Modality | a coding with system `http://dicom.nema.org/resources/ontology/DCM` in `code`, `category` or `orderDetail`; else guessed from the procedure |
| Scheduled time | `occurrenceDateTime` or `occurrencePeriod.start` |
| Priority | `stat` → STAT, `asap`/`urgent` → urgent |
| Reason | `reasonCode[].text`, `note[].text` |
| Referring | `requester.display` |

`status` `active`/`draft`/`on-hold` schedules or updates; `revoked`,
`entered-in-error` or `completed` cancels. The response is the stored
ServiceRequest with the assigned accession (`ACSN` identifier) and the Study
Instance UID (extension `urn:ai-pacs:study-instance-uid`). Errors return an
`OperationOutcome` with HTTP 422.

## Modality worklist (scanners)

Configure each scanner's worklist provider with the PACS AE title, host and
DICOM port (the same as for storage). Orthanc answers MWL C-FIND from the
`.wl` files the API keeps in the shared `worklists` volume. Like storage, only
nodes registered in Admin → DICOM nodes may query, unless
`DICOM_ALLOW_ANY_SENDER=true`. For a quick test:

```bash
python scripts/query_worklist.py --modality CT            # list today's CT entries
python scripts/query_worklist.py --modality CT --acquire  # simulate the exam
```

When images arrive whose Study Instance UID or accession matches an open
order, the order becomes "Images received" and links to the study.
