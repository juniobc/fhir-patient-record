"""Curated example terminology.

This is deliberately *small*: a few dozen concepts per system, enough for realistic synthetic
records, IPS generation and tests. It is **not** a terminology server.

Licensing notes
---------------
* SNOMED CT is licensed by SNOMED International. Only a handful of concept ids and short
  display strings are used here, as the HL7 FHIR specification and IPS examples do.
  Production use needs an affiliate licence (free in many countries).
* LOINC (c) Regenstrief Institute, used under the LOINC licence (https://loinc.org/license/).
* ICD-10 (WHO) and ATC (WHO) codes are used as identifiers with short English labels only.
* CVX is published by the US CDC and is in the public domain.
* HL7 code systems (v3, v2, terminology.hl7.org) are published by HL7 under CC0.
"""

from __future__ import annotations

SNOMED = "http://snomed.info/sct"
LOINC = "http://loinc.org"
ICD10 = "http://hl7.org/fhir/sid/icd-10"
ATC = "http://www.whocc.no/atc"
CVX = "http://hl7.org/fhir/sid/cvx"
UCUM = "http://unitsofmeasure.org"
OBS_CAT = "http://terminology.hl7.org/CodeSystem/observation-category"
COND_CLIN = "http://terminology.hl7.org/CodeSystem/condition-clinical"
COND_VER = "http://terminology.hl7.org/CodeSystem/condition-ver-status"
ALLERGY_CLIN = "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical"
ALLERGY_VER = "http://terminology.hl7.org/CodeSystem/allergyintolerance-verification"
ACT_CODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
V2_0074 = "http://terminology.hl7.org/CodeSystem/v2-0074"
ACT_REASON = "http://terminology.hl7.org/CodeSystem/v3-ActReason"
CONSENT_SCOPE = "http://terminology.hl7.org/CodeSystem/consentscope"
CONSENT_CAT = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
SEC_LABEL = "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"

#: system -> code -> display
CODE_SYSTEMS: dict[str, dict[str, str]] = {
    SNOMED: {
        # conditions
        "38341003": "Hypertensive disorder, systemic arterial",
        "44054006": "Diabetes mellitus type 2",
        "195967001": "Asthma",
        "233604007": "Pneumonia",
        "13645005": "Chronic obstructive lung disease",
        "49436004": "Atrial fibrillation",
        "84114007": "Heart failure",
        "40930008": "Hypothyroidism",
        "35489007": "Depressive disorder",
        "22298006": "Myocardial infarction",
        # allergen substances
        "764146007": "Penicillin",
        "256349002": "Peanut",
        "111088007": "Latex",
        # procedures
        "80146002": "Appendectomy",
        "73761001": "Colonoscopy",
        "399208008": "Plain chest X-ray",
        "232717009": "Coronary artery bypass grafting",
        # reactions
        "271807003": "Skin rash",
        "39579001": "Anaphylaxis",
        "247472004": "Hives",
        # IPS "no known" concepts
        "716186003": "No known allergy",
        "1119306007": "No known problems",
        # encounter types
        "185349003": "Encounter for check up",
        "308335008": "Patient encounter procedure",
    },
    LOINC: {
        "8480-6": "Systolic blood pressure",
        "8462-4": "Diastolic blood pressure",
        "85354-9": "Blood pressure panel with all children optional",
        "8867-4": "Heart rate",
        "8310-5": "Body temperature",
        "9279-1": "Respiratory rate",
        "59408-5": "Oxygen saturation in Arterial blood by Pulse oximetry",
        "29463-7": "Body weight",
        "8302-2": "Body height",
        "39156-5": "Body mass index (BMI) [Ratio]",
        "4548-4": "Hemoglobin A1c/Hemoglobin.total in Blood",
        "2339-0": "Glucose [Mass/volume] in Blood",
        "2093-3": "Cholesterol [Mass/volume] in Serum or Plasma",
        "2085-9": "Cholesterol in HDL [Mass/volume] in Serum or Plasma",
        "13457-7": "Cholesterol in LDL [Mass/volume] in Serum or Plasma by calculation",
        "718-7": "Hemoglobin [Mass/volume] in Blood",
        "6690-2": "Leukocytes [#/volume] in Blood by Automated count",
        "777-3": "Platelets [#/volume] in Blood by Automated count",
        "2160-0": "Creatinine [Mass/volume] in Serum or Plasma",
        # IPS / document structure
        "60591-5": "Patient summary Document",
        "11450-4": "Problem list - Reported",
        "48765-2": "Allergies and adverse reactions Document",
        "10160-0": "History of Medication use Narrative",
        "11369-6": "History of Immunization note",
        "30954-2": "Relevant diagnostic tests/laboratory data note",
        "47519-4": "History of Procedures Document",
        "8716-3": "Vital signs",
        "34133-9": "Summarization of episode note",
        "11488-4": "Consult note",
        "18842-5": "Discharge summary",
        "34108-1": "Outpatient Note",
        "58410-2": "CBC panel - Blood by Automated count",
    },
    ICD10: {
        "I10": "Essential (primary) hypertension",
        "E11": "Type 2 diabetes mellitus",
        "J45": "Asthma",
        "J18": "Pneumonia, organism unspecified",
        "I48": "Atrial fibrillation and flutter",
        "I50": "Heart failure",
        "E03": "Other hypothyroidism",
        "F32": "Depressive episode",
        "J44": "Other chronic obstructive pulmonary disease",
        "I21": "Acute myocardial infarction",
    },
    ATC: {
        "A10BA02": "metformin",
        "C09AA05": "ramipril",
        "C10AA05": "atorvastatin",
        "N02BE01": "paracetamol",
        "J01CA04": "amoxicillin",
        "R03AC02": "salbutamol",
        "C07AB02": "metoprolol",
        "B01AC06": "acetylsalicylic acid",
        "H03AA01": "levothyroxine sodium",
    },
    CVX: {
        "140": "Influenza, seasonal, injectable, preservative free",
        "208": "COVID-19, mRNA, LNP-S, PF, 30 mcg/0.3 mL dose",
        "115": "Tdap",
        "08": "Hep B, adolescent or pediatric",
        "21": "varicella",
    },
    UCUM: {
        "mm[Hg]": "millimeter of mercury",
        "/min": "per minute",
        "Cel": "degree Celsius",
        "%": "percent",
        "kg": "kilogram",
        "cm": "centimeter",
        "kg/m2": "kilogram per square meter",
        "mg/dL": "milligram per deciliter",
        "g/dL": "gram per deciliter",
        "10*3/uL": "thousand per microliter",
    },
    OBS_CAT: {
        "vital-signs": "Vital Signs",
        "laboratory": "Laboratory",
        "social-history": "Social History",
        "exam": "Exam",
        "imaging": "Imaging",
        "survey": "Survey",
        "therapy": "Therapy",
        "procedure": "Procedure",
        "activity": "Activity",
    },
    COND_CLIN: {
        "active": "Active",
        "recurrence": "Recurrence",
        "relapse": "Relapse",
        "inactive": "Inactive",
        "remission": "Remission",
        "resolved": "Resolved",
    },
    COND_VER: {
        "unconfirmed": "Unconfirmed",
        "provisional": "Provisional",
        "differential": "Differential",
        "confirmed": "Confirmed",
        "refuted": "Refuted",
        "entered-in-error": "Entered in Error",
    },
    ALLERGY_CLIN: {"active": "Active", "inactive": "Inactive", "resolved": "Resolved"},
    ALLERGY_VER: {
        "unconfirmed": "Unconfirmed",
        "confirmed": "Confirmed",
        "refuted": "Refuted",
        "entered-in-error": "Entered in Error",
    },
    ACT_CODE: {
        "AMB": "ambulatory",
        "IMP": "inpatient encounter",
        "EMER": "emergency",
        "HH": "home health",
        "VR": "virtual",
        "PATRQT": "patient requested",
    },
    V2_0074: {"LAB": "Laboratory", "RAD": "Radiology", "MB": "Microbiology", "PAT": "Pathology"},
    ACT_REASON: {
        "TREAT": "treatment",
        "HPAYMT": "healthcare payment",
        "BTG": "break the glass",
        "HRESCH": "healthcare research",
        "PATRQT": "patient requested",
    },
    CONSENT_SCOPE: {
        "patient-privacy": "Privacy Consent",
        "treatment": "Treatment",
        "research": "Research",
    },
    SEC_LABEL: {"N": "normal", "R": "restricted", "V": "very restricted"},
}

#: value set id -> list of (system, code) members ("*" = every code of the system)
VALUE_SETS: dict[str, dict[str, object]] = {
    "condition-code": {
        "title": "Problem codes (example subset)",
        "include": [SNOMED, ICD10],
        "only": {
            SNOMED: [
                "38341003",
                "44054006",
                "195967001",
                "233604007",
                "13645005",
                "49436004",
                "84114007",
                "40930008",
                "35489007",
                "22298006",
                "1119306007",
            ]
        },
    },
    "allergy-substance": {
        "title": "Allergen / substance codes (example subset)",
        "include": [SNOMED],
        "only": {SNOMED: ["764146007", "256349002", "111088007", "716186003"]},
    },
    "observation-code": {"title": "Observation codes (LOINC subset)", "include": [LOINC]},
    "procedure-code": {
        "title": "Procedure codes (example subset)",
        "include": [SNOMED],
        "only": {SNOMED: ["80146002", "73761001", "399208008", "232717009"]},
    },
    "medication-code": {"title": "Medication codes (ATC subset)", "include": [ATC]},
    "vaccine-code": {"title": "Vaccine codes (CVX subset)", "include": [CVX]},
    "observation-category": {"title": "Observation category", "include": [OBS_CAT]},
    "condition-clinical": {"title": "Condition clinical status", "include": [COND_CLIN]},
    "condition-ver-status": {"title": "Condition verification status", "include": [COND_VER]},
    "allergy-clinical": {"title": "Allergy clinical status", "include": [ALLERGY_CLIN]},
    "allergy-verification": {"title": "Allergy verification status", "include": [ALLERGY_VER]},
    "encounter-class": {"title": "Encounter class", "include": [ACT_CODE]},
    "ucum-units": {"title": "UCUM units (subset)", "include": [UCUM]},
    "document-type": {
        "title": "Document type (LOINC subset)",
        "include": [LOINC],
        "only": {LOINC: ["34133-9", "11488-4", "18842-5", "34108-1", "60591-5"]},
    },
    "ips-section": {
        "title": "IPS section codes",
        "include": [LOINC],
        "only": {
            LOINC: ["11450-4", "48765-2", "10160-0", "11369-6", "30954-2", "47519-4", "8716-3"]
        },
    },
}

URL_PREFIX = (
    "http://example.org/fhir/ValueSet/"  # demo canonical base (replace in real deployments)
)
